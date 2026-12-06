"""Physical bottle registration and receipt audit."""
import csv
import hmac
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
from secrets import token_bytes
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, Field, StringConstraints, ValidationError, field_validator
from sqlalchemy import Date, Text, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .auth import ProjectUser, same_origin
from .db import DbSession
from .models import (
    BottleCombination, DetectionTask, Indicator, MethodVersion, MonitoringSite, Project, ReferenceChange, Sample, SampleReceipt, User, WATER_CODES,
    WaterCategory, now,
)
from .projects import find_project
from .reference import Note, OptionalName, StrictInput, active_indicators, audit, record_view
from .sample_labels import EXPONENT, normalize_code, recognize
from .tasks import catalogs, invalidate_scopes

router = APIRouter(prefix="/samples", tags=["样品接收"])
write = [Depends(same_origin)]
OriginalCode = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^[^\x00\r\n]*$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$")]
Checklist = Literal["未收到", "待核对", "已核对"]
SampleStatus = Literal["已接收", "待核对", "已取消"]
PreviewToken = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PREVIEW_KEY = token_bytes(32)
MAX_BOTTLES = 1000


class SampleInput(StrictInput):
    original_code: OriginalCode
    category: WaterCategory | Literal[""] = ""
    site_id: UUID | None = None
    auto_match: bool = True
    blind: bool = False
    sampled_on: date | None = None
    received_at: AwareDatetime | None = None
    bottle_id: UUID | None = None
    indicator_ids: list[UUID] = Field(default_factory=list, max_length=200)
    reviewed: bool = False
    notes: Note = ""

    @field_validator("original_code")
    @classmethod
    def nonblank_code(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请输入瓶身原编号。")
        return value


class SampleEdit(SampleInput):
    reason: Reason
    confirm_duplicates: bool = False


class BatchPreview(StrictInput):
    samples: list[SampleInput] = Field(min_length=1, max_length=MAX_BOTTLES)


class PasteInput(StrictInput):
    text: str = Field(min_length=1, max_length=400000)


class ReceiptInput(BatchPreview):
    request_id: UUID
    received_at: AwareDatetime | None = None
    receiver_id: UUID | None = None
    sender: OptionalName = ""
    checklist_status: Checklist = "未收到"
    notes: Note = ""
    confirm_duplicates: bool = False
    preview_tokens: list[PreviewToken] = Field(default_factory=list, max_length=MAX_BOTTLES)


class ChecklistInput(StrictInput):
    checklist_status: Checklist


class CancelInput(StrictInput):
    reason: Reason


class ReviewInput(StrictInput):
    sample_ids: list[UUID] = Field(default_factory=list, max_length=MAX_BOTTLES)
    receipt_id: UUID | None = None


@dataclass
class ReceiptCatalog:
    sites: dict[UUID, MonitoringSite]
    site_codes: dict[tuple[str, str], list[MonitoringSite]]
    bottles: dict[UUID, BottleCombination]
    indicators: dict[UUID, Indicator]

    @classmethod
    def load(cls, db: Session, rows: list[SampleInput], *, lock: bool):
        stmt = select(MonitoringSite).order_by(MonitoringSite.id)
        sites = list(db.scalars(stmt.with_for_update(read=True) if lock else stmt))
        codes = defaultdict(list)
        for site in sites:
            codes[site.category, site.code.upper()].append(site)
        bottle_ids = {row.bottle_id for row in rows if row.bottle_id}
        stmt = select(BottleCombination).where(BottleCombination.id.in_(bottle_ids)).order_by(
            BottleCombination.id).options(selectinload(BottleCombination.indicators))
        bottles = list(db.scalars(stmt.with_for_update(read=True) if lock else stmt)) if bottle_ids else []
        indicator_ids = {item for row in rows for item in row.indicator_ids}
        indicator_ids.update(item.id for bottle in bottles for item in bottle.indicators)
        indicators = catalogs(db, Indicator, indicator_ids, lock=lock)
        return cls({site.id: site for site in sites}, codes, {bottle.id: bottle for bottle in bottles}, indicators)

    def active_indicators(self, ids: list[UUID]) -> list[Indicator]:
        if len(set(ids)) != len(ids):
            raise HTTPException(status_code=422, detail="同一个检测指标只能选择一次。")
        if any(item not in self.indicators or not self.indicators[item].active for item in ids):
            raise HTTPException(status_code=422, detail="新增选择须使用仍启用的检测指标。请刷新目录后重试。")
        return [self.indicators[item] for item in sorted(ids)]


def duplicate_warnings(db: Session, project_id: UUID, codes: list[str], ignore: UUID | None = None) -> list[list[str]]:
    codes = [normalize_code(code) for code in codes]
    totals = Counter(codes)
    statement = select(Sample.normalized_code, Sample.project_id, func.count()).where(
        Sample.normalized_code.in_(totals), Sample.status != "已取消",
    ).group_by(Sample.normalized_code, Sample.project_id)
    if ignore is not None:
        statement = statement.where(Sample.id != ignore)
    existing: Counter = Counter()
    other: Counter = Counter()
    for code, recorded_project, count in db.execute(statement):
        (existing if recorded_project == project_id else other)[code] += count
    warnings = {}
    for code in totals:
        messages = []
        if totals[code] > 1:
            messages.append("本次录入清单有同编号")
        if existing[code]:
            messages.append(f"本项目已有 {existing[code]} 瓶同编号")
        if other[code]:
            messages.append(f"其他项目已有 {other[code]} 瓶同编号")
        warnings[code] = messages
    return [warnings[code] for code in codes]


def resolve_site(db: Session, project: Project, data: SampleInput, previous: Sample | None = None,
                 *, catalog: ReceiptCatalog | None = None):
    suggestion = recognize(db, data.original_code, project.business_type == "采测分离", data.blind,
                           lock=catalog is None, catalog=catalog.site_codes if catalog else None)
    if data.blind and data.site_id:
        raise HTTPException(status_code=422, detail="盲样不能关联点位。")
    category = data.category or suggestion["category"]
    site_id = data.site_id
    if (site_id is None and data.auto_match and suggestion["site_id"]
            and category == suggestion["category"]):
        site_id = UUID(suggestion["site_id"])
    snapshot = None
    if site_id is not None:
        site = catalog.sites.get(site_id) if catalog else db.get(
            MonitoringSite, site_id, with_for_update={"read": True}, populate_existing=True)
        retained = previous is not None and previous.site_id == site_id
        if site is None or (not site.active and not retained):
            raise HTTPException(status_code=422, detail="所选点位不存在或已停用，请选择启用的点位。")
        category = category or site.category
        if site.category != category:
            raise HTTPException(status_code=422, detail="水样类别与点位类别不一致，请核对。")
        if data.site_id is None and WATER_CODES[site.category] + site.code != suggestion["site_code"]:
            raise HTTPException(status_code=409, detail="点位刚刚变更，请重新识别。")
        snapshot = previous.site_snapshot if retained else record_view(site)
    if data.category and suggestion["category"] and data.category != suggestion["category"]:
        suggestion["status"] = "人工类别与编号建议不同，请核对"
    return category, site_id, snapshot, suggestion


def resolve_indicators(db: Session, data: SampleInput, previous: Sample | None = None, *, catalog: ReceiptCatalog | None = None):
    old_ids = [item.id for item in previous.indicators] if previous is not None else []
    old_names = {item["id"]: item["name"] for item in previous.indicator_snapshot} if previous is not None else {}
    ids = data.indicator_ids
    bottle_name = ""
    bottle_members: list[UUID] = []
    if data.bottle_id:
        bottle = catalog.bottles.get(data.bottle_id) if catalog else db.get(
            BottleCombination, data.bottle_id, with_for_update={"read": True})
        retained = previous is not None and data.bottle_id == previous.bottle_id
        if bottle is None or (not bottle.active and not retained):
            raise HTTPException(status_code=422, detail="所选分瓶组合不存在或已停用，请调整选择。")
        bottle_name = previous.bottle_name if retained else bottle.name
        if not retained:
            bottle_members = sorted(item.id for item in bottle.indicators)
            try:
                catalog.active_indicators(bottle_members) if catalog else active_indicators(db, bottle_members, [])
            except HTTPException as exc:
                raise HTTPException(status_code=422, detail="分瓶组合包含停用指标。请调整组合或清除组合后单独选择拟检指标。") from exc
    indicators = catalog.active_indicators(ids) if catalog else active_indicators(db, ids, old_ids)
    snapshot = [{"id": str(item.id), "name": old_names.get(str(item.id), item.name)} for item in indicators]
    return indicators, snapshot, bottle_name, bottle_members


def sample_values(db: Session, project: Project, data: SampleInput, previous: Sample | None = None,
                  *, catalog: ReceiptCatalog | None = None):
    category, site_id, snapshot, suggestion = resolve_site(db, project, data, previous, catalog=catalog)
    indicators, indicator_snapshot, bottle_name, bottle_members = resolve_indicators(db, data, previous, catalog=catalog)
    if (previous is not None and not data.auto_match and data.original_code == previous.original_code
            and data.blind == previous.blind and category == previous.category and site_id == previous.site_id):
        suggestion = previous.recognition
    values = {
        "original_code": data.original_code, "category": category, "site_id": site_id,
        "site_snapshot": jsonable_encoder(snapshot), "recognition": suggestion, "blind": data.blind,
        "sampled_on": data.sampled_on, "bottle_id": data.bottle_id, "bottle_name": bottle_name,
        "indicator_snapshot": indicator_snapshot, "status": previous.status if previous else "已接收",
        "notes": data.notes,
    }
    return values, indicators, bottle_members


def ready_for_review(category: str, site_id: UUID | None, blind: bool, code: str) -> bool:
    return bool(category and (site_id is not None or blind) and not EXPONENT.fullmatch(code.strip()))


def review_facts(values: dict) -> dict:
    facts = {key: values[key] for key in ("original_code", "category", "site_id", "blind", "sampled_on",
                                           "bottle_id", "bottle_name", "indicator_snapshot")}
    if site := values["site_snapshot"]:
        facts["site"] = {key: site.get(key) for key in ("name", "display_code", "region", "water_body", "location")}
    return facts


def bottle_numbers(db: Session, project_id: UUID, codes: set[str]) -> Counter:
    return Counter(dict(db.execute(select(Sample.normalized_code, func.max(Sample.bottle_no)).where(
        Sample.project_id == project_id, Sample.normalized_code.in_(codes)).group_by(Sample.normalized_code)).tuples().all()))


def preview_token(project: Project, actor: User, data: SampleInput, values: dict,
                  bottle_members: list[UUID], duplicates: list[str]) -> str:
    # A restart invalidates pending previews. Already committed requests are replayed before checking tokens.
    snapshot = jsonable_encoder({
        "project_id": project.id, "business_type": project.business_type, "actor_id": actor.id,
        "input": data, "resolved": values, "bottle_members": bottle_members, "duplicates": duplicates,
    })
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hmac.digest(PREVIEW_KEY, encoded, "sha256").hex()


def view_sample(sample: Sample, receipt: SampleReceipt, project_name: str, recorder_name: str) -> dict:
    return {
        **record_view(sample),
        "project_name": project_name, "received_at": sample.received_at or receipt.received_at,
        "received_at_override": sample.received_at,
        "receiver_id": receipt.receiver_id, "receiver_name": receipt.receiver_name,
        "recorded_by": receipt.recorded_by, "checklist_status": receipt.checklist_status,
        "recorder_name": recorder_name,
        "sender": receipt.sender, "receipt_notes": receipt.notes,
        "physical_status": "已撤销" if sample.status == "已取消" else "已接收",
        "review_status": "已核对" if sample.reviewed_at else "待核对",
    }


def find_sample(db: Session, sample_id: UUID) -> Sample:
    sample = db.get(Sample, sample_id)
    if sample is None:
        raise HTTPException(status_code=404, detail="样品不存在。")
    return sample


@router.get("")
def list_samples(
    db: DbSession, _user: ProjectUser,
    search: Annotated[str, Query(max_length=160)] = "",
    project_id: UUID | None = None, series_id: UUID | None = None, business_year: int | None = None,
    category: WaterCategory | Literal[""] | None = None, site_id: UUID | None = None,
    sampled_on: date | None = None, received_on: date | None = None,
    status: SampleStatus | None = None, unlinked: bool = False,
    physical: Literal["active", "cancelled", "all"] = "active",
    review: Literal["pending", "reviewed"] | None = None,
    checklist: Checklist | None = None, site_search: Annotated[str, Query(max_length=160)] = "",
    sampled_from: date | None = None, sampled_to: date | None = None,
    received_from: date | None = None, received_to: date | None = None,
    receipt_id: UUID | None = None,
    grouped: bool = False, group_key: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    query = select(Sample, SampleReceipt, Project.name, User.username).join(SampleReceipt, Sample.receipt_id == SampleReceipt.id).join(
        Project, Sample.project_id == Project.id
    ).join(User, SampleReceipt.recorded_by == User.id)
    received_time = func.coalesce(Sample.received_at, SampleReceipt.received_at)
    received_date = cast(func.timezone("Asia/Shanghai", received_time), Date)
    for column, value in (
        (Sample.project_id, project_id), (Project.series_id, series_id), (Project.business_year, business_year),
        (Sample.category, category), (Sample.site_id, site_id), (Sample.sampled_on, sampled_on), (Sample.status, status),
        (Sample.receipt_id, receipt_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if physical == "active" and status != "已取消":
        query = query.where(Sample.status != "已取消", Project.revoked_at.is_(None))
    elif physical == "cancelled":
        query = query.where(Sample.status == "已取消")
    if review is not None:
        query = query.where(Sample.reviewed_at.is_(None) if review == "pending" else Sample.reviewed_at.is_not(None))
    if checklist:
        query = query.where(SampleReceipt.checklist_status == checklist)
    if site_search.strip():
        word = site_search.strip()
        query = query.outerjoin(MonitoringSite, Sample.site_id == MonitoringSite.id).where(or_(
            Sample.site_snapshot["name"].as_string().icontains(word, autoescape=True),
            Sample.site_snapshot["display_code"].as_string().icontains(word, autoescape=True),
            MonitoringSite.name.icontains(word, autoescape=True),
        ))
    if search:
        query = query.where(Sample.normalized_code.contains(normalize_code(search.strip()), autoescape=True))
    if received_on is not None:
        query = query.where(received_date == received_on)
    for column, lower, upper in ((Sample.sampled_on, sampled_from, sampled_to), (received_date, received_from, received_to)):
        if lower is not None:
            query = query.where(column >= lower)
        if upper is not None:
            query = query.where(column <= upper)
    if unlinked:
        query = query.where(Sample.site_id.is_(None))
    key = func.encode(func.sha256(func.convert_to(cast(func.jsonb_build_array(
        Sample.project_id, Sample.normalized_code, Sample.receipt_id, received_time, Sample.sampled_on, Sample.category,
        Sample.site_id, Sample.site_snapshot, Sample.bottle_id, Sample.bottle_name, Sample.indicator_snapshot,
        Sample.blind, Sample.notes, Sample.status == "已取消", Sample.reviewed_at.is_not(None),
    ), Text), "UTF8")), "hex")
    if group_key:
        query = query.where(key == group_key)
    groups = {}
    if grouped:
        ranked = query.with_only_columns(Sample.id.label("sample_id"), key.label("group_key"),
                                         received_time.label("time"),
                                         func.count().over(partition_by=key).label("size"),
                                         func.row_number().over(partition_by=key, order_by=Sample.bottle_no).label("position")).subquery()
        matches = select(ranked).where(ranked.c.position == 1)
        total = db.scalar(select(func.count()).select_from(matches.subquery()))
        selected = db.execute(matches.order_by(ranked.c.time.desc(), ranked.c.sample_id).offset(offset).limit(limit))
        groups = {row.sample_id: {"group_key": row.group_key, "group_count": row.size} for row in selected}
        page = query.where(Sample.id.in_(groups))
    else:
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        page = query.order_by(received_time.desc(), Sample.created_at.desc(), Sample.id).offset(offset).limit(limit)
    records = list(db.execute(page.order_by(received_time.desc(), Sample.id)))
    plans = sample_plans(db, [row[0].id for row in records])
    return {"total": total, "rows": [{**view_sample(sample, receipt, name, recorder),
                                      **groups.get(sample.id, {}), **plans[sample.id]}
                                    for sample, receipt, name, recorder in records]}


def sample_plans(db: Session, ids: list[UUID]) -> dict:
    result = {sample_id: {"current_tasks": [], "additional_tasks": [], "cancelled_tasks": []} for sample_id in ids}
    for sample_id, task_id, name, source, cancelled in db.execute(select(
        DetectionTask.sample_id, DetectionTask.id, DetectionTask.indicator_name, DetectionTask.source, DetectionTask.cancelled
    ).where(DetectionTask.sample_id.in_(ids)).order_by(DetectionTask.indicator_name, DetectionTask.id)):
        item = {"id": task_id, "name": name, "source": source}
        if cancelled:
            result[sample_id]["cancelled_tasks"].append(item)
        else:
            result[sample_id]["current_tasks"].append(item)
            if source == "additional":
                result[sample_id]["additional_tasks"].append(item)
    return result


@router.get("/receivers")
def receivers(db: DbSession, _user: ProjectUser) -> list[dict]:
    return [{"id": user.id, "name": user.full_name or user.username}
            for user in db.scalars(select(User).order_by(User.full_name, User.username))]


@router.get("/{sample_id}")
def sample_detail(sample_id: UUID, db: DbSession, _user: ProjectUser) -> dict:
    sample = find_sample(db, sample_id)
    project = find_project(db, sample.project_id)
    receipt = db.get(SampleReceipt, sample.receipt_id)
    history = [{"action": change.action, "at": change.changed_at, "actor": actor.full_name or actor.username,
                "changes": change.changes}
               for change, actor in db.execute(select(ReferenceChange, User).join(User, User.id == ReferenceChange.actor_id)
                                               .where(ReferenceChange.resource == "samples",
                                                      ReferenceChange.record_id == sample_id)
                                               .order_by(ReferenceChange.changed_at.desc()))]
    reviewer = db.get(User, sample.reviewed_by) if sample.reviewed_by else None
    return {**view_sample(sample, receipt, project.name, db.get(User, receipt.recorded_by).username),
            **sample_plans(db, [sample_id])[sample_id], "history": history,
            "project_revoked": bool(project.revoked_at), "reviewer_name": (reviewer.full_name or reviewer.username) if reviewer else ""}


PASTE_HEADERS = {
    "原始瓶身编号": "original_code", "瓶身编号": "original_code", "瓶数": "quantity",
    "水样类别": "category", "点位代码": "site", "单独接收时间": "received_at",
    "采样日期": "sampled_on", "分瓶组合": "bottle", "拟检指标": "indicators", "备注": "notes",
}


@router.post("/projects/{project_id}/paste", dependencies=write)
def paste(project_id: UUID, data: PasteInput, db: DbSession, _user: ProjectUser) -> list[dict]:
    find_project(db, project_id)
    reader = csv.reader(StringIO(data.text, newline=""), delimiter="\t", strict=True)
    try:
        rows = [(reader.line_num, cells) for cells in reader if any(value.strip() for value in cells)]
    except csv.Error:
        raise HTTPException(status_code=422, detail=f"第 {reader.line_num} 行的表格引号格式无效。") from None
    if not rows:
        raise HTTPException(status_code=422, detail="请粘贴至少一个瓶身编号。")
    headers = [cell.strip() for cell in rows[0][1]]
    if "原始瓶身编号" in headers or "瓶身编号" in headers:
        if not set(headers).issubset(PASTE_HEADERS):
            raise HTTPException(status_code=422, detail="扩展表头有未知或重复的列，请使用页面提供的表头。")
        fields = [PASTE_HEADERS[label] for label in headers]
        if len(set(fields)) != len(fields):
            raise HTTPException(status_code=422, detail="粘贴表头包含重复的业务列。")
        rows = rows[1:]
    else:
        fields = ["original_code"]
    if not 1 <= len(rows) <= MAX_BOTTLES:
        raise HTTPException(status_code=422, detail=f"每次粘贴须包含 1 至 {MAX_BOTTLES} 瓶。")
    sites = {normalize_code(WATER_CODES[site.category] + site.code): site for site in db.scalars(
        select(MonitoringSite).where(MonitoringSite.active)
    )} if "site" in fields else {}
    bottles = {item.name: item.id for item in db.scalars(select(BottleCombination).where(BottleCombination.active))} if "bottle" in fields else {}
    indicators = {item.name: item.id for item in db.scalars(select(Indicator).where(Indicator.active))} if "indicators" in fields else {}
    drafts = []
    for line, cells in rows:
        if len(cells) != len(fields):
            raise HTTPException(status_code=422, detail=f"第 {line} 行列数不符，多列格式请使用扩展表头并保留空列。")
        values = {key: cell if key == "original_code" else cell.strip()
                  for key, cell in zip(fields, cells, strict=True) if cell.strip()}
        try:
            quantity_text = values.pop("quantity", "")
            if "quantity" in fields and (len(quantity_text) > 4 or not quantity_text.isascii() or not quantity_text.isdecimal()
                                         or not 1 <= int(quantity_text) <= MAX_BOTTLES):
                raise HTTPException(status_code=422, detail=f"第 {line} 行瓶数须为 1 至 {MAX_BOTTLES} 的正整数。")
            if code := values.pop("site", None):
                if code == "留空":
                    values.update(site_id=None, auto_match=False)
                else:
                    site = sites[normalize_code(code)]
                    values["site_id"] = site.id
                    values.setdefault("category", site.category)
            if name := values.pop("bottle", None):
                values["bottle_id"] = None if name == "留空" else bottles[name]
            if names := values.pop("indicators", None):
                values["indicator_ids"] = [] if names == "留空" else [indicators[name.strip()] for name in names.split("、")]
            if values.get("sampled_on") == "留空":
                values["sampled_on"] = None
            if clock := values.get("received_at"):
                if len(clock) < 16:
                    raise ValueError("接收时间须含日期和时分。")
                stamp = datetime.fromisoformat(clock)
                values["received_at"] = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone(timedelta(hours=8)))
            if values.get("notes") == "留空":
                values["notes"] = ""
            draft = SampleInput.model_validate(values).model_dump(exclude_unset=True)
            if "quantity" in fields:
                draft["quantity"] = int(quantity_text)
            drafts.append(draft)
        except KeyError:
            raise HTTPException(status_code=422, detail=f"第 {line} 行含无法匹配的启用点位、组合或指标，请核对名称或代码。") from None
        except (ValueError, ValidationError):
            raise HTTPException(status_code=422, detail=f"第 {line} 行格式有误。日期请用 YYYY-MM-DD，接收时间需含时和分。") from None
    if sum(draft.get("quantity", 1) for draft in drafts) > MAX_BOTTLES:
        raise HTTPException(status_code=422, detail=f"累计瓶数超过 {MAX_BOTTLES}，请核对清单。")
    return drafts


@router.post("/projects/{project_id}/preview", dependencies=write)
def preview(project_id: UUID, data: BatchPreview, db: DbSession, actor: ProjectUser) -> list[dict]:
    project = find_project(db, project_id)
    if project.revoked_at:
        raise HTTPException(status_code=409, detail="项目已撤销，不能接收样品。")
    warnings = duplicate_warnings(db, project_id, [row.original_code for row in data.samples])
    catalog = ReceiptCatalog.load(db, data.samples, lock=False)
    result = []
    for row, duplicate in zip(data.samples, warnings, strict=True):
        try:
            values, _, members = sample_values(db, project, row, catalog=catalog)
            snapshot = values["site_snapshot"]
            result.append({**values["recognition"], "actual_category": values["category"], "actual_site_id": values["site_id"],
                           "actual_site_name": snapshot["name"] if snapshot else "",
                           "actual_site_code": snapshot["display_code"] if snapshot else "",
                           "bottle_name": values["bottle_name"],
                           "indicator_names": [item["name"] for item in values["indicator_snapshot"]],
                           "review_ready": ready_for_review(values["category"], values["site_id"], row.blind, row.original_code),
                           "review_key": sha256(json.dumps(jsonable_encoder({
                               **review_facts(values), "bottle_members": members,
                           }), sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                           "preview_token": preview_token(project, actor, row, values, members, duplicate),
                           "duplicates": duplicate, "error": ""})
        except HTTPException as exc:
            result.append({"duplicates": duplicate, "error": exc.detail})
    return result


@router.post("/projects/{project_id}/receipts", dependencies=write, status_code=201)
def receive(project_id: UUID, data: ReceiptInput, db: DbSession, actor: ProjectUser) -> dict:
    project = find_project(db, project_id, lock=True, allow_revoked=True)
    digest = sha256(data.model_dump_json(exclude={"request_id", "confirm_duplicates", "preview_tokens"}).encode()).hexdigest()
    previous = db.get(SampleReceipt, data.request_id)
    if previous is not None:
        if previous.project_id != project_id or previous.recorded_by != actor.id or previous.request_digest != digest:
            raise HTTPException(status_code=409, detail="接收请求标识已被另一份清单使用，请核对已有接收记录。")
        return {"receipt_id": previous.id, "count": db.scalar(select(func.count()).where(Sample.receipt_id == previous.id))}

    if project.revoked_at:
        raise HTTPException(status_code=409, detail="项目已撤销，不能接收样品。")
    if len(data.preview_tokens) != len(data.samples):
        raise HTTPException(status_code=409, detail="请重新预览并核对整份清单后再接收。")
    warnings = duplicate_warnings(db, project_id, [row.original_code for row in data.samples])
    if any(warnings) and not data.confirm_duplicates:
        raise HTTPException(status_code=409, detail="存在相同瓶身编号。请核对预览并确认确属不同物理瓶。")
    receiver = db.get(User, data.receiver_id) if data.receiver_id is not None else actor
    if receiver is None:
        raise HTTPException(status_code=422, detail="指定接收人员不存在。")
    catalog = ReceiptCatalog.load(db, data.samples, lock=True)
    numbers = bottle_numbers(db, project_id, {normalize_code(row.original_code) for row in data.samples})
    reviewed_time = now()
    receipt = SampleReceipt(
        id=data.request_id, project_id=project_id, received_at=data.received_at or now(),
        receiver_id=receiver.id, receiver_name=receiver.full_name or receiver.username,
        recorded_by=actor.id, sender=data.sender, notes=data.notes, checklist_status=data.checklist_status,
        request_digest=digest,
    )
    db.add(receipt)
    try:
        db.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(status_code=409, detail="接收请求标识已被使用，请重新核对接收记录。") from None
        raise
    for line, (row, token, duplicate) in enumerate(zip(data.samples, data.preview_tokens, warnings, strict=True), 1):
        try:
            values, indicators, members = sample_values(db, project, row, catalog=catalog)
        except HTTPException as exc:
            raise HTTPException(status_code=409, detail=f"第 {line} 瓶：{exc.detail} 请重新预览并核对。") from None
        if not hmac.compare_digest(token, preview_token(project, actor, row, values, members, duplicate)):
            raise HTTPException(status_code=409, detail=f"第 {line} 瓶的预览结果已变化，请重新预览并核对。")
        code = normalize_code(row.original_code)
        numbers[code] += 1
        reviewed = row.reviewed and ready_for_review(values["category"], values["site_id"], row.blind, row.original_code)
        sample = Sample(id=uuid4(), project_id=project_id, receipt_id=receipt.id, updated_by=actor.id,
                        received_at=row.received_at, bottle_no=numbers[code],
                        reviewed_at=reviewed_time if reviewed else None,
                        reviewed_by=actor.id if reviewed else None, **values)
        sample.indicators = indicators
        db.add(sample)
        audit(db, "samples", sample.id, actor, "receive", {},
              {**values, "received_at": row.received_at, "receipt_id": receipt.id, "bottle_no": sample.bottle_no,
               "reviewed_at": sample.reviewed_at, "reviewed_by": sample.reviewed_by})
    audit(db, "sample_receipts", receipt.id, actor, "receive", {},
          {key: getattr(receipt, key) for key in ("project_id", "received_at", "receiver_id", "receiver_name",
                                                 "sender", "notes", "checklist_status")})
    invalidate_scopes(db, project_id)
    db.commit()
    return {"receipt_id": receipt.id, "count": len(data.samples)}


@router.patch("/receipts/{receipt_id}/checklist", dependencies=write)
def update_checklist(receipt_id: UUID, data: ChecklistInput, db: DbSession, actor: ProjectUser) -> dict:
    receipt = db.get(SampleReceipt, receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="接收记录不存在。")
    find_project(db, receipt.project_id, lock=True)
    db.refresh(receipt, with_for_update=True)
    audit(db, "sample_receipts", receipt.id, actor, "checklist",
          {"checklist_status": receipt.checklist_status}, data.model_dump())
    receipt.checklist_status = data.checklist_status
    db.commit()
    return data.model_dump()


@router.get("/projects/{project_id}/batches")
def receipt_batches(project_id: UUID, db: DbSession, _actor: ProjectUser,
                    offset: Annotated[int, Query(ge=0)] = 0, receipt_id: UUID | None = None) -> dict:
    find_project(db, project_id)
    conditions = [SampleReceipt.project_id == project_id]
    if receipt_id:
        conditions.append(SampleReceipt.id == receipt_id)
    receipts = list(db.scalars(select(SampleReceipt).where(*conditions)
                               .order_by(SampleReceipt.received_at.desc(), SampleReceipt.id).offset(offset).limit(30)))
    counts = {key: (total, pending) for key, total, pending in db.execute(select(
        Sample.receipt_id, func.count().filter(Sample.status != "已取消"),
        func.count().filter(Sample.status != "已取消", Sample.reviewed_at.is_(None)),
    ).where(Sample.receipt_id.in_([row.id for row in receipts])).group_by(Sample.receipt_id))}
    return {"total": db.scalar(select(func.count()).select_from(SampleReceipt).where(*conditions)),
            "rows": [{"id": row.id, "receiver_name": row.receiver_name, "received_at": row.received_at,
                      "sender": row.sender, "checklist_status": row.checklist_status,
                      "bottles": counts.get(row.id, (0, 0))[0], "pending": counts.get(row.id, (0, 0))[1]} for row in receipts]}


@router.post("/projects/{project_id}/review", dependencies=write)
def review_samples(project_id: UUID, data: ReviewInput, db: DbSession, actor: ProjectUser) -> dict:
    find_project(db, project_id, lock=True)
    if bool(data.receipt_id) == bool(data.sample_ids):
        raise HTTPException(status_code=422, detail="请选择具体物理瓶或一个接收批次。")
    ids = set(data.sample_ids)
    statement = select(Sample).where(Sample.project_id == project_id)
    if data.receipt_id:
        receipt = db.get(SampleReceipt, data.receipt_id)
        if receipt is None or receipt.project_id != project_id:
            raise HTTPException(status_code=404, detail="本项目没有该接收批次。")
        statement = statement.where(Sample.receipt_id == receipt.id, Sample.status != "已取消")
    else:
        statement = statement.where(Sample.id.in_(ids))
    samples = list(db.scalars(statement.order_by(Sample.id).with_for_update()))
    if not data.receipt_id and len(samples) != len(ids):
        raise HTTPException(status_code=422, detail="所选样品包含其他项目或不存在的记录。")
    pending = [row for row in samples if not row.reviewed_at]
    sites = catalogs(db, MonitoringSite, {row.site_id for row in pending if row.site_id}, lock=True)
    for row in pending:
        if (row.status == "已取消" or not ready_for_review(row.category, row.site_id, row.blind, row.original_code)
                or (row.site_id and (row.site_id not in sites or not sites[row.site_id].active))):
            raise HTTPException(status_code=409, detail=f"{row.normalized_code} 第 {row.bottle_no} 瓶资料未齐或已撤销，请先核对。")
    stamp = now()
    for row in pending:
        row.reviewed_at, row.reviewed_by = stamp, actor.id
        audit(db, "samples", row.id, actor, "review", {}, {"reviewed_at": stamp, "reviewed_by": actor.id})
    if pending:
        invalidate_scopes(db, project_id)
    db.commit()
    return {"reviewed": len(pending)}


@router.put("/{sample_id}", dependencies=write)
def edit_sample(sample_id: UUID, data: SampleEdit, db: DbSession, actor: ProjectUser) -> dict:
    sample = find_sample(db, sample_id)
    project = find_project(db, sample.project_id, lock=True)
    db.refresh(sample, with_for_update=True)
    if sample.status == "已取消":
        raise HTTPException(status_code=409, detail="已取消的样品不可编辑。")
    if (sample.normalized_code != normalize_code(data.original_code) and duplicate_warnings(db, project.id, [data.original_code], sample.id)[0]
            and not data.confirm_duplicates):
        raise HTTPException(status_code=409, detail="已有同编号样品，请核对并确认是不同物理瓶。")
    values, indicators, _ = sample_values(db, project, data, sample)
    values["received_at"] = data.received_at
    old = {key: getattr(sample, key) for key in values}
    changed_site = old["site_id"] != values["site_id"]
    changed_category = old["category"] != values["category"]
    locked_identity = (
        normalize_code(old["original_code"]) != normalize_code(values["original_code"])
        or any(old[key] != values[key] for key in ("blind", "bottle_id"))
        or (changed_site and old["site_id"] is not None)
        or (changed_category and bool(old["category"]))
        or {row["id"] for row in old["indicator_snapshot"]} != {row["id"] for row in values["indicator_snapshot"]}
    )
    if locked_identity or changed_category:
        related = select(DetectionTask.id).where(DetectionTask.sample_id == sample.id)
        if locked_identity and db.scalar(select(related.exists())):
            raise HTTPException(status_code=409, detail="样品已有检测任务历史，编号、类别、点位、盲样、组合及接收拟检指标须保留。追加指标请到检测任务页；不同样品请先处理任务和原样品再重新接收。")
        if changed_category:
            declared = db.scalars(select(MethodVersion.sample_categories).join(
                DetectionTask, DetectionTask.method_id == MethodVersion.id
            ).where(DetectionTask.sample_id == sample.id, DetectionTask.cancelled.is_(False))).all()
            if any(categories and values["category"] and values["category"] not in categories for categories in declared):
                raise HTTPException(status_code=409, detail="补充的水样类别与已有检测任务的方法不一致，请先核对并调整所选方法。")
    if sample.normalized_code != normalize_code(values["original_code"]):
        key = normalize_code(values["original_code"])
        values["bottle_no"] = bottle_numbers(db, project.id, {key})[key] + 1
        old["bottle_no"] = sample.bottle_no
    receipt = db.get(SampleReceipt, sample.receipt_id)
    changed_review_facts = (review_facts(old) != review_facts(values)
                            or (sample.received_at or receipt.received_at) != (data.received_at or receipt.received_at))
    if changed_review_facts or data.reviewed:
        reviewed = data.reviewed and ready_for_review(values["category"], values["site_id"], values["blind"], values["original_code"])
        old.update(reviewed_at=sample.reviewed_at, reviewed_by=sample.reviewed_by)
        values.update(reviewed_at=now() if reviewed else None, reviewed_by=actor.id if reviewed else None)
    for key, value in values.items():
        setattr(sample, key, value)
    sample.indicators = indicators
    if any(old[key] != value for key, value in values.items()):
        sample.updated_by = actor.id
        sample.updated_at = now()
        audit(db, "samples", sample.id, actor, "edit", old, {**values, "reason": data.reason})
        if old.get("reviewed_at") != values.get("reviewed_at") or changed_category or changed_site:
            invalidate_scopes(db, project.id)
    db.commit()
    return view_sample(sample, receipt, project.name, db.get(User, receipt.recorded_by).username)


@router.patch("/{sample_id}/cancel", dependencies=write)
def cancel_sample(sample_id: UUID, data: CancelInput, db: DbSession, actor: ProjectUser) -> dict:
    sample = find_sample(db, sample_id)
    find_project(db, sample.project_id, lock=True)
    db.refresh(sample, with_for_update=True)
    if sample.status == "已取消":
        raise HTTPException(status_code=409, detail="样品已取消。")
    if db.scalar(select(select(DetectionTask.id).where(DetectionTask.sample_id == sample_id,
                                                     DetectionTask.cancelled.is_(False)).exists())):
        raise HTTPException(status_code=409, detail="样品仍有未取消的检测任务，请先处理关联任务再取消样品。")
    audit(db, "samples", sample.id, actor, "cancel", {"status": sample.status},
          {"status": "已取消", "cancel_reason": data.reason})
    sample.status = "已取消"
    sample.cancel_reason = data.reason
    sample.updated_by = actor.id
    sample.updated_at = now()
    invalidate_scopes(db, sample.project_id)
    db.commit()
    return {"status": sample.status}

"""Physical bottle registration and receipt audit."""
import csv
import hmac
import json
from collections import Counter
from datetime import date
from hashlib import sha256
from io import StringIO
from secrets import token_bytes
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, Field, StringConstraints, ValidationError, field_validator
from sqlalchemy import Date, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import ProjectUser, same_origin
from .db import DbSession
from .models import (
    BottleCombination, DetectionTask, Indicator, MethodVersion, MonitoringSite, Project, Sample, SampleReceipt, User, WATER_CODES,
    WaterCategory, now,
)
from .projects import find_project
from .reference import Note, OptionalName, StrictInput, active_indicators, audit, record_view
from .sample_labels import recognize
from .tasks import invalidate_scopes

router = APIRouter(prefix="/samples", tags=["样品接收"])
write = [Depends(same_origin)]
OriginalCode = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^[^\x00\r\n]*$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$")]
Checklist = Literal["未收到", "待核对", "已核对"]
SampleStatus = Literal["已接收", "待核对", "已取消"]
PreviewToken = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PREVIEW_KEY = token_bytes(32)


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
    samples: list[SampleInput] = Field(min_length=1, max_length=500)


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
    preview_tokens: list[PreviewToken] = Field(default_factory=list, max_length=500)


class ChecklistInput(StrictInput):
    checklist_status: Checklist


class CancelInput(StrictInput):
    reason: Reason


def duplicate_warnings(db: Session, project_id: UUID, codes: list[str], ignore: UUID | None = None) -> list[list[str]]:
    totals = Counter(codes)
    statement = select(Sample.original_code, Sample.project_id, func.count()).where(
        Sample.original_code.in_(totals), Sample.status != "已取消",
    ).group_by(Sample.original_code, Sample.project_id)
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


def resolve_site(db: Session, project: Project, data: SampleInput, previous: Sample | None = None, *, lock: bool = True):
    suggestion = recognize(db, data.original_code, project.business_type == "采测分离", data.blind, lock=lock)
    if data.blind and data.site_id:
        raise HTTPException(status_code=422, detail="盲样不能关联点位。")
    category = data.category or suggestion["category"]
    site_id = data.site_id
    if (site_id is None and data.auto_match and suggestion["site_id"]
            and category == suggestion["category"]):
        site_id = UUID(suggestion["site_id"])
    snapshot = None
    if site_id is not None:
        site = db.get(MonitoringSite, site_id, with_for_update={"read": True} if lock else None, populate_existing=True)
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


def resolve_indicators(db: Session, data: SampleInput, previous: Sample | None = None):
    old_ids = [item.id for item in previous.indicators] if previous is not None else []
    old_names = {item["id"]: item["name"] for item in previous.indicator_snapshot} if previous is not None else {}
    ids = data.indicator_ids
    bottle_name = ""
    bottle_members: list[UUID] = []
    if data.bottle_id:
        bottle = db.get(BottleCombination, data.bottle_id, with_for_update={"read": True})
        retained = previous is not None and data.bottle_id == previous.bottle_id
        if bottle is None or (not bottle.active and not retained):
            raise HTTPException(status_code=422, detail="所选分瓶组合不存在或已停用，请调整选择。")
        bottle_name = previous.bottle_name if retained else bottle.name
        if not retained:
            bottle_members = sorted(item.id for item in bottle.indicators)
            try:
                active_indicators(db, bottle_members, [])
            except HTTPException as exc:
                raise HTTPException(status_code=422, detail="分瓶组合包含停用指标。请调整组合或清除组合后单独选择拟检指标。") from exc
    indicators = active_indicators(db, ids, old_ids)
    snapshot = [{"id": str(item.id), "name": old_names.get(str(item.id), item.name)} for item in indicators]
    return indicators, snapshot, bottle_name, bottle_members


def sample_values(db: Session, project: Project, data: SampleInput, previous: Sample | None = None, *, lock_site: bool = True):
    category, site_id, snapshot, suggestion = resolve_site(db, project, data, previous, lock=lock_site)
    indicators, indicator_snapshot, bottle_name, bottle_members = resolve_indicators(db, data, previous)
    confirmed = category and (data.reviewed or (site_id is not None and str(site_id) == suggestion["site_id"]
                                                and suggestion["status"] == "点位已匹配"))
    if (previous is not None and not data.auto_match and data.original_code == previous.original_code
            and data.blind == previous.blind and category == previous.category and site_id == previous.site_id):
        suggestion = previous.recognition
        confirmed = category and data.reviewed
    values = {
        "original_code": data.original_code, "category": category, "site_id": site_id,
        "site_snapshot": jsonable_encoder(snapshot), "recognition": suggestion, "blind": data.blind,
        "sampled_on": data.sampled_on, "bottle_id": data.bottle_id, "bottle_name": bottle_name,
        "indicator_snapshot": indicator_snapshot, "status": "已接收" if confirmed else "待核对",
        "notes": data.notes,
    }
    return values, indicators, bottle_members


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
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict:
    query = select(Sample, SampleReceipt, Project.name, User.username).join(SampleReceipt, Sample.receipt_id == SampleReceipt.id).join(
        Project, Sample.project_id == Project.id
    ).join(User, SampleReceipt.recorded_by == User.id)
    for column, value in (
        (Sample.project_id, project_id), (Project.series_id, series_id), (Project.business_year, business_year),
        (Sample.category, category), (Sample.site_id, site_id), (Sample.sampled_on, sampled_on), (Sample.status, status),
    ):
        if value is not None:
            query = query.where(column == value)
    if search:
        query = query.where(Sample.original_code.icontains(search.strip(), autoescape=True))
    if received_on is not None:
        query = query.where(cast(func.timezone("Asia/Shanghai", func.coalesce(Sample.received_at, SampleReceipt.received_at)), Date) == received_on)
    if unlinked:
        query = query.where(Sample.site_id.is_(None))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    page = query.order_by(func.coalesce(Sample.received_at, SampleReceipt.received_at).desc(), Sample.created_at.desc(), Sample.id).offset(offset).limit(limit)
    return {"total": total, "rows": [view_sample(sample, receipt, name, recorder)
                                    for sample, receipt, name, recorder in db.execute(page)]}


@router.get("/receivers")
def receivers(db: DbSession, _user: ProjectUser) -> list[dict]:
    return [{"id": user.id, "name": user.full_name or user.username}
            for user in db.scalars(select(User).order_by(User.full_name, User.username))]


@router.get("/{sample_id}")
def sample_detail(sample_id: UUID, db: DbSession, _user: ProjectUser) -> dict:
    sample = find_sample(db, sample_id)
    project = find_project(db, sample.project_id)
    receipt = db.get(SampleReceipt, sample.receipt_id)
    return view_sample(sample, receipt, project.name, db.get(User, receipt.recorded_by).username)


PASTE_HEADERS = {
    "原始瓶身编号": "original_code", "水样类别": "category", "点位代码": "site",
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
    if "原始瓶身编号" in headers:
        if len(headers) != len(set(headers)) or not set(headers).issubset(PASTE_HEADERS):
            raise HTTPException(status_code=422, detail="扩展表头有未知或重复的列，请使用页面提供的表头。")
        fields = [PASTE_HEADERS[label] for label in headers]
        rows = rows[1:]
    else:
        fields = ["original_code"]
    if not 1 <= len(rows) <= 500:
        raise HTTPException(status_code=422, detail="每次粘贴须包含 1 至 500 瓶。")
    sites = {WATER_CODES[site.category] + site.code: site for site in db.scalars(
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
            if code := values.pop("site", None):
                site = sites[code]
                values["site_id"] = site.id
                values.setdefault("category", site.category)
            if name := values.pop("bottle", None):
                values["bottle_id"] = bottles[name]
            if names := values.pop("indicators", None):
                values["indicator_ids"] = [indicators[name.strip()] for name in names.split("、")]
            drafts.append(SampleInput.model_validate(values).model_dump(exclude_unset=True))
        except KeyError:
            raise HTTPException(status_code=422, detail=f"第 {line} 行含无法匹配的启用点位、组合或指标，请核对名称或代码。") from None
        except ValidationError:
            raise HTTPException(status_code=422, detail=f"第 {line} 行编号、类别或日期格式有误，采样日期请用 YYYY-MM-DD。") from None
    return drafts


@router.post("/projects/{project_id}/preview", dependencies=write)
def preview(project_id: UUID, data: BatchPreview, db: DbSession, actor: ProjectUser) -> list[dict]:
    project = find_project(db, project_id)
    warnings = duplicate_warnings(db, project_id, [row.original_code for row in data.samples])
    result = []
    for row, duplicate in zip(data.samples, warnings, strict=True):
        try:
            values, _, members = sample_values(db, project, row, lock_site=False)
            snapshot = values["site_snapshot"]
            result.append({**values["recognition"], "actual_category": values["category"], "actual_site_id": values["site_id"],
                           "actual_site_name": snapshot["name"] if snapshot else "",
                           "actual_site_code": snapshot["display_code"] if snapshot else "",
                           "bottle_name": values["bottle_name"],
                           "indicator_names": [item["name"] for item in values["indicator_snapshot"]],
                           "preview_token": preview_token(project, actor, row, values, members, duplicate),
                           "duplicates": duplicate, "error": ""})
        except HTTPException as exc:
            result.append({"duplicates": duplicate, "error": exc.detail})
    return result


@router.post("/projects/{project_id}/receipts", dependencies=write, status_code=201)
def receive(project_id: UUID, data: ReceiptInput, db: DbSession, actor: ProjectUser) -> dict:
    project = find_project(db, project_id, lock=True)
    digest = sha256(data.model_dump_json(exclude={"request_id", "confirm_duplicates", "preview_tokens"}).encode()).hexdigest()
    previous = db.get(SampleReceipt, data.request_id)
    if previous is not None:
        if previous.project_id != project_id or previous.recorded_by != actor.id or previous.request_digest != digest:
            raise HTTPException(status_code=409, detail="接收请求标识已被另一份清单使用，请核对已有接收记录。")
        return {"receipt_id": previous.id, "count": db.scalar(select(func.count()).where(Sample.receipt_id == previous.id))}

    if len(data.preview_tokens) != len(data.samples):
        raise HTTPException(status_code=409, detail="请重新预览并核对整份清单后再接收。")
    warnings = duplicate_warnings(db, project_id, [row.original_code for row in data.samples])
    if any(warnings) and not data.confirm_duplicates:
        raise HTTPException(status_code=409, detail="存在相同瓶身编号。请核对预览并确认确属不同物理瓶。")
    receiver = db.get(User, data.receiver_id) if data.receiver_id is not None else actor
    if receiver is None:
        raise HTTPException(status_code=422, detail="指定接收人员不存在。")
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
            values, indicators, members = sample_values(db, project, row)
        except HTTPException as exc:
            raise HTTPException(status_code=409, detail=f"第 {line} 瓶：{exc.detail} 请重新预览并核对。") from None
        if not hmac.compare_digest(token, preview_token(project, actor, row, values, members, duplicate)):
            raise HTTPException(status_code=409, detail=f"第 {line} 瓶的预览结果已变化，请重新预览并核对。")
        sample = Sample(id=uuid4(), project_id=project_id, receipt_id=receipt.id, updated_by=actor.id,
                        received_at=row.received_at, **values)
        sample.indicators = indicators
        db.add(sample)
        audit(db, "samples", sample.id, actor, "receive", {},
              {**values, "received_at": row.received_at, "receipt_id": receipt.id})
    audit(db, "sample_receipts", receipt.id, actor, "receive", {},
          {key: getattr(receipt, key) for key in ("project_id", "received_at", "receiver_id", "receiver_name",
                                                 "sender", "notes", "checklist_status")})
    invalidate_scopes(db, project_id)
    db.commit()
    return {"receipt_id": receipt.id, "count": len(data.samples)}


@router.patch("/receipts/{receipt_id}/checklist", dependencies=write)
def update_checklist(receipt_id: UUID, data: ChecklistInput, db: DbSession, actor: ProjectUser) -> dict:
    receipt = db.get(SampleReceipt, receipt_id, with_for_update=True)
    if receipt is None:
        raise HTTPException(status_code=404, detail="接收记录不存在。")
    audit(db, "sample_receipts", receipt.id, actor, "checklist",
          {"checklist_status": receipt.checklist_status}, data.model_dump())
    receipt.checklist_status = data.checklist_status
    db.commit()
    return data.model_dump()


@router.put("/{sample_id}", dependencies=write)
def edit_sample(sample_id: UUID, data: SampleEdit, db: DbSession, actor: ProjectUser) -> dict:
    sample = find_sample(db, sample_id)
    project = find_project(db, sample.project_id, lock=True)
    db.refresh(sample, with_for_update=True)
    if sample.status == "已取消":
        raise HTTPException(status_code=409, detail="已取消的样品不可编辑。")
    if (sample.original_code != data.original_code and duplicate_warnings(db, project.id, [data.original_code], sample.id)[0]
            and not data.confirm_duplicates):
        raise HTTPException(status_code=409, detail="已有同编号样品，请核对并确认是不同物理瓶。")
    values, indicators, _ = sample_values(db, project, data, sample)
    values["received_at"] = data.received_at
    old = {key: getattr(sample, key) for key in values}
    changed_site = old["site_id"] != values["site_id"]
    changed_category = old["category"] != values["category"]
    locked_identity = (
        any(old[key] != values[key] for key in ("original_code", "blind", "bottle_id"))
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
    for key, value in values.items():
        setattr(sample, key, value)
    sample.indicators = indicators
    if any(old[key] != value for key, value in values.items()):
        sample.updated_by = actor.id
        sample.updated_at = now()
        audit(db, "samples", sample.id, actor, "edit", old, {**values, "reason": data.reason})
        if old["status"] != values["status"] or changed_category or changed_site:
            invalidate_scopes(db, project.id)
    db.commit()
    receipt = db.get(SampleReceipt, sample.receipt_id)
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

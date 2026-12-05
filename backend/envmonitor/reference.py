import csv
from collections import Counter
from io import StringIO
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .auth import current_user, same_origin
from .db import DbSession
from .models import (
    BottleCombination, Department, Equipment, Indicator, MethodVersion,
    MonitoringSite, ReferenceChange, Role, User, WaterCategory,
)

router = APIRouter(tags=["基础资料"])
UserAccount = Annotated[User, Depends(current_user)]
write = [Depends(same_origin)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]*$")]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]*$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100, pattern=r"^[^\x00]*$")]
RequiredShort = Annotated[Short, Field(min_length=1)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")]

DUPLICATES = {
    "uq_department_name": "该科室名称已存在。",
    "uq_site_category_code": "该水样类别下已有同编号的点位（含停用记录）。",
    "uq_indicator_name": "该指标名称已存在。",
    "uq_method_version": "该指标下相同标准编号和版本已存在。",
    "uq_bottle_name": "该分瓶组合名称已存在。",
    "uq_equipment_code": "该设备管理编号已存在（含停用记录）。",
}


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NamedInput(StrictInput):
    name: Name
    notes: Note = ""


class SiteInput(NamedInput):
    category: WaterCategory
    code: Code


class MethodDetails(StrictInput):
    sample_category: WaterCategory | Literal[""] = ""
    notes: Note = ""


class MethodInput(MethodDetails):
    name: Name
    indicator_id: UUID
    standard_no: RequiredShort
    version: Annotated[Code, Field(max_length=60)]


class EquipmentInput(NamedInput):
    code: Code
    model: RequiredShort
    category: RequiredShort
    manufacturer: Short = ""
    serial_no: Short = ""
    location: Short = ""


class BottleInput(NamedInput):
    indicator_ids: list[UUID] = Field(min_length=1, max_length=200)


class StatusInput(StrictInput):
    active: bool


class ProfileInput(StrictInput):
    full_name: Short = ""
    personnel_no: Annotated[Short, Field(max_length=60)] = ""
    department_id: UUID | None = None
    position: Short = ""
    favorite_indicator_ids: list[UUID] = Field(default_factory=list, max_length=200)


class PastedSites(StrictInput):
    text: str = Field(min_length=1, max_length=350_000)


class PreviewRow(BaseModel):
    line: int
    category: str = ""
    code: str = ""
    name: str = ""
    notes: str = ""
    errors: list[str] = Field(default_factory=list)


def admin_user(user: UserAccount) -> User:
    if user.role != Role.ADMIN:
        raise HTTPException(status_code=403, detail="仅管理员可以维护公共基础资料。")
    return user


Administrator = Annotated[User, Depends(admin_user)]


def save_changes(db: Session, *, flush: bool = False) -> None:
    try:
        if flush:
            db.flush()
        else:
            db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint in DUPLICATES:
            raise HTTPException(status_code=409, detail=DUPLICATES[constraint]) from None
        raise


def audit(db: Session, resource: str, record_id: UUID, actor: User, action: str, previous: dict, current: dict):
    changes = {key: {"from": previous.get(key), "to": current[key]}
               for key in current if previous.get(key) != current[key]}
    if changes:
        db.add(ReferenceChange(resource=resource, record_id=record_id, actor_id=actor.id,
                               action=action, changes=jsonable_encoder(changes)))


def lock_indicators(db: Session, ids: list[UUID]) -> list[Indicator]:
    return list(db.scalars(select(Indicator).where(Indicator.id.in_(ids))
                           .order_by(Indicator.id).with_for_update(read=True)))


def active_indicators(db: Session, ids: list[UUID], previous: list[UUID]) -> list[Indicator]:
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="同一个检测指标只能选择一次。")
    if not ids:
        return []
    indicators = lock_indicators(db, ids)
    if len(indicators) != len(ids) or any(not item.active and item.id not in previous for item in indicators):
        raise HTTPException(status_code=422, detail="新增选择须使用仍启用的检测指标。请刷新目录后重试。")
    return indicators


def profile_view(user: User) -> dict:
    return {
        "full_name": user.full_name, "personnel_no": user.personnel_no,
        "position": user.position, "department_id": user.department_id,
        "favorite_indicator_ids": sorted(item.id for item in user.favorite_indicators),
    }


@router.get("/auth/profile")
def get_profile(user: UserAccount) -> dict:
    return profile_view(user)


@router.put("/auth/profile", dependencies=write)
def update_profile(data: ProfileInput, db: DbSession, user: UserAccount) -> dict:
    db.refresh(user, with_for_update=True)
    previous = profile_view(user)
    if data.department_id is not None and data.department_id != user.department_id:
        department = db.get(Department, data.department_id, with_for_update={"read": True})
        if department is None or not department.active:
            raise HTTPException(status_code=422, detail="请选择仍启用的科室，或清除科室。")
    favorites = active_indicators(db, data.favorite_indicator_ids, previous["favorite_indicator_ids"])
    for key, value in data.model_dump(exclude={"favorite_indicator_ids"}).items():
        setattr(user, key, value)
    user.favorite_indicators = favorites
    result = profile_view(user)
    # Record changed fields without duplicating personal text in audit history.
    personal = ("full_name", "personnel_no", "position")
    fields = [key for key in personal if previous[key] != result[key]]
    audit(db, "profile", user.id, user, "edit",
          {key: previous[key] for key in previous if key not in personal},
          {**{key: result[key] for key in result if key not in personal}, **dict.fromkeys(fields, "已修改")})
    save_changes(db)
    return result


def record_view(record) -> dict:
    result = {column.name: getattr(record, column.name) for column in record.__table__.columns}
    if isinstance(record, BottleCombination):
        result["indicator_ids"] = sorted(item.id for item in record.indicators)
    return result


def locked_record(db: Session, model, record_id: UUID):
    record = db.get(model, record_id, with_for_update=True)
    if record is None:
        raise HTTPException(status_code=404, detail="该基础资料已不存在，请刷新列表。")
    return record


def save_record(db: Session, resource: str, model, values: dict, user: User, record_id: UUID | None = None):
    record = model() if record_id is None else locked_record(db, model, record_id)
    previous = {} if record_id is None else record_view(record)
    if model is MethodVersion and record_id is None:
        active_indicators(db, [values["indicator_id"]], [])
    if model is BottleCombination:
        record.indicators = active_indicators(db, values.pop("indicator_ids"), previous.get("indicator_ids", []))
    for key, value in values.items():
        setattr(record, key, value)
    db.add(record)
    save_changes(db, flush=True)
    result = record_view(record)
    audit(db, resource, record.id, user, "create" if record_id is None else "edit", previous,
          {key: value for key, value in result.items() if key != "id"})
    save_changes(db)
    return result


def register_catalog(resource: str, model, create_input, edit_input, *search_fields: str):
    path = f"/reference/{resource}"

    @router.get(path, operation_id=f"list_{resource}")
    def list_records(db: DbSession, _user: UserAccount,
                     search: Annotated[str, Query(max_length=160)] = "",
                     active: bool | None = None, category: Annotated[str, Query(max_length=100)] = "") -> list[dict]:
        statement = select(model).order_by(model.name, model.id)
        if model is BottleCombination:
            statement = statement.options(selectinload(BottleCombination.indicators))
        if search.strip():
            statement = statement.where(or_(*[
                getattr(model, field).icontains(search.strip(), autoescape=True) for field in ("name", *search_fields)
            ]))
        if active is not None:
            statement = statement.where(model.active == active)
        if category and model in (MonitoringSite, Equipment):
            statement = statement.where(model.category == category)
        return [record_view(record) for record in db.scalars(statement)]

    @router.post(path, status_code=201, dependencies=write, operation_id=f"create_{resource}")
    def create_record(data: create_input, db: DbSession, user: Administrator) -> dict:
        return save_record(db, resource, model, data.model_dump(), user)

    @router.put(path + "/{record_id}", dependencies=write, operation_id=f"edit_{resource}")
    def edit_record(record_id: UUID, data: edit_input, db: DbSession, user: Administrator) -> dict:
        return save_record(db, resource, model, data.model_dump(), user, record_id)

    @router.patch(path + "/{record_id}/status", dependencies=write, operation_id=f"status_{resource}")
    def change_status(record_id: UUID, data: StatusInput, db: DbSession, user: Administrator) -> dict:
        record = locked_record(db, model, record_id)
        previous = {"active": record.active}
        record.active = data.active
        result = record_view(record)
        audit(db, resource, record.id, user, "status", previous, {"active": record.active})
        save_changes(db)
        return result


register_catalog("departments", Department, NamedInput, NamedInput)
register_catalog("sites", MonitoringSite, SiteInput, SiteInput, "code")
register_catalog("indicators", Indicator, NamedInput, NamedInput)
register_catalog("methods", MethodVersion, MethodInput, MethodDetails, "standard_no", "version")
register_catalog("bottles", BottleCombination, BottleInput, BottleInput)
register_catalog("equipment", Equipment, EquipmentInput, EquipmentInput, "code", "model", "category")


def preview_sites(db: Session, pasted: str) -> list[PreviewRow]:
    reader = csv.reader(StringIO(pasted, newline=""), delimiter="\t", strict=True)
    rows: list[PreviewRow] = []
    counts: Counter = Counter()
    fields = ("category", "code", "name", "notes")
    labels = ("水样类别", "点位编号", "点位名称", "备注")
    first = True
    try:
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            cells = [cell.strip() for cell in cells]
            if not any(cells):
                continue
            if first and tuple(cells) in (labels, labels[:3]):
                first = False
                continue
            first = False
            if len(rows) == 500:
                raise HTTPException(status_code=422, detail="每次最多粘贴 500 行点位。")
            row = PreviewRow(line=line, **dict(zip(fields, cells)))
            rows.append(row)
            if len(cells) not in (3, 4):
                row.errors.append("应为 3 或 4 列，请从表格复制，或用制表符分隔。")
                continue
            try:
                SiteInput.model_validate(row.model_dump(include=set(fields)))
            except ValidationError as exc:
                for field in dict.fromkeys(error["loc"][0] for error in exc.errors()):
                    index = fields.index(field)
                    row.errors.append("水样类别须为地表水或地下水。" if index == 0 else
                                      f"{labels[index]}为空、过长或含无效字符。")
            if row.category in (WaterCategory.SURFACE, WaterCategory.GROUND) and row.code and len(row.code) <= 64 and "\0" not in row.code:
                counts[row.category, row.code] += 1
    except csv.Error:
        raise HTTPException(status_code=422, detail=f"第 {reader.line_num} 行的表格引号格式无效。") from None
    if not rows:
        raise HTTPException(status_code=422, detail="请粘贴至少一行点位资料。")
    existing = set(db.execute(select(MonitoringSite.category, MonitoringSite.code).where(
        tuple_(MonitoringSite.category, MonitoringSite.code).in_(list(counts))
    ))) if counts else set()
    for row in rows:
        key = row.category, row.code
        if counts[key] > 1:
            row.errors.append("粘贴内容中存在相同水样类别和编号。")
        if key in existing:
            row.errors.append("已有相同水样类别和编号的点位（含停用记录）。")
    return rows


@router.post("/reference/sites/import/preview", dependencies=write)
def preview_site_import(data: PastedSites, db: DbSession, _user: Administrator) -> list[PreviewRow]:
    return preview_sites(db, data.text)


@router.post("/reference/sites/import", dependencies=write)
def import_sites(data: PastedSites, db: DbSession, user: Administrator) -> dict:
    rows = preview_sites(db, data.text)
    if any(row.errors for row in rows):
        raise HTTPException(status_code=409, detail="暂未导入，请重新预览并修正冲突或无效行。")
    for row in rows:
        values = row.model_dump(exclude={"line", "errors"})
        record = MonitoringSite(id=uuid4(), **values)
        db.add(record)
        audit(db, "sites", record.id, user, "import", {}, {**values, "active": True})
    save_changes(db)
    return {"created": len(rows)}


BOTTLE_TEMPLATES = {
    "氨氮、总氮、化学需氧量、高锰酸盐指数共瓶": ("氨氮", "总氮", "化学需氧量", "高锰酸盐指数"),
    **{f"{name}单瓶": (name,) for name in (
        "总磷", "六价铬", "硫化物", "挥发酚", "氰化物", "微生物", "生化需氧量", "甲醛", "溶解性总固体",
    )},
}


def template_indicators(db: Session, names: tuple[str, ...]) -> list[Indicator]:
    expected = {uuid5(NAMESPACE_URL, f"envmonitor:indicator:{name}"): name for name in names}
    indicators = {item.id: item for item in lock_indicators(db, list(expected))}
    for indicator_id, name in expected.items():
        item = indicators.get(indicator_id)
        if item is None:
            problem = "缺失"
        elif item.name != name:
            problem = f"已更名为「{item.name}」"
        elif not item.active:
            problem = "已停用"
        else:
            continue
        raise HTTPException(
            status_code=409,
            detail=f"默认指标「{name}」{problem}，本次未新增任何分瓶组合。"
                   "请核对指标目录中的原指标及其启用状态，或手动建立所需的分瓶组合。",
        )
    return list(indicators.values())


@router.post("/reference/bottles/apply-templates", dependencies=write)
def apply_bottle_templates(db: DbSession, user: Administrator) -> dict:
    created = 0
    for name, indicator_names in BOTTLE_TEMPLATES.items():
        record_id = uuid5(NAMESPACE_URL, f"envmonitor:bottle:{name}")
        values = {"name": name, "active": True, "notes": "常用分瓶配置，可按实际需要修改。"}
        inserted = db.scalar(insert(BottleCombination).values(id=record_id, **values)
                             .on_conflict_do_nothing().returning(BottleCombination.id))
        if inserted is None:
            continue
        record = db.get(BottleCombination, record_id)
        record.indicators = template_indicators(db, indicator_names)
        audit(db, "bottles", record_id, user, "template", {},
              {**values, "indicator_ids": sorted(item.id for item in record.indicators)})
        created += 1
    save_changes(db)
    return {"created": created, "skipped": len(BOTTLE_TEMPLATES) - created}

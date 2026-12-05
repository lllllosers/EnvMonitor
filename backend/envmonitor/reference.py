import csv
from collections import Counter
from io import StringIO
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, TypeAdapter, ValidationError, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import case, delete, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .auth import current_user, same_origin
from .db import DbSession
from .models import (
    BottleCombination, Department, DetectionTask, Equipment, Indicator, MethodVersion,
    MonitoringSeries, MonitoringSite, Project, ReferenceChange, Role, Sample, SURFACE_TARGETS, User,
    TaskMethodReference, WATER_CODES, WaterCategory, bottle_indicators, sample_indicators, user_indicators,
)

router = APIRouter(tags=["基础资料"])
UserAccount = Annotated[User, Depends(current_user)]
write = [Depends(same_origin)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]*$")]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]*$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100, pattern=r"^[^\x00]*$")]
RequiredShort = Annotated[Short, Field(min_length=1)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00]*$")]
OptionalName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160, pattern=r"^[^\x00]*$")]
HttpAddress = TypeAdapter(HttpUrl)
DEFAULT_METHOD_ID = uuid5(NAMESPACE_URL, "envmonitor:method:HJ535:2009")
DEFAULT_INDICATOR_IDS = {
    uuid5(NAMESPACE_URL, f"envmonitor:indicator:{name}") for name in (
        "氨氮", "亚硝酸盐氮", "总氮", "化学需氧量", "高锰酸盐指数", "总磷", "六价铬",
        "硫化物", "挥发酚", "氰化物", "微生物", "生化需氧量", "甲醛", "溶解性总固体",
    )
}
METHOD_IDENTITY = ("name", "indicator_id", "standard_no", "version")
METHOD_BASIS = (*METHOD_IDENTITY, "sample_categories", "scope", "source", "official_url")

DUPLICATES = {
    "uq_department_name": "该科室名称已存在。",
    "uq_site_category_code": "该水样类别下已有同编号的点位（含停用记录）。",
    "uq_indicator_name": "该指标名称已存在。",
    "uq_method_version": "该指标下相同标准编号和版本已存在。",
    "uq_bottle_name": "该分瓶组合名称已存在。",
    "uq_equipment_code": "该设备管理编号已存在（含停用记录）。",
    "uq_monitoring_series_name": "该监测系列名称已存在。",
}


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NamedInput(StrictInput):
    name: Name
    notes: Note = ""


class SiteInput(NamedInput):
    category: WaterCategory
    code: Code
    region: Short = ""
    water_body: Short = ""
    location: Note = ""
    evaluation_basis: OptionalName = ""
    quality_target: Short = ""

    @field_validator("quality_target")
    @classmethod
    def surface_target(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("category") == WaterCategory.SURFACE and value and value not in SURFACE_TARGETS:
            raise PydanticCustomError("surface_target", "地表水目标须为Ⅰ至Ⅴ类、待确认或留空。")
        return value


class SiteEdit(SiteInput):
    confirm_evaluation_change: bool = False
    correction_reason: Note = ""


class MethodInput(StrictInput):
    sample_categories: list[WaterCategory] = Field(default_factory=list, max_length=len(WaterCategory))
    scope: Note = ""
    source: OptionalName = ""
    official_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    notes: Note = ""
    name: Name
    indicator_id: UUID
    standard_no: RequiredShort
    version: Annotated[Code, Field(max_length=60)]

    @field_validator("sample_categories")
    @classmethod
    def distinct_categories(cls, values: list[WaterCategory]) -> list[WaterCategory]:
        if len(set(values)) != len(values):
            raise ValueError("适用水样类别不得重复。")
        return [category for category in WaterCategory if category in values]

    @field_validator("official_url")
    @classmethod
    def official_http_url(cls, value: str) -> str:
        if value:
            parsed = HttpAddress.validate_python(value)
            if parsed.username is not None or parsed.password is not None:
                raise ValueError("原文链接不能包含登录凭据。")
        return value


class MethodEdit(MethodInput):
    confirm_identity_correction: bool = False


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
    region: str = ""
    water_body: str = ""
    location: str = ""
    evaluation_basis: str = ""
    quality_target: str = ""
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
    if isinstance(record, MonitoringSite):
        result["display_code"] = WATER_CODES[record.category] + record.code
    return result


def locked_record(db: Session, model, record_id: UUID):
    record = db.get(model, record_id, with_for_update=True)
    if record is None:
        raise HTTPException(status_code=404, detail="该基础资料已不存在，请刷新列表。")
    return record


def save_record(db: Session, resource: str, model, values: dict, user: User, record_id: UUID | None = None):
    record = model() if record_id is None else locked_record(db, model, record_id)
    previous = {} if record_id is None else record_view(record)
    if model is MethodVersion:
        confirmed = values.pop("confirm_identity_correction", False)
        if previous and any(values[key] != previous[key] for key in METHOD_BASIS) and method_referenced(db, record.id):
            raise HTTPException(status_code=409, detail="方法版本已有检测任务历史引用，依据字段须保留。实质变更请新建版本；如需纠正任务依据，请在任务中更改所选版本并说明原因。")
        if previous and any(values[key] != previous[key] for key in METHOD_IDENTITY) and not confirmed:
            raise HTTPException(status_code=409, detail="请确认本次是录入纠错。正式换版或实质变更请新增版本。")
        if values["indicator_id"] != previous.get("indicator_id"):
            active_indicators(db, [values["indicator_id"]], [])
    if model is Indicator and previous and values["name"] != previous["name"]:
        if db.scalar(select(select(DetectionTask.id).where(DetectionTask.indicator_id == record.id).exists())):
            raise HTTPException(status_code=409, detail="指标已有检测任务引用，名称须保留。不同指标请另建目录记录。")
    if model is MonitoringSite:
        confirmed = values.pop("confirm_evaluation_change", False)
        correction = values.pop("correction_reason", "")
        if previous and db.scalar(select(select(Sample.id).where(Sample.site_id == record.id).exists())):
            if any(values[key] != previous[key] for key in ("category", "code")):
                raise HTTPException(status_code=409, detail="点位已被样品引用，类别和编号不能修改。新位置请另建点位。")
            if any(values[key] != previous[key] for key in ("name", "region", "water_body", "location")) and not correction:
                raise HTTPException(status_code=409, detail="点位已有样品引用。仅纠正原点位资料时请填写纠错原因，新位置请另建点位。")
        if correction:
            previous["correction_reason"] = None
        if previous and record.category != values["category"] and not confirmed and (
            record.evaluation_basis or record.quality_target
        ) and (values["evaluation_basis"] or values["quality_target"]):
            raise HTTPException(status_code=409, detail="水样类别已改变，请清除原评价资料或确认已按新类别核对。")
    else:
        correction = ""
    if model is MonitoringSeries and previous and any(values[key] != previous[key] for key in ("name", "notes")):
        if db.scalar(select(select(Project.id).where(Project.series_id == record.id).exists())):
            raise HTTPException(status_code=409, detail="系列已有项目引用，原有系列名称和说明须保留。不同业务请新增系列。")
    if model is BottleCombination:
        record.indicators = active_indicators(db, values.pop("indicator_ids"), previous.get("indicator_ids", []))
    for key, value in values.items():
        setattr(record, key, value)
    db.add(record)
    save_changes(db, flush=True)
    result = record_view(record)
    current = {key: value for key, value in result.items() if key != "id"}
    if correction:
        current["correction_reason"] = correction
    audit(db, resource, record.id, user, "create" if record_id is None else "edit", previous,
          current)
    save_changes(db)
    return result


@router.get("/reference/water-categories")
def water_options(_user: UserAccount) -> dict:
    # The standards use the same grade labels. Only surface water has a restricted stored target.
    return {"codes": WATER_CODES, "surface_targets": SURFACE_TARGETS,
            "groundwater_targets": SURFACE_TARGETS, "site_import_headers": list(SITE_HEADERS)}


@router.get("/reference/equipment/categories")
def equipment_categories(db: DbSession, _user: UserAccount) -> list[str]:
    return list(db.scalars(select(Equipment.category).distinct().order_by(Equipment.category)))


@router.put("/auth/profile/favorite-indicators/{indicator_id}", dependencies=write)
def set_favorite(indicator_id: UUID, data: StatusInput, db: DbSession, user: UserAccount) -> dict:
    db.refresh(user, with_for_update=True)
    link = (user_indicators.c.user_id == user.id) & (user_indicators.c.indicator_id == indicator_id)
    current = bool(db.scalar(select(select(user_indicators).where(link).exists())))
    if data.active != current:
        if data.active:
            active_indicators(db, [indicator_id], [])
            count = db.scalar(select(func.count()).select_from(user_indicators).where(user_indicators.c.user_id == user.id))
            if count >= 200:
                raise HTTPException(status_code=422, detail="常用指标最多选择 200 项。")
            db.execute(insert(user_indicators).values(user_id=user.id, indicator_id=indicator_id))
        else:
            db.execute(delete(user_indicators).where(link))
        audit(db, "profile", user.id, user, "favorite", {"favorite": current},
              {"favorite": data.active, "indicator_id": indicator_id})
        save_changes(db)
    return {"favorite": data.active}


def method_referenced(db: Session, method_id: UUID) -> bool:
    return bool(db.scalar(select(select(TaskMethodReference.task_id)
                                 .where(TaskMethodReference.method_id == method_id).exists())))


def protect_deletion(db: Session, record) -> None:
    if isinstance(record, MethodVersion) and method_referenced(db, record.id):
        raise HTTPException(status_code=409, detail="方法版本已有检测任务历史引用，请使用停用。")
    if isinstance(record, MethodVersion) and record.id == DEFAULT_METHOD_ID:
        raise HTTPException(status_code=409, detail="系统初始化方法保留原记录，请使用停用。")
    if isinstance(record, BottleCombination) and record.id in BOTTLE_TEMPLATE_IDS.values():
        raise HTTPException(status_code=409, detail="系统模板生成的分瓶组合须保留原记录，请使用停用。")
    references = []
    if isinstance(record, Department):
        references = [(User.department_id, "人员资料")]
    if isinstance(record, MonitoringSite):
        references = [(Sample.site_id, "样品")]
    if isinstance(record, BottleCombination):
        references = [(Sample.bottle_id, "样品")]
    if isinstance(record, MonitoringSeries):
        references = [(Project.series_id, "项目")]
    if isinstance(record, Indicator):
        if record.id in DEFAULT_INDICATOR_IDS:
            raise HTTPException(status_code=409, detail="系统初始化指标用于默认配置，请使用停用。")
        references = [(DetectionTask.indicator_id, "检测任务"), (MethodVersion.indicator_id, "检测方法"),
                      (bottle_indicators.c.indicator_id, "分瓶组合"),
                      (user_indicators.c.indicator_id, "个人常用指标"), (sample_indicators.c.indicator_id, "样品")]
    used_by = [label for column, label in references if db.scalar(select(select(column).where(column == record.id).exists()))]
    if used_by:
        raise HTTPException(status_code=409, detail=f"仍被{'、'.join(used_by)}引用。请使用停用，或先处理相关引用。")


def register_catalog(resource: str, model, create_input, edit_input, *search_fields: str):
    path = f"/reference/{resource}"

    @router.get(path, operation_id=f"list_{resource}")
    def list_records(db: DbSession, user: UserAccount,
                     search: Annotated[str, Query(max_length=160)] = "",
                     active: bool | None = None, category: Annotated[str, Query(max_length=100)] = "",
                     favorites: bool = False) -> list[dict]:
        order = (model.category, model.code, model.id) if model is MonitoringSite else (model.name, model.id)
        statement = select(model).order_by(*order)
        if model is BottleCombination:
            statement = statement.options(selectinload(BottleCombination.indicators))
        if search.strip():
            columns = [getattr(model, field) for field in ("name", *search_fields)]
            if model is MonitoringSite:
                columns.append(case(WATER_CODES, value=model.category, else_="") + model.code)
            statement = statement.where(or_(*(column.icontains(search.strip(), autoescape=True) for column in columns)))
        if active is not None:
            statement = statement.where(model.active == active)
        if category and model in (MonitoringSite, Equipment):
            statement = statement.where(model.category == category)
        if model is Indicator:
            favorite = select(user_indicators.c.indicator_id).where(
                user_indicators.c.user_id == user.id, user_indicators.c.indicator_id == Indicator.id
            ).exists()
            count = select(func.count()).where(MethodVersion.indicator_id == Indicator.id).scalar_subquery()
            if favorites:
                statement = statement.where(favorite)
            return [{**record_view(row), "favorite": selected, "method_count": total}
                    for row, selected, total in db.execute(statement.add_columns(favorite, count))]
        return [record_view(record) for record in db.scalars(statement)]

    @router.get(path + "/{record_id}", operation_id=f"read_{resource}")
    def read_record(record_id: UUID, db: DbSession, _user: UserAccount) -> dict:
        record = db.get(model, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="该基础资料已不存在，请刷新列表。")
        result = record_view(record)
        if model is MethodVersion:
            result["indicator_name"] = db.get(Indicator, record.indicator_id).name
        return result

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

    @router.delete(path + "/{record_id}", status_code=204, dependencies=write, operation_id=f"delete_{resource}")
    def delete_record(record_id: UUID, db: DbSession, user: Administrator) -> None:
        record = locked_record(db, model, record_id)
        protect_deletion(db, record)
        previous = record_view(record)
        if model is BottleCombination:
            record.indicators.clear()
        db.delete(record)
        audit(db, resource, record_id, user, "delete", previous, dict.fromkeys(previous))
        try:
            save_changes(db)
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) == "23503":
                raise HTTPException(status_code=409, detail="该资料仍有引用，请使用停用并刷新列表。") from None
            raise


register_catalog("departments", Department, NamedInput, NamedInput)
register_catalog("series", MonitoringSeries, NamedInput, NamedInput)
register_catalog("sites", MonitoringSite, SiteInput, SiteEdit, "code", "region")
register_catalog("indicators", Indicator, NamedInput, NamedInput)
register_catalog("methods", MethodVersion, MethodInput, MethodEdit, "standard_no", "version", "source")
register_catalog("bottles", BottleCombination, BottleInput, BottleInput)
register_catalog("equipment", Equipment, EquipmentInput, EquipmentInput, "code", "model", "category")


SITE_HEADERS = {
    "水样类别": "category", "点位编号": "code", "点位名称": "name", "备注": "notes",
    "所属地区": "region", "所属水体或监测对象": "water_body", "具体位置": "location",
    "评价标准或依据": "evaluation_basis", "水质目标或排放级别": "quality_target",
}
SITE_FIELD_LABELS = {field: label for label, field in SITE_HEADERS.items()}
REQUIRED_SITE_HEADERS = {"水样类别", "点位编号", "点位名称"}
LEGACY_SITE_FIELDS = ("category", "code", "name", "notes")


def preview_sites(db: Session, pasted: str) -> list[PreviewRow]:
    reader = csv.reader(StringIO(pasted, newline=""), delimiter="\t", strict=True)
    rows: list[PreviewRow] = []
    counts: Counter = Counter()
    header = None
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
            if first and (cells[0] == "水样类别" or len(REQUIRED_SITE_HEADERS.intersection(cells)) >= 2):
                first = False
                if (not REQUIRED_SITE_HEADERS.issubset(cells) or len(set(cells)) != len(cells)
                        or not set(cells).issubset(SITE_HEADERS)):
                    raise HTTPException(status_code=422, detail="表头须含水样类别、点位编号和点位名称。请用扩展表头模板核对列名，避免重复列。")
                mapped_fields = tuple(SITE_HEADERS[cell] for cell in cells)
                # Standard legacy headers still allow an optional fourth notes cell.
                if mapped_fields not in (LEGACY_SITE_FIELDS[:3], LEGACY_SITE_FIELDS):
                    header = mapped_fields
                continue
            first = False
            if len(rows) == 500:
                raise HTTPException(status_code=422, detail="每次最多粘贴 500 行点位。")
            fields = header or LEGACY_SITE_FIELDS
            row = PreviewRow(line=line, **dict(zip(fields, cells)))
            rows.append(row)
            if (header and len(cells) != len(header)) or (not header and len(cells) not in (3, 4)):
                row.errors.append("列数须与表头一致，空列也请保留。" if header else
                                  "应为 3 或 4 列。扩展格式请使用表头模板。")
                continue
            try:
                SiteInput.model_validate(row.model_dump(exclude={"line", "errors"}))
            except ValidationError as exc:
                for error in exc.errors():
                    field = error["loc"][0]
                    if field == "category":
                        row.errors.append("水样类别须为" + "、".join(WATER_CODES) + "。")
                    elif error["type"] == "surface_target":
                        row.errors.append(error["msg"])
                    else:
                        row.errors.append(f"{SITE_FIELD_LABELS[field]}为空、过长或含无效字符。")
            if row.category in WATER_CODES and row.code and len(row.code) <= 64 and "\0" not in row.code:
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
BOTTLE_TEMPLATE_IDS = {name: uuid5(NAMESPACE_URL, f"envmonitor:bottle:{name}") for name in BOTTLE_TEMPLATES}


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
        record_id = BOTTLE_TEMPLATE_IDS[name]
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

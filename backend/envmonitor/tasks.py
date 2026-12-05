"""Detection task planning and personal scope, before experimental work."""
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import Field, StringConstraints
from sqlalchemy import and_, any_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .auth import ProjectUser
from .db import DbSession
from .models import (
    DetectionTask as Task, Indicator, MethodVersion, MonitoringSeries, PersonalTaskScope as Scope, Project,
    ReferenceChange, Role, Sample, TaskMethodReference, User, WaterCategory, now, sample_indicators, user_indicators,
)
from .projects import find_project
from .reference import Note, StrictInput, audit, record_view, write

router = APIRouter(prefix="/tasks", tags=["检测任务"])
Reason = Annotated[Note, StringConstraints(min_length=1)]
TaskSource = Literal["planned", "additional"]
TaskState = Literal["待分配", "待确定方法", "待核对", "待实验", "已取消"]
VIEW = Literal["mine", "all", "unassigned"]


class PlanEntry(StrictInput):
    sample_id: UUID
    indicator_id: UUID
    source: TaskSource
    method_id: UUID | None = None
    assignee_id: UUID | None = None
    notes: Note = ""
    reason: Note = ""


class Plan(StrictInput):
    entries: list[PlanEntry] = Field(min_length=1, max_length=500)


class TaskAdjustment(StrictInput):
    ids: list[UUID] = Field(min_length=1, max_length=500)
    method_id: UUID | None = None
    assignee_id: UUID | None = None
    notes: Note = ""
    reason: Reason


class TaskReason(StrictInput):
    reason: Reason
    method_id: UUID | None = None


def invalidate_scopes(db: Session, project_id: UUID, owners: set[UUID] | None = None) -> None:
    statement = update(Scope).where(Scope.project_id == project_id, Scope.needs_review.is_(False))
    if owners is not None:
        if not owners:
            return
        statement = statement.where(Scope.user_id.in_(owners))
    db.execute(statement.values(needs_review=True))


def catalogs(db: Session, model, ids: set[UUID], *, lock: bool = False) -> dict:
    if not ids:
        return {}
    statement = select(model).where(model.id.in_(ids)).order_by(model.id)
    if lock:
        statement = statement.with_for_update(read=True)
    return {row.id: row for row in db.scalars(statement)}


def public_user(user: User | None) -> str:
    return (user.full_name or user.username) if user else ""


def check_assignment(actor: User, owner_id: UUID | None, users: dict[UUID, User]) -> None:
    if actor.role != Role.ADMIN and owner_id not in (None, actor.id):
        raise HTTPException(status_code=403, detail="实验人员只能将任务分配给本人或设为未分配。")
    if owner_id is not None and owner_id not in users:
        raise HTTPException(status_code=422, detail="指定负责人不存在，请重新选择。")


def check_method(sample: Sample, indicator_id: UUID, method: MethodVersion | None, method_id: UUID | None) -> None:
    if method_id is None:
        return
    if method is None or not method.active or method.indicator_id != indicator_id:
        raise HTTPException(status_code=422, detail="方法不存在、已停用或不属于所选指标，请核对方法版本。")
    if sample.category and method.sample_categories and sample.category not in method.sample_categories:
        raise HTTPException(status_code=422, detail="样品水样类别不在所选方法的适用范围内，请核对方法资料。")


def method_review(sample: Sample, method: MethodVersion) -> bool:
    return not sample.category or not method.sample_categories or not method.scope


def set_method(db: Session, task: Task, method: MethodVersion | None) -> None:
    task.method_id = method.id if method else None
    task.method_snapshot = jsonable_encoder({
        key: getattr(method, key) for key in
        ("id", "name", "standard_no", "version", "sample_categories", "scope", "source", "official_url")
    }) if method else None
    if method:
        db.flush()
        db.execute(insert(TaskMethodReference).values(task_id=task.id, method_id=method.id).on_conflict_do_nothing())


def task_facts(task: Task) -> dict:
    return {key: getattr(task, key) for key in ("sample_id", "indicator_id", "indicator_name", "source",
                                                "method_id", "method_snapshot", "assignee_id", "notes",
                                                "cancelled", "cancel_reason")}


def task_checks():
    need_review = or_(
        Sample.status == "待核对", Sample.category == "", Indicator.active.is_(False),
        and_(Task.method_id.is_not(None), or_(
            MethodVersion.active.is_(False), MethodVersion.scope == "",
            func.cardinality(MethodVersion.sample_categories) == 0,
            ~(Sample.category == any_(MethodVersion.sample_categories)),
        )),
    )
    open_task = Task.cancelled.is_(False)
    return {
        "待分配": and_(open_task, Task.assignee_id.is_(None)),
        "待确定方法": and_(open_task, Task.method_id.is_(None)),
        "待核对": and_(open_task, need_review),
        "待实验": and_(open_task, Task.assignee_id.is_not(None), Task.method_id.is_not(None), ~need_review),
        "已取消": Task.cancelled.is_(True),
    }


def task_query(*columns):
    return (select(*columns).select_from(Task).join(Sample, Sample.id == Task.sample_id)
            .join(Project, Project.id == Sample.project_id).join(Indicator, Indicator.id == Task.indicator_id)
            .outerjoin(MethodVersion, MethodVersion.id == Task.method_id))


@router.get("")
def list_tasks(db: DbSession, actor: ProjectUser, view: VIEW = "mine",
               project_id: UUID | None = None, series_id: UUID | None = None, sample_id: UUID | None = None,
               indicator_id: UUID | None = None, method_id: UUID | None = None, assignee_id: UUID | None = None,
               business_year: Annotated[int | None, Query(ge=1900, le=9999)] = None,
               category: WaterCategory | Literal["unknown"] | None = None,
               code: Annotated[str, Query(max_length=160)] = "", status: TaskState | Literal["open"] | None = None,
               page: Annotated[int, Query(ge=1)] = 1) -> dict:
    checks = task_checks()
    filters = [column == value for column, value in (
        (Project.id, project_id), (Project.series_id, series_id), (Project.business_year, business_year), (Sample.id, sample_id),
        (Task.indicator_id, indicator_id), (Task.method_id, method_id), (Task.assignee_id, assignee_id),
        (Sample.category, "" if category == "unknown" else category),
    ) if value is not None]
    if view == "mine":
        filters.append(Task.assignee_id == actor.id)
    if view == "unassigned":
        filters.append(Task.assignee_id.is_(None))
    if status == "open":
        filters.append(Task.cancelled.is_(False))
    elif status:
        filters.append(checks[status])
    if code.strip():
        filters.append(Sample.original_code.icontains(code.strip(), autoescape=True))
    count = db.scalar(task_query(func.count()).where(*filters))
    statement = (task_query(Task, Sample, Project.name, User, *checks.values())
                 .outerjoin(User, User.id == Task.assignee_id).where(*filters)
                 .order_by(Task.created_at.desc(), Task.id).offset((page - 1) * 30).limit(30))
    return {"total": count, "rows": [
        {**task_facts(task), "id": task.id, "project_id": sample.project_id, "project_name": project_name,
         "code": sample.original_code, "category": sample.category, "sample_status": sample.status, "blind": sample.blind,
         "assignee_name": public_user(owner), "states": [key for key, matched in zip(checks, flags) if matched],
         "created_at": task.created_at, "created_by": task.created_by,
         "updated_at": task.updated_at, "updated_by": task.updated_by,
         "can_edit": actor.role == Role.ADMIN or task.assignee_id in (None, actor.id),
         "can_manage": actor.role == Role.ADMIN or task.assignee_id == actor.id}
        for task, sample, project_name, owner, *flags in db.execute(statement)
    ]}


@router.get("/options")
def task_options(db: DbSession, actor: ProjectUser) -> dict:
    favorite = select(user_indicators).where(user_indicators.c.user_id == actor.id,
                                            user_indicators.c.indicator_id == Indicator.id).exists()
    return {
        "current_user_id": actor.id,
        "indicators": [{**record_view(item), "favorite": selected}
                       for item, selected in db.execute(select(Indicator, favorite).order_by(Indicator.name))],
        "methods": [record_view(item) for item in db.scalars(select(MethodVersion).order_by(MethodVersion.name,
                                                                                          MethodVersion.version))],
        "users": [{"id": user.id, "name": public_user(user)} for user in db.scalars(select(User).order_by(User.username))],
        "projects": [dict(row) for row in db.execute(select(Project.id, Project.name).order_by(Project.name)).mappings()],
        "series": [dict(row) for row in db.execute(
            select(MonitoringSeries.id, MonitoringSeries.name).order_by(MonitoringSeries.name)).mappings()],
    }


@router.get("/workload")
def workload(db: DbSession, actor: ProjectUser) -> list[dict]:
    statement = (select(Task.indicator_id, Indicator.name, func.count().label("count"))
                 .join(Indicator, Indicator.id == Task.indicator_id)
                 .where(Task.assignee_id == actor.id, Task.cancelled.is_(False))
                 .group_by(Task.indicator_id, Indicator.name).order_by(func.count().desc(), Indicator.name))
    return [dict(row) for row in db.execute(statement).mappings()]


@router.get("/projects/{project_id}/summary")
def project_summary(project_id: UUID, db: DbSession, actor: ProjectUser) -> dict:
    find_project(db, project_id)
    checks = task_checks()
    active = Task.cancelled.is_(False)
    total, kinds, mine, *counts = db.execute(task_query(
        func.count().filter(active), func.count(func.distinct(Task.indicator_id)).filter(active),
        func.count().filter(active, Task.assignee_id == actor.id),
        *(func.count().filter(condition) for condition in checks.values()),
    ).where(Project.id == project_id)).one()
    received = db.scalar(select(func.count()).select_from(Sample).where(
        Sample.project_id == project_id, Sample.status != "已取消"))
    pending = db.scalar(select(func.count()).select_from(sample_indicators)
                        .join(Sample, Sample.id == sample_indicators.c.sample_id)
                        .where(Sample.project_id == project_id, Sample.status != "已取消",
                               ~select(Task.id).where(Task.sample_id == Sample.id,
                                                     Task.indicator_id == sample_indicators.c.indicator_id).exists()))
    scope = db.get(Scope, (project_id, actor.id))
    return {"received": received, "tasks": total, "indicator_kinds": kinds, "mine": mine, "pending_planned": pending,
            "states": dict(zip(checks, counts)), "scope": scope_view(scope)}


def scope_view(scope: Scope | None) -> dict:
    return {"confirmed_at": scope.confirmed_at if scope else None, "needs_review": scope.needs_review if scope else False}


@router.put("/projects/{project_id}/scope", dependencies=write)
def confirm_scope(project_id: UUID, db: DbSession, actor: ProjectUser) -> dict:
    find_project(db, project_id, lock=True)
    scope = db.get(Scope, (project_id, actor.id))
    previous = scope_view(scope)
    if not scope:
        scope = Scope(project_id=project_id, user_id=actor.id)
        db.add(scope)
    scope.confirmed_at = now()
    scope.needs_review = False
    current = scope_view(scope)
    audit(db, "personal_task_scopes", project_id, actor, "confirm", previous, current)
    db.commit()
    return current


@router.get("/projects/{project_id}/candidates")
def candidates(project_id: UUID, db: DbSession, _actor: ProjectUser,
               code: Annotated[str, Query(max_length=160)] = "",
               page: Annotated[int, Query(ge=1)] = 1) -> dict:
    find_project(db, project_id)
    filters = [Sample.project_id == project_id, Sample.status != "已取消"]
    if code.strip():
        filters.append(Sample.original_code.icontains(code.strip(), autoescape=True))
    total = db.scalar(select(func.count()).select_from(Sample).where(*filters))
    samples = list(db.scalars(select(Sample).where(*filters).order_by(Sample.created_at.desc(), Sample.id)
                              .offset((page - 1) * 40).limit(40)))
    existing: dict[UUID, list] = {}
    for sample_id, indicator_id, cancelled in db.execute(select(Task.sample_id, Task.indicator_id, Task.cancelled)
                                                        .where(Task.sample_id.in_([row.id for row in samples]))):
        existing.setdefault(sample_id, []).append({"indicator_id": indicator_id, "cancelled": cancelled})
    return {"total": total, "rows": [
        {"id": sample.id, "code": sample.original_code, "category": sample.category,
         "status": sample.status, "blind": sample.blind, "planned": sample.indicator_snapshot,
         "tasks": existing.get(sample.id, [])} for sample in samples
    ]}


def check_entry(entry: PlanEntry, sample: Sample, indicator: Indicator | None, method: MethodVersion | None,
                users: dict[UUID, User], actor: User) -> None:
    if sample.status == "已取消":
        raise HTTPException(status_code=409, detail="已取消样品不可建立任务。")
    if indicator is None or not indicator.active:
        raise HTTPException(status_code=422, detail="指标不存在或已停用，请核对。")
    original = next((item for item in sample.indicator_snapshot if item["id"] == str(entry.indicator_id)), None)
    planned = original is not None
    if planned != (entry.source == "planned"):
        raise HTTPException(status_code=409, detail="样品拟检指标已变化，请刷新清单并核对任务来源。")
    if original and original["name"] != indicator.name:
        raise HTTPException(status_code=409, detail="原拟检指标名称与当前目录不一致，请核对原接收依据和现行指标。")
    if not planned and not entry.reason:
        raise HTTPException(status_code=422, detail="补充或追加拟检指标时须填写原因。")
    check_assignment(actor, entry.assignee_id, users)
    check_method(sample, entry.indicator_id, method, entry.method_id)


def evaluate_plan(db: Session, project_id: UUID, data: Plan, actor: User, *, apply: bool) -> list[dict]:
    find_project(db, project_id, lock=apply)
    keys = {(entry.sample_id, entry.indicator_id) for entry in data.entries}
    if len(keys) != len(data.entries):
        raise HTTPException(status_code=422, detail="清单内同一物理瓶和指标只能选择一次。")
    samples = catalogs(db, Sample, {sample_id for sample_id, _ in keys})
    if any(sample_id not in samples or samples[sample_id].project_id != project_id for sample_id, _ in keys):
        raise HTTPException(status_code=422, detail="清单包含不存在或属于其他项目的样品。")
    existing = {(task.sample_id, task.indicator_id): task for task in db.scalars(
        select(Task).where(Task.sample_id.in_(samples)))}
    pending = [entry for entry in data.entries if (entry.sample_id, entry.indicator_id) not in existing]
    methods = catalogs(db, MethodVersion, {entry.method_id for entry in pending if entry.method_id}, lock=apply)
    indicators = catalogs(db, Indicator, {entry.indicator_id for entry in pending}, lock=apply)
    users = catalogs(db, User, {entry.assignee_id for entry in pending if entry.assignee_id})
    rows: list[dict] = []
    prepared = []
    for entry in data.entries:
        sample = samples[entry.sample_id]
        key = (sample.id, entry.indicator_id)
        current = existing.get(key)
        indicator = indicators.get(entry.indicator_id)
        method = methods.get(entry.method_id)
        output = {"sample_id": sample.id, "indicator_id": entry.indicator_id,
                  "code": sample.original_code, "indicator_name": current.indicator_name if current else
                  (indicator.name if indicator else "未知指标"), "warnings": [], "error": ""}
        rows.append(output)
        if current:
            output["state"] = "cancelled" if current.cancelled else "existing"
            continue
        try:
            check_entry(entry, sample, indicator, method, users, actor)
        except HTTPException as error:
            if apply:
                raise HTTPException(error.status_code, f"第 {len(rows)} 项。{error.detail}") from None
            output.update(state="invalid", error=error.detail)
            continue
        output["state"] = "new"
        if sample.status == "待核对" or not sample.category:
            output["warnings"].append("样品资料待核对")
        if method and method_review(sample, method):
            output["warnings"].append("方法适用性待核对")
        prepared.append((entry, indicator, method))
    if apply:
        for entry, indicator, method in prepared:
            task = Task(id=uuid4(), sample_id=entry.sample_id, indicator_id=entry.indicator_id,
                        indicator_name=indicator.name, source=entry.source, assignee_id=entry.assignee_id,
                        notes=entry.notes, created_by=actor.id, updated_by=actor.id, cancelled=False, cancel_reason="")
            db.add(task)
            set_method(db, task, method)
            audit(db, "detection_tasks", task.id, actor, "create", {}, {**task_facts(task), "reason": entry.reason})
        if any(entry.source == "additional" and not entry.assignee_id for entry, _, _ in prepared):
            invalidate_scopes(db, project_id)
        else:
            invalidate_scopes(db, project_id, {entry.assignee_id for entry, _, _ in prepared if entry.assignee_id})
        db.commit()
    return rows


@router.post("/projects/{project_id}/preview", dependencies=write)
def plan_preview(project_id: UUID, data: Plan, db: DbSession, actor: ProjectUser) -> list[dict]:
    return evaluate_plan(db, project_id, data, actor, apply=False)


@router.post("/projects/{project_id}/generate", dependencies=write)
def generate_tasks(project_id: UUID, data: Plan, db: DbSession, actor: ProjectUser) -> dict:
    rows = evaluate_plan(db, project_id, data, actor, apply=True)
    created = sum(row["state"] == "new" for row in rows)
    return {"created": created, "skipped": len(rows) - created}


def lock_tasks(db: Session, ids: list[UUID], actor: User) -> list[tuple[Task, Sample]]:
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="同一任务只能选择一次。")
    projects = list(db.scalars(select(Sample.project_id).join(Task, Task.sample_id == Sample.id)
                               .where(Task.id.in_(ids)).distinct()))
    for project_id in sorted(projects):
        find_project(db, project_id, lock=True)
    rows = list(db.execute(select(Task, Sample).join(Sample, Sample.id == Task.sample_id)
                           .where(Task.id.in_(ids)).order_by(Task.id).with_for_update(of=Task)))
    if len(rows) != len(ids):
        raise HTTPException(status_code=404, detail="所选任务已不存在，请刷新列表。")
    if actor.role != Role.ADMIN and any(task.assignee_id not in (None, actor.id) for task, _ in rows):
        raise HTTPException(status_code=403, detail="不能调整或取消其他人员负责的任务。")
    return rows


@router.patch("/adjust", dependencies=write)
def adjust_tasks(data: TaskAdjustment, db: DbSession, actor: ProjectUser) -> dict:
    rows = lock_tasks(db, data.ids, actor)
    changes = data.model_dump(exclude_unset=True, exclude={"ids", "reason"})
    if not changes:
        raise HTTPException(status_code=422, detail="请选择需要调整的字段。")
    if actor.role != Role.ADMIN and any(task.assignee_id is None for task, _ in rows):
        if changes.get("assignee_id") != actor.id:
            raise HTTPException(status_code=403, detail="请先认领未分配任务，再管理该任务。")
    methods = catalogs(db, MethodVersion, {data.method_id} if data.method_id else set(), lock=True)
    indicators = catalogs(db, Indicator, {task.indicator_id for task, _ in rows}, lock=True)
    if "assignee_id" in changes:
        check_assignment(actor, data.assignee_id, catalogs(db, User, {data.assignee_id} if data.assignee_id else set()))
    changed = 0
    for task, sample in rows:
        if task.cancelled:
            raise HTTPException(status_code=409, detail="已取消任务请先使用恢复操作。")
        previous = task_facts(task)
        if "method_id" in changes and task.method_id != data.method_id:
            if data.method_id and not indicators[task.indicator_id].active:
                raise HTTPException(status_code=422, detail="指标已停用，不能为其指定新方法。")
            method = methods.get(data.method_id)
            check_method(sample, task.indicator_id, method, data.method_id)
            set_method(db, task, method)
        if "assignee_id" in changes:
            task.assignee_id = data.assignee_id
        if "notes" in changes:
            task.notes = data.notes
        current = task_facts(task)
        if previous != current:
            task.updated_by, task.updated_at = actor.id, now()
            if previous["assignee_id"] != task.assignee_id:
                invalidate_scopes(db, sample.project_id, {owner for owner in (previous["assignee_id"], task.assignee_id)
                                                         if owner is not None})
            audit(db, "detection_tasks", task.id, actor, "adjust", previous, {**current, "reason": data.reason})
            changed += 1
    db.commit()
    return {"updated": changed}


@router.get("/{task_id}/history")
def task_history(task_id: UUID, db: DbSession, _actor: ProjectUser) -> list[dict]:
    if db.get(Task, task_id) is None:
        raise HTTPException(status_code=404, detail="检测任务不存在。")
    return [{"action": entry.action, "at": entry.changed_at, "actor": public_user(user), "changes": entry.changes}
            for entry, user in db.execute(select(ReferenceChange, User).join(User, User.id == ReferenceChange.actor_id)
                                         .where(ReferenceChange.resource == "detection_tasks",
                                                ReferenceChange.record_id == task_id)
                                         .order_by(ReferenceChange.changed_at.desc(), ReferenceChange.id))]


@router.patch("/{task_id}/{action}", dependencies=write)
def change_cancellation(task_id: UUID, action: Literal["cancel", "restore"], data: TaskReason,
                        db: DbSession, actor: ProjectUser) -> dict:
    (task, sample), = lock_tasks(db, [task_id], actor)
    if actor.role != Role.ADMIN and task.assignee_id != actor.id:
        raise HTTPException(status_code=403, detail="实验人员只能取消或恢复本人负责的任务。")
    cancel = action == "cancel"
    if task.cancelled == cancel:
        raise HTTPException(status_code=409, detail="任务状态已变化，请刷新后核对。")
    previous = task_facts(task)
    replace_method = "method_id" in data.model_fields_set
    if cancel and replace_method:
        raise HTTPException(status_code=422, detail="取消操作只能登记取消原因。")
    if not cancel:
        if sample.status == "已取消":
            raise HTTPException(status_code=409, detail="样品已取消，不能恢复关联任务。")
        method_id = data.method_id if replace_method else task.method_id
        method = db.get(MethodVersion, method_id, with_for_update={"read": True}) if method_id else None
        indicator = db.get(Indicator, task.indicator_id, with_for_update={"read": True})
        if not indicator.active:
            raise HTTPException(status_code=422, detail="指标已停用，不能恢复关联任务。")
        check_method(sample, task.indicator_id, method, method_id)
        if method_id != task.method_id:
            set_method(db, task, method)
    task.cancelled, task.cancel_reason = cancel, data.reason if cancel else ""
    task.updated_by, task.updated_at = actor.id, now()
    if task.assignee_id:
        invalidate_scopes(db, sample.project_id, {task.assignee_id})
    audit(db, "detection_tasks", task.id, actor, action, previous, {**task_facts(task), "reason": data.reason})
    db.commit()
    return {"cancelled": task.cancelled}

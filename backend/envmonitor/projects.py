from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .auth import ProjectUser, same_origin
from .db import DbSession
from .models import DetectionTask, MonitoringSeries, PersonalTaskScope, Project, ProjectChange, ProjectStatus, Role, Sample, SampleReceipt, User, now

router = APIRouter(prefix="/projects", tags=["项目"])
mutation = [Depends(same_origin)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]
RevokeReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$")]
BusinessType = Literal["", "例行监测", "委托监测", "采测分离", "其他"]
PeriodType = Literal["", "月度", "季度", "其他"]


class ProjectInput(BaseModel):
    name: Name
    description: Description = ""
    series_id: UUID | None = None
    business_year: int | None = Field(default=None, ge=1900, le=9999)
    period_type: PeriodType = ""
    period_month: int | None = Field(default=None, ge=1, le=12)
    period_quarter: int | None = Field(default=None, ge=1, le=4)
    period_notes: Short = ""
    business_type: BusinessType = ""
    client_name: Short = ""
    sampling_organization: Short = ""
    notified_on: date | None = None
    expected_bottles: int | None = Field(default=None, ge=0, le=2147483647)
    due_on: date | None = None

    @model_validator(mode="after")
    def validate_period(self):
        if ((self.period_type == "月度") != (self.period_month is not None)
                or (self.period_type == "季度") != (self.period_quarter is not None)):
            raise ValueError("请按周期填写月份或季度。")
        return self


class StatusInput(BaseModel):
    status: ProjectStatus


class RevokeInput(BaseModel):
    reason: RevokeReason
    confirmed: Literal[True]


class ProjectView(ProjectInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: ProjectStatus
    created_at: datetime
    updated_at: datetime
    created_by: UUID
    updated_by: UUID
    series_name: str = ""
    revoked_at: datetime | None = None
    revoke_reason: str = ""


class Overview(BaseModel):
    active_count: int = Field(ge=0)
    recent: list[ProjectView]


class ProjectDetail(ProjectView):
    received_count: int
    pending_count: int
    task_count: int
    my_task_count: int
    checklist_counts: dict[str, int]
    can_revoke: bool


def project_view(project: Project) -> ProjectView:
    result = ProjectView.model_validate(project)
    result.series_name = project.series.name if project.series else ""
    return result


def validate_series(db: Session, series_id: UUID | None) -> None:
    if series_id is not None:
        series = db.get(MonitoringSeries, series_id, with_for_update={"read": True})
        if series is None or not series.active:
            raise HTTPException(status_code=422, detail="请选择已启用的项目分类。")


def find_project(db: Session, project_id: UUID, *, lock: bool = False, allow_revoked: bool = False) -> Project:
    stmt = select(Project).where(Project.id == project_id)
    project = db.scalar(stmt.with_for_update() if lock else stmt)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在。")
    if lock and project.revoked_at and not allow_revoked:
        raise HTTPException(status_code=409, detail="项目已撤销，仅可查询历史资料。")
    return project


def change_project(db: Session, project: Project, actor: User, action: str, changes: dict) -> ProjectView:
    if changes:
        project.updated_by = actor.id
        project.updated_at = now()
        db.add(ProjectChange(project_id=project.id, actor_id=actor.id, action=action, changes=jsonable_encoder(changes)))
        result = project_view(project)
        db.commit()
        return result
    return project_view(project)


@router.get("")
def list_projects(
    db: DbSession,
    _user: ProjectUser,
    search: Annotated[str, Query(max_length=100)] = "",
    status: ProjectStatus | None = None,
    series_id: UUID | None = None,
    business_year: Annotated[int | None, Query(ge=1900, le=9999)] = None,
    period_month: Annotated[int | None, Query(ge=1, le=12)] = None,
    period_quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
    business_type: BusinessType | None = None,
    revoked: bool = False,
) -> list[ProjectView]:
    stmt = (select(Project).options(selectinload(Project.series))
            .where(Project.revoked_at.is_not(None) if revoked else Project.revoked_at.is_(None))
            .order_by(Project.created_at.desc(), Project.id))
    if search.strip():
        stmt = stmt.where(Project.name.icontains(search.strip(), autoescape=True))
    if status is not None:
        stmt = stmt.where(Project.status == status)
    for column, value in ((Project.series_id, series_id), (Project.business_year, business_year),
                          (Project.period_month, period_month), (Project.period_quarter, period_quarter),
                          (Project.business_type, business_type)):
        if value is not None:
            stmt = stmt.where(column == value)
    return [project_view(project) for project in db.scalars(stmt)]


@router.get("/overview")
def project_overview(db: DbSession, _user: ProjectUser) -> Overview:
    active = db.scalar(select(func.count()).select_from(Project).where(
        Project.status == ProjectStatus.ACTIVE, Project.revoked_at.is_(None)))
    recent = db.scalars(select(Project).options(selectinload(Project.series)).where(Project.revoked_at.is_(None))
                        .order_by(Project.created_at.desc(), Project.id).limit(5))
    return Overview(active_count=active, recent=[project_view(project) for project in recent])


@router.post("", status_code=201, dependencies=mutation)
def create_project(data: ProjectInput, db: DbSession, user: ProjectUser) -> ProjectView:
    validate_series(db, data.series_id)
    project = Project(**data.model_dump(), created_by=user.id, updated_by=user.id)
    db.add(project)
    db.flush()
    values = {**data.model_dump(), "status": project.status}
    changes = {field: {"from": None, "to": value} for field, value in values.items()}
    return change_project(db, project, user, "create", changes)


@router.get("/{project_id}")
def get_project(project_id: UUID, db: DbSession, actor: ProjectUser) -> ProjectDetail:
    project = project_view(find_project(db, project_id))
    received, pending = db.execute(select(
        func.count().filter(Sample.status != "已取消"),
        func.count().filter(Sample.status != "已取消", Sample.reviewed_at.is_(None)),
    ).where(Sample.project_id == project_id)).one()
    tasks, mine = db.execute(select(func.count(), func.count().filter(DetectionTask.assignee_id == actor.id))
                            .join(Sample, Sample.id == DetectionTask.sample_id)
                            .where(Sample.project_id == project_id, DetectionTask.cancelled.is_(False))).one()
    checklists = dict(db.execute(select(SampleReceipt.checklist_status, func.count()).where(
        SampleReceipt.project_id == project_id).group_by(SampleReceipt.checklist_status)).tuples().all())
    return ProjectDetail(**project.model_dump(), received_count=received, pending_count=pending,
                         task_count=tasks, my_task_count=mine, checklist_counts=checklists,
                         can_revoke=not project.revoked_at and (actor.role == Role.ADMIN or project.created_by == actor.id))


def revoke_impact(db: Session, project_id: UUID) -> dict:
    sample_count, cancelled_samples = db.execute(select(func.count(), func.count().filter(Sample.status == "已取消"))
                                                .where(Sample.project_id == project_id)).one()
    tasks, cancelled_tasks = db.execute(select(func.count(), func.count().filter(DetectionTask.cancelled))
                                        .join(Sample, Sample.id == DetectionTask.sample_id)
                                        .where(Sample.project_id == project_id)).one()
    return {"samples": sample_count, "cancelled_samples": cancelled_samples,
            "tasks": tasks, "cancelled_tasks": cancelled_tasks,
            "receipts": db.scalar(select(func.count()).select_from(SampleReceipt).where(SampleReceipt.project_id == project_id)),
            "scopes": db.scalar(select(func.count()).select_from(PersonalTaskScope).where(PersonalTaskScope.project_id == project_id)),
            "allowed": sample_count == cancelled_samples and tasks == cancelled_tasks}


def check_revoker(project: Project, actor: User) -> None:
    if actor.role != Role.ADMIN and project.created_by != actor.id:
        raise HTTPException(status_code=403, detail="仅管理员或项目创建者可撤销项目。")


@router.get("/{project_id}/revoke")
def preview_revoke(project_id: UUID, db: DbSession, actor: ProjectUser) -> dict:
    project = find_project(db, project_id)
    check_revoker(project, actor)
    return revoke_impact(db, project.id)


@router.post("/{project_id}/revoke", dependencies=mutation)
def revoke_project(project_id: UUID, data: RevokeInput, db: DbSession, actor: ProjectUser) -> ProjectView:
    project = find_project(db, project_id, lock=True)
    check_revoker(project, actor)
    impact = revoke_impact(db, project_id)
    if not impact["allowed"]:
        raise HTTPException(status_code=409, detail="仍有有效样品或检测任务，请先在各自页面处理后再撤销项目。")
    project.revoked_at, project.revoked_by, project.revoke_reason = now(), actor.id, data.reason
    return change_project(db, project, actor, "revoke", {
        "revoked_at": {"from": None, "to": project.revoked_at},
        "revoke_reason": {"from": "", "to": data.reason}, "impact": impact,
    })


@router.put("/{project_id}", dependencies=mutation)
def update_project(project_id: UUID, data: ProjectInput, db: DbSession, user: ProjectUser) -> ProjectView:
    project = find_project(db, project_id, lock=True)
    if data.series_id != project.series_id:
        validate_series(db, data.series_id)
    changes = {}
    for field, value in data.model_dump(exclude_unset=True).items():
        old = getattr(project, field)
        if old != value:
            changes[field] = {"from": old, "to": value}
            setattr(project, field, value)
    if "series_id" in changes:
        db.expire(project, ["series"])
    return change_project(db, project, user, "edit", changes)


@router.patch("/{project_id}/status", dependencies=mutation)
def update_status(project_id: UUID, data: StatusInput, db: DbSession, user: ProjectUser) -> ProjectView:
    project = find_project(db, project_id, lock=True)
    changes = {}
    if project.status != data.status:
        changes["status"] = {"from": project.status, "to": data.status}
        project.status = data.status
    return change_project(db, project, user, "status", changes)

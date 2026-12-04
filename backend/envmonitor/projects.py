from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import ProjectUser, same_origin
from .db import DbSession
from .models import Project, ProjectChange, ProjectStatus, User, now

router = APIRouter(prefix="/projects", tags=["项目"])
mutation = [Depends(same_origin)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class ProjectInput(BaseModel):
    name: Name
    description: Description = ""


class StatusInput(BaseModel):
    status: ProjectStatus


class ProjectView(ProjectInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: ProjectStatus
    created_at: datetime
    updated_at: datetime
    created_by: UUID
    updated_by: UUID


class Overview(BaseModel):
    active_count: int = Field(ge=0)
    recent: list[ProjectView]


def find_project(db: Session, project_id: UUID, *, lock: bool = False) -> Project:
    stmt = select(Project).where(Project.id == project_id)
    project = db.scalar(stmt.with_for_update() if lock else stmt)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在。")
    return project


def change_project(db: Session, project: Project, actor: User, action: str, changes: dict) -> ProjectView:
    if changes:
        project.updated_by = actor.id
        project.updated_at = now()
        db.add(ProjectChange(project_id=project.id, actor_id=actor.id, action=action, changes=changes))
        result = ProjectView.model_validate(project)
        db.commit()
        return result
    return ProjectView.model_validate(project)


@router.get("")
def list_projects(
    db: DbSession,
    _user: ProjectUser,
    search: Annotated[str, Query(max_length=100)] = "",
    status: ProjectStatus | None = None,
) -> list[ProjectView]:
    stmt = select(Project).order_by(Project.created_at.desc(), Project.id)
    if search.strip():
        stmt = stmt.where(Project.name.icontains(search.strip(), autoescape=True))
    if status is not None:
        stmt = stmt.where(Project.status == status)
    return [ProjectView.model_validate(project) for project in db.scalars(stmt)]


@router.get("/overview")
def project_overview(db: DbSession, _user: ProjectUser) -> Overview:
    active = db.scalar(select(func.count()).select_from(Project).where(Project.status == ProjectStatus.ACTIVE))
    recent = db.scalars(select(Project).order_by(Project.created_at.desc(), Project.id).limit(5))
    return Overview(active_count=active, recent=[ProjectView.model_validate(project) for project in recent])


@router.post("", status_code=201, dependencies=mutation)
def create_project(data: ProjectInput, db: DbSession, user: ProjectUser) -> ProjectView:
    project = Project(**data.model_dump(), created_by=user.id, updated_by=user.id)
    db.add(project)
    db.flush()
    values = {"name": project.name, "description": project.description, "status": project.status}
    changes = {field: {"from": None, "to": value} for field, value in values.items()}
    return change_project(db, project, user, "create", changes)


@router.get("/{project_id}")
def get_project(project_id: UUID, db: DbSession, _user: ProjectUser) -> ProjectView:
    return ProjectView.model_validate(find_project(db, project_id))


@router.put("/{project_id}", dependencies=mutation)
def update_project(project_id: UUID, data: ProjectInput, db: DbSession, user: ProjectUser) -> ProjectView:
    project = find_project(db, project_id, lock=True)
    changes = {}
    for field, value in data.model_dump().items():
        old = getattr(project, field)
        if old != value:
            changes[field] = {"from": old, "to": value}
            setattr(project, field, value)
    return change_project(db, project, user, "edit", changes)


@router.patch("/{project_id}/status", dependencies=mutation)
def update_status(project_id: UUID, data: StatusInput, db: DbSession, user: ProjectUser) -> ProjectView:
    project = find_project(db, project_id, lock=True)
    changes = {}
    if project.status != data.status:
        changes["status"] = {"from": project.status, "to": data.status}
        project.status = data.status
    return change_project(db, project, user, "status", changes)

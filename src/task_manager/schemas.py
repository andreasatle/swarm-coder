from __future__ import annotations
from strict_base_model import StrictBaseModel as BaseModel
from pydantic import Field
from typing import List, Optional
from uuid import UUID
from datetime import datetime
from enum import Enum

class TaskStatus(str, Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    READY_FOR_REVIEW = "ready_for_review"
    APPROVED = "approved"
    NEEDS_CHANGES = "needs_changes"

class Task(BaseModel):
    id: UUID
    description: str
    priority: int = Field(0, ge=0, le=100)
    status: TaskStatus
    assignee: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

# Requests/Responses
class TaskCreateRequest(BaseModel):
    description: str
    priority: int = Field(0, ge=0, le=100)
    assignee: Optional[str] = None
    note: Optional[str] = None
    actor: str = "system"

class TaskCreateResponse(BaseModel):
    task: Task

class TaskGetRequest(BaseModel):
    id: UUID

class TaskGetResponse(BaseModel):
    task: Task

class TaskListRequest(BaseModel):
    statuses: Optional[List[TaskStatus]] = None

class TaskListResponse(BaseModel):
    tasks: List[Task]

class TaskUpdateRequest(BaseModel):
    id: UUID
    description: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=100)
    status: Optional[TaskStatus] = None
    assignee: Optional[str] = None
    actor: str = "system"
    note: Optional[str] = None

class TaskUpdateResponse(BaseModel):
    task: Task

class TaskDeleteRequest(BaseModel):
    id: UUID

class TaskDeleteResponse(BaseModel):
    deleted: UUID

class TaskTransitionRequest(BaseModel):
    id: UUID
    new_status: TaskStatus
    actor: str
    note: Optional[str] = None
    assignee: Optional[str] = None

class TaskTransitionResponse(BaseModel):
    task: Task

class TaskNextRequest(BaseModel):
    statuses: List[TaskStatus] = Field(default_factory=lambda: [TaskStatus.OPEN])

class TaskNextResponse(BaseModel):
    task: Optional[Task]

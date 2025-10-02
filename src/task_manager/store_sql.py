from __future__ import annotations
from typing import List, Optional
from uuid import uuid4, UUID
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session
from sqlalchemy import String, Integer, DateTime, Enum as SAEnum
from task_manager.schemas import Task, TaskStatus

class Base(DeclarativeBase): pass

class TaskRow(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUID str
    description: Mapped[str] = mapped_column(String(500))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[TaskStatus] = mapped_column(SAEnum(TaskStatus), default=TaskStatus.OPEN)
    assignee: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

def to_model(row: TaskRow) -> Task:
    return Task(
        id=UUID(row.id),
        description=row.description,
        priority=row.priority,
        status=row.status,
        assignee=row.assignee,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )

class TaskStore:
    def __init__(self, url: str = "sqlite:///task_manager.db"):
        self.engine = create_engine(url, future=True)
        Base.metadata.create_all(self.engine)

    def add(self, *, description: str, priority: int, assignee: Optional[str]) -> Task:
        now = datetime.now(timezone.utc)
        row = TaskRow(
            id=str(uuid4()),
            description=description,
            priority=priority,
            status=TaskStatus.OPEN,
            assignee=assignee,
            created_at=now,
            updated_at=None,
        )
        with Session(self.engine) as s, s.begin():
            s.add(row)
            s.flush()        # assign generated defaults
            s.refresh(row)   # load all attributes while session is active
            model = to_model(row)
        return model
    
    def get(self, id: UUID) -> Task:
        with Session(self.engine) as s:
            row = s.get(TaskRow, str(id))
            if not row:
                raise ValueError(f"Task {id} not found")
            return to_model(row)

    def list(self) -> List[Task]:
        with Session(self.engine) as s:
            rows = s.query(TaskRow).order_by(TaskRow.created_at.asc()).all()
            return [to_model(r) for r in rows]

    def list_by_status(self, statuses: List[TaskStatus]) -> List[Task]:
        with Session(self.engine) as s:
            rows = s.query(TaskRow).filter(TaskRow.status.in_(statuses)).order_by(TaskRow.created_at.asc()).all()
            return [to_model(r) for r in rows]

    def update(self, id: UUID, **fields) -> Task:
        with Session(self.engine) as s, s.begin():
            row = s.get(TaskRow, str(id))
            if not row:
                raise ValueError(f"Task {id} not found")
            for k, v in fields.items():
                if v is not None:
                    setattr(row, k, v)
            row.updated_at = datetime.now(timezone.utc)
            s.add(row)
            s.flush()
            return to_model(row)

    def delete(self, id: UUID) -> None:
        with Session(self.engine) as s, s.begin():
            row = s.get(TaskRow, str(id))
            if not row:
                raise ValueError(f"Task {id} not found")
            s.delete(row)

    def transition(self, id: UUID, new_status: TaskStatus, assignee: Optional[str]) -> Task:
        fields = {"status": new_status}
        if assignee is not None:
            fields["assignee"] = assignee
        return self.update(id, **fields)

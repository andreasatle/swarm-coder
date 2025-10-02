from __future__ import annotations

from typing import Optional, Sequence

import task_manager.schemas as scm
from task_manager.store_sql import TaskStore


class TaskManagerBackend:
    """Encapsulates task operations backed by TaskStore."""

    def __init__(self, store: Optional[TaskStore] = None) -> None:
        self.store = store or TaskStore()

    # ------------------------------------------------------------------
    # Task CRUD

    def create_task(self, req: scm.TaskCreateRequest) -> scm.TaskCreateResponse:
        task = self.store.add(
            description=req.description,
            priority=req.priority,
            assignee=req.assignee,
        )
        return scm.TaskCreateResponse(task=task)

    def get_task(self, req: scm.TaskGetRequest) -> scm.TaskGetResponse:
        task = self.store.get(req.id)
        return scm.TaskGetResponse(task=task)

    def list_tasks(self, req: scm.TaskListRequest) -> scm.TaskListResponse:
        if req.statuses:
            tasks = self.store.list_by_status(req.statuses)
        else:
            tasks = self.store.list()
        return scm.TaskListResponse(tasks=tasks)

    def update_task(self, req: scm.TaskUpdateRequest) -> scm.TaskUpdateResponse:
        task = self.store.update(
            req.id,
            description=req.description,
            priority=req.priority,
            status=req.status,
            assignee=req.assignee,
        )
        return scm.TaskUpdateResponse(task=task)

    def delete_task(self, req: scm.TaskDeleteRequest) -> scm.TaskDeleteResponse:
        self.store.delete(req.id)
        return scm.TaskDeleteResponse(deleted=req.id)

    # ------------------------------------------------------------------
    # Workflow helpers

    def task_transition(self, req: scm.TaskTransitionRequest) -> scm.TaskTransitionResponse:
        current = self.store.get(req.id)
        allowed = self._allowed_transitions(current.status)
        if req.new_status not in allowed:
            raise ValueError(f"Invalid transition {current.status} -> {req.new_status}")
        task = self.store.transition(req.id, req.new_status, req.assignee)
        return scm.TaskTransitionResponse(task=task)

    def task_next(self, req: scm.TaskNextRequest) -> scm.TaskNextResponse:
        pool = self.store.list_by_status(req.statuses)
        if not pool:
            return scm.TaskNextResponse(task=None)
        top = sorted(pool, key=lambda x: (-x.priority, x.created_at))[0]
        return scm.TaskNextResponse(task=top)

    # ------------------------------------------------------------------
    # Internals

    def _allowed_transitions(self, status: scm.TaskStatus) -> Sequence[scm.TaskStatus]:
        mapping = {
            scm.TaskStatus.OPEN: (
                scm.TaskStatus.IN_PROGRESS,
                scm.TaskStatus.NEEDS_CHANGES,
            ),
            scm.TaskStatus.IN_PROGRESS: (
                scm.TaskStatus.READY_FOR_REVIEW,
                scm.TaskStatus.NEEDS_CHANGES,
                scm.TaskStatus.OPEN,
            ),
            scm.TaskStatus.READY_FOR_REVIEW: (
                scm.TaskStatus.APPROVED,
                scm.TaskStatus.NEEDS_CHANGES,
            ),
            scm.TaskStatus.NEEDS_CHANGES: (
                scm.TaskStatus.OPEN,
                scm.TaskStatus.IN_PROGRESS,
            ),
            scm.TaskStatus.APPROVED: (scm.TaskStatus.APPROVED,),
        }
        return mapping.get(status, tuple())

    # Convenience for tests/services

    def replace_store(self, store: TaskStore) -> None:
        self.store = store

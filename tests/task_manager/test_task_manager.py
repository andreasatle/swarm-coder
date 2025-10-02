import sys
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from task_manager import schemas
from task_manager.backend import TaskManagerBackend
from task_manager.store_sql import TaskStore


@pytest.fixture
def store():
    # use in-memory SQLite for isolation
    return TaskStore(url="sqlite:///:memory:")


@pytest.fixture
def backend(store):
    return TaskManagerBackend(store=store)


def create_sample_task(
    backend,
    *,
    description: str = "Test task",
    priority: int = 1,
    assignee: str = "alice",
    note: str = "note",
    actor: str = "planner",
):
    req = schemas.TaskCreateRequest(
        description=description,
        priority=priority,
        assignee=assignee,
        note=note,
        actor=actor,
    )
    resp = backend.create_task(req)
    return resp.task


def test_create_and_get_task(backend, store):
    t = create_sample_task(backend)
    fetched = backend.get_task(schemas.TaskGetRequest(id=t.id)).task
    assert fetched.id == t.id
    assert fetched.description == "Test task"
    assert fetched.priority == 1
    assert fetched.status == schemas.TaskStatus.OPEN


def test_list_tasks(backend):
    t1 = create_sample_task(backend, priority=2)
    t2 = create_sample_task(backend, priority=0)
    resp = backend.list_tasks(schemas.TaskListRequest())
    ids = [t.id for t in resp.tasks]
    assert set(ids) == {t1.id, t2.id}

    resp2 = backend.list_tasks(
        schemas.TaskListRequest(statuses=[schemas.TaskStatus.OPEN])
    )
    assert all(t.status == schemas.TaskStatus.OPEN for t in resp2.tasks)


def test_update_task(backend):
    t = create_sample_task(backend)
    resp = backend.update_task(
        schemas.TaskUpdateRequest(id=t.id, description="Updated", priority=5)
    )
    updated = resp.task
    assert updated.description == "Updated"
    assert updated.priority == 5
    assert updated.updated_at is not None


def test_delete_task(backend, store):
    t = create_sample_task(backend)
    resp = backend.delete_task(schemas.TaskDeleteRequest(id=t.id))
    assert resp.deleted == t.id
    with pytest.raises(ValueError):
        store.get(t.id)


def test_valid_task_transition(backend):
    t = create_sample_task(backend)
    resp = backend.task_transition(
        schemas.TaskTransitionRequest(
            id=t.id,
            new_status=schemas.TaskStatus.IN_PROGRESS,
            actor="user",
        )
    )
    assert resp.task.status == schemas.TaskStatus.IN_PROGRESS


def test_invalid_task_transition(backend):
    t = create_sample_task(backend)
    # Invalid: directly OPEN -> APPROVED
    with pytest.raises(ValueError):
        backend.task_transition(
            schemas.TaskTransitionRequest(
                id=t.id,
                new_status=schemas.TaskStatus.APPROVED,
                actor="user",
            )
        )


def test_task_next_selection(backend, store):
    # Task with higher priority should be selected
    low = create_sample_task(backend, priority=1)
    high = create_sample_task(backend, priority=10)
    resp = backend.task_next(
        schemas.TaskNextRequest(statuses=[schemas.TaskStatus.OPEN])
    )
    assert resp.task.id == high.id

    # If empty pool, should return None
    store.update(low.id, status=schemas.TaskStatus.APPROVED)
    store.update(high.id, status=schemas.TaskStatus.APPROVED)
    resp2 = backend.task_next(
        schemas.TaskNextRequest(statuses=[schemas.TaskStatus.OPEN])
    )
    assert resp2.task is None

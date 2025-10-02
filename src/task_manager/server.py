from __future__ import annotations
from mcp.server.fastmcp import FastMCP

import task_manager.schemas as scm
from task_manager.backend import TaskManagerBackend


server = FastMCP("task-manager")
backend = TaskManagerBackend()

@server.tool("create_task", "Create a task")
def create_task(req: scm.TaskCreateRequest) -> scm.TaskCreateResponse:
    return backend.create_task(req)

@server.tool("get_task", "Fetch by id")
def get_task(req: scm.TaskGetRequest) -> scm.TaskGetResponse:
    return backend.get_task(req)

@server.tool("list_tasks", "List tasks")
def list_tasks(req: scm.TaskListRequest) -> scm.TaskListResponse:
    return backend.list_tasks(req)

@server.tool("update_task", "Update fields")
def update_task(req: scm.TaskUpdateRequest) -> scm.TaskUpdateResponse:
    return backend.update_task(req)

@server.tool("delete_task", "Delete task")
def delete_task(req: scm.TaskDeleteRequest) -> scm.TaskDeleteResponse:
    return backend.delete_task(req)

@server.tool("task_transition", "Change status (validates locally)")
def task_transition(req: scm.TaskTransitionRequest) -> scm.TaskTransitionResponse:
    return backend.task_transition(req)

@server.tool("task_next", "Top-priority task from statuses")
def task_next(req: scm.TaskNextRequest) -> scm.TaskNextResponse:
    return backend.task_next(req)

def main() -> None:
    server.run()

if __name__ == "__main__":
    main()

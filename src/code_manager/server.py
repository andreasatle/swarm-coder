from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from code_manager.backend import CodeManagerBackend
import code_manager.schemas as scm


server = FastMCP("code-manager")
backend = CodeManagerBackend()


@server.tool("repo_init", "Initialize or return an existing repository")
def repo_init(req: scm.RepoInitRequest) -> scm.RepoInitResponse:
    return backend.repo_init(req)


@server.tool("branch_create", "Create a branch if missing")
def branch_create(req: scm.BranchCreateRequest) -> scm.BranchCreateResponse:
    return backend.branch_create(req)


@server.tool("branch_delete", "Delete a branch")
def branch_delete(req: scm.BranchDeleteRequest) -> scm.BranchDeleteResponse:
    return backend.branch_delete(req)


@server.tool("worktree_create", "Create or reuse a worktree for the branch")
def worktree_create(req: scm.WorktreeCreateRequest) -> scm.WorktreeCreateResponse:
    return backend.worktree_create(req)


@server.tool("worktree_remove", "Remove a worktree")
def worktree_remove(req: scm.WorktreeRemoveRequest) -> scm.WorktreeRemoveResponse:
    return backend.worktree_remove(req)


@server.tool("file_write", "Write file contents within a worktree")
def file_write(req: scm.FileWriteRequest) -> scm.FileWriteResponse:
    return backend.file_write(req)


@server.tool("file_read", "Read file contents within a worktree")
def file_read(req: scm.FileReadRequest) -> scm.FileReadResponse:
    return backend.file_read(req)


@server.tool("file_list", "List directory contents within a worktree")
def file_list(req: scm.FileListRequest) -> scm.FileListResponse:
    return backend.file_list(req)


@server.tool("commit", "Commit changes in the worktree")
def commit(req: scm.CommitRequest) -> scm.CommitResponse:
    return backend.commit(req)


@server.tool("push", "Push branch to remote")
def push(req: scm.PushRequest) -> scm.PushResponse:
    return backend.push(req)


@server.tool("open_pull_request", "Record a pull request for the branch")
def open_pull_request(req: scm.OpenPullRequestRequest) -> scm.OpenPullRequestResponse:
    return backend.open_pull_request(req)


@server.tool("merge_pull_request", "Merge a pull request into the target")
def merge_pull_request(req: scm.MergePullRequestRequest) -> scm.MergePullRequestResponse:
    return backend.merge_pull_request(req)


@server.tool("bind_task", "Associate a task with a branch/worktree")
def bind_task(req: scm.BindTaskRequest) -> scm.BindTaskResponse:
    return backend.bind_task(req)


@server.tool("lookup_by_task", "Find branch/worktree bindings for a task")
def lookup_by_task(req: scm.LookupByTaskRequest) -> scm.LookupByTaskResponse:
    return backend.lookup_by_task(req)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()

from __future__ import annotations
from typing import List, Optional, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class RepoRef(BaseModel):
    repo_name: str


class BranchRef(BaseModel):
    repo: RepoRef
    branch_name: str


class WorktreeRef(BaseModel):
    repo: RepoRef
    worktree_path: str
    branch_name: str


class CommitRef(BaseModel):
    repo: RepoRef
    branch_name: str
    sha: str


class PullRequestRef(BaseModel):
    repo: RepoRef
    branch_name: str
    pr_url: Optional[str] = None
    pr_id: Optional[str] = None


class TaskBinding(BaseModel):
    task_id: UUID
    repo: RepoRef
    branch_name: str
    worktree_path: str


class RepoInitRequest(BaseModel):
    repo_name: str
    remote_url: Optional[str] = None


class RepoInitResponse(BaseModel):
    repo: RepoRef


class BranchCreateRequest(BaseModel):
    repo: RepoRef
    base: str = "main"
    branch_name: str
    task_id: Optional[UUID] = None


class BranchCreateResponse(BaseModel):
    branch: BranchRef


class BranchDeleteRequest(BaseModel):
    branch: BranchRef
    force: bool = False


class BranchDeleteResponse(BaseModel):
    deleted: bool


class WorktreeCreateRequest(BaseModel):
    branch: BranchRef
    worktree_path: Optional[str] = None
    task_id: Optional[UUID] = None


class WorktreeCreateResponse(BaseModel):
    worktree: WorktreeRef


class WorktreeRemoveRequest(BaseModel):
    worktree: WorktreeRef
    force: bool = False


class WorktreeRemoveResponse(BaseModel):
    removed: bool


class FileWriteRequest(BaseModel):
    worktree: WorktreeRef
    path: str
    content: str
    create_dirs: bool = True


class FileWriteResponse(BaseModel):
    ok: bool


class FileReadRequest(BaseModel):
    worktree: WorktreeRef
    path: str


class FileReadResponse(BaseModel):
    content: str


class FileListEntry(BaseModel):
    name: str
    is_dir: bool
    size: Optional[int] = None


class FileListRequest(BaseModel):
    worktree: WorktreeRef
    path: str = "."


class FileListResponse(BaseModel):
    entries: List[FileListEntry]


class CommitRequest(BaseModel):
    worktree: WorktreeRef
    message: str
    add_paths: List[str] = Field(default_factory=lambda: ["."])


class CommitResponse(BaseModel):
    commit: CommitRef


class PushRequest(BaseModel):
    branch: BranchRef
    remote: str = "origin"
    set_upstream: bool = True


class PushResponse(BaseModel):
    ok: bool


class OpenPullRequestRequest(BaseModel):
    branch: BranchRef
    target: str = "main"
    title: str
    body: Optional[str] = None


class OpenPullRequestResponse(BaseModel):
    pr: PullRequestRef


class MergePullRequestRequest(BaseModel):
    pr: PullRequestRef
    strategy: Literal["merge", "squash", "rebase"] = "merge"


class MergePullRequestResponse(BaseModel):
    merged: bool
    merge_commit: Optional[CommitRef] = None


class BindTaskRequest(BaseModel):
    task_id: UUID
    branch: BranchRef
    worktree_path: str


class BindTaskResponse(BaseModel):
    binding: TaskBinding


class LookupByTaskRequest(BaseModel):
    task_id: UUID


class LookupByTaskResponse(BaseModel):
    bindings: List[TaskBinding]

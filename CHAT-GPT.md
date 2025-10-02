# Agentic-Swarm Coder — Project Definition (MCP, WebSocket, Pydantic)

This document specifies the **architecture**, **contracts**, and **tooling APIs** (request/response schemas and tool signatures) for an agentic swarm system composed of independent MCP servers. It deliberately avoids implementation details and contains **only** Pydantic models plus API headers (think “.h files”) so you can implement components independently without code churn.

---

## 0) High-level Overview

### Goals

* **Independent MCP servers** for: **Task Manager**, **Code Manager**, **Planner-Router**, **Coder-Router**, **Reviewer-Router**.
* **WebSocket MCP** transport (one port per server). No shared stdio.
* **Clean separation of concerns**:

  * **Task Manager (MCP)**: the source of truth for task lifecycle, priority, status, and audit events.
  * **Code Manager (MCP)**: unified “project ops” over repo(s): git branches, worktrees, file I/O, commits, pushes, PRs.
  * **Routers (MCP + agents inside)**: each hosts one (or later multiple) OpenAI agent(s) specialized for planning/coding/review. Routers speak **only** to Task Manager + Code Manager via MCP tools (never to each other).
* **Concurrency safety**: tasks are *claimed* atomically to avoid two coders colliding.
* **Extensibility**: later add multiple workers behind each router (model routing, voting, etc.) without changing cross-server contracts.

### Transport & Identity

* Each MCP server runs on its **own port** (e.g., Task Manager :7001, Planner :7002, Code Manager :7003, etc.).
* Each Router connects out to the servers it needs (Planner→Task Manager; Coder/Reviewer→Task & Code Manager).
* Authentication/identity is out of scope here; reserve headers/fields for `actor` strings.

### Subscription vs Polling

* Default to **pull + atomic claim** (simple & robust).
* Provide **optional subscription** for future push flows (event stream with cursor tokens), but design the system to work without it.

---

## 1) Shared Types & Error Model

These types are shared across servers to keep contracts consistent.

```python
from __future__ import annotations
from typing import Optional, List, Literal
from uuid import UUID
from datetime import datetime
from pydantic import BaseModel, Field
from enum import Enum


class TaskStatus(str, Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    READY_FOR_REVIEW = "ready_for_review"
    APPROVED = "approved"
    NEEDS_CHANGES = "needs_changes"


class Priority(int):
    """0..100 semantic; higher = more urgent."""


class Actor(BaseModel):
    id: str = Field(..., description="Human or service identity string")


class ErrorKind(str, Enum):
    VALIDATION = "validation"
    CONFLICT = "conflict"
    NOT_FOUND = "not_found"
    PERMISSION = "permission"
    INTERNAL = "internal"
    PRECONDITION = "precondition"


class ApiError(BaseModel):
    kind: ErrorKind
    message: str
    details: Optional[dict] = None
```

---

## 2) Task Manager (MCP)

### Purpose

The **canonical task backlog**. Holds tasks, priorities, statuses, audit history; provides atomic claiming and optional event streaming.

### Data Model (public)

```python
class Task(BaseModel):
    id: UUID
    description: str
    status: TaskStatus
    priority: int = Field(0, ge=0, le=100)
    assignee: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

class TaskEvent(BaseModel):
    id: int
    timestamp: datetime
    task_id: UUID
    action: str
    actor: str
    previous_status: Optional[TaskStatus] = None
    status: TaskStatus
    note: Optional[str] = None
```

### Tools (namespaced suggestions)

**`task.create`**

```python
class TaskCreateRequest(BaseModel):
    description: str
    priority: int = 0
    assignee: Optional[str] = None
    note: Optional[str] = None
    actor: Actor

class TaskCreateResponse(BaseModel):
    task: Task
```

**`task.get`**

```python
class TaskGetRequest(BaseModel):
    id: UUID

class TaskGetResponse(BaseModel):
    task: Task
```

**`task.list`**

```python
class TaskListRequest(BaseModel):
    statuses: Optional[List[TaskStatus]] = None
    limit: int = Field(100, ge=1, le=1000)
    offset: int = Field(0, ge=0)

class TaskListResponse(BaseModel):
    tasks: List[Task]
```

**`task.update`**

```python
class TaskUpdateRequest(BaseModel):
    id: UUID
    description: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=100)
    assignee: Optional[str] = None
    note: Optional[str] = None
    actor: Actor

class TaskUpdateResponse(BaseModel):
    task: Task
```

**`task.transition`** (self-contained guard rails)

```python
class TaskTransitionRequest(BaseModel):
    id: UUID
    new_status: TaskStatus
    assignee: Optional[str] = None
    note: Optional[str] = None
    actor: Actor

class TaskTransitionResponse(BaseModel):
    task: Task
```

**`task.next`** (priority then FIFO)

```python
class TaskNextRequest(BaseModel):
    statuses: List[TaskStatus] = Field(default_factory=lambda: [TaskStatus.OPEN])

class TaskNextResponse(BaseModel):
    task: Optional[Task]
```

**`task.claim`** (atomic claim to prevent races)

```python
class TaskClaimRequest(BaseModel):
    id: UUID
    actor: Actor
    note: Optional[str] = None

class TaskClaimResponse(BaseModel):
    task: Task
```

**`task.history`**

```python
class TaskHistoryRequest(BaseModel):
    id: UUID
    limit: int = Field(100, ge=1, le=1000)
    offset: int = Field(0, ge=0)

class TaskHistoryResponse(BaseModel):
    events: List[TaskEvent]
```

**`task.events.subscribe`** (optional push model)

```python
class EventsSubscribeRequest(BaseModel):
    since: Optional[int] = None
    max_batch: int = Field(100, ge=1, le=1000)

class EventsSubscribeResponse(BaseModel):
    events: List[TaskEvent]
    next: Optional[int] = None
```

**State Transition Rules (documented, enforced server-side)**

* `OPEN → IN_PROGRESS` (claim)
* `IN_PROGRESS → READY_FOR_REVIEW` (submit)
* `READY_FOR_REVIEW → APPROVED | NEEDS_CHANGES`
* `NEEDS_CHANGES → OPEN | IN_PROGRESS` (rework)
* `APPROVED → (terminal)`

---

## 3) Code Manager (MCP)

### Purpose

Unifies **git** and **filesystem** operations behind one MCP. Manages **branches, worktrees, file I/O, commits, push, PRs** per task **without** Task Manager knowing git internals. Supports **multiple concurrent worktrees** so multiple coders/reviewers can operate independently.

### Key Concepts

* **Repo**: an initialized Git repository (bare or non-bare).
* **Worktree**: a checked-out directory bound to a branch; ephemeral per branch lifecycle.
* **Branch**: may be many-to-one with tasks (retries/abandon/redo).
* **PR**: opened from a branch to a target (e.g., `main`).

### Data Model

```python
class RepoRef(BaseModel):
    repo_name: str  # or a UUID, your choice

class BranchRef(BaseModel):
    repo: RepoRef
    branch_name: str

class WorktreeRef(BaseModel):
    repo: RepoRef
    worktree_path: str  # absolute path on the sandbox FS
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
```

### Tools

**Repo lifecycle**

```python
class RepoInitRequest(BaseModel):
    repo_name: str
    remote_url: Optional[str] = None  # optional

class RepoInitResponse(BaseModel):
    repo: RepoRef
```

**Branch lifecycle**

```python
class BranchCreateRequest(BaseModel):
    repo: RepoRef
    base: str = "main"
    branch_name: str
    task_id: Optional[UUID] = None  # optional linkage

class BranchCreateResponse(BaseModel):
    branch: BranchRef

class BranchDeleteRequest(BaseModel):
    branch: BranchRef
    force: bool = False

class BranchDeleteResponse(BaseModel):
    deleted: bool
```

**Worktree lifecycle**

```python
class WorktreeCreateRequest(BaseModel):
    branch: BranchRef
    worktree_path: Optional[str] = None  # if None, server chooses
    task_id: Optional[UUID] = None

class WorktreeCreateResponse(BaseModel):
    worktree: WorktreeRef

class WorktreeRemoveRequest(BaseModel):
    worktree: WorktreeRef
    force: bool = False

class WorktreeRemoveResponse(BaseModel):
    removed: bool
```

**File I/O (scoped to a worktree)**

```python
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

class FileListRequest(BaseModel):
    worktree: WorktreeRef
    path: str = "."

class FileListEntry(BaseModel):
    name: str
    is_dir: bool
    size: Optional[int] = None

class FileListResponse(BaseModel):
    entries: List[FileListEntry]
```

**Git ops**

```python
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
```

**Task association queries**

```python
class BindTaskRequest(BaseModel):
    task_id: UUID
    branch: BranchRef
    worktree_path: str

class BindTaskResponse(BaseModel):
    binding: TaskBinding

class LookupByTaskRequest(BaseModel):
    task_id: UUID

class LookupByTaskResponse(BaseModel):
    bindings: List[TaskBinding]  # may be multiple attempts
```

---

## 4) Planner-Router (MCP with agents inside)

### Purpose

Accepts a **goal** and returns **proposed tasks** (description, priority, suggested branch names). It writes tasks via Task Manager tools. It does **not** talk to Coder/Reviewer directly.

### Contracts

**Planning**

```python
class PlanRequest(BaseModel):
    goal: str

class TaskSpec(BaseModel):
    description: str
    priority: int = Field(0, ge=0, le=100)
    assignee: Optional[str] = Field(default="coder")
    suggested_branch: Optional[str] = None

class PlanResponse(BaseModel):
    tasks: List[TaskSpec]
```

**Tool exposed by Planner-Router for orchestration (optional)**

```python
# Typically the orchestrator calls this once, then the planner pushes tasks into Task Manager.

class PlannerRunRequest(BaseModel):
    goal: str
    actor: Actor

class PlannerRunResponse(BaseModel):
    planned: List[Task]  # the tasks actually created in Task Manager
```

**Planner internal dependencies (consumed tools, not exposed)**

* `task.create` (Task Manager)
* (optional) `task.events.subscribe` if Planner wants to watch for “no more OPEN tasks”.

---

## 5) Coder-Router (MCP with agents inside)

### Purpose

When ready, it **pulls and claims** the next `OPEN` task, creates/looks up a branch + worktree in Code Manager, edits files, commits, pushes, opens a PR, and transitions the task to `READY_FOR_REVIEW`.

### Contracts

**Kickoff**

```python
class CodeKickRequest(BaseModel):
    # optional way to start; in pull mode the coder can just loop internally
    actor: Actor
    statuses: List[TaskStatus] = Field(default_factory=lambda: [TaskStatus.OPEN])

class CodeKickResponse(BaseModel):
    started: bool
```

**Result envelope (telemetry only)**

```python
class CodeResult(BaseModel):
    task: Task
    branch: BranchRef
    worktree: WorktreeRef
    commit: Optional[CommitRef] = None
    pr: Optional[PullRequestRef] = None
```

**Tool exposed by Coder-Router (optional)**

```python
class CoderTickRequest(BaseModel):
    actor: Actor

class CoderTickResponse(BaseModel):
    processed: Optional[CodeResult] = None
    idle: bool = False
```

**Coder internal dependencies (consumed tools):**

* Task Manager: `task.next`, `task.claim`, `task.update`, `task.transition`
* Code Manager: `branch.create`, `worktree.create`, `file.write/read/list`, `commit.create`, `push`, `pr.open`

---

## 6) Reviewer-Router (MCP with agents inside)

### Purpose

Polls for `READY_FOR_REVIEW` tasks, checks diff/context via Code Manager, then **approves** (merges PR and transitions to `APPROVED`) or **requests changes** (transition to `NEEDS_CHANGES`).

### Contracts

**Review request/response**

```python
class ReviewKickRequest(BaseModel):
    actor: Actor
    statuses: List[TaskStatus] = Field(default_factory=lambda: [TaskStatus.READY_FOR_REVIEW])

class ReviewDecision(str, Enum):
    APPROVE = "approve"
    REQUEST_CHANGES = "request_changes"

class ReviewOutcome(BaseModel):
    task: Task
    decision: ReviewDecision
    note: Optional[str] = None
    pr: Optional[PullRequestRef] = None
    merge_commit: Optional[CommitRef] = None

class ReviewKickResponse(BaseModel):
    processed: Optional[ReviewOutcome] = None
    idle: bool = False
```

**Reviewer internal dependencies (consumed tools):**

* Task Manager: `task.next`, `task.update`, `task.transition`
* Code Manager: `lookup.by_task`, `pr.open` (if coder didn’t), `pr.merge`, `file.read` (to review files), optional diff helpers (could be future tool).

**Transitions performed:**

* On approve: `READY_FOR_REVIEW → APPROVED`
* On request changes: `READY_FOR_REVIEW → NEEDS_CHANGES`

---

## 7) Lifecycle & Flow (No Orchestrator Required)

1. **Boot order**: Start MCP servers on ports:
   Task Manager (7001), Code Manager (7003), Planner-Router (7002), Coder-Router (7004), Reviewer-Router (7005).
   Each Router **dials out** (WebSocket) to the servers it needs.
2. **Planning**:

   * A human or a minimal “kick” calls `PlannerRunRequest(goal)`.
   * Planner produces `TaskSpec[]`, calls `task.create` for each, done.
3. **Coding**:

   * Coder polls `task.next(statuses=[OPEN])`.
   * For a task: `task.claim`; `branch.create`; `worktree.create`; `file.*` edits; `commit`; `push`; `pr.open`; `task.transition(... READY_FOR_REVIEW)`.
4. **Review**:

   * Reviewer polls `task.next(statuses=[READY_FOR_REVIEW])`.
   * For a task: inspect via Code Manager; if approve: `pr.merge`, `task.transition(... APPROVED)`; else `task.transition(... NEEDS_CHANGES)` with note.
5. **Completion**:

   * When Task Manager shows **no** non-terminal tasks, system is finished.

> If you prefer **subscriptions**, the same routers can also call `task.events.subscribe` and react to events; polling remains the fallback.

---

## 8) Concurrency, Idempotency, and Race-Proofing

* **Atomic Claim**: `task.claim` must be atomic server-side; return `CONFLICT` if already claimed.
* **Idempotent Ops**: `branch.create` with same name returns existing reference if already created; `worktree.create` similarly.
* **Retry Semantics**: All routers must be prepared for `CONFLICT` and `PRECONDITION` errors and retry or skip gracefully.

---

## 9) Port & Deployment Convention (example)

* Task Manager (MCP WS): `ws://localhost:7001`
* Planner-Router (MCP WS): `ws://localhost:7002` (connects to 7001)
* Code Manager (MCP WS): `ws://localhost:7003`
* Coder-Router (MCP WS): `ws://localhost:7004` (connects to 7001 & 7003)
* Reviewer-Router (MCP WS): `ws://localhost:7005` (connects to 7001 & 7003)

Each router reads env vars for endpoints, e.g.:

* `TASK_MANAGER_URL`, `CODE_MANAGER_URL`, etc.

---

## 10) Minimal Tool Index (for quick reference)

* **Task Manager**

  * `task.create` (TaskCreateRequest→TaskCreateResponse)
  * `task.get` (TaskGetRequest→TaskGetResponse)
  * `task.list` (TaskListRequest→TaskListResponse)
  * `task.update` (TaskUpdateRequest→TaskUpdateResponse)
  * `task.transition` (TaskTransitionRequest→TaskTransitionResponse)
  * `task.next` (TaskNextRequest→TaskNextResponse)
  * `task.claim` (TaskClaimRequest→TaskClaimResponse)
  * `task.history` (TaskHistoryRequest→TaskHistoryResponse)
  * `task.events.subscribe` (EventsSubscribeRequest→EventsSubscribeResponse)

* **Code Manager**

  * `repo.init` (RepoInitRequest→RepoInitResponse)
  * `branch.create` (BranchCreateRequest→BranchCreateResponse)
  * `branch.delete` (BranchDeleteRequest→BranchDeleteResponse)
  * `worktree.create` (WorktreeCreateRequest→WorktreeCreateResponse)
  * `worktree.remove` (WorktreeRemoveRequest→WorktreeRemoveResponse)
  * `file.write` (FileWriteRequest→FileWriteResponse)
  * `file.read` (FileReadRequest→FileReadResponse)
  * `file.list` (FileListRequest→FileListResponse)
  * `commit.create` (CommitRequest→CommitResponse)
  * `push` (PushRequest→PushResponse)
  * `pr.open` (OpenPullRequestRequest→OpenPullRequestResponse)
  * `pr.merge` (MergePullRequestRequest→MergePullRequestResponse)
  * `bind.task` (BindTaskRequest→BindTaskResponse)
  * `lookup.by_task` (LookupByTaskRequest→LookupByTaskResponse)

* **Routers (exposed, optional)**

  * Planner: `planner.run` (PlannerRunRequest→PlannerRunResponse)
  * Coder: `coder.tick` (CoderTickRequest→CoderTickResponse)
  * Reviewer: `reviewer.tick` (ReviewKickRequest→ReviewKickResponse)

---

## 11) Non-Goals and Future Extensions

* **Auth, ACLs, multi-tenant**: add later (fields exist for `actor`, `repo_name`).
* **Diff tools**: Code Manager could expose `diff.branch` or `diff.paths` later for richer review.
* **Multi-agent strategy**: Routers may host multiple agents and implement selection/voting without changing external contracts.
* **PR approvals >1**: Reviewer-Router policy can require N approvals before merging; still the same `task.transition` API.

---

## 12) Implementation Guidance (non-code)

* Implement each MCP as a small process with **FastMCP** (or your chosen Python MCP server) and a `run_websocket(port=...)`.
* Each Router, upon boot:

  * Creates **outbound MCP clients** to Task Manager (& Code Manager for Coder/Reviewer).
  * Enters a loop: **poll → claim → act → transition** (or subscribes and reacts to events).
* Keep **Task Manager DB** minimal (task table + events/audit). Keep **Code Manager DB** minimal (binding table). Use **worktrees** for parallel branches safely.

---

This is the complete **project definition** with abstract contracts and Pydantic models only. You can implement and evolve each MCP independently while preserving system behavior and interoperability.

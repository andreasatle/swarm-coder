from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from code_manager import schemas as scm


class Base(DeclarativeBase):
    """SQLAlchemy declarative base for code manager metadata."""


class RepoRow(Base):
    __tablename__ = "repos"
    name: Mapped[str] = mapped_column(String(255), primary_key=True)
    path: Mapped[str] = mapped_column(String(1024), unique=True)


class PullRequestRow(Base):
    __tablename__ = "pull_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repo_name: Mapped[str] = mapped_column(String(255))
    branch_name: Mapped[str] = mapped_column(String(255))
    target: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(1024))
    body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    merged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    merge_commit_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class BindingRow(Base):
    __tablename__ = "bindings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(36), index=True)
    repo_name: Mapped[str] = mapped_column(String(255))
    branch_name: Mapped[str] = mapped_column(String(255))
    worktree_path: Mapped[str] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CodeManagerBackend:
    """Implements Code Manager operations over git and the local filesystem."""

    def __init__(self, base_dir: Optional[Path | str] = None, db_url: Optional[str] = None) -> None:
        raw_base = base_dir or os.environ.get("CODE_MANAGER_ROOT", "./code_manager_workspace")
        self.base_dir = Path(raw_base).expanduser().resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

        if db_url:
            self.engine = create_engine(db_url, future=True)
        else:
            db_path = self.base_dir / "code_manager.db"
            self.engine = create_engine(f"sqlite:///{db_path}", future=True)

        Base.metadata.create_all(self.engine)

    # ------------------------------------------------------------------
    # Git helpers

    def _repo_path(self, repo_name: str) -> Path:
        path = self.base_dir / repo_name
        return path

    def _run_git(self, cwd: Path, *args: str, check: bool = True) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
        )
        if check and result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "git error")
        return result.stdout.strip()

    def _ensure_repo_exists(self, repo_name: str) -> Path:
        path = self._repo_path(repo_name)
        if not (path / ".git").exists():
            raise ValueError(f"Repository '{repo_name}' is not initialized")
        return path

    def _branch_exists(self, repo_path: Path, branch_name: str) -> bool:
        try:
            self._run_git(repo_path, "rev-parse", "--verify", branch_name)
            return True
        except RuntimeError:
            return False

    def _worktree_registered(self, repo_path: Path, worktree_path: Path) -> bool:
        porcelain = self._run_git(repo_path, "worktree", "list", "--porcelain")
        for block in porcelain.split("\n\n"):
            for line in block.splitlines():
                if line.startswith("worktree "):
                    _, value = line.split(" ", 1)
                    if Path(value).resolve() == worktree_path.resolve():
                        return True
        return False

    def _ensure_within(self, base: Path, candidate: Path) -> Path:
        resolved_base = base.resolve()
        resolved_candidate = candidate.resolve()
        if resolved_base not in resolved_candidate.parents and resolved_base != resolved_candidate:
            raise ValueError("Path escapes worktree root")
        return resolved_candidate

    # ------------------------------------------------------------------
    # Repos / branches / worktrees

    def repo_init(self, req: scm.RepoInitRequest) -> scm.RepoInitResponse:
        repo_path = self._repo_path(req.repo_name)
        repo_path.mkdir(parents=True, exist_ok=True)
        git_dir = repo_path / ".git"
        if not git_dir.exists():
            self._run_git(repo_path, "init")

        if req.remote_url:
            try:
                self._run_git(repo_path, "remote", "get-url", "origin")
            except RuntimeError:
                self._run_git(repo_path, "remote", "add", "origin", req.remote_url)

        with Session(self.engine) as session, session.begin():
            existing = session.get(RepoRow, req.repo_name)
            if existing:
                existing.path = str(repo_path)
                session.add(existing)
            else:
                session.add(RepoRow(name=req.repo_name, path=str(repo_path)))

        return scm.RepoInitResponse(repo=scm.RepoRef(repo_name=req.repo_name))

    def branch_create(self, req: scm.BranchCreateRequest) -> scm.BranchCreateResponse:
        repo_path = self._ensure_repo_exists(req.repo.repo_name)
        if not self._branch_exists(repo_path, req.branch_name):
            base_ref = req.base
            try:
                self._run_git(repo_path, "rev-parse", "--verify", base_ref)
            except RuntimeError:
                remote_ref = f"origin/{req.base}"
                self._run_git(repo_path, "fetch", "origin", req.base)
                base_ref = remote_ref
                self._run_git(repo_path, "rev-parse", "--verify", base_ref)
            self._run_git(repo_path, "branch", req.branch_name, base_ref)
        return scm.BranchCreateResponse(
            branch=scm.BranchRef(repo=req.repo, branch_name=req.branch_name)
        )

    def branch_delete(self, req: scm.BranchDeleteRequest) -> scm.BranchDeleteResponse:
        repo_path = self._ensure_repo_exists(req.branch.repo.repo_name)
        args = ["branch", "-D" if req.force else "-d", req.branch.branch_name]
        self._run_git(repo_path, *args)
        return scm.BranchDeleteResponse(deleted=True)

    def worktree_create(self, req: scm.WorktreeCreateRequest) -> scm.WorktreeCreateResponse:
        repo_path = self._ensure_repo_exists(req.branch.repo.repo_name)
        branch_name = req.branch.branch_name
        if not self._branch_exists(repo_path, branch_name):
            raise ValueError(f"Branch '{branch_name}' does not exist")

        if req.worktree_path:
            target_path = Path(req.worktree_path).expanduser()
            if not target_path.is_absolute():
                target_path = (self.base_dir / req.worktree_path).resolve()
        else:
            base = self.base_dir / req.branch.repo.repo_name / "worktrees" / branch_name
            base.mkdir(parents=True, exist_ok=True)
            target_path = base / "wt"
            counter = 0
            while target_path.exists():
                counter += 1
                target_path = base / f"wt{counter}"

        target_path.parent.mkdir(parents=True, exist_ok=True)

        if not self._worktree_registered(repo_path, target_path):
            self._run_git(repo_path, "worktree", "add", str(target_path), branch_name)

        return scm.WorktreeCreateResponse(
            worktree=scm.WorktreeRef(
                repo=req.branch.repo,
                worktree_path=str(target_path),
                branch_name=branch_name,
            )
        )

    def worktree_remove(self, req: scm.WorktreeRemoveRequest) -> scm.WorktreeRemoveResponse:
        repo_path = self._ensure_repo_exists(req.worktree.repo.repo_name)
        args = ["worktree", "remove"]
        if req.force:
            args.append("--force")
        args.append(req.worktree.worktree_path)
        self._run_git(repo_path, *args)
        return scm.WorktreeRemoveResponse(removed=True)

    # ------------------------------------------------------------------
    # File operations

    def _resolve_in_worktree(self, worktree: scm.WorktreeRef, relative: str) -> Path:
        base = Path(worktree.worktree_path).expanduser()
        candidate = base / relative
        return self._ensure_within(base, candidate)

    def file_write(self, req: scm.FileWriteRequest) -> scm.FileWriteResponse:
        target = self._resolve_in_worktree(req.worktree, req.path)
        if req.create_dirs:
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(req.content)
        return scm.FileWriteResponse(ok=True)

    def file_read(self, req: scm.FileReadRequest) -> scm.FileReadResponse:
        target = self._resolve_in_worktree(req.worktree, req.path)
        if not target.exists():
            raise FileNotFoundError(str(target))
        return scm.FileReadResponse(content=target.read_text())

    def file_list(self, req: scm.FileListRequest) -> scm.FileListResponse:
        target_dir = self._resolve_in_worktree(req.worktree, req.path)
        if not target_dir.exists():
            raise FileNotFoundError(str(target_dir))
        entries: list[scm.FileListEntry] = []
        for entry in sorted(target_dir.iterdir()):
            stat = entry.stat()
            entries.append(
                scm.FileListEntry(
                    name=entry.name,
                    is_dir=entry.is_dir(),
                    size=None if entry.is_dir() else stat.st_size,
                )
            )
        return scm.FileListResponse(entries=entries)

    # ------------------------------------------------------------------
    # Git ops

    def commit(self, req: scm.CommitRequest) -> scm.CommitResponse:
        worktree_path = Path(req.worktree.worktree_path).expanduser()
        for path in req.add_paths:
            self._run_git(worktree_path, "add", path)
        self._run_git(worktree_path, "commit", "-m", req.message)
        sha = self._run_git(worktree_path, "rev-parse", "HEAD")
        return scm.CommitResponse(
            commit=scm.CommitRef(
                repo=req.worktree.repo,
                branch_name=req.worktree.branch_name,
                sha=sha,
            )
        )

    def push(self, req: scm.PushRequest) -> scm.PushResponse:
        repo_path = self._ensure_repo_exists(req.branch.repo.repo_name)
        args: list[str] = ["push", req.remote, req.branch.branch_name]
        if req.set_upstream:
            args.insert(1, "-u")
        self._run_git(repo_path, *args)
        return scm.PushResponse(ok=True)

    # ------------------------------------------------------------------
    # Pull requests

    def open_pull_request(self, req: scm.OpenPullRequestRequest) -> scm.OpenPullRequestResponse:
        now = datetime.now(timezone.utc)
        with Session(self.engine) as session, session.begin():
            row = PullRequestRow(
                repo_name=req.branch.repo.repo_name,
                branch_name=req.branch.branch_name,
                target=req.target,
                title=req.title,
                body=req.body,
                status="open",
                created_at=now,
            )
            session.add(row)
            session.flush()
            pr_id = str(row.id)
        pr_ref = scm.PullRequestRef(
            repo=req.branch.repo,
            branch_name=req.branch.branch_name,
            pr_id=pr_id,
            pr_url=f"local://{req.branch.repo.repo_name}/pr/{pr_id}",
        )
        return scm.OpenPullRequestResponse(pr=pr_ref)

    def merge_pull_request(self, req: scm.MergePullRequestRequest) -> scm.MergePullRequestResponse:
        with Session(self.engine) as session, session.begin():
            row = session.get(PullRequestRow, int(req.pr.pr_id or 0)) if req.pr.pr_id else None
            if not row:
                raise ValueError("Pull request not found")
            if row.status == "merged":
                commit = scm.CommitRef(
                    repo=req.pr.repo,
                    branch_name=row.target,
                    sha=row.merge_commit_sha or "",
                )
                return scm.MergePullRequestResponse(merged=True, merge_commit=commit)

            repo_path = self._ensure_repo_exists(row.repo_name)
            current_branch = self._run_git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")
            merge_sha = ""
            try:
                self._run_git(repo_path, "checkout", row.target)
                if req.strategy == "rebase":
                    raise NotImplementedError("Rebase strategy is not supported yet")
                merge_args = ["merge"]
                if req.strategy == "squash":
                    merge_args.append("--squash")
                merge_args.append(row.branch_name)
                self._run_git(repo_path, *merge_args)
                merge_sha = self._run_git(repo_path, "rev-parse", "HEAD")
            finally:
                if current_branch != row.target:
                    self._run_git(repo_path, "checkout", current_branch)

            row.status = "merged"
            row.merged_at = datetime.now(timezone.utc)
            row.merge_commit_sha = merge_sha
            target_branch = row.target
            session.add(row)

        commit_ref = scm.CommitRef(
            repo=req.pr.repo,
            branch_name=target_branch,
            sha=merge_sha,
        )
        return scm.MergePullRequestResponse(merged=True, merge_commit=commit_ref)

    # ------------------------------------------------------------------
    # Task bindings

    def bind_task(self, req: scm.BindTaskRequest) -> scm.BindTaskResponse:
        now = datetime.now(timezone.utc)
        binding = BindingRow(
            task_id=str(req.task_id),
            repo_name=req.branch.repo.repo_name,
            branch_name=req.branch.branch_name,
            worktree_path=req.worktree_path,
            created_at=now,
        )
        with Session(self.engine) as session, session.begin():
            session.add(binding)

        return scm.BindTaskResponse(
            binding=scm.TaskBinding(
                task_id=req.task_id,
                repo=req.branch.repo,
                branch_name=req.branch.branch_name,
                worktree_path=req.worktree_path,
            )
        )

    def lookup_by_task(self, req: scm.LookupByTaskRequest) -> scm.LookupByTaskResponse:
        with Session(self.engine) as session:
            rows = session.scalars(
                select(BindingRow).where(BindingRow.task_id == str(req.task_id))
            ).all()
        bindings = [
            scm.TaskBinding(
                task_id=req.task_id,
                repo=scm.RepoRef(repo_name=row.repo_name),
                branch_name=row.branch_name,
                worktree_path=row.worktree_path,
            )
            for row in rows
        ]
        return scm.LookupByTaskResponse(bindings=bindings)

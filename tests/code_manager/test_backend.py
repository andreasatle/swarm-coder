import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session as SASession

SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from code_manager import schemas as scm
from code_manager.backend import (
    BindingRow,
    CodeManagerBackend,
    PullRequestRow,
    RepoRow,
)


@pytest.fixture
def backend(tmp_path):
    return CodeManagerBackend(base_dir=tmp_path / "workspace")


@pytest.fixture
def repo_environment(tmp_path, backend):
    repo_name = "demo-repo"
    remote_path = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", str(remote_path)],
        check=True,
        capture_output=True,
    )
    backend.repo_init(
        scm.RepoInitRequest(repo_name=repo_name, remote_url=str(remote_path))
    )
    repo_path = backend._repo_path(repo_name)

    def git(*args: str) -> str:
        return backend._run_git(repo_path, *args)

    git("config", "user.email", "tester@example.com")
    git("config", "user.name", "Tester")
    (repo_path / "README.md").write_text("initial\n")
    git("add", ".")
    git("commit", "-m", "Initial commit")
    git("branch", "-M", "main")
    git("checkout", "main")

    repo_ref = scm.RepoRef(repo_name=repo_name)
    return {
        "backend": backend,
        "repo_path": repo_path,
        "remote_path": remote_path,
        "repo_ref": repo_ref,
        "git": git,
    }


def test_repo_init_creates_git_repo_and_records_metadata(backend, tmp_path):
    remote_dir = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", str(remote_dir)],
        check=True,
        capture_output=True,
    )
    resp = backend.repo_init(
        scm.RepoInitRequest(repo_name="alpha", remote_url=str(remote_dir))
    )
    repo_path = backend._repo_path("alpha")
    assert resp.repo.repo_name == "alpha"
    assert (repo_path / ".git").exists()
    origin_url = backend._run_git(repo_path, "remote", "get-url", "origin")
    assert origin_url == str(remote_dir)
    with SASession(backend.engine) as session:
        row = session.get(RepoRow, "alpha")
        assert row is not None
        assert row.path == str(repo_path)


def test_branch_create_and_delete(repo_environment):
    backend = repo_environment["backend"]
    repo_path: Path = repo_environment["repo_path"]
    repo_ref = repo_environment["repo_ref"]

    create_resp = backend.branch_create(
        scm.BranchCreateRequest(repo=repo_ref, branch_name="feature/one")
    )
    assert backend._branch_exists(repo_path, "feature/one")
    backend.branch_delete(
        scm.BranchDeleteRequest(branch=create_resp.branch, force=True)
    )
    assert not backend._branch_exists(repo_path, "feature/one")


def test_worktree_create_reuse_and_remove(repo_environment):
    backend = repo_environment["backend"]
    repo_ref = repo_environment["repo_ref"]

    branch = backend.branch_create(
        scm.BranchCreateRequest(repo=repo_ref, branch_name="feature/worktree")
    ).branch
    worktree_resp = backend.worktree_create(
        scm.WorktreeCreateRequest(branch=branch)
    )
    worktree_path = Path(worktree_resp.worktree.worktree_path)
    assert worktree_path.exists()

    reuse_resp = backend.worktree_create(
        scm.WorktreeCreateRequest(
            branch=branch, worktree_path=worktree_resp.worktree.worktree_path
        )
    )
    assert reuse_resp.worktree.worktree_path == worktree_resp.worktree.worktree_path

    backend.worktree_remove(
        scm.WorktreeRemoveRequest(worktree=worktree_resp.worktree, force=True)
    )
    assert not worktree_path.exists()


def test_file_operations_confined_to_worktree(repo_environment):
    backend = repo_environment["backend"]
    repo_ref = repo_environment["repo_ref"]

    branch = backend.branch_create(
        scm.BranchCreateRequest(repo=repo_ref, branch_name="feature/files")
    ).branch
    worktree = backend.worktree_create(
        scm.WorktreeCreateRequest(branch=branch)
    ).worktree

    backend.file_write(
        scm.FileWriteRequest(
            worktree=worktree,
            path="src/app.txt",
            content="hello",
            create_dirs=True,
        )
    )
    read_resp = backend.file_read(
        scm.FileReadRequest(worktree=worktree, path="src/app.txt")
    )
    assert read_resp.content == "hello"

    listing = backend.file_list(
        scm.FileListRequest(worktree=worktree, path="src")
    )
    assert listing.entries and listing.entries[0].name == "app.txt"

    with pytest.raises(ValueError):
        backend.file_write(
            scm.FileWriteRequest(
                worktree=worktree,
                path="../escape.txt",
                content="forbidden",
                create_dirs=False,
            )
        )


def test_commit_and_push(repo_environment):
    backend = repo_environment["backend"]
    repo_ref = repo_environment["repo_ref"]
    remote_path = repo_environment["remote_path"]

    branch = backend.branch_create(
        scm.BranchCreateRequest(repo=repo_ref, branch_name="feature/push")
    ).branch
    worktree = backend.worktree_create(
        scm.WorktreeCreateRequest(branch=branch)
    ).worktree

    backend.file_write(
        scm.FileWriteRequest(
            worktree=worktree,
            path="src/pushed.txt",
            content="push me",
        )
    )
    commit_resp = backend.commit(
        scm.CommitRequest(worktree=worktree, message="Add pushed file")
    )
    assert len(commit_resp.commit.sha) == 40

    backend.push(scm.PushRequest(branch=branch))

    remote_sha = subprocess.run(
        [
            "git",
            "--git-dir",
            str(remote_path),
            "rev-parse",
            f"refs/heads/{branch.branch_name}",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert remote_sha == commit_resp.commit.sha


def test_open_and_merge_pull_request(repo_environment):
    backend = repo_environment["backend"]
    repo_ref = repo_environment["repo_ref"]
    repo_path: Path = repo_environment["repo_path"]

    branch = backend.branch_create(
        scm.BranchCreateRequest(repo=repo_ref, branch_name="feature/pr")
    ).branch
    worktree = backend.worktree_create(
        scm.WorktreeCreateRequest(branch=branch)
    ).worktree

    backend.file_write(
        scm.FileWriteRequest(
            worktree=worktree,
            path="changelog.txt",
            content="added via PR",
        )
    )
    backend.commit(
        scm.CommitRequest(worktree=worktree, message="Add changelog")
    )

    pr_resp = backend.open_pull_request(
        scm.OpenPullRequestRequest(
            branch=branch,
            target="main",
            title="Add changelog",
            body="details",
        )
    )
    assert pr_resp.pr.pr_url == f"local://{repo_ref.repo_name}/pr/{pr_resp.pr.pr_id}"

    with SASession(backend.engine) as session:
        row = session.get(PullRequestRow, int(pr_resp.pr.pr_id))
        assert row is not None
        assert row.status == "open"

    merge_resp = backend.merge_pull_request(
        scm.MergePullRequestRequest(pr=pr_resp.pr)
    )
    assert merge_resp.merged
    main_head = backend._run_git(repo_path, "rev-parse", "main")
    assert merge_resp.merge_commit and merge_resp.merge_commit.sha == main_head

    with SASession(backend.engine) as session:
        row = session.get(PullRequestRow, int(pr_resp.pr.pr_id))
        assert row.status == "merged"
        assert row.merge_commit_sha == merge_resp.merge_commit.sha

    second = backend.merge_pull_request(
        scm.MergePullRequestRequest(pr=pr_resp.pr)
    )
    assert second.merge_commit and second.merge_commit.sha == merge_resp.merge_commit.sha


def test_bind_and_lookup_task(repo_environment):
    backend = repo_environment["backend"]
    repo_ref = repo_environment["repo_ref"]

    branch = backend.branch_create(
        scm.BranchCreateRequest(repo=repo_ref, branch_name="feature/bind")
    ).branch
    worktree = backend.worktree_create(
        scm.WorktreeCreateRequest(branch=branch)
    ).worktree

    task_id = uuid4()
    bind_resp = backend.bind_task(
        scm.BindTaskRequest(
            task_id=task_id,
            branch=branch,
            worktree_path=worktree.worktree_path,
        )
    )
    assert bind_resp.binding.task_id == task_id

    lookup_resp = backend.lookup_by_task(
        scm.LookupByTaskRequest(task_id=task_id)
    )
    assert len(lookup_resp.bindings) == 1
    binding = lookup_resp.bindings[0]
    assert binding.branch_name == branch.branch_name
    assert binding.worktree_path == worktree.worktree_path

    other_lookup = backend.lookup_by_task(
        scm.LookupByTaskRequest(task_id=uuid4())
    )
    assert other_lookup.bindings == []

    with SASession(backend.engine) as session:
        rows = session.query(BindingRow).all()
        assert any(row.task_id == str(task_id) for row in rows)

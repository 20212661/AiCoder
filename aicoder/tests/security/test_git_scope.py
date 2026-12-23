"""Security regression: git commit scope — the agent's transaction boundary.

Attack scenario (real): the user has half-finished work in
``src/payment.py``; the agent edits ``README.md`` and ``tests/test_x.py``;
``git commit -a`` sweeps all three into one AI commit.
Guarantee: auto-commit submits exactly the agent's touched files, and an
empty touched set means NO commit at all.
"""
import pytest

from aicoder.coders.base_coder import Coder
from aicoder.coders.touched_files import TouchedFiles
from aicoder.repo import GitRepo
from aicoder.tests.conftest import MockIO


@pytest.fixture()
def shared_repo(tmp_path):
    """User + agent working in the same repo, both with dirty files."""
    import git

    repo = git.Repo.init(tmp_path)
    with repo.config_writer() as cw:
        cw.set_value("user", "name", "Security Test")
        cw.set_value("user", "email", "sec@example.com")
    for name, content in [
        ("src/payment.py", "def pay():\n    return 'wip'\n"),
        ("README.md", "readme v1\n"),
        ("tests/test_x.py", "def test_x():\n    assert True\n"),
    ]:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    repo.index.add(["src/payment.py", "README.md", "tests/test_x.py"])
    repo.index.commit("initial")
    return repo


def _agent_edits(tmp_path):
    """Simulate the agent's edits through the transaction ledger."""
    (tmp_path / "README.md").write_text("readme v2 by agent\n", encoding="utf-8")
    (tmp_path / "tests/test_x.py").write_text(
        "def test_x():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )


def test_users_half_finished_work_never_enters_ai_commit(shared_repo, tmp_path):
    # The user's WIP edit:
    (tmp_path / "src" / "payment.py").write_text(
        "def pay():\n    return 'half-done'\n", encoding="utf-8"
    )
    _agent_edits(tmp_path)

    touched = TouchedFiles()
    touched.record(str(tmp_path / "README.md"), "modified")
    touched.record(str(tmp_path / "tests" / "test_x.py"), "modified")

    repo = GitRepo(MockIO(), fnames=[str(tmp_path)])
    result = repo.commit(fnames=touched.all(), message="agent: docs + test", aider_edits=True)
    assert result is not None

    committed = repo.repo.git.show("--name-only", "--format=", "HEAD").split()
    assert "README.md" in committed
    assert "tests/test_x.py" in committed
    assert "src/payment.py" not in committed  # user's WIP stays out

    still_dirty = repo.repo.git.diff("--name-only").split()
    assert "src/payment.py" in still_dirty  # ...and remains uncommitted


def test_auto_commit_with_empty_ledger_never_commits(shared_repo, tmp_path):
    (tmp_path / "src" / "payment.py").write_text("user wip\n", encoding="utf-8")
    repo = GitRepo(MockIO(), fnames=[str(tmp_path)])

    before = repo.get_head_commit_sha()
    repo_wrapper = type("R", (), {"commit": staticmethod(repo.commit)})()
    # auto_commit on a bare object with an EMPTY ledger:
    obj = type("C", (), {})()
    obj.repo = repo_wrapper
    obj.touched = TouchedFiles()
    obj.aider_commit_hashes = set()
    Coder.auto_commit(obj)

    assert repo.get_head_commit_sha() == before  # nothing committed
    assert repo.repo.is_dirty()  # user's file untouched


def test_auto_commit_commits_exactly_the_ledger(shared_repo, tmp_path):
    _agent_edits(tmp_path)
    touched = TouchedFiles()
    touched.record(str(tmp_path / "README.md"), "modified")
    touched.record(str(tmp_path / "tests" / "test_x.py"), "modified")

    commit_calls = []

    def fake_commit(fnames=None, aider_edits=False, coder=None, message=None):
        commit_calls.append(fnames)
        return ("abc1234", "msg")

    obj = type("C", (), {})()
    obj.repo = type("R", (), {"commit": staticmethod(fake_commit)})()
    obj.touched = touched
    obj.aider_commit_hashes = set()
    Coder.auto_commit(obj)

    assert commit_calls == [[str(tmp_path / "README.md"), str(tmp_path / "tests" / "test_x.py")]]
    assert len(obj.touched) == 0  # ledger cleared after the transaction


def test_repo_commit_with_empty_fnames_is_a_noop(shared_repo, tmp_path):
    (tmp_path / "README.md").write_text("dirty\n", encoding="utf-8")
    repo = GitRepo(MockIO(), fnames=[str(tmp_path)])
    before = repo.get_head_commit_sha()
    assert repo.commit(fnames=[], message="must not happen") is None
    assert repo.get_head_commit_sha() == before

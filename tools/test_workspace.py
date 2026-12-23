"""Проверки рабочей среды без записи в рабочую копию пользователя."""
import json
from pathlib import Path
import re

import pytest

import work


def test_public_documentation():
    readme = (work.ROOT / "README.md").read_text(encoding="utf-8")
    start = (work.ROOT / "00_START.txt").read_text(encoding="utf-8")
    for command in ("ZAPUSK.bat", "work.py serve", "requirements.txt"):
        assert command in start and command in readme
    assert "Сохранить оценки" in readme
    for name in ("00_START.txt", "docs/usage.md", "docs/methods.md", "docs/experiments.md"):
        assert f"]({name})" in readme
        assert (work.ROOT / name).read_text(encoding="utf-8").strip()


def test_workspace_links_resolve():
    pages = [*work.ROOT.glob("*.md"), *(work.ROOT / "docs").rglob("*.md")]
    for page in pages:
        content = page.read_text(encoding="utf-8")
        assert content.count("```") % 2 == 0, page.name
        for link in re.findall(r"\]\(([^)]+)\)", content):
            path, _, anchor = link.partition("#")
            if "://" in path or path.startswith("mailto:"):
                continue
            target = page.parent / path if path else page
            assert target.exists(), (page.name, link)
            if anchor and target.suffix == ".md":
                titles = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.MULTILINE)
                assert anchor in {t.lower().replace(" ", "-") for t in titles}, (page.name, link)


def test_help_works_in_empty_directory(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(work, "ROOT", tmp_path)
    assert work.main([]) == 0
    help_text = capsys.readouterr().out
    assert all(name in help_text for name in ("quick", "test", "serve", "demo", "audit"))
    assert not list(tmp_path.iterdir())


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.setattr(work, "ROOT", tmp_path)
    monkeypatch.setattr(work, "PYTHON", Path(__file__))
    history = []

    def capture(args, cwd, env):
        assert cwd == tmp_path
        assert env["PYTHONUTF8"] == "1"
        assert args[:3] == [str(work.PYTHON), "-u", "-m"]
        history.append(args[3:])
        return 0

    monkeypatch.setattr(work.subprocess, "call", capture)
    return history


@pytest.mark.parametrize("action,suite", [("quick", "tests/test_core.py"), ("test", "tests")])
def test_test_suites_include_workspace(action, suite, calls):
    assert work.main([action]) == 0
    assert calls == [["pytest", "-q", "--tb=short", suite, "tools/test_workspace.py"]]


def test_demo_and_server_are_local(calls, tmp_path):
    assert work.main(["demo"]) == 0
    assert work.main(["serve"]) == 0
    assert (tmp_path / "local/exports").is_dir()
    assert calls == [
        ["antiplagiat", "check", "demo/demo_LR3.zip", "--no-save", "-o", "local/exports/demo_LR3.html"],
        ["antiplagiat", "serve", "--no-browser"],
    ]


def test_failed_test_run_is_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(work, "PYTHON", tmp_path / "missing")
    assert work.main(["test"]) == 1
    assert "README.md" in capsys.readouterr().err
    monkeypatch.setattr(work, "PYTHON", Path(__file__))
    monkeypatch.setattr(work.subprocess, "call", lambda *args, **kwargs: 2)
    assert work.main(["test"]) == 2


@pytest.fixture
def audit_git(monkeypatch):
    """Сымитировать один коммит без записи в Git пользователя."""
    import io
    import zipfile
    from tools import review

    dirty = []
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name in ["antiplagiat/__main__.py", "antiplagiat/templates/base.html",
                     "demo/demo_LR3.zip", "requirements.txt", "README.md", "docs/usage.md",
                     "tests/answers.py", "antiplagiat/notes.md", "antiplagiat/private.db",
                     "local/incoming/a.zip", "demo/unrelated.zip", "work.py"]:
            z.writestr(name, b"example")

    def fake_git(cmd, **kwargs):
        if cmd[1] == "rev-parse":
            return b"0123456789abcdef\n"
        if cmd[1] == "status":
            return b" M antiplagiat/__main__.py" if dirty else b""
        assert cmd[1:4] == ["archive", "--format=zip", "0123456789abcdef"]
        return data.getvalue()

    monkeypatch.setattr(review.subprocess, "check_output", fake_git)
    return dirty


def test_audit_copies_isolated_and_minimal(tmp_path, audit_git):
    import hashlib
    from tools.review import prepare

    first = prepare(tmp_path)
    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["commit"] == "0123456789abcdef"
    assert set(manifest["sha256"]) == {
        "antiplagiat/__main__.py", "antiplagiat/templates/base.html",
        "demo/demo_LR3.zip", "requirements.txt",
    }
    for area in ("flow", "core", "ux"):
        folder = first / area
        assert {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.rglob("*") if p.is_file()} == manifest["sha256"]
    (first / "flow" / "requirements.txt").write_bytes(b"changed")
    assert (first / "core" / "requirements.txt").read_bytes() == b"example"
    second = prepare(tmp_path)
    assert first != second
    assert (second / "flow" / "requirements.txt").read_bytes() == b"example"


def test_audit_rejects_stale_build(tmp_path, audit_git):
    from tools.review import prepare

    audit_git.append("uncommitted")
    with pytest.raises(ValueError, match="незаписанные изменения"):
        prepare(tmp_path)
    assert not list(tmp_path.iterdir())


def test_audit_verifies_inputs_after_probes(tmp_path, audit_git):
    from tools.review import prepare, verify

    folder = prepare(tmp_path)
    (folder / "core" / "probe.py").write_text("pass")
    assert verify(tmp_path, folder.name) == "0123456789abcdef"
    with pytest.raises(ValueError, match="без пути"):
        verify(tmp_path, "../" + folder.name)
    (folder / "ux" / "antiplagiat" / "extra.py").write_text("pass")
    with pytest.raises(ValueError, match="Лишний файл"):
        verify(tmp_path, folder.name)
    (folder / "flow" / "requirements.txt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="flow/requirements.txt"):
        verify(tmp_path, folder.name)

"""Prepare independent, local copies of one committed build for reviewers."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


AREAS = ("flow", "core", "ux")
DEMOS = ("demo_LR3.zip", "demo_languages.zip", "demo_behavior.zip", "demo_reports.zip")
INPUTS = ("antiplagiat", "requirements.txt", *("demo/" + name for name in DEMOS))


def _snapshot(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, timeout=20)

    head = git("rev-parse", "HEAD").decode().strip()
    if git("status", "--porcelain", "--untracked-files=all", "--", *INPUTS):
        raise ValueError("В приложении есть незаписанные изменения. Сверь git status и выбери "
                         "сборку. Аудит HEAD сейчас не отражал бы рабочую версию.")
    data = git("archive", "--format=zip", head, "--", *INPUTS)
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            path = Path(info.filename)
            if info.is_dir():
                continue
            if path.anchor or ".." in path.parts or "\\" in info.filename:
                raise ValueError("Неверный путь в снимке Git")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Для проверки нужны обычные файлы без ссылок")
            if info.filename in INPUTS[1:] or (
                path.parts[0] == "antiplagiat" and path.suffix in {".py", ".html", ".css", ".js"}
            ):
                files[path] = archive.read(info)
    if Path("antiplagiat/__main__.py") not in files:
        raise ValueError("Нет входного модуля приложения")
    manifest = {"commit": head, "areas": AREAS, "sha256": {
        path.as_posix(): hashlib.sha256(content).hexdigest() for path, content in files.items()
    }}
    return manifest, files


def prepare(root):
    manifest, files = _snapshot(root)
    reviews = root / "local" / "audits"
    reviews.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=manifest["commit"][:8] + "-", dir=reviews))
    for area in AREAS:
        for path, content in files.items():
            dest = folder / area / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return folder


def verify(root, name):
    """Check original inputs against Git, allowing probes alongside the package."""
    if not re.fullmatch(r"[0-9a-f]{8}-[a-z0-9_]+", name):
        raise ValueError("Укажи имя каталога проверки без пути")
    folder = root / "local" / "audits" / name
    record = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest, files = _snapshot(root)
    if not isinstance(record, dict) or record.get("sha256") != manifest["sha256"]:
        raise ValueError("Состав или хеши сборки отличаются от текущей версии Git")
    for area in AREAS:
        base = folder / area
        for path, expected in files.items():
            actual = base / path
            if not actual.is_file() or actual.read_bytes() != expected:
                raise ValueError(f"Копия отличается от Git · {area}/{path.as_posix()}")
        for extra in (base / "antiplagiat").rglob("*"):
            if extra.is_file() and "__pycache__" not in extra.parts and extra.relative_to(base) not in files:
                raise ValueError(f"Лишний файл в пакете · {area}/{extra.relative_to(base)}")
    return manifest["commit"]

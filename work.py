"""Локальный запуск, тесты и подготовка копий для независимой проверки."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run_project(action):
    if not PYTHON.is_file():
        raise ValueError("Нет Python в .venv. Установка описана в начале README.md.")
    if action in ("quick", "test"):
        suite = "tests/test_core.py" if action == "quick" else "tests"
        args = ["pytest", "-q", "--tb=short", suite, "tools/test_workspace.py"]
    elif action == "demo":
        (ROOT / "local" / "exports").mkdir(parents=True, exist_ok=True)
        args = ["antiplagiat", "check", "demo/demo_LR3.zip", "--no-save",
                "-o", "local/exports/demo_LR3.html"]
    elif action == "serve":
        args = ["antiplagiat", "serve", "--no-browser"]
    else:
        raise ValueError(f"Неизвестная команда {action}")
    env = dict(os.environ, PYTHONUTF8="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    return subprocess.call([str(PYTHON), "-u", "-m", *args], cwd=ROOT, env=env)


def audit(name):
    from tools.review import AREAS, prepare, verify

    if name is not None:
        head = verify(ROOT, name)
        print("Исходные файлы трёх копий совпадают с Git ·", head[:8])
        return
    folder = prepare(ROOT)
    print("Снимок для независимой проверки ·", folder.relative_to(ROOT))
    for area in AREAS:
        print(area, (folder / area).relative_to(ROOT))
    print("Созданы копии исходников и примеров. Исходная папка не изменена.")
    print("После проверки · python work.py audit --verify", folder.name)


def main(argv=None):
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="action")
    cmd.add_parser("quick", help="ядро и инструменты разработки")
    cmd.add_parser("test", help="все тесты")
    cmd.add_parser("demo", help="автономный отчёт ЛР3")
    cmd.add_parser("serve", help="локальный сайт без открытия браузера")
    cmd.add_parser("audit", help="подготовка или сверка копий").add_argument(
        "--verify", metavar="ID", help="сверить копии по имени каталога"
    )
    args = parser.parse_args(argv)
    try:
        if args.action == "audit":
            audit(args.verify)
        elif args.action:
            return run_project(args.action)
        else:
            parser.print_help()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Ошибка · {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

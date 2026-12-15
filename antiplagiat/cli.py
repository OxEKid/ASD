"""Интерфейс командной строки (Савельев Я. В.).

  python -m antiplagiat serve                         веб-интерфейс
  python -m antiplagiat check сдача.zip -o report.html  проверить архив и сохранить отчёт
  python -m antiplagiat list                          список сохранённых проверок
"""
from __future__ import annotations
import argparse, sys, threading, webbrowser
from pathlib import Path

def _pct(v):
    return "–" if v is None else f"{v*100:.2f}".rstrip("0").rstrip(".") + "%"

def cmd_check(args):
    from . import analyzer, db, loader
    from .report import render_static
    if bool(args.group.strip()) != bool(args.lab.strip()):
        print("Укажите --group и --lab вместе.", file=sys.stderr)
        return 2
    try:
        with Path(args.archive).open("rb") as source:
            data = source.read(loader.MAX_UPLOAD + 1)
        labels = loader.read_labels(Path(args.labels).read_text(encoding="utf-8-sig")) if args.labels else None
        r = analyzer.analyze(data, {"code_threshold": args.code_threshold, "text_threshold": args.text_threshold,
                                    "k": args.k, "shingle": args.shingle}, labels=labels,
                             student_depth=args.student_depth, use_behavior=not args.static_only,
                             legacy_behavior=args.legacy_07)
    except (OSError, ValueError, KeyError) as exc:
        print(f"Ошибка проверки: {exc}", file=sys.stderr)
        return 2
    r.update(grading="quick", group=args.group.strip() or None, lab=args.lab.strip() or None)
    if r["layout"]["ambiguous"]:
        print("Уточните --student-depth (0 — корень, 1 — внутри общей папки). "
              "Распознаны: " + ", ".join(w["student"] for w in r["works"]), file=sys.stderr)
        return 2
    print(f"Работ: {len(r['works'])}, файлов: {r['n_files']}, пар: {len(r['pairs'])}, время: {r['seconds']} с")
    for line in r["log"]:
        print("  журнал:", line)
    print()
    print(f"{'Студент A':<22}{'Студент B':<22}{'Токены':>9}{'AST':>9}{'Поведение':>12}{'Код':>9}{'Отчёт':>9}  Пометка")
    for p in r["pairs"]:
        behavior = p["details"].get("behavior") or {}
        mark = "ПРОВЕРИТЬ" if p["flag"] else ""
        if "label" in p:
            mark += "  (разметка: " + ("копия" if p["label"] else "независимо") + ")"
        print(f"{p['a']:<22}{p['b']:<22}{_pct(p['code']):>9}{_pct(p['ast']):>9}"
              f"{_pct(behavior.get('similarity')):>12}{_pct(p['code_total']):>9}{_pct(p['text']):>9}  {mark}")
    if r["quality"]:
        q = r["quality"]
        precision = _pct(q["precision"]) if q["precision"] is not None else "не определена (нет отметок)"
        recall = _pct(q["recall"]) if q["recall"] is not None else "не определена (нет размеченных заимствований)"
        print(f"\nНа размеченных парах точность {precision}, полнота {recall} "
              f"(TP={q['tp']}, FP={q['fp']}, FN={q['fn']}, TN={q['tn']})")
    if not args.no_save and r["works"]:
        cid = db.save(Path(args.archive).name, r)
        r["id"] = cid
        print(f"Сохранено в базу, проверка № {cid}")
    try:
        Path(args.output).write_text(render_static(r, Path(args.archive).name, all_pairs=True), encoding="utf-8")
    except OSError as exc:
        print(f"Не удалось сохранить HTML: {exc}", file=sys.stderr)
        return 2
    print("HTML-отчёт:", Path(args.output).resolve())
    return 0 if r["n_files"] else 2

def _free_port(host, port):
    import socket
    for p in range(port, port + 20):
        with socket.socket() as s:
            try:
                s.bind((host, p)); return p
            except OSError:
                continue
    return port

def cmd_serve(args):
    import uvicorn
    from .app import app  # импорт сразу: ошибка будет видна до запуска сервера
    args.port = _free_port(args.host, args.port)
    url = f"http://{args.host}:{args.port}"
    print("Антиплагиат запущен:", url)
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")

def cmd_list(args):
    from . import db
    for c in db.all_checks():
        mode = {"quick": "быстрая проверка", "brs": c["discipline"]}.get(c["grading"], "архив")
        print(f"{c['id']:>4}  {c['created']}  {c['name']}  {mode}  группа: {c['cohort'] or '—'}"
              f"  лабораторная: {c['lab'] or '—'}  работ: {c['n_works']}")

def main(argv=None):
    ap = argparse.ArgumentParser(prog="antiplagiat", description="Выявление заимствований в коде и отчётах студенческих работ")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("check", help="быстрая проверка ZIP без записи в ведомость")
    c.add_argument("archive")
    c.add_argument("-o", "--output", default="report.html")
    c.add_argument("--code-threshold", type=float, help="порог сходства кода, 0..1")
    c.add_argument("--text-threshold", type=float, help="порог сходства отчётов, 0..1")
    c.add_argument("--k", type=int, help="длина k-граммы токенов")
    c.add_argument("--shingle", type=int, help="длина шингла в словах")
    c.add_argument("--no-save", action="store_true", help="не сохранять в базу")
    modes = c.add_mutually_exclusive_group()
    modes.add_argument("--static-only", action="store_true", help="сравнить без модели поведения, как в версии 0.6")
    modes.add_argument("--legacy-07", action="store_true", help="использовать модель поведения Python версии 0.7")
    c.add_argument("--group", default="", help="метка группы для истории")
    c.add_argument("--lab", default="", help="метка лабораторной для истории")
    c.add_argument("--student-depth", type=int, help="сколько общих папок ZIP пропустить")
    c.add_argument("--labels", help="внешний CSV с разметкой пар")
    c.set_defaults(func=cmd_check)
    s = sub.add_parser("serve", help="запустить веб-интерфейс")
    s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8000)
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(func=cmd_serve)
    l = sub.add_parser("list", help="сохранённые проверки"); l.set_defaults(func=cmd_list)
    args = ap.parse_args(argv)
    if not args.cmd:
        args = ap.parse_args(["serve"] + (argv or sys.argv[1:]))
    return args.func(args)

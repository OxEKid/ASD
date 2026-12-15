"""Автономный HTML-отчёт (для CLI): таблица пар и подробности по подозрительным парам."""
from __future__ import annotations
from .app import cross_matches, env, pair_view
from .analytics import report_summary

def render_static(r: dict, name: str, all_pairs: bool = False) -> str:
    c = dict(r, name=name)
    c.setdefault("id", None)
    c.setdefault("created", "")
    students = [w["student"] for w in r["works"]]
    matrix = {(p["a"], p["b"]): p for p in r["pairs"]}
    matrix.update({(p["b"], p["a"]): p for p in r["pairs"]})
    details = [pair_view(c, p["a"], p["b"]) for p in r["pairs"] if p["flag"] or all_pairs]
    cross = cross_matches(r, details=True)
    cross_details = [pair_view(p["comparison"], p["a"], p["b"]) for p in cross]
    return env.get_template("check.html").render(
        c=c, students=students, matrix=matrix, static=True, details=details,
        all_pairs=all_pairs, summary=report_summary(c), cross=cross, cross_details=cross_details,
    )

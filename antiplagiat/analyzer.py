"""Подготовка работ и попарный анализ."""
from itertools import combinations
from time import perf_counter

from . import ast_compare, behavior, loader, operations, report_language, text_compare, tokens, traces

CODE_METHOD = "behavior_v2"


def exclusions(config, sources, modern=True):
    code = [f for source in sources for f in source.get("code", [])]
    reports = [text for source in sources for text in source.get("reports", [])]
    token_files = [tokens.tokenize_file(f["text"], f["lang"], f["path"]) for f in code]
    fingerprints = tokens.file_fingerprints(token_files, config["k"], 1)
    shapes = {tuple(fn.shape) for f in code
              for fn in ast_compare.functions(f["text"], f["lang"], f["path"])}
    return fingerprints, shapes, text_compare.supplied_templates(reports, modern)


def prepare_work(work, config, excluded, modern=True, use_operations=True, use_behavior=True,
                 use_traces=True):
    fingerprints, shapes, paragraphs = excluded
    files = work["files"]
    token_files = [tokens.tokenize_file(f["text"], f["lang"], f["path"]) for f in files]
    prints = tokens.file_fingerprints(token_files, config["k"], config["window"])
    template_overlap = not fingerprints.keys().isdisjoint(prints)
    prints = {key: lines for key, lines in prints.items() if key not in fingerprints}
    parsed = [fn for f in files for fn in ast_compare.functions(f["text"], f["lang"], f["path"])]
    funcs = [fn for fn in parsed if tuple(fn.shape) not in shapes]
    text = work.get("report_text", "")
    words, positions = text_compare.positioned_words(text, paragraphs, modern)
    index = text_compare.build_index(words, positions, config["shingle"], text, modern)
    profile = observations = None
    if use_operations and files and all(f["lang"] == "python" for f in files):
        profile = operations.collect(funcs)
    if use_behavior and len(files) == 1 and funcs and not template_overlap:
        src, lang = files[0]["text"], files[0]["lang"]
        basic = behavior.profile(src) if profile and len(funcs) == 1 else None
        # A driver and an excluded helper can leave one apparent function.
        # Never rebuild a behavioural profile from the excluded helper.
        detailed = traces.describe(src, lang) if use_traces and len(funcs) == len(parsed) else None
        if basic or detailed:
            observations = (basic, detailed, lang)
    return (prints, funcs, index, profile, observations), sum(map(len, token_files))


def compare_pair(a, b, left, right, config):
    ta, fa, first_report, first_ops, first_behavior = left
    tb, fb, second_report, second_ops, second_behavior = right
    lexical = tokens.compare_files(ta, tb)
    syntax = ast_compare.compare(fa, fb)
    report = text_compare.compare_indexes(first_report, second_report)
    code = max((x for x in (lexical["similarity"], syntax["similarity"]) if x is not None), default=None)
    code, operation_details = operations.compare(first_ops, second_ops, code)
    evidence = probe_info = probe_functions = None
    if first_behavior and second_behavior:
        basic = behavior.compare(first_behavior[0], second_behavior[0], code)
        detailed = traces.compare(first_behavior[1], second_behavior[1], code)
        evidence = max((x for x in (basic, detailed) if x), key=lambda x: x["similarity"], default=None)
        if evidence:
            names = {"python":"Python", "java":"Java", "cpp":"C++"}
            evidence["languages"] = list(dict.fromkeys(names[x[2]] for x in (first_behavior, second_behavior)))
        else:
            probe_info = traces.explain(first_behavior[1], second_behavior[1])
        if probe_info or (evidence and evidence.get("ordered")):
            probe_functions = [{"name": t.function, "line": t.line}
                               for t in (first_behavior[1], second_behavior[1])]
    if evidence:
        code = max(code, evidence["similarity"])
    text = report["similarity"]
    flag = ((code is not None and code >= config["code_threshold"])
            or (text is not None and text >= config["text_threshold"]))
    return {
        "a": a, "b": b, "code": lexical["similarity"], "ast": syntax["similarity"],
        "text": text, "code_total": code, "score": max(code or 0, text or 0), "flag": flag,
        "details": {"lines_a": lexical["lines_a"], "lines_b": lexical["lines_b"],
                    "functions": syntax["pairs"], "operations": operation_details, "behavior": evidence,
                    "probe_info": probe_info, "probe_functions": probe_functions,
                    "fragments": report["fragments"],
                    "report_spans": report["spans"], "report_counts": report["counts"],
                    "text_threshold": config["text_threshold"], "code_threshold": config["code_threshold"],
                    "token_counts": lexical["counts"], "ast_directional": syntax.get("directional")},
    }


def analyze(data: bytes, overrides: dict | None = None, labels: dict | None = None,
            student_depth: int | None = None, *, use_behavior=True, legacy_behavior=False,
            keep_suffixes=False, review=None) -> dict:
    start = perf_counter()
    works, config, log, template, layout = loader.read_submission(
        data, student_depth, keep_suffixes=keep_suffixes, review=review)
    if overrides:
        validated = loader.configuration(dict(config, **{k: v for k, v in overrides.items() if v is not None}))
        config.update(validated)
    labels = labels if labels is not None else config.pop("labels", {})
    config.pop("labels", None)
    source = {"code": [vars(f) for f in template.code], "reports": template.reports}
    excluded = exclusions(config, [source])
    prepared, manifest = {}, []
    for work in works:
        item = {
            "student": work.student, "files": [vars(f) for f in work.code],
            "report": work.report_name, "report_text": work.report_text,
            "report_notes": report_language.inspect_text(work.report_text),
            "report_status": work.report_status, "errors": work.errors,
            "accepted": bool(work.code or work.report_name),
            "ast_unavailable": sorted({f.lang for f in work.code if not ast_compare.available(f.lang)}),
        }
        features, count = prepare_work(item, config, excluded, use_behavior=use_behavior,
                                       use_traces=not legacy_behavior)
        item["behavior_ready"] = features[4] is not None
        prepared[work.student] = features
        item.update(tokens=count, functions=len(features[1]), words=len(features[2].words))
        comparable = [fn for fn in features[1] if len(fn.shape) >= 6]
        if comparable:
            fn = max(comparable, key=lambda f: len(f.shape))
            item["tree"] = dict(file=fn.file, name=fn.name, line=fn.line,
                                total=len(fn.shape), nodes=fn.outline)
        manifest.append(item)
    pairs = [compare_pair(a, b, prepared[a], prepared[b], config) for a, b in combinations(prepared, 2)]
    pairs.sort(key=lambda pair: (-pair["score"], pair["a"], pair["b"]))
    quality = quality_metrics(pairs, labels) if labels else None
    return {
        "works": manifest, "pairs": pairs, "quality": quality, "log": log, "layout": layout,
        "report_method": "ru_lemma_v1",
        "code_method": ("python_operations_v1" if not use_behavior else
                        "python_behavior_v1" if legacy_behavior else CODE_METHOD),
        "config": config, "template_source": source, "templates": {"paragraphs": len(excluded[2]), "code_files": len(template.code),
                                       "report_files": len(template.reports)},
        "n_files": sum(len(w["files"]) + bool(w["report"]) for w in manifest),
        "seconds": round(perf_counter() - start, 3),
    }


def quality_metrics(pairs, labels):
    counts = dict(tp=0, fp=0, fn=0, tn=0)
    for pair in pairs:
        key = "|".join(sorted((pair["a"], pair["b"])))
        if key in labels:
            pair["label"] = labels[key]
            counts[{(True, True): "tp", (True, False): "fp", (False, True): "fn",
                    (False, False): "tn"}[pair["flag"], labels[key]]] += 1
    tp, fp, fn = (counts[key] for key in ("tp", "fp", "fn"))
    return dict(counts, precision=round(tp / (tp + fp), 3) if tp + fp else None,
                recall=round(tp / (tp + fn), 3) if tp + fn else None)


"""Reproducible, paired checks. The analyser never receives the expected flag."""
from pathlib import Path

from antiplagiat import analyzer
from test_v03 import pack
from test_v06 import CASES, NEGATIVES


def result(first, second, lang, legacy):
    files = [("Left/a." + lang, first), ("Right/b." + lang, second)]
    return analyzer.analyze(pack(files), legacy_behavior=legacy)["pairs"][0]


def control(legacy):
    for count in (20, 32, 36):
        path = Path(__file__).parent / "data" / "control" / f"control{count}.zip"
        check = analyzer.analyze(path.read_bytes(), legacy_behavior=legacy)
        for p in check["pairs"]:
            if p.get("label") is not None:
                yield (count, p["a"], p["b"]), p["label"], p["flag"]
    for key, (original, rewrite, unrelated) in CASES.items():
        for other, expected in [(rewrite, True), (unrelated, False)]:
            p = result(original, other, "py", legacy)
            yield (21, key, expected), expected, p["flag"]
    for i, (a, b) in enumerate(NEGATIVES):
        yield (21, i), False, result(a, b, "py", legacy)["flag"]


def counts(rows):
    return tuple(sum((label, flag) == entry for _, label, flag in rows)
                 for entry in ((True, True), (False, True), (True, False), (False, False)))


def verify(before, after):
    print("TP, FP, FN, TN", counts(before), "->", counts(after))
    assert {k: v for k, v, _ in before} == {k: v for k, v, _ in after}
    for expected in [False, True]:
        old = {key for key, label, flag in before if label == expected and flag}
        new = {key for key, label, flag in after if label == expected and flag}
        # Check pair identity, not just totals: one FP cannot replace another.
        if expected:
            assert old <= new
        else:
            assert new <= old


def test_control_109():
    before, after = [list(control(legacy)) for legacy in (True, False)]
    assert len({k for k, _, _ in after}) == len(after) == 109
    assert counts(before) == (30, 2, 16, 61)
    verify(before, after)
    assert counts(after)[0] > counts(before)[0]


# Each group contains the original, its rewrite, then an independent solution
# or a different task on the same input. These are new examples, not part of 109.
NATIVE = {
    "weighted": (
        "int s=0; for(int i=0;i<N;i++){ s+=(i+2)*a[i]; } return s;",
        "int w=2, r=0; for(int item : a){ r=item*w+r; ++w; } return r;",
        "int n=N; if(n==0) return 0; return a[0]+a[n-1];"),
    "checksum": (
        "int s=7; for(int x : a) s=(s*9+x)%101; return s;",
        "int i=0, h=7; while(i<N){ h=(a[i]+9*h)%101; ++i; } return h;",
        "int r=0; for(int i=1;i<N;i++) if(a[i]>a[i-1]) ++r; return r;"),
    "norm": (
        "int s=0; for(int x : a) s+=ABS(x); return s;",
        "int acc=0; int i=0; while(i<N) { acc=ABS(a[i])+acc; ++i; } return acc;",
        "int v=0; for(int i=0;i<N;i++){ if (a[i]<0) v-=a[i]; else v+=a[i]; } return v;"),
    "even": (
        "int s=0; for(int x : a) if(x%2==0) s+=x; return s;",
        "int acc=0; for(int i=0;i<N;++i) {int y=a[i]; if(y%2!=0) continue; acc=acc+y;} return acc;",
        "int ans=0; for(int i=0;i<N;i++){ if(a[i]%2!=0) ans+=a[i]; } return ans;"),
    "product": (
        "int v=1; for(int x : a) if(x!=0) v=v*x; return v;",
        "int k=0, p=1; while(k<N) { int n=a[k]; ++k; if(n==0) continue; p*=n; } return p;",
        "int n=0; for(int i=0;i<N;i++) {n+=a[i]*a[i];} return n;"),
    "trend": (
        "int s=0; for(int i=1;i<N;i++) { if(a[i]<a[i-1]) s++; } return s;",
        "int k=1, t=0; while(k<N){ if(a[k-1]>a[k]) t=t+1; ++k; } return t;",
        "int r=0; for(int j=1;j<N;++j) if(a[j]>a[j-1]) ++r; return r;"),
}


def native(body, lang):
    if lang == "cpp":
        code = body.replace("N", "a.size()").replace("ABS", "std::abs")
        return "#include <vector>\n#include <cstdlib>\nint compute(const std::vector<int>& a) {" + code + "}"
    code = body.replace("N", "a.length").replace("ABS", "Math.abs")
    return "class Sample { static int compute(int[] a) {" + code + "} }"


PYTHON = {
    "clamp": (
        "def f(a):\n out=[]\n for x in a:\n  out.append(max(-2,min(x,4)))\n return out",
        "def g(v): return [max(-2,min(i,4)) for i in v]",
        "def h(v): return [i for i in v if -2<=i<=4]"),
    "digit": (
        "def f(s):\n a=[]\n for c in s:\n  if c.isdigit(): a.append(c)\n return a",
        "def g(t): return [x for x in t if x.isdigit()]",
        "def h(x): return list(filter(str.isnumeric, x))"),
    "shift": (
        "def f(a):\n b=[]\n for x in a:\n  if x>0: b.append(2*x+1)\n return b",
        "def g(v): return [i*2+1 for i in v if i>0]",
        "def h(a): return [x+1 for x in a if x%2==0]"),
    "score": (
        "def f(a):\n t=3\n for x in a: t=(11*t+x)%97\n return t",
        "def g(v):\n i=0\n s=3\n while i<len(v):\n  s=(v[i]+s*11)%97\n  i+=1\n return s",
        "def h(v): return sum((i+1)*x for i,x in enumerate(v))"),
}


def extra(lang, legacy):
    for key, group in (PYTHON if lang == "py" else NATIVE).items():
        a, b, c = group if lang == "py" else [native(s, lang) for s in group]
        for other, expected in [(b, True), (c, False)]:
            p = result(a, other, lang, legacy)
            yield (key, expected), expected, p["flag"]


def test_extra_tasks():
    for lang in ["cpp", "java", "py"]:
        print(lang)
        verify(list(extra(lang, True)), list(extra(lang, False)))


def test_permuting_sources_and_inverting_labels_preserves_scores():
    def scores(check, aliases):
        return {tuple(sorted(aliases.get(p[k], p[k]) for k in ("a", "b"))):
                (p["code"], p["ast"], p["code_total"], p["flag"]) for p in check["pairs"]}

    def verify_archive(normal):
        students = [w["student"] for w in normal["works"]]
        names = {s: f"User{len(students)-i:03d}" for i, s in enumerate(students)}
        entries = [(names[w["student"]] + "/renamed.py", w["files"][0]["text"]) for w in normal["works"]]
        inverted = {"|".join(sorted([names[p["a"]], names[p["b"]]])): not p["label"]
                    for p in normal["pairs"] if "label" in p}
        changed = analyzer.analyze(pack(entries[::-1]), labels=inverted)
        assert sum("label" in p for p in changed["pairs"]) == len(inverted)
        assert scores(normal, {}) == scores(changed, {v:k for k,v in names.items()})
        return len(inverted)

    n = 0
    for size in (20, 32, 36):
        archive = Path(__file__).parent / "data" / "control" / f"control{size}.zip"
        n += verify_archive(analyzer.analyze(archive.read_bytes()))
    pairs = [(a, b, True) for a,b,_ in CASES.values()] + [(a,c,False) for a,_,c in CASES.values()]
    for a, b, label in pairs + [(a,b,False) for a,b in NEGATIVES]:
        dataset = pack([("A/a.py", a), ("B/b.py", b)])
        n += verify_archive(analyzer.analyze(dataset, labels={"A|B":label}))
    assert n == 109

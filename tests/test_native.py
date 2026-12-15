"""Typed arithmetic, statement flow, unsupported trees, UI and export."""
import pytest

from antiplagiat import analyzer, traces
from test_v03 import client, pack
from test_v08 import EXAMPLES, pair


def source(lang, method):
    return "class Sample { static " + method + " }" if lang == "java" else method


def output(profile, *args):
    pos = list(traces.inputs(profile.signature)).index(args)
    return profile.answers[pos]


@pytest.mark.parametrize("lang", ["cpp", "java"])
@pytest.mark.parametrize("operation,expected", [("x / 3", "-1"), ("x % 3", "-1"),
                                                ("x % -3", "-1"), ("-x / 3", "1")])
def test_division(lang, operation, expected):
    trace = traces.describe(source(lang, "int f(int x){return " + operation + ";}"), lang)
    assert output(trace, -4) == (("int", expected), None)


def test_overflow_policy():
    function = "int f(int x){return x + 2147483647;}"
    assert traces.describe(function, "cpp") is None
    java = traces.describe(source("java", function), "java")
    assert output(java, 1) == (("int", "-2147483648"), None)


@pytest.mark.parametrize("lang,method", [
    ("cpp", "int f(int x){ if(x==1000) unknown(x); return x; }"),
    ("java", "int f(int x){ if(x==1000) System.out.println(x); return x; }"),
    ("cpp", "int main(){ return 0; }"),
    ("cpp", "int f(int x){return x;} int g(int x){return x;}"),
    ("cpp", "int f(int x){return x;} int main(){return 0;}"),
    ("cpp", "int f(int* p){return *p;}"),
    ("java", "int f(int a, int b, int c){return a+b+c;}"),
    ("java", "int f(int x){return more(x);}"),
    ("java", "int f(int x){return x/0;}"),
    ("java", "int f(int[] a){return a[-1];}"),
    ("cpp", "int f(std::vector<int> a){return a[a.size()];}"),
    ("cpp", "int f(int x){while(true) {x++;} return x;}"),
    ("java", "int f(int x){while(true) {} return x;}"),
    ("cpp", "int f(int x){return x;"),
    ("java", "int f(int x){return x;"),
    ("cpp", "int f(int x){return x + 4294967296;}"),
    ("cpp", "int f(int x){size_t y=-1; return x;}"),
    ("cpp", "int f(std::vector<int> a){if(-1 < a.size()) return 1; return 0;}"),
    ("java", "int f(int[] a){int[] other=a; return 0;}"),
    ("java", "void f(int[] a){a = new int[1];}"),
    ("cpp", "int f(int x){return x;}" + " "*6100),
])
def test_unsupported_is_static(lang, method):
    src = source(lang, method)
    assert traces.describe(src, lang) is None
    assert pair(lang, src, src)["details"]["behavior"] is None


@pytest.mark.parametrize("lang,a,b", EXAMPLES)
def test_main_wrapper(lang, a, b):
    if lang == "cpp":
        src = a + "\nint main(){return energy({1,2,3});}"
    else:
        src = a[:-1] + "public static void main(String[] args){System.out.println(energy(new int[]{3}));}}"
    evidence = pair(lang, src, b)["details"]
    assert evidence["behavior"] and evidence["probe_functions"][0]["name"] == "energy"


@pytest.mark.parametrize("lang,method", [
    ("java", "void f(int[] a){for(int i=0;i<a.length;++i){if (a[i]<0) a[i]*=-1;}}"),
    ("cpp", "void f(std::vector<int>& a){for(size_t i=0;i<a.size();++i){if (a[i]<0) a[i]*=-1;}}"),
])
def test_inplace(lang, method):
    src = source(lang, method)
    t = traces.describe(src, lang)
    assert output(t, [-1]) == (("void", "([1],)"), "([1],)")
    assert output(t, [3])[0][1] == "([3],)"
    assert pair(lang, src, src)["details"]["behavior"]
    noop = source(lang, method.replace("a[i]*=-1", "a[i]=a[i]"))
    assert not pair(lang, src, noop)["details"]["behavior"]
    assert not pair(lang, noop, noop)["details"]["behavior"]


@pytest.mark.parametrize("lang,method", [
    ("cpp", "int f(const std::string& s){int n=0; for(char c:s) if(c=='a') n++; return n;}"),
    ("java", "int f(String s){int v=0; for(int i=0;i<s.length();i++){if(s.charAt(i)!='a') continue; v++;} return v;}")
])
def test_string_characters(lang, method):
    t = traces.describe(source(lang, method), lang)
    assert output(t, "aB!a") == (("int", "2"), None)
    assert output(t, "") == (("int", "0"), None)


@pytest.mark.parametrize("lang,a,b", EXAMPLES)
def test_branch_never_taken(lang, a, b):
    altered = b.replace("return acc;", "if(acc == 1234567) return -1; return acc;")
    assert not pair(lang, a, altered)["details"]["behavior"]


@pytest.mark.parametrize("lang,a,b", EXAMPLES)
def test_counterexample_survives_export(client, lang, a, b):
    files = [("archive", ("A." + lang, a)), ("archive", ("B." + lang, b.replace("return acc;", "return acc + 2;")))]
    r = client.post("/upload", files=files)
    assert r.status_code == 200 and "Есть разные ответы" in r.text
    for page in [client.get("/check/1/export"), client.get("/check/1/pair", params={"a":"B","b":"A"})]:
        assert "Где поведение различается" in page.text and "не повысила оценку" in page.text
        assert "<code>0</code>" in page.text and "<code>2</code>" in page.text


def test_partial_domain():
    a = "def f(x,y):\n return [x[j]+y[j] for j in range(len(x))]"
    b = "def g(a,b):\n return [i+k for i,k in zip(a,b)]"
    p = pair("py", a, b)
    info = p["details"]["probe_info"]
    assert info["partial"] and info["equal"] == info["comparable"]
    assert info["left"] == "вход не подошёл модели" and info["right"] == "[]"
    assert p["details"]["behavior"] is None
    assert p["code_total"] == pair("py", a, b, False)["code_total"]


def test_language_demo(client):
    data = client.get("/demo/languages").content
    current = analyzer.analyze(data)
    old = analyzer.analyze(data, legacy_behavior=True)
    assert old["code_method"] == "python_behavior_v1"
    assert old["quality"]["fn"] == 1 and current["quality"]["tp"] == 1
    evidence = current["pairs"][0]["details"]["behavior"]
    assert set(evidence["languages"]) == {"Java","C++"}
    assert evidence["walkthrough"]["inputs"] == "[1, 2]"
    assert evidence["walkthrough"]["result"] == "5"
    assert evidence["walkthrough"]["rows"][1][1] == "0 + 1 → 1 + 4"


def test_no_mixed_or_template_shortcut():
    _, a, b = EXAMPLES[0]
    for slot in ["_template/file.cpp", "B/more.cpp"]:
        data = pack([("A/a.cpp", a), ("B/b.cpp", b), (slot, a)])
        assert not analyzer.analyze(data)["pairs"][0]["details"]["behavior"]


def test_only_same_parameter_types_compared():
    data = pack([("A/a.cpp", EXAMPLES[0][1]), ("B/b.java", source("java", "int f(int x){return x*x;}"))])
    p, = analyzer.analyze(data)["pairs"]
    assert not p["details"]["behavior"] and not p["details"]["probe_info"]


def test_python_recursion_and_limits():
    t = traces.describe("def f(x):\n return f(x+1)", "python")
    assert t is None
    assert traces.describe("def f(x):\n def g(y): return open(y)\n return x", "python") is None


def test_array_length_and_prefix_cross_language():
    cpp = """int total(const int values[], int n){
        int s=0;
        for(int i=0;i<n;++i) s+=values[i]*values[i];
        return s;
    }"""
    java = """class A { static int sum(int[] a, int limit){
        int i=0, r=0;
        while(i<limit) { int x=a[i]; r=x*x+r; i++; }
        return r;
    }}"""
    left = traces.describe(cpp, "cpp")
    right = traces.describe(java, "java")
    assert left.answers == right.answers
    assert output(left, [], 0) == (("int", "0"), None)
    assert output(left, [2, 1], 1) == (("int", "4"), None)
    assert output(left, [2, 1], 2) == (("int", "5"), None)
    assert output(left, [3], 3) is None
    assert traces.compare(left, right, 0)
    capped = traces.describe(java.replace("i<limit", "i<limit && i<a.length"), "java")
    assert output(capped, [3], 3) == (("int", "9"), None)
    assert not traces.compare(left, capped, 0)


def test_two_scalars_have_equal_and_reversed_probes():
    profile = traces.describe("int f(int x,int y){return x-y;}", "cpp")
    assert output(profile, 6, 6) == (("int", "0"), None)
    assert output(profile, 6, -2) == (("int", "8"), None)
    assert output(profile, -2, 6) == (("int", "-8"), None)


def test_excluded_function_does_not_return_via_main():
    from antiplagiat import ast_compare
    _, a, _ = EXAMPLES[0]
    source_code = a + "\nint main(){return energy({1,2,3});}"
    shape = tuple(ast_compare.functions(a, "cpp", "template.cpp")[0].shape)
    work = {"files": [{"path":"file.cpp", "lang":"cpp", "text":source_code}]}
    features, _ = analyzer.prepare_work(work, {"k":5, "window":4, "shingle":4}, ({}, {shape}, set()))
    assert features[1] and features[4] is None


def test_array_outputs_match_and_must_not_alias_inputs():
    a = """std::vector<int> f(const std::vector<int>& a) {
        std::vector<int> v;
        for (int x:a) if(x>0) v.push_back(x*3);
        return v;
    }"""
    b = """import java.util.*;
        class A { static List<Integer> g(int[] a){
            List<Integer> r = new ArrayList<>();
            for(int j=0;j<a.length;++j) if(a[j]>0) r.add(a[j]*3);
            return r;
        }}"""
    first, second = traces.describe(a, "cpp"), traces.describe(b, "java")
    assert output(first, [0,1,-1]) == output(second, [0,1,-1]) == (("list", "[3]"), None)
    assert traces.compare(first, second, 0)

"""New analysis must work from uploads through the saved result and export."""
import pytest

from antiplagiat import analyzer, cli, db
from antiplagiat.analytics import AttemptComparator
from test_v03 import client, pack

EXAMPLES = [
    ("cpp", """#include <vector>
int energy(const std::vector<int>& data) {
    int total = 0;
    for (int x : data) {
        if (x > 0) total += x * x;
    }
    return total;
}""", """#include <vector>
int cost(const std::vector<int>& xs) {
    int i = 0, acc = 0;
    while (i < xs.size()) {
        int value = xs[i];
        ++i;
        if (value <= 0) continue;
        acc = acc + value * value;
    }
    return acc;
}"""),
    ("java", """class Sample {
    static int energy(int[] data) {
        int total = 0;
        for (int x : data) {
            if (x > 0) total += x * x;
        }
        return total;
    }
}""", """class Task {
    public static int cost(int[] xs) {
        int acc = 0;
        for (int k = 0; k < xs.length; ++k) {
            int v = xs[k];
            if (v <= 0) continue;
            acc = acc + v * v;
        }
        return acc;
    }
}"""),
]


def pair(lang, a, b, mode=True):
    return analyzer.analyze(pack([("First/program."+lang, a), ("Other/task."+lang, b)]),
                            use_behavior=mode)["pairs"][0]


@pytest.mark.parametrize("lang,a,b", EXAMPLES)
def test_loop_equivalences(lang, a, b):
    classic = pair(lang, a, b, False)
    first, second = pair(lang, a, b), pair(lang, b, a)
    evidence = first["details"]["behavior"]
    assert evidence and evidence["matched"] >= 8 and evidence["supported"] >= 3
    assert len(evidence["shared"]) >= 2 and evidence["examples"]
    assert evidence["similarity"] == second["details"]["behavior"]["similarity"]
    assert classic["details"]["behavior"] is None
    assert evidence["static"] == classic["code_total"]
    assert first["flag"] and first["code_total"] == second["code_total"]
    assert not pair(lang, a, b.replace("v * v", "v + v").replace("value * value", "value + value"))["details"]["behavior"]


@pytest.mark.parametrize("lang,a,b", EXAMPLES)
def test_behavior_on_website(client, lang, a, b):
    files = [("archive", ("Иванов."+lang, a)), ("archive", ("Петров."+lang, b))]
    response = client.post("/upload", files=files, follow_redirects=False)
    assert response.status_code == 303
    saved = db.get(1)
    assert all(w["behavior_ready"] for w in saved["works"])
    for page in [client.get("/check/1/export"), client.get("/check/1/pair", params={"a":"Иванов","b":"Петров"})]:
        assert "Проверка поведения" in page.text and ("C++" if lang=="cpp" else "Java") in page.text
        assert "ограниченный набор операций Python" not in page.text


def test_cpp_java_same_signature():
    data = pack([("A/a.cpp", EXAMPLES[0][1]), ("B/b.java", EXAMPLES[1][2])])
    p, = analyzer.analyze(data)["pairs"]
    assert p["details"]["behavior"] and p["flag"]


@pytest.mark.parametrize("lang,a,b", EXAMPLES)
def test_old_behavior_version_is_preserved(lang, a, b):
    def one(student, cid, src):
        r = analyzer.analyze(pack([(student+"/task."+lang, src)]))
        r["id"] = cid
        return r, r["works"][0]
    first, later = one("a",1,a), one("b",2,b)
    comparator = AttemptComparator()
    assert comparator.compare(first, later)["details"]["behavior"]
    later[0]["code_method"] = "python_behavior_v1"
    assert comparator.compare(first, later)["details"]["behavior"] is None


@pytest.mark.parametrize("mode", [[], ["--static-only"], ["--legacy-07"]])
def test_cli_modes(mode, tmp_path, capsys):
    data = pack([("A/a.cpp", EXAMPLES[0][1]), ("B/b.java", EXAMPLES[1][2]),
                 ("labels.csv", "student_a,student_b,label\nA,B,1\n")])
    archive = tmp_path / "input.zip"
    archive.write_bytes(data)
    html = tmp_path / "export.html"
    assert cli.main(["check", str(archive), "--no-save", "-o", str(html), *mode]) == 0
    result = capsys.readouterr().out
    assert "None" not in result
    assert ("не определена (нет отметок)" if mode else "точность 100%") in result
    assert ("Проверка поведения" in html.read_text(encoding="utf-8")) is (not mode)


def test_cli_disallows_conflicting_modes():
    with pytest.raises(SystemExit) as exc:
        cli.main(["check", "input.zip", "--legacy-07", "--static-only"])
    assert exc.value.code == 2

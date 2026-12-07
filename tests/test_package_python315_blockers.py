"""Tests for the Python 3.15 blocker line on package pages (scripts/build_pages.py, #315)."""

import json
from pathlib import Path

from scripts import build_pages

ROOT = Path(__file__).resolve().parent.parent

TARGETS = [
    {"label": "3.14 win-amd64", "python": "3.14", "platform": "win-amd64"},
    {"label": "3.14 linux-x86_64", "python": "3.14", "platform": "linux-x86_64"},
    {"label": "3.13 musl-x86_64", "python": "3.13", "platform": "musl-x86_64"},
]


def make_package(name, rank=1, version="1.0.0", statuses=None):
    return {
        "rank": rank,
        "name": name,
        "version": version,
        "pure": False,
        "error": None,
        "results": statuses or ["wheel", "wheel", "wheel"],
    }


def make_scan(packages):
    return {
        "schema": 1,
        "wheelgap": "0.13.0",
        "generated": "2026-11-16T12:00:00Z",
        "targets": TARGETS,
        "packages": packages,
    }


def make_blocker(package, targets=("linux-x86_64",), fixed_in=None):
    return {"package": package, "version": "1.0", "fixed_in": fixed_in,
            "has_sdist": True, "targets": list(targets)}


def make_project(repo, stars, name, blockers):
    return {
        "repo": repo, "stars": stars, "sha": "a" * 40,
        "install": "pip install x==1.0",
        "py315": {"linux-x86_64": False, "macos-arm64": True, "win-amd64": True},
        "blockers": blockers, "name": name,
    }


def make_data(projects):
    return {
        "schema": 1, "generated": "2026-12-06", "python": "3.15",
        "python_released": "2026-10-09", "baselines": ["3.13", "3.14"],
        "uv": "0.13.1", "wheelgap": "0.19.0",
        "targets": ["linux-x86_64", "macos-arm64", "win-amd64"],
        "glibc": "2.39", "macos": "14.0",
        "candidates": len(projects), "candidates_python": len(projects), "candidates_other": 0,
        "projects": projects, "not_counted": [],
    }


def test_load_python315_blockers(tmp_path):
    path = tmp_path / "python-3.15-projects.json"
    path.write_text(json.dumps(make_data([
        make_project("a/one", 100, "One", [make_blocker("onnxruntime")]),
        make_project("b/two", 50, "Two", [make_blocker("onnxruntime"), make_blocker("PyYAML")]),
        make_project("c/three", 10, "Three", [make_blocker("PyYAML")]),
    ])), encoding="utf-8")
    blockers = build_pages.load_python315_blockers(path)
    assert [p["repo"] for p in blockers["onnxruntime"]] == ["a/one", "b/two"]
    assert [p["repo"] for p in blockers["pyyaml"]] == ["b/two", "c/three"]


def test_a_blocker_with_a_release_that_has_the_wheel_blocks_nothing(tmp_path):
    # PyYAML 6.0.4 has the wheel: the projects' pins are in the way, not PyYAML, so its page names none of them.
    path = tmp_path / "python-3.15-projects.json"
    path.write_text(json.dumps(make_data([
        make_project("a/one", 100, "One", [make_blocker("onnxruntime"), make_blocker("PyYAML", fixed_in="6.0.4")]),
        make_project("b/two", 50, "Two", [make_blocker("PyYAML", fixed_in="6.0.4")]),
    ])), encoding="utf-8")
    blockers = build_pages.load_python315_blockers(path)
    assert set(blockers) == {"onnxruntime"}
    assert [p["repo"] for p in blockers["onnxruntime"]] == ["a/one"]


def test_the_committed_data_names_onnxruntime_and_not_pyyaml():
    blockers = build_pages.load_python315_blockers(ROOT / "data" / "python-3.15-projects.json")
    assert "pyyaml" not in blockers  # every PyYAML blocker has a release with the wheel (fixed_in)
    onnx = [p["repo"] for p in blockers["onnxruntime"]]
    assert len(onnx) >= 5 and "microsoft/graphrag" in onnx
    stars = [p["stars"] for p in blockers["onnxruntime"]]
    assert stars == sorted(stars, reverse=True)
    package = make_package("onnxruntime", statuses=["missing", "wheel", "wheel"])
    html = build_pages.page(package, make_scan([package]), "3.14", python315_blockers=blockers)
    assert f"it blocks {len(onnx)} of GitHub's most-starred Python projects: " in html
    pyyaml = make_package("PyYAML")
    assert "it blocks" not in build_pages.page(pyyaml, make_scan([pyyaml]), "3.14", python315_blockers=blockers)


def test_the_line_joins_the_names_with_and():
    projects = [make_project(f"o/p{i}", 300 - i, f"P{i}", [make_blocker("x")]) for i in range(3)]
    package = make_package("x", statuses=["missing", "wheel", "wheel"])
    html = build_pages.page(package, make_scan([package]), "3.14", python315_blockers={"x": projects})
    assert ('projects: <a href="../../python-3.15/p/o/p0/">P0</a>, <a href="../../python-3.15/p/o/p1/">P1</a> and '
            '<a href="../../python-3.15/p/o/p2/">P2</a>.</p>') in html
    html = build_pages.page(package, make_scan([package]), "3.14", python315_blockers={"x": projects[:1]})
    assert 'it blocks 1 of GitHub\'s most-starred Python projects: <a href="../../python-3.15/p/o/p0/">P0</a>.</p>' in html


def test_the_line_escapes_names():
    projects = [make_project("o/p", 1, "<b>&", [make_blocker("x")])]
    package = make_package("x", statuses=["missing", "wheel", "wheel"])
    html = build_pages.page(package, make_scan([package]), "3.14", python315_blockers={"x": projects})
    assert '<a href="../../python-3.15/p/o/p/">&lt;b&gt;&amp;</a>' in html and "<b>&" not in html


def test_load_python315_blockers_missing_or_invalid(tmp_path):
    assert build_pages.load_python315_blockers(tmp_path / "no-such-file.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"projects": []}), encoding="utf-8")
    assert build_pages.load_python315_blockers(bad) == {}


def test_page_names_the_blocked_projects_most_starred_first():
    projects = [
        make_project(f"o/p{i}", stars, f"Project{i}", [make_blocker("onnxruntime")])
        for i, stars in enumerate([600, 500, 400, 300, 200, 100])
    ]
    blockers = {"onnxruntime": projects}
    package = make_package("onnxruntime", statuses=["missing", "wheel", "wheel"])
    html = build_pages.page(package, make_scan([package]), "3.14", python315_blockers=blockers)
    assert "On <a href=\"../../python-3.15/\">Python 3.15</a> it blocks 6 of GitHub's most-starred Python projects:" in html
    for i in range(5):
        assert f'<a href="../../python-3.15/p/o/p{i}/">Project{i}</a>' in html
    assert "Project5" not in html
    assert '<a href="../../python-3.15/p/o/p4/">Project4</a> and 1 more.</p>' in html
    # Most-starred first: Project0's link comes before Project4's.
    assert html.index("Project0") < html.index("Project4")


def test_page_leaves_the_line_out_without_blockers():
    package = make_package("onnxruntime", statuses=["missing", "wheel", "wheel"])
    scan = make_scan([package])
    assert "it blocks" not in build_pages.page(package, scan, "3.14")
    assert "it blocks" not in build_pages.page(package, scan, "3.14", python315_blockers={"other": []})
    assert "it blocks" not in build_pages.page(
        package, scan, "3.14", python315_blockers={"onnxruntime": []})


def test_build_writes_the_blocker_line(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    site = tmp_path / "site"
    package = make_package("onnxruntime", statuses=["missing", "wheel", "wheel"])
    other = make_package("requests")
    (data_dir / "coverage.json").write_text(
        json.dumps(make_scan([package, other])), encoding="utf-8")
    (data_dir / "python-3.15-projects.json").write_text(json.dumps(make_data([
        make_project("a/one", 100, "One", [make_blocker("onnxruntime")]),
    ])), encoding="utf-8")
    assert build_pages.build(data_dir / "coverage.json", site, notes_dir=None, builds_path=None) == 2
    page = (site / "p" / "onnxruntime" / "index.html").read_text(encoding="utf-8")
    assert "On <a href=\"../../python-3.15/\">Python 3.15</a> it blocks 1 of GitHub's most-starred Python projects:" in page
    assert '<a href="../../python-3.15/p/a/one/">One</a>' in page
    assert "it blocks" not in (site / "p" / "requests" / "index.html").read_text(encoding="utf-8")


def test_release_blockers_are_not_listed_on_package_pages(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    site = tmp_path / "site"
    packages = [make_package(name, statuses=["missing", "wheel", "wheel"])
                for name in ("my-project", "needs-release", "real-blocker")]
    project = make_project("a/my-project", 100, "My Project", [
        make_blocker("My_Project"),
        {**make_blocker("needs-release"), "requires_python": "<3.15"},
        make_blocker("real-blocker"),
    ])
    project["install"] = "pip install My_Project==1.0"
    (data_dir / "coverage.json").write_text(json.dumps(make_scan(packages)), encoding="utf-8")
    (data_dir / "python-3.15-projects.json").write_text(
        json.dumps(make_data([project])), encoding="utf-8")
    assert build_pages.build(data_dir / "coverage.json", site, notes_dir=None, builds_path=None) == 3

    def page_for(name):
        return (site / "p" / name / "index.html").read_text(encoding="utf-8")

    assert "it blocks" not in page_for("my-project")
    assert "it blocks" not in page_for("needs-release")
    assert 'projects: <a href="../../python-3.15/p/a/my-project/">My Project</a>' in page_for("real-blocker")

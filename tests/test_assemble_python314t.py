"""Offline tests for the 3.14t recheck plan and snapshot assembly (issue #378, item 4)."""

import json
from pathlib import Path

import pytest

from scripts import assemble_python314t_snapshot as assemble
from scripts import build_python315_page as page

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))


def result_file(directory, repo, outcome, blockers=(), downloads=None):
    """Write one per-project result the way the recheck would leave it."""
    result = {"repo": repo, "py314t": dict(outcome), "blockers": list(blockers)}
    if downloads is not None:
        result["downloads_last_month"] = downloads
    (directory / f"{assemble.slug(repo)}.json").write_text(
        json.dumps(result) + "\n", encoding="utf-8"
    )
    return result


BLOCKER = {
    "package": "numpy",
    "version": "2.5.5",
    "fixed_in": None,
    "has_sdist": False,
    "targets": ["linux-x86_64", "macos-arm64", "win-amd64"],
    "note": "Missing wheel for this release confirmed with pip cp314t.",
}


def fixture():
    """A 3.15-shaped snapshot small enough to reason about."""
    fine = {target: True for target in page.TARGETS}
    return {
        "schema": 1,
        "generated": "2026-12-06",
        "python": "3.15",
        "python_released": "2026-10-09",
        "baselines": ["3.13", "3.14"],
        "uv": "0.13.1",
        "wheelgap": "0.19.0",
        "targets": list(page.TARGETS),
        "glibc": "2.39",
        "macos": "14.0",
        "candidates": 3,
        "candidates_python": 3,
        "candidates_other": 0,
        "gap_index": "https://wheelgap.github.io/wheels/simple/",
        "projects": [
            {
                "repo": "owner/pinned",
                "area": "web",
                "stars": 10,
                "sha": "a" * 40,
                "install": "pip install pinned==1.0",
                "py315": dict(fine),
                "blockers": [],
                "name": "Pinned",
            },
            {
                "repo": "owner/repo-file",
                "area": "web",
                "stars": 20,
                "sha": "b" * 40,
                "install": "pip install -r requirements.txt",
                "py315": dict(fine),
                "blockers": [],
                "name": "RepoFile",
            },
            {
                "repo": "owner/none",
                "area": "web",
                "stars": 30,
                "sha": "c" * 40,
                "install": "pip install none==3.0",
                "py315": dict(fine),
                "blockers": [],
                "name": "None",
            },
        ],
        "not_counted": [{"repo": "owner/skipped", "stars": 40, "why": "no_input"}],
    }


def test_plan_lists_every_counted_project_with_its_recheck(tmp_path):
    data = load("python-3.15-projects.json")
    assert assemble.plan(data, tmp_path) == 0

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["projects"] == 115
    assert manifest["pinned"] == 91
    assert manifest["repo-file"] == 24
    assert len(list(tmp_path.glob("*.json"))) == 116  # one per project, plus the manifest

    comfy = next(p for p in data["projects"] if p["repo"] == "Comfy-Org/ComfyUI")
    repo_file = json.loads(
        (tmp_path / f"{assemble.slug('Comfy-Org/ComfyUI')}.json").read_text(encoding="utf-8")
    )
    assert repo_file["kind"] == "repo-file"
    assert repo_file["requirements_file"] == "requirements.txt"
    assert repo_file["requirements_url"] == (
        f"https://raw.githubusercontent.com/Comfy-Org/ComfyUI/{comfy['sha']}/requirements.txt"
    )
    assert f"curl -fsSL '{repo_file['requirements_url']}'" in repo_file["collector_command"]
    assert "--requirements requirements.txt" in repo_file["collector_command"]

    pinned = json.loads(
        (tmp_path / f"{assemble.slug('firecrawl/firecrawl')}.json").read_text(encoding="utf-8")
    )
    assert pinned["kind"] == "pinned"
    assert pinned["spec"] == "firecrawl==4.60.0"
    assert "--spec 'firecrawl==4.60.0'" in pinned["collector_command"]


def test_plan_refuses_an_install_with_no_recheck_path(tmp_path):
    data = {"projects": [{"repo": "owner/odd", "install": "pip install -e .", "sha": "a" * 40}]}
    with pytest.raises(ValueError, match="no committed recheck path"):
        assemble.plan(data, tmp_path)


def test_merging_the_committed_evidence_reproduces_the_committed_snapshot(tmp_path):
    original = load("python-3.15-projects.json")
    committed = load("python-3.14t-projects.json")
    counted = {p["repo"].lower() for p in committed["projects"]}

    results = tmp_path / "results"
    results.mkdir()
    for p in committed["projects"]:
        result_file(results, p["repo"], p["py314t"], p.get("blockers", []),
                    p.get("downloads_last_month"))
    for p in original["projects"]:  # the rechecks that found no wheels-only 3.14 baseline
        if p["repo"].lower() not in counted:
            result_file(results, p["repo"], {target: None for target in page.TARGETS})

    out = tmp_path / "python-3.14t-projects.json"
    assert assemble.merge(
        original, results,
        committed["generated"], committed["python_released"], committed["uv"], out,
    ) == 0
    assert out.read_text(encoding="utf-8") == (
        ROOT / "data" / "python-3.14t-projects.json"
    ).read_text(encoding="utf-8")


def test_merge_routes_an_all_null_recheck_to_not_wheels_before(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    data = fixture()
    fine = {target: True for target in page.TARGETS}
    result_file(results, "owner/pinned", fine, downloads=500)
    result_file(results, "owner/repo-file", {target: False for target in page.TARGETS}, [BLOCKER])
    result_file(results, "owner/none", {target: None for target in page.TARGETS})

    out = tmp_path / "merged.json"
    assert assemble.merge(data, results, "2026-12-10", "2025-10-07", "0.13.10", out) == 0
    merged = json.loads(out.read_text(encoding="utf-8"))

    assert [p["repo"] for p in merged["projects"]] == ["owner/pinned", "owner/repo-file"]
    assert merged["projects"][0]["downloads_last_month"] == 500
    assert merged["projects"][1]["blockers"] == [BLOCKER]
    assert merged["projects"][1]["install"] == "pip install -r requirements.txt"
    assert merged["not_counted"] == [
        {"repo": "owner/skipped", "stars": 40, "why": "no_input"},
        {"repo": "owner/none", "stars": 30, "why": "not_wheels_before"},
    ]
    assert merged["python"] == "3.14t"
    assert merged["baselines"] == ["3.14"]
    assert merged["generated"] == "2026-12-10"
    assert merged["uv"] == "0.13.10"
    assert page.check(merged) == []


def test_merge_refuses_a_missing_result(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    fine = {target: True for target in page.TARGETS}
    result_file(results, "owner/pinned", fine)
    result_file(results, "owner/repo-file", fine)

    with pytest.raises(SystemExit, match="no result for owner/none"):
        assemble.merge(fixture(), results, "2026-12-10", "2025-10-07", "0.13.10",
                       tmp_path / "merged.json")


def test_merge_refuses_a_result_for_an_uncounted_project(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    fine = {target: True for target in page.TARGETS}
    result_file(results, "owner/pinned", fine)
    result_file(results, "owner/repo-file", fine)
    result_file(results, "owner/none", {target: None for target in page.TARGETS})
    result_file(results, "owner/extra", fine)

    with pytest.raises(SystemExit, match="did not count: owner/extra"):
        assemble.merge(fixture(), results, "2026-12-10", "2025-10-07", "0.13.10",
                       tmp_path / "merged.json")


def test_merge_refuses_two_results_for_one_project(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    fine = {target: True for target in page.TARGETS}
    for name in ("first.json", "second.json"):
        (results / name).write_text(
            json.dumps({"repo": "owner/pinned", "py314t": fine}) + "\n",
            encoding="utf-8",
        )

    with pytest.raises(SystemExit, match="two result files"):
        assemble.merge(fixture(), results, "2026-12-10", "2025-10-07", "0.13.10",
                       tmp_path / "merged.json")


def test_merge_refuses_a_malformed_outcome(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    fine = {target: True for target in page.TARGETS}
    result_file(results, "owner/repo-file", fine)
    result_file(results, "owner/none", {target: None for target in page.TARGETS})
    (results / f"{assemble.slug('owner/pinned')}.json").write_text(
        json.dumps({"repo": "owner/pinned", "py314t": {"linux-x86_64": True}}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="py314t isn't a true, false or null per target"):
        assemble.merge(fixture(), results, "2026-12-10", "2025-10-07", "0.13.10",
                       tmp_path / "merged.json")


def test_merge_refuses_a_result_the_page_would_reject(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    fine = {target: True for target in page.TARGETS}
    result_file(results, "owner/pinned", fine)
    result_file(results, "owner/repo-file", {target: False for target in page.TARGETS}, [])
    result_file(results, "owner/none", {target: None for target in page.TARGETS})

    with pytest.raises(SystemExit, match="would not build a page"):
        assemble.merge(fixture(), results, "2026-12-10", "2025-10-07", "0.13.10",
                       tmp_path / "merged.json")

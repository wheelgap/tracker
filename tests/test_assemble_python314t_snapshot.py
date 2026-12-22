
"""Offline tests for the committed 3.14t snapshot assembly."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import assemble_python314t_snapshot as assembler

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ("linux-x86_64", "macos-arm64", "win-amd64")

BETA_BLOCKER = {
    "package": "beta-dep",
    "version": "2.0",
    "fixed_in": None,
    "has_sdist": True,
    "targets": ["macos-arm64", "win-amd64"],
    "note": "Missing wheel for this release confirmed with pip cp314t.",
}

BASE = {
    "schema": 1,
    "generated": "2026-12-06",
    "python": "3.15",
    "python_released": "2026-10-09",
    "baselines": ["3.13", "3.14"],
    "uv": "0.13.1",
    "wheelgap": "0.19.0",
    "targets": list(TARGETS),
    "glibc": "2.39",
    "macos": "14.0",
    "candidates": 6,
    "candidates_python": 5,
    "candidates_other": 1,
    "projects": [
        {
            "repo": "example/alpha",
            "area": "ai",
            "stars": 1000,
            "sha": "a" * 40,
            "install": "pip install alpha==1.0.0",
            "py315": {t: True for t in TARGETS},
            "blockers": [],
            "name": "Alpha",
        },
        {
            "repo": "example/beta",
            "area": "devtools",
            "stars": 900,
            "sha": "b" * 40,
            "install": "pip install -r requirements.txt",
            "py315": {
                "linux-x86_64": True,
                "macos-arm64": False,
                "win-amd64": False,
            },
            "blockers": [dict(BETA_BLOCKER)],
            "name": "Beta",
        },
        {
            "repo": "example/gamma",
            "area": "other",
            "stars": 800,
            "sha": "c" * 40,
            "install": "pip install . (pyproject.toml dependencies)",
            "py315": {
                "linux-x86_64": True,
                "macos-arm64": None,
                "win-amd64": None,
            },
            "blockers": [],
            "name": "Gamma",
        },
        {
            "repo": "example/delta",
            "area": "ai",
            "stars": 700,
            "sha": "d" * 40,
            "install": "pip install delta==0.5.0",
            "py315": {t: True for t in TARGETS},
            "blockers": [],
            "downloads_last_month": 1234,
            "name": "Delta",
        },
        {
            "repo": "example/epsilon",
            "area": "ai",
            "stars": 600,
            "sha": "e" * 40,
            "install": "pip install epsilon==3.2.1",
            "py315": {t: True for t in TARGETS},
            "blockers": [],
            "name": "Epsilon",
        },
    ],
    "not_counted": [
        {"repo": "example/zeta", "stars": 500, "why": "no_input"},
    ],
    "gap_index": "https://wheelgap.example/simple/",
}

RESULTS = {
    "example/alpha": {"py314t": {t: True for t in TARGETS}, "blockers": []},
    "example/beta": {
        "py314t": {
            "linux-x86_64": True,
            "macos-arm64": False,
            "win-amd64": False,
        },
        "blockers": [dict(BETA_BLOCKER)],
    },
    "example/gamma": {
        "py314t": {t: None for t in TARGETS},
        "blockers": [],
    },
    "example/delta": {"py314t": {t: True for t in TARGETS}, "blockers": []},
    "example/epsilon": {
        "py314t": {
            "linux-x86_64": True,
            "macos-arm64": True,
            "win-amd64": False,
        },
        "blockers": [
            {
                "package": "epsilon-dep",
                "version": "1.1",
                "fixed_in": None,
                "has_sdist": False,
                "targets": ["win-amd64"],
                "note": "Missing wheel for this release confirmed with pip cp314t.",
            }
        ],
    },
}


def merge_base_and_results(**overrides):
    defaults = {"generated": "2026-12-10", "uv": "0.13.10", "wheelgap": "0.19.0"}
    defaults.update(overrides)
    return assembler.merge(BASE, RESULTS, **defaults)


def test_plan_enumerates_collector_commands_and_raw_urls():
    work = assembler.plan(BASE)

    assert [entry["repo"] for entry in work["pinned"]] == [
        "example/alpha",
        "example/delta",
        "example/epsilon",
    ]
    assert work["pinned"][0]["spec"] == "alpha==1.0.0"
    assert work["pinned"][0]["command"] == [
        "python3",
        "scripts/collect_python314t.py",
        "--spec",
        "alpha==1.0.0",
        "--regular",
        assembler.REGULAR,
        "--threaded",
        assembler.THREADED,
        "--out",
        work["pinned"][0]["command"][-1],
    ]

    by_repo = {entry["repo"]: entry for entry in work["repo_files"]}
    assert set(by_repo) == {"example/beta", "example/gamma"}
    assert by_repo["example/beta"]["file"] == "requirements.txt"
    assert by_repo["example/beta"]["raw_url"] == (
        "https://raw.githubusercontent.com/example/beta/"
        + "b" * 40
        + "/requirements.txt"
    )
    assert by_repo["example/gamma"]["file"] == "pyproject.toml"
    assert by_repo["example/gamma"]["raw_url"].endswith("/pyproject.toml")

    beta = by_repo["example/beta"]
    assert beta["download_command"] == [
        "curl", "-fsSL", beta["raw_url"], "-o", beta["download"],
    ]
    assert beta["command"] == [
        "python3",
        "scripts/collect_python314t.py",
        "--requirements",
        beta["download"],
        "--regular",
        assembler.REGULAR,
        "--threaded",
        assembler.THREADED,
        "--out",
        beta["command"][-1],
    ]


def test_plan_refuses_unknown_install_strings():
    broken = json.loads(json.dumps(BASE))
    broken["projects"][0]["install"] = "pip install -e ."

    with pytest.raises(ValueError, match="unsupported install string"):
        assembler.plan(broken)


def test_plan_rejects_a_base_the_page_check_rejects():
    broken = json.loads(json.dumps(BASE))
    broken["projects"][0]["sha"] = "not-a-commit"

    with pytest.raises(ValueError, match="page's check"):
        assembler.plan(broken)


def test_merge_assembles_the_snapshot():
    assembled = merge_base_and_results()

    assert [p["repo"] for p in assembled["projects"]] == [
        "example/alpha",
        "example/beta",
        "example/delta",
        "example/epsilon",
    ]
    beta = assembled["projects"][1]
    assert beta["py314t"] == {
        "linux-x86_64": True,
        "macos-arm64": False,
        "win-amd64": False,
    }
    assert beta["blockers"] == [dict(BETA_BLOCKER)]
    assert beta["install"] == "pip install -r requirements.txt"

    delta = assembled["projects"][2]
    assert delta["downloads_last_month"] == 1234
    assert "downloads_last_month" not in assembled["projects"][0]

    # the 3.15 not-counted entries carry over unchanged, an all-null recheck
    # lands after them as not_wheels_before
    assert assembled["not_counted"] == [
        {"repo": "example/zeta", "stars": 500, "why": "no_input"},
        {"repo": "example/gamma", "stars": 800, "why": "not_wheels_before"},
    ]

    assert assembled["python"] == "3.14t"
    assert assembled["baselines"] == ["3.14"]
    assert assembled["candidates"] == 6
    assert assembled["candidates_python"] == 5
    assert assembled["candidates_other"] == 1
    assert assembled["glibc"] == "2.39"
    assert assembled["macos"] == "14.0"
    assert assembler.page.check(assembled) == []


def test_merge_requires_every_base_project():
    results = dict(RESULTS)
    results.pop("example/epsilon")

    with pytest.raises(ValueError, match="missing results"):
        assembler.merge(BASE, results, generated="2026-12-10",
                        uv="0.13.10", wheelgap="0.19.0")


def test_merge_rejects_unknown_repos():
    results = dict(RESULTS)
    results["example/never-heard"] = {"py314t": {}, "blockers": []}

    with pytest.raises(ValueError, match="not in the base snapshot"):
        assembler.merge(BASE, results, generated="2026-12-10",
                        uv="0.13.10", wheelgap="0.19.0")


def test_merge_rejects_a_partial_outcome():
    results = json.loads(json.dumps(RESULTS))
    del results["example/alpha"]["py314t"]["win-amd64"]

    with pytest.raises(ValueError, match="exactly the targets"):
        assembler.merge(BASE, results, generated="2026-12-10",
                        uv="0.13.10", wheelgap="0.19.0")


def test_merge_refuses_what_the_page_check_would_reject():
    # the merge's own field validation passes; the page's check() must be
    # the reason nothing is written for a project like this
    broken = json.loads(json.dumps(BASE))
    broken["projects"][0]["name"] = "x" * 101

    with pytest.raises(ValueError, match="page's check"):
        assembler.merge(broken, RESULTS, generated="2026-12-10",
                         uv="0.13.10", wheelgap="0.19.0")


def test_merge_rebuilds_the_committed_snapshot():
    """The committed 3.14t file must be reproducible from committed code."""
    base = json.loads(
        (ROOT / "data" / "python-3.15-projects.json").read_text(encoding="utf-8")
    )
    committed = json.loads(
        (ROOT / "data" / "python-3.14t-projects.json").read_text(encoding="utf-8")
    )

    by_repo = {p["repo"]: p for p in committed["projects"]}
    results = {}
    for project in base["projects"]:
        entry = by_repo.get(project["repo"])
        if entry is None:
            # a 3.15 project whose 3.14 recheck resolved nowhere
            results[project["repo"]] = {
                "py314t": {t: None for t in TARGETS},
                "blockers": [],
            }
        else:
            results[project["repo"]] = {
                "py314t": entry["py314t"],
                "blockers": entry["blockers"],
            }

    assembled = assembler.merge(
        base,
        results,
        generated=committed["generated"],
        uv=committed["uv"],
        wheelgap=committed["wheelgap"],
    )

    rendered = json.dumps(assembled, indent=2, ensure_ascii=False) + "\n"
    assert rendered == (ROOT / "data" / "python-3.14t-projects.json").read_text(
        encoding="utf-8"
    )


def test_cli_plan_writes_the_real_work_list(tmp_path):
    out = tmp_path / "plan.json"
    result = subprocess.run(
        [
            sys.executable,
            "scripts/assemble_python314t_snapshot.py",
            "plan",
            "--base",
            "data/python-3.15-projects.json",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

    work = json.loads(out.read_text(encoding="utf-8"))
    assert len(work["pinned"]) == 91
    assert len(work["repo_files"]) == 24
    assert all(
        entry["raw_url"].startswith(
            f"https://raw.githubusercontent.com/{entry['repo']}/"
        )
        for entry in work["repo_files"]
    )


def test_cli_merge_writes_nothing_when_it_refuses(tmp_path):
    base = json.loads(
        (ROOT / "data" / "python-3.15-projects.json").read_text(encoding="utf-8")
    )
    results = {
        p["repo"]: {"py314t": {t: None for t in TARGETS}, "blockers": []}
        for p in base["projects"]
    }
    results.pop(base["projects"][0]["repo"])
    results_path = tmp_path / "results.json"
    results_path.write_text(json.dumps(results), encoding="utf-8")

    out = tmp_path / "snapshot.json"
    result = subprocess.run(
        [
            sys.executable,
            "scripts/assemble_python314t_snapshot.py",
            "merge",
            "--base",
            "data/python-3.15-projects.json",
            "--results",
            str(results_path),
            "--generated",
            "2026-12-10",
            "--uv",
            "0.13.10",
            "--wheelgap",
            "0.19.0",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "missing results" in result.stderr
    assert not out.exists()

"""Regression checks for the committed Python 3.14t snapshot."""

import json
import re
from pathlib import Path

from scripts import build_python315_page as page

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT / "data" / name).read_text())


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def test_regular_314_success_and_threaded_failure_stays_counted():
    data = load("python-3.14t-projects.json")
    projects = {p["repo"].lower(): p for p in data["projects"]}
    not_counted = {p["repo"].lower() for p in data["not_counted"]}

    # Independent positive controls identified in PR #330 review.
    controls = {
        "gradio-app/gradio": "brotli",
        "unclecode/crawl4ai": "brotli",
        "crewaiinc/crewai": "lancedb",
        "explosion/spacy": "spacy",
        "google/langextract": "google-crc32c",
    }

    for repo, expected_blocker in controls.items():
        assert repo in projects, repo
        assert repo not in not_counted, repo
        project = projects[repo]
        assert all(v is False for v in project["py314t"].values()), repo
        assert expected_blocker in {
            canonical(b["package"]) for b in project["blockers"]
        }, repo


def test_cross_check_against_python315_sample():
    original = load("python-3.15-projects.json")
    current = load("python-3.14t-projects.json")

    previously_counted = {p["repo"].lower() for p in original["projects"]}
    counted = {p["repo"].lower() for p in current["projects"]}
    excluded = {
        p["repo"].lower(): p["why"]
        for p in current["not_counted"]
    }

    # Catch the original incorrect exclusion of 49 projects.
    assert len(previously_counted) == 115
    assert len(counted) == 112

    newly_excluded = previously_counted - counted
    assert len(newly_excluded) == 3
    assert all(
        excluded.get(repo) == "not_wheels_before"
        for repo in newly_excluded
    )

    assert len(page.blocked(current)) == 52
    assert sum(
        v is False
        for p in current["projects"]
        for v in p["py314t"].values()
    ) == 139
    assert page.check(current) == []


def test_verified_newer_wheels_and_page_methodology():
    data = load("python-3.14t-projects.json")

    fixes = {
        (canonical(b["package"]), b["version"], b["fixed_in"])
        for p in data["projects"]
        for b in p["blockers"]
        if b["fixed_in"]
    }

    assert ("pandas", "2.3.3", "3.0.0") in fixes
    assert ("tokenizers", "0.21.4", "0.23.3") in fixes

    html = page.page(data)
    assert "112 projects resolved from wheels" in html
    assert "52 counted projects were blocked" in html
    assert "139 project/platform comparisons" in html
    assert "No project-level 3.14t-only blocker was found" not in html
    assert "66 projects were counted" not in html

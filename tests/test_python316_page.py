"""A first look at Python 3.16 (#326): scripts/build_python316_page.py (the page and the shape check the commit job
runs), from the committed data/python-3.16.json and small hand-made files. Offline; scan_python316.py, which needs
wheelgap, is tested in tests/test_scan_python316.py."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import build_python316_page as page_mod
from table_checks import check_tables

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "python-3.16.json"
PLATFORMS = ["linux-x86_64", "macos-arm64", "win-amd64"]


def package(rank, name, kinds, uploaded=None, version="1.0"):
    return {"rank": rank, "name": name, "version": version, "results": dict(zip(PLATFORMS, kinds)), "uploaded": uploaded}


def sample():
    return {
        "schema": 1, "generated": "2026-12-08", "python": "3.16", "wheelgap": "0.19.0", "top": 4, "platforms": list(PLATFORMS),
        "glibc": "2.36", "musl": "1.2", "macos": "14.0",
        "releases": [{"version": "3.16.0a1", "date": "2026-10-13"}, {"version": "3.16.0a2", "date": "2026-11-10"}],
        "packages": [
            package(1, "early-bird", ["cp316", "cp316", "none"], uploaded="2026-11-20"),
            package(2, "stable-abi", ["abi3", "abi3", "abi3"]),
            package(3, "some-tool", ["any", "none", "any"]),
            package(4, "waiting", ["none", "none", "none"]),
        ],
        "failed": [],
    }  # fmt: skip


def test_the_committed_file_passes_its_check():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    assert page_mod.check(data) == []
    assert data["python"] == "3.16" and len(data["packages"]) + len(data["failed"]) == data["top"]


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda d: d.update(extra=1), "keys aren't"),
        (lambda d: d.update(python="3.15"), "python isn't 3.16"),
        (lambda d: d.update(platforms=["pyodide"]), "platforms isn't"),
        (lambda d: d["packages"][0]["results"].update({"linux-x86_64": "wheel"}), "results isn't"),
        (lambda d: d["packages"][0].update(uploaded=None), "uploaded isn't"),
        (lambda d: d["packages"][1].update(uploaded="2026-11-20"), "uploaded isn't"),
        (lambda d: d["packages"][0].update(name="<script>"), "name isn't a package name"),
        (lambda d: d["packages"][0].update(extra=1), "hasn't the keys"),
        (lambda d: d["packages"].append(copy.deepcopy(d["packages"][0])), "listed twice"),
        (lambda d: d["releases"].reverse(), "oldest first"),
        (lambda d: d["releases"].append({"version": "3.15.1", "date": "2026-12-01"}), "releases isn't"),
        (lambda d: d.update(failed=["a b"]), "failed isn't"),
        (lambda d: d.update(top=True), "top isn't"),
    ],
)  # fmt: skip
def test_check_refuses_other_shapes(change, problem):
    data = sample()
    assert page_mod.check(data) == []
    change(data)
    assert any(problem in p for p in page_mod.check(data)), page_mod.check(data)


def test_groups_headline_and_lede():
    data = sample()
    g = page_mod.groups(data)
    assert {k: [p["name"] for p in v] for k, v in g.items()} == {
        "cp316": ["early-bird"], "everywhere": ["stable-abi"], "some": ["some-tool"], "none": ["waiting"]}  # fmt: skip
    assert page_mod.headline(data) == "1 of the 4 top packages with compiled wheels already ships wheels built for Python 3.16"
    assert page_mod.lede(data) == (
        "Python 3.16 is in alpha: 3.16.0a2 came out on 10 November 2026. Of the 4 most downloaded PyPI packages with "
        "compiled wheels, 1 ships a wheel built for 3.16 (cp316) in the latest release. Of the others, 1 install on it "
        "from wheels anyway on all 3 platforms the tracker checks, from stable-ABI (abi3) wheels or wheels with no "
        "Python ABI tag, and 1 on some of them. The other 1 have no wheel for 3.16 on any of them."
    )


def test_with_no_cp316_wheel_the_page_says_none():
    data = sample()
    data["packages"][0].update(results=dict(zip(PLATFORMS, ["none"] * 3)), uploaded=None)
    assert page_mod.headline(data) == "None of the 4 top packages with compiled wheels ships a wheel built for Python 3.16 yet"
    assert "none ships a wheel built for 3.16 (cp316) in its latest release yet. 1 install on it" in page_mod.lede(data)
    out = page_mod.page(data)
    assert "No package here has a wheel built for Python 3.16 (cp316) in its latest release yet." in out
    assert 'id="caption-cp316"' not in out


@pytest.mark.parametrize(
    ("releases", "stage"),
    [
        ([], "pre-release"),
        ([{"version": "3.16.0a2", "date": "2026-11-10"}], "alpha"),
        ([{"version": "3.16.0b1", "date": "2027-05-06"}], "beta"),
        ([{"version": "3.16.0rc1", "date": "2027-08-03"}], "release candidate"),
        ([{"version": "3.16.0", "date": "2027-10-01"}], "final"),
    ],
)
def test_the_page_says_what_stage_python_316_is_at(releases, stage):
    data = sample()
    data["releases"] = releases
    assert page_mod.stage(data) == stage
    out = page_mod.page(data)
    assert ("still a pre-release, so expect this to change" in out) == (stage != "final")
    if stage in ("alpha", "beta", "release candidate"):
        assert f"Python 3.16 is in {stage}: {releases[-1]['version']} came out on" in out


def test_the_page_shows_each_platform_and_when_the_cp316_wheel_was_uploaded():
    out = page_mod.page(sample(), frozenset({"stable-abi"}))
    check_tables(out)
    cp316 = out.split('id="caption-cp316"')[1].split("</table>")[0]
    assert "early-bird" in cp316 and cp316.count("✓ cp316") == 2 and cp316.count("✗ none") == 1
    assert "20 November 2026<br><small>after 3.16.0a2 came out</small>" in cp316
    covered = out.split('id="caption-covered"')[1].split("</table>")[0]
    assert covered.index("stable-abi") < covered.index("some-tool")
    assert '<a href="../p/stable-abi/"><code>stable-abi</code></a>' in covered  # it has a package page
    assert "Newest cp316 wheel uploaded" not in covered
    waiting = out.split('id="waiting"')[1].split("</section>")[0]
    assert "<code>waiting</code>" in waiting
    assert '<link rel="canonical" href="https://wheelgap.github.io/tracker/python-3.16/">' in out


def test_the_page_escapes_everything_from_the_data():
    data = sample()
    data["packages"][1]["version"] = "1.0+x<b"
    data["failed"] = ["gone"]
    out = page_mod.page(data)
    assert "1.0+x<b" not in out and "1.0+x&lt;b" in out
    assert "PyPI didn't answer for 1 package on the day, so it is left out: gone." in out


def test_build_writes_the_page_and_the_sitemap(tmp_path):
    path = tmp_path / "python-3.16.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    site = tmp_path / "site"
    (site / "p" / "waiting").mkdir(parents=True)
    (site / "p" / "waiting" / "index.html").write_text("x", encoding="utf-8")
    written = page_mod.build(path, site)
    assert written == site / "python-3.16" / "index.html"
    assert '<a href="../p/waiting/"><code>waiting</code></a>' in written.read_text(encoding="utf-8")
    assert "<loc>https://wheelgap.github.io/tracker/python-3.16/</loc>" in (site / "sitemap.xml").read_text(encoding="utf-8")


def test_the_committed_data_builds(tmp_path):
    out = page_mod.build(DATA, tmp_path / "site").read_text(encoding="utf-8")
    check_tables(out)


def test_the_check_command_is_what_the_commit_job_runs(tmp_path):
    script = ROOT / "scripts" / "build_python316_page.py"
    good = tmp_path / "good.json"
    good.write_text(json.dumps(sample()), encoding="utf-8")
    assert subprocess.run([sys.executable, script, "--check", good], capture_output=True).returncode == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({**sample(), "python": "3.17"}), encoding="utf-8")
    run = subprocess.run([sys.executable, script, "--check", bad], capture_output=True, text=True)
    assert run.returncode == 1 and "python isn't 3.16" in run.stderr
    big = tmp_path / "big.json"
    big.write_text(" " * (page_mod.MAX_BYTES + 1), encoding="utf-8")
    assert subprocess.run([sys.executable, script, "--check", big], capture_output=True).returncode == 1


def test_the_workflow_refreshes_checks_and_publishes_it_without_failing_the_deploy():
    workflow = (ROOT / ".github" / "workflows" / "scan.yml").read_text(encoding="utf-8")
    scan = workflow.split("  pip-check:")[0]
    step = scan.split("- name: Look for Python 3.16 wheels in the top packages")[1].split("- name:")[0]
    assert "continue-on-error: true" in step and "timeout-minutes:" in step
    assert 'uv run --no-project --with "$WHEELGAP_INSTALL" python scripts/scan_python316.py data/coverage.json data/python-3.16.json' in step
    assert "data/python-3.16.json" in scan.split("upload-artifact")[-1]
    commit = workflow.split("  commit:")[1].split("  cards:")[0]
    assert "python3 scripts/build_python316_page.py --check data/python-3.16.json" in commit
    assert "git add data/python-3.16.json" in commit
    assert ('if ! python3 scripts/build_python316_page.py data/python-3.16.json _site; then\n'
            '            echo "::warning::build_python316_page failed') in workflow  # fmt: skip

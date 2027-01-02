"""The Python 3.15 projects page: scripts/build_python315_page.py (the page, its shape check and its share card), from
the committed snapshot data/python-3.15-projects.json and from small hand-made files. Offline."""

import copy
import html
import json
import re
from pathlib import Path

import pytest

from scripts import build_python315_page as page_mod
from scripts import share_cards
from table_checks import check_tables

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "python-3.15-projects.json"
SHA = "b" * 40
FINE = {"linux-x86_64": True, "macos-arm64": True, "win-amd64": True}


def project(repo, stars, py315=None, blockers=()):
    return {
        "repo": repo, "name": repo.split("/")[1], "stars": stars, "sha": SHA, "install": f"pip install {repo.split('/')[1]}==1.0",
        "py315": py315 or dict(FINE), "blockers": list(blockers),
    }  # fmt: skip


def blocker(package, version, fixed_in=None, has_sdist=True, targets=("linux-x86_64", "macos-arm64", "win-amd64")):
    return {"package": package, "version": version, "fixed_in": fixed_in, "has_sdist": has_sdist, "targets": list(targets)}


ALL_FAIL = {"linux-x86_64": False, "macos-arm64": False, "win-amd64": False}


def sample():
    return {
        "schema": 1, "generated": "2026-12-06", "python": "3.15", "python_released": "2026-10-09", "baselines": ["3.13", "3.14"],
        "uv": "0.13.1", "wheelgap": "0.19.0", "targets": ["linux-x86_64", "macos-arm64", "win-amd64"], "glibc": "2.39",
        "macos": "14.0", "candidates": 10, "candidates_python": 9, "candidates_other": 1,
        "projects": [
            project("big/works", 900),
            project("onnx/user-a", 800, dict(ALL_FAIL), [blocker("onnxruntime", "1.32.0", has_sdist=False)]),
            project("onnx/user-b", 700, dict(ALL_FAIL), [blocker("onnxruntime", "1.32.0", has_sdist=False)]),
            {**project("pin/pandas", 600, dict(ALL_FAIL), [blocker("pandas", "2.3.3", fixed_in="3.1.2")]),
             "install": "pip install -r requirements.txt"},  # checked from its requirements: pandas isn't its own
            project("win/only", 500, {**FINE, "win-amd64": False},
                    [blocker("windows-curses", "2.4.2", has_sdist=False, targets=["win-amd64"])]),
            project("linux/only", 400, {"linux-x86_64": False, "macos-arm64": None, "win-amd64": None},
                    [blocker("outlines-core", "0.2.14", targets=["linux-x86_64"])]),
        ],
        "not_counted": [{"repo": "a/list", "stars": 1000, "why": "not_software"},
                        {"repo": "old/pins", "stars": 50, "why": "not_wheels_before"}],
    }  # fmt: skip

def test_outcome_helpers_support_free_threaded_python():
    data = sample()
    data["python"] = "3.14t"

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    assert [p["repo"] for p in page_mod.blocked(data)] == [
        "onnx/user-a",
        "onnx/user-b",
        "pin/pandas",
        "win/only",
        "linux/only",
    ]

    assert page_mod.numbers(data) == {
        "projects": 6,
        "blocked": 5,
        "everywhere": 3,
        "bump": 1,
        "fails": 3,
    }

def test_free_threaded_snapshot_validation_uses_its_own_result_field():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    assert page_mod.check(data) == []

    del data["projects"][0]["py314t"]

    assert any(
        "projects[0].py314t" in problem
        for problem in page_mod.check(data)
    )

def test_free_threaded_page_renders_its_own_statuses():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data ["projects"]:
        project["py314t"] = project.pop("py315")

    out = page_mod.page(data)

    blocked = out.split('id="caption-blocked"')[1].split("</table>")[0]
    row = blocked.split(">win/only<")[1].split("</tr>")[0]

    assert row.count("✓ wheels") == 2
    assert row.count("✗ fails") == 1

    working = out.split('id="caption-working"')[1].split("</table>")[0]

    assert "big/works" in working
    assert "pin/pandas" not in working

def test_free_threaded_build_has_separate_url_and_preserves_python315(tmp_path):
    regular = sample()
    free_threaded = sample()
    free_threaded["python"] = "3.14t"
    free_threaded["baselines"] = ["3.14"]

    for project in free_threaded["projects"]:
        project["py314t"] = project.pop("py315")

    regular_path = tmp_path / "regular.json"
    threaded_path = tmp_path / "threaded.json"
    regular_path.write_text(json.dumps(regular), encoding="utf-8")
    threaded_path.write_text(json.dumps(free_threaded), encoding="utf-8")

    site = tmp_path / "site"
    regular_page = page_mod.build(regular_path, site)
    threaded_page = page_mod.build(threaded_path, site)

    assert regular_page == site / "python-3.15" / "index.html"
    assert threaded_page == site / "python-3.14t" / "index.html"
    assert regular_page.is_file()
    assert threaded_page.is_file()

    threaded_url = f"{page_mod.BASE}python-3.14t/"
    assert f'<link rel="canonical" href="{threaded_url}">' in threaded_page.read_text(encoding="utf-8")
    assert page_mod.card(free_threaded)["page"] == "python-3.14t"

    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert sitemap.count(f"<loc>{page_mod.URL}</loc>") == 1
    assert sitemap.count(f"<loc>{threaded_url}</loc>") == 1

def test_free_threaded_page_uses_correct_version_in_headings():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    out = page_mod.page(data)

    assert "<title>Popular Python projects on Python 3.14t</title>" in out
    assert "Projects that can&#x27;t install from wheels on Python 3.14t" in out
    assert "Has a Python 3.14t wheel?" in out
    assert "Waiting on onnxruntime: no Python 3.14t wheel yet" in out

    assert "<title>Popular Python projects on Python 3.15</title>" not in out

def test_free_threaded_lede_explains_the_314_comparison():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    summary = page_mod.lede(data)

    assert "6 install from prebuilt wheels on regular Python 3.14" in summary
    assert "free-threaded Python 3.14t" in summary
    assert "5 cannot install from wheels alone" in summary
    assert "3 of these projects" in summary
    assert "1 of the 5 blocked projects" in summary

    assert "3.15" not in summary
    assert "weeks after" not in summary.lower()

def test_free_threaded_card_compares_against_regular_python():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    preview = page_mod.card(data)

    assert preview["page"] == "python-3.14t"
    assert preview["eyebrow"] == "Free-threaded Python 3.14t"
    assert preview["headline"] == (
        "5 of 6 popular Python projects still can't install from wheels"
    )
    assert preview["lines"] == [
        "Compared with regular Python 3.14",
        "1 just need newer pins · onnxruntime alone blocks 2",
    ]
    assert "weeks after" not in preview["alt"]

def test_free_threaded_project_checker_uses_314t():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    out = page_mod.page(data)
    checker = out.split('<aside class="check-box"')[1].split("</aside>")[0]

    assert "check/?py=3.14t" in checker
    assert "uvx wheelgap requirements.txt -p 3.14t" in checker
    assert "3.15" not in checker

def test_free_threaded_page_labels_and_source_reference():
    data = sample()
    data["python"] = "3.14t"
    data["baselines"] = ["3.14"]

    for project in data["projects"]:
        project["py314t"] = project.pop("py315")

    data["projects"][1]["blockers"][0]["requires_python"] = "<3.14"
    data["projects"][3]["with_gap_wheels"] = ["linux-x86_64"]

    out = page_mod.page(data)

    assert "pip won't install it on 3.14t" in out
    assert "Projects that install from wheels on Python 3.14t" in out
    assert "uvx wheelgap PACKAGE --deps -p 3.14t --fix" in out
    assert "data/python-3.14t-projects.json" in out

def test_the_committed_snapshot_passes_its_check_and_has_the_published_numbers():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    assert page_mod.check(data) == []
    assert page_mod.numbers(data) == {"projects": 115, "blocked": 30, "everywhere": 27, "bump": 6, "fails": 17}
    assert page_mod.top_blocker(data) == ("onnxruntime", 6)
    assert page_mod.best_known(data) == ["Ray", "Keras", "TensorFlow", "vLLM"]
    assert len(data["projects"]) + len(data["not_counted"]) == data["candidates"]


def test_lede_and_card_say_the_same_numbers():
    data = sample()
    lede = page_mod.lede(data)
    assert lede.startswith("Of GitHub's most-starred Python projects, 6 install from prebuilt wheels on Python 3.13 or 3.14.")
    assert "Eight weeks after Python 3.15 came out, 5 of them still can't on 3.15:" in lede
    assert "for 3 of them pip can't install a package in the way at all" in lede
    assert "For 1 of the 5, every package in the way already has a release with the wheel" in lede
    card = page_mod.card(data)
    assert card["page"] == "python-3.15"
    assert card["headline"] == "5 of 6 popular Python projects still can't install from wheels"
    assert card["emphasis"] == "5 of 6"
    assert card["lines"] == ["8 weeks after Python 3.15 came out", "1 just need newer pins · onnxruntime alone blocks 2"]
    data["projects"][1]["downloads_last_month"] = 10
    data["projects"][3]["downloads_last_month"] = 99
    assert page_mod.best_known(data) == ["pandas", "user-a"]
    assert page_mod.card(data)["lines"][0] == "Including pandas and user-a"
    assert "still can't on 3.15, pandas and user-a among them: pip has to build" in page_mod.lede(data)
    data["projects"][3]["resolved"] = False  # a pin conflict stopped the search: not counted as just needing pins
    assert page_mod.numbers(data)["bump"] == 0


def test_page_shows_builds_fails_and_wheels_per_platform():
    out = page_mod.page(sample())
    assert check_tables(out) == [
        "Projects that can't install from wheels on Python 3.15",
        "Missing Python 3.15 wheels, by the projects they block",
        "Already fixed upstream, but these projects pin an older release",
        "Projects that install from wheels on Python 3.15",
    ]
    blocked = out.split('id="caption-blocked"')[1].split("</table>")[0]
    row = blocked.split(">pin/pandas<")[1].split("</tr>")[0]
    assert row.count("✗ builds") == 3 and "pandas 3.1.2 has the wheel" in row
    row = blocked.split(">onnx/user-a<")[1].split("</tr>")[0]
    assert row.count("✗ fails") == 3 and "no source release" in row and "Waiting on onnxruntime: no Python 3.15 wheel yet" in row
    row = blocked.split(">win/only<")[1].split("</tr>")[0]
    assert row.count("✓ wheels") == 2 and row.count("✗ fails") == 1
    row = blocked.split(">linux/only<")[1].split("</tr>")[0]
    assert row.count("✗ builds") == 1 and row.count(">–<") == 2  # not counted where it never had wheels
    assert "big/works" not in blocked
    working = out.split('id="caption-working"')[1].split("</table>")[0]
    assert "big/works" in working and "pin/pandas" not in working
    assert "From 3.1.2: pins keep these projects on older releases" in out and "No: waiting on its maintainers" in out
    assert "?py=3.15" in out  # the box that checks your own repo on 3.15
    assert "a list, book, course or data" in out and "a/list" in out  # the folded list of what isn't counted


def test_page_escapes_everything_from_the_data():
    data = sample()
    data["projects"][3]["install"] = "<script>alert(1)</script>"
    data["projects"][3]["blockers"][0]["note"] = '<img src=x onerror="x">'
    assert page_mod.check(data) == []
    out = page_mod.page(data)
    assert "<script>alert" not in out and "<img src=x" not in out
    assert "&lt;img src=x onerror=&quot;x&quot;&gt;" in out


@pytest.mark.parametrize(
    "change, problem",
    [
        (lambda d: d["projects"][0].update(repo="no-slash"), "projects[0].repo isn't OWNER/NAME"),
        (lambda d: d["projects"][0].update(repo='a/"x'), "projects[0].repo isn't OWNER/NAME"),
        (lambda d: d["projects"][0].update(sha="nope"), "projects[0].sha isn't a commit"),
        (lambda d: d["projects"][0]["py315"].update({"linux-x86_64": False}), "projects[0] must have blockers if and only if a target fails"),
        (lambda d: d["projects"][1].update(blockers=[]), "projects[1] must have blockers if and only if a target fails"),
        (lambda d: d["projects"][0].update(py315={"linux-x86_64": None, "macos-arm64": None, "win-amd64": None}),
         "with at least one counted"),
        (lambda d: d["projects"][4]["blockers"][0].update(targets=["linux-x86_64"]), "targets isn't a list of the targets that fail"),
        (lambda d: d["projects"][3]["blockers"][0].update(package="bad name"), "package isn't a package name"),
        (lambda d: d["projects"][3]["blockers"][0].update(fixed_in="<b>"), "fixed_in isn't a version or null"),
        (lambda d: d.update(targets=["linux-x86_64"]), "targets isn't"),
        (lambda d: d["not_counted"].append({"repo": "x/y", "stars": 1, "why": "because"}), "not_counted[2]"),
        (lambda d: d["projects"].append(copy.deepcopy(d["projects"][0])), "a project is listed twice"),
    ],
)  # fmt: skip
def test_check_refuses_other_shapes(change, problem):
    data = sample()
    change(data)
    assert any(problem in p for p in page_mod.check(data)), page_mod.check(data)


def test_build_writes_the_page_and_the_sitemap_and_names_its_card_only_once_installed(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    site = tmp_path / "site"
    written = page_mod.build(path, site)
    assert written == site / "python-3.15" / "index.html"
    out = written.read_text(encoding="utf-8")
    assert f"{page_mod.BASE}og.png" in out  # the site's own image until a card is installed
    assert (site / "sitemap.xml").read_text(encoding="utf-8").count(f"<loc>{page_mod.URL}</loc>") == 1
    (site / "python-3.15" / "og.png").write_bytes(b"png")
    out = page_mod.build(path, site).read_text(encoding="utf-8")
    assert f"{page_mod.URL}og.png" in out
    assert (site / "sitemap.xml").read_text(encoding="utf-8").count(f"<loc>{page_mod.URL}</loc>") == 1


def test_a_bad_file_stops_the_build(tmp_path):
    path = tmp_path / "data.json"
    data = sample()
    data["projects"][0]["sha"] = "x"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit, match="sha isn't a commit"):
        page_mod.build(path, tmp_path / "site")


def test_share_cards_makes_its_card_only_when_given_the_file(tmp_path):
    fixed = [ROOT / "data" / n for n in ("upstream-fixes.json", "upstream-fixes-freethreaded.json", "builds.json",
                                          "upstream-proofs.json", "timeline.json")]  # fmt: skip
    assert "python-3.15" not in share_cards.cards(*fixed)
    found = share_cards.cards(*fixed, DATA)
    assert found["python-3.15"] == page_mod.card(page_mod.load(DATA))
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert isinstance(share_cards.cards(*fixed, bad)["python-3.15"], str)  # that page only, with the reason


def test_the_workflow_draws_its_card_and_builds_it_after_the_cards_are_installed():
    scan = (ROOT / ".github/workflows/scan.yml").read_text(encoding="utf-8")
    cards = scan.split("\n  cards:\n")[1].split("\n  publish:\n")[0]
    files = "data/timeline.json \\\n            data/python-3.15-projects.json data/coverage.json data/python-3.14t-projects.json \\"
    assert files in cards
    step = scan.split("\n  publish:\n")[1].split("- name: Assemble the site")[1]
    install = step.index("scripts/share_cards.py install")
    assert files in step[install:]  # the same files as the draw, so the cards it recomputes are the ones drawn
    assert install < step.index("python3 scripts/build_python315_page.py data/python-3.15-projects.json _site data/coverage.json")


    assert (
        step.index("scripts/build_python315_page.py data/python-3.14t-projects.json")
        < step.index("scripts/build_free_threaded.py")
    )

def test_a_long_blocker_list_shows_the_failing_ones_first_and_says_how_many_more():
    data = sample()
    many = [blocker(f"pkg{i}", "1.0", fixed_in="2.0") for i in range(6)] + [blocker("nosrc", "1.0", has_sdist=False)]
    data["projects"][3]["blockers"] = many
    assert page_mod.check(data) == []
    out = page_mod.page(data)
    row = out.split('id="caption-blocked"')[1].split(">pin/pandas<")[1].split("</tr>")[0]
    assert row.index("nosrc") < row.index("pkg0") and "and 3 more" in row and "pkg5" not in row


def test_check_wants_a_blocker_named_for_every_failing_target():
    data = sample()
    data["projects"][3]["blockers"][0]["targets"] = ["linux-x86_64"]
    assert any("no blocker named for macos-arm64, win-amd64" in p for p in page_mod.check(data))


def test_no_blocked_project_still_builds():
    data = sample()
    data["projects"] = [data["projects"][0]]
    assert page_mod.top_blocker(data) == ("", 0)


def test_projects_that_install_with_gap_wheels_say_so():
    data = sample()
    data["projects"][3]["with_gap_wheels"] = ["linux-x86_64", "win-amd64"]
    assert page_mod.check(data) == []
    out = page_mod.page(data)
    assert "<strong>pandas</strong> on Linux x86_64 and Windows x86_64." in out
    row = out.split('id="caption-blocked"')[1].split(">pin/pandas<")[1].split("</tr>")[0]
    assert "Installs today on Linux x86_64 and Windows x86_64" in row
    data["projects"][4]["with_gap_wheels"] = ["linux-x86_64"]  # it doesn't fail there
    assert any("with_gap_wheels" in p for p in page_mod.check(data))


def test_the_committed_snapshot_names_the_projects_gap_wheels_fix():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    assert [p["name"] for p in page_mod.with_gap_wheels(data)] == ["Docling", "EasyOCR"]


def test_a_requires_python_that_leaves_315_out_shows_as_a_failed_install():
    data = sample()
    data["projects"][0]["py315"] = {"linux-x86_64": False, "macos-arm64": False, "win-amd64": False}
    data["projects"][0]["blockers"] = [
        {"package": "works", "version": "1.0", "fixed_in": None, "has_sdist": None, "requires_python": "!=3.15,>=3.11",
         "targets": ["linux-x86_64", "macos-arm64", "win-amd64"]}
    ]  # fmt: skip
    assert page_mod.check(data) == []
    row = page_mod.page(data).split('id="caption-blocked"')[1].split(">big/works<")[1].split("</tr>")[0]
    assert row.count("✗ fails") == 3 and "Requires-Python !=3.15,&gt;=3.11" in row and "Waiting on works to allow Python 3.15" in row
    assert page_mod.numbers(data)["fails"] == 4


# --- Each project's own page and card (python-3.15/p/OWNER/NAME/, #321) ---

FIXED = [ROOT / "data" / n for n in ("upstream-fixes.json", "upstream-fixes-freethreaded.json", "builds.json",
                                     "upstream-proofs.json", "timeline.json")]  # fmt: skip


def by_repo(data, repo):
    return next(p for p in data["projects"] if p["repo"] == repo)


def tags(text):
    """The page's <meta> tags by property or name, and its canonical link."""
    out = dict(re.findall(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"', text.split("</head>")[0]))
    out["canonical"] = re.search(r'<link rel="canonical" href="([^"]+)"', text).group(1)
    return {k: html.unescape(v) for k, v in out.items()}


def test_a_blocked_project_whose_blocker_has_a_newer_release_with_the_wheel():
    data = sample()
    p = by_repo(data, "pin/pandas")
    card = page_mod.project_card(data, p)
    assert card["page"] == "python-3.15/p/pin/pandas"
    assert card["address"] == "wheelgap.github.io/tracker/python-3.15/p/pin/pandas/"
    assert (card["eyebrow"], card["colour"], card["emphasis"]) == ("Python 3.15", "freethreaded", "pandas")
    assert card["headline"] == "pandas can't install from wheels on Python 3.15"
    assert card["lines"] == ["Blocked by pandas", "It has a Python 3.15 wheel in a newer release"]
    assert page_mod.project_lines(data, p)[-1] == "pip has to build it from source"  # on the page, not the card
    assert page_mod.post_text(data, p) == (
        "pandas can't install from wheels on Python 3.15 yet: blocked by a pin on pandas (a newer release has a Python "
        "3.15 wheel)."
    )
    out = page_mod.project_page(data, p)
    platforms = out.split('id="caption-platforms"')[1].split("</table>")[0]
    assert platforms.count("✗ builds") == 3 and platforms.count("✓ wheels") == 3  # 3.15, and 3.13 or 3.14
    blockers = out.split('id="caption-blockers"')[1].split("</table>")[0]
    assert "<code>pandas</code> 2.3.3" in blockers and "pandas 3.1.2 has the wheel" in blockers
    assert "version pins keep it out" in out
    data["projects"][3]["resolved"] = False  # a pin conflict stopped the search: no "just pins" claim anywhere
    assert "pin" not in page_mod.post_text(data, p) and "version pins keep it out" not in page_mod.project_page(data, p)


def test_a_blocker_with_no_source_release_fails_outright():
    data = sample()
    p = by_repo(data, "onnx/user-a")
    card = page_mod.project_card(data, p)
    assert card["lines"] == ["Blocked by onnxruntime", "It has no Python 3.15 wheel yet"]
    assert page_mod.project_lines(data, p) == [
        "Blocked by onnxruntime", "It has no Python 3.15 wheel yet", "It has no source release for pip to build, so the install fails"
    ]
    assert page_mod.post_text(data, p) == "user-a can't install from wheels on Python 3.15 yet: blocked by onnxruntime."
    out = page_mod.project_page(data, p)
    assert out.split('id="caption-platforms"')[1].split("</table>")[0].count("✗ fails") == 3
    blockers = out.split('id="caption-blockers"')[1].split("</table>")[0]
    assert "(no source release)" in blockers and "Waiting on onnxruntime: no Python 3.15 wheel yet" in blockers


def test_a_requires_python_that_leaves_315_out_on_the_project_page():
    data = sample()
    data["projects"][0]["py315"] = dict(ALL_FAIL)
    data["projects"][0]["blockers"] = [
        {"package": "works", "version": "1.0", "fixed_in": None, "has_sdist": None, "requires_python": "!=3.15,>=3.11",
         "targets": ["linux-x86_64", "macos-arm64", "win-amd64"]}
    ]  # fmt: skip
    assert page_mod.check(data) == []
    p = data["projects"][0]
    assert page_mod.project_lines(data, p) == [
        "Blocked by works", "It doesn't allow Python 3.15 yet", "Its Requires-Python leaves Python 3.15 out, so pip won't install it"
    ]
    assert page_mod.project_card(data, p)["lines"] == ["Blocked by works", "It doesn't allow Python 3.15 yet"]  # as its way out
    out = page_mod.project_page(data, p)
    assert out.split('id="caption-platforms"')[1].split("</table>")[0].count("✗ fails") == 3
    assert "Requires-Python !=3.15,&gt;=3.11" in out and "Waiting on works to allow Python 3.15" in out


def test_a_project_that_installs_from_wheels():
    data = sample()
    p = by_repo(data, "big/works")
    card = page_mod.project_card(data, p)
    assert card["headline"] == "works installs from wheels on Python 3.15"
    assert card["lines"] == ["Every dependency has a wheel on Linux, macOS and Windows"]
    assert (card["colour"], card["emphasis"]) == ("linux_aarch64", "works")
    assert page_mod.post_text(data, p) == "works installs from wheels on Linux, macOS and Windows with Python 3.15."
    out = page_mod.project_page(data, p)
    assert 'id="caption-blockers"' not in out and "✗" not in out.split('id="caption-platforms"')[1].split("</table>")[0]
    assert check_tables(out) == ["big/works by platform"]
    # Counted on two platforms only: it says where, and why the third isn't counted. The page's headline names them;
    # the card's would run to a third line, so its first line does instead.
    data["projects"][0]["py315"]["win-amd64"] = None
    assert page_mod.project_headline(data, p) == "works installs from wheels on Linux and macOS with Python 3.15"
    card = page_mod.project_card(data, p)
    assert card["headline"] == "works installs from wheels on Python 3.15"
    assert card["lines"] == [
        "Every dependency has a wheel on Linux and macOS",
        "Windows not counted: no wheels-only install on 3.13 or 3.14 either",
    ]
    assert page_mod.project_lines(data, p) == [
        "Every dependency has a wheel on Linux and macOS",
        "Not counted on Windows: no wheels-only install there on Python 3.13 or 3.14 either",
    ]
    assert page_mod.post_text(data, p) == "works installs from wheels on Linux and macOS with Python 3.15."
    data["projects"][0]["name"] = "w"  # short enough for two lines with its one platform: kept
    data["projects"][0]["py315"]["macos-arm64"] = None
    assert page_mod.project_card(data, p)["headline"] == "w installs from wheels on Linux with Python 3.15"


def test_a_project_blocked_on_some_platforms_only_says_where():
    data = sample()
    win = by_repo(data, "win/only")
    assert page_mod.project_headline(data, win) == "only can't install from wheels on Windows with Python 3.15"
    assert "(it still does on Linux x86_64 and macOS Apple silicon)" in page_mod.project_page(data, win)
    # Not counted elsewhere (no wheels-only install there on 3.13 or 3.14 either): blocked wherever it's counted.
    linux = by_repo(data, "linux/only")
    assert page_mod.project_headline(data, linux) == "only can't install from wheels on Python 3.15"
    out = page_mod.project_page(data, linux)
    assert out.split('id="caption-platforms"')[1].split("</table>")[0].count(">–<") == 4
    assert "A dash: not counted there" in out


def test_more_than_three_blockers():
    data = sample()
    p = data["projects"][3]
    p["blockers"] = [
        blocker("nosrc", "1.0", has_sdist=False),
        blocker("waits", "1.0"),
        blocker("pinned-a", "1.0", fixed_in="2.0"),
        blocker("pinned-b", "1.0", fixed_in="2.0"),
        {**blocker("old", "1.0", fixed_in="3.0", has_sdist=None), "requires_python": "<3.15"},
    ]
    assert page_mod.check(data) == []
    assert page_mod.project_lines(data, p) == [
        "Blocked by nosrc, waits, old and 2 more",  # the card's order: can't install, no fix, then a newer release
        "3 of them install on Python 3.15 in a newer release",  # two have the wheel, one allows 3.15: said of both
        "pip would have to build 3 from source; 1 has no source release; 1 leaves Python 3.15 out of its "
        "Requires-Python, so the install fails",
    ]
    assert page_mod.post_text(data, p) == (
        "pandas can't install from wheels on Python 3.15 yet: blocked by nosrc, waits, old and 2 more."
    )
    blockers = page_mod.project_page(data, p).split('id="caption-blockers"')[1].split("</table>")[0]
    assert blockers.count("<tr>") == 6 and "more" not in blockers  # every one, unlike the row's four
    for b in p["blockers"]:  # only pins in the way: the post says so, and that the newer releases have the wheel
        b.update(fixed_in="9.0", has_sdist=True)
        b.pop("requires_python", None)
    assert page_mod.post_text(data, p) == (
        "pandas can't install from wheels on Python 3.15 yet: blocked by pins on nosrc, waits, pinned-a and 2 more "
        "(newer releases of all 5 have a Python 3.15 wheel)."
    )
    assert page_mod.project_lines(data, p)[1:] == [
        "All 5 have a Python 3.15 wheel in a newer release", "pip has to build all 5 from source"
    ]


def test_project_pages_escape_everything_from_the_data():
    data = sample()
    p = data["projects"][3]
    p["name"] = '<img src=x onerror="alert(1)">'
    p["install"] = "<script>alert(1)</script>"
    p["blockers"][0]["note"] = "<b>note</b>"
    assert page_mod.check(data) == []
    out = page_mod.project_page(data, p)
    assert "<img src=x" not in out and "<script>alert" not in out and "<b>note" not in out
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt; can&#x27;t install" in out
    share = re.search(r'<a class="share-link" href="([^"]+)">Post on X</a>', out).group(1)
    assert "<" not in share and '"' not in share and "%3Cimg%20src%3Dx" in share  # in the link, percent-encoded


@pytest.mark.parametrize("repo", ["../etc", "a/..", "./b", "a/.", "a/b/c", "a/b c", "a\\b/c", "a/b?x", ""])
def test_the_repo_pattern_refuses_names_that_arent_a_safe_folder(repo):
    data = sample()
    data["projects"][0]["repo"] = repo
    assert "projects[0].repo isn't OWNER/NAME" in page_mod.check(data)
    assert not page_mod.safe_repo(repo)


def test_a_project_listed_twice_in_another_case_is_refused():
    data = sample()
    data["projects"].append({**copy.deepcopy(data["projects"][0]), "repo": "BIG/Works"})
    assert "a project is listed twice" in page_mod.check(data)


def test_the_main_tables_link_each_projects_page():
    out = page_mod.page(sample())
    blocked = out.split('id="caption-blocked"')[1].split("</table>")[0]
    assert '<a href="p/pin/pandas/">pin/pandas</a>' in blocked
    assert f'href="https://github.com/pin/pandas/tree/{SHA}"' in blocked  # the commit checked, still linked
    packages = out.split('id="caption-packages"')[1].split("</table>")[0]
    assert '<a href="p/onnx/user-a/">onnx/user-a</a>, <a href="p/onnx/user-b/">onnx/user-b</a>' in packages
    working = out.split('id="caption-working"')[1].split("</table>")[0]
    assert '<a href="p/big/works/">big/works</a>' in working
    assert len(set(re.findall(r'href="p/([^"]+)/"', out))) == len(sample()["projects"])


def test_the_project_page_links_the_checker_for_it_and_the_full_page():
    data = sample()
    out = page_mod.project_page(data, by_repo(data, "pin/pandas"))
    box = re.search(r'<aside class="check-box" aria-label="Check this project">(.*?)</aside>', out).group(1)
    assert '<a href="../../../../check/?repo=pin/pandas&amp;py=3.15">' in box
    assert '<a href="../../../../check/?py=3.15">Check your own repo</a>' in box
    # The checker reads repo= and py= (check-logic.mjs fromQuery()), and knows 3.15.
    logic = (ROOT / "site/check/check-logic.mjs").read_text(encoding="utf-8")
    assert 'const repoText = q.get("repo");' in logic and 'list("py",' in logic
    assert "3.15" in json.loads(re.search(r"^export const PYTHONS = (\[.*?\]);", logic, re.M).group(1))
    assert '<a href="../../../">All 6 projects on Python 3.15</a>' in out
    assert '<p class="meta"><a href="../../../">Popular Python projects on Python 3.15</a></p>' in out
    assert '<a href="../../../#method">' in out
    x = re.search(r'<a class="share-link" href="([^"]+)">Post on X</a>', out).group(1)
    assert x.startswith("https://x.com/intent/post?text=pandas%20can%27t%20install") and x.endswith(
        "&amp;url=https%3A%2F%2Fwheelgap.github.io%2Ftracker%2Fpython-3.15%2Fp%2Fpin%2Fpandas%2F"
    )
    bsky = re.search(r'<a class="share-link" href="([^"]+)">Post on Bluesky</a>', out).group(1)
    assert bsky.startswith("https://bsky.app/intent/compose?text=pandas%20can%27t")
    assert bsky.endswith("%20https%3A%2F%2Fwheelgap.github.io%2Ftracker%2Fpython-3.15%2Fp%2Fpin%2Fpandas%2F")
    assert "<script" not in out  # the site's CSP allows none: the share links are plain links


def test_build_writes_every_project_page_with_its_tags_and_sitemap_entry(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    site = tmp_path / "site"
    page_mod.build(path, site)
    page_mod.build(path, site)  # twice: each entry still once
    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    for p in sample()["projects"]:
        url = f"{page_mod.URL}p/{p['repo']}/"
        assert sitemap.count(f"<loc>{url}</loc>") == 1
        out = (site / "python-3.15" / "p" / p["repo"] / "index.html").read_text(encoding="utf-8")
        found, card = tags(out), page_mod.project_card(sample(), p)
        assert found["canonical"] == found["og:url"] == url
        assert found["og:title"] == card["headline"] and f"<title>{html.escape(card['headline'])}</title>" in out
        assert found["og:description"] == found["description"]
        assert found["og:image"] == f"{page_mod.BASE}og.png"  # no card installed: the site's own
        assert found["twitter:card"] == "summary_large_image" and "twitter:image" not in found
        assert f'content="{html.escape(page_mod.build_pages.CSP, quote=True)}"' in out
    assert sitemap.count(f"<loc>{page_mod.WANTED_URL}</loc>") == 1
    rows = page_mod.wanted_packages(sample())
    for row in rows:  # and each ranked package's own page, once
        assert sitemap.count(f"<loc>{page_mod.WANTED_URL}{row['key']}/</loc>") == 1
        assert (site / "python-3.15" / "most-wanted" / row["key"] / "index.html").is_file()
    assert sitemap.count("<loc>") == 3 + len(sample()["projects"]) + len(rows)  # the site, both index pages, each project and each ranked package


def test_share_cards_makes_a_card_for_each_project_from_the_same_data(tmp_path):
    data = page_mod.load(DATA)
    found = share_cards.cards(*FIXED, DATA)
    projects = {k: v for k, v in found.items() if k.startswith("python-3.15/p/")}
    assert len(projects) == len(data["projects"]) - len(page_mod.NO_CARD) == 114
    assert found["python-3.15/p/ray-project/ray"] == page_mod.project_card(data, by_repo(data, "ray-project/ray"))
    ray = found["python-3.15/p/ray-project/ray"]
    assert ray["headline"] == "Ray can't install from wheels on Python 3.15" and ray["emphasis"] == "Ray"
    assert ray["lines"] == ["Blocked by ray", "It has no Python 3.15 wheel yet"]
    ready = found["python-3.15/p/pydantic/pydantic"]
    assert ready["headline"] == "pydantic installs from wheels on Python 3.15" and ready["colour"] == "linux_aarch64"
    # One that only needs newer pins says so in its post, and nowhere claims more blockers than the data has.
    timesfm = by_repo(data, "google-research/timesfm")
    assert page_mod.post_text(data, timesfm).endswith(
        "blocked by pins on numpy and PyYAML (newer releases of both have a Python 3.15 wheel)."
    )
    for p in data["projects"]:
        if p["repo"] in page_mod.NO_CARD:
            continue
        card = found[f"python-3.15/p/{p['repo']}"]
        assert card == json.loads(json.dumps(card))
        assert ("pins on" in page_mod.post_text(data, p) or "a pin on" in page_mod.post_text(data, p)) == (
            bool(p["blockers"]) and page_mod.pins_only(p)
        )
        assert len(card["lines"]) <= 2
        assert " on Python 3.15 on " not in card["headline"] + page_mod.post_text(data, p)  # never a doubled "on"
        if p["blockers"]:  # the first names in the card's order, and the rest counted: never more than there are
            named = re.sub(r"^(Checked as \S+: blocked|Blocked) by ", "", card["lines"][0])
            more = re.search(r" and (\d+) more$", named)
            names = re.split(r", | and ", named.removesuffix(more.group(0)) if more else named)
            assert names == [b["package"] for b in page_mod.card_order(p)][: len(names)]
            assert len(names) + (int(more.group(1)) if more else 0) == len(p["blockers"])
            assert named in page_mod.post_text(data, p)
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert [k for k in share_cards.cards(*FIXED, bad) if k.startswith("python-3.15")] == ["python-3.15"]


def test_install_puts_each_projects_card_beside_its_page(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    drawn, site = tmp_path / "cards", tmp_path / "site"
    found = {k: v for k, v in share_cards.cards(*FIXED, path).items() if k.startswith("python-3.15")}
    png = (ROOT / "site" / "og.png").read_bytes()
    assert share_cards.png_size(png) == (1280, 640)
    for page, card in found.items():
        (drawn / page).mkdir(parents=True)
        (drawn / page / "og.png").write_bytes(png)
        (drawn / page / "card.json").write_text(json.dumps(card), encoding="utf-8")
    assert share_cards.install(drawn, site, found) == list(found)
    page_mod.build(path, site)
    for p in sample()["projects"]:
        folder = site / "python-3.15" / "p" / p["repo"]
        assert (folder / "og.png").read_bytes() == png
        found_tags, card = tags((folder / "index.html").read_text(encoding="utf-8")), found[f"python-3.15/p/{p['repo']}"]
        assert found_tags["og:image"] == found_tags["twitter:image"] == f"{page_mod.URL}p/{p['repo']}/og.png" == card["image"]
        assert found_tags["og:image:alt"] == found_tags["twitter:image:alt"] == card["alt"]


def test_install_never_writes_outside_the_site(tmp_path, capsys):
    card = page_mod.project_card(sample(), sample()["projects"][0])
    for page in ("python-3.15/p/../../../x", "/abs", "a//b"):
        assert share_cards.install(tmp_path / "cards", tmp_path / "site", {page: card}) == []
    assert capsys.readouterr().out.count("isn't a page's folder") == 3


def test_the_cards_first_line_names_as_many_as_fit_and_never_wraps():
    data = sample()
    p = data["projects"][3]
    p["blockers"] = [blocker(f"pkg-{i}", "1.0") for i in range(5)]
    assert page_mod.card_blocked_by(p) == "Blocked by pkg-0, pkg-1, pkg-2 and 2 more"  # three at most
    p["blockers"] = [blocker(f"package-name-{i}", "1.0") for i in range(5)]  # three don't fit on one line
    line = page_mod.card_blocked_by(p)
    assert line == "Blocked by package-name-0, package-name-1 and 3 more"
    assert page_mod.card_text.fits(line, "regular", 32, 1120)
    p["blockers"] = [blocker("x" * 60 + str(i), "1.0") for i in range(4)]  # not even one name and the rest fit
    assert page_mod.card_blocked_by(p) == "Blocked by 4 packages"
    assert page_mod.post_text(data, p).endswith("yet: blocked by 4 packages.")
    p["blockers"] = [blocker("x" * 100, "1.0")]  # a single one is named anyway (the drawing cuts it short)
    assert page_mod.card_blocked_by(p) == f"Blocked by {'x' * 100}"


COVERAGE = ROOT / "data" / "coverage.json"


def test_short_lists_name_what_cant_install_first_then_no_fix_then_by_downloads():
    data = sample()
    p = data["projects"][3]
    p["blockers"] = [
        blocker("nosrc", "1.0", has_sdist=False),  # can't install, no fix
        {**blocker("old", "1.0", has_sdist=None), "requires_python": "<3.15"},  # can't install, no allowing release
        blocker("torchish", "1.0", fixed_in="2.0", has_sdist=False),  # no sdist, but a newer release has the wheel
        blocker("Rare_Pkg", "1.0"),  # no fix: pip builds it
        blocker("tied.b", "1.0", fixed_in="2.0"),
        blocker("tied-a", "1.0", fixed_in="2.0"),
        blocker("unranked", "1.0", fixed_in="2.0"),
    ]
    assert page_mod.check(data) == []
    # Canonical names, as load_ranks() keys them; the fixed ones are the most downloaded, and still come last.
    ranks = {"rare-pkg": 4000, "tied-b": 7, "tied-a": 7, "torchish": 1, "nosrc": 300, "old": 200}
    assert [b["package"] for b in page_mod.card_order(p, ranks)] == [
        "old", "nosrc", "Rare_Pkg", "torchish", "tied.b", "tied-a", "unranked"
    ]
    assert page_mod.card_blocked_by(p, ranks) == "Blocked by old, nosrc, Rare_Pkg and 4 more"
    assert page_mod.post_text(data, p, ranks).endswith("blocked by old, nosrc, Rare_Pkg and 4 more.")
    out = page_mod.project_page(data, p, None, ranks)
    assert "Blocked by old, nosrc, Rare_Pkg and 4 more." in out  # the lede: the same order
    assert "old%2C%20nosrc%2C%20Rare_Pkg" in out  # and the share links
    # Without ranks: the same groups, in the row's order within each.
    assert [b["package"] for b in page_mod.card_order(p)] == [
        "nosrc", "old", "Rare_Pkg", "torchish", "tied.b", "tied-a", "unranked"
    ]
    # The project's own package leads its group: "pandas" here.
    p["blockers"].append(blocker("pandas", "1.0", has_sdist=False))
    assert page_mod.card_order(p, ranks)[0]["package"] == "pandas"
    # The page's table keeps the row's order (_order()).
    blockers = page_mod.project_page(data, p, None, ranks).split('id="caption-blockers"')[1].split("</table>")[0]
    assert [blockers.index(f"<code>{b['package']}</code>") for b in page_mod._order(p)] == sorted(
        blockers.index(f"<code>{b['package']}</code>") for b in p["blockers"]
    )


def test_ranks_come_from_coverage_by_canonical_name(tmp_path):
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps({"packages": [{"rank": 2, "name": "PyYAML"}, {"rank": 5, "name": "pydantic_core"},
                                             {"rank": "x", "name": "bad"}, {"name": "norank"}]}), encoding="utf-8")  # fmt: skip
    assert page_mod.load_ranks(path) == {"pyyaml": 2, "pydantic-core": 5}
    p = project("a/b", 1, dict(ALL_FAIL), [blocker("other", "1"), blocker("pydantic-core", "1"), blocker("pyyaml", "1")])
    assert page_mod.card_blocked_by(p, page_mod.load_ranks(path)) == "Blocked by pyyaml, pydantic-core and other"


@pytest.mark.parametrize("content", [None, "not json", "[]", '{"packages": 3}', '{"packages": ["x"]}'])
def test_missing_or_unreadable_coverage_falls_back_to_the_rows_order(tmp_path, capsys, content):
    path = tmp_path / "coverage.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert page_mod.load_ranks(path) == {}
    assert "::warning::build_python315_page: no download ranks from" in capsys.readouterr().out
    data_path = tmp_path / "data.json"
    data_path.write_text(json.dumps(sample()), encoding="utf-8")
    page_mod.build(data_path, tmp_path / "site", path)  # still builds every page
    assert (tmp_path / "site" / "python-3.15" / "p" / "pin" / "pandas" / "index.html").is_file()
    found = share_cards.cards(*FIXED, data_path, path)
    assert found["python-3.15/p/pin/pandas"] == page_mod.project_card(sample(), sample()["projects"][3])


@pytest.mark.parametrize(
    "repo, line, post",
    [
        # vllm's own Requires-Python and the packages with no source release and no fix, before numba, torch and
        # torchvision, which have the wheel in a newer release.
        ("vllm-project/vllm", "Blocked by vllm, nvidia-cutlass-dsl-libs-cu12 and 15 more",
         "vLLM can't install from wheels on Python 3.15 yet: blocked by vllm, nvidia-cutlass-dsl-libs-cu12 and 15 more."),
        ("crewAIInc/crewAI", "Blocked by crewai, google-re2, pydantic_core and 2 more",
         "crewAI can't install from wheels on Python 3.15 yet: blocked by crewai, google-re2, pydantic_core and 2 more."),
        ("facefusion/facefusion", "Blocked by onnxruntime, pydantic_core, pandas and 1 more",
         "facefusion can't install from wheels on Python 3.15 yet: blocked by onnxruntime, pydantic_core, pandas and 1 more."),
        ("harry0703/MoneyPrinterTurbo", "Checked as mpt: blocked by onnxruntime, fastuuid and 2 more",
         "MoneyPrinterTurbo can't install from wheels on Python 3.15 yet (checked as mpt): blocked by onnxruntime, "
         "fastuuid and 2 more."),
        ("microsoft/graphrag", "Blocked by graphrag, onnxruntime, fastuuid and 1 more",
         "GraphRAG can't install from wheels on Python 3.15 yet: blocked by graphrag, onnxruntime, fastuuid and 1 more."),
    ],
)  # fmt: skip
def test_the_committed_datas_cards_name_the_real_blockers_first(repo, line, post):
    data, ranks = page_mod.load(DATA), page_mod.load_ranks(COVERAGE)
    p = by_repo(data, repo)
    assert page_mod.card_blocked_by(p, ranks) == line
    assert page_mod.post_text(data, p, ranks) == post
    found = share_cards.cards(*FIXED, DATA, COVERAGE)
    assert found[f"python-3.15/p/{repo}"]["lines"][0] == line
    assert found[f"python-3.15/p/{repo}"] == page_mod.project_card(data, p, ranks)
    named = line.split(" by ", 1)[1].removesuffix(".")
    assert f"Blocked by {named.split(' and ')[0]}" in page_mod._project_lede(data, p, ranks)  # the lede: same order


def test_a_requires_python_fix_is_about_allowing_315_not_about_wheels():
    data, ranks = page_mod.load(DATA), page_mod.load_ranks(COVERAGE)
    vnpy = by_repo(data, "vnpy/vnpy")  # pyside6 and co.: only Requires-Python changed in the newer releases
    assert page_mod.project_card(data, vnpy, ranks)["lines"][1] == "All 4 allow Python 3.15 in a newer release"
    assert page_mod.post_text(data, vnpy, ranks).endswith("(newer releases of all 4 allow Python 3.15).")
    assert "allow Python 3.15" in page_mod._project_lede(data, vnpy, ranks) and "wheel in a newer" not in page_mod._project_lede(data, vnpy, ranks)
    sample_data = sample()
    p = sample_data["projects"][3]
    p["blockers"] = [{**blocker("old", "1.0", fixed_in="2.0", has_sdist=None), "requires_python": "<3.15"}]
    assert page_mod.fix_line(sample_data, p) == "It allows Python 3.15 in a newer release"
    assert page_mod.post_text(sample_data, p).endswith("blocked by a pin on old (a newer release allows Python 3.15).")


def test_a_project_whose_search_stopped_at_a_version_conflict_says_so():
    data, ranks = page_mod.load(DATA), page_mod.load_ranks(COVERAGE)
    gpt = by_repo(data, "Pythagora-io/gpt-pilot")
    assert gpt["resolved"] is False and all(b["fixed_in"] for b in gpt["blockers"])
    card = page_mod.project_card(data, gpt, ranks)
    assert card["lines"][1] == "Even with newer releases, a version conflict remains" and len(card["lines"]) == 2
    assert "pin" not in page_mod.post_text(data, gpt, ranks)
    out = page_mod.project_page(data, gpt, None, ranks)
    assert "<p>The packages uv found no wheel for" in out and "Every package uv found" not in out
    assert "so there may be more" in out and "version pins keep it out" not in out
    ok = page_mod.project_page(data, by_repo(data, "google-research/timesfm"), None, ranks)
    assert "<p>Every package uv found no wheel for" in ok and "there may be more" not in ok


def test_a_project_checked_under_another_name_says_which():
    data, ranks = page_mod.load(DATA), page_mod.load_ranks(COVERAGE)
    ghidra = by_repo(data, "NationalSecurityAgency/ghidra")
    assert page_mod.checked_as(ghidra) == "pyghidra"
    card = page_mod.project_card(data, ghidra, ranks)
    assert card["headline"] == "ghidra installs from wheels on Python 3.15"
    assert card["lines"] == ["Checked as pyghidra", "Every dependency has a wheel on Linux, macOS and Windows"]
    assert page_mod.post_text(data, ghidra, ranks) == (
        "ghidra installs from wheels on Linux, macOS and Windows with Python 3.15 (checked as pyghidra)."
    )
    assert page_mod.checked_as(by_repo(data, "ray-project/ray")) is None  # ray: the same name
    assert page_mod.checked_as(by_repo(data, "nicolargo/glances")) is None  # Glances: the same, canonically
    assert page_mod.checked_as(by_repo(data, "google-research/timesfm")) is None  # its requirements.txt
    assert page_mod.checked_as(by_repo(data, "hiyouga/LlamaFactory")) is None  # pip install .
    # A ready card that's also not counted somewhere keeps to two lines.
    sample_data = sample()
    p = sample_data["projects"][0]
    p["install"], p["py315"]["win-amd64"] = "pip install other-name==1.0", None
    assert page_mod.card_lines(sample_data, p) == ["Checked as other-name", "Every dependency has a wheel on Linux and macOS (Windows not counted)"]


def test_a_project_in_no_card_keeps_its_page_without_a_card_or_share_links(tmp_path):
    assert page_mod.NO_CARD == {"MetaCubeX/mihomo"}
    data = page_mod.load(DATA)
    mihomo = by_repo(data, "MetaCubeX/mihomo")
    assert mihomo["install"].startswith("pip install .")
    assert "python-3.15/p/MetaCubeX/mihomo" not in share_cards.cards(*FIXED, DATA, COVERAGE)
    site = tmp_path / "site"
    folder = site / "python-3.15" / "p" / "MetaCubeX" / "mihomo"
    folder.mkdir(parents=True)
    (folder / "og.png").write_bytes(b"png")  # even if one were there
    page_mod.build(DATA, site, COVERAGE)
    out = (folder / "index.html").read_text(encoding="utf-8")
    assert tags(out)["og:image"] == f"{page_mod.BASE}og.png" and "share-link" not in out
    assert f"<loc>{page_mod.URL}p/MetaCubeX/mihomo/</loc>" in (site / "sitemap.xml").read_text(encoding="utf-8")
    assert '<a href="p/MetaCubeX/mihomo/">' in (site / "python-3.15" / "index.html").read_text(encoding="utf-8")


def test_a_partial_result_says_on_which_platforms_with_which_python():
    data, ranks = page_mod.load(DATA), page_mod.load_ranks(COVERAGE)
    crg = by_repo(data, "tirth8205/code-review-graph")
    assert page_mod.project_headline(data, crg) == "code-review-graph can't install from wheels on macOS with Python 3.15"
    assert page_mod.post_text(data, crg, ranks).startswith(
        "code-review-graph can't install from wheels on macOS with Python 3.15 yet: blocked by a pin on watchdog"
    )
    thefuck = by_repo(data, "nvbn/thefuck")
    assert page_mod.project_headline(data, thefuck) == "thefuck installs from wheels on Linux and macOS with Python 3.15"
    for p in data["projects"]:
        assert " on Python 3.15 on " not in page_mod.project_headline(data, p) + page_mod.post_text(data, p, ranks)


def test_the_pill_legend_only_on_a_blocked_projects_page():
    data = sample()
    assert "<strong>✗ builds</strong>" not in page_mod.project_page(data, by_repo(data, "big/works"))
    assert "<strong>✗ builds</strong>" in page_mod.project_page(data, by_repo(data, "pin/pandas"))
    linux = page_mod.project_page(data, by_repo(data, "linux/only"))
    assert "A dash: not counted there" in linux


def test_a_blocked_card_with_room_says_where_gap_wheels_get_it_installing():
    data, ranks = page_mod.load(DATA), page_mod.load_ranks(COVERAGE)
    easyocr = page_mod.project_card(data, by_repo(data, "JaidedAI/EasyOCR"), ranks)
    assert easyocr["lines"][1] == "Installs today on Linux with wheelgap's gap wheels"  # with_gap_wheels: linux-x86_64
    docling = page_mod.project_card(data, by_repo(data, "docling-project/docling"), ranks)
    assert docling["lines"][1] == "1 of them has a Python 3.15 wheel in a newer release"  # no room: line 2 is taken


# data/python-3.15-upstream.json: the waiting packages' upstream issues, linked from the page (#314).
UPSTREAM_DATA = ROOT / "data" / "python-3.15-upstream.json"


def upstream_entry(upstream="owner/repo#1", url="https://github.com/owner/repo/issues/1", state="open", checked="2026-12-07"):
    return {"upstream": upstream, "url": url, "state": state, "checked": checked}


# The packages #314 asked about: each is linked or confirmed to have no upstream issue about 3.15 wheels.
ISSUE_314 = {"onnxruntime", "h5py", "ray", "tensorflow", "fastuuid", "pyclipper", "dukpy", "quadrants", "outlines-core",
             "windows-curses"}  # fmt: skip


def test_the_committed_upstream_file_passes_its_check():
    upstream = json.loads(UPSTREAM_DATA.read_text(encoding="utf-8"))
    assert page_mod.check_upstream(upstream) == []
    linked, none_found = set(upstream["packages"]), set(upstream["none_found"])
    assert not linked & none_found
    assert ISSUE_314 <= linked | none_found, f"neither linked nor confirmed: {sorted(ISSUE_314 - linked - none_found)}"
    # And nothing listed that the page no longer waits on (a release with the wheel, or a project that now installs).
    data = json.loads(DATA.read_text(encoding="utf-8"))
    waiting = {b["package"] for p in data["projects"] if False in p["py315"].values() for b in p["blockers"] if b["fixed_in"] is None}
    assert linked | none_found <= waiting, f"no longer waiting: {sorted((linked | none_found) - waiting)}"


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda e: e.update(url="https://github.com/login?return_to=/owner/repo/issues/1"), "url isn't https://github.com/"),
        (lambda e: e.update(url="https://example.com/owner/repo/issues/1"), "url isn't https://github.com/"),
        (lambda e: e.update(url="javascript:alert(1)"), "url isn't https://github.com/"),
        (lambda e: e.update(url="https://github.com/owner/repo/issues/1#x"), "url isn't https://github.com/"),
        (lambda e: e.update(url="https://github.com/owner/repo/discussions/1"), "url isn't https://github.com/"),
        (lambda e: e.update(url="https://github.com/other/repo/issues/1"), "isn't the issue or pull request upstream names"),
        (lambda e: e.update(url="https://github.com/owner/repo/pull/2"), "isn't the issue or pull request upstream names"),
        (lambda e: e.update(upstream="owner/repo"), "upstream isn't an OWNER/NAME#number"),
        (lambda e: e.update(upstream="../x#1"), "upstream isn't an OWNER/NAME#number"),
        (lambda e: e.update(upstream="<b>/x#1"), "upstream isn't an OWNER/NAME#number"),
        (lambda e: e.update(state="merged"), "state isn't open or closed"),
        (lambda e: e.update(checked="7 Dec"), "checked isn't a YYYY-MM-DD date"),
    ],
)  # fmt: skip
def test_check_upstream_refuses_other_links(change, problem):
    entry = upstream_entry()
    change(entry)
    problems = page_mod.check_upstream({"schema": 1, "generated": "2026-12-07", "packages": {"x": entry}, "none_found": []})
    assert any(problem in p for p in problems), problems


def test_check_upstream_takes_an_issue_or_a_pull_request_in_any_case():
    for url in ("https://github.com/owner/repo/issues/1", "https://github.com/owner/repo/pull/1",
                "https://github.com/Owner/Repo/issues/1"):  # fmt: skip
        doc = {"schema": 1, "generated": "2026-12-07", "packages": {"x": upstream_entry(url=url)}, "none_found": []}
        assert page_mod.check_upstream(doc) == [], url


def test_the_page_links_the_waiting_packages_upstream_issues():
    data = sample()
    page_mod.UPSTREAM = {"onnxruntime": upstream_entry(url="https://github.com/microsoft/onnxruntime/issues/33271")}
    try:
        out = page_mod.page(data)
        blocked = out.split('id="caption-blocked"')[1].split("</table>")[0]
        row = blocked.split(">onnx/user-a<")[1].split("</tr>")[0]
        assert (
            'Waiting on onnxruntime: no Python 3.15 wheel yet '
            '(<a href="https://github.com/microsoft/onnxruntime/issues/33271">ask upstream: owner/repo#1</a>)' in row
        )
        # A blocker with a release that has the wheel stays a pin, not a wait, so no link.
        row = blocked.split(">pin/pandas<")[1].split("</tr>")[0]
        assert "upstream:" not in row
        packages = out.split('id="caption-packages"')[1].split("</table>")[0]
        assert packages.count("upstream: owner/repo#1") == 1
        assert "No: waiting on its maintainers (<a href=" in packages
        project = page_mod.project_page(data, by_repo(data, "onnx/user-a"))
        assert project.count("upstream: owner/repo#1") == 1
    finally:
        page_mod.UPSTREAM = {}


@pytest.mark.parametrize("content", ["not json", json.dumps({"packages": {"onnxruntime": 3}})])
def test_a_bad_upstream_file_warns_and_the_page_builds_without_links(tmp_path, capsys, content):
    path = tmp_path / "python-3.15-projects.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    (tmp_path / "python-3.15-upstream.json").write_text(content, encoding="utf-8")
    try:
        out = page_mod.build(path, tmp_path / "site").read_text(encoding="utf-8")
    finally:
        page_mod.UPSTREAM = {}
    assert "upstream:" not in out and "Waiting on onnxruntime: no Python 3.15 wheel yet" in out
    err = capsys.readouterr().err
    assert err.startswith("::warning::build_python315_page:") and "no upstream links" in err


def test_the_build_loads_the_upstream_file_and_links_without_it_changes_nothing(tmp_path):
    path = tmp_path / "python-3.15-projects.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    (tmp_path / "python-3.15-upstream.json").write_text(
        json.dumps({"schema": 1, "generated": "2026-12-07", "none_found": [],
                    "packages": {"onnxruntime": upstream_entry()}}), encoding="utf-8")
    out = page_mod.build(path, tmp_path / "site").read_text(encoding="utf-8")
    assert "upstream: owner/repo#1" in out
    page_mod.UPSTREAM = {}
    try:  # without the file the page builds exactly as before
        (tmp_path / "python-3.15-upstream.json").unlink()
        out = page_mod.build(path, tmp_path / "site").read_text(encoding="utf-8")
        assert "upstream:" not in out
    finally:
        page_mod.UPSTREAM = {}


def wanted_sample():
    """Every kind of package in a blocked project's way: a missing wheel, one a newer release fixes, one whose
    Requires-Python leaves 3.15 out, the project's own, and a missing wheel that blocks on one platform only."""
    data = sample()
    a = project("team/a", 90, dict(ALL_FAIL), [blocker("slow_pkg", "1"), blocker("Slow-Pkg", "2"), blocker("zeta", "1")])
    b = project("team/b", 60, dict(ALL_FAIL), [blocker("slow_pkg", "1"), blocker("PyYAML", "6.0.2", fixed_in="6.0.4")])
    c = project("team/c", 30, dict(ALL_FAIL), [blocker("zeta", "1", fixed_in="2"), blocker("pyyaml", "6.0.3", fixed_in="6.0.4"),
                                                {**blocker("old-meta", "1"), "requires_python": "<3.15,>=3.10"}])
    d = project("team/d", 20, dict(ALL_FAIL), [blocker("d", "1.0", has_sdist=False), blocker("pyyaml", "6.0.1", fixed_in="6.0.4")])
    e = project("team/e", 10, {"linux-x86_64": False, "macos-arm64": True, "win-amd64": None},
                [blocker("linux-thing", "1", targets=["linux-x86_64"]), blocker("zeta", "1", targets=["linux-x86_64"])])
    a["downloads_last_month"], b["downloads_last_month"] = 150, 0
    data["projects"] = [a, b, c, d, e]
    return data


def test_only_missing_wheels_are_ranked_and_pins_and_releases_are_listed_apart():
    data = wanted_sample()
    assert page_mod.check(data) == []
    ranked = page_mod.wanted_packages(data)
    # A fixed blocker (PyYAML in all three projects, zeta in team/c), a Requires-Python one (old-meta) and the project's
    # own package (d, for team/d) are never a most-wanted wheel, however many projects they're in.
    assert [row["key"] for row in ranked] == ["slow-pkg", "zeta", "linux-thing"]
    slow, zeta, linux = ranked
    assert [p["repo"] for p in slow["projects"]] == ["team/a", "team/b"]  # once each, whatever the spelling
    assert (slow["stars"], slow["downloads"], slow["reported"], slow["platforms"]) == (150, 150, 2, list(page_mod.TARGETS))
    assert [p["repo"] for p in zeta["projects"]] == ["team/a", "team/e"]  # not team/c, where 2 has the wheel
    assert zeta["platforms"] == list(page_mod.TARGETS) and linux["platforms"] == ["linux-x86_64"]
    assert page_mod.top_blocker(data) == ("slow_pkg", 2)
    pins = page_mod.package_rows(data, "pin")
    assert [(row["key"], len(row["projects"])) for row in pins] == [("pyyaml", 3), ("zeta", 1)]
    assert [row["key"] for row in page_mod.package_rows(data, "release")] == ["old-meta", "d"]
    # Ties on projects go to the combined stars, not to whichever projects happen to have a download count.
    data["projects"][4]["stars"] = 200
    assert [row["key"] for row in page_mod.wanted_packages(data)][:2] == ["zeta", "slow-pkg"]


def test_own_package_is_the_one_its_users_install_or_the_repo_checked_from_its_pyproject():
    p = project("org/tool", 1)
    assert page_mod.own_package(p) == "tool"
    assert page_mod.own_package({**p, "install": "pip install Some_Tool[all]==1.0"}) == "some-tool"
    assert page_mod.own_package({**p, "install": "pip install . (pyproject.toml dependencies)"}) == "tool"
    assert page_mod.own_package({**p, "install": "pip install -r requirements.txt"}) == ""


def test_the_lists_say_what_each_package_is_waiting_for():
    data = wanted_sample()
    out = page_mod.most_wanted_page(data, pages=frozenset({"slow-pkg"}))
    assert check_tables(out) == [
        "Missing Python 3.15 wheels, by the projects they block",
        "Already fixed upstream, but these projects pin an older release",
        "Waiting on a release, not a wheel",
    ]
    wanted = out.split('id="caption-packages"')[1].split("</table>")[0]
    pins = out.split('id="caption-pins"')[1].split("</table>")[0]
    releases = out.split('id="caption-releases"')[1].split("</table>")[0]
    assert "pyyaml" not in wanted.lower() and "old-meta" not in wanted and "<code>d</code>" not in wanted
    assert '<a href="slow-pkg/"><code>slow_pkg</code></a>' in wanted  # its own most-wanted page, not its package page
    assert "<code>zeta</code>" in wanted and 'href="../../p/zeta/"' not in wanted  # no page: no link
    row = wanted.split("<code>linux-thing</code>")[1].split("</tr>")[0]
    assert "on Linux x86_64 only" in row
    assert "only</small>" not in wanted.split("<code>zeta</code>")[1].split("</tr>")[0]
    assert "<td>150</td>" in wanted and "<td>Unknown</td>" in wanted  # team/a's 150 and team/b's 0; nothing for team/c
    row = pins.split("<code>PyYAML</code>")[1].split("</tr>")[0]
    assert "<td>3</td>" in row and "From 6.0.4: pins keep these projects on older releases" in row
    assert "No release allows Python 3.15 yet (Requires-Python &lt;3.15,&gt;=3.10)" in releases
    assert "The project's own release, 1.0: no Python 3.15 wheel yet" in releases
    assert 'href="../p/team/a/"' in wanted  # the project pages, from python-3.15/most-wanted/


def test_upstream_links_only_where_the_wheel_is_still_awaited():
    data = wanted_sample()
    page_mod.UPSTREAM = {"zeta": upstream_entry(), "PyYAML": upstream_entry(upstream="yaml/pyyaml#9",
                                                                            url="https://github.com/yaml/pyyaml/issues/9")}
    try:
        out = page_mod.most_wanted_page(data)
    finally:
        page_mod.UPSTREAM = {}
    wanted = out.split('id="caption-packages"')[1].split("</table>")[0]
    pins = out.split('id="caption-pins"')[1].split("</table>")[0]
    assert wanted.count("upstream: owner/repo#1") == 1 and "upstream: yaml/pyyaml#9" not in out


def test_most_wanted_page_card_and_sitemap_share_the_winner(tmp_path, monkeypatch):
    monkeypatch.setattr(page_mod, "UPSTREAM", {})
    path = tmp_path / "projects.json"
    data = sample()
    data["projects"][1]["downloads_last_month"] = 75
    path.write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "python-3.15-upstream.json").write_text(
        json.dumps({"schema": 1, "generated": "2026-12-07", "packages": {"onnxruntime": upstream_entry()}, "none_found": []}),
        encoding="utf-8",
    )
    site = tmp_path / "site"
    (site / "p" / "onnxruntime").mkdir(parents=True)
    (site / "p" / "onnxruntime" / "index.html").write_text("", encoding="utf-8")  # as build_pages.py writes it
    main = page_mod.build(path, site)
    dest = main.parent / "most-wanted"
    card = page_mod.most_wanted_card(data)
    text = (dest / "index.html").read_text(encoding="utf-8")
    assert card["headline"] == "onnxruntime is blocking 2 popular projects on Python 3.15"
    assert card["lines"] == ["1,500 combined GitHub stars", "Including user-a and user-b"]
    assert card["headline"] in text
    assert f'<link rel="canonical" href="{page_mod.URL}most-wanted/">' in text
    assert 'href="most-wanted/"' in main.read_text(encoding="utf-8")
    assert '<a href="../p/onnxruntime/"><code>onnxruntime</code></a>' in main.read_text(encoding="utf-8")
    assert card["image"] not in text
    assert 'href="../p/onnx/user-a/"' in text and 'href="../p/onnx/user-b/"' in text
    assert '<a href="onnxruntime/"><code>onnxruntime</code></a>' in text
    assert "75 (1 of 2 projects)" in text
    assert "upstream: owner/repo#1" in text and "From 3.1.2" in text
    (dest / "og.png").write_bytes(b"installed")
    page_mod.build(path, site)
    text = (dest / "index.html").read_text(encoding="utf-8")
    assert card["image"] in text and html.escape(card["alt"], quote=True) in text
    assert (site / "sitemap.xml").read_text(encoding="utf-8").count(f"<loc>{page_mod.URL}most-wanted/</loc>") == 1


def test_wanted_package_card_names_the_blocked_projects_and_the_upstream_issue():
    data = wanted_sample()
    page_mod.UPSTREAM = {"slow_pkg": upstream_entry()}
    try:
        slow = page_mod.wanted_packages(data)[0]
        card = page_mod.wanted_package_card(data, slow)
        assert card["page"] == "python-3.15/most-wanted/slow-pkg"
        assert card["headline"] == "slow_pkg blocks 2 popular projects on Python 3.15"
        assert card["emphasis"] == "slow_pkg"
        assert card["lines"] == ["Including a and b", "Upstream: owner/repo#1"]
        zeta = page_mod.wanted_packages(data)[1]
        assert page_mod.wanted_package_card(data, zeta)["lines"] == ["Including a and e", "100 combined GitHub stars"]
        assert page_mod.wanted_package_post_text(data, slow) == (
            "slow_pkg blocks 2 popular projects on Python 3.15: including a and b (upstream: owner/repo#1)."
        )
        linux = page_mod.wanted_packages(data)[2]  # one project, on one platform: singular, and says where
        card = page_mod.wanted_package_card(data, linux)
        assert card["headline"] == "linux-thing blocks 1 popular project on Python 3.15"
        assert card["lines"] == ["Including e", "10 combined GitHub stars"]
        assert page_mod._wanted_package_lede(data, linux).endswith(
            "On Python 3.15 on Linux x86_64 it can't: no release of linux-thing has a Python 3.15 wheel there yet."
        )
        assert page_mod._wanted_package_lede(data, slow).endswith(
            "On Python 3.15 they can't: no release of slow_pkg has a Python 3.15 wheel yet."
        )
    finally:
        page_mod.UPSTREAM = {}


def test_wanted_package_cards_name_three_projects_at_most_and_fit_the_card():
    page_mod.load_upstream(ROOT / "data" / "python-3.15-upstream.json")
    try:
        data = page_mod.load(DATA)
        rows = page_mod.wanted_packages(data)
        assert len(rows) == 22
        card = page_mod.wanted_package_card(data, rows[0])
        assert card["headline"] == "onnxruntime blocks 6 popular projects on Python 3.15"
        assert card["lines"] == ["Including MoneyPrinterTurbo, odysseus, mempalace and 3 more",
                                  "Upstream: microsoft/onnxruntime#33271"]
        for row in rows:
            card = page_mod.wanted_package_card(data, row)
            assert len(card["lines"]) <= 2
            for line in card["lines"]:
                assert page_mod.card_text.fits(line, "regular", page_mod.LINE_SIZE, page_mod.CARD_ROOM)
            assert len(page_mod.card_text.wrap(card["headline"], "bold", 48, page_mod.CARD_ROOM)) <= 3
    finally:
        page_mod.UPSTREAM = {}


def test_share_cards_makes_a_card_for_each_most_wanted_package():
    data = page_mod.load(DATA)
    page_mod.load_upstream(ROOT / "data" / "python-3.15-upstream.json")
    try:
        found = share_cards.cards(*FIXED, DATA)
        packages = {k: v for k, v in found.items() if k.startswith("python-3.15/most-wanted/")}
        assert len(packages) == len(page_mod.wanted_packages(data)) == 22
        assert found["python-3.15/most-wanted/onnxruntime"] == page_mod.wanted_package_card(
            data, page_mod.wanted_packages(data)[0]
        )
        assert found["python-3.15/most-wanted"] == page_mod.most_wanted_card(data)
    finally:
        page_mod.UPSTREAM = {}


def test_wanted_package_page_links_back_and_names_its_card(tmp_path, monkeypatch):
    monkeypatch.setattr(page_mod, "UPSTREAM", {})
    path = tmp_path / "projects.json"
    data = sample()
    data["projects"][1]["downloads_last_month"] = 75
    path.write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "python-3.15-upstream.json").write_text(
        json.dumps({"schema": 1, "generated": "2026-12-07", "packages": {"onnxruntime": upstream_entry()}, "none_found": []}),
        encoding="utf-8",
    )
    site = tmp_path / "site"
    page_mod.build(path, site)
    folder = site / "python-3.15" / "most-wanted" / "onnxruntime"
    card = page_mod.wanted_package_card(data, page_mod.wanted_packages(data)[0])
    text = (folder / "index.html").read_text(encoding="utf-8")
    assert card["headline"] == "onnxruntime blocks 2 popular projects on Python 3.15"
    assert card["headline"] in text
    assert card["lines"] == ["Including user-a and user-b", "Upstream: owner/repo#1"]
    assert f'<link rel="canonical" href="{page_mod.WANTED_URL}onnxruntime/">' in text
    assert 'href="../../p/onnx/user-a/"' in text and 'href="../../p/onnx/user-b/"' in text
    # where its wheel is awaited, the same link its row on the most-wanted page has
    assert 'Waiting on its maintainers (<a href="https://github.com/owner/repo/issues/1">ask upstream: owner/repo#1</a>).' in text
    assert "<code>onnxruntime</code> blocks 2" in text and "p/onnxruntime/" not in text  # no package page: no link
    assert "1,500 combined GitHub stars" in text and "75 (1 of 2 projects)" in text
    assert "onnxruntime%20blocks%202%20popular%20projects" in text  # the share links post the card's words
    assert card["image"] not in text
    assert (site / "sitemap.xml").read_text(encoding="utf-8").count(f"<loc>{page_mod.WANTED_URL}onnxruntime/</loc>") == 1
    (folder / "og.png").write_bytes(b"installed")
    (site / "p" / "onnxruntime").mkdir(parents=True)
    (site / "p" / "onnxruntime" / "index.html").write_text("", encoding="utf-8")
    page_mod.build(path, site)
    text = (folder / "index.html").read_text(encoding="utf-8")
    assert card["image"] in text and html.escape(card["alt"], quote=True) in text
    assert '<a href="../../../p/onnxruntime/"><code>onnxruntime</code></a> blocks 2' in text  # its package page


def test_with_no_missing_wheel_the_page_and_card_say_so():
    data = sample()
    data["projects"] = [data["projects"][0], data["projects"][3]]  # only pandas, which a newer release fixes
    assert page_mod.wanted_packages(data) == [] and page_mod.top_blocker(data) == ("", 0)
    card = page_mod.most_wanted_card(data)
    assert card["headline"] == "No popular project is waiting on a missing Python 3.15 wheel in this snapshot"
    assert card["lines"] == []
    assert page_mod.card(data)["lines"][1] == "1 just need newer pins"
    out = page_mod.page(data)
    assert "alone blocks" not in out and "No popular project here is waiting on a missing Python 3.15 wheel." in out


def test_committed_ranking_only_ranks_missing_wheels():
    data = page_mod.load(DATA)
    ranked = page_mod.wanted_packages(data)
    assert (ranked[0]["name"], len(ranked[0]["projects"])) == ("onnxruntime", 6)
    for row in ranked:  # nothing a newer release fixes, nothing refused for its Requires-Python, no project's own
        for p, b in row["entries"]:
            assert b["fixed_in"] is None and not b.get("requires_python"), (row["key"], p["repo"])
            assert build_pages_canonical(b["package"]) != page_mod.own_package(p), (row["key"], p["repo"])
    keys = {row["key"] for row in ranked}
    assert not keys & {"pyyaml", "pillow", "numpy", "torch", "pandas", "tree-sitter", "pydantic-core"}
    assert not keys & {"tensorflow", "ray", "vllm", "graphrag", "crewai"}  # the projects' own packages
    pins = {row["key"] for row in page_mod.package_rows(data, "pin")}
    assert {"pyyaml", "pillow", "torch"} <= pins
    card = page_mod.most_wanted_card(data)
    assert card["headline"] == "onnxruntime is blocking 6 popular projects on Python 3.15"
    assert card["lines"][0] == f"{ranked[0]['stars']:,} combined GitHub stars"


def build_pages_canonical(name):
    return page_mod.build_pages.canonical(name)


# The changes feed (#325): python-3.15/feed.xml, from data/python-3.15-changes.json (#316) and the snapshot's date.
ATOM = "{http://www.w3.org/2005/Atom}"


def parse_feed(raw: bytes):
    import xml.etree.ElementTree as ET

    root = ET.fromstring(raw)
    assert root.tag == f"{ATOM}feed"
    for tag in ("title", "id", "updated", "author"):  # what Atom (RFC 4287) requires of a feed with no entry authors
        assert root.find(f"{ATOM}{tag}") is not None, tag
    assert {(link.get("rel"), link.get("href")) for link in root.findall(f"{ATOM}link")} == {
        ("alternate", page_mod.URL), ("self", page_mod.FEED_URL)}  # fmt: skip
    entries = root.findall(f"{ATOM}entry")
    for entry in entries:
        for tag in ("title", "id", "updated", "content"):
            assert entry.find(f"{ATOM}{tag}") is not None, tag
        assert entry.find(f"{ATOM}content").get("type") == "html"
    assert len({e.find(f"{ATOM}id").text for e in entries}) == len(entries)
    return root, entries


def change(repo, date, frm, to):
    return {"repo": repo, "date": date, "from": frm, "to": to}


def test_without_a_changes_file_the_feed_has_the_snapshots_entry():
    data = sample()
    root, entries = parse_feed(page_mod.feed(data, []))
    assert root.find(f"{ATOM}updated").text == "2026-12-06T00:00:00Z"
    assert [e.find(f"{ATOM}title").text for e in entries] == [
        "Python 3.15, checked on 6 December 2026: 5 of 6 popular projects can't install from wheels"]
    content = entries[0].find(f"{ATOM}content").text
    assert "As of this check, 5 of 6 popular projects can't install from prebuilt wheels on Python 3.15." in content


def test_the_feed_has_an_entry_per_check_from_two_snapshots_changes():
    # What #316's history records when the 6 Dec snapshot follows one from 29 Nov: the projects whose status changed.
    previous = sample()
    for p in previous["projects"]:
        if p["repo"] == "big/works":
            p["py315"], p["blockers"] = dict(ALL_FAIL), [blocker("numpy", "2.3.0")]
        if p["repo"] == "onnx/user-a":
            p["py315"], p["blockers"] = dict(FINE), []
    assert page_mod.check(previous) == []
    current = sample()
    status = lambda p: "blocked" if False in p["py315"].values() else "installs"  # noqa: E731
    before = {p["repo"]: status(p) for p in previous["projects"]}
    changes = [change("old/one", "2026-11-22", "blocked", "not counted")] + [
        change(p["repo"], current["generated"], before[p["repo"]], status(p))
        for p in current["projects"] if before[p["repo"]] != status(p)
    ]  # fmt: skip
    root, entries = parse_feed(page_mod.feed(current, changes))
    titles = [e.find(f"{ATOM}title").text for e in entries]
    assert titles == [
        "Python 3.15, checked on 6 December 2026: 1 project now installs from wheels and 1 project is newly blocked",
        "Python 3.15, checked on 22 November 2026: 1 project is no longer counted",
    ]
    newest = entries[0].find(f"{ATOM}content").text
    assert '<a href="https://wheelgap.github.io/tracker/python-3.15/p/big/works/">big/works</a> now installs from wheels' in newest
    assert "onnx/user-a</a> is newly blocked: it can&#x27;t install from wheels" in newest
    assert "As of this check, 5 of 6" in newest
    older = entries[1].find(f"{ATOM}content").text
    assert older == "<ul><li>old/one is no longer counted</li></ul>"  # gone from the snapshot: no page to link
    assert entries[0].find(f"{ATOM}id").text == "tag:wheelgap.github.io,2026-12-06:tracker/python-3.15/2026-12-06"


def test_the_feed_keeps_the_newest_checks():
    data = sample()
    changes = [change("big/works", f"2025-{m:02d}-{d:02d}", "blocked", "installs") for m in range(1, 13) for d in range(1, 29)]
    changes += [change("big/works", f"2026-0{m}-01", "installs", "blocked") for m in range(1, 10)]
    _, entries = parse_feed(page_mod.feed(data, changes))
    dates = [e.find(f"{ATOM}updated").text[:10] for e in entries]
    assert len(dates) == page_mod.FEED_DAYS and dates == sorted(dates, reverse=True) and dates[0] == "2026-12-06"


@pytest.mark.parametrize(
    "bad",
    [
        {"repo": "a/b", "date": "2026-12-06", "from": "blocked", "to": "blocked"},
        {"repo": "a/b", "date": "6 Dec", "from": "blocked", "to": "installs"},
        {"repo": "a/b", "date": "2026-13-01", "from": "blocked", "to": "installs"},
        {"repo": "../x", "date": "2026-12-06", "from": "blocked", "to": "installs"},
        {"repo": "a/b", "date": "2026-12-06", "from": "blocked", "to": "fixed"},
        "a/b",
    ],
)
def test_check_changes_refuses_other_shapes(bad):
    assert page_mod.check_changes([bad])
    assert page_mod.check_changes({"a": 1}) == ["not a list"]


@pytest.mark.parametrize("content", ["not json", json.dumps([{"repo": "<b>/x"}])])
def test_a_bad_changes_file_warns_and_the_feed_has_the_snapshot_only(tmp_path, capsys, content):
    path = tmp_path / "python-3.15-projects.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    (tmp_path / "python-3.15-changes.json").write_text(content, encoding="utf-8")
    page_mod.build(path, tmp_path / "site")
    _, entries = parse_feed((tmp_path / "site" / "python-3.15" / "feed.xml").read_bytes())
    assert len(entries) == 1
    assert "the feed has the snapshot's entry only" in capsys.readouterr().err


def test_the_build_writes_the_feed_from_the_changes_beside_the_data_and_the_page_links_it(tmp_path):
    path = tmp_path / "python-3.15-projects.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    (tmp_path / "python-3.15-changes.json").write_text(
        json.dumps([change("win/only", "2026-12-06", "installs", "blocked")]), encoding="utf-8")
    page_mod.build(path, tmp_path / "site")
    _, entries = parse_feed((tmp_path / "site" / "python-3.15" / "feed.xml").read_bytes())
    assert "win/only" in entries[0].find(f"{ATOM}content").text
    out = (tmp_path / "site" / "python-3.15" / "index.html").read_text(encoding="utf-8")
    head = out.split("</head>")[0]
    assert ('<link rel="alternate" type="application/atom+xml" title="Popular Python projects on Python 3.15: what '
            'changed" href="feed.xml">') in head  # fmt: skip
    assert '<a href="feed.xml">Follow changes</a>' in out
    wanted = (tmp_path / "site" / "python-3.15" / "most-wanted" / "index.html").read_text(encoding="utf-8")
    assert "feed.xml" not in wanted  # the one feed, advertised by the page it follows


def test_the_committed_data_builds_a_feed(tmp_path):
    page_mod.build(DATA, tmp_path / "site")
    page_mod.UPSTREAM = {}
    _, entries = parse_feed((tmp_path / "site" / "python-3.15" / "feed.xml").read_bytes())
    assert entries[0].find(f"{ATOM}updated").text == "2026-12-06T00:00:00Z"


# "Ask upstream" (#343): a waiting package's known 3.15 issue, else a search of its GitHub repository's open issues.
ASK_CASES = json.loads((ROOT / "tests" / "ask_upstream_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", ASK_CASES["repos"], ids=lambda c: json.dumps(c["project_urls"] or c["home_page"]))
def test_github_repo_reads_the_source_urls_as_the_checker_does(case):
    assert page_mod.github_repo(case["project_urls"], case["home_page"]) == case["repo"]


def test_the_issue_search_asks_github_for_open_issues_mentioning_the_python():
    for case in ASK_CASES["searches"]:
        assert page_mod.issue_search_url(case["repo"], case["python"], case.get("platforms", ())) == case["url"]


def test_ask_upstream_links_the_known_issue_else_the_search_else_nothing():
    data = sample()
    page_mod.UPSTREAM = {"onnxruntime": upstream_entry()}
    page_mod.REPOS = {"onnxruntime": "microsoft/onnxruntime", "windows-curses": "zephyrproject-rtos/windows-curses",
                      "pandas": "pandas-dev/pandas"}  # fmt: skip
    try:
        out = page_mod.page(data)
        blocked = out.split('id="caption-blocked"')[1].split("</table>")[0]
        row = lambda repo: blocked.split(f">{repo}<")[1].split("</tr>")[0]  # noqa: E731
        # Known: straight to the issue, not the search.
        assert '(<a href="https://github.com/owner/repo/issues/1">ask upstream: owner/repo#1</a>)' in row("onnx/user-a")
        assert "issues?q=" not in row("onnx/user-a")
        # No known issue, a repository: the search, never a new issue.
        search = "https://github.com/zephyrproject-rtos/windows-curses/issues?q=is%3Aissue%20state%3Aopen%20%223.15%22"
        assert f'Waiting on windows-curses: no Python 3.15 wheel yet (<a href="{html.escape(search, quote=True)}">ask upstream</a>)' in row("win/only")
        # A newer release already has the wheel: the fix is a pin, nothing to ask.
        assert "ask upstream" not in row("pin/pandas")
        # No GitHub repository known: no link.
        assert "ask upstream" not in row("linux/only")
        assert "issues/new" not in out
        project = page_mod.project_page(data, by_repo(data, "win/only"))
        assert project.count(">ask upstream</a>") == 1
        packages = out.split('id="caption-packages"')[1].split("</table>")[0]
        assert "No: waiting on its maintainers (<a href=" in packages.split("windows-curses")[1].split("</tr>")[0]
    finally:
        page_mod.UPSTREAM, page_mod.REPOS = {}, {}


def test_every_link_the_committed_data_makes_goes_to_github_and_never_to_a_new_issue(tmp_path):
    site = tmp_path / "site"
    page_mod.build(DATA, site)
    try:
        assert page_mod.REPOS, "the committed upstream file lists the waiting packages' repositories"
        for path in (site / "python-3.15").rglob("index.html"):
            text = path.read_text(encoding="utf-8")
            for href in re.findall(r'href="([^"]*)">ask upstream', text):
                href = html.unescape(href)
                assert re.fullmatch(r"https://github\.com/[^/]+/[^/]+/(issues/\d+|pull/\d+|issues\?q=is%3Aissue%20state%3Aopen%20%223\.15%22)", href), href
            assert "issues/new" not in text
        out = (site / "python-3.15" / "index.html").read_text(encoding="utf-8")
        assert "ask upstream: microsoft/onnxruntime#33271" in out
        assert "https://github.com/tensorflow/tensorflow/issues?q=" in out  # none found upstream: the search
    finally:
        page_mod.UPSTREAM, page_mod.REPOS = {}, {}


@pytest.mark.parametrize(
    ("repos", "problem"),
    [
        ([], "repos isn't an object"),
        ({"Windows_Curses": "a/b"}, "isn't a canonical package name"),
        ({"x": "a"}, "isn't a GitHub OWNER/NAME"),
        ({"x": "a/.."}, "isn't a GitHub OWNER/NAME"),
        ({"x": "a_b/c"}, "isn't a GitHub OWNER/NAME"),
        ({"x": 3}, "isn't a GitHub OWNER/NAME"),
    ],
)
def test_check_upstream_refuses_other_repos(repos, problem):
    doc = {"schema": 1, "generated": "2026-12-07", "packages": {}, "none_found": [], "repos": repos}
    assert any(problem in p for p in page_mod.check_upstream(doc)), page_mod.check_upstream(doc)


def test_the_committed_repos_cover_waiting_packages_only():
    upstream = json.loads(UPSTREAM_DATA.read_text(encoding="utf-8"))
    data = json.loads(DATA.read_text(encoding="utf-8"))
    from scripts import python315_repos

    assert set(upstream["repos"]) <= set(python315_repos.waiting(data))
    assert list(upstream["repos"]) == sorted(upstream["repos"])


def test_python315_repos_adds_what_pypi_names_and_keeps_what_is_there():
    from scripts import python315_repos

    data = sample()
    upstream = {"schema": 1, "generated": "2026-12-07", "packages": {}, "none_found": [], "repos": {"onnxruntime": "kept/as-is"}}
    infos = {
        "windows-curses": {"project_urls": {"Source": "https://github.com/zephyrproject-rtos/windows-curses"}},
        "outlines-core": {"project_urls": {"Homepage": "https://example.org"}},  # no github.com source: no entry
    }
    asked = []
    added = python315_repos.update(data, upstream, lambda name: asked.append(name) or infos.get(name))
    assert added == ["windows-curses"]
    assert upstream["repos"] == {"onnxruntime": "kept/as-is", "windows-curses": "zephyrproject-rtos/windows-curses"}
    assert "onnxruntime" not in asked and "pandas" not in asked  # already listed; a pin, not a wait


def test_area_pages_partition_the_committed_snapshot_and_link_back(tmp_path):
    data = json.loads(DATA.read_text(encoding="utf-8"))
    assert {p["area"] for p in data["projects"]} == set(page_mod.AREAS)
    main = page_mod.build(DATA, tmp_path)
    home = main.read_text(encoding="utf-8")
    assert 'aria-current="page">All projects' in home
    for area, label in page_mod.AREAS.items():
        assert f'href="{area}/"' in home
        output = (main.parent / area / "index.html").read_text(encoding="utf-8")
        assert f'href="../{area}/" aria-current="page">{label}' in output
        assert f'{page_mod.URL}{area}/' in output
        assert 'href="../#method"' in output
        for section in ("blocked", "working"):  # the main page's sections, as it marks them up
            assert f'<section aria-labelledby="{section}"><h2 id="{section}">' in output
        for project in data["projects"]:
            assert (f'href="../p/{project["repo"]}/"' in output) == (project["area"] == area)
        check_tables(output)


def test_partly_classified_or_invalid_data_does_not_lose_projects():
    data = sample()
    data["projects"][0]["area"] = "ai"
    data["projects"][1]["area"] = []
    errors = page_mod.check(data)
    assert any("projects[1].area " in e for e in errors)
    assert any("projects[2].area " in e for e in errors)
    assert not any("projects[0].area " in e for e in errors)


def test_python314t_committed_snapshot_and_preview_card():
    snapshot = ROOT / "data/python-3.14t-projects.json"
    data = page_mod.load(snapshot)

    assert data["python"] == "3.14t"
    assert page_mod.check(data) == []

    found = share_cards.cards(*FIXED, python314t=snapshot)
    assert found["python-3.14t"] == page_mod.card(data)


def test_314t_meta_does_not_claim_official_docker_images():
    data = sample()
    assert "official python:3.15 images" in page_mod._meta(data)
    data["python"] = "3.14t"
    meta = page_mod._meta(data)
    assert "python:3.14t images" not in meta
    assert "Ubuntu 24.04, Debian 13)" in meta


def test_release_status_passes_the_page_python_to_upstream_links():
    row = {"entries": [({"repo": "pin/pandas", "install": "pip install -r requirements.txt"}, blocker("pandas", "2.3.3", fixed_in="3.1.2"))]}
    # A fixed_in blocker gets no upstream link either way; use a
    # Requires-Python blocker without a fix to exercise the link.
    row["entries"][0][1].pop("fixed_in")
    row["entries"][0][1]["requires_python"] = "<3.15"
    page_mod.REPOS = {"pandas": "pandas-dev/pandas"}
    try:
        assert "ask upstream" in page_mod._release_status(row, "3.15")
        assert "ask upstream" not in page_mod._release_status(row, "3.14t")
    finally:
        page_mod.REPOS = {}


def test_314t_method_counts_come_from_the_data():
    data = sample()
    data["python"] = "3.14t"
    for project in data["projects"]:
        project["py314t"] = project.pop("py315")
    out = page_mod.page(data)
    # sample(): 6 counted projects (5 pinned, 1 from repo files),
    # 2 not counted; no hard-coded 115/91/24/191.
    assert "counts 6 projects rechecked" in out
    assert "5 pinned PyPI installations and 1 repository dependency file." in out
    assert "other 2 original candidates are not counted" in out
    data["not_counted"] = data["not_counted"][:1]
    assert "other 1 original candidate is not counted" in page_mod.page(data)
    assert "115 projects" not in out
    assert "scripts/collect_python314t.py" in out


def test_snapshot_diff_renders_fixed_newly_blocked_unchanged_and_card():
    previous = sample()
    previous["generated"] = "2026-12-01"
    # pin/pandas is blocked by pandas 2.3.3 (fixed_in=3.1.2) in previous; big/works is unblocked; onnx/user-a stays blocked.
    current = copy.deepcopy(previous)
    current["generated"] = "2026-12-06"
    # 1. Fixed project: pin/pandas becomes unblocked
    current["projects"][3]["py315"] = dict(FINE)
    current["projects"][3]["blockers"] = []
    # 2. Newly blocked project: big/works becomes blocked
    current["projects"][0]["py315"] = dict(ALL_FAIL)
    current["projects"][0]["blockers"] = [blocker("numpy", "2.1.0", has_sdist=False)]
    # 3. Unchanged projects: onnx/user-a remains blocked, win/only remains blocked

    changes = [
        {"repo": "pin/pandas", "date": "2026-12-04", "from": "blocked", "to": "installs"},
        {"repo": "pin/pandas", "date": "2026-12-06", "from": "blocked", "to": "installs"},
    ]

    diff = page_mod.snapshot_diff(previous, current, changes)
    assert [item["project"]["repo"] for item in diff["fixed"]] == ["pin/pandas"]
    assert diff["fixed"][0]["fixed_date"] == "2026-12-04"
    assert "pandas 2.3.3 (fixed in 3.1.2)" in diff["fixed"][0]["summary"]
    assert [item["project"]["repo"] for item in diff["newly_blocked"]] == ["big/works"]
    assert "numpy 2.1.0" in diff["newly_blocked"][0]["blockers_summary"]

    out = page_mod.page(current, previous=previous, changes=changes)
    section = out.split('<section aria-labelledby="since">')[1].split("</section>")[0]
    assert "Fixed since 1 December 2026" in section
    assert "pin/pandas" in section
    assert "pandas 2.3.3 (fixed in 3.1.2)" in section
    assert "first seen fixed 4 December 2026" in section
    assert "Newly blocked since 1 December 2026" in section
    assert "big/works" in section
    assert "numpy 2.1.0" in section
    # Unchanged projects must not appear in either diff list
    assert "onnx/user-a" not in section
    assert "win/only" not in section

    # Share card includes "1 fixed since launch" when N > 0
    preview = page_mod.card(current, previous=previous, changes=changes)
    assert "1 fixed since launch" in preview["lines"]
    assert "1 fixed since launch." in preview["alt"]


def test_snapshot_diff_omits_when_no_prior_or_zero_changes_and_escapes_html():
    current = sample()
    # No prior snapshot: no section, no "fixed since launch"
    assert 'aria-labelledby="since"' not in page_mod.page(current)
    assert all("fixed since launch" not in line for line in page_mod.card(current)["lines"])

    # Identical previous snapshot (N == 0): no section, no "fixed since launch"
    previous = copy.deepcopy(current)
    previous["generated"] = "2026-12-01"
    assert 'aria-labelledby="since"' not in page_mod.page(current, previous=previous)
    assert all("fixed since launch" not in line for line in page_mod.card(current, previous=previous)["lines"])

    # Escapes dynamic project name in fixed section
    current["projects"][3]["py315"] = dict(FINE)
    current["projects"][3]["blockers"] = []
    current["projects"][3]["name"] = "<script>xss</script>"
    out = page_mod.page(current, previous=previous)
    assert "<script>xss</script>" not in out
    assert "&lt;script&gt;xss&lt;/script&gt;" in out


def test_build_reads_sidecar_previous_snapshot_and_updates_og_card(tmp_path):
    previous = sample()
    previous["generated"] = "2026-12-01"
    current = copy.deepcopy(previous)
    current["generated"] = "2026-12-06"
    current["projects"][3]["py315"] = dict(FINE)
    current["projects"][3]["blockers"] = []

    (tmp_path / "python-3.15-previous.json").write_text(json.dumps(previous), encoding="utf-8")
    current_path = tmp_path / "python-3.15-projects.json"
    current_path.write_text(json.dumps(current), encoding="utf-8")

    site = tmp_path / "site"
    (site / "python-3.15").mkdir(parents=True)
    (site / "python-3.15" / "og.png").write_bytes(b"png")

    written = page_mod.build(current_path, site)
    out = written.read_text(encoding="utf-8")
    assert "Fixed since 1 December 2026" in out
    assert "1 fixed since launch" in out
    assert "first seen fixed 6 December 2026" in out


def test_fixed_since_launch_uses_cumulative_changes_history(tmp_path):
    # big/works was already fixed two snapshots ago (not blocked in `previous`);
    # pin/pandas is newly fixed in `current`;
    # onnx/user-a was fixed earlier but regressed to blocked in `current`.
    previous = sample()
    previous["generated"] = "2026-12-05"
    current = copy.deepcopy(previous)
    current["generated"] = "2026-12-08"
    current["projects"][3]["py315"] = dict(FINE)
    current["projects"][3]["blockers"] = []
    changes = [
        {"repo": "big/works", "date": "2026-12-02", "from": "blocked", "to": "installs"},
        {"repo": "onnx/user-a", "date": "2026-12-02", "from": "blocked", "to": "installs"},
        {"repo": "onnx/user-a", "date": "2026-12-04", "from": "installs", "to": "blocked"},
    ]

    diff = page_mod.snapshot_diff(previous, current, changes)
    assert diff["since"] == "2026-12-02"
    assert [(item["project"]["repo"], item["fixed_date"]) for item in diff["fixed"]] == [
        ("big/works", "2026-12-02"),
        ("pin/pandas", "2026-12-08"),
    ]
    assert diff["fixed"][0]["summary"] == "now installs from wheels"
    assert "pandas 2.3.3 (fixed in 3.1.2)" in diff["fixed"][1]["summary"]

    out = page_mod.page(current, previous=previous, changes=changes)
    section = out.split('<section aria-labelledby="since">')[1].split("</section>")[0]
    assert "Fixed since 2 December 2026" in section
    assert "2 projects now install" in section
    assert "big/works" in section and "first seen fixed 2 December 2026" in section
    assert "pin/pandas" in section and "pandas 2.3.3 (fixed in 3.1.2)" in section
    assert "onnx/user-a" not in section

    # Works even without a previous snapshot when changes history is provided
    assert "1 fixed since launch" in page_mod.card(current, changes=changes)["lines"]
    assert "2 fixed since launch" in page_mod.card(current, previous=previous, changes=changes)["lines"]
    # share_cards.cards() loads sidecar previous + changes and passes them through
    (tmp_path / "python-3.15-previous.json").write_text(json.dumps(previous), encoding="utf-8")
    (tmp_path / "python-3.15-changes.json").write_text(json.dumps(changes), encoding="utf-8")
    current_path = tmp_path / "python-3.15-projects.json"
    current_path.write_text(json.dumps(current), encoding="utf-8")
    found = share_cards.cards(*FIXED, current_path)
    assert "2 fixed since launch" in found["python-3.15"]["lines"]
    assert "2 fixed since launch." in found["python-3.15"]["alt"]


def test_check_upstream_does_not_run_snapshot_check_on_previous():
    upstream = {"schema": 1, "generated": "2026-12-06", "packages": {}, "none_found": [], "previous": "not-a-dict"}
    assert page_mod.check_upstream(upstream) == []

"""The repo checker pages (#340): scripts/build_repo_cards.py — one page of its own under check/r/OWNER/NAME/ for
each repo the Python 3.15 snapshot checked, its link preview card (share_cards.py's wording through
build_python315_page.py), the /check/r/ manifest the checker's share links read, and the sitemap entries — from the
committed snapshot data/python-3.15-projects.json and from small hand-made files. Offline."""

import json

import pytest

from scripts import build_repo_cards, share_cards
from test_python315_page import ALL_FAIL, DATA, FINE, ROOT, blocker, project, sample

BASE = build_repo_cards.BASE
CHECK = build_repo_cards.CHECK
page = build_repo_cards.build_python315_page  # whose card wording and tables the repo pages reuse


def test_a_page_per_repo_the_manifest_and_the_sitemap(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    site = tmp_path / "site"
    written = build_repo_cards.build(path, site)
    assert written == site / "check" / "r" / "index.json"
    manifest = json.loads(written.read_text(encoding="utf-8"))
    assert manifest == [p["repo"] for p in sample()["projects"]]
    for repo in manifest:  # check() has made sure each repo is a safe OWNER/NAME
        assert (site / "check" / "r" / repo / "index.html").is_file()
    sitemap = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert sitemap.count("<loc>") == len(manifest) + 1  # each repo's page, and the site's root (add_to_sitemap)
    assert f"<loc>{BASE}</loc>" in sitemap
    for repo in manifest:
        assert f"<loc>{CHECK}r/{repo}/</loc>" in sitemap
    assert f"<loc>{CHECK}r/index.json</loc>" not in sitemap  # a manifest, not a page


def test_the_page_names_the_repo_and_sends_the_check_to_the_repo_itself(tmp_path):
    path = tmp_path / "data.json"
    path.write_text(json.dumps(sample()), encoding="utf-8")
    site = tmp_path / "site"
    build_repo_cards.build(path, site)
    out = (site / "check" / "r" / "big" / "works" / "index.html").read_text(encoding="utf-8")
    assert "<title>big/works installs from wheels on Python 3.15</title>" in out
    assert '<link rel="canonical" href="https://wheelgap.github.io/tracker/check/r/big/works/">' in out
    # The button into the live checker, with the repo and Python already picked.
    assert 'href="../../../../check/?repo=big/works&amp;py=3.15"' in out
    # What a shared link previews: the card, once installed; the site's own image until then.
    assert f"{BASE}og.png" in out
    (site / "check" / "r" / "big" / "works" / "og.png").write_bytes(b"png")
    build_repo_cards.build(path, site)
    out = (site / "check" / "r" / "big" / "works" / "index.html").read_text(encoding="utf-8")
    assert f"{CHECK}r/big/works/og.png" in out
    # The project page is a click away, as the snapshot's own detail is.
    assert f'{page.project_url(sample()["projects"][0], "3.15")}">This repo&rsquo;s project page</a>' in out
    assert "../../../../../" not in out  # the page links with its own root, not the project page's


def test_a_blocked_repo_shows_what_blocks_it_escaped(tmp_path):
    data = sample()
    data["projects"][1]["install"] = "<script>alert(1)</script>"
    data["projects"][1]["blockers"][0]["note"] = '<img src=x onerror="x">'
    assert page.check(data) == []
    path = tmp_path / "data.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    site = tmp_path / "site"
    build_repo_cards.build(path, site)
    out = (site / "check" / "r" / "onnx" / "user-a" / "index.html").read_text(encoding="utf-8")
    assert "<h2 id=\"blockers\">What blocks it</h2>" in out
    assert "<script>alert" not in out and "<img src=x" not in out
    assert "&lt;img src=x onerror=&quot;x&quot;&gt;" in out
    ready = (site / "check" / "r" / "big" / "works" / "index.html").read_text(encoding="utf-8")
    assert "What blocks it" not in ready


def test_the_repo_card_is_the_project_card_s_wording_with_the_repo_for_the_name(tmp_path):
    data = sample()
    for p, repo in ((data["projects"][0], "big/works"), (data["projects"][1], "onnx/user-a"), (data["projects"][4], "win/only")):
        card = build_repo_cards.repo_card(data, p)
        assert card["page"] == f"check/r/{repo}"
        assert card["image"] == f"{CHECK}r/{repo}/og.png"
        assert card["address"] == f"wheelgap.github.io/tracker/check/r/{repo}/"
        assert card["headline"].startswith(repo)  # a shared checker link previews the repo's name
        assert card["emphasis"] == repo
        project_card = page.project_card(data, p)
        assert card["lines"] == project_card["lines"]  # the blockers and the way out, identically worded
        assert card["colour"] == project_card["colour"]
    # A long repo with a platform list the project card spells out takes the card's shorter headline.
    long = {**project("onnx/" + "n" * 60, 1), "py315": {**FINE, "win-amd64": None}}
    data["projects"].append(long)
    card = build_repo_cards.repo_card(data, long)
    assert card["headline"] == f"onnx/{'n' * 60} installs from wheels on Python 3.15"


def test_a_repo_in_no_card_still_gets_its_page_but_no_card(tmp_path):
    data = sample()
    data["projects"].append({**project("MetaCubeX/mihomo", 1, dict(ALL_FAIL), [blocker("mihomo", "1.0")])})
    path = tmp_path / "data.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    site = tmp_path / "site"
    build_repo_cards.build(path, site)
    out = (site / "check" / "r" / "MetaCubeX" / "mihomo" / "index.html").read_text(encoding="utf-8")
    assert "<title>MetaCubeX/mihomo can&#x27;t install from wheels on Python 3.15</title>" in out
    fixed = [ROOT / "data" / n for n in ("upstream-fixes.json", "upstream-fixes-freethreaded.json", "builds.json",
                                          "upstream-proofs.json", "timeline.json")]  # fmt: skip
    found = share_cards.cards(*fixed, DATA)  # mihomo is in the committed snapshot, with no card by design
    assert "check/r/MetaCubeX/mihomo" not in found
    assert all(not str(k).startswith("check/r/") or isinstance(v, dict) for k, v in found.items())


def test_share_cards_makes_the_repo_cards_only_when_given_the_file(tmp_path):
    fixed = [ROOT / "data" / n for n in ("upstream-fixes.json", "upstream-fixes-freethreaded.json", "builds.json",
                                          "upstream-proofs.json", "timeline.json")]  # fmt: skip
    assert not any(str(k).startswith("check/r/") for k in share_cards.cards(*fixed))
    found = share_cards.cards(*fixed, DATA)
    data = page.load(DATA)
    for p in data["projects"]:
        if p["repo"] in page.NO_CARD:
            assert f"check/r/{p['repo']}" not in found
            continue
        assert found[f"check/r/{p['repo']}"] == build_repo_cards.repo_card(data, p)
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert not any(str(k).startswith("check/r/") for k in share_cards.cards(*fixed, bad))


def test_the_committed_snapshot_builds_its_pages(tmp_path):
    site = tmp_path / "site"
    build_repo_cards.build(DATA, site)
    manifest = json.loads((site / "check" / "r" / "index.json").read_text(encoding="utf-8"))
    assert len(manifest) == len(page.load(DATA)["projects"])
    assert all(build_repo_cards.repo_url(repo) in (site / "sitemap.xml").read_text(encoding="utf-8") for repo in manifest[:5])


def test_a_bad_file_stops_the_build(tmp_path):
    path = tmp_path / "data.json"
    data = sample()
    data["projects"][0]["sha"] = "x"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit, match="sha isn't a commit"):
        build_repo_cards.build(path, tmp_path / "site")


def test_the_workflow_builds_the_pages_after_the_cards_are_installed():
    scan = (ROOT / ".github" / "workflows" / "scan.yml").read_text(encoding="utf-8")
    step = scan.split("\n  publish:\n")[1].split("- name: Assemble the site")[1]
    install = step.index("scripts/share_cards.py install")
    assert install < step.index("python3 scripts/build_repo_cards.py data/python-3.15-projects.json _site data/coverage.json")
    # After the 3.15 pages the repo pages link.
    assert step.index("python3 scripts/build_python315_page.py data/python-3.15-projects.json") < step.index(
        "python3 scripts/build_repo_cards.py data/python-3.15-projects.json"
    )

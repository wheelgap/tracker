"""Publish a page of its own for each repo the Python 3.15 snapshot checked, under <site>/check/r/OWNER/NAME/ (issue
#340), so a shared checker link for one of those repos previews as that repo's own card instead of the site's generic
image: the same wording as the project pages' cards (#327, through build_python315_page.py and card_text.py), its own
og:image when share_cards.py drew one, and a "Run it live" button into the browser checker with the repo and Python
already picked. /check/r/index.json lists every repo with a page, so the checker's share links
(site/check/check-logic.mjs shareUrlsFor()) can prefer a repo's page once they have loaded the manifest.

    python3 scripts/build_repo_cards.py data/python-3.15-projects.json _site [data/coverage.json]

Reads the same dated snapshot as build_python315_page.py (its load() checks the file), reuses that page's card
wording, blockers table and share-card data, and writes each page inside check/r/ only (check() has made sure each
repo is a safe OWNER/NAME). Plain HTML, no JavaScript, under the site's usual CSP; every value from the file is
escaped; adds the pages to <site>/sitemap.xml, so run it after build_pages.py, which writes the sitemap. With
data/coverage.json, a repo's card names its most downloaded blockers first, as the project cards do.
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

if __package__:  # imported as scripts.build_repo_cards (the tests)
    from . import build_campaigns, build_pages, build_platform_pages, build_python315_page, card_text
else:
    import build_campaigns
    import build_pages
    import build_platform_pages
    import build_python315_page
    import card_text

BASE = build_pages.BASE_URL
CHECK = f"{BASE}check/"
ROOT = "../../../../"  # from check/r/OWNER/NAME/ to the site's top, as the project pages' root
UP = build_python315_page._page_url  # the Python page a repo's verdict comes from, as a link


def repo_url(repo: str) -> str:
    """The page's address, the form the checker's share links prefer (shareUrlsFor())."""
    return f"{CHECK}r/{repo}/"


def repo_headline(data: dict, p: dict) -> str:
    """What the repo page and its card say first: the project headline's sentences with the repo's OWNER/NAME for
    the project's name, the form a shared checker link names the repo in. A ready repo's platforms drop out the
    way the project card's do when the longer name would take the headline past two lines (card_headline())."""
    page = build_python315_page
    headline = page.project_headline(data, p).replace(p["name"], p["repo"], 1)
    field = page._outcome_field(data)
    if False not in p[field].values() and len(card_text.wrap(headline, "bold", page.HEAD_SIZE, page.CARD_ROOM)) > 2:
        return f"{p['repo']} installs from wheels on Python {data['python']}"
    return headline


def repo_card(data: dict, p: dict, ranks: dict[str, int] | None = None) -> dict:
    """The repo page's link preview card (build_platform_pages.share_card()): the project card's wording and
    lines (#327), the repo for the project's name and the page's own address. ranks: load_ranks(). Not drawn for
    a repo in NO_CARD."""
    page = build_python315_page
    colour = "freethreaded" if False in p[page._outcome_field(data)].values() else "linux_aarch64"
    return build_platform_pages.share_card(
        repo_url(p["repo"]), f"Python {data['python']}", repo_headline(data, p), page.card_lines(data, p, ranks),
        colour, emphasis=p["repo"],
    )  # fmt: skip


def repo_page(data: dict, p: dict, preview: dict | None = None, ranks: dict[str, int] | None = None) -> str:
    """The repo's page under check/r/OWNER/NAME/: its verdict from the snapshot, what blocks it, how that was
    checked, and the button into the live checker. preview: repo_card() when share_cards.py installed its og.png;
    ranks: load_ranks(), for the lede's blocker names."""
    e = html.escape
    page = build_python315_page
    py, repo = data["python"], p["repo"]
    title = repo_headline(data, p)
    summary = page.project_lines(data, p, ranks)[0]
    url = repo_url(repo)
    check = (
        '<aside class="check-box" aria-label="Run the check live">'
        f'<p><strong>Run it live:</strong> <a href="{ROOT}check/?repo={e(repo, quote=True)}&amp;py={e(py, quote=True)}">'
        f"see which of {e(repo)}'s dependencies lack a wheel for Python {e(py)}, in your browser "
        '<span aria-hidden="true">→</span></a></p>'
        "<p>It checks the repository as it is today, so it can differ from the snapshot below.</p></aside>"
    )
    if False in p[page._outcome_field(data)].values():
        blockers = (
            '<section aria-labelledby="blockers"><h2 id="blockers">What blocks it</h2>'
            f"<p>{'Every package' if p.get('resolved', True) else 'The packages'} uv found no wheel for, each checked "
            "again with <code>pip download --only-binary=:all:</code>."
            + (
                ""
                if p.get("resolved", True)
                else " A version conflict stopped the search before it reached a set of releases that installs, so "
                "there may be more."
            )
            + "</p>"
            + page._blockers_table(data, p)
            + "</section>"
        )
    else:
        blockers = ""
    method = (
        '<section aria-labelledby="method"><h2 id="method">How this was checked</h2>'
        f"<p>Checked as <code>{e(p['install'])}</code>, at <a href=\"{e(page._commit(p), quote=True)}\">{e(repo)}'s commit "
        f"{e(p['sha'][:7])}</a> on GitHub, with <code>uv pip compile --no-build</code> (wheels only) for each platform "
        f'and Python. The <a href="{e(UP(data), quote=True)}">Python {e(py)} projects page</a> has the details, and '
        "every other project.</p>"
        f'<p>Source data: <a href="{ROOT}data/python-{e(py)}-projects.json">data/python-{e(py)}-projects.json</a>.</p>'
        "</section>"
    )
    content = (
        check
        + blockers
        + method
        + f'<p><a href="{e(UP(data), quote=True)}">All {len(data["projects"]):,} projects on Python {e(py)}</a> · '
        f'<a href="{e(page.project_url(p, py), quote=True)}">This repo&rsquo;s project page</a> · '
        f'<a href="{ROOT}platforms/">Wheel coverage by platform</a></p>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{e(build_pages.CSP, quote=True)}">
  <title>{e(title)}</title>
  <meta name="description" content="{e(summary, quote=True)}">
{build_campaigns.og_tags(title, summary, url, preview)}
  <link rel="canonical" href="{e(url, quote=True)}">
{build_campaigns.stylesheets(ROOT)}
  <link rel="icon" href="{ROOT}favicon.svg" type="image/svg+xml">
</head>
<body>
{build_campaigns.site_header(ROOT)}
  <header class="wrap" id="page_content">
    <p class="meta"><a href="{e(UP(data), quote=True)}">{e(f"Popular Python projects on Python {py}")}</a></p>
    <h1>{e(title)}</h1>
    <p class="lede">{e(summary)}</p>
    {page._meta(data)}
  </header>
  <main class="wrap">{content}</main>
{build_campaigns.FOOTER}
</body></html>
"""


def manifest(repos: list[str]) -> bytes:
    """check/r/index.json: every repo with a page, the list site/check/check-logic.mjs loads so a repo's share
    links prefer its page (shareUrlsFor())."""
    return (json.dumps(repos, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def build(data_path: Path, site: Path, coverage: Path | None = None) -> Path:
    """coverage: data/coverage.json, for the download ranks a repo's card and lede name its blockers in, as the
    project cards' (build_python315_page.load_ranks())."""
    data = build_python315_page.load(data_path)  # check() has refused a file of another shape
    page = build_python315_page
    page.load_upstream(data_path.with_name(f"python-{data['python']}-upstream.json"))  # optional, as the 3.15 page
    ranks = page.load_ranks(coverage)
    out = site / "check" / "r"
    out.mkdir(parents=True, exist_ok=True)
    urls: list[str] = []
    repos: list[str] = []
    for p in data["projects"]:  # check() has made sure each repo is a safe OWNER/NAME
        repos.append(p["repo"])
        folder = out / p["repo"]
        folder.mkdir(parents=True, exist_ok=True)
        has = p["repo"] not in page.NO_CARD and (folder / "og.png").is_file()
        own = repo_card(data, p, ranks) if has else None
        (folder / "index.html").write_text(repo_page(data, p, own, ranks), encoding="utf-8")
        urls.append(repo_url(p["repo"]))
    written = out / "index.json"
    written.write_bytes(manifest(repos))
    build_campaigns.add_to_sitemap(site, urls)
    return written


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit("usage: build_repo_cards.py DATA_JSON SITE [COVERAGE_JSON]")
    build(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) == 4 else None)

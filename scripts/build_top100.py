"""The top-100 readiness grid: how many of the 100 most downloaded PyPI packages ship a Python 3.15 wheel on
every native platform, as one image people screenshot and share.

    python scripts/build_top100.py data/coverage.json _site [CARDS]

Draws nothing itself: the grid is a link preview card (card()), drawn by scripts/share_cards.py's cards job from
the same data and installed by the publish job's share_cards.py install step, like the other cards. This script is
the publish step: it checks the drawn card (share_cards.checked, standard library only), publishes it at
/python-3.15/top-100.png, and writes the page /python-3.15/top-100/ listing the packages that aren't ready and
what each is missing, with the grid as its og:image. CARDS is the cards job's output folder (the publish job's
$RUNNER_TEMP/cards); without it the page still publishes, with the site's og.png. Run on every publish, so the
number moves; a scan whose coverage.json can't be read stops the step with a warning in the workflow, and the
previous page stays up.

A package is ready when it has a wheel on every native platform for the newest non-free-threaded Python
(build_badges.py's rule: a `wheel` result, or `bundled`, on each; Pyodide isn't a native platform, so it never
decides a square, and an abi3 or py3 wheel counts, since the scan records it as a wheel).
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

if __package__:  # imported as scripts.build_top100 (the tests, share_cards)
    from . import build_badges, build_campaigns, build_pages, build_platform_pages
else:  # run as python scripts/build_top100.py
    import build_badges
    import build_campaigns
    import build_pages
    import build_platform_pages

BASE = build_pages.BASE_URL
URL = f"{BASE}python-3.15/top-100/"
PAGE = "python-3.15/top-100"
COLUMNS, ROWS = 10, 10  # the grid is the top 100, ten by ten


def load(path: Path) -> dict:
    """coverage.json, checked to be a scan this script understands."""
    scan = json.loads(path.read_text(encoding="utf-8"))
    if scan.get("schema") != build_badges.SCAN_SCHEMA:
        sys.exit(f"build_top100: coverage.json schema {scan.get('schema')!r}, expected {build_badges.SCAN_SCHEMA}")
    return scan


def entries(scan: dict) -> tuple[str, str, list[dict], int]:
    """The newest non-free-threaded Python, the scan's date, and the top 100 packages by download rank: each with
    its canonical name, whether it ships a wheel on every native platform for that Python, and the display names of
    the platforms where it doesn't; and how many native platforms that Python has."""
    python = build_badges.newest_non_free_threaded(scan["targets"])
    indexes = [i for i, t in enumerate(scan["targets"]) if t["python"] == python and t["platform"] != "pyodide"]
    if not indexes:
        sys.exit(f"build_top100: no targets for Python {python}")
    date = str(scan["generated"])[:10]
    top = sorted(scan["packages"], key=lambda p: p["rank"])[: COLUMNS * ROWS]
    out = []
    for p in top:
        name = build_pages.canonical(p["name"])
        if not build_badges.SAFE_NAME.fullmatch(name) or name in {e["name"] for e in out}:
            print(f"::warning::build_top100: skipping {p['name']!r}", file=sys.stderr)
            continue
        if p.get("error"):  # the lookup failed: the badge says "unknown", so this doesn't name platforms either
            out.append({"name": name, "ready": False, "missing": [], "pure": False, "unknown": True})
            continue
        missing = [
            build_pages.PLATFORM_NAMES[scan["targets"][i]["platform"]]
            for i in indexes
            if p["results"][i] not in build_badges.INSTALLABLE
        ]
        pure = bool(p.get("pure"))
        out.append({"name": name, "ready": not missing, "missing": missing, "pure": pure, "unknown": False})
    return python, date, out, len(indexes)


def headline(python: str, count: int, total: int) -> str:
    return f"{count} of the top {total} PyPI packages ship Python {python} wheels"


def card(scan: dict) -> dict:
    """The grid's link preview card (build_platform_pages.share_card(), with the grid itself attached for
    share_cards.py to draw): the headline and the date, the image at python-3.15/top-100.png, not og.png."""
    python, date, found, _total = entries(scan)
    ready = sum(1 for e in found if e["ready"])
    made = build_platform_pages.share_card(
        URL, f"Python {python}", headline(python, ready, len(found)),
        [f"Checked {date}"], "linux_aarch64", emphasis=f"{ready} of the top {len(found)}",
    )  # fmt: skip
    made["image"] = f"{BASE}python-3.15/top-100.png"
    made["grid"] = {"python": python, "date": date, "entries": found}
    return made


def _missing(entry: dict) -> str:
    if entry.get("unknown"):
        return "Couldn't be looked up in this scan"
    names = entry["missing"]
    if len(names) > 3:
        return f"{', '.join(names[:3])} and {len(names) - 3} more"
    return build_pages.join_names(names)


def page(scan: dict, preview: dict | None = None) -> str:
    """The top-100 page: the grid itself, then the packages that aren't ready and what each is missing, each
    linked to its package page. preview is card() when the grid was published, else None (the site's og.png)."""
    e = html.escape
    python, date, found, total = entries(scan)
    ready = sum(1 for e in found if e["ready"])
    title = headline(python, ready, len(found))
    summary = (
        f"{title}, as of the {date} scan. "
        f"A package counts as ready when it ships a wheel on all {total} native platforms; Pyodide isn't counted."
    )
    # As the campaign pages say it: a pure-Python package's one py3 wheel covers every platform, so the count
    # flatters the packages with compiled code, which need a wheel built for each.
    pure = sum(1 for entry in found if entry["ready"] and entry["pure"])
    compiled = [entry for entry in found if not entry["pure"] and not entry["unknown"]]
    compiled_ready = sum(1 for entry in compiled if entry["ready"])
    flatters = (
        f"<p>{pure} of the {ready} are pure Python: their one py3 wheel installs on every platform, so that count "
        f"flatters it. Of the {len(compiled)} with compiled code, {compiled_ready} ship a Python {e(python)} wheel "
        "on every platform.</p>"
        if pure
        else ""
    )
    waiting = [entry for entry in found if not entry["ready"]]
    platforms = [
        build_pages.PLATFORM_NAMES[t["platform"]]
        for t in scan["targets"]
        if t["python"] == python and t["platform"] != "pyodide"
    ]
    if waiting:
        rows = "".join(
            f'<tr><td><a href="{e(BASE, quote=True)}p/{e(entry["name"], quote=True)}/">{e(entry["name"])}</a></td>'
            f"<td>{e(_missing(entry))}</td></tr>"
            for entry in waiting
        )
        table = (
            build_campaigns.table_open(f"Still waiting for a Python {python} wheel", "caption-waiting")
            + "<thead><tr><th scope=\"col\">Package</th><th scope=\"col\">Missing a wheel on</th></tr></thead><tbody>"
            + rows
            + "</tbody></table></div>"
        )
        waiting_section = (
            f'<section aria-labelledby="waiting"><h2 id="waiting">Still waiting</h2>'
            f"<p>{len(waiting)} of the top {len(found)}:</p>{table}</section>"
        )
    else:
        waiting_section = (
            '<section aria-labelledby="waiting"><h2 id="waiting">Still waiting</h2>'
            f"<p>None: all {len(found)} of the top {len(found)} ship a Python {e(python)} wheel on every "
            "platform.</p></section>"
        )
    image = (
        f'<figure class="share-grid"><img src="../top-100.png" alt="{e(title)}" width="1280" height="640"></figure>'
        if preview is not None
        else ""
    )
    content = (
        f"{image}{flatters}{waiting_section}"
        '<section aria-labelledby="method"><h2 id="method">How a square is decided</h2>'
        f"<p>One square per package, green when it ships a wheel on every native platform for Python {e(python)} "
        f"({e(build_pages.join_names(platforms))}), "
        "orange otherwise — the same rule as the wheels badge on each package page. A wheel tagged abi3 or py3 "
        "counts: it installs on every Python it claims. Pyodide isn't counted: its wheels mostly come with Pyodide "
        "itself, not from PyPI. The grid is redrawn on every publish, from the nightly scan.</p>"
        f'<p>Source data: <a href="{e(BASE, quote=True)}data/coverage.json">data/coverage.json</a>.</p></section>'
        f'<p><a href="{e(BASE, quote=True)}python-3.15/">Python {e(python)} projects</a> · '
        f'<a href="{e(BASE, quote=True)}">Search packages</a></p>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{e(build_pages.CSP, quote=True)}">
  <title>{e(title)}</title>
  <meta name="description" content="{e(summary, quote=True)}">
{build_campaigns.og_tags(title, summary, URL, preview)}
  <link rel="canonical" href="{e(URL, quote=True)}">
{build_campaigns.stylesheets("../../")}
  <link rel="icon" href="../../favicon.svg" type="image/svg+xml">
</head>
<body>
{build_campaigns.site_header("../../")}
  <header class="wrap" id="page_content">
    <h1>{e(title)}</h1>
    <p class="lede">{e(summary)}</p>
    <p class="meta">Checked {e(date)}, from the nightly wheelgap scan.</p>
  </header>
  <main class="wrap">{content}</main>
{build_campaigns.FOOTER}
</body></html>
"""


def build(coverage_path: Path, site: Path, drawn: Path | None = None) -> Path:
    """Publish the grid and its page into site. drawn is the cards job's output folder; without a drawn card that
    checks out against this data, the page publishes without the image."""
    if __package__:  # imported as scripts.build_top100: share_cards imports this module for its maker
        from . import share_cards
    else:
        import share_cards

    scan = load(coverage_path)
    made = card(scan)
    out = site / "python-3.15"
    out.mkdir(parents=True, exist_ok=True)
    preview = None
    if drawn is not None:
        try:
            png = share_cards.checked(drawn / PAGE, drawn, made)
        except (OSError, ValueError) as error:
            print(f"::warning::build_top100: not using the top-100 grid ({error}), so the page uses the site's og.png")
        else:
            (out / "top-100.png").write_bytes(png)
            preview = made
    else:
        print("::warning::build_top100: no drawn cards folder, so the page uses the site's og.png")
    folder = out / "top-100"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "index.html"
    path.write_text(page(scan, preview), encoding="utf-8")
    build_campaigns.add_to_sitemap(site, [URL])
    return path


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit("usage: build_top100.py COVERAGE_JSON SITE [CARDS]")
    written = build(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) == 4 else None)
    print(f"top-100: wrote {written}")

"""The top-100 readiness grids: how many of the 100 most downloaded PyPI packages ship a wheel on every native
platform for one Python, as one image people screenshot and share. Python 3.15's at /python-3.15/top-100/, and
free-threaded Python 3.14t's at /platforms/free-threaded/top-100/ (GRIDS).

    python scripts/build_top100.py data/coverage.json _site [CARDS] [--python PYTHON --page PAGE]

--python and --page pick the grid: the Python to draw (a scan target's Python, e.g. 3.14t) and the page's path in the
site; without them it's Python 3.15's. The grid's image is published next to its page's folder, as PAGE.png.

Draws nothing itself: the grid is a link preview card (card()), drawn by scripts/share_cards.py's cards job from
the same data and installed by the publish job's share_cards.py install step, like the other cards. This script is
the publish step: it checks the drawn card (share_cards.checked, standard library only), publishes it at
/PAGE.png, and writes the page /PAGE/ listing the packages that aren't ready and
what each is missing, with the grid as its og:image. CARDS is the cards job's output folder (the publish job's
$RUNNER_TEMP/cards); without it the page still publishes, with the site's og.png. Run on every publish, so the
number moves; a scan whose coverage.json can't be read stops the step with a warning in the workflow, and the
previous page stays up.

A package is ready when it has a wheel on every native platform for the grid's Python (build_badges.py's rule: a
`wheel` result, or `bundled`, on each; Pyodide isn't a native platform, so it never decides a square, and an abi3 or
py3 wheel counts where it installs, since the scan records it as a wheel there: a free-threaded Python can't use abi3).
"""

from __future__ import annotations

import html
import json
import sys
from dataclasses import dataclass
from pathlib import Path

if __package__:  # imported as scripts.build_top100 (the tests, share_cards)
    from . import build_badges, build_campaigns, build_pages, build_platform_pages
else:  # run as python scripts/build_top100.py
    import build_badges
    import build_campaigns
    import build_pages
    import build_platform_pages

BASE = build_pages.BASE_URL
PYTHON = "3.15"  # the version promised by this page, not the newest scan target
PAGE = f"python-{PYTHON}/top-100"
URL = f"{BASE}{PAGE}/"
COLUMNS, ROWS = 10, 10  # the grid is the top 100, ten by ten
# The page each grid belongs to, which its page links back to (from the site's root).
BACK = {
    "python-3.15": "Python 3.15 projects",
    "platforms/free-threaded": "Free-threaded Python: where the top packages stand",
}


@dataclass(frozen=True)
class Grid:
    """One grid: its page's path in the site, and the Python it draws (fixed, so a page's shared links keep saying
    the same Python whatever the scan adds)."""

    page: str
    python: str

    @property
    def url(self) -> str:
        return f"{BASE}{self.page}/"

    @property
    def root(self) -> str:
        """The site's root, relative to the page."""
        return "../" * (self.page.count("/") + 1)

    @property
    def free_threaded(self) -> bool:
        return self.python.endswith("t")

    @property
    def wheel(self) -> str:
        return wheel_name(self.python)


def wheel_name(python: str) -> str:
    """What a ready package ships a wheel for, as the pages say it: "Python 3.15", "free-threaded Python 3.14t"."""
    return f"free-threaded Python {python}" if python.endswith("t") else f"Python {python}"


DEFAULT = Grid(PAGE, PYTHON)
# The grids the publish step builds (scan.yml) and share_cards.py draws a card for, in that order.
GRIDS = (DEFAULT, Grid("platforms/free-threaded/top-100", "3.14t"))


def load(path: Path) -> dict:
    """coverage.json, checked to be a scan this script understands."""
    scan = json.loads(path.read_text(encoding="utf-8"))
    if scan.get("schema") != build_badges.SCAN_SCHEMA:
        sys.exit(f"build_top100: coverage.json schema {scan.get('schema')!r}, expected {build_badges.SCAN_SCHEMA}")
    return scan


def entries(scan: dict, grid: Grid = DEFAULT) -> tuple[str, str, list[dict], int]:
    """The grid's Python version, the scan's date, and the top 100 packages by download rank: each with
    its canonical name, whether it ships a wheel on every native platform for that Python, and the display names of
    the platforms where it doesn't; and how many native platforms that Python has."""
    python = grid.python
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
    return f"{count} of the top {total} PyPI packages ship {wheel_name(python)} wheels"


def card(scan: dict, grid: Grid = DEFAULT) -> dict:
    """The grid's link preview card (build_platform_pages.share_card(), with the grid itself attached for
    share_cards.py to draw): the headline and the date, the image at PAGE.png (python-3.15/top-100.png), not
    og.png."""
    python, date, found, _total = entries(scan, grid)
    ready = sum(1 for e in found if e["ready"])
    if grid.free_threaded:
        eyebrow, colour = "Free-threaded Python", "freethreaded"
    else:
        eyebrow, colour = f"Python {python}", "linux_aarch64"
    made = build_platform_pages.share_card(
        grid.url, eyebrow, headline(python, ready, len(found)),
        [f"Checked {date}"], colour, emphasis=f"{ready} of the top {len(found)}",
    )  # fmt: skip
    made["image"] = f"{BASE}{grid.page}.png"
    made["grid"] = {"python": python, "date": date, "entries": found}
    return made


def _missing(entry: dict) -> str:
    if entry.get("unknown"):
        return "Couldn't be looked up in this scan"
    names = entry["missing"]
    if len(names) > 3:
        return f"{', '.join(names[:3])} and {len(names) - 3} more"
    return build_pages.join_names(names)


def page(scan: dict, preview: dict | None = None, grid: Grid = DEFAULT) -> str:
    """The top-100 page: the grid itself, then the packages that aren't ready and what each is missing, each
    linked to its package page. preview is card() when the grid was published, else None (the site's og.png)."""
    e = html.escape
    python, date, found, total = entries(scan, grid)
    wheel = grid.wheel
    root = grid.root
    ready = sum(1 for e in found if e["ready"])
    title = headline(python, ready, len(found))
    # There's no free-threaded Pyodide, so a free-threaded grid doesn't mention it.
    pyodide = "" if grid.free_threaded else "; Pyodide isn't counted"
    summary = (
        f"{title}, as of the {date} scan. "
        f"A package counts as ready when it ships a wheel on all {total} native platforms{pyodide}."
    )
    # As the campaign pages say it: a pure-Python package's one py3 wheel covers every platform, so the count
    # flatters the packages with compiled code, which need a wheel built for each.
    pure = sum(1 for entry in found if entry["ready"] and entry["pure"])
    compiled = [entry for entry in found if not entry["pure"] and not entry["unknown"]]
    compiled_ready = sum(1 for entry in compiled if entry["ready"])
    flatters = (
        f"<p>{pure} of the {ready} are pure Python: their one py3 wheel installs on every platform, so that count "
        f"flatters it. Of the {len(compiled)} with compiled code, {compiled_ready} ship a {e(wheel)} wheel "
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
            build_campaigns.table_open(f"Still waiting for a {wheel} wheel", "caption-waiting")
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
            f"<p>None: all {len(found)} of the top {len(found)} ship a {e(wheel)} wheel on every "
            "platform.</p></section>"
        )
    image = (
        f'<figure class="share-grid"><img src="../top-100.png" alt="{e(title)}" width="1280" height="640"></figure>'
        if preview is not None
        else ""
    )
    # The badge on each package page is for the newest regular Python, so only a regular grid shares its rule.
    badge = "" if grid.free_threaded else " — the same rule as the wheels badge on each package page"
    if grid.free_threaded:
        tags = (
            "A wheel tagged py3 counts: it installs on every Python. One tagged abi3 doesn't: the free-threaded "
            f"build can't use abi3 wheels, so it needs its own cp{e(python.replace('.', ''))} wheel."
        )
    else:
        tags = (
            "A wheel tagged abi3 or py3 counts: it installs on every Python it claims. Pyodide isn't counted: its "
            "wheels mostly come with Pyodide itself, not from PyPI."
        )
    parent = grid.page.rpartition("/")[0]
    back = (
        f'<a href="{e(BASE, quote=True)}{e(parent, quote=True)}/">{e(BACK[parent])}</a> · ' if parent in BACK else ""
    )
    content = (
        f"{image}{flatters}{waiting_section}"
        '<section aria-labelledby="method"><h2 id="method">How a square is decided</h2>'
        f"<p>One square per package, green when it ships a wheel on every native platform for {e(wheel)} "
        f"({e(build_pages.join_names(platforms))}), "
        f"orange otherwise{badge}. {tags} The grid is redrawn on every publish, from the nightly scan.</p>"
        f'<p>Source data: <a href="{e(BASE, quote=True)}data/coverage.json">data/coverage.json</a>.</p></section>'
        f"<p>{back}"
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
{build_campaigns.og_tags(title, summary, grid.url, preview)}
  <link rel="canonical" href="{e(grid.url, quote=True)}">
{build_campaigns.stylesheets(root)}
  <link rel="icon" href="{root}favicon.svg" type="image/svg+xml">
</head>
<body>
{build_campaigns.site_header(root)}
  <header class="wrap" id="page_content">
    <h1>{e(title)}</h1>
    <p class="lede">{e(summary)}</p>
    <p class="meta">Checked {e(date)}, from the nightly wheelgap scan.</p>
  </header>
  <main class="wrap">{content}</main>
{build_campaigns.FOOTER}
</body></html>
"""


def build(coverage_path: Path, site: Path, drawn: Path | None = None, grid: Grid = DEFAULT) -> Path:
    """Publish the grid and its page into site. drawn is the cards job's output folder; without a drawn card that
    checks out against this data, the page publishes without the image."""
    if __package__:  # imported as scripts.build_top100: share_cards imports this module for its maker
        from . import share_cards
    else:
        import share_cards

    scan = load(coverage_path)
    made = card(scan, grid)
    folder = site / grid.page
    out = folder.parent
    out.mkdir(parents=True, exist_ok=True)
    preview = None
    if drawn is not None:
        try:
            png = share_cards.checked(drawn / grid.page, drawn, made)
        except (OSError, ValueError) as error:
            print(f"::warning::build_top100: not using the {grid.page} grid ({error}), so the page uses the site's og.png")
        else:
            (out / f"{folder.name}.png").write_bytes(png)
            preview = made
    else:
        print("::warning::build_top100: no drawn cards folder, so the page uses the site's og.png")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "index.html"
    path.write_text(page(scan, preview, grid), encoding="utf-8")
    build_campaigns.add_to_sitemap(site, [grid.url])
    return path


USAGE = "usage: build_top100.py COVERAGE_JSON SITE [CARDS] [--python PYTHON --page PAGE]"


def parse(argv: list[str]) -> tuple[list[str], Grid]:
    """The positional arguments, and the grid --python and --page pick (both or neither; Python 3.15's without)."""
    args = list(argv)
    options: dict[str, str] = {}
    for flag in ("--python", "--page"):
        if flag in args:
            at = args.index(flag)
            if at + 1 >= len(args):
                sys.exit(f"build_top100: {flag} needs a value")
            options[flag] = args[at + 1]
            del args[at : at + 2]
    if len(options) == 1:
        sys.exit("build_top100: give --python and --page together")
    if len(args) not in (2, 3):
        sys.exit(USAGE)
    if not options:
        return args, DEFAULT
    page_path = options["--page"]
    if not page_path or page_path.startswith("/") or {"", ".", ".."} & set(page_path.split("/")):
        sys.exit(f"build_top100: --page {page_path!r} isn't a folder in the site")
    return args, Grid(page_path, options["--python"])


if __name__ == "__main__":
    positional, chosen = parse(sys.argv[1:])
    written = build(
        Path(positional[0]), Path(positional[1]), Path(positional[2]) if len(positional) == 3 else None, chosen
    )
    print(f"top-100: wrote {written}")

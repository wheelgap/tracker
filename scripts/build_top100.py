"""The top-100 readiness grids: how many of the 100 most downloaded PyPI packages ship a wheel on every native
platform for one Python (or on one platform), as one image people screenshot and share. Python 3.15's at
/python-3.15/top-100/, free-threaded Python 3.14t's at /platforms/free-threaded/top-100/, and Windows on ARM's, for
Python 3.15, at /platforms/windows-arm/top-100/ (GRIDS).

    python scripts/build_top100.py data/coverage.json _site [CARDS] [--python PYTHON --page PAGE [--platform KEY]]

--python and --page pick the grid: the Python to draw (a scan target's Python, e.g. 3.14t) and the page's path in
the site; --platform (a scan platform, e.g. win-arm64) draws that one platform instead of every native one. Without
them it's Python 3.15's. The grid's image is published next to its page's folder, as PAGE.png.

Draws nothing itself: the grid is a link preview card (card()), drawn by scripts/share_cards.py's cards job from
the same data and installed by the publish job's share_cards.py install step, like the other cards. This script is
the publish step: it checks the drawn card (share_cards.checked, standard library only), publishes it at
/PAGE.png, and writes the page /PAGE/ listing the packages that aren't ready and
what each is missing, with the grid as its og:image. CARDS is the cards job's output folder (the publish job's
$RUNNER_TEMP/cards); without it the page still publishes, with the site's og.png. Run on every publish, so the
number moves; a scan whose coverage.json can't be read stops the step with a warning in the workflow, and the
previous page stays up.

A package is ready when it has a wheel on every native platform (or the grid's one) for the grid's Python
(build_badges.py's rule: a
`wheel` result, or `bundled`, on each; Pyodide isn't a native platform, so it never decides a square, and an abi3
or py3 wheel counts where it installs, since the scan records it as a wheel there: a free-threaded Python can't use
abi3).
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
    "platforms/windows-arm": "Windows on ARM: where the top Python packages stand",
}
# What a one-platform grid's headline calls its platform, where that isn't build_pages.PLATFORM_NAMES' name, and the
# colour its card names (share_cards.COLOURS; the grid itself is drawn green and orange).
PLATFORM_WORDS = {"win-arm64": "Windows on ARM"}
PLATFORM_COLOURS = {"win-arm64": "win_arm64"}


@dataclass(frozen=True)
class Grid:
    """One grid: its page's path in the site, the Python it draws (fixed, so a page's shared links keep saying the
    same Python whatever the scan adds) and the one platform it draws, if not every native one."""

    page: str
    python: str
    platform: str | None = None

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
    def a_wheel(self) -> str:
        """The same for one package: "a Python 3.15 wheel", "a Windows on ARM wheel for Python 3.15"."""
        if self.platform:
            return f"a {platform_words(self.platform)} wheel for {wheel_name(self.python)}"
        return f"a {wheel_name(self.python)} wheel"

    @property
    def everywhere(self) -> str:
        """Where a ready package has it, after a_wheel: on every platform, unless the grid is of one platform."""
        return "" if self.platform else " on every platform"


def wheel_name(python: str) -> str:
    """What a ready package ships a wheel for, as the pages say it: "Python 3.15", "free-threaded Python 3.14t"."""
    return f"free-threaded Python {python}" if python.endswith("t") else f"Python {python}"


def platform_words(platform: str) -> str:
    return PLATFORM_WORDS.get(platform) or build_pages.PLATFORM_NAMES[platform]


def wheels_name(python: str, platform: str | None = None) -> str:
    """What a ready package ships, as the headline says it: "Python 3.15 wheels", "free-threaded Python 3.14t
    wheels", "Windows on ARM wheels for Python 3.15"."""
    if platform:
        return f"{platform_words(platform)} wheels for {wheel_name(python)}"
    return f"{wheel_name(python)} wheels"


DEFAULT = Grid(PAGE, PYTHON)
# The grids the publish step builds (scan.yml) and share_cards.py draws a card for, in that order.
GRIDS = (
    DEFAULT,
    Grid("platforms/free-threaded/top-100", "3.14t"),
    Grid("platforms/windows-arm/top-100", "3.15", "win-arm64"),
)


def load(path: Path) -> dict:
    """coverage.json, checked to be a scan this script understands."""
    scan = json.loads(path.read_text(encoding="utf-8"))
    if scan.get("schema") != build_badges.SCAN_SCHEMA:
        sys.exit(f"build_top100: coverage.json schema {scan.get('schema')!r}, expected {build_badges.SCAN_SCHEMA}")
    return scan


def _indexes(scan: dict, grid: Grid) -> list[int]:
    """The scan targets a grid's squares are decided on."""
    return [
        i
        for i, t in enumerate(scan["targets"])
        if t["python"] == grid.python
        and t["platform"] != "pyodide"
        and (grid.platform is None or t["platform"] == grid.platform)
    ]


def entries(scan: dict, grid: Grid = DEFAULT) -> tuple[str, str, list[dict], int]:
    """The grid's Python version, the scan's date, and the top 100 packages by download rank: each with
    its canonical name, whether it ships a wheel on every native platform for that Python (or the grid's one
    platform), and the display names of the platforms where it doesn't; and how many platforms that is."""
    python = grid.python
    indexes = _indexes(scan, grid)
    if not indexes:
        where = f" on {grid.platform}" if grid.platform else ""
        sys.exit(f"build_top100: no targets for Python {python}{where}")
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


def headline(python: str, count: int, total: int, platform: str | None = None) -> str:
    return f"{count} of the top {total} PyPI packages ship {wheels_name(python, platform)}"


def card(scan: dict, grid: Grid = DEFAULT) -> dict:
    """The grid's link preview card (build_platform_pages.share_card(), with the grid itself attached for
    share_cards.py to draw): the headline and the date, the image at PAGE.png (python-3.15/top-100.png), not
    og.png."""
    python, date, found, _total = entries(scan, grid)
    ready = sum(1 for e in found if e["ready"])
    if grid.platform:
        eyebrow, colour = platform_words(grid.platform), PLATFORM_COLOURS.get(grid.platform, "linux_aarch64")
    elif grid.free_threaded:
        eyebrow, colour = "Free-threaded Python", "freethreaded"
    else:
        eyebrow, colour = f"Python {python}", "linux_aarch64"
    made = build_platform_pages.share_card(
        grid.url, eyebrow, headline(python, ready, len(found), grid.platform),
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
    a_wheel, everywhere = grid.a_wheel, grid.everywhere
    root = grid.root
    ready = sum(1 for e in found if e["ready"])
    title = headline(python, ready, len(found), grid.platform)
    if grid.platform:
        rule = (
            f"A package counts as ready when it ships a wheel that installs on "
            f"{build_pages.PLATFORM_NAMES[grid.platform]} with {wheel_name(python)}."
        )
    else:
        # There's no free-threaded Pyodide, so a free-threaded grid doesn't mention it.
        pyodide = "" if grid.free_threaded else "; Pyodide isn't counted"
        rule = f"A package counts as ready when it ships a wheel on all {total} native platforms{pyodide}."
    summary = f"{title}, as of the {date} scan. {rule}"
    # As the campaign pages say it: a pure-Python package's one py3 wheel covers every platform, so the count
    # flatters the packages with compiled code, which need a wheel built for each.
    pure = sum(1 for entry in found if entry["ready"] and entry["pure"])
    compiled = [entry for entry in found if not entry["pure"] and not entry["unknown"]]
    compiled_ready = sum(1 for entry in compiled if entry["ready"])
    flatters = (
        f"<p>{pure} of the {ready} are pure Python: their one py3 wheel installs on every platform, so that count "
        f"flatters it. Of the {len(compiled)} with compiled code, {compiled_ready} ship {e(a_wheel)}{everywhere}.</p>"
        if pure
        else ""
    )
    waiting = [entry for entry in found if not entry["ready"]]
    targets = [scan["targets"][i] for i in _indexes(scan, grid)]
    platforms = [build_pages.PLATFORM_NAMES[t["platform"]] for t in targets]
    if grid.platform:
        # One platform: say what the scan found there instead (builds from source, can't install), since every
        # waiting package is missing the same one.
        at = _indexes(scan, grid)[0]
        results = {build_pages.canonical(p["name"]): p["results"][at] for p in scan["packages"]}
        column = f"On {platforms[0]}"

        def found_text(entry: dict) -> str:
            if entry.get("unknown"):
                return _missing(entry)
            result = results.get(entry["name"])
            return build_pages.STATUS_TEXT.get(result, "unknown")
    else:
        column = "Missing a wheel on"
        found_text = _missing
    if waiting:
        rows = "".join(
            f'<tr><td><a href="{e(BASE, quote=True)}p/{e(entry["name"], quote=True)}/">{e(entry["name"])}</a></td>'
            f"<td>{e(found_text(entry))}</td></tr>"
            for entry in waiting
        )
        table = (
            build_campaigns.table_open(f"Still waiting for {a_wheel}", "caption-waiting")
            + f'<thead><tr><th scope="col">Package</th><th scope="col">{e(column)}</th></tr></thead><tbody>'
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
            f"<p>None: all {len(found)} of the top {len(found)} ship {e(a_wheel)}{everywhere}.</p></section>"
        )
    image = (
        f'<figure class="share-grid"><img src="../top-100.png" alt="{e(title)}" width="1280" height="640"></figure>'
        if preview is not None
        else ""
    )
    # The badge on each package page is for the newest regular Python on every platform, so only a grid of those
    # shares its rule.
    badge = "" if grid.free_threaded or grid.platform else " — the same rule as the wheels badge on each package page"
    if grid.platform and not grid.free_threaded:
        tags = "A wheel tagged abi3 or py3 counts: it installs on every Python it claims."
    elif grid.free_threaded:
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
    if grid.platform:
        green = f"it ships a wheel for {e(platforms[0])} on {e(wheel_name(python))}"
    else:
        green = (
            f"it ships a wheel on every native platform for {e(wheel_name(python))} "
            f"({e(build_pages.join_names(platforms))})"
        )
    content = (
        f"{image}{flatters}{waiting_section}"
        '<section aria-labelledby="method"><h2 id="method">How a square is decided</h2>'
        f"<p>One square per package, green when {green}, "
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


def _fill_link_slot(path: Path, content: str) -> None:
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    before, start, remainder = text.partition("<!-- top-100:start -->")
    _, end, after = remainder.partition("<!-- top-100:end -->")
    if start and end:
        path.write_text(before + start + content + end + after, encoding="utf-8")


def _link_from_published_pages(site: Path, grid: dict | None) -> None:
    """Fill the optional links only after publishing the top-100 page."""
    projects = site / "python-3.15" / "index.html"
    link = '<a href="top-100/">Top 100 PyPI packages on Python 3.15</a>'
    if grid is not None:
        alt = html.escape(grid["headline"], quote=True)
        figure = (
            '<figure class="share-grid"><a href="top-100/">'
            f'<img src="top-100.png" alt="{alt}" width="1280" height="640">'
            '</a></figure>'
        )
    else:
        figure = f"<p>{link}</p>"
    _fill_link_slot(projects, figure)
    links = (' · <a href="python-3.15/">Python 3.15 projects</a>'
             if projects.is_file() else "")
    links += ' · <a href="python-3.15/top-100/">Top 100 PyPI packages on Python 3.15</a>'
    _fill_link_slot(site / "index.html", links)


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
    if grid == DEFAULT:  # the Python 3.15 grid: the free-threaded and Windows on ARM ones link from their own pages
        _link_from_published_pages(site, preview)
    build_campaigns.add_to_sitemap(site, [grid.url])
    return path


USAGE = "usage: build_top100.py COVERAGE_JSON SITE [CARDS] [--python PYTHON --page PAGE [--platform KEY]]"


def parse(argv: list[str]) -> tuple[list[str], Grid]:
    """The positional arguments, and the grid --python and --page pick (both or neither; Python 3.15's without),
    with --platform's one platform if given."""
    args = list(argv)
    options: dict[str, str] = {}
    for flag in ("--python", "--page", "--platform"):
        if flag in args:
            at = args.index(flag)
            if at + 1 >= len(args):
                sys.exit(f"build_top100: {flag} needs a value")
            options[flag] = args[at + 1]
            del args[at : at + 2]
    if ("--python" in options) != ("--page" in options):
        sys.exit("build_top100: give --python and --page together")
    platform = options.get("--platform")
    if platform is not None and (platform not in build_pages.PLATFORM_NAMES or platform == "pyodide"):
        sys.exit(f"build_top100: --platform {platform!r} isn't a native platform of the scan")
    if len(args) not in (2, 3):
        sys.exit(USAGE)
    if "--python" not in options:
        if platform is not None:
            sys.exit("build_top100: --platform needs --python and --page")
        return args, DEFAULT
    page_path = options["--page"]
    if not page_path or page_path.startswith("/") or {"", ".", ".."} & set(page_path.split("/")):
        sys.exit(f"build_top100: --page {page_path!r} isn't a folder in the site")
    return args, Grid(page_path, options["--python"], platform)


if __name__ == "__main__":
    positional, chosen = parse(sys.argv[1:])
    written = build(
        Path(positional[0]), Path(positional[1]), Path(positional[2]) if len(positional) == 3 else None, chosen
    )
    print(f"top-100: wrote {written}")

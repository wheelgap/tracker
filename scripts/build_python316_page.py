"""Publish a first look at Python 3.16 (#326) from data/python-3.16.json (scripts/scan_python316.py): which of the top
PyPI packages with compiled wheels already ship wheels for it, per platform, while it's still a pre-release.

    python3 scripts/build_python316_page.py data/python-3.16.json _site
    python3 scripts/build_python316_page.py --check data/python-3.16.json

Writes <site>/python-3.16/index.html and adds it to <site>/sitemap.xml, so run it after build_pages.py, which writes the
sitemap and the package pages the lists link. Plain HTML, no JavaScript, under the site's usual CSP; every value from
the file is escaped. --check exits 1 with the problems if the file hasn't exactly the shape scan_python316.py writes: it
comes from a job that runs third-party code, so the commit job checks it (standard library only) before committing it.
A file that fails the check stops the build with an error, so the publish step can warn and leave the page out.
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

if __package__:  # imported as scripts.build_python316_page (the tests)
    from . import build_campaigns, build_pages
else:
    import build_campaigns
    import build_pages

URL = f"{build_pages.BASE_URL}python-3.16/"
ROOT = "../"
TITLE = "Python 3.16 wheels: a first look"
MAX_BYTES = 1_000_000
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}")
VERSION = re.compile(r"[0-9][0-9A-Za-z.+!-]{0,60}")
RELEASE = re.compile(r"3\.16\.\d+(?:(?:a|b|rc)\d+)?")
KINDS = ("cp316", "abi3", "any", "none")
KEYS = {"schema", "generated", "python", "wheelgap", "top", "platforms", "glibc", "musl", "macos", "releases", "packages", "failed"}  # fmt: skip
PACKAGE_KEYS = {"rank", "name", "version", "results", "uploaded"}
PILL = {
    "cp316": '<span class="status s-wheel" title="A wheel built for Python 3.16">✓ cp316</span>',
    "abi3": '<span class="status s-wheel" title="A stable-ABI wheel, which installs on Python 3.16">✓ abi3</span>',
    "any": '<span class="status s-wheel" title="A wheel with no Python ABI tag, which installs on any Python 3">✓ any</span>',
    "none": '<span class="status s-source" title="No wheel for Python 3.16 here">✗ none</span>',
}  # fmt: skip
STAGES = {"a": "alpha", "b": "beta", "rc": "release candidate"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")  # fmt: skip


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def check(data: object) -> list[str]:
    """What's wrong with the file's shape, or [] if it's exactly what scan_python316.py writes."""
    if not isinstance(data, dict):
        return ["not a JSON object"]
    problems = []
    if set(data) != KEYS:
        problems.append(f"keys aren't {sorted(KEYS)}")
    if data.get("schema") != 1:
        problems.append("schema isn't 1")
    if data.get("python") != "3.16":
        problems.append("python isn't 3.16")
    if not (isinstance(data.get("generated"), str) and DATE.fullmatch(data["generated"])):
        problems.append("generated isn't a YYYY-MM-DD date")
    for key in ("wheelgap", "glibc", "musl", "macos"):
        if not (isinstance(data.get(key), str) and VERSION.fullmatch(data[key])):
            problems.append(f"{key} isn't a version")
    if not (_count(data.get("top")) and 0 < data["top"] <= 500):
        problems.append("top isn't a count up to 500")
    platforms = data.get("platforms")
    if not (
        isinstance(platforms, list)
        and platforms
        and len(set(platforms)) == len(platforms)
        and all(p in build_pages.PLATFORM_NAMES and p != "pyodide" for p in platforms)
    ):
        return problems + ["platforms isn't a list of the tracker's platforms"]
    releases = data.get("releases")
    if not (
        isinstance(releases, list)
        and all(
            isinstance(r, dict) and set(r) == {"version", "date"} and isinstance(r["version"], str)
            and RELEASE.fullmatch(r["version"]) and isinstance(r["date"], str) and DATE.fullmatch(r["date"])
            for r in releases
        )
        and [r["date"] for r in releases] == sorted(r["date"] for r in releases)
    ):  # fmt: skip
        problems.append("releases isn't a list of 3.16 versions and dates, oldest first")
    failed = data.get("failed")
    if not (isinstance(failed, list) and all(isinstance(n, str) and NAME.fullmatch(n) for n in failed)):
        problems.append("failed isn't a list of package names")
    packages = data.get("packages")
    if not (isinstance(packages, list) and len(packages) <= 500):
        return problems + ["packages isn't a list"]
    for i, p in enumerate(packages):
        at = f"packages[{i}]"
        if not (isinstance(p, dict) and set(p) == PACKAGE_KEYS):
            problems.append(f"{at} hasn't the keys {sorted(PACKAGE_KEYS)}")
            continue
        if not (_count(p["rank"]) and p["rank"] > 0):
            problems.append(f"{at}.rank isn't a rank")
        if not (isinstance(p["name"], str) and NAME.fullmatch(p["name"])):
            problems.append(f"{at}.name isn't a package name")
        if not (isinstance(p["version"], str) and VERSION.fullmatch(p["version"])):
            problems.append(f"{at}.version isn't a version")
        results = p["results"]
        if not (isinstance(results, dict) and list(results) == platforms and all(v in KINDS for v in results.values())):
            problems.append(f"{at}.results isn't one of {', '.join(KINDS)} per platform")
            continue
        uploaded = p["uploaded"]
        if ("cp316" in results.values()) != (isinstance(uploaded, str) and bool(DATE.fullmatch(uploaded))) or not (
            uploaded is None or isinstance(uploaded, str)
        ):
            problems.append(f"{at}.uploaded isn't the date of its cp316 wheel (null without one)")
    if len({str(p.get("name")).lower() for p in packages if isinstance(p, dict)}) != len(packages):
        problems.append("a package is listed twice")
    return problems


def load(path: Path) -> dict:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_BYTES:
            sys.exit(f"build_python316_page: {path}: over {MAX_BYTES:,} bytes")
        data = json.loads(raw)
    except (OSError, ValueError) as error:
        sys.exit(f"build_python316_page: {path}: {error}")
    if problems := check(data):
        sys.exit(f"build_python316_page: {path}: " + "; ".join(problems[:5]))
    return data


def _date(when: str) -> str:
    year, month, day = (int(x) for x in when.split("-"))
    return f"{day} {MONTHS[month - 1]} {year}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def stage(data: dict) -> str:
    """What the newest 3.16 release is: "alpha", "beta", "release candidate", "final", or "pre-release" when
    python.org's list wasn't available."""
    if not data["releases"]:
        return "pre-release"
    version = data["releases"][-1]["version"]
    m = re.search(r"(a|b|rc)\d+$", version)
    return STAGES[m[1]] if m else "final"


def groups(data: dict) -> dict[str, list[dict]]:
    """The packages in four groups, each in the scan's download order: "cp316" (a wheel built for 3.16 on at least one
    platform), "everywhere" (no cp316 wheel, but a wheel that installs on 3.16, abi3 or with no ABI tag, on every
    platform), "some" (such a wheel on some platforms) and "none" (no wheel for 3.16 anywhere)."""
    out: dict[str, list[dict]] = {"cp316": [], "everywhere": [], "some": [], "none": []}
    for p in sorted(data["packages"], key=lambda p: p["rank"]):
        kinds = set(p["results"].values())
        if "cp316" in kinds:
            out["cp316"].append(p)
        elif "none" not in kinds:
            out["everywhere"].append(p)
        elif kinds != {"none"}:
            out["some"].append(p)
        else:
            out["none"].append(p)
    return out


def headline(data: dict) -> str:
    n, k = len(data["packages"]), len(groups(data)["cp316"])
    if not k:
        return f"None of the {n:,} top packages with compiled wheels ships a wheel built for Python 3.16 yet"
    return f"{k:,} of the {n:,} top packages with compiled wheels already {'ships' if k == 1 else 'ship'} wheels built for Python 3.16"


def lede(data: dict) -> str:
    g, n = groups(data), len(data["packages"])
    where = _plural(len(data["platforms"]), "platform", "platforms")
    if data["releases"]:
        newest = data["releases"][-1]
        status = f"Python 3.16 is in {stage(data)}: {newest['version']} came out on {_date(newest['date'])}. "
        if stage(data) == "final":
            status = f"Python {newest['version']} came out on {_date(newest['date'])}. "
    else:
        status = ""
    k = len(g["cp316"])
    built = (
        "none ships a wheel built for 3.16 (cp316) in its latest release yet"
        if not k
        else f"{k:,} {'ships' if k == 1 else 'ship'} a wheel built for 3.16 (cp316) in the latest release"
    )
    return (
        f"{status}Of the {n:,} most downloaded PyPI packages with compiled wheels, {built}. "
        f"{'Of the others, ' if k else ''}{len(g['everywhere']):,} install on it from wheels anyway on all {where} the "
        f"tracker checks, from stable-ABI (abi3) wheels or wheels with no Python ABI tag, and {len(g['some']):,} on "
        f"some of them. The other {len(g['none']):,} have no wheel for 3.16 on any of them."
    )


def _package(p: dict, pages: frozenset[str]) -> str:
    e = html.escape
    key = build_pages.canonical(p["name"])
    name = f"<code>{e(p['name'])}</code>"
    if key in pages:
        name = f'<a href="{ROOT}p/{e(key, quote=True)}/">{name}</a>'
    return name


def _uploaded(data: dict, p: dict) -> str:
    """When its newest cp316 wheel was uploaded, and the newest 3.16 release out the day before: the file doesn't say
    which alpha it was built for."""
    if not p["uploaded"]:
        return "–"
    before = [r for r in data["releases"] if r["date"] < p["uploaded"]]
    after = f"<br><small>after {html.escape(before[-1]['version'])} came out</small>" if before else ""
    return f"{html.escape(_date(p['uploaded']))}{after}"


def _table(data: dict, rows: list[dict], caption: str, caption_id: str, pages: frozenset[str], uploaded: bool) -> str:
    e = html.escape
    heads = "".join(f'<th scope="col">{e(build_pages.PLATFORM_NAMES[t])}</th>' for t in data["platforms"])
    body = "".join(
        f'<tr><th scope="row">{_package(p, pages)} <span class="ver">{e(p["version"])}</span></th>'
        + "".join(f"<td>{PILL[p['results'][t]]}</td>" for t in data["platforms"])
        + (f"<td>{_uploaded(data, p)}</td>" if uploaded else "")
        + "</tr>"
        for p in rows
    )
    return (
        build_campaigns.table_open(caption, caption_id)
        + f'<thead><tr><th scope="col">Package</th>{heads}'
        + ('<th scope="col">Newest cp316 wheel uploaded</th>' if uploaded else "")
        + f"</tr></thead><tbody>{body}</tbody></table></div>"
    )


def page(data: dict, pages: frozenset[str] = frozenset()) -> str:
    """pages: the packages with a page of their own on the site (<site>/p/NAME/), to link."""
    e = html.escape
    g = groups(data)
    summary = lede(data)
    content = '<section aria-labelledby="built"><h2 id="built">Wheels built for Python 3.16</h2>'
    if g["cp316"]:
        content += (
            "<p>These have a cp316 wheel on at least one platform. While 3.16 is a pre-release its ABI can still change, "
            "so a wheel built for one alpha may not load on the next: the last column says when the newest one was "
            "uploaded, and which 3.16 release was out by then.</p>"
            + _table(data, g["cp316"], "Packages with a wheel built for Python 3.16", "caption-cp316", pages, True)
        )
    else:
        content += "<p>No package here has a wheel built for Python 3.16 (cp316) in its latest release yet.</p>"
    content += "</section>"
    covered = g["everywhere"] + g["some"]
    content += '<section aria-labelledby="covered"><h2 id="covered">Installing from other wheels</h2>'
    if covered:
        content += (
            "<p>No wheel built for 3.16, but one that installs on it: a stable-ABI (abi3) wheel, which a newer CPython "
            "loads too, or a wheel with no Python ABI tag (a tool that ships its own binary, such as ruff). Where it "
            "says none, pip has no wheel to use there.</p>"
            + _table(data, covered, "Packages that install on Python 3.16 from abi3 or ABI-free wheels", "caption-covered", pages, False)
        )
    else:
        content += "<p>None of the others has an abi3 or ABI-free wheel either.</p>"
    content += "</section>"
    if g["none"]:
        names = ", ".join(_package(p, pages) for p in g["none"])
        content += (
            f'<section aria-labelledby="waiting"><h2 id="waiting">No Python 3.16 wheel yet</h2>'
            f"<p>{len(g['none']):,} packages, most downloaded first, with no wheel for 3.16 on any platform here: pip "
            f"would have to build them from source, or can't install them. {names}.</p></section>"
        )
    failed = ""
    if data["failed"]:
        failed = (
            f" PyPI didn't answer for {_plural(len(data['failed']), 'package', 'packages')} on the day, so "
            f"{'it is' if len(data['failed']) == 1 else 'they are'} left out: {e(', '.join(data['failed']))}."
        )
    content += (
        '<section aria-labelledby="method"><h2 id="method">How this was checked</h2>'
        f"<p>The {data['top']:,} most downloaded packages in the tracker's nightly scan that ship compiled wheels "
        "(pure-Python packages install on any Python anyway). For each, the files of its latest release on PyPI, the "
        f"one pip installs, are matched against CPython 3.16 (not free-threaded) on each platform with wheelgap "
        f"{e(data['wheelgap'])}'s tag rules: Linux with glibc {e(data['glibc'])}, Alpine with musl {e(data['musl'])} "
        f"and macOS {e(data['macos'])} or newer. Pre-releases of the packages aren't counted, as pip doesn't take them "
        "unless asked. A wheel's file name says which Python it is for, not which alpha it was built against, so the "
        "page gives its upload date instead. Refreshed by the nightly scan." + failed + "</p>"
        f'<p>Source data: <a href="{ROOT}data/python-3.16.json">data/python-3.16.json</a>. For your own project, '
        "<code>uvx wheelgap requirements.txt -p 3.16</code> answers the same question.</p></section>"
        f'<p><a href="{ROOT}python-3.15/">Popular Python projects on Python 3.15</a> · '
        f'<a href="{ROOT}platforms/">Wheel coverage by platform</a></p>'
    )
    meta = f'<p class="meta">Checked on {e(_date(data["generated"]))}.'
    if stage(data) != "final":
        meta += " Python 3.16 is still a pre-release, so expect this to change."
    meta += "</p>"
    title = headline(data)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="{e(build_pages.CSP, quote=True)}">
  <title>{e(TITLE)}</title>
  <meta name="description" content="{e(summary, quote=True)}">
{build_campaigns.og_tags(TITLE, summary, URL, None)}
  <link rel="canonical" href="{e(URL, quote=True)}">
{build_campaigns.stylesheets(ROOT)}
  <link rel="icon" href="{ROOT}favicon.svg" type="image/svg+xml">
</head>
<body>
{build_campaigns.site_header(ROOT)}
  <header class="wrap" id="page_content">
    <h1>{e(title)}</h1>
    <p class="lede">{e(summary)}</p>
    {meta}
  </header>
  <main class="wrap">{content}</main>
{build_campaigns.FOOTER}
</body></html>
"""


def build(data_path: Path, site: Path) -> Path:
    data = load(data_path)
    out = site / "python-3.16"
    out.mkdir(parents=True, exist_ok=True)
    names = {build_pages.canonical(p["name"]) for p in data["packages"]}
    pages = frozenset(n for n in names if (site / "p" / n / "index.html").is_file())
    path = out / "index.html"
    path.write_text(page(data, pages), encoding="utf-8")
    build_campaigns.add_to_sitemap(site, [URL])
    return path


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        load(Path(sys.argv[2]))
        print(f"python-3.16: {sys.argv[2]} is fine")
    elif len(sys.argv) == 3:
        print(f"python-3.16: wrote {build(Path(sys.argv[1]), Path(sys.argv[2]))}")
    else:
        sys.exit("usage: build_python316_page.py DATA_JSON SITE | --check DATA_JSON")

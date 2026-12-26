"""Publish the Python 3.15 projects page from data/python-3.15-projects.json: for the most-starred Python projects on
GitHub, whether uv can install each one from prebuilt wheels on Python 3.15, as it can on Python 3.13, and if not,
which package stops it and whether a release with the wheel is already out.

    python3 scripts/build_python315_page.py data/python-3.15-projects.json _site [data/coverage.json]

Writes <site>/python-3.15/index.html, its changes feed (<site>/python-3.15/feed.xml, from data/python-3.15-changes.json
when there is one), the most-wanted Python 3.15 wheels (<site>/python-3.15/most-wanted/: the packages
with no 3.15 wheel in any release yet, by the projects they block, apart from those a newer release already fixes), and
a page of its own for each project (<site>/python-3.15/p/OWNER/NAME/, its row's status and blockers, to share), and adds
them to <site>/sitemap.xml, so run it after build_pages.py, which writes the sitemap and the package pages the lists
link. With data/coverage.json, each project's card and share text name its most downloaded blockers first.
Plain HTML, no JavaScript, under the site's usual CSP; every value from the file is escaped. The file is
a dated snapshot, checked by hand (see "How this was checked" on the page): nothing here fetches or reruns it. A file
that fails check() stops with an error, so the publish step can warn and leave the page out.
"""

from __future__ import annotations

import datetime
import html
import json
import re
import string
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, urlencode

if __package__:  # imported as scripts.build_python315_page (the tests)
    from . import build_campaigns, build_pages, build_platform_pages, card_text
else:
    import build_campaigns
    import build_pages
    import build_platform_pages
    import card_text

BASE = build_pages.BASE_URL
URL = f"{BASE}python-3.15/"
WANTED_URL = f"{URL}most-wanted/"
FEED_URL = f"{URL}feed.xml"
ROOT = "../"
TITLE = "Popular Python projects on Python 3.15"
TARGETS = ("linux-x86_64", "macos-arm64", "win-amd64")
PLATFORM_SEARCH_TERMS = {
    "linux-aarch64": "aarch64 OR arm64",
    "musl-x86_64": "musllinux OR alpine",
    "musl-aarch64": "musllinux OR alpine",
    "win-arm64": 'win_arm64 OR "windows arm"',
}
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
SHA = re.compile(r"[0-9a-f]{40}")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}")
VERSION = re.compile(r"[0-9][0-9A-Za-z.+!-]{0,60}")
WHY = {
    "not_wheels_before": "doesn't install from wheels alone on Python 3.13 or 3.14 either",
    "lockfile": "installs from a committed lockfile",
    "not_software": "a list, book, course or data, not software to install",
    "no_input": "no dependency file at the root that this check reads",
}
# The upstream issues behind the waiting packages, data/python-3.15-upstream.json (#314): a package name to
# {upstream, url, state, checked} — where the Python 3.15 wheel work is happening, linked from the page. Empty when
# the file wasn't loaded, so a page builds exactly as before without it (the tests build from small hand-made data).
UPSTREAM: dict[str, dict] = {}
# The waiting packages' GitHub repositories, from the same file's "repos" (canonical name -> OWNER/NAME, read from each
# package's PyPI project_urls by scripts/python315_repos.py), for an "ask upstream" search where no issue is known (#343).
REPOS: dict[str, str] = {}
# An entry's upstream (OWNER/NAME#N) and url, which must be that issue or pull request on GitHub and nothing else.
UPSTREAM_NAME = re.compile(rf"({REPO.pattern})#([1-9][0-9]{{0,9}})")
UPSTREAM_URL = re.compile(rf"https://github\.com/({REPO.pattern})/(issues|pull)/([1-9][0-9]{{0,9}})")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")  # fmt: skip
CHECK = build_platform_pages.check_box(ROOT, "py=3.15", "Python 3.15", "uvx wheelgap requirements.txt -p 3.15")
SHORT = {"linux-x86_64": "Linux", "macos-arm64": "macOS", "win-amd64": "Windows"}  # on the cards and in the posts


AREAS = {
    "ai": "AI and ML",
    "web": "Web",
    "data": "Data",
    "devtools": "Developer tools",
    "other": "Other",
}


def safe_repo(repo: object) -> bool:
    """OWNER/NAME as the project pages' folders and links use it: REPO, and neither part "." or ".." (GitHub allows
    neither), so a page can only ever be written inside python-3.15/p/."""
    return isinstance(repo, str) and bool(REPO.fullmatch(repo)) and not {".", ".."} & set(repo.split("/"))


# A GitHub user or organization name: letters, digits and hyphens, up to 39 characters (older ones, such as dukpy's
# amol-, may end in a hyphen).
GITHUB_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
# github.com/OWNER/NAME as a package's project_urls give it, with anything after (/tree/main, .git, #readme).
GITHUB_URL = re.compile(r"https?://(?:www\.)?github\.com/([^/?#]+)/([^/?#]+?)(?:\.git)?(?:[/?#].*)?", re.ASCII)
# Top-level github.com paths that are site pages, not a user or organization (wheelgap's pypi._GITHUB_RESERVED_PATHS).
GITHUB_RESERVED = frozenset({
    "about", "apps", "collections", "contact", "enterprise", "explore", "features", "join", "login", "marketplace",
    "notifications", "orgs", "pricing", "readme", "search", "security", "settings", "signup", "site", "sponsors",
    "topics", "trending", "users",
})  # fmt: skip
# project_urls labels that name the source repository, normalised as PEP 753 does, in order of preference. Download
# last: TensorFlow and onnxruntime link their repository only as github.com/OWNER/NAME/tags there.
SOURCE_LABELS = ("source", "sourcecode", "repository", "code", "github", "homepage", "download")
LABEL_DROP = str.maketrans("", "", string.punctuation + string.whitespace)


def github_repo(project_urls: object, home_page: object = None) -> str | None:
    """OWNER/NAME of the package's github.com repository, from the first project_urls entry (then home_page) under a
    source label (SOURCE_LABELS) that is a github.com repository URL; None when none is. site/check/check-logic.mjs's
    githubRepo() follows the same rule (tests/ask_upstream_cases.json checks both)."""
    by_label: dict[str, list[str]] = {}
    if isinstance(project_urls, dict):
        for label, url in project_urls.items():
            if isinstance(label, str) and isinstance(url, str):
                by_label.setdefault(label.translate(LABEL_DROP).lower(), []).append(url.strip())
    if isinstance(home_page, str):
        by_label.setdefault("homepage", []).append(home_page.strip())
    for label in SOURCE_LABELS:
        for url in by_label.get(label, []):
            if not (url.isascii() and url.isprintable() and " " not in url and (m := GITHUB_URL.fullmatch(url))):
                continue
            owner, name = m[1], m[2]
            if GITHUB_OWNER.fullmatch(owner) and owner.lower() not in GITHUB_RESERVED and safe_repo(f"{owner}/{name}"):
                return f"{owner}/{name}"
    return None


def issue_search_url(repo: str, python: str, platforms: tuple[str, ...] | list[str] = ()) -> str:
    """Search platform terms for an older-Python platform gap, or the Python version for a new Python gap."""
    terms = list(dict.fromkeys(
        PLATFORM_SEARCH_TERMS[platform]
        for platform in platforms
        if python.removesuffix("t") != "3.15" and platform in PLATFORM_SEARCH_TERMS
    ))
    search = f'is:issue state:open {" OR ".join(terms)}' if terms else f'is:issue state:open "{python}"'
    return f"https://github.com/{repo}/issues?q=" + quote(search, safe="")

def _check_box(data: dict) -> str:
    """Link to the project checker with this page's Python selected."""
    python = data["python"]
    return build_platform_pages.check_box(
        ROOT,
        f"py={python}",
        f"Python {python}",
        f"uvx wheelgap requirements.txt -p {python}",
    )

OUTCOME_FIELDS = {
    "3.15": "py315",
    "3.14t": "py314t",
}

def _outcome_field(data: dict) -> str:
    """Return the project result field for the selected Python target"""
    return OUTCOME_FIELDS[data["python"]]

def _page_slug(data: dict) -> str:
    """The output directory and share-card identity."""
    return f"python-{data['python']}"

def _page_url(data: dict) -> str:
    """The publi URL of this Python compatibility page."""
    return f"{BASE}{_page_slug(data)}/"

def check(data: object) -> list[str]:
    """What's wrong with the file's shape, or [] if the page can be built from it."""
    problems: list[str] = []
    if not isinstance(data, dict):
        return ["not a JSON object"]
    python = data.get("python")
    field = OUTCOME_FIELDS.get(python) if isinstance(python, str) else None
    if field is None:
        problems.append("python isn't a supported page target")
        field = "py315"
    for key in ("generated", "python_released"):
        if not (isinstance(data.get(key), str) and DATE.fullmatch(data[key])):
            problems.append(f"{key} isn't a YYYY-MM-DD date")
    if not (
        isinstance(data.get("baselines"), list)
        and data["baselines"]
        and all(isinstance(v, str) and VERSION.fullmatch(v) for v in data["baselines"])
    ):
        problems.append("baselines isn't a list of versions")
    for key in ("python", "uv", "wheelgap", "glibc", "macos"):
        if not (isinstance(data.get(key), str) and VERSION.fullmatch(data[key])):
            problems.append(f"{key} isn't a version")
    if data.get("targets") != list(TARGETS):
        problems.append(f"targets isn't {list(TARGETS)}")
    for key in ("candidates", "candidates_python", "candidates_other"):
        if not (isinstance(data.get(key), int) and data[key] >= 0):
            problems.append(f"{key} isn't a count")
    projects = data.get("projects")
    if not (isinstance(projects, list) and projects):
        return problems + ["projects isn't a non-empty list"]
    # Older snapshots predate areas. A tagged snapshot cannot silently omit rows.
    tagged = any(isinstance(p, dict) and "area" in p for p in projects)
    for i, p in enumerate(projects):
        where = f"projects[{i}]"
        if not isinstance(p, dict):
            problems.append(f"{where} isn't an object")
            continue
        if not safe_repo(p.get("repo")):
            problems.append(f"{where}.repo isn't OWNER/NAME")
        if not (isinstance(p.get("sha"), str) and SHA.fullmatch(p["sha"])):
            problems.append(f"{where}.sha isn't a commit")
        if not (isinstance(p.get("stars"), int) and p["stars"] >= 0):
            problems.append(f"{where}.stars isn't a count")
        if not (isinstance(p.get("name"), str) and 0 < len(p["name"]) <= 100):
            problems.append(f"{where}.name isn't a short string")
        if "downloads_last_month" in p and not (
            isinstance(p["downloads_last_month"], int) and p["downloads_last_month"] >= 0
        ):
            problems.append(f"{where}.downloads_last_month isn't a count")
        if not (isinstance(p.get("install"), str) and 0 < len(p["install"]) <= 200):
            problems.append(f"{where}.install isn't a short string")
        if tagged and p.get("area") not in tuple(AREAS):
            problems.append(f"{where}.area isn't a known project area")
        py = p.get(field)
        # Per target: true (wheels on 3.15), false (wheels on an earlier Python, not on 3.15) or null (no wheels-only
        # install there on the earlier Pythons either, so not counted on that target).
        if not (
            isinstance(py, dict)
            and set(py) == set(TARGETS)
            and all(v is None or isinstance(v, bool) for v in py.values())
            and any(v is not None for v in py.values())
        ):
            problems.append(f"{where}.{field} isn't a true, false or a null per target, with at least one counted")
            continue
        gap = p.get("with_gap_wheels")
        if gap is not None and not (isinstance(gap, list) and gap and set(gap) <= {t for t, ok in py.items() if ok is False}):
            problems.append(f"{where}.with_gap_wheels isn't a list of targets that fail")
        if "resolved" in p and not isinstance(p["resolved"], bool):
            problems.append(f"{where}.resolved isn't true or false")
        blockers = p.get("blockers")
        if not isinstance(blockers, list):
            problems.append(f"{where}.blockers isn't a list")
            continue
        if (False in py.values()) != bool(blockers):
            problems.append(f"{where} must have blockers if and only if a target fails")
        failing = {t for t, ok in py.items() if ok is False}
        for j, b in enumerate(blockers):
            at = f"{where}.blockers[{j}]"
            if not isinstance(b, dict):
                problems.append(f"{at} isn't an object")
                continue
            if not (isinstance(b.get("package"), str) and NAME.fullmatch(b["package"])):
                problems.append(f"{at}.package isn't a package name")
            for key in ("version", "fixed_in"):
                value = b.get(key)
                if not (value is None or (isinstance(value, str) and VERSION.fullmatch(value))):
                    problems.append(f"{at}.{key} isn't a version or null")
            if b.get("version") is None:
                problems.append(f"{at}.version is missing")
            if not (b.get("has_sdist") is None or isinstance(b.get("has_sdist"), bool)):
                problems.append(f"{at}.has_sdist isn't true, false or null")
            targets = b.get("targets")
            if not (isinstance(targets, list) and targets and set(targets) <= failing):
                problems.append(f"{at}.targets isn't a list of the targets that fail")
            if "requires_python" in b and not (isinstance(b["requires_python"], str) and 0 < len(b["requires_python"]) <= 100):
                problems.append(f"{at}.requires_python isn't a short string")
            if "note" in b and not (isinstance(b["note"], str) and len(b["note"]) <= 300):
                problems.append(f"{at}.note isn't a short string")
        named = {t for b in blockers if isinstance(b, dict) and isinstance(b.get("targets"), list) for t in b["targets"]}
        if failing - named:
            problems.append(f"{where}: no blocker named for {', '.join(sorted(failing - named))}")
    # GitHub's names ignore case, and so may the disk the project pages are written to.
    if len({str(p.get("repo")).lower() for p in projects if isinstance(p, dict)}) != len(projects):
        problems.append("a project is listed twice")
    left = data.get("not_counted")
    if not isinstance(left, list):
        problems.append("not_counted isn't a list")
    else:
        for i, n in enumerate(left):
            if not (
                isinstance(n, dict)
                and safe_repo(n.get("repo"))
                and isinstance(n.get("stars"), int)
                and n.get("why") in WHY
            ):
                problems.append(f"not_counted[{i}] isn't a repo, stars and a known reason")
    if "previous" in data:
        prev = data["previous"]
        if not isinstance(prev, dict):
            problems.append("previous isn't a snapshot object")
        elif "previous" in prev:
            problems.append("previous cannot contain a nested previous snapshot")
        else:
            problems.extend(f"previous.{p}" for p in check(prev))
    return problems


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        sys.exit(f"build_python315_page: {path}: {error}")
    if problems := check(data):
        sys.exit(f"build_python315_page: {path}: " + "; ".join(problems[:5]))
    return data


def check_upstream(data: object) -> list[str]:
    """What's wrong with data/python-3.15-upstream.json's shape, or [] if the page can link its packages."""
    problems: list[str] = []
    if not isinstance(data, dict):
        return ["not a JSON object"]
    if data.get("schema") != 1:
        problems.append("schema isn't 1")
    if not (isinstance(data.get("generated"), str) and DATE.fullmatch(data["generated"])):
        problems.append("generated isn't a YYYY-MM-DD date")
    packages = data.get("packages")
    if not isinstance(packages, dict):
        return problems + ["packages isn't an object"]
    for name, entry in packages.items():
        at = f"packages[{name}]"
        if not NAME.fullmatch(name or ""):
            problems.append(f"{at} isn't a package name")
            continue
        if not isinstance(entry, dict):
            problems.append(f"{at} isn't an object")
            continue
        upstream, url = entry.get("upstream"), entry.get("url")
        if not (isinstance(upstream, str) and (named := UPSTREAM_NAME.fullmatch(upstream)) and safe_repo(named[1])):
            problems.append(f"{at}.upstream isn't an OWNER/NAME#number")
        elif not (isinstance(url, str) and (linked := UPSTREAM_URL.fullmatch(url))):
            problems.append(f"{at}.url isn't https://github.com/OWNER/NAME/issues/N or .../pull/N")
        elif (linked[1].lower(), linked[3]) != (named[1].lower(), named[2]):
            problems.append(f"{at}.url isn't the issue or pull request upstream names")
        if entry.get("state") not in ("open", "closed"):
            problems.append(f"{at}.state isn't open or closed")
        if not (isinstance(entry.get("checked"), str) and DATE.fullmatch(entry["checked"])):
            problems.append(f"{at}.checked isn't a YYYY-MM-DD date")
        if "note" in entry and not (isinstance(entry["note"], str) and len(entry["note"]) <= 200):
            problems.append(f"{at}.note isn't a short string")
    none_found = data.get("none_found")
    if not (isinstance(none_found, list) and all(isinstance(n, str) and NAME.fullmatch(n) for n in none_found)):
        problems.append("none_found isn't a list of package names")
    repos = data.get("repos", {})
    if not isinstance(repos, dict):
        problems.append("repos isn't an object")
    else:
        for name, repo in repos.items():
            if not (NAME.fullmatch(name or "") and build_pages.canonical(name) == name):
                problems.append(f"repos[{name}] isn't a canonical package name")
            elif not (isinstance(repo, str) and GITHUB_OWNER.fullmatch(repo.split("/")[0]) and safe_repo(repo)):
                problems.append(f"repos[{name}] isn't a GitHub OWNER/NAME")
    return problems


def load_upstream(path: Path) -> dict[str, dict]:
    """Fill UPSTREAM from the file; {} when there is no file, so a build without it changes nothing. The links are
    extra: a file that can't be read or fails check_upstream() prints a warning and the page builds without them
    (the tests check the committed file, so a bad one is caught before it gets here).

    The page reads the global rather than taking it as a parameter because the render helpers (_way_out, _blocker,
    _packages_tables) are called from many places that all answer the same question: where is this package's 3.15
    wheel work upstream?"""
    global UPSTREAM, REPOS
    UPSTREAM, REPOS = {}, {}
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"::warning::build_python315_page: {path}: {error}; no upstream links", file=sys.stderr)
        return {}
    if problems := check_upstream(data):
        print(f"::warning::build_python315_page: {path}: {'; '.join(problems[:5])}; no upstream links", file=sys.stderr)
        return {}
    UPSTREAM, REPOS = data["packages"], data.get("repos", {})
    return UPSTREAM


def _date(when: str) -> str:
    """2026-10-09 as 9 October 2026."""
    year, month, day = (int(x) for x in when.split("-"))
    return f"{day} {MONTHS[month - 1]} {year}"


def _weeks(start: str, end: str) -> int:
    from datetime import date

    return (date.fromisoformat(end) - date.fromisoformat(start)).days // 7


def _words(n: int) -> str:
    """A small count as a word, to start a sentence with."""
    words = ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve")
    return words[n] if 0 <= n < len(words) else f"{n:,}"


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _refused(b: dict) -> bool:
    """pip can't install this release at all on 3.15: no source to build, or its Requires-Python leaves 3.15 out."""
    return b["has_sdist"] is False or bool(b.get("requires_python"))


def blocked(data: dict) -> list[dict]:
    field = _outcome_field(data)
    return [p for p in data["projects"] if False in p[field].values()]


def pins_only(p: dict) -> bool:
    """Every package in the way has a release with the wheel, and with those allowed it resolved (resolved: the search
    for every blocker reached a working set; false when a pin conflict stopped it first): only pins keep it out."""
    return p.get("resolved", True) and all(b["fixed_in"] for b in p["blockers"])


def numbers(data: dict) -> dict[str, int]:
    """The page's and the card's counts, worked out once."""
    out = blocked(data)
    field = _outcome_field(data)
    return {
        "projects": len(data["projects"]),
        "blocked": len(out),
        "everywhere": sum(all(v is False for v in p[field].values()) for p in out),
        "bump": sum(pins_only(p) for p in out),
        "fails": sum(any(_refused(b) for b in p["blockers"]) for p in out),
    }


# What a blocked project is waiting on, per blocker (blocker_kind()): a missing Python 3.15 wheel nobody has
# released yet ("wheel", the most-wanted list), a newer release that already fixes it but that the project's pins keep
# out ("pin"), or a new release that allows Python 3.15 at all, or the project's own ("release").
OWN = re.compile(r"pip install ([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==")


def own_package(p: dict) -> str:
    """The project's own package, by canonical name: NAME in "pip install NAME==VERSION" (checked as its users install
    it), or the repository's name for one checked from its own pyproject.toml ("pip install ."); "" otherwise."""
    if m := OWN.match(p["install"]):
        return build_pages.canonical(m[1])
    if p["install"].startswith("pip install ."):
        return build_pages.canonical(p["repo"].split("/")[1])
    return ""


def blocker_kind(p: dict, b: dict) -> str:
    """"wheel", "pin" or "release" (see above). Only "wheel" is a package's wheel that the project is waiting on."""
    if build_pages.canonical(b["package"]) == own_package(p):
        return "release"  # TensorFlow waiting on tensorflow is the project itself, not a package in its way
    if b["fixed_in"]:
        return "pin"
    if b.get("requires_python"):
        return "release"  # no release allows Python 3.15 yet: a metadata change, not a wheel
    return "wheel"


def _where_blocks(p: dict, b: dict, field: str) -> set[str]:
    """The platforms where this blocker keeps this project out: its targets that the project fails on."""
    return {t for t in b["targets"] if p[field].get(t) is False} or set(b["targets"])


def package_rows(data: dict, kind: str) -> list[dict]:
    """The packages blocking projects in the way blocker_kind() calls `kind`, each with the projects it blocks (each
    once, however many platforms or spellings), their combined stars and known monthly PyPI downloads, and the
    platforms it blocks them on. Sorted by projects blocked, then combined stars, then name."""
    field = _outcome_field(data)
    by_package: dict[str, list[tuple[dict, dict]]] = {}
    for project in blocked(data):
        for blocker in project["blockers"]:
            if blocker_kind(project, blocker) == kind:
                by_package.setdefault(build_pages.canonical(blocker["package"]), []).append((project, blocker))
    rows = []
    for key, entries in by_package.items():
        unique = {project["repo"].lower(): project for project, _ in entries}
        projects = sorted(unique.values(), key=lambda p: (-p["stars"], p["repo"].lower()))
        reported = [p["downloads_last_month"] for p in projects if "downloads_last_month" in p]
        where = set().union(*(_where_blocks(p, b, field) for p, b in entries))
        rows.append({
            "key": key, "name": entries[0][1]["package"], "projects": projects, "entries": entries, "field": field,
            "stars": sum(p["stars"] for p in projects),
            "downloads": sum(reported) if reported else None, "reported": len(reported),
            "platforms": [t for t in TARGETS if t in where],
        })  # fmt: skip
    return sorted(rows, key=lambda row: (-len(row["projects"]), -row["stars"], row["key"]))


def wanted_packages(data: dict) -> list[dict]:
    """The most-wanted Python 3.15 wheels: packages with no release with the wheel yet, by the projects they block."""
    return package_rows(data, "wheel")


def top_blocker(data: dict) -> tuple[str, int]:
    """The missing wheel that blocks the most projects (wanted_packages()), and how many; ("", 0) if none."""
    rows = wanted_packages(data)
    return (rows[0]["name"], len(rows[0]["projects"])) if rows else ("", 0)


def best_known(data: dict, most: int = 4) -> list[str]:
    """The blocked projects most installed from PyPI last month (pypistats.org), by name: the ones to name first."""
    known = [p for p in blocked(data) if p.get("downloads_last_month")]
    known.sort(key=lambda p: (-p["downloads_last_month"], p["repo"].lower()))
    return [p["name"] for p in known[:most]]


def _earlier(data: dict) -> str:
    return " or ".join(data["baselines"])


def lede(data: dict) -> str:
    n = numbers(data)
    weeks = _weeks(data["python_released"], data["generated"])
    names = best_known(data)
    if data["python"] == "3.14t":
        examples = (
            f", including {_join(names)}"
            if names else ""
        )

        return (
            f"Of GitHub's most-starred Python projects, "
            f"{n['projects']:,} install from prebuilt wheels on regular Python 3.14. "
            f"On free-threaded Python 3.14t, "
            f"{n['blocked']:,} cannot install from wheels alone{examples}. "
            f"Without compatible wheels, some dependencies need to be built from source; "
            f"for {n['fails']:,} of these projects, at least one dependency "
            f"has no source distribution or excludes 3.14t through Requires-Python. "
            f"For {n['bump']:,} of the {n['blocked']:,} blocked projects, "
            f"every blocking package already has a compatible wheel in a newer release, "
            f"but dependency constraints prevent using it."
        )
    return (
        f"Of GitHub's most-starred Python projects, {n['projects']:,} install from prebuilt wheels on Python "
        f"{_earlier(data)}. {_words(weeks)} weeks after Python {data['python']} came out, {n['blocked']:,} of them "
        f"still can't on {data['python']}" + (f", {_join(names)} among them" if names else "") + ": pip has to build "
        f"packages from source first, and for {n['fails']:,} of them pip can't install a package in the way at all (no source to "
        f"build, or a Requires-Python that leaves 3.15 out), so the install fails. For {n['bump']:,} of the {n['blocked']:,}, every package in the way already has a release with the "
        "wheel, and version pins keep it out."
    )

def card(data: dict, previous: dict | None = None, changes: list[dict] | None = None) -> dict:
    """The page's link preview card, using the same numbers as the page."""
    n = numbers(data)
    name, many = top_blocker(data)
    names = best_known(data)

    if data["python"] == "3.14t":
        eyebrow = "Free-threaded Python 3.14t"
        first_line = "Compared with regular Python 3.14"
    else:
        eyebrow = f"Python {data['python']}"
        first_line = (
            f"Including {_join(names)}"
            if names
            else f"{_weeks(data['python_released'], data['generated'])} "
                 f"weeks after Python {data['python']} came out"
        )

    lines = [
        first_line,
        f"{n['bump']:,} just need newer pins" + (f" · {name} alone blocks {many:,}" if many else ""),
    ]
    prev = previous if previous is not None else (data.get("previous") if isinstance(data.get("previous"), dict) else None)
    fixed_count = len(snapshot_diff(prev, data, changes)["fixed"])
    if fixed_count > 0:
        lines.append(f"{fixed_count:,} fixed since launch")

    return build_platform_pages.share_card(
        _page_url(data),
        eyebrow,
        f"{n['blocked']:,} of {n['projects']:,} popular Python projects still can't install from wheels",
        lines,
        "freethreaded",
        emphasis=f"{n['blocked']:,} of {n['projects']:,}",
    )

def _commit(p: dict) -> str:
    return f"https://github.com/{p['repo']}/tree/{p['sha']}"


def _repo(p: dict, prefix: str = "") -> str:
    """A project in the tables: its name links its own page, and the short commit the commit checked on GitHub."""
    e = html.escape
    return (
        f'<a href="{prefix}p/{e(p["repo"], quote=True)}/">{e(p["repo"])}</a> '
        f'<a class="ver" href="{e(_commit(p), quote=True)}" aria-label="{e(p["repo"], quote=True)} on GitHub at the '
        f'commit checked">{e(p["sha"][:7])}</a>'
    )


def _cell(p: dict, target: str, field: str) -> str:
    """The site's status pills (style.css's .status): wheels; a build from source; or, when a package blocking it on
    this target has no source release either, a failed install. A dash where it isn't counted: no wheels-only install
    there on the earlier Pythons either."""
    if p[field][target] is None:
        return '<td><span class="status s-none" title="Not counted: no wheels-only install here on earlier Pythons">–</span></td>'
    if p[field][target]:
        return '<td><span class="status s-wheel">✓ wheels</span></td>'
    if any(_refused(b) and target in b["targets"] for b in p["blockers"]):
        return '<td><span class="status s-missing">✗ fails</span></td>'
    return '<td><span class="status s-source">✗ builds</span></td>'


def _upstream(b: dict, python: str = "3.15") -> str:
    """The ' (ask upstream: OWNER/NAME#NNN)' link when the waiting package's 3.15 work has a known home upstream (#314),
    else ' (ask upstream)' to a search of its GitHub repository's open issues for "3.15" (#343), so a reader can +1 the
    issue that's there or, from GitHub's own button on that page, open one. Never a prefilled new issue. Nothing for a
    package with no known GitHub repository, or with a fixed_in release (that needs a newer pin, not a maintainer)."""
    if python != "3.15" or b.get("fixed_in"):
        return ""
    e = html.escape
    if python == "3.15" and (entry := UPSTREAM.get(b["package"])):
        return f' (<a href="{e(entry["url"], quote=True)}">ask upstream: {e(entry["upstream"])}</a>)'
    if repo := REPOS.get(build_pages.canonical(b["package"])):
        return f' (<a href="{e(issue_search_url(repo, python), quote=True)}">ask upstream</a>)'
    return ""



def _way_out(b: dict, python: str = "3.15") -> str:
    e = html.escape
    if b.get("requires_python"):
        if b["fixed_in"]:
            return f"{e(b['package'])} {e(b['fixed_in'])} allows Python {e(python)}"
        return f"Waiting on {e(b['package'])} to allow Python {e(python)}{_upstream(b, python)}"
    if b["fixed_in"]:
        return f"{e(b['package'])} {e(b['fixed_in'])} has the wheel"
    return f"Waiting on {e(b['package'])}: no Python {e(python)} wheel yet{_upstream(b, python)}"

def _blocker(b: dict, python: str) -> str:
    e = html.escape
    text = f"<code>{e(b['package'])}</code> {e(b['version'])}"
    if b.get("requires_python"):
        text += f" <small>(Requires-Python {e(b['requires_python'])}: pip won't install it on {e(python)})</small>"
    elif b["has_sdist"] is False:
        text += " <small>(no source release)</small>"
    if b.get("note"):
        text += f"<br><small>{e(b['note'])}</small>"
    return text


SHOWN = 4  # blockers listed per project in the table; the data file has them all


def _order(p: dict) -> list[dict]:
    """A project's blockers in the order they're listed: those pip can't install at all first (they decide ✗ fails),
    then those with no release with the wheel yet."""
    return sorted(p["blockers"], key=lambda b: (not _refused(b), b["fixed_in"] is not None))


def _shown(p: dict) -> tuple[list[dict], int]:
    """A project's blockers to list in its row, and how many more."""
    order = _order(p)
    return order[:SHOWN], max(0, len(order) - SHOWN)


def with_gap_wheels(data: dict) -> list[dict]:
    """The blocked projects that install from wheels on some failing targets once wheelgap's gap wheels are added."""
    return [p for p in blocked(data) if p.get("with_gap_wheels")]


def _gap_note(p: dict) -> str:
    where = _join([html.escape(build_pages.PLATFORM_NAMES[t]) for t in p["with_gap_wheels"]])
    return (
        f'<br><strong>Installs today on {where}</strong> with <a href="/wheels/">wheelgap\'s gap wheels</a>: '
        "<code>uvx wheelgap --fix</code> prints the line to add"
    )


def _blocked_table(data: dict, prefix: str = "") -> str:
    field = _outcome_field(data)
    rows = []
    for p in sorted(blocked(data), key=lambda p: -p["stars"]):
        cells = "".join(_cell(p, t, field) for t in TARGETS)
        shown, more = _shown(p)
        extra = f"<br><small>and {more:,} more</small>" if more else ""
        rows.append(
            f'<tr><th scope="row">{_repo(p, prefix)}</th><td>{p["stars"]:,}</td>'
            f"<td>{'<br>'.join(_blocker(b, data["python"]) for b in shown)}{extra}</td>{cells}"
            f"<td>{'<br>'.join(_way_out(b, data["python"]) for b in shown)}{_gap_note(p) if p.get('with_gap_wheels') else ''}</td></tr>"
        )
    heads = "".join(f'<th scope="col">{html.escape(build_pages.PLATFORM_NAMES[t])}</th>' for t in TARGETS)
    return (
        build_campaigns.table_open(
            f"Projects that can't install from wheels on Python {data['python']}",
            "caption-blocked",
        )
        + '<thead><tr><th scope="col">Project</th><th scope="col">Stars</th><th scope="col">Blocked by</th>'
        + heads
        + '<th scope="col">Way out </th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _download_total(row: dict) -> str:
    """The blocked projects' monthly PyPI downloads, and how many of them the data has a count for."""
    total = row["downloads"]
    if total is None:
        return "Unknown"
    count = len(row["projects"])
    coverage = f" ({row['reported']} of {count} projects)" if row["reported"] < count else ""
    return f"{total:,}{coverage}"


def _package_cell(row: dict, root: str, pages: frozenset[str], wanted_link: bool = False) -> str:
    """The package's name, linked to its own most-wanted page where it has one (wanted_link: from the most-wanted
    page), else to its page on the site where it has one, and the platforms it blocks the projects on when that isn't
    all three."""
    e = html.escape
    name = f"<code>{e(row['name'])}</code>"
    if wanted_link:
        name = f'<a href="{e(row["key"], quote=True)}/">{name}</a>'
    elif row["key"] in pages:
        name = f'<a href="{e(root, quote=True)}p/{e(row["key"], quote=True)}/">{name}</a>'
    if len(row["platforms"]) < len(TARGETS):
        name += f"<br><small>on {_join([e(build_pages.PLATFORM_NAMES[t]) for t in row['platforms']])} only</small>"
    return name


def _project_links(row: dict, prefix: str) -> str:
    e = html.escape
    return ", ".join(f'<a href="{prefix}{e(p["repo"], quote=True)}/">{e(p["repo"])}</a>' for p in row["projects"])


def _pin_status(row: dict, python: str = "3.15") -> str:
    e = html.escape
    blockers = [b for _, b in row["entries"]]
    releases = sorted({b["fixed_in"] for b in blockers})
    which = _join([e(v) for v in releases])
    if all(b.get("requires_python") for b in blockers):
        return f"{which} allows Python {python}"
    return f"From {which}: pins keep these projects on older releases" if len(releases) == 1 else f"In {which}, depending on the project"


def _release_status(row: dict, python: str = "3.15") -> str:
    e = html.escape
    reasons = []
    for p, b in row["entries"]:
        if build_pages.canonical(b["package"]) == own_package(p):
            why = f"The project's own release, {e(b['version'])}: " + (
                f"its Requires-Python {e(b['requires_python'])} leaves {e(python)} out" if b.get("requires_python") else f"no Python {e(python)} wheel yet"
            )
        else:
            why = f"No release allows Python {e(python)} yet (Requires-Python {e(b['requires_python'])})"
        if why not in reasons:
            reasons.append(why + _upstream(b, python))
    return "<br>".join(reasons)


def _packages_tables(data: dict, prefix: str, root: str, pages: frozenset[str], heading: str,
                     wanted_link: bool = False) -> str:
    """The packages behind the blocked projects, in three lists: the missing wheels (most-wanted), the ones a newer
    release already fixes, and the releases that don't allow Python 3.15 or are the project's own. `prefix` leads to
    the project pages, `root` to the site's root (for the package pages that exist: `pages`), `heading` is h2 or h3.
    `wanted_link`: the missing wheels' names link their own most-wanted page (the most-wanted page itself), rather
    than their package page."""
    e = html.escape
    py = e(data["python"])
    wanted, pins, releases = package_rows(data, "wheel"), package_rows(data, "pin"), package_rows(data, "release")
    out = f'<{heading} id="wanted">Missing Python {py} wheels</{heading}>'
    if wanted:
        rows = "".join(
            f'<tr><th scope="row">{_package_cell(row, root, pages, wanted_link)}</th><td>{len(row["projects"]):,}</td>'
            f'<td>{row["stars"]:,}</td><td>{_download_total(row)}</td><td>{_project_links(row, prefix)}</td>'
            f'<td>No: waiting on its maintainers{next((u for _, b in row["entries"] if (u := _upstream(b, data["python"]))), "")}</td></tr>'
            for row in wanted
        )
        out += (
            f"<p>No release of these has a Python {py} wheel yet. Each project counts once per package, on whichever "
            "of the three platforms the package blocks it; sorted by projects blocked, then their combined stars.</p>"
            + build_campaigns.table_open(f"Missing Python {py} wheels, by the projects they block", "caption-packages")
            + '<thead><tr><th scope="col">Package</th><th scope="col">Projects</th><th scope="col">Combined GitHub stars</th>'
            '<th scope="col">Monthly PyPI downloads of the blocked projects</th><th scope="col">Which projects</th>'
            f'<th scope="col">Has a Python {py} wheel?</th></tr></thead><tbody>'
            + rows + "</tbody></table></div>"
        )
    else:
        out += f"<p>No popular project here is waiting on a missing Python {py} wheel.</p>"
    if pins:
        rows = "".join(
            f'<tr><th scope="row">{_package_cell(row, root, pages)}</th><td>{len(row["projects"]):,}</td>'
            f'<td>{_project_links(row, prefix)}</td><td>{_pin_status(row, data["python"])}</td></tr>'
            for row in pins
        )
        out += (
            f'<{heading} id="pins">Already fixed upstream, but these projects pin an older release</{heading}>'
            f"<p>A newer release of each of these already installs on Python {py}; a pin, in the project or in one of "
            "its dependencies, keeps it on the old one.</p>"
            + build_campaigns.table_open("Already fixed upstream, but these projects pin an older release", "caption-pins")
            + '<thead><tr><th scope="col">Package</th><th scope="col">Projects</th><th scope="col">Which projects</th>'
            '<th scope="col">Fixed in</th></tr></thead><tbody>'
            + rows + "</tbody></table></div>"
        )
    if releases:
        rows = "".join(
            f'<tr><th scope="row">{_package_cell(row, root, pages)}</th><td>{len(row["projects"]):,}</td>'
            f'<td>{_project_links(row, prefix)}</td><td>{_release_status(row, data["python"])}</td></tr>'
            for row in releases
        )
        out += (
            f'<{heading} id="releases">Waiting on a release, not a wheel</{heading}>'
            f"<p>Releases whose Requires-Python leaves Python {py} out, and projects waiting on their own release.</p>"
            + build_campaigns.table_open("Waiting on a release, not a wheel", "caption-releases")
            + '<thead><tr><th scope="col">Package</th><th scope="col">Projects</th><th scope="col">Which projects</th>'
            '<th scope="col">Why</th></tr></thead><tbody>'
            + rows + "</tbody></table></div>"
        )
    return out


def _wanted_headline(data: dict, ranked: list[dict]) -> str:
    if not ranked:
        return f"No popular project is waiting on a missing Python {data['python']} wheel in this snapshot"
    first = ranked[0]
    count = len(first["projects"])
    return f"{first['name']} is blocking {_plural(count, 'popular project', 'popular projects')} on Python {data['python']}"


def most_wanted_card(data: dict) -> dict:
    """The most-wanted page's link preview card: the missing wheel that blocks the most projects, and which."""
    ranked = wanted_packages(data)
    lines = []
    if ranked:
        first = ranked[0]
        names = [p["name"] for p in first["projects"]]
        if len(names) > 3:
            names = names[:3] + [f"{len(names) - 3:,} more"]
        lines = [f"{first['stars']:,} combined GitHub stars", f"Including {_join(names)}"]
    return build_platform_pages.share_card(
        f"{_page_url(data)}most-wanted/", "Most-wanted wheels", _wanted_headline(data, ranked), lines, "freethreaded"
    )


def most_wanted_page(data: dict, preview: dict | None = None, pages: frozenset[str] = frozenset()) -> str:
    """pages: the packages with a page of their own on the site (<site>/p/NAME/), to link."""
    content = (
        _packages_tables(data, "../p/", "../../", pages, "h2", wanted_link=True)
        + f'<p><a href="../">All Python {data["python"]} projects</a> · <a href="../#method">How the projects were checked</a></p>'
    )
    title = f"Most-wanted wheels for Python {data['python']}"
    return _snapshot_page(data, title, title, _wanted_headline(data, wanted_packages(data)), content, f"{_page_url(data)}most-wanted/", "../../", preview)


# --- A page and a card for each most-wanted package (python-3.15/most-wanted/NAME/), from its row's data ---

WANTED_PACKAGE_ROOT = "../../../"  # from python-3.15/most-wanted/NAME/ to the site's top


def wanted_package_url(row: dict, python: str = "3.15") -> str:
    """A ranked package's own page."""
    return f"{BASE}python-{python}/most-wanted/{row['key']}/"


def wanted_package_headline(data: dict, row: dict) -> str:
    """What a ranked package's card and page say first: "NAME blocks N popular projects on Python 3.15"."""
    count = len(row["projects"])
    return f"{row['name']} blocks {_plural(count, 'popular project', 'popular projects')} on Python {data['python']}"


def wanted_package_names(row: dict) -> str:
    """The blocked projects the package's card names (most-starred first, up to 3, "and N more"), as many as fit on
    one line of the card; "N projects" when not even one does."""
    names = [p["name"] for p in row["projects"]]
    n = len(names)
    if n == 1:
        return names[0]
    for k in range(min(3, n), 0, -1):
        text = _join(names[:k] + ([f"{n - k:,} more"] if k < n else []))
        if card_text.fits(f"Including {text}", "regular", LINE_SIZE, CARD_ROOM):
            return text
    return f"{n:,} projects"


def wanted_package_lines(data: dict, row: dict) -> list[str]:
    """What its card says under the headline: the blocked projects it names, and its upstream 3.15 issue if we know
    it, else their combined stars."""
    lines = [f"Including {wanted_package_names(row)}"]
    if data["python"] == "3.15" and (entry := UPSTREAM.get(row["name"])):
        lines.append(f"Upstream: {entry['upstream']}")
    else:
        lines.append(f"{row['stars']:,} combined GitHub stars")
    return lines


def wanted_package_card(data: dict, row: dict) -> dict:
    """A ranked package's link preview card (build_platform_pages.share_card()): its headline and lines."""
    return build_platform_pages.share_card(
        wanted_package_url(row, data["python"]), "Most-wanted wheels", wanted_package_headline(data, row),
        wanted_package_lines(data, row), "freethreaded", emphasis=row["name"],
    )  # fmt: skip


def _wanted_package_lede(data: dict, row: dict) -> str:
    """The package page's lede and meta description: which projects it blocks, and what they're waiting on. Where it
    blocks them on some platforms only, it says which: elsewhere it may well have the wheel."""
    count = len(row["projects"])
    names = _join([p["name"] for p in row["projects"]])
    verb = "installs" if count == 1 else "install"
    cant = "it can't" if count == 1 else "they can't"
    where, there = "", ""
    if len(row["platforms"]) < len(TARGETS):
        where = " on " + _join([build_pages.PLATFORM_NAMES[t] for t in row["platforms"]])
        there = " there"
    return (
        f"On Python {_earlier(data)}, {names} {verb} from prebuilt wheels. On Python {data['python']}{where} {cant}: "
        f"no release of {row['name']} has a Python {data['python']} wheel{there} yet."
    )


def wanted_package_post_text(data: dict, row: dict) -> str:
    """What the page's share links post, before its address: what its card says, the same names in the same order."""
    text = f"{wanted_package_headline(data, row)}: including {wanted_package_names(row)}"
    if data["python"] == "3.15" and (entry := UPSTREAM.get(row["name"])):
        text += f" (upstream: {entry['upstream']})"
    return text + "."


def _wanted_platforms(row: dict, repo: str) -> list[str]:
    """The platforms this package blocks one project on, from every entry that names it."""
    where = set()
    for p, b in row["entries"]:
        if p["repo"].lower() == repo.lower():
            where |= _where_blocks(p, b, row["field"])
    return [t for t in TARGETS if t in where]


def _wanted_share(data: dict, row: dict) -> str:
    """Links that post the page to X and Bluesky (their own compose pages: no script here) and its address to copy."""
    e = html.escape
    url, text = wanted_package_url(row, data["python"]), wanted_package_post_text(data, row)
    x = "https://x.com/intent/post?" + urlencode({"text": text, "url": url}, quote_via=quote)
    bluesky = "https://bsky.app/intent/compose?" + urlencode({"text": f"{text} {url}"}, quote_via=quote)
    return (
        '<p class="share-links">'
        f'<a class="share-link" href="{e(x, quote=True)}">Post on X</a> '
        f'<a class="share-link" href="{e(bluesky, quote=True)}">Post on Bluesky</a></p>'
        f'<p class="meta">This page: <code>{e(url)}</code></p>'
    )


def wanted_package_page(data: dict, row: dict, preview: dict | None = None, pages: frozenset[str] = frozenset()) -> str:
    """A ranked package's own page: the projects it blocks on Python 3.15, and where its wheel is awaited. pages: the
    packages with a page of their own on the site (<site>/p/NAME/), to link, as the most-wanted page did."""
    e = html.escape
    py = e(data["python"])
    title = wanted_package_headline(data, row)
    summary = _wanted_package_lede(data, row)
    url = wanted_package_url(row, data["python"])
    rows = "".join(
        f'<tr><th scope="row"><a href="../../p/{e(p["repo"], quote=True)}/">{e(p["repo"])}</a></th>'
        f'<td>{p["stars"]:,}</td>'
        f'<td>{_join([e(build_pages.PLATFORM_NAMES[t]) for t in _wanted_platforms(row, p["repo"])])}</td></tr>'
        for p in row["projects"]
    )
    table = (
        build_campaigns.table_open(f"Projects {row['name']} blocks on Python {py}", "caption-blocked-projects")
        + '<thead><tr><th scope="col">Project</th><th scope="col">Stars</th><th scope="col">Blocked on</th>'
        "</tr></thead><tbody>" + rows + "</tbody></table></div>"
    )
    # Where the wheel is awaited, as its row on the most-wanted page says it (_upstream: the same link, if known).
    upstream = f"<p>Waiting on its maintainers{_upstream(row["entries"][0][1], data["python"])}.</p>"
    name = f"<code>{e(row['name'])}</code>"
    if row["key"] in pages:
        name = f'<a href="{WANTED_PACKAGE_ROOT}p/{e(row["key"], quote=True)}/">{name}</a>'
    content = (
        _wanted_share(data, row)
        + f"<p>{name} blocks {_plural(len(row['projects']), 'popular project', 'popular projects')} "
        f"with {row['stars']:,} combined GitHub stars. Monthly PyPI downloads of the blocked projects: "
        f"{_download_total(row)}.</p>"
        + table
        + upstream
        + f'<p><a href="../">Most-wanted wheels for Python {py}</a> · '
        f'<a href="../../">All Python {py} projects</a></p>'
    )
    return _snapshot_page(data, title, title, summary, content, url, WANTED_PACKAGE_ROOT, preview)


def _working_table(data: dict, prefix: str = "") -> str:
    e = html.escape
    field = _outcome_field(data)
    rows = [
        f'<tr><th scope="row">{_repo(p, prefix)}</th><td>{p["stars"]:,}</td><td><code>{e(p["install"])}</code></td></tr>'
        for p in sorted(data["projects"], key=lambda p: -p["stars"])
        if False not in p[field].values()
    ]
    return (
        build_campaigns.table_open(
            f"Projects that install from wheels on Python {data['python']}",
            "caption-working",
        )
        + '<thead><tr><th scope="col">Project</th><th scope="col">Stars</th><th scope="col">Checked as</th>'
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _not_counted(data: dict) -> str:
    e = html.escape
    groups: dict[str, list[dict]] = {}
    for n in data["not_counted"]:
        groups.setdefault(n["why"], []).append(n)
    parts = []
    for why, text in WHY.items():
        if why in groups:
            names = ", ".join(e(n["repo"]) for n in sorted(groups[why], key=lambda n: -n["stars"]))
            parts.append(f"<li><strong>{len(groups[why]):,}</strong> {e(text)}: {names}</li>")
    return (
        f'<details class="fold"><summary><h3>The {len(data["not_counted"]):,} repos not counted</h3></summary>'
        f"<ul>{''.join(parts)}</ul></details>"
    )


def _gap_paragraph(data: dict) -> str:
    fixed = sorted(with_gap_wheels(data), key=lambda p: -p["stars"])
    if not fixed:
        return ""
    each = _join(
        [
            f"<strong>{html.escape(p['name'])}</strong> on "
            + _join([html.escape(build_pages.PLATFORM_NAMES[t]) for t in p["with_gap_wheels"]])
            for p in fixed
        ]
    )
    return (
        f"<p>Some install from wheels today anyway with <a href=\"/wheels/\">wheelgap's gap wheels</a> (unofficial "
        f"wheels of the exact releases in the way, built from their PyPI sdists, where no official one exists): {each}. "
        f"<code>uvx wheelgap PACKAGE --deps -p {html.escape(data['python'])} --fix</code> (or your requirements file or lockfile in place of "
        "<code>PACKAGE --deps</code>) names them and prints the line to add.</p>"
    )


def _meta(data: dict) -> str:
    e = html.escape
    # There are no official python:3.14t Docker images, so only name the
    # official images for a regular Python release (#378).
    images = "" if data["python"].endswith("t") else f" and the official python:{e(data['python'])} images"
    targets = (
        f"Linux x86_64 with glibc {e(data['glibc'])} or newer (Ubuntu 24.04, Debian 13{images}), "
        f"macOS {e(data['macos'])} on Apple silicon and Windows x86_64"
    )
    return (
        f'<p class="meta">Checked on {e(_date(data["generated"]))} with uv {e(data["uv"])}, on {targets}. A snapshot: '
        "it isn't rerun nightly.</p>"
    )


# What the status pills mean, on the page and on each project's page.
PILLS = (
    "<strong>✗ builds</strong>: pip has to build it from source there, which is slow and needs a compiler and headers. "
    "<strong>✗ fails</strong>: pip can't install it at all, because a package has no source release either, or its "
    "Requires-Python leaves 3.15 out."
)


def _pills(data: dict) -> str:
    return PILLS.replace("3.15", html.escape(data["python"]))


def area_navigation(current: str | None = None) -> str:
    prefix = "../" if current else ""
    selected = ' aria-current="page"' if current is None else ""
    links = [f'<a href="{prefix or "./"}"{selected}>All projects</a>']
    for area, label in AREAS.items():
        selected = ' aria-current="page"' if area == current else ""
        links.append(f'<a href="{prefix}{area}/"{selected}>{label}</a>')
    return '<nav aria-label="Project areas">' + " · ".join(links) + "</nav>"


def area_page(data: dict, area: str) -> str:
    label = AREAS[area]
    filtered = {**data, "projects": [p for p in data["projects"] if p.get("area") == area]}
    total = len(filtered["projects"])
    blocked_total = len(blocked(filtered))
    version = html.escape(data["python"])
    title = f"{label} project wheel readiness on Python {version}"
    summary = f"{blocked_total} of {total} {label} projects are blocked on Python {version} on at least one checked platform."
    parts = [area_navigation(area)]
    # The main page's section headings, ids and status-pill key, so an area page reads as the same page, filtered.
    for key, caption, count, table, note in (
        ("blocked", f"Still blocked on Python {version}", blocked_total, _blocked_table, f"<p>{_pills(data)}</p>"),
        ("working", f"Installing from wheels on Python {version}", total - blocked_total, _working_table, ""),
    ):
        parts.append(f'<section aria-labelledby="{key}"><h2 id="{key}">{caption}</h2>')
        parts.append(note + table(filtered, "../") if count else "<p>No projects in this group.</p>")
        parts.append("</section>")
    parts.append('<p><a href="../#method">How the projects were checked</a></p>')
    return _snapshot_page(data, title, title, summary, "".join(parts), f"{_page_url(data)}{area}/", "../../", None)


def load_previous(path: Path) -> dict | None:
    """Load an optional previous snapshot sidecar; None when absent or unreadable so it never stops the page."""
    if not path.is_file():
        return None
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"::warning::build_python315_page: {path}: {error}; no previous snapshot", file=sys.stderr)
        return None
    if problems := check(prev):
        print(f"::warning::build_python315_page: {path}: {'; '.join(problems[:5])}; no previous snapshot",
              file=sys.stderr)  # fmt: skip
        return None
    return prev


def _project_blocked(p: dict, field: str) -> bool:
    return False in p[field].values()


def _project_installs(p: dict, field: str) -> bool:
    values = list(p[field].values())
    return False not in values and True in values


def _fix_summary(prev_p: dict, cur_p: dict) -> str:
    """Summarize what changed for a project that moved from blocked to installing from wheels."""
    parts = []
    for b in _order(prev_p)[:3]:
        if b.get("fixed_in"):
            parts.append(f"{b['package']} {b['version']} (fixed in {b['fixed_in']})")
        else:
            parts.append(f"{b['package']} {b['version']} unblocked")
    rest = len(prev_p.get("blockers", [])) - len(parts)
    if rest > 0:
        parts.append(f"{rest} more")
    if parts:
        return "resolved " + _join(parts)
    if prev_p.get("install") != cur_p.get("install"):
        return f"updated from {prev_p['install']} to {cur_p['install']}"
    return "all blocking dependencies now have wheels"


def snapshot_diff(previous: dict | None, current: dict, changes: list[dict] | None = None) -> dict:
    """Compare current against the previous snapshot and cumulative changes history.

    `fixed` includes every project currently installing from wheels that either went from blocked to installs in
    `changes` (since launch, so older fixes never drop off) or was blocked in `previous`. `newly_blocked` compares
    `current` against `previous`.
    """
    compatible = bool(previous) and all(
        previous.get(key) == current.get(key) for key in ("python", "baselines", "targets")
    )
    prev_field = _outcome_field(previous) if compatible else None
    before = {p["repo"].lower(): p for p in previous["projects"]} if compatible else {}
    cur_field = _outcome_field(current)
    fixed_dates: dict[str, str] = {}
    if changes:
        for c in changes:
            if c.get("from") == "blocked" and c.get("to") == "installs":
                key = c.get("repo", "").lower()
                day = c["date"]
                if key not in fixed_dates or day < fixed_dates[key]:
                    fixed_dates[key] = day
    fixed = []
    newly_blocked = []
    for cur_p in current["projects"]:
        key = cur_p["repo"].lower()
        prev_p = before.get(key)
        was_blocked = prev_p is not None and _project_blocked(prev_p, prev_field)
        was_installs = prev_p is not None and _project_installs(prev_p, prev_field)
        now_blocked = _project_blocked(cur_p, cur_field)
        now_installs = _project_installs(cur_p, cur_field)
        if now_installs and (key in fixed_dates or was_blocked):
            fixed.append({
                "project": cur_p,
                "previous": prev_p,
                "summary": _fix_summary(prev_p, cur_p) if was_blocked else "now installs from wheels",
                "fixed_date": fixed_dates.get(key, current["generated"]),
            })
        elif was_installs and now_blocked:
            blockers = [f"{b['package']} {b['version']}" for b in _order(cur_p)[:3]]
            rest = len(cur_p.get("blockers", [])) - len(blockers)
            if rest > 0:
                blockers.append(f"{rest} more")
            newly_blocked.append({
                "project": cur_p,
                "previous": prev_p,
                "blockers_summary": _join(blockers),
            })
    since_candidates = []
    if compatible:
        since_candidates.append(previous["generated"])
    if changes:
        since_candidates.extend(c["date"] for c in changes if isinstance(c.get("date"), str))
    since = min(since_candidates) if since_candidates else None
    return {"since": since, "fixed": fixed, "newly_blocked": newly_blocked}


# Note: stays inactive in production until #316's weekly refresh lands (no workflow passes --keep-previous or commits
# python-3.15-previous.json / python-3.15-changes.json yet).
def _changes_section(data: dict, previous: dict | None, changes: list[dict] | None = None) -> str:
    """Concise callout at the top of the page listing projects fixed or newly blocked since the prior snapshot."""
    diff = snapshot_diff(previous, data, changes)
    fixed = diff["fixed"]
    newly_blocked = diff["newly_blocked"]
    if not diff["since"] or (not fixed and not newly_blocked):
        return ""
    e = html.escape
    since = _date(diff["since"])
    parts = ['<section aria-labelledby="since">']
    if fixed:
        parts.append(f'<h2 id="since">Fixed since {e(since)}</h2>')
        verb = "installs" if len(fixed) == 1 else "install"
        parts.append(
            f'<p>{_plural(len(fixed), "project", "projects")} now {verb} from prebuilt wheels on Python '
            f'{e(data["python"])} since {e(since)}:</p><ul>'
        )
        for item in fixed:
            p = item["project"]
            parts.append(
                f'<li>{_repo(p)} ({e(p["name"])}): {e(item["summary"])}; '
                f'first seen fixed {e(_date(item["fixed_date"]))}.</li>'
            )
        parts.append("</ul>")
    else:
        parts.append(f'<h2 id="since">Changes since {e(since)}</h2>')
    if newly_blocked:
        parts.append(
            f'<p><strong>Newly blocked since {e(since)}:</strong> '
            f'{_plural(len(newly_blocked), "project", "projects")}.</p><ul>'
        )
        for item in newly_blocked:
            p = item["project"]
            parts.append(
                f'<li>{_repo(p)} ({e(p["name"])}): blocked by {e(item["blockers_summary"])}.</li>'
            )
        parts.append("</ul>")
    parts.append("</section>")
    return "".join(parts)


def page(
    data: dict,
    preview: dict | None = None,
    pages: frozenset[str] = frozenset(),
    previous: dict | None = None,
    changes: list[dict] | None = None,
) -> str:
    """pages: the packages with a page of their own on the site (<site>/p/NAME/), to link."""
    e = html.escape
    summary = lede(data)
    n = numbers(data)
    name, many = top_blocker(data)
    prev = previous if previous is not None else (data.get("previous") if isinstance(data.get("previous"), dict) else None)
    content = (
        '<!-- top-100:start --><!-- top-100:end -->'
        + _changes_section(data, prev, changes)
        + f'<section aria-labelledby="blocked"><h2 id="blocked">Still blocked on Python {e(data["python"])}</h2>'
        f"<p>{n['blocked']:,} projects, {n['everywhere']:,} of them on all three platforms. <strong>Blocked by</strong> "
        "lists every package uv found no wheel for, each named in uv's own error and checked again with "
        f"<code>pip download --only-binary=:all:</code>. {_pills(data)}</p>"
        + _gap_paragraph(data)
        + _blocked_table(data)
        + "</section>"
        + '<section aria-labelledby="packages"><h2 id="packages">The packages behind them</h2>'
        + (f"<p><code>{e(name)}</code> alone blocks {_plural(many, 'project', 'projects')}, with no Python {e(data['python'])} wheel "
           "in any release yet. " if many else "<p>")
        + f"For the packages with a Python {e(data['python'])} wheel already out, the fix is a newer pin, in the project or in one of "
        f'its dependencies. <a href="most-wanted/">The most-wanted Python {e(data["python"])} wheels</a> has these lists on a page of '
        "its own, to share.</p>"
        + _packages_tables(data, "p/", ROOT, pages, "h3")
        + "</section>"
        + _check_box(data)
        + f'<section aria-labelledby="working"><h2 id="working">Installing from wheels on Python {e(data["python"])}</h2>'
        f"<p>The other {n['projects'] - n['blocked']:,}: every package they need has a wheel for Python "
        f"{e(data['python'])} on each platform where they installed from wheels on Python {e(_earlier(data))}.</p>"
        + _working_table(data)
        + "</section>"
        + '<section aria-labelledby="method"><h2 id="method">How this was checked</h2>'
        f"<p>The {data['candidates_python']:,} most-starred Python repositories on GitHub (not archived, not forks), "
        f"and the {data['candidates_other']:,} repositories in other languages among GitHub's most-starred that publish "
        "their own Python package (such as TensorFlow), each at its default branch's commit on the day, linked in the "
        "tables. A project published on PyPI under the name in "
        "its <code>pyproject.toml</code> (or its repository's name), with a PyPI page that links back to the "
        "repository, was checked as its users install it: <code>pip install NAME==LATEST</code>. Any other was "
        "checked from its <code>requirements.txt</code> (plain requirement lines only) or its "
        "<code>pyproject.toml</code>'s dependencies.</p>"
        f"<p>For each, on each platform, and for Python {e(', '.join(data['baselines']))} and {e(data['python'])}:</p>"
        f"<pre><code>uv pip compile in.txt --no-build --python-version {e(data['python'])} --python-platform "
        f"x86_64-manylinux_2_{e(data['glibc'].split('.')[-1])} --index-url https://pypi.org/simple --no-config</code></pre>"
        "<p>(<code>aarch64-apple-darwin</code> with <code>MACOSX_DEPLOYMENT_TARGET="
        f"{e(data['macos'])}</code>, and <code>x86_64-pc-windows-msvc</code>.) <code>--no-build</code> means wheels "
        "only: uv resolves from the wheels' own metadata, so no project's or package's code runs, and it may step back "
        "to an older release that has a wheel. A project counts as blocked only when no set of releases with wheels "
        "satisfies it. To find every package in the way, not only the first, it was resolved again each time with the "
        "package uv named either allowed from its first release with the wheel or, with none, left out, until it "
        "resolved. A platform counts for a project only if it resolves from wheels there on Python "
        f"{e(_earlier(data))} (a dash in the tables otherwise): a blocked project installs from wheels on an earlier "
        f"Python but not on {e(data['python'])}. A ✓ can mean uv stepped back to an older release with a wheel "
        "(ComfyUI gets an older kornia, since the newest needs kornia-rs, which has no Python 3.15 wheel). Where uv "
        "took a pre-release that pip wouldn't (pip takes a final release when one fits, even if it has to build it), "
        "the final release is what was checked: that's how scikit-image 0.26.0 shows up for EasyOCR. uv also ignores the "
        "upper bound of a release's Requires-Python, which pip doesn't, so every result was checked against each "
        "picked release's Requires-Python and resolved again skipping the ones that leave the Python out, as pip "
        "does (against the newest release of each Python: 3.15.2 on the day), which is how vnpy shows up: it pins "
        "PySide6 6.8.2.1, whose Requires-Python stops below 3.14.</p>"
        "<p>That rule leaves out more than it should, never less: a pure-Python package with no wheel builds without a "
        "compiler, but <code>--no-build</code> refuses it too, so a project that needs one isn't counted. A project "
        "installed from its committed lockfile isn't counted either, since its answer depends on when the lock was "
        f"last refreshed. Each blocking package was then checked with pip itself (<code>pip download --no-deps "
        f"--only-binary=:all:</code> with the platform's tags, <code>--python-version {e(data['python'])}</code>), "
        "for the release the project gets on Python 3.14 (or 3.13) and for the first newer one with the wheel.</p>"
        + "<p>The projects named first are the blocked ones downloaded most from PyPI in the month before the check, "
        'as <a href="https://pypistats.org/">pypistats.org</a> counts them.</p>'
        + _not_counted(data)
        + f'<p>Source data: <a href="{ROOT}data/python-{e(data["python"])}-projects.json">data/python-{e(data["python"])}-projects.json</a>. '
        f"Checked with wheelgap {e(data['wheelgap'])}'s referee commands; wheelgap itself answers the same question "
        "for your own lockfile, with the release that fixes each gap.</p>"
        + "</section>"
        + f'<p><a href="{ROOT}platforms/">Wheel coverage by platform</a> · <a href="{ROOT}">Search packages</a></p>'
    )
    if data["python"] == "3.14t":
        # The 3.14t snapshot rechecks the original 3.15 sample.
        # Do not present the earlier survey's methodology as new evidence.
        def replace_section(content: str, key: str, replacement: str) -> str:
            beginning = content.index(f'<section aria-labelledby="{key}">')
            ending = content.index("</section>", beginning) + len("</section>")
            return content[:beginning] + replacement + content[ending:]

        if not n["blocked"]:
            content = replace_section(
                content, "blocked",
                '<section aria-labelledby="blocked">'
                '<h2 id="blocked">Projects blocked on 3.14t</h2>'
                '<p>No 3.14t-only wheel-resolution blockers were observed '
                'in this rechecked sample.</p></section>',
            )
            content = replace_section(
                content, "packages",
                '<section aria-labelledby="packages">'
                '<h2 id="packages">Blocking packages</h2>'
                '<p>No additional blockers were identified in this sample.</p>'
                '</section>',
            )

        content = content.replace(
            "lists every package uv found no wheel for, each named in uv's own error and checked again with ",
            "lists at least one missing-wheel cause per failed platform, identified from uv errors and checked again with ",
            1,
        )
        content = content.replace(
            "with no Python 3.14t wheel in any release yet.",
            "with no verified compatible wheel in a newer stable release for all affected platforms.",
            1,
        )

        counted = data["projects"]
        from_repo_files = sum(
            p["install"].startswith(("pip install -", "pip install .")) for p in counted
        )
        pinned = len(counted) - from_repo_files
        not_counted = len(data.get("not_counted", []))

        def plural(count: int, singular: str, plural_form: str) -> str:
            return f"{count:,} {singular if count == 1 else plural_form}"

        method = (
            '<section aria-labelledby="method">'
            '<h2 id="method">How this was checked</h2>'
            f'<p>This page counts {plural(len(counted), "project", "projects")} '
            'rechecked from the earlier Python 3.15 projects snapshot: '
            f'{plural(pinned, "pinned PyPI installation", "pinned PyPI installations")} '
            f'and {plural(from_repo_files, "repository dependency file", "repository dependency files")}. '
            f'The other {plural(not_counted, "original candidate is", "original candidates are")} '
            'not counted here.</p>'
            '<p>Wheel-only dependency resolution used uv with '
            '<code>--no-build</code> and <code>--python-platform</code> '
            'on Linux x86_64, macOS ARM64 and Windows x86_64. '
            'Regular CPython 3.14 and free-threaded CPython 3.14t '
            'were selected using explicit interpreter paths. '
            'The regular interpreter was verified as GIL-enabled '
            'and the threaded interpreter as cp314t.</p>'
            '<p>Each counted project resolved from wheels on regular '
            '3.14 on at least one target; the rechecked ones that '
            "didn't are in the not-counted list. "
            f'{n["blocked"]:,} counted projects were blocked on 3.14t, '
            'across '
            f'{sum(v is False for p in data["projects"] for v in p["py314t"].values()):,} '
            'project/platform comparisons.</p>'
            '<p>For each blocked comparison, at least one package '
            'reported in the uv resolver error was independently '
            'checked with <code>pip download --no-deps '
            '--only-binary=:all: --python-version 3.14 '
            '--abi cp314t</code> and matching platform tags. '
            'Newer stable wheels shown as fixes were separately '
            'confirmed with pip. These are first-pass blockers; '
            'further dependencies may be hidden behind them, and '
            'an available newer wheel does not guarantee that the '
            'entire project can resolve with its current pins.</p>'
            '<p>A pinned spec can be rechecked with the committed '
            'collector, one spec at a time: '
            '<code>python3 scripts/collect_python314t.py '
            "--spec 'NAME==VERSION' --regular /path/to/python3.14 "
            '--threaded /path/to/python3.14t '
            '--out /tmp/wheelgap-314t/NAME</code>. '
            'Projects read from repository dependency files, and the '
            'snapshot assembly itself, are not yet rerun from committed '
            'code.</p>'
            f'<p>Source: <a href="{ROOT}data/python-3.14t-projects.json">'
            'Python 3.14t snapshot</a>.</p>'
            '</section>'
        )
        content = replace_section(content, "method", method)
        content = (
            f'<p><a href="{ROOT}platforms/free-threaded/">'
            'Free-threaded Python platform readiness</a></p>'
            + content
        )

    if any("area" in p for p in data["projects"]):
        content = area_navigation() + content
    return _snapshot_page(data, f"Popular Python projects on Python {data['python']}", f"Can you install it on Python {data['python']}?", summary, content, _page_url(data), ROOT, preview,
                          feed=True)


def _snapshot_page(data: dict, title: str, headline: str, summary: str, content: str, url: str, root: str, preview: dict | None,
                   feed: bool = False) -> str:
    """feed: the page advertises the changes feed (feed.xml, beside it) to feed readers and says so under its date."""
    e = html.escape
    alternate = (
        f'\n  <link rel="alternate" type="application/atom+xml" title="{e(f"Popular Python projects on Python {data['python']}: what changed", quote=True)}" href="feed.xml">'
        if feed else ""
    )
    follow = (
        '\n    <p class="meta"><a href="feed.xml">Follow changes</a>: an Atom feed with an entry each time the projects '
        "are checked again, naming the ones that now install from wheels and the ones newly blocked.</p>"
        if feed else ""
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
  <link rel="canonical" href="{e(url, quote=True)}">{alternate}
{build_campaigns.stylesheets(root)}
  <link rel="icon" href="{root}favicon.svg" type="image/svg+xml">
</head>
<body>
{build_campaigns.site_header(root)}
  <header class="wrap" id="page_content">
    <h1>{e(headline)}</h1>
    <p class="lede">{e(summary)}</p>
    {_meta(data)}{follow}
  </header>
  <main class="wrap">{content}</main>
{build_campaigns.FOOTER}
</body></html>
"""


# --- The changes feed (python-3.15/feed.xml, #325): an Atom entry for each check, from committed data only ---
#
# data/python-3.15-changes.json, beside the data file, is the append-only list #316 keeps (scripts/python315_changes.py):
# one {"repo", "date", "from", "to"} per project whose status changed at a check, the statuses being "installs",
# "blocked" and "not counted". Each date there is an entry naming its projects. The snapshot's own date always has one
# too, with its counts, so the feed says when the page was last checked even when nothing changed (or before the
# changes file exists: then it's the only entry).

FEED_TITLE = "Popular Python projects on Python 3.15: what changed"
ATOM = "http://www.w3.org/2005/Atom"
STATUSES = ("installs", "blocked", "not counted")
FEED_DAYS = 50  # entries in the feed, newest first; the changes file keeps them all
NOW = {"installs": "now installs from wheels", "blocked": "is newly blocked: it can't install from wheels",
       "not counted": "is no longer counted"}  # fmt: skip


def _real_date(day: str) -> bool:
    """A YYYY-MM-DD that is a day on the calendar: _date() would fail on 2026-13-01, and the feed must never stop the page."""
    if not DATE.fullmatch(day):
        return False
    try:
        datetime.date.fromisoformat(day)
    except ValueError:
        return False
    return True


def check_changes(changes: object) -> list[str]:
    """What's wrong with the changes file's shape, or [] if the feed can be built from it."""
    if not isinstance(changes, list):
        return ["not a list"]
    problems = []
    for i, c in enumerate(changes):
        if not (
            isinstance(c, dict)
            and safe_repo(c.get("repo"))
            and isinstance(c.get("date"), str)
            and _real_date(c["date"])
            and c.get("from") in STATUSES
            and c.get("to") in STATUSES
            and c["from"] != c["to"]
        ):
            problems.append(f"[{i}] isn't a repo, a date and two different statuses")
    return problems


def load_changes(path: Path) -> list[dict]:
    """The changes file's entries; [] when there is none yet. One that can't be read or fails check_changes() prints a
    warning and the feed has the snapshot's entry only: the feed is extra, and never stops the page."""
    if not path.is_file():
        return []
    try:
        changes = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"::warning::build_python315_page: {path}: {error}; the feed has the snapshot's entry only", file=sys.stderr)
        return []
    if problems := check_changes(changes):
        print(f"::warning::build_python315_page: {path}: {'; '.join(problems[:5])}; the feed has the snapshot's entry only",
              file=sys.stderr)  # fmt: skip
        return []
    return changes


def _feed_title(data: dict, day: str, changed: list[dict]) -> str:
    py = data["python"]
    if not changed:
        n = numbers(data)
        return f"Python {py}, checked on {_date(day)}: {n['blocked']:,} of {n['projects']:,} popular projects can't install from wheels"
    parts = []
    for status, one, many in (
        ("installs", "now installs from wheels", "now install from wheels"),
        ("blocked", "is newly blocked", "are newly blocked"),
        ("not counted", "is no longer counted", "are no longer counted"),
    ):
        k = sum(c["to"] == status for c in changed)
        if k:
            parts.append(f"{_plural(k, 'project', 'projects')} {one if k == 1 else many}")
    return f"Python {py}, checked on {_date(day)}: {_join(parts)}"


def _feed_content(data: dict, day: str, changed: list[dict]) -> str:
    """The entry's HTML (escaped again by the XML): each project that changed, linked to its own page while the snapshot
    still has it; and on the snapshot's own date, its counts."""
    e = html.escape
    pages = {p["repo"].lower(): p["repo"] for p in data["projects"]}
    items = []
    for c in sorted(changed, key=lambda c: (STATUSES.index(c["to"]), c["repo"].lower())):
        name = e(c["repo"])
        if (repo := pages.get(c["repo"].lower())) is not None:
            name = f'<a href="{e(_page_url(data) + "p/" + repo + "/", quote=True)}">{name}</a>'
        items.append(f"<li>{name} {e(NOW[c['to']])}</li>")
    out = f"<ul>{''.join(items)}</ul>" if items else ""
    if day == data["generated"]:
        n = numbers(data)
        out += (
            f"<p>As of this check, {n['blocked']:,} of {n['projects']:,} popular projects can't install from prebuilt "
            f"wheels on Python {e(data['python'])}. "
            f'<a href="{e(_page_url(data), quote=True)}">The full list</a>.</p>'
        )
    return out


def feed(data: dict, changes: list[dict]) -> bytes:
    """The Atom feed: an entry per date in changes (newest first, FEED_DAYS of them) and one for the snapshot's date."""
    by_day: dict[str, list[dict]] = {}
    for c in changes:
        by_day.setdefault(c["date"], []).append(c)
    by_day.setdefault(data["generated"], [])
    days = sorted(by_day, reverse=True)[:FEED_DAYS]
    ET.register_namespace("", ATOM)

    def add(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
        node = ET.SubElement(parent, f"{{{ATOM}}}{tag}", attrs)
        node.text = text
        return node

    root = ET.Element(f"{{{ATOM}}}feed")
    add(root, "title", f"Popular Python projects on Python {data['python']}: what changed")
    add(root, "subtitle", "When the most-starred Python projects on GitHub start or stop installing from prebuilt "
        f"wheels on Python {data['python']}, at each check of the wheelgap tracker's Python {data['python']} page.")  # fmt: skip
    add(root, "link", rel="alternate", type="text/html", href=_page_url(data))
    add(root, "link", rel="self", type="application/atom+xml", href=_page_url(data) + "feed.xml")
    add(root, "id", _page_url(data) + "feed.xml")
    add(root, "updated", f"{days[0]}T00:00:00Z")
    add(add(root, "author"), "name", "wheelgap tracker")
    for day in days:
        entry = add(root, "entry")
        add(entry, "title", _feed_title(data, day, by_day[day]))
        add(entry, "link", rel="alternate", type="text/html", href=_page_url(data))
        add(entry, "id", f"tag:wheelgap.github.io,{day}:tracker/python-{data['python']}/{day}")
        add(entry, "updated", f"{day}T00:00:00Z")
        add(entry, "content", _feed_content(data, day, by_day[day]), type="html")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


# --- A page and a card for each project (python-3.15/p/OWNER/NAME/), from its row's data and wording ---

PROJECT_ROOT = "../../../../"  # from python-3.15/p/OWNER/NAME/ to the site's top
UP = "../../../"  # to python-3.15/


def project_url(p: dict, python: str = "3.15") -> str:
    return f"{BASE}python-{python}/p/{p['repo']}/"


def _where(p: dict, value: bool | None, field: str = "py315") -> list[str]:
    """The targets where the project's Python 3.15 result is value (True, False or None: not counted)."""
    return [t for t in TARGETS if p[field][t] is value]


def _count(k: int, n: int) -> str:
    """k of n things, said as "both" or "all n" when it's every one of them."""
    if k == n == 2:
        return "both"
    return f"all {n:,}" if k == n else f"{k:,}"


def _has(k: int) -> str:
    return "has" if k == 1 else "have"


# Projects with a page but no card or share links: what was checked isn't what the name brings to mind. mihomo's default
# branch is, as GitHub describes it, "A simple Python Pydantic model for Honkai: Star Rail parsed data from the Mihomo
# API", and that's what was checked (pip install .), while the name is best known for a Go proxy.
NO_CARD = frozenset({"MetaCubeX/mihomo"})
INSTALLED = re.compile(r"pip install ([A-Za-z0-9][A-Za-z0-9._-]*)==")


def checked_as(p: dict) -> str | None:
    """The PyPI package checked for the project (its install line, pip install NAME==VERSION) when its name isn't the
    project's, such as pyghidra for ghidra; None when they're the same, or the check read the repository's files."""
    m = INSTALLED.match(p["install"])
    if m and build_pages.canonical(m.group(1)) != build_pages.canonical(p["name"]):
        return m.group(1)
    return None


def _own(p: dict) -> str:
    """The canonical name of the project's own package: the one checked, or the project's name."""
    return build_pages.canonical(checked_as(p) or p["name"])


def load_ranks(path: Path | None) -> dict[str, int]:
    """Each package's download rank in the nightly scan (data/coverage.json's packages[].rank, 1 the most downloaded),
    by canonical name. {} with a warning if the file can't be read: the names then keep the row's order within each
    group (card_order()), and nothing stops the publish."""
    if path is None:
        return {}
    try:
        packages = json.loads(path.read_text(encoding="utf-8"))["packages"]
        ranks: dict[str, int] = {}
        for item in packages:
            if isinstance(item.get("name"), str) and isinstance(item.get("rank"), int) and item["rank"] > 0:
                ranks.setdefault(build_pages.canonical(item["name"]), item["rank"])
        return ranks
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"::warning::build_python315_page: no download ranks from {path} ({error}), so the cards name blockers in the row's order")
        return {}


def _group(b: dict) -> int:
    """0: pip can't install it at all (no source release, or a Requires-Python that leaves 3.15 out) and no release
    fixes that; 1: no release with the wheel yet, so pip builds it; 2: a newer release installs on 3.15."""
    if b["fixed_in"]:
        return 2
    return 0 if _refused(b) else 1


def card_order(p: dict, ranks: dict[str, int] | None = None) -> list[dict]:
    """The order a short list of a project's blockers names them in (its card, its share text, its page's lede): what's
    really in the way first (_group()), and within that the project's own package, then the most downloaded (ranks:
    load_ranks()), then those with no rank; ties in the row's order. The row and the page's table keep _order()."""
    ranks, own = ranks or {}, _own(p)

    def key(b: dict) -> tuple:
        name = build_pages.canonical(b["package"])
        return _group(b), name != own, ranks.get(name, float("inf"))

    return sorted(_order(p), key=key)


def blocked_by(p: dict, ranks: dict[str, int] | None = None, most: int = 3) -> str:
    """The first few packages in the project's way (card_order()) and how many more: "a, b, c and 4 more"."""
    names = [b["package"] for b in card_order(p, ranks)]
    if len(names) > most:
        names = names[:most] + [f"{len(names) - most:,} more"]
    return _join(names)


def project_headline(data: dict, p: dict) -> str:
    """What the project's card and page say first. A blocked project that still installs from wheels on some platform
    names those where it can't; one that installs everywhere it's counted names them if that isn't all three."""
    py = data["python"]
    if False in p[_outcome_field(data)].values():
        if True in p[_outcome_field(data)].values():
            return f"{p['name']} can't install from wheels on {_join([SHORT[t] for t in _where(p, False, _outcome_field(data))])} with Python {py}"
        return f"{p['name']} can't install from wheels on Python {py}"
    works = _where(p, True, _outcome_field(data))
    if len(works) < len(TARGETS):
        return f"{p['name']} installs from wheels on {_join([SHORT[t] for t in works])} with Python {py}"
    return f"{p['name']} installs from wheels on Python {py}"


def _failure(p: dict, py: str) -> str:
    """What pip does about the packages in the way, as the row's pills count them: build from source (✗ builds), or
    fail for want of a source release or for a Requires-Python that leaves the Python out (✗ fails)."""
    order = _order(p)
    n = len(order)
    rp = sum(1 for b in order if b.get("requires_python"))
    nosrc = sum(1 for b in order if not b.get("requires_python") and b["has_sdist"] is False)
    build = n - rp - nosrc
    if n == 1:
        if rp:
            return f"Its Requires-Python leaves Python {py} out, so pip won't install it"
        if nosrc:
            return "It has no source release for pip to build, so the install fails"
        return "pip has to build it from source"
    parts = []
    if build:  # with others that fail, the install never gets as far as building
        parts.append(f"pip {'would have' if rp or nosrc else 'has'} to build {_count(build, n)} from source")
    if nosrc:
        parts.append(f"{_count(nosrc, n)} {_has(nosrc)} no source release")
    if rp:
        parts.append(f"{_count(rp, n)} {'leaves' if rp == 1 else 'leave'} Python {py} out of {'its' if rp == 1 else 'their'} Requires-Python")
    text = "; ".join(parts) + (", so the install fails" if rp or nosrc else "")
    return text if text.startswith("pip") else text[0].upper() + text[1:]


def _newer(fixed: list[dict], py: str) -> tuple[str, str]:
    """What the newer releases of these blockers do, said of one and of many, as the row's way out says it: allow the
    Python (a Requires-Python that left it out), have the wheel, or, a mix of the two, install on it."""
    rp = sum(1 for b in fixed if b.get("requires_python"))
    if rp == len(fixed):
        return f"allows Python {py}", f"allow Python {py}"
    if not rp:
        return f"has a Python {py} wheel", f"have a Python {py} wheel"
    return f"installs on Python {py}", f"install on Python {py}"


def fix_line(data: dict, p: dict) -> str | None:
    """Whether newer releases get it past its blockers, true to the data, or None when there's nothing to say: no
    blocker has a fix yet (with one, that it has none), or, when a pin conflict stopped the search (resolved: false,
    so the list may not be complete), that a version conflict remains."""
    py, blockers = data["python"], p["blockers"]
    if p.get("resolved") is False:
        return "Even with newer releases, a version conflict remains"
    fixed = [b for b in blockers if b["fixed_in"]]
    if not fixed:
        if len(blockers) == 1:
            return f"It doesn't allow Python {py} yet" if blockers[0].get("requires_python") else f"It has no Python {py} wheel yet"
        return None
    one, many = _newer(fixed, py)
    if len(blockers) == 1:
        return f"It {one} in a newer release"
    if len(fixed) == len(blockers):
        return f"{_count(len(blockers), len(blockers)).capitalize()} {many} in a newer release"  # Both, All 7
    return f"{len(fixed):,} of them {one if len(fixed) == 1 else many} in a newer release"


def project_lines(data: dict, p: dict, ranks: dict[str, int] | None = None) -> list[str]:
    """What its page's lede says after where it installs: every kind of failure (the card says less)."""
    if False not in p[_outcome_field(data)].values():
        lines = [f"Every dependency has a wheel on {_join([SHORT[t] for t in _where(p, True, _outcome_field(data))])}"]
        if left := _where(p, None, _outcome_field(data)):
            lines.append(
                f"Not counted on {_join([SHORT[t] for t in left])}: no wheels-only install there on Python "
                f"{_earlier(data)} either"
            )
        return lines
    fix = fix_line(data, p)
    return [f"Blocked by {blocked_by(p, ranks)}"] + ([fix] if fix else []) + [_failure(p, data["python"])]


# share_cards.py's room for a line (WIDTH - 2 * MARGIN), and the largest size it draws a headline and a line at.
CARD_ROOM, HEAD_SIZE, LINE_SIZE = 1120, 68, 32


def _lead(p: dict) -> str:
    """What a blocked card's first line starts with: which package was checked, when that isn't the project's name."""
    return f"Checked as {x}: blocked by" if (x := checked_as(p)) else "Blocked by"


def card_names(p: dict, ranks: dict[str, int] | None = None) -> str:
    """The names on a blocked card's first line, after _lead(): as many of its blockers (card_order()) as fit on one line
    at the lines' largest size (3 at most), and how many more; "N packages" when not even one does."""
    names = [b["package"] for b in card_order(p, ranks)]
    n = len(names)
    if n == 1:
        return names[0]
    for k in range(min(3, n), 0, -1):
        text = _join(names[:k] + ([f"{n - k:,} more"] if k < n else []))
        if card_text.fits(f"{_lead(p)} {text}", "regular", LINE_SIZE, CARD_ROOM):
            return text
    return f"{n:,} packages"


def card_blocked_by(p: dict, ranks: dict[str, int] | None = None) -> str:
    """A blocked project card's first line, never wrapped."""
    return f"{_lead(p)} {card_names(p, ranks)}"


def card_lines(data: dict, p: dict, ranks: dict[str, int] | None = None) -> list[str]:
    """At most two lines under the card's headline. Blocked: what blocks it, and fix_line() (or, with nothing to say
    there, where wheelgap's gap wheels get it installing). Ready: where every dependency has a wheel, and where it isn't
    counted; or, checked as a package of another name, that name first. The kinds of failure are on the page."""
    if False not in p[_outcome_field(data)].values():
        works = f"Every dependency has a wheel on {_join([SHORT[t] for t in _where(p, True, _outcome_field(data))])}"
        left = _join([SHORT[t] for t in _where(p, None, _outcome_field(data))])
        if x := checked_as(p):
            return [f"Checked as {x}", works + (f" ({left} not counted)" if left else "")]
        return [works] + ([f"{left} not counted: no wheels-only install on {_earlier(data)} either"] if left else [])
    lines = [card_blocked_by(p, ranks)]
    if fix := fix_line(data, p):
        lines.append(fix)
    elif p.get("with_gap_wheels"):
        gap = f"Installs today on {_join([SHORT[t] for t in p['with_gap_wheels']])} with wheelgap's gap wheels"
        if card_text.fits(gap, "regular", LINE_SIZE, CARD_ROOM):
            lines.append(gap)
    return lines


def card_headline(data: dict, p: dict) -> str:
    """The page's headline, less a ready project's platforms when they'd take the card's headline to a third line (its
    lines name them)."""
    headline = project_headline(data, p)
    if False not in p[_outcome_field(data)].values() and len(card_text.wrap(headline, "bold", HEAD_SIZE, CARD_ROOM)) > 2:
        return f"{p['name']} installs from wheels on Python {data['python']}"
    return headline


def project_card(data: dict, p: dict, ranks: dict[str, int] | None = None) -> dict:
    """The project page's link preview card (build_platform_pages.share_card()); ranks: load_ranks(). Not drawn or
    used for a project in NO_CARD."""
    colour = "freethreaded" if False in p[_outcome_field(data)].values() else "linux_aarch64"
    return build_platform_pages.share_card(
        project_url(p, data["python"]), f"Python {data['python']}", card_headline(data, p), card_lines(data, p, ranks), colour,
        emphasis=p["name"],
    )  # fmt: skip


def post_text(data: dict, p: dict, ranks: dict[str, int] | None = None) -> str:
    """What the page's share links post, before its address: what its card says, the same names in the same order."""
    py = data["python"]
    checked = f" (checked as {x})" if (x := checked_as(p)) else ""
    if False not in p[_outcome_field(data)].values():
        return f"{p['name']} installs from wheels on {_join([SHORT[t] for t in _where(p, True, _outcome_field(data))])} with Python {py}{checked}."
    names, n = card_names(p, ranks), len(p["blockers"])
    head = f"{project_headline(data, p)} yet{checked}"
    if not pins_only(p):
        return f"{head}: blocked by {names}."
    one, many = _newer(p["blockers"], py)
    if n == 1:
        return f"{head}: blocked by a pin on {names} (a newer release {one})."
    return f"{head}: blocked by pins on {names} (newer releases of {_count(n, n)} {many})."


def _project_lede(data: dict, p: dict, ranks: dict[str, int] | None = None) -> str:
    """The project page's lede and meta description: where it installs from wheels before and on 3.15, then what blocks
    it (in its card's order) and how."""
    full = build_pages.PLATFORM_NAMES
    py, earlier = data["python"], _earlier(data)
    counted = [t for t in TARGETS if p[_outcome_field(data)][t] is not None]
    where = _join([full[t] for t in counted])
    if False not in p[_outcome_field(data)].values():
        text = f"On Python {py}, every package {p['name']} needs has a wheel on {where}, as on Python {earlier}."
        if left := _where(p, None, _outcome_field(data)):
            text += (
                f" {_join([full[t] for t in left])} isn't counted: it doesn't install from wheels alone there on Python "
                f"{earlier} either."
            )
        return text
    fails, works = _where(p, False, _outcome_field(data)), _where(p, True, _outcome_field(data))
    if works:
        on = f"on {_join([full[t] for t in fails])} (it still does on {_join([full[t] for t in works])})"
    else:
        on = "on any of them" if len(fails) > 1 else ""
    text = f"On Python {earlier}, {p['name']} installs from prebuilt wheels on {where}. On Python {py} it can't{' ' + on if on else ''}."
    return text + "".join(f" {line}." for line in project_lines(data, p, ranks))


def _share(data: dict, p: dict, ranks: dict[str, int] | None = None) -> str:
    """Links that post the page to X and Bluesky (their own compose pages: no script here) and its address to copy."""
    e = html.escape
    url, text = project_url(p, data["python"]), post_text(data, p, ranks)
    x = "https://x.com/intent/post?" + urlencode({"text": text, "url": url}, quote_via=quote)
    bluesky = "https://bsky.app/intent/compose?" + urlencode({"text": f"{text} {url}"}, quote_via=quote)
    return (
        '<p class="share-links">'
        f'<a class="share-link" href="{e(x, quote=True)}">Post on X</a> '
        f'<a class="share-link" href="{e(bluesky, quote=True)}">Post on Bluesky</a></p>'
        f'<p class="meta">This page: <code>{e(url)}</code></p>'
    )


def _platform_table(data: dict, p: dict) -> str:
    """Per platform: wheels on the earlier Pythons (where it counts at all) and its row's cell for 3.15."""
    e = html.escape
    earlier = _earlier(data)
    field = _outcome_field(data)
    rows = []
    for t in TARGETS:
        before = (
            '<td><span class="status s-wheel">✓ wheels</span></td>'
            if p[field][t] is not None
            else '<td><span class="status s-none" title="Not counted: no wheels-only install here on earlier Pythons">–</span></td>'
        )
        rows.append(f'<tr><th scope="row">{e(build_pages.PLATFORM_NAMES[t])}</th>{before}{_cell(p, t, field)}</tr>')
    return (
        build_campaigns.table_open(f"{p['repo']} by platform", "caption-platforms")
        + f'<thead><tr><th scope="col">Platform</th><th scope="col">Python {e(earlier)}</th>'
        f'<th scope="col">Python {e(data["python"])}</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _blockers_table(data: dict, p: dict) -> str:
    """Every package in the project's way, in its row's order, with the row's detail and way out."""
    e = html.escape
    rows = [
        f"<tr><td>{_blocker(b, data["python"])}</td><td>{e(_join([build_pages.PLATFORM_NAMES[t] for t in TARGETS if t in b['targets']]))}</td>"
        f"<td>{_way_out(b, data["python"])}</td></tr>"
        for b in _order(p)
    ]
    return (
        build_campaigns.table_open(f"What blocks {p['repo']}", "caption-blockers")
        + '<thead><tr><th scope="col">Blocked by</th><th scope="col">On</th><th scope="col">Way out</th></tr></thead><tbody>'
        + "".join(rows)
        + "</tbody></table></div>"
    )


def project_page(data: dict, p: dict, preview: dict | None = None, ranks: dict[str, int] | None = None) -> str:
    e = html.escape
    root, py, repo = PROJECT_ROOT, data["python"], p["repo"]
    title = project_headline(data, p)
    summary = _project_lede(data, p, ranks)
    url = project_url(p, data["python"])
    check = (
        '<aside class="check-box" aria-label="Check this project">'
        f'<p><strong>Check it yourself:</strong> <a href="{e(root)}check/?repo={e(repo, quote=True)}&amp;py={e(py, quote=True)}">'
        f"see which of {e(repo)}'s dependencies lack a wheel for Python {e(py)}, in your browser "
        '<span aria-hidden="true">→</span></a></p>'
        f'<p>It checks the repository as it is today, so it can differ from this snapshot. Is your own project affected? '
        f'<a href="{e(root)}check/?py={e(py, quote=True)}">Check your own repo</a>, or run '
        f"<code>uvx wheelgap requirements.txt -p {e(py)}</code>.</p></aside>"
    )
    dash = (
        f" A dash: not counted there, since it doesn't install from wheels alone on Python {e(_earlier(data))} there "
        "either."
        if None in p[_outcome_field(data)].values()
        else ""
    )
    legend = (_pills(data) if False in p[_outcome_field(data)].values() else "") + dash  # the pills' meanings only where they're shown
    status = (
        f'<section aria-labelledby="platforms"><h2 id="platforms">By platform</h2>'
        + (f"<p>{legend.strip()}</p>" if legend else "")
        + _platform_table(data, p)
        + "</section>"
    )
    if False in p[_outcome_field(data)].values():
        notes = []
        if pins_only(p):
            notes.append(
                "Every package in the way already has a release with the wheel, and version pins keep it out: the fix "
                "is a newer pin, in the project or in one of its dependencies."
            )
        if p.get("with_gap_wheels"):
            notes.append(_gap_note(p).removeprefix("<br>") + ".")
        blockers = (
            f'<section aria-labelledby="blockers"><h2 id="blockers">What blocks it</h2>'
            f"<p>{'Every package' if p.get('resolved', True) else 'The packages'} uv found no wheel for, each checked "
            "again with <code>pip download --only-binary=:all:</code>."
            + (
                ""
                if p.get("resolved", True)
                else " A version conflict stopped the search before it reached a set of releases that installs, so "
                "there may be more."
            )
            + "</p>"
            + _blockers_table(data, p)
            + "".join(f"<p>{note}</p>" for note in notes)
            + "</section>"
        )
    else:
        blockers = ""
    method = (
        '<section aria-labelledby="method"><h2 id="method">How this was checked</h2>'
        f"<p>Checked as <code>{e(p['install'])}</code>, at <a href=\"{e(_commit(p), quote=True)}\">{e(repo)}'s commit "
        f"{e(p['sha'][:7])}</a> on GitHub, with <code>uv pip compile --no-build</code> (wheels only) for each platform "
        f'and Python. The <a href="{UP}#method">Python {e(py)} projects page</a> has the details, and every other project.</p>'
        f'<p>Source data: <a href="{root}data/python-{e(py)}-projects.json">data/python-{e(py)}-projects.json</a>.</p>'
        "</section>"
    )
    content = (
        check
        + status
        + blockers
        + method
        + f'<p><a href="{UP}">All {len(data["projects"]):,} projects on Python {e(py)}</a> · '
        f'<a href="{root}platforms/">Wheel coverage by platform</a></p>'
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
{build_campaigns.stylesheets(root)}
  <link rel="icon" href="{root}favicon.svg" type="image/svg+xml">
</head>
<body>
{build_campaigns.site_header(root)}
  <header class="wrap" id="page_content">
    <p class="meta"><a href="{UP}">{e(f"Popular Python projects on Python {py}")}</a></p>
    <h1>{e(title)}</h1>
    <p class="lede">{e(summary)}</p>
    {_meta(data)}
    {_share(data, p, ranks) if p["repo"] not in NO_CARD else ""}
  </header>
  <main class="wrap">{content}</main>
{build_campaigns.FOOTER}
</body></html>
"""


def build(
    data_path: Path,
    site: Path,
    coverage: Path | None = None,
    previous: Path | None = None,
) -> Path:
    """coverage: data/coverage.json, for the download ranks the project cards and posts order blockers by."""
    data = load(data_path)
    load_upstream(data_path.with_name(f"python-{data['python']}-upstream.json"))  # optional: {} when absent (#314)
    changes = load_changes(data_path.with_name(f"python-{data['python']}-changes.json"))
    if previous is not None:
        previous_data = load(previous)
    elif isinstance(data.get("previous"), dict):
        previous_data = data["previous"]
    else:
        previous_data = load_previous(data_path.with_name(f"python-{data['python']}-previous.json"))
    ranks = load_ranks(coverage)
    out = site / _page_slug(data)
    out.mkdir(parents=True, exist_ok=True)
    # The link preview card, if share_cards.py installed one drawn from this data (see share_cards.install).
    preview = card(data, previous_data, changes) if (out / "og.png").is_file() else None
    # The package pages build_pages.py wrote, run first: a package in the lists links its page where it has one.
    names = {build_pages.canonical(b["package"]) for p in blocked(data) for b in p["blockers"]}
    pages = frozenset(n for n in names if (site / "p" / n / "index.html").is_file())
    path = out / "index.html"
    path.write_text(page(data, preview, pages, previous_data, changes), encoding="utf-8")
    # The changes feed, from data/python-3.15-changes.json beside the data file when there is one (#316).
    (out / "feed.xml").write_bytes(feed(data, changes))
    wanted = out / "most-wanted"
    wanted.mkdir(exist_ok=True)
    wanted_preview = most_wanted_card(data) if (wanted / "og.png").is_file() else None
    (wanted / "index.html").write_text(most_wanted_page(data, wanted_preview, pages), encoding="utf-8")
    urls = [_page_url(data), f"{_page_url(data)}most-wanted/"]
    if any("area" in p for p in data["projects"]):
        for area in AREAS:
            folder = out / area
            folder.mkdir(exist_ok=True)
            (folder / "index.html").write_text(area_page(data, area), encoding="utf-8")
            urls.append(f"{_page_url(data)}{area}/")
    for row in wanted_packages(data):  # a page of its own for each ranked package, with its card as its og:image
        folder = wanted / row["key"]
        folder.mkdir(parents=True, exist_ok=True)
        own = wanted_package_card(data, row) if (folder / "og.png").is_file() else None
        (folder / "index.html").write_text(wanted_package_page(data, row, own, pages), encoding="utf-8")
        urls.append(wanted_package_url(row, data["python"]))
    for p in data["projects"]:  # check() has made sure each repo is a safe OWNER/NAME
        folder = out / "p" / p["repo"]
        folder.mkdir(parents=True, exist_ok=True)
        has = p["repo"] not in NO_CARD and (folder / "og.png").is_file()
        own = project_card(data, p, ranks) if has else None
        (folder / "index.html").write_text(project_page(data, p, own, ranks), encoding="utf-8")
        urls.append(project_url(p, data["python"]))
    build_campaigns.add_to_sitemap(site, urls)
    return path


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4, 5):
        sys.exit("usage: build_python315_page.py DATA_JSON SITE [COVERAGE_JSON] [PREVIOUS_JSON]")
    written = build(
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        Path(sys.argv[3]) if len(sys.argv) >= 4 else None,
        Path(sys.argv[4]) if len(sys.argv) == 5 else None,
    )
    print(f"python-3.15: wrote {written}")

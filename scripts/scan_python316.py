"""A first look at Python 3.16 (#326): which of the top PyPI packages with compiled wheels already ship wheels for it.

    uv run --no-project --with "$WHEELGAP_INSTALL" python scripts/scan_python316.py data/coverage.json data/python-3.16.json

The packages are the TOP most downloaded in the night's scan (data/coverage.json) that ship compiled wheels (pure
false, no lookup error): pure-Python ones install on any Python anyway. For each, the files of its latest release on
PyPI (the one pip installs, from PyPI's JSON API) are matched against Python 3.16 on each platform the scan checks, by
wheelgap's own tag rules: "cp316" (a wheel built for 3.16), "abi3" (a stable-ABI wheel, which covers 3.16), "any" (a
wheel with no ABI tag, such as py3-none-PLATFORM) or "none" (no wheel there). For a cp316 wheel it keeps the newest
upload date, and from python.org the 3.16 releases so far, since an alpha's ABI can change: the page can then say which
releases were out when the wheel was uploaded, never which one it was built for, which the file doesn't say.

Extra data: if more than MAX_FAILED lookups fail it writes nothing and exits 1, so the previous file stays.
"""

from __future__ import annotations

import datetime
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import wheelgap
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from wheelgap.targets import build_targets

PYTHON = "3.16"
ABI = "cp316"
TOP = 100
MAX_FAILED = 5
WORKERS = 8
TIMEOUT = 20
USER_AGENT = "wheelgap-tracker (+https://wheelgap.github.io/tracker/)"
# All published releases, not only pre-releases: once 3.16.0 is out, the page must say so rather than name the last rc.
RELEASES_URL = "https://www.python.org/api/v2/downloads/release/?is_published=true"
RELEASE_NAME = re.compile(r"Python (3\.16\.\d+(?:(?:a|b|rc)\d+)?)")
RANK = {"cp316": 3, "abi3": 2, "any": 1, "none": 0}


def get_json(url: str) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.load(response)


def candidates(coverage: dict, top: int = TOP) -> list[dict]:
    """The `top` most downloaded packages in the scan that ship compiled wheels, most downloaded first."""
    ranked = sorted(coverage["packages"], key=lambda p: p["rank"])
    return [p for p in ranked if p.get("pure") is False and not p.get("error")][:top]


def platforms(coverage: dict) -> tuple[list[str], dict]:
    """The platforms the scan checks for its newest Python (not Pyodide, which has no 3.16 build), and their libc and
    macOS versions, as the scan's targets give them."""
    targets = [t for t in coverage["targets"] if not t["python"].endswith("t") and t["platform"] != "pyodide"]
    newest = max(targets, key=lambda t: tuple(int(x) for x in t["python"].split(".")))["python"]
    chosen = [t for t in targets if t["python"] == newest]
    first = chosen[0]
    return [t["platform"] for t in chosen], {k: first[k] for k in ("glibc", "musl", "macos")}


def classify(files: list[dict], targets: list) -> tuple[dict[str, str], str | None]:
    """Each platform's best wheel kind for Python 3.16 among the release's files, and the newest cp316 wheel's upload
    date (or None)."""
    results = {t.platform: "none" for t in targets}
    uploaded = None
    for f in files:
        name = f.get("filename", "")
        if not name.endswith(".whl"):
            continue
        try:
            tags = parse_wheel_filename(name)[3]
        except InvalidWheelFilename:
            continue
        for t in targets:
            matched = tags & t.tags
            if not matched:
                continue
            abis = {tag.abi for tag in matched}
            kind = "cp316" if ABI in abis else "abi3" if "abi3" in abis else "any"
            if RANK[kind] > RANK[results[t.platform]]:
                results[t.platform] = kind
            if kind == "cp316" and isinstance(f.get("upload_time_iso_8601"), str):
                day = f["upload_time_iso_8601"][:10]
                uploaded = max(uploaded or day, day)
    return results, uploaded


def releases() -> list[dict]:
    """The Python 3.16 releases so far, oldest first, from python.org; [] if it can't be asked."""
    try:
        answer = get_json(RELEASES_URL)
    except Exception as error:  # noqa: BLE001 - extra context: the page then names no releases
        print(f"::warning::scan_python316: no release list from python.org ({error})")
        return []
    found = {}
    for r in answer if isinstance(answer, list) else []:
        m = RELEASE_NAME.fullmatch(str(r.get("name", "")))
        if m and isinstance(r.get("release_date"), str):
            found[m[1]] = r["release_date"][:10]
    return [{"version": v, "date": d} for v, d in sorted(found.items(), key=lambda item: item[1])]


def lookup(package: dict) -> dict | None:
    try:
        doc = get_json(f"https://pypi.org/pypi/{package['name']}/json")
        return {"version": doc["info"]["version"], "files": doc["urls"]}
    except Exception:  # noqa: BLE001 - counted as a failed lookup
        return None


def scan(coverage: dict, fetch=lookup, release_list=releases, top: int = TOP, today: str | None = None) -> dict:
    plats, versions = platforms(coverage)
    targets = build_targets([PYTHON], plats, **versions)
    chosen = candidates(coverage, top)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        answers = list(pool.map(fetch, chosen))
    failed = [p["name"] for p, a in zip(chosen, answers) if a is None]
    if len(failed) > MAX_FAILED:
        raise RuntimeError(f"{len(failed)} lookups failed ({', '.join(failed[:10])})")
    packages = []
    for p, answer in zip(chosen, answers):
        if answer is None:
            continue
        results, uploaded = classify(answer["files"], targets)
        packages.append({"rank": p["rank"], "name": p["name"], "version": answer["version"], "results": results,
                         "uploaded": uploaded})  # fmt: skip
    return {
        "schema": 1,
        "generated": today or datetime.datetime.now(datetime.UTC).date().isoformat(),
        "python": PYTHON,
        "wheelgap": wheelgap.__version__,
        "top": top,
        "platforms": plats,
        **versions,
        "releases": release_list(),
        "packages": packages,
        "failed": failed,
    }


def main(coverage_path: Path, out: Path) -> None:
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
    try:
        data = scan(coverage)
    except RuntimeError as error:
        sys.exit(f"scan_python316: {error}; keeping the previous {out}")
    temporary = out.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    temporary.replace(out)
    with_wheel = sum("cp316" in p["results"].values() for p in data["packages"])
    print(f"python-3.16: {with_wheel} of {len(data['packages'])} packages ship a cp316 wheel")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: scan_python316.py COVERAGE_JSON OUT_JSON")
    main(Path(sys.argv[1]), Path(sys.argv[2]))

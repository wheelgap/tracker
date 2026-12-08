"""Add each waiting package's GitHub repository to data/python-3.15-upstream.json's "repos", for the Python 3.15
pages' "ask upstream" links (#343): a search of that repository's open issues for "3.15" where no issue is known.

    python3 scripts/python315_repos.py data/python-3.15-projects.json data/python-3.15-upstream.json

The packages are those a blocked project waits on (no release with the wheel yet). Each repository comes from the
package's own PyPI metadata (project_urls: Source, Repository and the like, then Homepage), github.com only, by
build_python315_page.github_repo(), the same rule the checker uses. A package already listed, or one with no github.com
source URL, is left as it is: no entry means no link, never a guessed one. A lookup that fails is skipped (run it again).
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

if __package__:  # imported as scripts.python315_repos (the tests)
    from . import build_pages, build_python315_page as page
else:
    import build_pages
    import build_python315_page as page

USER_AGENT = "wheelgap-tracker (+https://wheelgap.github.io/tracker/)"
TIMEOUT = 15


def pypi_info(name: str) -> dict | None:
    """The package's info from PyPI's JSON API (project_urls, home_page); None if the lookup fails."""
    request = urllib.request.Request(
        f"https://pypi.org/pypi/{build_pages.canonical(name)}/json",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            info = json.load(response).get("info") or {}
    except Exception as error:  # noqa: BLE001 - one bad answer skips the package, never the run
        print(f"python315_repos: {name}: {error}", file=sys.stderr)
        return None
    return info if isinstance(info, dict) else None


def waiting(data: dict) -> list[str]:
    """The packages blocked projects wait on (the ones the page links upstream), by canonical name."""
    names = {
        build_pages.canonical(b["package"])
        for p in page.blocked(data)
        for b in p["blockers"]
        if not b["fixed_in"]
    }
    return sorted(names)


def update(data: dict, upstream: dict, lookup=pypi_info) -> list[str]:
    """Add the repositories found for the waiting packages that have none yet; returns the names added."""
    repos = upstream.setdefault("repos", {})
    added = []
    for name in waiting(data):
        if name in repos:
            continue
        info = lookup(name)
        if info is not None and (repo := page.github_repo(info.get("project_urls"), info.get("home_page"))):
            repos[name] = repo
            added.append(name)
    upstream["repos"] = dict(sorted(repos.items()))
    return added


def main(data_path: Path, upstream_path: Path) -> None:
    data = page.load(data_path)
    upstream = json.loads(upstream_path.read_text(encoding="utf-8"))
    added = update(data, upstream)
    if problems := page.check_upstream(upstream):
        sys.exit(f"python315_repos: not written: {'; '.join(problems[:5])}")
    upstream_path.write_text(json.dumps(upstream, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"python315_repos: added {len(added)}: {', '.join(added) or 'none'}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python315_repos.py PROJECTS_JSON UPSTREAM_JSON")
    main(Path(sys.argv[1]), Path(sys.argv[2]))

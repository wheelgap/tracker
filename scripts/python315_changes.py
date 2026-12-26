"""Record which Python 3.15 projects changed status since the previous check (#316).

    python scripts/python315_changes.py data/python-3.15-previous.json data/python-3.15-projects.json \
        data/python-3.15-changes.json

`data/python-3.15-previous.json` is the last successful snapshot, copied aside before the new check overwrites it; the
page reads `data/python-3.15-projects.json`; the entries this writes are what let #323 ("fixed since launch") and the
project pages (#327) say "fixed on <date>" without keeping a dated snapshot every week: one entry per project whose
status changed, `{"repo", "date", "from", "to"}`, oldest first. Append-only for past days; today's entry is rewritten if
the check runs twice, so a project that went blocked and back the same day is no change at all.

A status is the project's own row in one word: "installs" when every target that was counted has wheels on 3.15,
"blocked" when any of them needs a source build or fails, "not counted" when nothing was counted (the page says the
same three things). A target that wasn't counted says nothing either way, so it never turns a row into a change.

Only the Python version, the baselines and the targets decide whether two files describe the same measurement. A different
wheelgap or uv is still compared: both are bumped every few days, so gating a weekly check on them would skip nearly every
week, and neither changes what a project's row says.
Repos are compared across both `projects` and `not_counted`. Repos that only one of the files has are skipped, since a
new or a dropped repo is not a status change. A changes file
that can't be read is not overwritten - the check stops instead, because the history it holds can't be rebuilt.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

if __package__:  # imported as scripts.python315_changes (the tests, the weekly job)
    from . import build_python315_page as page
else:  # run as python scripts/python315_changes.py
    import build_python315_page as page

class Malformed(ValueError):
    """A changes file this script won't write over."""


def status(p: dict) -> str:
    """The project's row in one word, from its py315 (a true, false or null per target): "blocked" if any counted
    target fails, else "installs" if any counted target has the wheels, else "not counted"."""
    values = list(p["py315"].values())
    if False in values:
        return "blocked"
    return "installs" if True in values else "not counted"


def _statuses(snapshot: dict) -> dict[str, tuple[str, str]]:
    rows = {p["repo"].lower(): (p["repo"], status(p)) for p in snapshot["projects"]}
    for p in snapshot["not_counted"]:
        rows.setdefault(p["repo"].lower(), (p["repo"], "not counted"))
    return rows


def diff(previous: dict, current: dict, day: str) -> list[dict]:
    """One entry per repo that is in both files and changed status, in the current file's order."""
    before = _statuses(previous)
    entries = []
    for key, (repo, to) in _statuses(current).items():
        if key in before:
            _, frm = before[key]
            if frm != to:
                entries.append({"repo": repo, "date": day, "from": frm, "to": to})
    return entries


def merge(day_entries: list[dict], entries: list[dict]) -> list[dict]:
    """Fold a second check on the same day into that day's entries: a project's day runs from the first `from` to the
    latest `to`, and a project that ended the day where it started is no change at all."""
    seen = {e["repo"]: dict(e) for e in day_entries}
    for e in entries:
        if e["repo"] in seen:
            seen[e["repo"]].update(to=e["to"])
        else:
            seen[e["repo"]] = dict(e)
    kept = [e for e in seen.values() if e["from"] != e["to"]]
    return sorted(kept, key=lambda e: e["repo"])


def read_changes(path: Path) -> list[dict]:
    """The entries in a changes file: [] for a missing file, Malformed for one this script mustn't write over."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, RecursionError) as e:
        raise Malformed(f"{path} isn't readable JSON ({type(e).__name__})") from e
    if problems := page.check_changes(data):
        raise Malformed(f"{path}: {'; '.join(problems[:5])}")
    return data


def keep_previous(current_path: Path, previous_path: Path) -> bool:
    """Copy a valid current snapshot (without any nested previous key) to previous_path before a refresh."""
    if not current_path.is_file():
        return False
    snapshot = page.load(current_path)
    snapshot.pop("previous", None)
    previous_path.write_text(json.dumps(snapshot, indent=1) + "\n", encoding="utf-8")
    return True


def update(previous_path: Path, current_path: Path, changes_path: Path) -> dict | str:
    """Record the check's entries, keeping the file's earlier days: {"date", "entries"} for what was written, or why
    nothing was compared."""
    current = page.load(current_path)  # the page's own check: an unpublished file records nothing
    changes = read_changes(changes_path)
    if not previous_path.exists():
        return f"no {previous_path}, nothing to compare"
    previous = page.load(previous_path)  # the page's check here too: an unreadable snapshot fails loudly, not with a KeyError in status()
    for key in ("python", "baselines", "targets"):
        if previous.get(key) != current.get(key):
            return f"{key} {previous.get(key)} -> {current.get(key)}, so differences aren't the projects'"
    day = current["generated"][:10]
    entries = merge([e for e in changes if e["date"] == day], diff(previous, current, day))
    changes = [e for e in changes if e["date"] != day] + entries
    changes.sort(key=lambda e: (e["date"], e["repo"]))
    changes_path.write_text(json.dumps(changes, separators=(",", ":")) + "\n", encoding="utf-8")
    return {"date": day, "entries": entries}


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--keep-previous":
        kept = keep_previous(Path(sys.argv[2]), Path(sys.argv[3]))
        print(f"previous: {'saved' if kept else 'missing'} {sys.argv[3]}")
    else:
        previous, current, changes = (Path(p) for p in sys.argv[1:4])
        result = update(previous, current, changes)
        if isinstance(result, str):
            print(f"changes: nothing recorded ({result})")
        else:
            print(f"changes: {result['date']}, {len(result['entries'])} project(s) changed")

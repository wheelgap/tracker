"""data/python-3.15-changes.json (#316): which projects changed status since the previous check."""

import json
import tempfile
import unittest
from pathlib import Path

from scripts import python315_changes

TARGETS = ["linux-x86_64", "macos-arm64", "win-amd64"]


def data(projects, generated="2026-12-08", python="3.15", wheelgap="0.12.0", uv="0.9.0", not_counted=()):
    return {
        "generated": generated,
        "python_released": "2026-10-07",
        "baselines": ["3.13"],
        "python": python,
        "uv": uv,
        "wheelgap": wheelgap,
        "glibc": "2.17",
        "macos": "11.0",
        "targets": TARGETS,
        "candidates": len(projects) + len(not_counted),
        "candidates_python": len(projects) + len(not_counted),
        "candidates_other": 0,
        "projects": projects,
        "not_counted": list(not_counted),
    }


def project(repo, values, name=None):
    """A row from one py315 value per target: true (wheels on 3.15), false (not) or null (not counted)."""
    py = dict(zip(TARGETS, values, strict=True))
    failing = [t for t, ok in py.items() if ok is False]
    p = {
        "repo": repo,
        "sha": "0123456789abcdef0123456789abcdef01234567",
        "stars": 100,
        "name": name or repo.split("/")[1],
        "install": "uv pip install .",
        "py315": py,
        "blockers": [],
    }
    if failing:
        p["blockers"] = [{"package": "demo-pkg", "version": "1.0", "fixed_in": None, "has_sdist": True, "targets": failing}]
    return p


class StatusTests(unittest.TestCase):
    def test_installs_when_every_counted_target_has_wheels(self):
        self.assertEqual(python315_changes.status(project("a/b", [True, True, True])), "installs")

    def test_blocked_when_one_target_needs_a_source_build(self):
        self.assertEqual(python315_changes.status(project("a/b", [True, False, True])), "blocked")

    def test_a_target_that_was_not_counted_says_nothing(self):
        self.assertEqual(python315_changes.status(project("a/b", [True, True, None])), "installs")
        self.assertEqual(python315_changes.status(project("a/b", [False, None, None])), "blocked")

    def test_not_counted_when_no_target_was_counted(self):
        self.assertEqual(python315_changes.status({"py315": dict.fromkeys(TARGETS)}), "not counted")


class DiffTests(unittest.TestCase):
    def test_a_fixed_project_is_recorded(self):
        previous = data([project("pallets/flask", [True, False, True])], generated="2026-12-01")
        current = data([project("pallets/flask", [True, True, True])])
        self.assertEqual(
            python315_changes.diff(previous, current, "2026-12-08"),
            [{"repo": "pallets/flask", "date": "2026-12-08", "from": "blocked", "to": "installs"}],
        )

    def test_a_regression_is_recorded(self):
        previous = data([project("numpy/numpy", [True, True, True])], generated="2026-12-01")
        current = data([project("numpy/numpy", [True, False, True])])
        self.assertEqual(
            [e["to"] for e in python315_changes.diff(previous, current, "2026-12-08")], ["blocked"]
        )

    def test_an_unmoved_project_records_nothing(self):
        rows = [project("pallets/flask", [True, True, True]), project("numpy/numpy", [True, False, True])]
        previous = data([dict(p) for p in rows], generated="2026-12-01")
        self.assertEqual(python315_changes.diff(previous, data(rows), "2026-12-08"), [])

    def test_new_and_dropped_repos_are_not_changes(self):
        previous = data([project("old/gone", [True, True, True])], generated="2026-12-01")
        current = data([project("new/one", [True, False, False]), project("old/gone", [True, True, True])])
        self.assertEqual(python315_changes.diff(previous, current, "2026-12-08"), [])

    def test_a_target_still_not_counted_does_not_make_a_change(self):
        previous = data([project("a/b", [True, True, None])], generated="2026-12-01")
        current = data([project("a/b", [True, True, None])])
        self.assertEqual(python315_changes.diff(previous, current, "2026-12-08"), [])

    def test_entries_follow_the_current_files_order(self):
        previous = data(
            [project("b/b", [True, False, True]), project("a/a", [True, False, True])], generated="2026-12-01"
        )
        current = data([project("b/b", [True, True, True]), project("a/a", [True, True, True])])
        self.assertEqual([e["repo"] for e in python315_changes.diff(previous, current, "2026-12-08")], ["b/b", "a/a"])


class MergeTests(unittest.TestCase):
    def test_a_second_check_the_same_day_extends_the_first(self):
        first = [{"repo": "a/b", "date": "2026-12-08", "from": "blocked", "to": "installs"}]
        second = [{"repo": "a/b", "date": "2026-12-08", "from": "installs", "to": "blocked"}]
        self.assertEqual(python315_changes.merge(first, second), [])

    def test_a_mid_day_reversal_is_no_change_and_a_new_change_is_kept(self):
        first = [{"repo": "a/b", "date": "2026-12-08", "from": "blocked", "to": "installs"}]
        second = [{"repo": "c/d", "date": "2026-12-08", "from": "blocked", "to": "installs"}]
        self.assertEqual([e["repo"] for e in python315_changes.merge(first, second)], ["a/b", "c/d"])


class UpdateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.changes = self.root / "python-3.15-changes.json"

    def snapshot(self, name, **kw):
        path = self.root / name
        path.write_text(json.dumps(data(**kw)), encoding="utf-8")
        return path

    def test_it_records_the_day_and_keeps_the_earlier_days(self):
        self.changes.write_text(
            json.dumps([{"repo": "x/y", "date": "2026-12-01", "from": "blocked", "to": "installs"}]), encoding="utf-8"
        )
        previous = self.snapshot("previous.json", projects=[project("a/b", [True, False, True])], generated="2026-12-01")
        current = self.snapshot("projects.json", projects=[project("a/b", [True, True, True])])
        result = python315_changes.update(previous, current, self.changes)
        self.assertEqual(
            result["entries"], [{"repo": "a/b", "date": "2026-12-08", "from": "blocked", "to": "installs"}]
        )
        written = json.loads(self.changes.read_text(encoding="utf-8"))
        self.assertEqual([(e["date"], e["repo"]) for e in written], [("2026-12-01", "x/y"), ("2026-12-08", "a/b")])

    def test_a_still_week_writes_no_entry(self):
        rows = [project("a/b", [True, True, True])]
        previous = self.snapshot("previous.json", projects=[dict(p) for p in rows], generated="2026-12-01")
        current = self.snapshot("projects.json", projects=rows)
        self.assertEqual(python315_changes.update(previous, current, self.changes)["entries"], [])
        self.assertEqual(json.loads(self.changes.read_text(encoding="utf-8")), [])

    def test_without_a_previous_snapshot_nothing_is_recorded(self):
        current = self.snapshot("projects.json", projects=[project("a/b", [True, True, True])])
        result = python315_changes.update(self.root / "previous.json", current, self.changes)
        self.assertIn("nothing to compare", result)
        self.assertFalse(self.changes.exists())

    def test_a_different_wheelgap_still_compares_the_projects(self):
        # wheelgap ships every couple of days and uv about weekly: gating on them would skip nearly every weekly check.
        previous = self.snapshot(
            "previous.json", projects=[project("a/b", [True, False, True])], generated="2026-12-01", wheelgap="0.11.0"
        )
        current = self.snapshot("projects.json", projects=[project("a/b", [True, True, True])], wheelgap="0.12.0")
        self.assertEqual(
            python315_changes.update(previous, current, self.changes)["entries"],
            [{"repo": "a/b", "date": "2026-12-08", "from": "blocked", "to": "installs"}],
        )

    def test_a_different_python_version_is_not_the_projects_change(self):
        previous_project = project("a/b", [True, False, True])
        previous_project["py314t"] = previous_project.pop("py315")
        previous = self.snapshot(
            "previous.json", projects=[previous_project], generated="2026-12-01", python="3.14t"
        )
        current = self.snapshot("projects.json", projects=[project("a/b", [True, True, True])])
        result = python315_changes.update(previous, current, self.changes)
        self.assertIn("python", result)
        self.assertFalse(self.changes.exists())

    def test_an_unreadable_previous_snapshot_fails_before_status(self):
        previous = self.root / "previous.json"
        previous.write_text('{"projects": [{"repo": "a/b"}]}', encoding="utf-8")
        current = self.snapshot("projects.json", projects=[project("a/b", [True, True, True])])
        with self.assertRaises(SystemExit):
            python315_changes.update(previous, current, self.changes)
        self.assertFalse(self.changes.exists())

    def test_a_changes_file_it_cannot_read_is_not_overwritten(self):
        self.changes.write_text('{"days": []}', encoding="utf-8")
        previous = self.snapshot("previous.json", projects=[project("a/b", [True, False, True])], generated="2026-12-01")
        current = self.snapshot("projects.json", projects=[project("a/b", [True, True, True])])
        with self.assertRaises(python315_changes.Malformed):
            python315_changes.update(previous, current, self.changes)
        self.assertEqual(self.changes.read_text(encoding="utf-8"), '{"days": []}')

    def test_projects_crossing_counted_sections_are_recorded(self):
        previous = self.snapshot(
            "previous.json",
            generated="2026-12-01",
            projects=[project("sample/leaves", [False, None, None]), project("sample/dropped", [True, True, True])],
            not_counted=[{"repo": "Sample/Joins", "stars": 100, "why": "not_wheels_before"}],
        )
        current = self.snapshot(
            "projects.json",
            projects=[project("sample/joins", [True, None, None]), project("sample/new", [True, True, True])],
            not_counted=[{"repo": "sample/leaves", "stars": 100, "why": "not_wheels_before"}],
        )
        result = python315_changes.update(previous, current, self.changes)
        self.assertEqual(
            result["entries"],
            [
                {"repo": "sample/joins", "date": "2026-12-08", "from": "not counted", "to": "installs"},
                {"repo": "sample/leaves", "date": "2026-12-08", "from": "blocked", "to": "not counted"},
            ],
        )
        self.assertEqual(python315_changes.page.check_changes(result["entries"]), [])

    def test_changes_that_the_page_rejects_are_not_overwritten(self):
        rows = [project("sample/same", [True, True, True])]
        previous = self.snapshot("previous.json", projects=rows, generated="2026-12-01")
        current = self.snapshot("projects.json", projects=rows)
        entry = {"repo": "sample/valid", "date": "2026-12-01", "from": "blocked", "to": "installs"}
        for invalid in (
            {"repo": "not-a-repo"},
            {"date": "2026-02-30"},
            {"to": "unknown"},
            {"to": "blocked"},
        ):
            with self.subTest(invalid=invalid):
                original = json.dumps([entry | invalid])
                self.changes.write_text(original, encoding="utf-8")
                with self.assertRaises(python315_changes.Malformed):
                    python315_changes.update(previous, current, self.changes)
                self.assertEqual(self.changes.read_text(encoding="utf-8"), original)

    def test_a_snapshot_that_fails_the_page_check_records_nothing(self):
        previous = self.snapshot("previous.json", projects=[project("a/b", [True, False, True])], generated="2026-12-01")
        row = project("a/b", [True, False, True])
        row["blockers"] = []  # a failing target without the package that stops it: check() refuses the file
        current = self.snapshot("projects.json", projects=[row])
        with self.assertRaises(SystemExit):
            python315_changes.update(previous, current, self.changes)
        self.assertFalse(self.changes.exists())

    def test_keep_previous_saves_valid_snapshot_without_nested_previous(self):
        current_data = data([project("a/b", [True, True, True])], generated="2026-12-08")
        current_data["previous"] = data([project("a/b", [True, False, True])], generated="2026-12-01")
        current = self.root / "projects.json"
        previous = self.root / "previous.json"
        current.write_text(json.dumps(current_data), encoding="utf-8")

        self.assertTrue(python315_changes.keep_previous(current, previous))
        saved = json.loads(previous.read_text(encoding="utf-8"))
        self.assertEqual(saved["generated"], "2026-12-08")
        self.assertNotIn("previous", saved)
        self.assertFalse(python315_changes.keep_previous(self.root / "missing.json", previous))


if __name__ == "__main__":
    unittest.main()

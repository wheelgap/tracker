"""scripts/scan_python316.py (#326): matching a release's files against Python 3.16 with wheelgap's tag rules. Needs
wheelgap (check.yml runs it with the checker's pin, beside test_check_driver.py); skipped without it. Offline: PyPI and
python.org are stood in for."""

import pytest

pytest.importorskip("wheelgap")

from scripts import scan_python316 as scan_mod  # noqa: E402

TARGETS = [{"label": f"{py} {plat}", "python": py, "platform": plat, "glibc": "2.36", "musl": "1.2", "macos": "14.0"}
           for py in ("3.14", "3.15", "3.15t") for plat in ("linux-x86_64", "macos-arm64", "win-amd64", "pyodide")]  # fmt: skip


def coverage(*packages):
    return {"targets": TARGETS, "packages": list(packages)}


def wheel(name, uploaded="2026-11-20T10:00:00.000000Z"):
    return {"filename": name, "upload_time_iso_8601": uploaded}


FILES = {
    "early": [
        wheel("early-1.0-cp316-cp316-manylinux_2_28_x86_64.whl", "2026-11-12T09:00:00.000000Z"),
        wheel("early-1.0-cp316-cp316-macosx_11_0_arm64.whl", "2026-11-20T09:00:00.000000Z"),
        wheel("early-1.0-cp311-abi3-win_amd64.whl"),
        wheel("early-1.0-cp316-cp316t-win_amd64.whl"),  # free-threaded: not counted for 3.16
        {"filename": "early-1.0.tar.gz", "upload_time_iso_8601": "2026-11-12T09:00:00.000000Z"},
    ],
    "abi": [wheel("abi-2.0-cp39-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"),
            wheel("abi-2.0-cp39-abi3-macosx_15_0_arm64.whl")],  # macOS 15 is newer than the 14.0 checked
    "tool": [wheel("tool-3.0-py3-none-manylinux_2_17_x86_64.whl"), wheel("tool-3.0-py3-none-win_amd64.whl")],
    "old": [wheel("old-1.0-cp315-cp315-manylinux_2_28_x86_64.whl"), {"filename": "old-1.0.tar.gz"}],
}  # fmt: skip


def fetch(package):
    return {"version": "1.0", "files": FILES[package["name"]]}


def releases():
    return [{"version": "3.16.0a1", "date": "2026-10-13"}, {"version": "3.16.0a2", "date": "2026-11-10"}]


def test_each_platform_gets_its_best_wheel_for_316_and_the_newest_cp316_upload():
    cov = coverage(
        {"rank": 1, "name": "early", "pure": False, "error": None},
        {"rank": 2, "name": "pure-one", "pure": True, "error": None},  # installs anywhere: not asked about
        {"rank": 3, "name": "abi", "pure": False, "error": None},
        {"rank": 4, "name": "broken", "pure": False, "error": "lookup failed"},
        {"rank": 5, "name": "tool", "pure": False, "error": None},
        {"rank": 6, "name": "old", "pure": False, "error": None},
    )
    data = scan_mod.scan(cov, fetch=fetch, release_list=releases, today="2026-12-08")
    assert data["platforms"] == ["linux-x86_64", "macos-arm64", "win-amd64"]
    assert (data["glibc"], data["musl"], data["macos"]) == ("2.36", "1.2", "14.0")
    got = {p["name"]: (p["results"], p["uploaded"]) for p in data["packages"]}
    assert got == {
        "early": ({"linux-x86_64": "cp316", "macos-arm64": "cp316", "win-amd64": "abi3"}, "2026-11-20"),
        "abi": ({"linux-x86_64": "abi3", "macos-arm64": "none", "win-amd64": "none"}, None),
        "tool": ({"linux-x86_64": "any", "macos-arm64": "none", "win-amd64": "any"}, None),
        "old": ({"linux-x86_64": "none", "macos-arm64": "none", "win-amd64": "none"}, None),
    }
    from scripts import build_python316_page

    assert build_python316_page.check({**data, "top": 100}) == []


def test_only_the_top_compiled_packages_are_asked_about():
    cov = coverage(*({"rank": r, "name": f"p{r}", "pure": r % 2 == 0, "error": None} for r in range(1, 11)))
    assert [p["name"] for p in scan_mod.candidates(cov, top=3)] == ["p1", "p3", "p5"]


def test_too_many_failed_lookups_write_nothing(tmp_path, monkeypatch):
    cov = coverage(*({"rank": r, "name": f"p{r}", "pure": False, "error": None} for r in range(1, 10)))
    with pytest.raises(RuntimeError, match="lookups failed"):
        scan_mod.scan(cov, fetch=lambda p: None, release_list=list)
    few = scan_mod.scan(cov, fetch=lambda p: None if p["rank"] <= scan_mod.MAX_FAILED else {"version": "1", "files": []},
                        release_list=list)  # fmt: skip
    assert few["failed"] == [f"p{r}" for r in range(1, scan_mod.MAX_FAILED + 1)] and len(few["packages"]) == 9 - scan_mod.MAX_FAILED

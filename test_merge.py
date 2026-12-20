#!/usr/bin/env python3
"""Tests for merge_entries / _unique_ids / retarget in install.py.

Run: python test_merge.py
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.argv = ["install.py"]
import install  # noqa: E402

PROFILE = ("F008", "K2 Plus", ["0.4"])
PLA_BASE = "Generic PLA @Creality K2 Plus 0.4 nozzle"
FAILS = []


def check(cond, msg):
    if cond:
        print(f"  ok   {msg}")
    else:
        print(f"  FAIL {msg}")
        FAILS.append(msg)


def ent(name, i, inherits=PLA_BASE, material="PLA"):
    return {
        "base": {"name": name, "id": i},
        "kvParam": {"inherits": inherits, "filament_type": material},
    }


def db(*entries):
    lst = [json.loads(json.dumps(e)) for e in entries]
    return {"result": {"list": lst, "count": len(lst)}}


def ids(d):
    return [x["base"]["id"] for x in d["result"]["list"]]


def test_ids_unique_after_merge():
    print("ids stay unique when incoming entries collide with the library")
    d = db(ent("Existing A", "99010"), ent("Existing B", "00001"))
    incoming = [ent("Overture PLA Basic", "99010"), ent("Sunlu PLA+ 2.0", "99010")]
    added, skipped, updated = install.merge_entries(d, incoming, PROFILE)
    got = ids(d)
    check(len(got) == len(set(got)), f"no duplicate ids: {got}")
    check(added == ["Overture PLA Basic", "Sunlu PLA+ 2.0"], "both entries added")
    check(d["result"]["list"][0]["base"]["id"] == "99010", "pre-existing entry untouched")


def test_free_id_kept():
    print("a non-colliding id is kept as-is")
    d = db(ent("Existing A", "99010"))
    install.merge_entries(d, [ent("Fresh", "77777")], PROFILE)
    check(d["result"]["list"][-1]["base"]["id"] == "77777", "77777 kept")


def test_collision_new_vs_new():
    print("two new entries sharing one id both get distinct ids")
    d = db()
    install.merge_entries(d, [ent("A", "12345"), ent("B", "12345")], PROFILE)
    got = ids(d)
    check(len(set(got)) == 2 and all(g.startswith("U") or g == "12345" for g in got), f"{got}")


def test_deterministic():
    print("generated ids are stable between runs")
    r = []
    for _ in range(2):
        d = db(ent("Taken", "99010"))
        install.merge_entries(d, [ent("MarsWork PLA Basic", "99010")], PROFILE)
        r.append(d["result"]["list"][-1]["base"]["id"])
    check(r[0] == r[1], f"same id both runs: {r}")


def test_existing_duplicates_untouched():
    print("pre-existing duplicates in the library are not rewritten")
    d = db(ent("Old A", "01001"), ent("Old B", "01001"))
    install.merge_entries(d, [ent("New", "01001")], PROFILE)
    check(ids(d)[:2] == ["01001", "01001"], "old entries untouched")
    check(ids(d)[2] != "01001", f"new entry renamed: {ids(d)}")


def test_replace_updates_entry():
    print("replace=True updates an existing entry by name")
    d = db(ent("Tecbears PLA", "00001"))
    added, skipped, updated = install.merge_entries(d, [ent("Tecbears PLA", "00001")], PROFILE, replace=True)
    check(updated == ["Tecbears PLA"], "reported as updated")
    check(len(d["result"]["list"]) == 1, "no duplicate entry added")


def test_basic_install_never_overwrites():
    print("basic install (replace=False) skips existing entries")
    d = db(ent("Tecbears PLA", "00001"))
    before = json.dumps(d, sort_keys=True)
    added, skipped, updated = install.merge_entries(d, [ent("Tecbears PLA", "00001")], PROFILE, replace=False)
    check(added == [] and updated == [] and skipped == ["Tecbears PLA"], "skipped, not updated")
    check(json.dumps(d, sort_keys=True) == before, "database unchanged")


def test_retarget_material():
    print("retarget never keeps a different material's base profile")
    inherits = {"fdm_filament_abs", PLA_BASE}
    e = ent("Tecbears PLA", "00001", inherits="fdm_filament_abs")
    out = install.retarget(e, PROFILE, inherits, "PLA")
    check(out["kvParam"]["inherits"] == PLA_BASE, f"got {out['kvParam']['inherits']!r}")


def test_source_entries_unique():
    print("printer_entries.json has unique ids")
    entries = json.load(open(HERE / "printer_entries.json", encoding="utf-8"))
    got = [e["base"]["id"] for e in entries]
    check(len(got) == len(set(got)), f"{len(entries)} entries, {len(set(got))} unique ids")


def test_source_install_simulation():
    print("full install simulation onto a copy of the K2 database")
    snapshot = HERE / "k2_material_database.json"
    if not snapshot.exists():
        print("  skip (no k2_material_database.json snapshot)")
        return
    d = json.load(open(snapshot, encoding="utf-8"))
    entries = json.load(open(HERE / "printer_entries.json", encoding="utf-8"))
    before = len(d["result"]["list"])
    # factory duplicates (e.g. 13x 'Main PETG-CF' sharing one id) already exist and are
    # not ours to rewrite - the check is that WE introduce no new duplicates
    old = [x["base"]["id"] for x in d["result"]["list"]]
    added, skipped, updated = install.merge_entries(d, entries, install.target_profile(d))
    new = [(x["base"]["id"], x["base"]["name"]) for x in d["result"]["list"][before:]]
    check(all(i not in old for i, _ in new), f"every added entry has a fresh id: {[n for _, n in new][:3]}...")
    check(len({i for i, _ in new}) == len(new), "added entries have distinct ids")
    check(len(d["result"]["list"]) == before + len(added), f"count consistent ({before} + {len(added)})")
    check(d["result"]["count"] == len(d["result"]["list"]), "result count field matches list")


def test_overrides_survive_outside_the_repo():
    print("overrides file lives outside the downloaded copy")
    repo = HERE.resolve()
    target = Path(install.OVERRIDES_FILE).resolve()
    check(target != repo / "preset_overrides.json", f"not next to install.py ({target})")
    check(repo not in target.parents, "not inside the repo/temp download")


def test_printer_override_applied_without_mutating_source():
    print("apply_printer_override merges edits into a copy")
    saved = install.OVERRIDES_FILE
    import tempfile
    tmpdir = tempfile.mkdtemp()
    try:
        install.OVERRIDES_FILE = Path(tmpdir) / "preset_overrides.json"
        install.save_overrides({"Tecbears PLA": {"printer": {"nozzle_temperature": "215", "filament_density": "1.3"}}})
        e = ent("Tecbears PLA", "00001")
        e["base"]["density"] = 1.24
        out = install.apply_printer_overrides("Tecbears PLA", e)
        check(out["kvParam"]["nozzle_temperature"] == "215", "override applied")
        check(out["base"]["density"] == 1.3, "density mapped to base")
        check("nozzle_temperature" not in e["kvParam"], "input entry not mutated")
    finally:
        install.OVERRIDES_FILE = saved


if __name__ == "__main__":
    for t in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        t()
    print()
    if FAILS:
        print(f"{len(FAILS)} FAILED")
        sys.exit(1)
    print("all tests passed")

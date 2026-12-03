"""Server-level checks for tools that had no direct test: project lifecycle, databases, logs, saves and error paths."""
import json

import pytest

import server
from tools.lore import db as lore_db
from tools.papyrus_api import api as api_db

pytestmark = pytest.mark.fakegame


def test_seed_release_and_check_compat(npc_plugin):
    seeded = server.seed_ids("TestMod.esp")
    assert "error" not in seeded, seeded
    assert (npc_plugin.parent / "TestMod" / "ids.json").is_file()
    assert server.check_save_compat("TestMod.esp")["verdict"] == "no_baseline"
    assert "error" not in server.release_plugin("TestMod.esp", "1.0")
    assert server.check_save_compat("TestMod.esp")["verdict"] == "ok"
    assert "error" in server.release_plugin("Nope.esp", "1.0")
    assert "error" in server.check_save_compat("Nope.esp")


def test_migrate_runs_pending_migration_and_status_reports_it(npc_plugin):
    mig = npc_plugin.parent / "TestMod" / "migrations"
    mig.mkdir(parents=True)
    (mig / "0001_global.py").write_text(
        "def apply(ctx):\n    ctx.tool('create_global', editor_id='TestMigGlob', value=1.0)\n", encoding="utf-8")
    dry = server.migrate_plugin("TestMod.esp", dry_run=True, package=False)
    assert "error" not in dry, dry
    res = server.migrate_plugin("TestMod.esp", package=False)
    assert "error" not in res, res
    assert "TestMigGlob" in str(server.get_record("TestMigGlob", plugins=["Skyrim.esm", str(npc_plugin)]))
    assert "0001" in json.dumps(server.plugin_status("TestMod.esp"))
    assert "error" in server.migrate_plugin("Nope.esp")


def test_generate_seq_writes_and_removes_the_file(npc_plugin):
    res = server.generate_seq("TestMod.esp")
    assert "error" not in res, res
    seq = npc_plugin.parent / "SEQ" / "TestMod.seq"
    assert seq.is_file()
    assert "error" not in server.generate_seq("TestMod.esp", remove=True)
    assert not seq.exists()


def test_inspect_save_and_papyrus_log_without_folders(sandbox, monkeypatch, tmp_path):
    empty = tmp_path / "nothing"
    monkeypatch.setenv("SKYRIM_SAVES_DIR", str(empty))
    monkeypatch.setenv("SKYRIM_LOG_DIR", str(empty))
    monkeypatch.setattr("tools.records.save_inspect.default_save_dirs", lambda: [empty])
    monkeypatch.setattr("tools.papyrus.papyrus_log.default_log_dirs", lambda: [empty])
    assert "error" in server.inspect_save()
    assert "error" in server.read_papyrus_log()


def test_papyrus_log_groups_errors_and_lists_logs(sandbox, monkeypatch, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "Papyrus.0.log").write_text(
        "[12/02/2026 - 09:00:00PM] error: Cannot call X() on a None object, aborting function call\n"
        "[12/02/2026 - 09:00:01PM] Info: hello\n", encoding="utf-8")
    monkeypatch.setattr("tools.papyrus.papyrus_log.default_log_dirs", lambda: [logs])
    assert any("Papyrus.0.log" in str(x) for x in server.read_papyrus_log(list_logs=True)["logs"])
    res = server.read_papyrus_log(level="error")
    assert "error" not in res, res
    assert "None object" in json.dumps(res)


def test_inspect_save_lists_saves_in_folder(sandbox, monkeypatch, tmp_path):
    saves = tmp_path / "saves"
    saves.mkdir()
    monkeypatch.setattr("tools.records.save_inspect.default_save_dirs", lambda: [saves])
    res = server.inspect_save(list_saves=True)
    assert res["folder"] == str(saves) and res["saves"] == []


def test_lore_tools_without_and_with_a_database(monkeypatch, tmp_path):
    monkeypatch.setattr(lore_db, "db_path", lambda: tmp_path / "lore.db")
    assert "error" in server.lore_status()
    assert "error" in server.lore_search("dwemer")
    assert "error" in server.build_lore_db("bogus")
    assert "error" in server.build_lore_db("uesp-dump")
    lore_db.connect(create=True).close()
    assert "error" not in server.lore_status()
    assert "error" in server.lore_get("Lore:Missing")


def test_api_tools_without_and_with_a_database(monkeypatch, tmp_path):
    monkeypatch.setattr(api_db, "db_path", lambda: tmp_path / "api.db")
    assert "error" in server.api_status()
    assert "error" in server.api_search("OnHit")
    assert "error" in server.build_api_db("bogus")
    assert "error" in server.build_api_db("ckwiki-dump")
    api_db.connect(create=True).close()
    assert "error" in server.api_get("NoSuchScript")


def test_reload_tools_reloads_modules():
    # reloading re-creates classes such as EditError, so run it in a separate process to keep other tests intact
    import subprocess
    import sys
    from pathlib import Path
    root = Path(server.__file__).resolve().parent
    code = "import json, server; print(json.dumps(server.reload_tools()))"
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert not res.get("failed"), res


def test_extract_script_reports_missing_names(sandbox, tmp_path):
    res = server.extract_script(["ZzzNoSuchScript"], dest=str(tmp_path / "out"))
    assert "ZzzNoSuchScript" in json.dumps(res)


def test_script_edit_tools_reject_unknown_scripts(npc_plugin):
    assert "error" in server.edit_script("TestMod.esp", "ZzzNoScript")
    assert "error" in server.add_script_trace("TestMod.esp", "ZzzNoScript")


def test_add_quest_rejects_unknown_kind_and_npc(npc_plugin):
    assert "error" in server.add_quest("bogus", "TestSven", {}, "TestMod.esp")
    assert "error" in server.add_quest("fetch", "ZzzNoSuchNpc", {}, "TestMod.esp")


def test_item_tools_reject_bad_input(npc_plugin):
    assert "error" in server.create_scroll("TestMod.esp", "TestScroll", "Scroll", [{"effect": "ZzzNoEffect"}])
    assert "error" in server.create_spell_tome("TestMod.esp", "TestTome", "Tome", "ZzzNoSpell")
    assert "error" in server.create_projectile("TestMod.esp", "TestProj", source="ZzzNoProjectile")


def test_placement_and_navmesh_tools_reject_unknown_cells(npc_plugin):
    assert "error" in server.place_items(["TestSven"], "TestMod.esp", "ZzzNoCell", 0, 0, 0)
    assert "error" in server.copy_cell_navmesh("TestMod.esp", "ZzzNoCell", "ZzzNoSource")


def test_copy_subrecords_rejects_unknown_records(npc_plugin):
    assert "error" in server.copy_subrecords("TestMod.esp", "ZzzNoRecord", "ZzzNoSource")


def test_inspect_asset_decodes_output_file_and_rejects_missing(sandbox):
    from tools.cells import tree_lod
    path = sandbox / "Meshes" / "Terrain" / "T" / "Trees" / "T.4.0.0.btt"
    path.parent.mkdir(parents=True)
    path.write_bytes(tree_lod.build_btt([(24, 1.0, 2.0, 3.0, 0.5, 0.1, 7)]))
    res = server.inspect_asset("Meshes/Terrain/T/Trees/T.4.0.0.btt")
    assert "error" not in res and res["complete"] and res["types"][0]["count"] == 1
    assert "error" in server.inspect_asset("Meshes/Nope/Missing.btt")


def test_drop_conditions_rejects_unknown_record_and_index(npc_plugin):
    assert "error" in server.drop_conditions("TestMod.esp", "ZzzNoRecord", [0])
    assert "error" in server.drop_conditions("TestMod.esp", "TestSven", [99])


"""Snapshot, restore, diff and status tools on a plugin made against the fixture master."""
import pytest

import server

pytestmark = pytest.mark.fakegame


def test_snapshot_lists_and_restore_round_trips(npc_plugin):
    before = npc_plugin.read_bytes()
    snap = server.snapshot_plugin("TestMod.esp", "unit")
    assert "error" not in snap, snap
    assert any("unit" in s["name"] for s in server.list_snapshots("TestMod.esp"))
    assert "error" not in server.create_record("TestMod.esp", "GLOB", "TestSnapGlob",
                                               [{"sig": "FNAM", "u8": 102}, {"sig": "FLTV", "float": 1.0}])
    assert npc_plugin.read_bytes() != before
    diff = server.diff_plugin("TestMod.esp", "unit")
    assert "error" not in diff and "TestSnapGlob" in str(diff)
    assert "error" not in server.restore_snapshot("TestMod.esp", "unit")
    assert npc_plugin.read_bytes() == before


def test_snapshot_and_restore_unknown_plugin_report_errors(sandbox):
    assert "error" in server.snapshot_plugin("Nope.esp")
    assert "error" in server.restore_snapshot("Nope.esp")


def test_restore_unknown_snapshot_errors(npc_plugin):
    assert "error" in server.restore_snapshot("TestMod.esp", "no_such_label")

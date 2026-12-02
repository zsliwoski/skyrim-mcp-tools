"""Impact reactions, script tracing and the magic validator checks."""
import struct

import pytest
from esplib import Plugin

import server
from tools.records.edit_tools import TRACE_MARK, trace_source
from tools.records.maintenance import all_records

pytestmark = pytest.mark.fakegame

GROUPS = [{"name": "Stone", "materials": ["Stone"]}, {"name": "Wood", "materials": ["Wood"]},
          {"name": "Other", "materials": []}]


def own(path, sig):
    return [r for r in all_records(Plugin.load(str(path))) if r.signature == sig]


class TestImpactReaction:
    def test_builds_hazards_impacts_and_set(self, sandbox):
        res = server.create_impact_reaction("Imp.esp", "Imp", GROUPS)
        assert "error" not in res, res
        plugin = sandbox / "Imp.esp"
        hazards = own(plugin, "HAZD")
        assert len(hazards) == 3
        assert all(h.get_subrecord("MODL") for h in hazards)
        impacts = own(plugin, "IPCT")
        assert len(impacts) == 3
        assert all(i.get_subrecord("NAM2") for i in impacts)
        sets = own(plugin, "IPDS")
        assert len(sets) == 1 and len(sets[0].get_subrecords("PNAM")) == 3

    def test_bare_hazards_are_warned_about(self, sandbox):
        server.create_impact_reaction("Imp.esp", "Imp", GROUPS)
        res = server.validate_plugin("Imp.esp")
        assert any("does nothing" in w for w in res["warnings"]), res


class TestTrace:
    SRC = ("Scriptname T extends ObjectReference\n\nEvent OnInit()\n  Debug.Notification(\"a\")\nEndEvent\n\n"
           "Function Foo(int x)\n  return\nEndFunction\n")

    def test_adds_and_removes_lines(self):
        added = trace_source(self.SRC, "TT")
        assert added.count(TRACE_MARK) == 2
        assert "TT OnInit" in added and "TT Foo" in added
        assert trace_source(added, "TT", remove=True) == self.SRC


class TestMagicValidation:
    def test_hazard_without_model_is_error(self, sandbox):
        server.create_impact_reaction("Imp.esp", "Imp", GROUPS)
        plugin = Plugin.load(str(sandbox / "Imp.esp"))
        h = next(r for r in plugin.records if r.signature == "HAZD")
        h.remove_subrecord(h.get_subrecord("MODL"))
        plugin.save()
        res = server.validate_plugin("Imp.esp")
        assert any("no MODL" in e for e in res["errors"] + res["warnings"]), res

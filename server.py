"""MCP server exposing the Skyrim plugin tools."""
import functools
import os
import re
import shutil
import sys
import threading
from pathlib import Path

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("skyrim-mcp-tools")

# Tools that read-modify-write plugin files. Concurrent calls (e.g. several clone_record calls in one
# batch) would load the same file, each add a record and overwrite each other, so they run one at a time.
WRITE_TOOLS = {
    'create_record', 'create_quest', 'edit_quest_alias', 'remove_quest_alias', 'add_quest_stage',
    'add_quest_objective', 'build_quest', 'attach_alias_script', 'attach_quest_script', 'add_quest_dialogue', 'add_clue_set',
    'add_quest_alias', 'add_quest_stage_script', 'add_npc_chat', 'staged_fight',
    'add_follower_controls',
    'create_faction', 'create_package', 'write_npc_plugin', 'create_npc',
    'edit_npc', 'add_fetch_quest', 'add_kill_quest', 'add_plant_quest', 'add_radiant_quest', 'add_quest',
    'clone_record', 'clone_records', 'create_cell', 'create_worldspace', 'scatter_objects', 'generate_worldspace_navmesh', 'copy_cell_navmesh', 'make_reference_persistent',
    'snapshot_plugin',
    'restore_snapshot', 'install_plugin', 'edit_text', 'edit_condition', 'edit_script', 'edit_npc_face',
    'paint_npc_face', 'edit_record', 'package_plugin', 'place_item', 'edit_texts', 'edit_book',
    'create_enchantment', 'create_script_effect', 'enchant_item', 'create_spell', 'create_script',
    'create_shader', 'create_unique_item', 'deploy_plugin', 'copy_subrecords', 'remove_records',
    'drop_conditions', 'create_scroll', 'create_spell_tome', 'place_items', 'create_spell_set',
    'rename_script', 'move_records', 'create_script_effects', 'create_enchanted_item', 'build_lore_db', 'build_api_db',
    'link_cells', 'create_location', 'add_map_marker', 'edit_reference', 'create_container',
    'create_global', 'create_weapon', 'create_armor', 'set_npc_schedule', 'create_message', 'create_activator', 'create_light', 'create_sound', 'create_perk',
    'create_music', 'seed_ids', 'release_plugin', 'migrate_plugin', 'attach_script', 'add_perk_to_skill_tree',
    'create_leveled_list', 'add_to_leveled_list', 'create_outfit', 'create_recipe',
    'duplicate_assets', 'create_voice_type', 'assign_voice_type', 'import_voice_audio',
}
_write_lock = threading.RLock()
_register_tool = mcp.tool


READ_ONLY_TOOLS = {
    'search_npcs', 'get_npc', 'get_npc_dialogue', 'search_quests', 'get_quest', 'get_quest_structure',
    'get_script', 'detect_skse', 'inspect_save', 'read_papyrus_log', 'search_forms', 'search_cells',
    'search_references', 'describe_npc_fields', 'get_npc_draft', 'validate_npc_draft', 'describe_mesh',
    'search_models', 'item_console_commands', 'enchantment_test_plan', 'check_script', 'resolve_form',
    'get_cell_contents', 'find_free_spots', 'inspect_asset', 'list_landscape_textures', 'list_snapshots',
    'check_save_compat', 'plugin_status', 'validate_plugin', 'quest_console_commands', 'list_texts',
    'audit_dialogue_length', 'list_book_models', 'read_book', 'lore_search', 'lore_get', 'lore_status',
    'api_search', 'api_get', 'api_status', 'lint_text', 'list_conditions', 'diff_plugin', 'audit_plugin',
    'audit_voice', 'get_npc_face', 'diff_records', 'list_records', 'find_dependents', 'get_record',
}
# Tools that delete, overwrite or replace existing data (edit_* and remove_* tools are added by prefix).
DESTRUCTIVE_TOOLS = {
    'generate_seq', 'remove_chat', 'remove_records', 'remove_quest_alias', 'drop_conditions',
    'restore_snapshot', 'install_plugin', 'package_plugin', 'deploy_plugin', 'release_plugin',
    'migrate_plugin', 'move_records', 'rename_script', 'enchant_item', 'copy_subrecords',
    'write_npc_plugin', 'create_npc', 'build_lore_db', 'build_api_db', 'duplicate_assets',
    'import_voice_audio', 'generate_terrain_lod', 'generate_tree_lod', 'scale_mesh', 'extract_script',
    'render_worldspace', 'staged_fight', 'update_npc_draft', 'make_reference_persistent',
}
# Writes that give the same result when repeated with the same arguments.
IDEMPOTENT_TOOLS = {
    'generate_seq', 'restore_snapshot', 'install_plugin', 'package_plugin', 'deploy_plugin',
    'remove_chat', 'remove_records', 'remove_quest_alias', 'drop_conditions', 'build_lore_db',
    'build_api_db', 'generate_terrain_lod', 'generate_tree_lod', 'render_worldspace', 'reload_tools',
    'extract_script', 'write_npc_plugin', 'update_npc_draft', 'make_reference_persistent',
}


def _annotations(name):
    from mcp.types import ToolAnnotations
    read_only = name in READ_ONLY_TOOLS
    destructive = not read_only and (
        name in DESTRUCTIVE_TOOLS or name.startswith(('edit_', 'remove_')))
    return ToolAnnotations(
        readOnlyHint=read_only, destructiveHint=destructive,
        idempotentHint=read_only or name in IDEMPOTENT_TOOLS,
        openWorldHint=False)


def _tool(*args, **kwargs):
    def decorate(fn):
        register = _register_tool(*args, annotations=_annotations(fn.__name__), **kwargs)
        if fn.__name__ in WRITE_TOOLS:
            @functools.wraps(fn)
            def locked(*a, **k):
                with _write_lock:
                    return fn(*a, **k)
            return register(locked)
        return register(fn)

    return decorate


mcp.tool = _tool

DATA_DIR = Path(os.environ.get(
    "SKYRIM_DATA_DIR", r"C:\Program Files (x86)\Steam\steamapps\common\Skyrim Special Edition\Data"))
DEFAULT_PLUGINS = [p for p in os.environ.get("SKYRIM_PLUGINS", "Skyrim.esm").split(os.pathsep) if p]

_models = {}
_stores = {}
_lock = threading.Lock()


def _plugin_path(name):
    """Absolute path for a plugin name: the output folder wins over the Data folder, so plugins being
    authored resolve by bare file name."""
    p = Path(name)
    if p.is_absolute():
        return str(p)
    return str(OUTPUT_DIR / p if (OUTPUT_DIR / p).exists() else DATA_DIR / p)


def _with_target(plugins, target_plugin):
    """Load list that also includes target_plugin when it exists, so records already in it can be referenced."""
    names = list(plugins or DEFAULT_PLUGINS)
    path = _plugin_path(target_plugin)
    if Path(path).exists() and all(_plugin_path(n).lower() != path.lower() for n in names):
        names.append(path)
    return names


def _stamp(path):
    """(size, mtime) of a file, or None if it is missing."""
    try:
        s = Path(path).stat()
    except OSError:
        return None
    return s.st_size, s.st_mtime_ns


def get_model(plugins):
    """Cached Model for a plugin list (masters in the Data folder load automatically)."""
    from tools.core.quest_model import Model

    paths = tuple(_plugin_path(p) for p in (plugins or DEFAULT_PLUGINS))
    # Key on size and mtime so edits made by the edit tools are seen without restarting the server.
    stamp = tuple(_stamp(p) for p in paths)
    with _lock:
        key = (paths, stamp)
        if key not in _models:
            for old in [k for k in _models if k[0] == paths]:
                del _models[old]
            _models[key] = Model(paths, lambda _msg: None, resolve_refs=False, master_dirs=[DATA_DIR])
        return _models[key]


def npc_tools(plugins):
    from tools.npcs.npc_tools import NpcTools
    return NpcTools(get_model(plugins))


def quest_tools(plugins):
    from tools.quests.quest_tools import QuestTools
    return QuestTools(get_model(plugins))


def script_tools(plugins):
    from tools.papyrus.pex_tools import ScriptStore, script_bsas
    from tools.papyrus.script_tools import ScriptTools
    m = get_model(plugins)
    key = tuple(str(p.file_path) for p in m.plugins)
    with _lock:
        if key not in _stores:
            _stores[key] = ScriptStore(DATA_DIR, script_bsas(key))
    return ScriptTools(m, _stores[key])


@mcp.tool()
def search_npcs(query: str, limit: int = 20, plugins: list[str] | None = None) -> list[dict]:
    """Find NPC_ records by editor ID, display name, or form ID (hex).

    plugins: plugin file names (relative to the Skyrim Data folder) or absolute paths, in load
    order; defaults to Skyrim.esm. Masters found in the same folder load automatically.
    """
    t = npc_tools(plugins)
    return [t.summary(r) for r in t.find(query, limit)]


@mcp.tool()
def get_npc(identifier: str, plugins: list[str] | None = None) -> dict:
    """Get an NPC's definition and associated data.

    identifier: editor ID (e.g. "Lydia"), display name, or form ID in hex. Returns stats and
    flags, race, class, voice, template, outfits, keywords, factions, spells, perks, AI packages,
    inventory, skills, AI settings and attached scripts (with properties), plus related data:
    quests whose aliases or scripts reference the NPC, dialogue topics they speak, and NPCs
    that use them as a template. If several NPCs match, a list of candidates is returned instead.
    plugins: plugin file names or absolute paths in load order; defaults to Skyrim.esm.
    """
    t = npc_tools(plugins)
    hits = t.find(identifier)
    if not hits:
        return {"error": f"no NPC matches {identifier!r}"}
    if len(hits) > 1:
        return {"ambiguous": True, "candidates": [t.summary(r) for r in hits]}
    return t.decode(hits[0])


@mcp.tool()
def get_npc_dialogue(identifier: str | None = None, limit: int = 500, include_generic: bool = True,
                     plugins: list[str] | None = None, npc: str | None = None) -> dict:
    """Get every dialogue line (INFO response) an NPC speaks.

    identifier (or its alias npc): NPC editor ID, display name, or form ID in hex. Lines are matched by the INFO
    speaker field, by GetIsID conditions on the NPC, and by GetIsAliasRef conditions for quest
    aliases that the NPC fills. Also returns lines from scene dialogue actions performed by those
    aliases ("scene") and, if include_generic, shared lines gated only by the NPC's voice type,
    race, or faction ("generic"; these are approximate and may be spoken by many NPCs).
    plugins: plugin file names or absolute paths in load order; defaults to Skyrim.esm.
    """
    from tools.dialogue.dialogue_tools import DialogueTools
    identifier = identifier or npc
    if not identifier:
        return {"error": "give identifier (the NPC)"}
    m = get_model(plugins)
    npcs = npc_tools(plugins)
    hits = npcs.find(identifier)
    if not hits:
        return {"error": f"no NPC matches {identifier!r}"}
    if len(hits) > 1:
        return {"ambiguous": True, "candidates": [npcs.summary(r) for r in hits]}
    res = DialogueTools(m).lines(hits[0], include_generic)
    out = {"npc": npcs.summary(hits[0]),
           "counts": {k: len(v) for k, v in res.items()}}
    for k, v in res.items():
        out[k] = v[:limit]
    return out


@mcp.tool()
def search_quests(query: str, limit: int = 20, plugins: list[str] | None = None) -> list[dict]:
    """Find quests (QUST) by editor ID, display name, or form ID (hex).

    plugins: plugin file names (relative to the Skyrim Data folder) or absolute paths, in load
    order; defaults to Skyrim.esm. Masters found in the same folder load automatically.
    """
    t = quest_tools(plugins)
    return [t.summary(r) for r in t.find(query, limit)]


@mcp.tool()
def get_quest(identifier: str, include_responses: bool = False, plugins: list[str] | None = None) -> dict:
    """Get a quest and its associated data.

    identifier: editor ID (e.g. "MQ101"), display name, or form ID in hex. Returns type, priority,
    scripts (with properties and stage fragments), aliases (what fills each, flags, alias
    scripts), stages with journal log text, objectives with their target aliases, scenes,
    dialogue topics with response counts and speakers, and the NPCs and locations involved.
    include_responses: also return the dialogue line text for every topic (can be large).
    If several quests match, a list of candidates is returned instead.
    plugins: plugin file names or absolute paths in load order; defaults to Skyrim.esm.
    """
    t = quest_tools(plugins)
    hits = t.find(identifier)
    if not hits:
        return {"error": f"no quest matches {identifier!r}"}
    if len(hits) > 1:
        return {"ambiguous": True, "candidates": [t.summary(r) for r in hits]}
    return t.decode(hits[0], include_responses)


@mcp.tool()
def get_quest_structure(identifier: str, plugins: list[str] | None = None) -> dict:
    """Get a quest's logic structure with its compiled Papyrus scripts interpreted.

    identifier: quest editor ID, display name, or form ID in hex. Returns stages (journal log plus
    the fragment function bound to each stage, with its calls and quest-state effects such as
    SetStage/SetObjectiveDisplayed/Start), stage_transitions (SetStage edges between stages),
    objectives with the stages that drive them, quest scripts, alias scripts and scene scripts/phase
    fragments (each analyzed: properties with their bound records, functions/events, calls,
    property reads/writes, inheritance), and dialogue topic-info fragments. Scripts are read from
    loose Scripts files and the BSAs named after the loaded plugins.
    plugins: plugin file names or absolute paths in load order; defaults to Skyrim.esm.
    """
    t = script_tools(plugins)
    hits = t.q.find(identifier)
    if not hits:
        return {"error": f"no quest matches {identifier!r}"}
    if len(hits) > 1:
        return {"ambiguous": True, "candidates": [t.q.summary(r) for r in hits]}
    return t.structure(hits[0])


@mcp.tool()
def get_script(name: str, include_source: bool = False, plugins: list[str] | None = None) -> dict:
    """Interpret a compiled Papyrus script (.pex) from loose files or the plugins' BSAs.

    name: script name (e.g. "QF_MQ101_0003372B" or "DialogueFollowerScript"). Returns what it
    extends (and the inheritance chain), variables, properties, states, and every function/event
    with parameters, calls made, property reads/writes and branch counts, plus the types it
    depends on. include_source: also return decompiled pseudo-source (bytecode steps with jump
    labels). plugins: plugin file names or absolute paths in load order; defaults to Skyrim.esm.
    """
    return script_tools(plugins).describe(name, include_source)


@mcp.tool()
def extract_script(names: list[str], plugins: list[str] | None = None, dest: str | None = None) -> dict:
    """Copy compiled Papyrus scripts (.pex) out of loose files or the plugins' BSAs into a folder.

    names: script names, or ["*"] for every script found. plugins: plugin file names or absolute paths in
    load order (a plugin's own BSA is only searched when the plugin is listed; defaults to Skyrim.esm). dest:
    output folder, default output/extracted_scripts. Use get_script to read what a script does; this is for
    getting the raw file (to compare, decompile elsewhere or reuse).
    """
    store = script_tools(plugins).store
    if store.pex is None:
        with store.lock:
            store._load()
    wanted = sorted(store.pex) if names == ["*"] else names
    target = dest or str(OUTPUT_DIR / 'extracted_scripts')
    done, missing = [], []
    for n in wanted:
        hit = store.extract(n, target)
        (done if hit else missing).append({'name': n, 'file': str(hit[0]), 'origin': hit[1]} if hit else n)
    return {'dest': target, 'extracted': done, 'not_found': missing}


@mcp.tool()
def detect_skse() -> dict:
    """Check whether the Skyrim Script Extender (SKSE) is present, without changing anything.

    Reports the SKSE loader and runtime DLLs beside the game, SKSE plugins in Data/SKSE/Plugins, SKSE script
    files in Data/Scripts, whether the Papyrus compiler's source folders contain SKSE sources (needed to compile
    SKSE calls), and which scripts in the output folder already reference SKSE-only types. See the
    skyrim-skse-scripting skill: prefer vanilla Papyrus and ask the user before using SKSE.
    """
    from tools.papyrus.papyrus_build import SOURCE_CACHE, skse_source_dirs
    from tools.papyrus.skse import detect_skse as detect
    return detect(DATA_DIR, OUTPUT_DIR,
                  [SOURCE_CACHE / "Scripts" / "Source"] + skse_source_dirs(DATA_DIR))


@mcp.tool()
def inspect_save(plugin: str = "", save: str = "", quest: str = "", list_saves: bool = False) -> dict:
    """Check a Skyrim SE save for a plugin you authored, without changing anything.

    Reports whether the plugin was in the load order when the save was made and, for each of its quests, whether
    the save holds state for it, the stages it has reached and the stage indexes the plugin defines. Use it
    after install_plugin to tell "plugin not loaded", "quest never started" and "form IDs changed, make a new
    save" apart. `save` is a file name in the saves folder (default: the newest); `quest` filters by editor ID
    substring; `list_saves` lists recent saves instead. The folder is Documents\\My Games\\Skyrim Special Edition\\
    Saves, or set SKYRIM_SAVES_DIR. Quest state is only stored once a quest has changed from its initial state.
    """
    from tools.records import save_inspect as si
    folder = si.find_save_dir(si.default_save_dirs())
    if folder is None:
        return {"error": "Saves folder not found; set SKYRIM_SAVES_DIR",
                "searched": [str(d) for d in si.default_save_dirs()]}
    if list_saves or not plugin:
        return {"folder": str(folder), "saves": si.list_saves(folder)}
    from tools.records.save_file import SaveError, find_saves
    path = folder / save if save else next(iter(find_saves(folder)), None)
    if path is None or not path.is_file():
        return {"error": f"save {save or '(any)'} not found in {folder}"}
    try:
        return si.inspect_plugin_in_save(_out_path(plugin), path, quest or None)
    except (SaveError, ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def read_papyrus_log(filter: str = "", level: str = "", log: int = 0, tail_lines: int = 20000,
                     max_groups: int = 40, list_logs: bool = False, since_minutes: float = 0) -> dict:
    """Read Skyrim's Papyrus runtime log to see what failed in game, without changing anything.

    Repeated lines are folded into groups with a count, first/last time and an example stack, and common causes
    (empty property or alias, missing .pex, wrong cast) get a hint. `filter` is a case-insensitive substring
    matched against the message and stack (use a script or plugin name, or a Debug.Trace tag from
    add_script_trace); `level` is error, warning or info and keeps that level and anything more severe; `log` 0
    is the current session (Papyrus.0.log), 1 the previous. `since_minutes` keeps only entries from the last N
    minutes (the game's clock is the PC clock), so a fresh test is not mixed with older ones.
    `list_logs` lists the files in the log folder instead. The folder is found under Documents\\My Games\\Skyrim
    Special Edition\\Logs\\Script, or set SKYRIM_LOG_DIR. Logging is off by default in the game: enable
    bEnableLogging and bEnableTrace under [Papyrus] in SkyrimCustom.ini.
    """
    from tools.papyrus import papyrus_log as pl
    log_dir = pl.find_log_dir(pl.default_log_dirs())
    if log_dir is None:
        return {"error": "Papyrus log folder not found; set SKYRIM_LOG_DIR to the folder holding Papyrus.0.log",
                "searched": [str(d) for d in pl.default_log_dirs()]}
    if list_logs:
        return {"folder": str(log_dir), "logs": pl.list_logs(log_dir)}
    try:
        return pl.read_log(log_dir, filter or None, level or None, log, tail_lines, max_groups,
                           since_minutes or None)
    except (FileNotFoundError, ValueError) as e:
        return {"error": str(e), "folder": str(log_dir)}


OUTPUT_DIR = Path(os.environ.get("SKYRIM_OUTPUT_DIR", Path(__file__).resolve().parent / "output"))
_drafts = {}


def npc_builder(plugins):
    from tools.npcs.npc_builder import NpcBuilder
    return NpcBuilder(get_model(plugins), OUTPUT_DIR, DATA_DIR)


def _draft(draft_id):
    if draft_id not in _drafts:
        raise ValueError(f"no draft {draft_id!r}; open drafts: {sorted(_drafts)}")
    return _drafts[draft_id]


@mcp.tool()
def search_forms(signature: str, query: str = "", limit: int = 25,
                 plugins: list[str] | None = None) -> list[dict] | dict:
    """Find records to reference when building an NPC.

    signature: a record type such as RACE, VTYP (voice type), CLAS, FACT, SPEL, PERK, KYWD, PACK,
    OTFT (outfit), ARMO, WEAP, LVLI, CSTY, NPC_, QUST, MGEF, ENCH or EFSH (shader). An unsupported type returns
    an error listing the supported ones. query: substring of the editor ID or name
    (empty lists the first records). Identifiers returned here can be used in NPC draft fields.
    """
    from tools.core.quest_model import LOAD_SIGS
    builder = npc_builder(plugins)
    sig = signature.upper()
    if sig not in LOAD_SIGS:
        return {"error": f"{signature!r} records are not loaded; supported: {', '.join(sorted(LOAD_SIGS))}"}
    return builder.resolver.search([sig], query, limit)


def _cell_builder(plugins, target_plugin=None):
    """Builder for cell lookups; target_plugin (an output plugin being authored) is loaded too."""
    return npc_builder(_with_target(plugins, target_plugin) if target_plugin else plugins)


@mcp.tool()
def search_cells(query: str, limit: int = 25, plugins: list[str] | None = None,
                 target_plugin: str | None = None) -> list[dict]:
    """Find cells (interior or exterior) by editor ID or name, for placing a custom NPC.

    Returns form ID, editor ID, name, plugin, whether it is an interior and, for exterior cells,
    the grid. Use the editor ID/name as placement.cell, or worldspace plus grid_x/grid_y.
    target_plugin: an output plugin being authored, so its own cells are searched too.
    To list every cell a plugin defines, use list_records(plugin, signature="CELL").
    """
    return _cell_builder(plugins, target_plugin).cells.search(query, limit)


@mcp.tool()
def search_references(base: str, worldspace: str | None = None, cell: str | None = None,
                      x: float | None = None, y: float | None = None, radius: float | None = None,
                      limit: int = 25, plugins: list[str] | None = None) -> list[dict]:
    """Find placed references (REFR/ACHR) of a base form, e.g. every WoodChoppingBlock near the Riverwood mill.

    base: editor ID, name or form ID of the base object. Narrow with worldspace (e.g. Tamriel) or cell,
    and/or x, y, radius (game units); results sort by distance to x, y. Each hit gives the reference ID,
    plugin, worldspace, cell, grid, position, rotation (radians) and scale, ready to use as placement coordinates.
    """
    from tools.cells.ref_search import search_references as run
    try:
        return run(npc_builder(plugins), base, worldspace, cell, x, y, radius, limit)
    except ValueError as e:
        return [{"error": str(e)}]


@mcp.tool()
def create_record(target_plugin: str, signature: str, editor_id: str, subrecords: list[dict],
                  plugins: list[str] | None = None) -> dict:
    """Create a new record of any type in target_plugin (created if missing).

    subrecords: ordered list of {"sig": "FULL", <one of text|hex|form|u32|u16|u8|i32|float|empty>: value}.
    EDID is added automatically. `form` resolves an editor ID, name or form ID and adds the master.
    Check an existing record of the same type with get_record first to copy its subrecord order and sizes.
    """
    try:
        from tools.records.record_create import create_record as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, signature, editor_id, subrecords)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_quest_alias(quest: str, target_plugin: str, name: str, reference: str | None = None,
                    npc: str | None = None, objectives: list[int] | None = None,
                    reference_plugin: str = "Skyrim.esm", flags: list[str] | None = None,
                    location: str | None = None, external: dict | None = None,
                    plugins: list[str] | None = None) -> dict:
    """Add an alias to a quest in target_plugin, optionally making it the compass-marker target of objectives.

    Give exactly one fill: reference (editor ID of a reference in target_plugin, or a hex reference ID from
    search_references in reference_plugin; it should be persistent), npc (editor ID/name/form ID, a unique
    actor), location (a LCTN, making a location alias) or external {quest, alias} (reuse another quest's alias).
    objectives: objective numbers whose target becomes this alias.
    flags: reserved, optional, quest_object, allow_reuse, allow_dead, in_loaded_area, essential,
    allow_disabled, stores_text, allow_reserved, protected (default: optional for npc, none otherwise).
    """
    try:
        from tools.quests.quest_edit import add_quest_alias as run
        res = run(npc_builder(plugins), quest, target_plugin, name, reference, reference_plugin, npc,
                  objectives or [], flags, location, external)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def edit_quest_alias(quest: str, target_plugin: str, alias: str, flags: list[str],
                     plugins: list[str] | None = None) -> dict:
    """Replace the flags of an existing quest alias (names as in add_quest_alias)."""
    try:
        from tools.quests.quest_edit import edit_quest_alias as run
        _auto_snapshot(target_plugin, "pre_edit_quest_alias")
        res = run(npc_builder(plugins), quest, target_plugin, alias, flags)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def remove_quest_alias(quest: str, target_plugin: str, alias: str, plugins: list[str] | None = None) -> dict:
    """Remove a quest alias, the objective targets pointing at it and its alias scripts. If the quest's stage
    script has an Alias_<name> property, rebuild it with add_quest_stage_script afterwards."""
    try:
        from tools.quests.quest_edit import remove_quest_alias as run
        _auto_snapshot(target_plugin, "pre_remove_quest_alias")
        res = run(npc_builder(plugins), quest, target_plugin, alias)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def attach_alias_script(quest: str, target_plugin: str, alias: str, script: str, properties: dict | None = None,
                        source: str | None = None, plugins: list[str] | None = None) -> dict:
    """Bind a Papyrus script to a quest alias. source: Papyrus source (Scriptname must equal script) that is
    compiled for you; omit it to bind a script that already exists, such as a stock one
    (defaultSetStageAliasScript, DefaultAddItemAliasScript). properties: {name: value} where a bool, int, float
    or str binds that type, a list of ints or strs binds an array, {"form": id} binds a record and
    {"alias": name} binds an alias of this quest. Each property must be declared by the script. Other
    scripts, fragments and properties already set are kept. Run package_plugin afterwards.
    """
    try:
        from tools.quests.quest_scripts import attach_alias_script as run
        _auto_snapshot(target_plugin, "pre_attach_alias_script")
        res = run(npc_builder(plugins), quest, target_plugin, alias, script, properties, source)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def attach_script(record: str, target_plugin: str, script: str, properties: dict | None = None,
                  source: str | None = None, plugins: list[str] | None = None) -> dict:
    """Bind a Papyrus script to an own base record (activator, container, door, NPC, item...), filling its
    properties by editor ID so the script needs no hardcoded form IDs (and survives ID changes).

    properties: {name: value}; a bool, int, float or str binds that type, {"form": "EditorID"} binds a record.
    Each property must be declared in the script (Form/typed `Property X Auto`). Other scripts and existing
    properties are kept. Run package_plugin afterwards.
    """
    try:
        from tools.quests.quest_scripts import attach_script as run
        _auto_snapshot(target_plugin, "pre_attach_script")
        res = run(npc_builder(plugins), record, target_plugin, script, properties, source)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def attach_quest_script(quest: str, target_plugin: str, script: str, properties: dict | None = None,
                        source: str | None = None, plugins: list[str] | None = None) -> dict:
    """Bind a Papyrus script to a quest (compiled from source, or an existing/stock script). properties as in
    attach_alias_script. Calling it again with new properties rebinds only those. The stage fragment script
    and alias scripts are kept. Run package_plugin afterwards.
    """
    try:
        from tools.quests.quest_scripts import attach_quest_script as run
        _auto_snapshot(target_plugin, "pre_attach_quest_script")
        res = run(npc_builder(plugins), quest, target_plugin, script, properties, source)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_clue_set(quest: str, target_plugin: str, clues: list[dict], done_stage: int | None = None,
                 done_log: str | None = None, script: str | None = None, plugins: list[str] | None = None) -> dict:
    """Turn persistent references into clues for an investigation. clues: [{alias, reference, stage, log}]:
    each reference becomes an alias of the quest (reference is an editor ID in target_plugin or a hex ID from
    search_references in reference_plugin); when the player activates it, its stage is set once. done_stage:
    set once every clue stage is done. Missing stages are created with their log. One alias script is
    generated and shared. Run package_plugin afterwards.
    """
    try:
        from tools.quests.quest_scripts import add_clue_set as run
        _auto_snapshot(target_plugin, "pre_add_clue_set")
        res = run(npc_builder(plugins), quest, target_plugin, clues, done_stage, done_log, script)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_quest_stage_script(quest: str, target_plugin: str, stages: dict, properties: dict | None = None,
                           merge: bool = False, plugins: list[str] | None = None) -> dict:
    """Run Papyrus code when quest stages are set (a quest QF fragment script, compiled for you).
    merge: true adds to the quest's existing stage script instead of replacing it.

    stages: {"20": "SetObjectiveDisplayed(30)\\nCompleteQuest()"}; code runs inside the quest and the
    stages must exist. properties: {name: form} become Form properties usable in the code; each alias also
    gets a ReferenceAlias property Alias_<name>. Replaces the quest's earlier stage script. Run
    package_plugin afterwards.
    """
    try:
        from tools.quests.quest_edit import add_quest_stage_script as run
        res = run(npc_builder(plugins), quest, target_plugin, stages, properties, merge)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_quest(target_plugin: str, editor_id: str, name: str, quest_type: str = "Side Quests",
                 priority: int = 50, flags: list[str] | None = None, plugins: list[str] | None = None) -> dict:
    """Create an empty quest (no stages, objectives or aliases) in target_plugin; build it up with
    add_quest_stage, add_quest_objective and add_quest_alias, or use build_quest for all at once.

    quest_type: a name or unique prefix ('side', 'misc', 'thieves', 'main', 'dark', 'companion', 'daedric',
    'civil'). flags: start_game_enabled, wilderness, allow_repeated_stages, run_once,
    exclude_from_dialogue_export, warn_on_alias_fill_failure.
    """
    try:
        from tools.quests.quest_author import create_quest as run
        _auto_snapshot(target_plugin, "pre_create_quest")
        b = npc_builder(_with_target(plugins, target_plugin))
        target, q = run(b, target_plugin, editor_id, name, quest_type, priority, flags)
        target.save()
        _invalidate()
        return {'path': str(target.path), 'quest': editor_id, 'quest_type': quest_type}
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_quest_stage(quest: str, target_plugin: str, stage: int, log: str | None = None,
                    flags: list[str] | None = None, complete_quest: bool = False, code: str | None = None,
                    plugins: list[str] | None = None) -> dict:
    """Add a stage to a quest in index order. log is the journal entry; complete_quest completes the quest
    when set; flags: start_up, shut_down, keep_instance_data. code is Papyrus run inside the quest when the
    stage is set (e.g. "SetObjectiveDisplayed(20)"); it is merged into the quest's stage script.
    """
    try:
        from tools.quests.quest_author import add_quest_stage as run
        _auto_snapshot(target_plugin, "pre_add_quest_stage")
        res = run(npc_builder(plugins), quest, target_plugin, stage, log, flags, complete_quest, code)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_quest_objective(quest: str, target_plugin: str, index: int, text: str, targets: list[str] | None = None,
                        or_with_previous: bool = False, plugins: list[str] | None = None) -> dict:
    """Add an objective to a quest. targets: names of existing aliases whose references become its compass
    markers. or_with_previous: displayed together with the previous objective.
    """
    try:
        from tools.quests.quest_author import add_quest_objective as run
        _auto_snapshot(target_plugin, "pre_add_quest_objective")
        res = run(npc_builder(plugins), quest, target_plugin, index, text, targets or [], or_with_previous)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def build_quest(target_plugin: str, spec: dict, plugins: list[str] | None = None) -> dict:
    """Build a whole quest in one save: {editor_id, name, quest_type, priority, flags, stages: [{stage, log,
    flags, complete_quest, code}], objectives: [{index, text, or_with_previous}], aliases: [{name, reference
    | npc, reference_plugin, objectives: [objective numbers it marks]}]}. Nothing is written if any part fails.
    """
    try:
        from tools.quests.quest_author import build_quest as run
        _auto_snapshot(target_plugin, "pre_build_quest")
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, spec)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_npc_chat(target_plugin: str, spec: dict, plugins: list[str] | None = None) -> dict:
    """Add a scripted conversation between a follower and another NPC, started by a line the follower says.

    spec: {scene_editor_id, quest_editor_id (chat quest, created if absent; each NPC gets an alias),
    speaker (the follower), partner (the other NPC), trigger_line or trigger_lines (what the follower says
    first), lines: [{who: "speaker"|"partner", text}] (a line that refers to the player with a gendered word gives
    player_text: {male, female} instead of text and is built as two INFOs gated on the player's sex), dialogue_quest_editor_id (where the trigger idle goes;
    default <speaker>DialogueQuest), partner_reference ('Skyrim.esm:013487' placed reference of the partner,
    gives a distance guard), distance (default 900), hired (only while following; default true),
    random_percent (default 10), once (play one time; default true), conditions (extra, as for edit_npc)}.
    Both NPCs must be in target_plugin or loaded plugins. Run validate_plugin, package_plugin and
    install_plugin afterwards. One call adds one scene; call again for more topics with the same pair.
    """
    try:
        from tools.quests.chat_builder import add_npc_chat as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def staged_fight(target_plugin: str, spec: dict, plugins: list[str] | None = None,
                 replace: str | None = None) -> dict:
    """Stage a non-lethal fist fight between two NPCs, then play an optional scene of them talking afterwards.

    spec is as for add_npc_chat (scene_editor_id, quest_editor_id, speaker, partner, trigger_line(s), once,
    conditions, dialogue_quest_editor_id) plus: prompt (a player topic on the speaker that starts the fight; leave
    out for an idle line instead, which defaults to hired=false), timeout (seconds before the fight is
    called off, default 90), bleedout (seconds the loser stays down before they may get up, default 5), brute
    ('speaker' or 'partner': that fighter gets boosted unarmed damage, unarmed_damage default 60, and every hit
    pushes the other away (PushActorAway, knockdown_force default 5); the other is essential so never dies). Brute
    extras: knockdown_sound (default true: a crash sound played from the brute on each hit; false for silence, or
    the form ID of a sound descriptor (SNDR) to use another), drop_shoes (default false: on a hit the other fighter
    is knocked out of his shoes, which he gets back shoes_return_delay seconds (default 5) after the fight ends),
    lines: [{who, text | player_text}] (the after-fight scene; optional).
    The script makes both fighters essential for the fight, drops their weapons, has them fight each other until one
    enters bleedout (or the timeout), then stops combat, resets health and limbs, restores essential flags and
    weapons, and starts the after-fight scene. unarmed (default true) strips weapons and hand spells from both and
    blocks re-equipping for the fight, then restores them; false lets them fight with what they carry. By default (stop_on_player true) the fight is also called off, and
    the after-fight scene skipped, as soon as either fighter targets the player; set it false to let them carry on.
    replace: editor ID of an earlier scene (or trigger topic) to remove first with remove_chat, so a fight is rebuilt
    with the current script in one call.
    Run validate_plugin, package_plugin and install_plugin afterwards (or deploy_plugin for all three).
    """
    try:
        from tools.quests.chat_builder import add_npc_chat as run, remove_chat
        removed = remove_chat(_out_path(target_plugin), replace, DATA_DIR) if replace else None
        res = run(npc_builder(_with_target(plugins, target_plugin)), spec, target_plugin, fight=True)
        if removed:
            res['replaced'] = removed
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_follower_controls(target_plugin: str, spec: dict, plugins: list[str] | None = None) -> dict:
    """Give a follower adjustable follow distance and fighting style, set through dialogue.

    spec: {npc (NPC_ in target_plugin), prefix (editor-ID prefix; default the NPC's editor ID),
    dialogue_quest_editor_id (default <prefix>DialogueQuest), follow_distance (default true), fighting_style
    (default true), combat_overrides (default false; adds Cautious/Reckless combat-override packages that keep him
    near or let him range from the player, linked through the alias's ECOR list; needs the fighting-style
    faction, so it can be run alone on a plugin where the other settings already exist), horse_sharing (default
    false; adds a Steed alias and a controller quest script <prefix>ControlScript, a ShareHorse faction, and topics
    "take a horse" / "walk with me": the follower is mounted on a nearby horse while the player rides; needs only
    vanilla Papyrus; run alone like combat_overrides), horse_radar (default false; adds a "look out for a horse"
    topic that picks the closest unowned or player-owned horse into the Steed alias without riding yet, and
    refreshes the controller script; needs horse_sharing already built or set), horse_gift (default false; topics
    "take my horse" (gives the player's last-ridden horse to the follower: ownership moves to him, he rides it) and
    "I'd like my horse back" (ownership returns to the player and he stops riding); same prerequisites and script
    refresh as horse_radar), left_behind (default false; the controller script's update loop (every 3 s) moves a
    hired, non-waiting, out-of-combat follower who has been out of reach for about 15 s to the player, and sets his
    <prefix>LeftBehindFaction rank to 1 so dialogue can react; adds a "Where did you get to?" topic that resets it;
    can be added to an existing plugin and keeps the horse features), summon (default false; needs left_behind:
    adds two engine-spoken reaction topics (idle subtype) gated on the LeftBehindFaction rank (2 = summoned, 3 =
    caught up) whose DIALs are set as the SummonTopic and CaughtUpTopic properties of the controller script, plus
    Summon() on that script, which moves him to the player and plays the summon reaction. summon_lines and
    caught_up_lines override the default lines. The result's `summon_spell` holds a script name and source for
    create_script_effect(delivery="self") then create_spell(kind="spell", delivery="self", cost=0); a topic granting the
    spell is done with edit_npc dialogue `properties` + `code`, see the skyrim-followers skill), map_marker (default false; gives the
    controller quest a journal entry and an objective targeting the follower alias, plus topics to show or hide him
    on the map and compass; once per controller quest), text: {key: [prompt, reply]} to override lines; keys
    distance_menu, distance_0..2, style_menu, style_0..2, exit, horse_gift, horse_reclaim, horse_find, horse_share,
    horse_walk, left_behind_ask, marker_on, marker_off}.
    Creates a hidden faction per setting (the NPC joins at rank 0), topics shown while hired that set the rank, and
    for follow distance a controller quest (priority 70) whose alias holds Follow packages for Close and Far.
    Fighting style also sets the Aggression and Confidence actor values. Existing saves need `startquest
    <prefix>FollowerControl`, or a new game. Run validate_plugin, package_plugin and install_plugin afterwards.
    """
    try:
        from tools.npcs.follower_controls import add_follower_controls as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_faction(target_plugin: str, editor_id: str, name: str | None = None, ranks: list[str] | None = None,
                   hidden: bool = True, plugins: list[str] | None = None) -> dict:
    """Add a faction with named ranks (rank 0 is the first title). hidden keeps it out of the player's faction list."""
    try:
        from tools.records.ai_records import create_faction as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, ranks, hidden)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_package(target_plugin: str, editor_id: str, donor: str = "PlayerFollowerPackage",
                   conditions: list[dict] | None = None, radii: list[float] | None = None,
                   combat_style: str | None = None, plugins: list[str] | None = None) -> dict:
    """Clone a Skyrim.esm AI package with extra conditions, new radii and an optional combat style.

    conditions: [{function, form, op, value, run_on}] as for edit_npc dialogue; `form` may be a record already in
    target_plugin (e.g. a faction made with create_faction). radii replace the first float parameters of the donor
    (PlayerFollowerPackage: minimum and maximum follow distance). A package only runs once it is on an actor: add
    it to an alias package list on a quest with a higher priority than the vanilla follower quest (50), or to
    the NPC's package list. combat_style is untested in game.
    """
    try:
        from tools.records.ai_records import create_package as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, donor, conditions,
                  radii, combat_style)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def describe_npc_fields() -> dict:
    """List every field accepted by the NPC draft tools (create_npc_draft, update_npc_draft, create_npc)."""
    from tools.npcs.npc_builder import FIELDS
    return FIELDS


@mcp.tool()
def create_npc_draft(draft_id: str, fields: dict, plugins: list[str] | None = None) -> dict:
    """Start an in-memory draft of a custom NPC. Nothing is written until write_npc_plugin.

    draft_id: a name for this draft. fields: see describe_npc_fields. Clone an existing NPC with
    clone_from plus overrides (name, editor_id are required), or build from scratch with race,
    npc_class and the other fields. Outfit, placement and dialogue can be included here or added
    later with update_npc_draft / add_npc_dialogue. Returns validation results.
    """
    if draft_id in _drafts:
        return {"error": f"draft {draft_id!r} already exists; use update_npc_draft or pick another id"}
    _drafts[draft_id] = {"spec": dict(fields), "plugins": plugins}
    return {"draft_id": draft_id, **npc_builder(plugins).validate(fields)}


@mcp.tool()
def update_npc_draft(draft_id: str, fields: dict, remove: list[str] | None = None) -> dict:
    """Set fields on a draft (list fields such as factions replace the previous value).

    remove: field names to delete from the draft. Returns validation results.
    """
    d = _draft(draft_id)
    d["spec"].update(fields)
    for k in remove or []:
        d["spec"].pop(k, None)
    return {"draft_id": draft_id, **npc_builder(d["plugins"]).validate(d["spec"])}


@mcp.tool()
def add_npc_dialogue(draft_id: str, lines: list[str] | None = None, prompt: str = "", kind: str = "topic",
                     answers: list[list[str]] | None = None, pick: str = "random") -> dict:
    """Add a dialogue topic to a draft. The writer creates a quest, an alias for the NPC, topics and responses.

    kind: "topic" (needs prompt, the player's menu text), "greeting" (spoken on approach) or
    "goodbye". lines: the NPC's response lines, spoken in order as one reply.
    answers: instead of lines, several alternative replies to the same prompt (a list of line lists),
    e.g. for "Heard any rumors?". pick: "random" (any answer each time) or "in_order" (each once, then the
    last repeats).
    """
    d = _draft(draft_id)
    entry = {"kind": kind, "prompt": prompt}
    entry.update({"answers": answers, "pick": pick} if answers else {"lines": lines or []})
    d["spec"].setdefault("dialogue", []).append(entry)
    return {"draft_id": draft_id, **npc_builder(d["plugins"]).validate(d["spec"])}


@mcp.tool()
def get_npc_draft(draft_id: str) -> dict:
    """Return a draft's current fields, or the list of open drafts if draft_id is empty."""
    if not draft_id:
        return {"drafts": sorted(_drafts)}
    return _draft(draft_id)["spec"]


@mcp.tool()
def validate_npc_draft(draft_id: str) -> dict:
    """Resolve every reference in a draft and report errors and warnings."""
    d = _draft(draft_id)
    return npc_builder(d["plugins"]).validate(d["spec"])


@mcp.tool()
def write_npc_plugin(draft_id: str, output_dir: str | None = None, overwrite: bool = False,
                     target_plugin: str | None = None) -> dict:
    """Build the draft into an ESP and save it (default folder: output next to server.py, or SKYRIM_OUTPUT_DIR).

    Fails if validation reports errors or the file exists (unless overwrite). The draft stays open.
    With target_plugin (file name or absolute path), the NPC, placement and dialogue are added to that
    existing plugin instead (backed up to .bak first); official masters are refused.
    """
    d = _draft(draft_id)
    try:
        res = npc_builder(d["plugins"]).write(d["spec"], output_dir, overwrite, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileExistsError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_npc(fields: dict, output_dir: str | None = None, overwrite: bool = False,
               plugins: list[str] | None = None, target_plugin: str | None = None) -> dict:
    """Create a custom NPC plugin in one call (see describe_npc_fields for the fields).

    Validates, then writes the ESP immediately, returning its path, masters and the records
    created. Use the draft tools instead to build the NPC up step by step.
    With target_plugin (file name or absolute path), adds to that existing plugin instead of
    creating a new one; cells and dialogue groups are merged, editor IDs must stay unique.
    """
    try:
        res = npc_builder(plugins).write(fields, output_dir, overwrite, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileExistsError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def edit_npc(identifier: str, fields: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Change fields of an existing NPC, using the same fields as create_npc (only those given change).

    The NPC may be a vanilla/loaded record (an override is added to target_plugin, i.e. a patch) or a
    record already in target_plugin (edited in place). target_plugin is a file name (output folder,
    then Data folder) or absolute path, created if missing. List fields (factions, spells, perks,
    keywords, inventory, packages) replace the whole list. placement and dialogue add a new reference
    or topics for that NPC. clone_from is not allowed. The file is backed up to .bak.
    """
    try:
        res = npc_builder(_with_target(plugins, target_plugin)).edit_npc(identifier, fields, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_quest_dialogue(target_plugin: str, npc: str, topics: list[dict], quest: str | None = None,
                       dialogue_quest: str | None = None, plugins: list[str] | None = None) -> dict:
    """Add dialogue to an existing NPC that is offered only at certain stages of a quest, and can advance it.

    topics use the dialogue fields of create_npc (kind, prompt, lines or answers, child_of, loop, give_items,
    conditions, ...) plus quest sugar: stage_min / stage_max (GetStage bounds), stage_done / not_stage_done
    (GetStageDone for one stage), set_stage (sets that stage when the line ends) and on_say (Papyrus run then).
    quest is the default quest for the sugar; a topic may name its own with "quest". Topics are added to the
    NPC's dialogue quest (created if missing) or to dialogue_quest. Returns the DIAL topics and INFO IDs.
    Run package_plugin afterwards.
    """
    try:
        from tools.quests.quest_dialogue import add_quest_dialogue as run
        _auto_snapshot(target_plugin, "pre_add_quest_dialogue")
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, npc, topics, quest,
                  dialogue_quest)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_talking_object(spec: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Add an inanimate object the player can talk to (a talking activator such as a barrel).

    spec fields: editor_id, name, model (nif path, default Clutter\\Barrel02.nif), bounds ([x, y, z] half
    extents, default [30, 30, 45]), voice_type (VTYP the lines are recorded under), placement (same as
    create_npc) and dialogue (same as create_npc; topics, greetings, goodbyes). Dialogue is conditioned on
    the object's base form. Added to target_plugin (created if missing; backed up to .bak).
    """
    try:
        res = npc_builder(_with_target(plugins, target_plugin)).add_talker(spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_fetch_quest(identifier: str, spec: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Add a complete fetch quest to an NPC that already exists in target_plugin.

    Creates a quest item (cloned from a vanilla MISC) with a pickup script, a reference placed in a
    cell, a QUST (stages 10/20/30, objectives 10/20) and four dialogue topics (offer, reminder,
    turn-in with gold reward, afterwards). spec keys: quest_editor_id, quest_name, item_editor_id,
    item_name, item_clone_from, placement {worldspace, grid_x, grid_y or cell, x, y, z, persistent},
    log {"10","20","30": journal text}, objectives {"10","20": text}, offer/reminder/turn_in/done
    {prompt, lines}, reward_gold, stolen (default false). The item reference gets the player as owner so
    taking it from an owned cell is not theft (stolen: true keeps the cell owner), and the QuestItem alias
    carries the Quest Object flag so the item cannot be dropped. Quest dialogue stays available while the
    NPC is a follower.
    Run package_plugin afterwards.
    """
    try:
        _auto_snapshot(target_plugin, "pre_fetch_quest")
        res = npc_builder(plugins).add_fetch_quest(identifier, spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_kill_quest(identifier: str, spec: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Add a kill quest, unlocked by another quest, to an NPC that already exists in target_plugin.

    Places a persistent actor (target_base) with an OnDeath script, creates a side QUST (stages 10/20/30,
    objectives 10/20) and dialogue topics: offer (shown once prerequisite_quest reaches prerequisite_stage,
    default 30), optional "during" flavor topics, turn-in with reward_gold, and afterwards. spec keys:
    quest_editor_id, quest_name, prerequisite_quest, target_base, target_name, placement {worldspace,
    grid_x, grid_y or cell, x, y, z}, log {"10","20","30"}, objectives {"10","20"}, offer/turn_in/done
    {prompt, lines}, during {prompt, lines, topics: [{prompt, lines}]} (a parent topic with nested
    flavor subtopics), reward_gold. Run package_plugin afterwards.
    """
    try:
        _auto_snapshot(target_plugin, "pre_kill_quest")
        res = npc_builder(plugins).add_kill_quest(identifier, spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_plant_quest(identifier: str, spec: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Add a plant-the-item quest, unlocked by another quest, to an NPC that already exists in target_plugin.

    Creates a custom book (cloned from a vanilla BOOK, with your text) that is given to the player and a
    script that advances the quest when it is put into a Skyrim.esm container (container_ref, hex ref ID
    from search_references), a unique reward weapon (cloned from a vanilla WEAP with an existing ENCH), a
    side QUST (stages 10/20/30, objectives 10/20) and nested dialogue. spec keys: quest_editor_id,
    quest_name, prerequisite_quest, book {editor_id, name, text, clone_from}, container_ref,
    reward_weapon {editor_id, name, clone_from, enchantment, damage, value, charge}, log, objectives,
    offer/turn_in/done {prompt, lines}, during {prompt, lines, topics}, lost_book {prompt, lines},
    reward_gold. Run package_plugin afterwards.
    """
    try:
        _auto_snapshot(target_plugin, "pre_plant_quest")
        res = npc_builder(plugins).add_plant_quest(identifier, spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_radiant_quest(identifier: str, spec: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Add a repeatable collection quest to an NPC in target_plugin: each offer picks a random item and amount.

    identifier: the NPC (must be in target_plugin). spec keys: quest_editor_id, quest_name, items
    [{item, name (plural, shown in the objective), min, max, unit_reward (gold each)}], offer/reminder/
    turn_in {prompt, lines}, optional conditions (offer topic, same format as dialogue conditions),
    log {"10","20"}, properties {name: form} usable in code, on_accept / on_complete (Papyrus run on the
    offer / successful hand-in; `pl` is the player, e.g. to rank up a faction). The offer shows whenever the
    contract is not active, so it repeats; turn_in checks the inventory in script and pays. A snapshot is
    taken first. Run package_plugin afterwards.
    """
    try:
        _auto_snapshot(target_plugin, "pre_radiant_quest")
        res = npc_builder(plugins).add_radiant_quest(identifier, spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def add_quest(kind: str, identifier: str, spec: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Add a quest to an NPC in target_plugin with one tool; kind is 'fetch', 'kill', 'plant' or 'radiant'.

    The spec is the one documented on add_fetch_quest / add_kill_quest / add_plant_quest / add_radiant_quest. A snapshot of
    the plugin is taken first (see list_snapshots / restore_snapshot). Run validate_plugin afterwards.
    """
    try:
        _auto_snapshot(target_plugin, f"pre_{kind}_quest")
        res = npc_builder(plugins).add_quest(kind, identifier, spec, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


def _auto_snapshot(plugin, label):
    from tools.records.maintenance import snapshot
    from tools.core.plugin_edit import resolve_target_path
    path = resolve_target_path(plugin, OUTPUT_DIR, DATA_DIR)
    if path.exists():
        snapshot(path, label)


def _for_each(plugin, fn):
    """fn(plugin) for one plugin name, or {name: fn(name)} for a list of them."""
    if isinstance(plugin, str):
        return fn(plugin)
    if not plugin:
        return {"error": "give at least one plugin"}
    return {name: fn(name) for name in plugin}


def _out_path(plugin):
    from tools.core.plugin_edit import resolve_target_path
    return resolve_target_path(plugin, OUTPUT_DIR, DATA_DIR, must_exist=True)


@mcp.tool()
def create_spell(target_plugin: str, editor_id: str, name: str, effects: list[dict], kind: str = "ability",
                 delivery: str | None = None, cost: int | None = None, cast_duration: float = 0.0, range: float = 0.0,
                 description: str = "", cast: str | None = None,
                 plugins: list[str] | None = None) -> dict:
    """Create a spell (SPEL) from existing magic effects.

    effects: [{"effect": MGEF editor ID/name/form ID, "magnitude": 0, "area": 0, "duration": 0}].
    kind: "ability" (permanent self effect, add with Actor.AddSpell; effects must be constant-self MGEFs such as
    EnchFortify<School>ConstantSelf), "spell", "power" or "lesser_power". delivery (non-abilities): self, touch,
    aimed, target_actor, target_location. cast: fire_and_forget (default), concentration or constant; the MGEF's
    own cast type and delivery must match. cost: omit for the auto-calculated magicka cost, or give an exact cost;
    0 makes the spell free. See the skyrim-enchantments skill.
    """
    try:
        _auto_snapshot(target_plugin, "pre_spell")
        from tools.records.spell import create_spell as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, effects, kind,
                  delivery, cost, cast_duration, range, description, cast)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_script(target_plugin: str, script_name: str, source: str, plugins: list[str] | None = None) -> dict:
    """Compile a Papyrus script into the Scripts folder beside target_plugin; the .psc is kept in Scripts/Source.

    source must start with `Scriptname <script_name> ...`. A compile error returns the compiler output. The
    script is not attached to any record; install_plugin ships it once a VMAD names it. For an enchantment
    effect script use create_script_effect.
    """
    try:
        from tools.records.spell import create_script as run
        return run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, script_name, source)
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def create_script_effect(target_plugin: str, editor_id: str, name: str, script_name: str, source: str,
                         description: str = "", kind: str = "armor", enchantment_editor_id: str | None = None,
                         cost: int = 0, extra_effects: list[dict] | None = None, duration: int | None = None,
                         base_effect: str | None = None, drop_conditions: list[int] | None = None,
                         delivery: str | None = None, visuals_from: str | None = None,
                         visuals: dict | None = None, plugins: list[str] | None = None) -> dict:
    """Create a magic effect driven by a Papyrus script, and an enchantment that uses it, in one call.

    source: the full script, starting `Scriptname <script_name> Extends ActiveMagicEffect`; it is compiled
    first (a compile error changes nothing). Typical events: OnEffectStart(Actor akTarget, Actor akCaster),
    OnUpdate (RegisterForSingleUpdate), OnEffectFinish; undo any state there, because armor effects stop
    when the item is removed. kind: "armor" (constant, self), "weapon" (on hit) or "staff". The ENCH is named
    <editor_id>Ench unless enchantment_editor_id is given ("" skips it). extra_effects adds vanilla effects to
    the same enchantment, e.g. [{"effect": "EnchParalysisFFContact", "duration": 600}]. duration is the script
    effect's own (default 1 for weapons, 0 for armor). Apply it with enchant_item.
    base_effect: a vanilla MGEF to imitate (e.g. "EnchParalysisFFContact"); the new effect copies its data,
    keywords and conditions so weapons keep their charge bar and recharge option. drop_conditions: condition
    indexes of that copy to remove (see diff_records/list_conditions; vanilla paralysis has a 25% chance one).
    description is shown in the effect's tooltip. See the skyrim-enchantments skill.
    delivery: "touch" (a short-range ray: the script gets a distance check, as touch spells do not work with
    script effects), "aimed", "ray" (concentration beam) or "self": makes an effect for a spell, scroll or
    staff by copying the matching vanilla spell effect (no ENCH unless enchantment_editor_id is given).
    visuals_from: a vanilla MGEF such as "FireDamageFFAimed" whose impact data, hit/casting art, shaders and
    light are copied (its projectile and explosion only when delivery is aimed). visuals: {field: vanilla
    editor ID or 0} overrides: projectile, explosion, impact_data, hit_effect_art, casting_art, hit_shader,
    enchant_shader, casting_light.
    """
    try:
        _auto_snapshot(target_plugin, "pre_script_effect")
        from tools.records.enchant import create_script_effect as run
        def rebuild():
            with _lock:
                _models.clear()
            return npc_builder(_with_target(plugins, target_plugin))
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, script_name,
                  source, description, kind, enchantment_editor_id, cost, rebuild, extra_effects, duration,
                  base_effect, drop_conditions, delivery, visuals_from=visuals_from, visuals=visuals)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def enchant_item(item: str, target_plugin: str, enchantment: str, charge: int | None = None,
                 replace: bool = False, plugins: list[str] | None = None) -> dict:
    """Attach an enchantment (ENCH) to a weapon or armor/jewelry in target_plugin.

    Writes EITM (and EAMT charge for weapons, default 500; worn items are constant so charge is refused).
    Refuses an already enchanted item unless replace is true. The item may be vanilla (an override is
    added) or already in target_plugin.
    """
    try:
        from tools.records.enchant import enchant_item as run
        res = run(_editor(_with_target(plugins, target_plugin)), item, target_plugin, enchantment, charge, replace)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


def _refresher(plugins, target_plugin):
    """Callable returning a fresh (builder, editor) that sees everything written so far."""
    def refresh():
        with _lock:
            _models.clear()
        loaded = _with_target(plugins, target_plugin)
        return npc_builder(loaded), _editor(loaded)
    return refresh


@mcp.tool()
def create_script_effects(target_plugin: str, items: list[dict], plugins: list[str] | None = None) -> list[dict]:
    """Create several script enchantments, and attach each to its item, in one call.

    items: list of dicts with the create_script_effect fields (editor_id, name, script_name, source and the
    optional description, kind, cost, extra_effects, ...) plus optional `item` (the ARMO/WEAP editor ID to
    enchant with the new ENCH) and `replace` (true to overwrite its current enchantment). One snapshot is
    taken first. Items are done in order; a failing one is reported and the rest still run (a compile error
    changes nothing for that item). Returns one result per item: the effect/enchantment, plus `enchanted`.
    """
    results = []
    _auto_snapshot(target_plugin, "pre_script_effects")
    for spec in items:
        spec = dict(spec)
        item, replace = spec.pop("item", None), spec.pop("replace", False)
        spec.pop("target_plugin", None)
        spec.pop("plugins", None)
        res = create_script_effect(target_plugin=target_plugin, plugins=plugins, **spec)
        if "error" not in res and item:
            ench = (res.get("enchantment") or {}).get("editor_id")
            if ench:
                res["enchanted"] = enchant_item(item=item, target_plugin=target_plugin, enchantment=ench,
                                                replace=replace, plugins=plugins)
            else:
                res["enchanted"] = {"error": "no enchantment was created to attach"}
        results.append(res)
    return results


@mcp.tool()
def create_enchanted_item(source: str, target_plugin: str, editor_id: str, name: str, script_name: str,
                          script_source: str, effect_description: str = "", description: str | None = None,
                          kind: str | None = None, cost: int = 200, charge: int | None = None,
                          extra_effects: list[dict] | None = None, duration: int | None = None,
                          cell: str | None = None, x: float | None = None, y: float | None = None,
                          z: float | None = None, near: str | None = None, rotation_z: float = 0.0,
                          plugins: list[str] | None = None) -> dict:
    """Make a new item with its own scripted enchantment (SKSE or vanilla Papyrus), and optionally place it.

    One call: compile-check script_source (nothing changes if it fails), clone `source` (a vanilla ARMO or
    WEAP) as `editor_id`/`name`, create the script effect <editor_id>Effect and enchantment
    <editor_id>EffectEnch, attach it, and when `cell` is given place the item (x/y/z, or near=something in
    the cell). kind is inferred from the source ("armor" or "weapon"); weapons take charge and duration
    (script effect length, default 1). cost is the enchantment's gold cost (200 avoids the zero-cost
    warning). script_source is the full ActiveMagicEffect script. Uses the same pieces as clone_record,
    create_script_effect, enchant_item and place_item, with one snapshot first. Check SKSE use with
    detect_skse and ask the user before using SKSE calls (see the skyrim-skse-scripting skill).
    """
    from tools.records.maintenance import check_script
    try:
        checked = check_script(script_source)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}
    if not checked.get("ok"):
        return {"error": "script does not compile; nothing was changed", "compiler": checked.get("output")}
    kind = kind or {"ARMO": "armor", "WEAP": "weapon"}.get(
        (resolve_form(source, plugins=plugins).get("matches") or [{}])[0].get("type"))
    if kind not in ("armor", "weapon"):
        return {"error": "source must be an ARMO or WEAP (or pass kind='armor' or 'weapon')"}
    _auto_snapshot(target_plugin, "pre_enchanted_item")
    steps = {}
    steps["item"] = clone_record(source=source, target_plugin=target_plugin, editor_id=editor_id, name=name,
                                 description=description, plugins=plugins)
    if "error" in steps["item"]:
        return {"error": steps["item"]["error"], "steps": steps}
    steps["effect"] = create_script_effect(target_plugin=target_plugin, editor_id=f"{editor_id}Effect",
                                           name=name, script_name=script_name, source=script_source,
                                           description=effect_description, kind=kind, cost=cost,
                                           extra_effects=extra_effects, duration=duration, plugins=plugins)
    ench = (steps["effect"].get("enchantment") or {}).get("editor_id")
    if "error" in steps["effect"] or not ench:
        return {"error": steps["effect"].get("error", "no enchantment was created"), "steps": steps}
    with _lock:
        _models.clear()
    steps["enchant"] = enchant_item(item=editor_id, target_plugin=target_plugin, enchantment=ench,
                                    charge=charge, plugins=plugins)
    if "error" in steps["enchant"]:
        return {"error": steps["enchant"]["error"], "steps": steps}
    with _lock:
        _models.clear()
    if cell:
        steps["placed"] = place_item(base=editor_id, target_plugin=target_plugin, cell=cell, x=x, y=y, z=z,
                                     rotation_z=rotation_z, editor_id=f"{editor_id}Ref", near=near,
                                     plugins=plugins)
        if "error" in steps["placed"]:
            return {"error": steps["placed"]["error"], "steps": steps}
    return {"item": editor_id, "enchantment": ench, "script": script_name, "steps": steps,
            "next": "validate_plugin, then deploy_plugin(mode='both') and restart Skyrim; "
                    f"enchantment_test_plan('{target_plugin}', '{editor_id}') lists the in-game checks."}


@mcp.tool()
def create_scroll(target_plugin: str, editor_id: str, name: str, effects: list[dict], delivery: str = "aimed",
                  description: str = "", cost: int = 0, plugins: list[str] | None = None) -> dict:
    """Create a scroll (SCRL) that casts the given effects once, modelled on a vanilla scroll.

    effects: [{"effect": MGEF, "magnitude": 0, "area": 0, "duration": 0}]; the MGEFs' own delivery must
    match delivery (self, touch, aimed, target_actor, target_location). Place it with place_item or
    add it with player.additem (item_console_commands).
    """
    try:
        _auto_snapshot(target_plugin, "pre_scroll")
        from tools.records.magic_items import create_scroll as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, effects,
                  delivery, description, cost)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_spell_tome(target_plugin: str, editor_id: str, name: str, spell: str, text: str = "",
                      value: int | None = None, plugins: list[str] | None = None) -> dict:
    """Create a spell tome (BOOK) that teaches `spell`, a SPEL already in target_plugin, when read.

    text is the book body (see the skyrim-book-writing skill). value defaults to the vanilla tome's price.
    """
    try:
        _auto_snapshot(target_plugin, "pre_tome")
        from tools.records.magic_items import create_spell_tome as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, spell,
                  text, value)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_impact_reaction(target_plugin: str, prefix: str, groups: list[dict],
                           source_set: str = "MAGFirebolt01ImpactSet", projectile_from: str | None = None,
                           projectile_model: str | None = None, script_name: str | None = None,
                           lifetime: float = 6.0) -> dict:
    """Make a projectile react differently to each surface it hits (stone, wood, metal, flesh...).

    Builds, in one call: a copy of a vanilla impact data set (every surface material gets its own IMPACT record)
    whose records each spawn an invisible hazard for that material's group, one hazard per group, and (with
    `projectile_from`) a cloned projectile. groups: ordered [{name, materials: [substrings of the material editor
    ID such as "Stone", "Wood", "Skin"], item: vanilla editor ID or form ID to spawn, optional}]; the first match
    wins and materials that match none go to the LAST group, so make it the catch-all ("Other", materials []).
    When any group has an `item`, a script (`script_name`, default <prefix>_Haz) is compiled and attached to every
    hazard and places that group's item at the impact. Without items the hazards are bare: attach your own script
    with attach_script (HAZD is supported). No SKSE needed. projectile_from: a vanilla PROJ to clone (e.g.
    "FireboltProjectile01"); projectile_model: its model, e.g. "Clutter\\\\Wine\\\\WineBottle01AEmpty.nif".
    Returns impact_set, projectile and hazard form IDs: wire them into a script effect with
    create_script_effect(delivery="aimed") then edit_record fields `impact_data` and `projectile` (and
    archetype 1, actor_value 4294967295). The spell needs only that one aimed effect: script effects start only
    when an actor is hit, but the impact still happens on walls and ground. See skyrim-impact-reactions.
    """
    def run():
        from tools.records.impact import create_impact_reaction as build
        _auto_snapshot(target_plugin, "pre_impact_reaction")
        res = build(OUTPUT_DIR, DATA_DIR, target_plugin, prefix, groups, source_set, projectile_from,
                    projectile_model, script_name, lifetime)
        _invalidate()
        return res
    return _guarded(run)


@mcp.tool()
def create_projectile(target_plugin: str, editor_id: str, source: str = "CWCatapultProjectile",
                      model: str | None = None, speed: float | None = None, gravity: float | None = None,
                      explosion_damage: float | None = None, explosion_radius: float | None = None,
                      explosion_force: float | None = None, lifetime: float | None = None,
                      explosion_mesh_scale: float | None = None) -> dict:
    """Clone a vanilla projectile (and its explosion) with a new model, speed, gravity and explosion strength.

    source: a vanilla PROJ editor ID. The default CWCatapultProjectile is a heavy missile that arcs under
    gravity 1.0 and explodes on impact; arrows use gravity 0.35 and bolts 0. model: a .nif path, e.g.
    "Traps\\\\FallingRocks\\\\TrapFallingRockSm01.nif". Any explosion_* value clones the explosion as
    <editor_id>Explosion with that damage, radius (units) or force. explosion_mesh_scale (e.g. 0.3) also saves a
    rescaled copy of the explosion's mesh (visuals and collision) under Meshes\\\\<plugin>\\\\ and points the
    explosion at it. Returns the projectile and explosion form
    IDs; wire the projectile into an aimed effect with edit_record field `projectile`. To fire it from above a
    target, cast a spell that uses it from a marker (Spell.Cast(marker, target)).
    """
    def run():
        from tools.records.impact import create_projectile as build
        _auto_snapshot(target_plugin, "pre_projectile")
        res = build(OUTPUT_DIR, DATA_DIR, target_plugin, editor_id, source, model, speed, gravity,
                    explosion_damage, explosion_radius, explosion_force, lifetime, explosion_mesh_scale)
        _invalidate()
        return res
    return _guarded(run)


@mcp.tool()
def describe_mesh(source: str) -> dict:
    """Summarise a .nif (path relative to Meshes, from output, Data or a BSA): block counts, node and shape
    scales, collision shapes and whether it is physics-driven.

    A physics-driven mesh (rigid bodies, e.g. debris explosions) ignores its root scale; shrink it with
    scale_mesh visual_scale plus collision_scale. Particle blocks, if any, are listed under particle_blocks.
    """
    from tools.core import mesh_tools
    return _guarded(lambda: mesh_tools.describe_mesh(OUTPUT_DIR, DATA_DIR, source))


@mcp.tool()
def scale_mesh(source: str, dest: str, root_scale: float | None = None, node_scale: float | None = None,
               visual_scale: float | None = None, collision_scale: float | None = None) -> dict:
    """Save a rescaled copy of a .nif to output/Meshes/<dest> (dest is relative to Meshes, e.g.
    "MyMod\\\\SmallBlast.nif"). Point a record's model at it, then package_plugin ships it.

    Each factor multiplies the current value: root_scale the root node, node_scale all other nodes,
    visual_scale every shape, collision_scale convex collision shapes. Use describe_mesh first; physics-driven
    effects ignore root_scale. Install loose files with install_plugin before testing in game.
    """
    from tools.core import mesh_tools
    return _guarded(lambda: mesh_tools.scale_mesh(
        OUTPUT_DIR, DATA_DIR, source, dest, root_scale, node_scale, visual_scale, collision_scale))


@mcp.tool()
def search_models(query: str, limit: int = 40) -> dict:
    """Find .nif paths (loose in output/Data or inside the BSAs) whose path contains every word of the query,
    e.g. "falling rock" or "fireball exp". Paths are relative to Meshes, ready for a MODL or create_projectile
    model."""
    from tools.core import mesh_tools
    return _guarded(lambda: mesh_tools.search_models(OUTPUT_DIR, DATA_DIR, query, limit))


@mcp.tool()
def add_script_trace(plugin: str, script: str, tag: str | None = None, remove: bool = False) -> dict:
    """Add (or remove) a Debug.Trace line at the start of every event and function of a script, then recompile.

    Use it first when a script "does nothing": after reproducing in game, read_papyrus_log(filter="<tag>",
    since_minutes=5) shows which handlers ran. Each line reads `<tag> <Event or Function>`; tag defaults to
    `TR_<script>`. remove=true strips the lines it added. Reinstall afterwards (install_plugin).
    """
    from tools.records.edit_tools import add_script_trace as run
    return _guarded(lambda: run(_out_path(plugin), script, tag, remove))


@mcp.tool()
def create_shader(target_plugin: str, editor_id: str, color: str, source: str = "MagicArmorEbonyFleshFXS",
                  plugins: list[str] | None = None) -> dict:
    """Create an effect shader (EFSH) by cloning a vanilla one and recolouring it, e.g. a gold skin tint.

    color: '#RRGGBB'. source: the vanilla shader to copy (default Ebony Flesh; find others with
    search_forms("EFSH", ...)). Play it from a script with
    `(Game.GetFormFromFile(0x000B2C, "Plugin.esp") as EffectShader).Play(akTarget)` (local ID, no load-order
    byte). The colour bytes are a best guess, so check the look in game.
    """
    try:
        _auto_snapshot(target_plugin, "pre_shader")
        from tools.records.items import create_shader as run
        res = run(_refresher(plugins, target_plugin), target_plugin, editor_id, color, source)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_unique_item(source: str, target_plugin: str, editor_id: str, name: str,
                       description: str | None = None, enchantment: str | None = None,
                       charge: int | None = None, replace_enchantment: bool = False, cell: str | None = None,
                       x: float = 0.0, y: float = 0.0, z: float = 0.0, rotation_x: float = 0.0,
                       rotation_y: float = 0.0, rotation_z: float = 0.0, persistent: bool = False,
                       ref_editor_id: str | None = None, plugins: list[str] | None = None) -> dict:
    """Make a custom item in one call: clone a vanilla item, rename it, enchant it and place it in a cell.

    source: the vanilla WEAP/ARMO/MISC/BOOK to clone. enchantment (an ENCH editor ID, from create_enchantment
    or create_script_effect) is optional; weapons get `charge` (default 500) and spawn with full charge.
    Give cell and x/y/z to place it in the world (rotation_x 90 lays a dagger flat); omit cell to only create it.
    """
    try:
        _auto_snapshot(target_plugin, "pre_unique_item")
        from tools.records.items import create_unique_item as run
        res = run(_refresher(plugins, target_plugin), source, target_plugin, editor_id, name, description,
                  enchantment, charge, replace_enchantment, cell, x, y, z, rotation_x, rotation_y, rotation_z,
                  persistent, ref_editor_id)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def deploy_plugin(plugin: str, mode: str = "package", remove_loose: bool = False) -> dict:
    """Validate a plugin, then ship it: a Vortex zip (mode "package"), loose files in Data (mode "install")
    or both (mode "both": zip, then install loose copies into Data for testing).

    Validation errors stop the deploy. When packaging, loose copies already in the Data folder are listed
    (they override Vortex's files); remove_loose deletes them so the Vortex install is what runs.
    """
    from tools.records.maintenance import deploy_plugin as run
    try:
        return run(_out_path(plugin), DATA_DIR, mode, remove_loose)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def item_console_commands(plugin: str, query: str | None = None, sections: list[str] | None = None) -> dict:
    """In-game console commands to try a plugin's own items, spells, cells and NPCs (additem, addspell, coc...).

    query: only records whose editor ID contains it (e.g. "Aurelius"). sections: any of items, spells, cells,
    npcs, effects, placed (default: all but placed, the teleports to every named placed reference).
    Form IDs use XX for the load-order index; run `help <EditorID> 0` in the console to see the real prefix.
    For one enchanted item, enchantment_test_plan gives a fuller checklist.
    """
    from tools.records.maintenance import item_console_commands as run
    try:
        return run(_out_path(plugin), query, sections)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def enchantment_test_plan(plugin: str, item: str) -> dict:
    """In-game test checklist for an enchanted item (or an ENCH editor ID) in an output plugin.

    Lists the console commands to add and equip it, each effect with its magnitude, description and script,
    ability spells the script looks up, whether it needs SKSE (start via skse64_loader.exe) and where the
    Papyrus log is. Built from the plugin's records and the scripts' .psc sources.
    """
    from tools.records.maintenance import enchantment_test_plan as run
    try:
        return run(_out_path(plugin), item)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def check_script(source: str) -> dict:
    """Compile a Papyrus script as a dry run: returns ok and the compiler output; writes nothing to any plugin.

    source starts with `Scriptname <name> ...`. Uses the same include paths as create_script (SKSE sources
    first when installed, then vanilla), so it shows whether an idea compiles before any record is touched.
    """
    from tools.records.maintenance import check_script as run
    try:
        return run(source)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def resolve_form(identifier: str, signature: str | None = None, plugins: list[str] | None = None) -> dict:
    """Look up the exact form for an editor ID (e.g. JobJarlFaction) and return its IDs, ready for a script.

    Returns form_id (8 hex, load-order prefixed), local_id (6 hex, the value for Game.GetFormFromFile(0x...,
    "Plugin.esp")), type, name and plugin for exact editor ID matches, or the closest few names when there is
    none. signature narrows the type (FACT, KYWD, SPEL, ...). Use it instead of guessing Skyrim.esm IDs.
    """
    from tools.core.quest_model import LOAD_SIGS
    resolver = npc_builder(plugins).resolver
    sigs = [signature.upper()] if signature else sorted(LOAD_SIGS)
    found = resolver.search(sigs, identifier, 200)
    exact = [d for d in found if (d["editor_id"] or "").lower() == identifier.lower()]
    for d in exact:
        d["local_id"] = d["form_id"][2:]
    if exact:
        return {"matches": exact}
    return {"matches": [], "similar": [d["editor_id"] for d in found[:8]],
            "error": f"no record with editor ID {identifier!r}"}


@mcp.tool()
def create_enchantment(target_plugin: str, editor_id: str, name: str, effects: list[dict],
                       kind: str = "weapon", cost: int = 0, auto_calc: bool = True,
                       plugins: list[str] | None = None) -> dict:
    """Create a custom enchantment (ENCH) from existing magic effects (MGEF).

    effects: [{"effect": MGEF editor ID/name/form ID, "magnitude": 0, "area": 0, "duration": 0}].
    kind: "weapon" (fire-and-forget on hit, touch), "armor" (constant effect, self; duration must be 0) or
    "staff". Find effects with search_forms("MGEF", ...). Weapon effects must be touch/fire-and-forget MGEFs
    and armor effects constant/self ones. Then apply it with edit_record: EITM (the ENCH) on the WEAP/ARMO,
    plus EAMT (u16 charge) on weapons. A fully new effect needs a cloned MGEF (clone_record + edit_record),
    optionally with a Papyrus script. See the skyrim-enchantments skill.
    """
    try:
        from tools.records.enchant import create_enchantment as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, effects,
                  kind, cost, auto_calc=auto_calc)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def clone_record(source: str, target_plugin: str, editor_id: str, name: str | None = None,
                 description: str | None = None, signature: str | None = None,
                 plugins: list[str] | None = None) -> dict:
    """Clone a vanilla record (BOOK, WEAP, MISC, ARMO...) into target_plugin under a new editor ID.

    Text is written inline (the plugin must not be localized), masters are added, scripts are removed.
    name sets FULL, description sets DESC (a book's text). signature narrows the lookup. Follow with
    edit_record to change stats or add e.g. EITM/EAMT. A snapshot is taken first.
    """
    from tools.records.clone import clone_record as run
    try:
        _auto_snapshot(target_plugin, "pre_clone")
        res = run(npc_builder(_with_target(plugins, target_plugin)), source, target_plugin, editor_id, name,
                  description, signature)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def clone_records(target_plugin: str, items: list[dict], plugins: list[str] | None = None) -> dict:
    """Clone several vanilla records into target_plugin in one call (safe to use instead of parallel clone_record calls).

    items: list of {source, editor_id, name?, description?, signature?}, same meaning as clone_record.
    One snapshot is taken first. A failing item is reported in `errors` and the others still run.
    """
    from tools.records.clone import clone_record as run
    created, errors = [], []
    try:
        _auto_snapshot(target_plugin, "pre_clone")
        for item in items:
            try:
                res = run(npc_builder(_with_target(plugins, target_plugin)), item["source"], target_plugin,
                          item["editor_id"], item.get("name"), item.get("description"), item.get("signature"))
                created.append(res["created"])
            except (ValueError, FileNotFoundError, KeyError) as e:
                errors.append({"editor_id": item.get("editor_id"), "error": str(e)})
            finally:
                _invalidate()
        return {"path": str(_out_path(target_plugin)), "created": created, "errors": errors}
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


def _spot_near(plugins, target_plugin, cell, near, clearance=40.0):
    """A free floor point beside the first reference in `cell` whose base editor ID or name matches `near`."""
    from tools.cells.cell_contents import find_free_spots as free, get_cell_contents as contents
    b = _cell_builder(plugins, target_plugin)
    seen = contents(b, cell, near, None, 5)
    refs = seen.get("references") or []
    if not refs:
        raise ValueError(f"nothing matching {near!r} in cell {cell!r}; use get_cell_contents to see what is there")
    ref = refs[0]
    spots = free(b, cell, ref["x"], ref["y"], ref["z"], 1, 30.0, clearance, 400.0).get("spots") or []
    if not spots:
        raise ValueError(f"no free floor spot within 400 units of {near!r}")
    return spots[0]["x"], spots[0]["y"], spots[0]["z"]


@mcp.tool()
def place_item(base: str, target_plugin: str, cell: str, x: float | None = None, y: float | None = None,
               z: float | None = None,
               rotation_z: float = 0.0, scale: float | None = None, persistent: bool = False,
               editor_id: str | None = None, rotation_x: float = 0.0, rotation_y: float = 0.0,
               charge: float | None = None, plugins: list[str] | None = None, near: str | None = None) -> dict:
    """Place one reference to any base object (book, armor, misc item, static...) in an existing cell.

    base: editor ID, name or form ID, including records already in target_plugin. cell: editor ID or name
    (see search_cells). x, y, z in game units, rotation_x/y/z in degrees (rotation_x 90 lays a dagger flat).
    Instead of coordinates, pass near: the editor ID or name of something already in the cell (an NPC, a
    table...) and the item goes on the nearest free floor spot beside it. Coordinates win when given.
    Use get_cell_contents for the cell's furniture and shelf positions, or search_references to copy
    coordinates from a nearby object. An enchanted weapon is placed with full charge (its EAMT); pass charge
    to override. Set persistent for items a script or quest must reach. The file is backed up to .bak.
    """
    try:
        if x is None or y is None or z is None:
            if not near:
                raise ValueError("give x, y and z, or near (something in the cell to place the item beside)")
            x, y, z = _spot_near(plugins, target_plugin, cell, near)
        from tools.cells.place_item import place_item as run
        res = run(npc_builder(_with_target(plugins, target_plugin)), base, target_plugin, cell, x, y, z,
                  rotation_z, scale, persistent, editor_id, rotation_x, rotation_y, charge)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def get_cell_contents(cell: str, query: str | None = None, signature: str | None = None, limit: int = 100,
                      x: float | None = None, y: float | None = None, radius: float | None = None,
                      plugins: list[str] | None = None, target_plugin: str | None = None) -> dict:
    """List what is placed in a cell: each reference's base (type, editor ID, name) and position.

    target_plugin: the output plugin being authored; its cells, references and bases are included.

    cell: editor ID or name. query filters by base editor ID or name; signature by base type (STAT, FURN,
    CONT, BOOK...). x, y and radius keep only references within that horizontal distance, nearest first.
    Use it to find shelves, tables and floor spots before place_item (or use find_free_spots).
    Pass `plugins` with Skyrim.esm and the plugin being authored (e.g. ["Skyrim.esm", "My.esp"]) so its
    references and base records are included.
    """
    try:
        from tools.cells.cell_contents import get_cell_contents as run
        return run(_cell_builder(plugins, target_plugin), cell, query, signature, limit, x, y, radius)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def find_free_spots(cell: str, x: float, y: float, z: float, count: int = 1, spacing: float = 30.0,
                    clearance: float = 25.0, radius: float = 300.0, height: float = 120.0,
                    plugins: list[str] | None = None, target_plugin: str | None = None) -> dict:
    """Find free floor points near (x, y, z) in a cell, nearest first, on a grid of `spacing` units.

    A point is free when no reference within `height` of z lies closer than `clearance` (lights are ignored).
    Pass target_plugin (the plugin being authored) so its own cell and references count. Feed the points to
    place_item, or use place_items to do both; place_item(near=...) picks a spot for you.
    """
    try:
        from tools.cells.cell_contents import find_free_spots as run
        return run(_cell_builder(plugins, target_plugin), cell, x, y, z, count, spacing, clearance, radius, height)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def place_items(bases: list[str], target_plugin: str, cell: str, x: float, y: float, z: float,
                spacing: float = 30.0, clearance: float = 25.0, radius: float = 300.0,
                rotation_z: float = 0.0, plugins: list[str] | None = None) -> dict:
    """Place several items (books, scrolls, weapons, misc...) on free floor spots nearest (x, y, z) in a cell.

    bases: editor IDs of items in target_plugin or vanilla ones. Each reference is named <base>Ref. Existing
    objects (including ones in target_plugin) are avoided; the call fails if the radius holds too few spots.
    """
    try:
        _auto_snapshot(target_plugin, "pre_place_items")
        from tools.cells.place_items import place_items as run
        return run(_refresher(plugins, target_plugin), bases, target_plugin, cell, x, y, z, spacing, clearance,
                   radius, rotation_z)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def create_spell_set(target_plugin: str, prefix: str, name: str, script_name: str, source: str,
                     description: str = "", variants: list[str] | None = None, duration: int = 10,
                     magnitude: float = 0, costs: dict | None = None, tome_texts: dict | None = None,
                     tomes: bool = True, scroll: bool = True, staff: bool = True,
                     staff_source: str = "StaffParalyze", staff_charge: int = 3000, cell: str | None = None,
                     x: float = 0.0, y: float = 0.0, z: float = 0.0, spacing: float = 30.0,
                     clearance: float = 25.0, radius: float = 300.0, visuals_from: str | None = None,
                     visuals: dict | None = None, plugins: list[str] | None = None) -> dict:
    """Build a spell family from one Papyrus effect script in a single call.

    Creates a script effect per delivery, a spell per variant (touch is a short-range ray; bolt, ray, burst, nova; default all),
    a spell tome per spell, a scroll and an enchanted staff, and, if cell is given, places the tomes, scroll
    and staff on free floor spots nearest x, y, z. source is the full ActiveMagicEffect script. costs maps a
    variant to its mana cost ({"ray": 40}); tome_texts maps a variant to the book body. Editor IDs derive from
    prefix: <prefix>TouchSpell, <prefix>TouchTome, <prefix>Scroll, <prefix>Staff... A snapshot is taken first.
    Concentration (ray) and self-area (nova) behaviour should be checked in game. See the skyrim-enchantments skill.
    visuals_from: a vanilla MGEF such as "FireDamageFFAimed" whose impact data and hit/casting art every effect
    copies (the projectile and explosion only on the aimed effect); visuals: {field: vanilla editor ID} overrides.
    """
    try:
        _auto_snapshot(target_plugin, "pre_spell_set")
        from tools.records.spell_set import create_spell_set as run
        return run(_refresher(plugins, target_plugin), target_plugin, prefix, name, script_name, source,
                   description, variants, duration, magnitude, costs, tome_texts, tomes, scroll, staff,
                   staff_source, staff_charge, cell, x, y, z, spacing, clearance, radius, visuals_from, visuals)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def create_cell(target_plugin: str, editor_id: str, name: str | None = None, source: str | None = None,
                can_travel: bool = True, copy_references: bool = True, copy_navmesh: bool = True,
                plugins: list[str] | None = None) -> dict:
    """Create a new interior cell in target_plugin, from scratch or by cloning an existing interior cell.

    source: editor ID, name or 8-digit form ID of an interior cell to clone (its lighting, music, location
    and other settings are copied). With copy_references (default) its placed objects are copied too, minus
    actors, door teleports and scripts, and with copy_navmesh (default) so are its navmeshes, so NPCs can
    path (no navmesh index entry is written). Without source a lit, empty cell is made and name is
    required. Text is written inline (the plugin must not be localized). The new cell can be used as
    placement.cell by NPC/quest tools. A snapshot is taken first.
    """
    from tools.cells.cell_create import create_cell as run
    try:
        _auto_snapshot(target_plugin, "pre_cell")
        res = run(npc_builder(plugins), target_plugin, editor_id, name, source, can_travel, copy_references,
                  copy_navmesh)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def create_worldspace(target_plugin: str, editor_id: str, name: str, cells_x: int = 8, cells_y: int | None = None,
                      seed: int = 1, amplitude: float = 6000.0, feature_cells: float = 3.0,
                      heightmap: str | None = None, island: bool = False, snow_line: float = 4200.0,
                      base_height: float = 0.0, plugins: list[str] | None = None) -> dict:
    """Create a new exterior worldspace with generated terrain in target_plugin (the plugin is made if missing).

    The terrain is Perlin noise (seed, amplitude = peak height in units, feature_cells = size of the largest
    hills in cells), or a grey-scale image at `heightmap` (black = below sea level, white = amplitude) resampled
    to cells_x by cells_y (1-64 each, 4096 units per cell). base_height is added to every height (sea level is 0,
    so a negative value such as -2000 sinks valleys under water; cells with terrain below 0 get water).
    With island (off by default) the outer edges become a flat sea floor, so cells there look like flat tiles.
    Textures use height, slope, curvature and seeded noise (beach, grass, meadow, dirt, tundra, rock, snow above
    snow_line). Cells are numbered from 0,0; enter with `cow <editor_id> 0 0`. No LOD, navmesh, regions or
    placed objects are generated.
    """
    from tools.cells.worldspace import create_worldspace as run
    try:
        _auto_snapshot(target_plugin, "pre_worldspace")
        res = run(npc_builder(plugins), target_plugin, editor_id, name, cells_x, cells_y, seed, amplitude,
                  feature_cells, heightmap, island, snow_line, base_height=base_height)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def generate_terrain_lod(target_plugin: str, worldspace: str, plugins: list[str] | None = None) -> dict:
    """Generate terrain LOD for a worldspace in target_plugin (such as one made by create_worldspace).

    Reads the heights and texture blending back from the plugin's LAND records and writes, next to the plugin,
    Meshes/Terrain/<worldspace>/*.btr, Textures/Terrain/<worldspace>/*.dds (diffuse and _n normal) for LOD levels
    4, 8, 16 and 32, plus LODSettings/<worldspace>.lod. package_plugin and install_plugin ship these files.
    Terrain only: no object, tree or water LOD. Run again after changing the terrain.
    """
    from tools.cells.terrain_lod import generate_terrain_lod as run
    try:
        return run(npc_builder(plugins), target_plugin, worldspace)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def inspect_asset(source: str, words: int = 64, offset: int = 0) -> dict:
    """Decode a game or output file given its Data-relative path (loose, or inside any Data BSA).

    .btt (tree LOD chunk), .lst (tree LOD type list), .lod (LODSettings) and .dds are parsed into fields; any
    other file (.btr, NVNM dumps, unknown formats) gets an annotated dword/float dump of `words` dwords from
    `offset`. Use it to learn a vanilla binary format before writing a generator (see skyrim-lod-formats).
    """
    from tools.cells.world_inspect import inspect_asset as run
    return _guarded(lambda: run(OUTPUT_DIR, DATA_DIR, source, words, offset))


@mcp.tool()
def list_landscape_textures(query: str | None = None, grass_only: bool = False, limit: int = 100,
                            plugins: list[str] | None = None) -> list[dict] | dict:
    """List LTEX landscape textures: editor ID, form ID and how many grass records (GNAM) each grows.

    NoGrass variants have none. query is an editor-ID substring; grass_only keeps textures that grow grass. Use
    the editor IDs in LAND_TEXTURES (tools/cells/worldspace.py) or to remap LAND layers (see skyrim-landscape-textures).
    """
    from tools.cells.world_inspect import list_landscape_textures as run
    return _guarded(lambda: run(npc_builder(plugins), query, grass_only, limit))


@mcp.tool()
def render_worldspace(target_plugin: str, worldspace: str, out: str | None = None, scale: int = 4,
                      textures: bool = True, objects: bool = True, plugins: list[str] | None = None) -> dict:
    """Render a generated worldspace to a top-down PNG (north up) and return stats, to check it before launching Skyrim.

    The image is hillshaded landscape colour (from the LAND texture layers) with water tinted blue and one dot per
    placed object (green tree, brown dead tree, grey rock, yellow plant). Stats: height range, water fraction,
    object counts and object counts per slope band. Written to output/<worldspace>_preview.png unless out is given.
    """
    from tools.cells.world_inspect import render_worldspace as run
    return _guarded(lambda: run(npc_builder(plugins), target_plugin, worldspace, out, scale, textures, objects))


@mcp.tool()
def scatter_objects(target_plugin: str, worldspace: str, seed: int = 1, snow_line: float = 2000.0,
                    density: float = 1.0, layers: list[dict] | None = None,
                    plugins: list[str] | None = None) -> dict:
    """Place trees, rocks, shrubs and flowers over a generated worldspace by terrain height and slope.

    Reads the heights from the worldspace's LAND records. Default layers (placed in order, each keeping clear of the
    earlier ones): boulders and small rocks (any slope, snowy variants high up), pine and aspen forests (gentle
    slopes, patchy via a noise field, pines turn snowy near snow_line), shrubs/ferns and flowers. density scales every
    layer's chance. Re-running replaces what an earlier run placed from the same base records, so another seed
    gives a new layout. layers overrides the defaults: a list of {name, bases: [editor IDs], snow_bases, snow_from
    (fraction of snow_line), spacing, chance, cluster 0-1, min_height, max_height (units, or a fraction of snow_line
    when <= 1.5), min_slope, max_slope (degrees), scale: [lo, hi], radius, sink, align 0-1 (how far the object leans
    to the ground normal), vigor (thinner where the health field is low), barren (denser where it is low),
    dead_bases / dead_snow_bases (used where health is low)}. Pines and aspens thin out and pines turn dead in
    unhealthy areas. Run generate_worldspace_navmesh afterwards so the navmesh leaves gaps around them, and
    generate_tree_lod to give the placed trees distant billboards.
    """
    from tools.cells.world_features import scatter_objects as run
    try:
        layer_list = None if layers is None else [dict(l, scale=tuple(l['scale'])) if 'scale' in l else l
                                                  for l in layers]
        return run(npc_builder(plugins), target_plugin, worldspace, seed, snow_line, layer_list, density)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}


@mcp.tool()
def generate_tree_lod(target_plugin: str, worldspace: str, plugins: list[str] | None = None) -> dict:
    """Generate tree LOD for the trees placed in a worldspace (run after scatter_objects).

    Writes Meshes/Terrain/<worldspace>/Trees/*.btt and .lst, Textures/Terrain/<worldspace>/Trees/<worldspace>TreeLOD.dds
    and LODSettings/<worldspace>.lod next to the plugin. The billboard atlas and type list are copied from the
    game's own Tamriel tree LOD, so only vanilla pine and aspen types get a billboard. Package the plugin again
    afterwards; run it again after changing the trees.
    """
    from tools.cells.tree_lod import generate_tree_lod as run
    try:
        return run(npc_builder(plugins), target_plugin, worldspace)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def generate_worldspace_navmesh(target_plugin: str, worldspace: str, max_slope: float = 50.0,
                                water_level: float = 0.0, avoid_objects: bool = True,
                                plugins: list[str] | None = None) -> dict:
    """Generate a navmesh for every exterior cell of a worldspace from its terrain (such as one from create_worldspace).

    Each cell gets one NAVM of the terrain triangles that are walkable: no steeper than max_slope degrees, above
    water_level, and (avoid_objects) not under rocks or full-size trees placed in the cell. Triangle edges on cell
    borders are linked to the neighbouring cell's navmesh. Replaces navmeshes from an earlier run, so run it after
    scatter_objects. No NAVI record is written and the result has not been verified in game.
    """
    from tools.cells.world_features import generate_navmesh as run
    try:
        return run(npc_builder(plugins), target_plugin, worldspace, max_slope, water_level, avoid_objects)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def link_cells(target_plugin: str, prefix: str, a: dict, b: dict, door: str = "house", door_b: str | None = None,
               plugins: list[str] | None = None) -> dict:
    """Connect two cells with a pair of load doors so a custom interior can be entered and left without the console.

    a and b each: {"cell": editor ID or name, "x", "y", "z", "rotation_z"} in game units and degrees; for an
    exterior cell give "worldspace", "grid_x", "grid_y" instead of "cell". The door faces along rotation_z.
    The doors are named <prefix>DoorA and <prefix>DoorB. door/door_b: a preset (house, house_interior, shack,
    farmhouse, nordic, nordic_iron, dwemer, mine, cave, orc, passage) or any DOOR editor ID; door_b defaults to
    door. Each door teleports to a point about 80 units behind the other, facing away, as vanilla does. Use
    get_cell_contents / find_free_spots / search_references to choose coordinates. A snapshot is taken first;
    reinstall afterwards. NPCs only path through if the navmeshes are linked.
    """
    try:
        _auto_snapshot(target_plugin, "pre_link_cells")
        from tools.cells.door_link import link_cells as run
        return run(_refresher(plugins, target_plugin), target_plugin, prefix, a, b, door, door_b)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def create_location(target_plugin: str, editor_id: str, name: str, parent: str | None = None,
                    keywords: list[str] | None = None, cells: list[str] | None = None,
                    radius: float | None = None, plugins: list[str] | None = None) -> dict:
    """Create a location (LCTN) so a place has a name, shows the "discovered" banner and can be a quest target.

    parent: a location editor ID (e.g. WhiterunLocation). keywords: LocType keywords such as LocTypeDungeon,
    LocTypeInn, LocTypeHabitation. cells: editor IDs of cells already in target_plugin to assign to it. A
    snapshot is taken first. Pair with add_map_marker for a world-map icon.
    """
    try:
        _auto_snapshot(target_plugin, "pre_location")
        from tools.cells.location import create_location as run
        return run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, editor_id, name, parent,
                   keywords, cells, radius)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def add_map_marker(target_plugin: str, editor_id: str, name: str, x: float, y: float, z: float,
                   worldspace: str = "Tamriel", grid_x: int | None = None, grid_y: int | None = None,
                   marker_type: str = "landmark", visible: bool = False, can_travel: bool = True,
                   location: str | None = None, plugins: list[str] | None = None,
                   radius: float = 2000.0) -> dict:
    """Put a named world-map marker at a position in the world.

    The marker goes in the worldspace's persistent cell, as vanilla markers do, so it shows on the world map (a
    marker in an exterior cell only shows on the local map). marker_type: city,
    town, settlement, cave, camp, fort, nordic_ruin, dwemer_ruin, shipwreck, grove, landmark, dragon_lair, farm,
    wood_mill, mine, imperial_camp, stormcloak_camp, doomstone, wheat_mill, smelter, stable, imperial_tower,
    clearing, pass, altar, rock, lighthouse, orc_stronghold, giant_camp, shack, nordic_tower, nordic_dwelling,
    docks, shrine (or a number). visible (default off) shows it on the map from the start; leave it off and the
    "Discovered" notification appears when the player comes within radius game units. can_travel allows fast travel
    to it. location: an LCTN already in target_plugin to use this as its world marker. grid_x/grid_y are only used
    if the worldspace has no persistent cell. A snapshot is taken first.
    """
    try:
        _auto_snapshot(target_plugin, "pre_map_marker")
        from tools.cells.location import add_map_marker as run
        return run(_refresher(plugins, target_plugin), target_plugin, editor_id, name, x, y, z, marker_type,
                   None, worldspace, grid_x, grid_y, visible, can_travel, location, radius)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def edit_reference(reference: str, target_plugin: str, disable: bool | None = None, x: float | None = None,
                   y: float | None = None, z: float | None = None, rotation_x: float | None = None,
                   rotation_y: float | None = None, rotation_z: float | None = None, scale: float | None = None,
                   persistent: bool | None = None, worldspace: str = "Tamriel",
                   plugins: list[str] | None = None) -> dict:
    """Change an object already placed in the world by an official plugin: disable it, move, rotate or scale it.

    reference: the hex reference ID from search_references or get_cell_contents. Changes are written as an
    override in target_plugin; only the fields you give change (rotations in degrees, positions in game units,
    disable=false re-enables). Use this to clear a table for a custom NPC or move a vanilla prop. persistent
    makes the reference persistent. worldspace is used only for unnamed exterior cells. A snapshot is taken first.
    """
    try:
        _auto_snapshot(target_plugin, "pre_edit_reference")
        from tools.cells.edit_reference import edit_reference as run
        return run(_cell_builder(plugins, target_plugin), reference, target_plugin, disable, x, y, z, rotation_x,
                   rotation_y, rotation_z, scale, persistent, worldspace)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


def _record_tool(label, target_plugin, plugins, name, *args, module="loot_records"):
    """Run a tools.records function (loot_records by default) with a snapshot first and the usual error handling."""
    try:
        _auto_snapshot(target_plugin, f"pre_{label}")
        import importlib
        mod = importlib.import_module(f"tools.records.{module}")
        return getattr(mod, name)(npc_builder(_with_target(plugins, target_plugin)), target_plugin, *args)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def create_container(target_plugin: str, editor_id: str, name: str, items: list[dict] | None = None,
                     model: str = "Clutter\\Containers\\Chest01\\Chest01.nif", respawns: bool = False,
                     weight: float = 0.0, plugins: list[str] | None = None) -> dict:
    """Create a container (chest, barrel, sack) with starting contents, ready to place with place_item.

    items: [{"item": editor ID/name/form ID (an item or a leveled list), "count": 1}]. model: a nif path under
    Meshes (default a wooden chest). respawns: contents refill like a vanilla loot chest. Use edit_record to
    adjust it afterwards.
    """
    return _record_tool("container", target_plugin, plugins, "create_container", editor_id, name, items, model,
                        respawns, weight)


@mcp.tool()
def create_leveled_list(target_plugin: str, editor_id: str, entries: list[dict], kind: str = "item",
                        chance_none: int = 0, calc_all_levels: bool = False, calc_each: bool = True,
                        use_all: bool = False, plugins: list[str] | None = None) -> dict:
    """Create a leveled list: random loot (item), random actors (npc) or spells (spell) that scale with player level.

    entries: [{"form": editor ID/form ID, "level": 1, "count": 1}]. chance_none: percent chance of nothing.
    calc_each rolls separately for each item in a count; use_all gives every entry. Use it in a container, an
    outfit, NPC death item, or add_to_leveled_list.
    """
    return _record_tool("leveled_list", target_plugin, plugins, "create_leveled_list", editor_id, entries, kind,
                        chance_none, calc_all_levels, calc_each, use_all)


@mcp.tool()
def add_to_leveled_list(target_plugin: str, leveled_list: str, entries: list[dict],
                        plugins: list[str] | None = None) -> dict:
    """Add entries ({"form", "level", "count"}) to a leveled list, such as a vanilla loot or NPC list.

    A list from an official plugin is overridden in target_plugin, so other mods adding to it conflict
    (last loaded wins).
    """
    return _record_tool("add_to_list", target_plugin, plugins, "add_to_leveled_list", leveled_list, entries)


@mcp.tool()
def create_outfit(target_plugin: str, editor_id: str, items: list[str],
                  plugins: list[str] | None = None) -> dict:
    """Create an outfit (OTFT) from armor and leveled-item identifiers; assign it to an NPC's default outfit
    (DOFT) with edit_record."""
    return _record_tool("outfit", target_plugin, plugins, "create_outfit", editor_id, items)


@mcp.tool()
def create_recipe(target_plugin: str, editor_id: str, result: str, ingredients: list[dict],
                  station: str | None = None, count: int = 1, temper: bool = False,
                  conditions: list[dict] | None = None, plugins: list[str] | None = None) -> dict:
    """Create a crafting recipe (COBJ), or with temper=True a tempering (improve) recipe for a weapon or armor.

    ingredients: [{"item", "count"}]. station: forge, skyforge, sharpening, armor_table, cooking, smelter or
    tanning (default forge; tempering picks sharpening for weapons and armor_table for armor). conditions: as
    for create_package, e.g. a perk or quest-stage requirement. Not yet tested in game.
    """
    return _record_tool("recipe", target_plugin, plugins, "create_recipe", editor_id, result, ingredients, station,
                        count, temper, conditions)


@mcp.tool()
def create_global(target_plugin: str, editor_id: str, value: float = 0.0, kind: str = "float",
                  plugins: list[str] | None = None) -> dict:
    """Create a global variable (kind: float, short or long) holding a number a quest, condition or script reads."""
    return _record_tool("global", target_plugin, plugins, "create_global", editor_id, value, kind, module="world_records")


@mcp.tool()
def create_message(target_plugin: str, editor_id: str, text: str, title: str | None = None,
                   buttons: list[str] | None = None, seconds: float = 4.0,
                   plugins: list[str] | None = None) -> dict:
    """Create a message (MESG): a message box with buttons (Message.Show returns the pressed index) or, with no
    buttons, a corner notification shown for `seconds`."""
    return _record_tool("message", target_plugin, plugins, "create_message", editor_id, text, title, buttons,
                        seconds, module="world_records")


@mcp.tool()
def create_activator(target_plugin: str, editor_id: str, name: str, model: str | None = None,
                     clone_from: str | None = None, verb: str | None = None, script: str | None = None,
                     plugins: list[str] | None = None) -> dict:
    """Create an activator (ACTI): a lever, button, shrine or prop the player can use. model: a nif path, or
    clone_from: an existing activator to copy the mesh from. verb: the prompt word (e.g. "Pull"). script: the
    name of a compiled script to attach (make one with create_script). Place it with place_item."""
    return _record_tool("activator", target_plugin, plugins, "create_activator", editor_id, name, model, clone_from,
                        verb, script, module="world_records")


@mcp.tool()
def create_light(target_plugin: str, editor_id: str, name: str | None = None, radius: int = 256,
                 color: list[int] | None = None, flags: list[str] | None = None, model: str | None = None,
                 fade: float = 1.0, plugins: list[str] | None = None) -> dict:
    """Create a light (LIGH). color: [r, g, b] 0-255. flags: dynamic (default), carried, negative, flicker,
    off_by_default, flicker_slow, pulse, pulse_slow, spot, shadow_spot, shadow_hemisphere, shadow_omni. A
    carried light (torch) needs a model. Place it with place_item. Untested in game."""
    return _record_tool("light", target_plugin, plugins, "create_light", editor_id, name, radius,
                        tuple(color or (255, 255, 255)), flags, model, fade, module="world_records")


@mcp.tool()
def create_sound(target_plugin: str, editor_id: str, descriptor: str, plugins: list[str] | None = None) -> dict:
    """Create a sound object (SOUN) wrapping a sound descriptor (SNDR editor ID), for a script Sound property or
    a placed emitter. A raw SNDR will not work as a Papyrus Sound property."""
    return _record_tool("sound", target_plugin, plugins, "create_sound", editor_id, descriptor, module="world_records")


@mcp.tool()
def create_perk(target_plugin: str, editor_id: str, abilities: list[str] | None = None, name: str | None = None,
                description: str = "", hidden: bool = True, entry_points: list[dict] | None = None,
                skill: str | None = None, skill_level: int = 0, requires_perks: list[str] | None = None,
                plugins: list[str] | None = None) -> dict:
    """Create a perk that grants ability spells (create_spell kind=ability) and/or changes a game value through
    entry points, like a genuine perk (no active-effect entry; the entry point is what Ordinator-style perks use).

    entry_points: list of {entry_point, function, value, tabs?}. entry_point: the Skyrim entry point number or
    'pickpocket_chance'; function: set, add or multiply (or number); tabs: the entry point's condition tab count
    (default 3). Ability spells show in the active effects list; entry-point perks do not. For a perk in a skill
    tree use hidden=False, skill (e.g. Alchemy) with skill_level, and requires_perks (parent perk editor IDs);
    these become the perk's conditions, then place it with add_perk_to_skill_tree. Give it with
    Actor.AddPerk. Entry-point perks beyond pickpocket are untested in game."""
    return _record_tool("perk", target_plugin, plugins, "create_perk", editor_id, abilities, name, description,
                        hidden, True, entry_points, skill, skill_level, requires_perks, module="world_records")


@mcp.tool()
def add_perk_to_skill_tree(target_plugin: str, skill: str, perk: str, parents: list[str] | None = None,
                           x: int | None = None, y: int | None = None, horizontal: float | None = None,
                           vertical: float | None = None, plugins: list[str] | None = None) -> dict:
    """Add a perk (yours or any loaded one) as a node of a skill tree, e.g. skill Alchemy.

    Overrides the skill's AVIF in target_plugin, starting from the winning version among plugins (include a
    perk overhaul such as Ordinator in plugins so its tree is the base; the patch must load after it). parents:
    perk editor IDs in that tree whose node gets a line to the new one. x/y: grid cell; horizontal/vertical: the
    node's position in the constellation (default: offset from the first parent). Run package_plugin after."""
    try:
        _auto_snapshot(target_plugin, "pre_skill_tree")
        from tools.records.skill_tree import add_perk_to_skill_tree as run
        return run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, skill, perk, parents, x, y,
                   horizontal, vertical)
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


@mcp.tool()
def create_music(target_plugin: str, editor_id: str, file: str, priority: int = 3, fade: float = 12.0,
                 cells: list[str] | None = None, plugins: list[str] | None = None) -> dict:
    """Create a music type playing one audio file under Data (e.g. Music\\MyMod\\theme.xwm; you supply it) and
    set it as the music of cells in target_plugin. Untested in game."""
    return _record_tool("music", target_plugin, plugins, "create_music", editor_id, file, priority, fade, cells,
                        module="world_records")


@mcp.tool()
def create_weapon(target_plugin: str, source: str, editor_id: str, name: str | None = None,
                  damage: int | None = None, value: int | None = None, weight: float | None = None,
                  speed: float | None = None, reach: float | None = None, description: str | None = None,
                  plugins: list[str] | None = None) -> dict:
    """Make a custom weapon: clone a vanilla one (source) and set damage, gold value, weight, speed and reach by
    name. Omitted stats keep the source's. target_plugin must exist. Add an enchantment with enchant_item and
    place it with place_item or give it to an NPC with edit_npc add_inventory."""
    return _record_tool("weapon", target_plugin, plugins, "create_weapon", source, editor_id, name, damage, value,
                        weight, speed, reach, description, module="gear")


@mcp.tool()
def create_armor(target_plugin: str, source: str, editor_id: str, name: str | None = None,
                 armor_rating: float | None = None, value: int | None = None, weight: float | None = None,
                 description: str | None = None, plugins: list[str] | None = None) -> dict:
    """Make a custom armor piece: clone a vanilla one (source) and set the armor rating (as shown in game), gold
    value and weight by name. Omitted stats keep the source's. target_plugin must exist."""
    return _record_tool("armor", target_plugin, plugins, "create_armor", source, editor_id, name, armor_rating,
                        value, weight, description, module="gear")


@mcp.tool()
def set_npc_schedule(target_plugin: str, npc: str, entries: list[dict], prefix: str | None = None,
                     plugins: list[str] | None = None) -> dict:
    """Give an NPC a daily routine. entries: [{activity: sandbox|sleep|eat (or donor: any Skyrim.esm package),
    start: hour 0-24 (21.5 = 9:30pm), hours: 1-24, day?: 0 Sunday..6 Saturday}]. One package is cloned per entry
    (editor IDs prefix1, prefix2...; prefix defaults to <npc>Sched) and appended to the NPC's package list, whose
    order is its priority. Sleep and eat use the NPC's editor location, so place the NPC in a cell with a bed.
    The NPC may be vanilla (an override is added). Untested in game."""
    try:
        _auto_snapshot(target_plugin, "pre_schedule")
        from tools.records.ai_records import set_npc_schedule as run
        return run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, npc, entries, prefix,
                   refresh=lambda: (_invalidate(), npc_builder(_with_target(plugins, target_plugin)))[1])
    except (ValueError, FileNotFoundError, KeyError) as e:
        return {"error": str(e)}
    finally:
        _invalidate()


def _asset_voice(label, plugin, name, *args):
    """Run a tools.records.asset_voice function on a plugin with the usual error handling."""
    try:
        from tools.records import asset_voice
        return getattr(asset_voice, name)(_out_path(plugin), *args, data_dir=DATA_DIR)
    except (ValueError, FileNotFoundError, KeyError, RuntimeError) as e:
        return {"error": str(e)}


@mcp.tool()
def duplicate_assets(plugin: str, source: str, dest: str, editor_id: str | None = None, mode: str | None = None,
                     model_name: str | None = None) -> dict:
    """Give a record its own copy of its mesh(es) and textures so they can be edited without touching the original.

    source: editor ID or form ID of a record with a model (STAT, MISC, WEAP, ARMO...) or a texture set. Files are
    copied to Meshes\\<dest>\\ and Textures\\<dest>\\ next to the plugin and the texture paths inside the copied
    NIFs rewritten. mode: clone (new record named editor_id; default when editor_id is given), repoint (edit the
    record, or override a vanilla one) or files (copy only). model_name renames the first mesh. Run
    package_plugin afterwards so the loose files ship.
    """
    _auto_snapshot(plugin, "pre_duplicate_assets")
    return _asset_voice("assets", plugin, "duplicate_assets", source, dest, editor_id, mode, model_name)


@mcp.tool()
def create_voice_type(plugin: str, editor_id: str, female: bool = False, allow_default: bool = True) -> dict:
    """Add a voice type (VTYP) to a plugin, for NPCs with their own recorded voice. Then assign_voice_type."""
    return _asset_voice("voice_type", plugin, "create_voice_type", editor_id, female, allow_default)


@mcp.tool()
def assign_voice_type(plugin: str, npcs: list[str], voice_type: str) -> dict:
    """Set the voice type of NPCs defined in the plugin (editor IDs). voice_type is a VTYP editor ID, from
    create_voice_type or vanilla (its plugin must already be a master)."""
    return _asset_voice("assign_voice", plugin, "assign_voice_type", npcs, voice_type)


@mcp.tool()
def import_voice_audio(plugin: str, line: str, audio: str, voice_type: str | None = None, fuz: bool = False) -> dict:
    """Install an audio file as the voice of one dialogue line in the plugin (Sound/Voice/<plugin>/<voice type>/).

    line: the voice file stem or part of the line's text; it must match one line, otherwise the matches are listed.
    audio: path to a .wav/.fuz/.xwm or any format ffmpeg reads (converted to 44.1 kHz mono WAV). voice_type
    defaults to the speaker's. fuz builds the lip-synced .fuz (needs the Skyrim SE Tools folder next to Data).
    This does not synthesize speech: supply the recording.
    """
    return _asset_voice("voice_audio", plugin, "import_voice_audio", line, audio, voice_type, fuz)


@mcp.tool()
def copy_cell_navmesh(target_plugin: str, cell: str, source: str, plugins: list[str] | None = None) -> dict:
    """Copy the navmeshes of an interior cell (e.g. WhiterunBreezehome) into a cell already in target_plugin.

    For a cell made without navmesh (create_cell with copy_navmesh=false, or an older build), so NPCs there
    can path. Same geometry only: the navmesh is the source's, so use it in a cell cloned from the source.
    Door triangles are dropped; no navmesh index entry is written. Refuses a cell that already has a navmesh.
    A snapshot is taken first; reinstall afterwards.
    """
    from tools.cells.cell_create import add_navmesh as run
    try:
        _auto_snapshot(target_plugin, "pre_navmesh")
        res = run(npc_builder(_with_target(plugins, target_plugin)), target_plugin, cell, source)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def make_reference_persistent(reference: str, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Make a placed Skyrim.esm reference (hex ID from search_references) persistent in target_plugin.

    A quest alias can only fill, and show a compass marker for, a persistent reference; interior containers,
    doors and items are normally not. Writes a persistent override of the reference into its cell. A snapshot
    is taken first. add_plant_quest does this for its container automatically.
    """
    from tools.cells.persist import make_reference_persistent as run
    try:
        _auto_snapshot(target_plugin, "pre_persist")
        res = run(npc_builder(plugins), reference, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def snapshot_plugin(plugin: str, label: str | None = None) -> dict:
    """Save a timestamped copy of an output plugin so a quest build can be undone (records can't be deleted)."""
    from tools.records.maintenance import snapshot
    try:
        return {"snapshot": snapshot(_out_path(plugin), label).name}
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def list_snapshots(plugin: str) -> list[dict]:
    """List the saved snapshots of an output plugin, oldest first."""
    from tools.records.maintenance import list_snapshots as run
    try:
        return run(_out_path(plugin))
    except (ValueError, FileNotFoundError) as e:
        return [{"error": str(e)}]


@mcp.tool()
def seed_ids(plugin: str) -> dict:
    """Start stable-ID tracking for an output plugin: record every own record's ID in output/<Plugin>/ids.json.

    From then on IDs are never reused (new records always get IDs above the registry's high-water mark) and
    remove_records keeps registered records, disabling their references, so existing saves stay valid.
    Also reports drift (missing, renumbered, changed or unregistered records) against the registry.
    """
    from tools.core import idregistry
    try:
        path = _out_path(plugin)
        res = idregistry.sync(path)
        res['drift'] = idregistry.drift(path)
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def check_save_compat(plugin: str, baseline: str = "latest") -> dict:
    """Compare an output plugin with a released baseline and list what would break existing saves.

    Flags removed or retyped records, reused IDs, removed scripts or script properties, renamed editor IDs and
    master changes as breaking or risky. verdict is ok, risky, breaking or no_baseline.
    """
    from tools.project import compat
    try:
        return compat.check(_out_path(plugin), baseline)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def release_plugin(plugin: str, version: str, force: bool = False) -> dict:
    """Record the plugin's current state as a released baseline (output/<Plugin>/baselines/<version>.esp).

    Call it when the version players have goes out. Later check_save_compat and migrate_plugin compare against
    it. Refuses when the plugin breaks saves relative to the previous baseline unless force is true.
    """
    from tools.project import compat
    try:
        return compat.release(_out_path(plugin), version, force)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def plugin_status(plugin: str) -> dict:
    """Show a plugin project's migrations: applied, pending, edited-after-applied, baselines and ID drift."""
    from tools.project import runner
    try:
        return runner.status(_out_path(plugin))
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def migrate_plugin(plugin: str, dry_run: bool = False, limit: int | None = None, package: bool = True) -> dict:
    """Apply pending migrations from output/<Plugin>/migrations (NNNN_name.py, each with apply(ctx)) in order.

    ctx.tool('create_global', ...) calls any tool with the plugin name filled in; ctx.call(name, ...) does not.
    Each migration is snapshotted first and a failure restores it. Applied migrations are recorded in
    ledger.json with a hash, and editing one afterwards is an error. Afterwards the ID registry is synced, the
    plugin is checked against the latest baseline (check_save_compat) and, unless package is false, packaged.
    """
    from tools.project import runner
    try:
        path = _out_path(plugin)
        res = runner.run(path, sys.modules[__name__], dry_run=dry_run, limit=limit)
        if package and res.get('applied') and not res.get('failed'):
            res['package'] = package_plugin(plugin)
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def restore_snapshot(plugin: str, snapshot: str = "latest") -> dict:
    """Restore an output plugin from a snapshot (a file name, a label such as pre_plant_quest, or 'latest').

    The current plugin is snapshotted first as pre_restore, so a restore can be undone. Rebuild the quest
    afterwards, then package or install.
    """
    from tools.records.maintenance import restore
    try:
        res = restore(_out_path(plugin), snapshot)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def install_plugin(plugin: str | list[str], dry_run: bool = False, prune: bool = True) -> dict:
    """Copy an output plugin, its scripts, FaceGen files and a regenerated SEQ file into the Skyrim Data folder.

    Reports each file as new/changed/same. dry_run only reports. Use this instead of Vortex for fast
    testing; it avoids a stale Data copy or SEQ file (the usual reason a new quest does not load).
    Pass a list of plugins to install several at once; the result is keyed by plugin, and one failing
    plugin does not stop the others. prune (default true) deletes installed TIF/QF fragment scripts of this
    plugin that the build no longer produces. If Skyrim is running and has the plugin locked, the error says so.
    deploy_plugin does validate, package and install in one call.
    """
    from tools.records.maintenance import install

    def one(name):
        try:
            return install(_out_path(name), DATA_DIR, dry_run, prune)
        except (ValueError, FileNotFoundError) as e:
            return {"error": str(e)}

    return _for_each(plugin, one)


@mcp.tool()
def generate_seq(plugin: str | list[str], install: bool = False, remove: bool = False) -> dict:
    """Write, install or delete the SEQ file that lists a plugin's start-game-enabled quests.

    The engine reads Data/Seq/<plugin>.seq to start those quests on an existing save that predates the
    plugin; install_plugin and package_plugin already regenerate it. Use this on its own to rebuild it
    without reinstalling anything. Writes output/SEQ/<plugin>.seq (no file when the plugin has no
    start-game quests). install: also copy it into the Skyrim Data/Seq folder. remove: delete the SEQ from
    both the output and Data folders instead, for testing without one.
    """
    from tools.core.plugin_edit import write_seq

    def one(name):
        try:
            path = _out_path(name)
            data = DATA_DIR / 'Seq' / f"{path.stem}.seq"
            if remove:
                gone = [str(f) for f in (path.parent / 'SEQ' / f"{path.stem}.seq", data) if f.is_file()]
                for f in gone:
                    Path(f).unlink()
                return {"removed": gone}
            seq = write_seq(path)
            if seq is None:
                return {"seq": None, "note": "the plugin has no start-game-enabled quests of its own"}
            res = {"seq": str(seq), "quests": seq.stat().st_size // 4}
            if install:
                data.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(seq, data)
                res["installed"] = str(data)
            return res
        except (ValueError, FileNotFoundError) as e:
            return {"error": str(e)}

    return _for_each(plugin, one)


@mcp.tool()
def validate_plugin(plugin: str) -> dict:
    """Check an output plugin before testing: masters present, duplicate editor IDs, form IDs in range,
    own-record references, compiled .pex for every attached script, objective alias targets, a current
    SEQ file for start-game quests, and whether the Data folder copy matches the output copy. Also flags
    hazards with no MODL (never spawn), hazards with no script or spell, and script effects self-delivered
    inside aimed or touch spells.
    """
    from tools.records.maintenance import validate
    try:
        return validate(_out_path(plugin), DATA_DIR)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def quest_console_commands(plugin: str, quest: str) -> dict:
    """In-game console commands for checking and driving a quest from a plugin (sqv, getstage, setstage...)."""
    from tools.records.maintenance import quest_console_commands as run
    try:
        return run(_out_path(plugin), quest)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


def _guarded(fn, snapshot_label=None, plugin=None):
    """Run an edit on an output plugin (snapshotting first) and turn expected errors into {'error': ...}."""
    try:
        if snapshot_label:
            _auto_snapshot(plugin, snapshot_label)
        return fn()
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}
    except Exception as e:  # compile failures and similar
        return {"error": f"{type(e).__name__}: {e}"}


@mcp.tool()
def list_texts(plugin: str, query: str | None = None, limit: int = 50, record: str | None = None,
               type: str | None = None, sig: str | None = None, quest: str | None = None,
               offset: int = 0) -> list[dict] | dict:
    """List the inline text (book text, dialogue lines, prompts, journal entries, names) of an output
    plugin's own records. Use the record and sig/index with edit_text, or topic with edit_texts.

    query: substring of the text or editor ID. record: a single record (editor ID or hex ID). type: record
    type such as INFO, DIAL, QUST. sig: subrecord such as NAM1 (lines) or FULL (names/prompts). quest: only the
    dialogue of that quest; each response row also carries its topic and the player prompt. offset/limit page
    through long results; a final row {truncated, total, next_offset} says there is more.
    """
    from tools.records.edit_tools import list_texts as run
    return _guarded(lambda: run(_out_path(plugin), query, limit, record, type, sig, quest, offset))


@mcp.tool()
def edit_text(plugin: str, record: str, sig: str, text: str | None = None, find: str | None = None,
              replace: str | None = None, index: int = 0, verbose: bool = False) -> dict:
    """Change one text subrecord of an output plugin's own record in place (no rebuild needed).

    record: editor ID or hex object ID (dialogue responses have no editor ID; see list_texts). sig: FULL
    (name/prompt), DESC (book text), NAM1 (dialogue line), CNAM (journal entry), NNAM (objective)... index
    picks among several of that sig (e.g. the 2nd line of a response). Give text to replace all of it, or
    find+replace to patch a substring. Returns character/word counts; verbose=True also returns the full
    before/after text. A snapshot is taken first; reinstall afterwards. For several edits use edit_texts.
    """
    from tools.records.edit_tools import edit_text as run
    return _guarded(lambda: run(_out_path(plugin), record, sig, text, find, replace, index, verbose),
                    "pre_edit_text", plugin)


@mcp.tool()
def edit_texts(plugin: str, items: list[dict], verbose: bool = False) -> list[dict] | dict:
    """Apply many text edits to one plugin with a single snapshot, load and save.

    items: list of {record | topic [+ response] | match, sig, text | find + replace, index?}. record is an
    editor ID or hex ID. topic is a dialogue topic (editor ID or hex ID): sig FULL edits its prompt, sig NAM1
    the response at position `response` (default 0), so no INFO form ID is needed. match is an exact existing
    text: the edit applies to every record holding that same line (a line repeated across topics).
    Everything is validated first: if any item fails, nothing is written and the error names the item. Prefer
    this over several edit_text calls when rewriting a set of books or lines.
    """
    from tools.records.edit_tools import edit_texts as run
    return _guarded(lambda: run(_out_path(plugin), items, verbose), "pre_edit_texts", plugin)


@mcp.tool()
def audit_dialogue_length(plugin: str, max_prompt_sentences: int = 1, max_reply_sentences: int = 3,
                          quest: str | None = None) -> dict:
    """Find dialogue that breaks the length rule: player prompts longer than max_prompt_sentences (default 1)
    and NPC replies (all lines of one response) longer than max_reply_sentences (default 3). Each issue gives
    the topic, form ID, sentence count and text; fix them with edit_texts. quest limits it to one quest's
    dialogue. Tags such as (Persuade) and ellipses ("About that salmon...") do not count as sentences."""
    from tools.records.edit_tools import audit_dialogue_length as run
    return _guarded(lambda: run(_out_path(plugin), max_prompt_sentences, max_reply_sentences, quest))


@mcp.tool()
def list_book_models(plugins: list[str] | None = None) -> list[dict] | dict:
    """Vanilla book models you can give a custom book, by kind (note, journal, book): model path, the
    inventory-art STAT (INAM), bounds, typical value/weight and how long vanilla texts using it are
    (median and p10-p90 word counts) with example books. Use with edit_book and the skyrim-book-writing skill."""
    from tools.books.books import model_table
    return _guarded(lambda: model_table(get_model(plugins)))


@mcp.tool()
def read_book(identifier: str, plugin: str | None = None, plugins: list[str] | None = None) -> dict:
    """Read a book's text (vanilla localized text included) with its model, kind and word count, to study
    how vanilla books are written and formatted. identifier: editor ID, name or form ID. With `plugin`,
    reads the record from that plugin file in the output or Data folder."""
    from tools.books.books import book_text, kind_of_model, word_count
    from tools.npcs.npc_builder import Resolver

    def run():
        m = get_model(_with_target(plugins, plugin) if plugin else plugins)
        if plugin:
            from tools.core.plugin_edit import RecordEditor
            ed = RecordEditor(m, Resolver(m), OUTPUT_DIR, DATA_DIR)
            from tools.core.plugin_edit import Target
            t = Target(m, ed.names, ed.path(plugin, must_exist=True))
            rec = t.find_own(identifier, ['BOOK'])
            if rec is None:
                raise ValueError(f"{identifier!r} not found in {plugin}")
        else:
            _, rec = Resolver(m).lookup(identifier, ['BOOK'])
        modl = rec.get_subrecord('MODL')
        path = modl.get_string() if modl is not None else None
        text = book_text(rec.plugin, rec) or ''
        return {'editor_id': rec.editor_id, 'name': rec.full_name, 'model': path, 'kind': kind_of_model(path),
                'words': word_count(text), 'text': text}
    return _guarded(run)


@mcp.tool()
def edit_book(plugin: str, record: str, kind: str | None = None, variant: str | None = None,
              text: str | None = None, title: str | None = None, author: str | None = None,
              value: int | None = None, weight: float | None = None, reformat: bool = False,
              plugins: list[str] | None = None) -> dict:
    """Make a BOOK in an output plugin look and read like a vanilla book of a given kind in one call.

    kind: note (letters, scraps), journal (diaries, ledgers) or book (printed). variant: a specific model, e.g.
    Note03, Journal02, BasicBook05a (see list_book_models); defaults to a good one per kind. Sets the model,
    texture hashes, bounds, inventory art and value/weight copied from a vanilla book of that model.
    text: optional new body (plain paragraphs separated by blank lines); it is wrapped in vanilla markup:
    notes/journals in the handwriting font, printed books with [pagebreak], a centred title page (title, author)
    and an illuminated first letter. Pass a complete marked-up text through edit_text instead to skip this.
    reformat=True re-wraps the book's existing text instead (printed books: first line = title, optional
    'by Author' line, then the body), e.g. to convert plain `<p>` books to vanilla layout.
    """
    from tools.books.books import KINDS, VARIANTS, format_book, kind_of_model, book_edits, variant_model, split_book

    def run():
        k, v = kind, variant
        if v is None and k is None:
            raise ValueError("give kind or variant")
        if v is None:
            if k not in KINDS:
                raise ValueError(f"kind must be one of {', '.join(KINDS)}")
            v = KINDS[k]['default']
        k = kind_of_model(variant_model(v))
        edits = book_edits(get_model(plugins), v, value, weight)
        res = _editor(_with_target(plugins, plugin)).edit_record(record, plugin, edits, None, None, None, 'BOOK')
        out = {'record': res['editor_id'], 'kind': k, 'variant': v, 'model': variant_model(v), 'changes': res['changes']}
        new_text = None
        if text is not None:
            new_text = format_book(text, k, title, author)
        elif reformat:
            from tools.records.edit_tools import list_texts
            cur = next(t['text'] for t in list_texts(_out_path(plugin), record, 100000)
                       if t['record'] == res['editor_id'] and t['sig'] == 'DESC')
            if k == 'book':
                t0, a0, body = split_book(cur)
                new_text = format_book(body, k, title or t0, author or a0)
            else:
                new_text = format_book(re.sub(r'<[^>]+>', '', cur.replace('\r\n', '\n')).strip(), k)
        if new_text is not None:
            from tools.records.edit_tools import edit_text as run_text
            out['text'] = run_text(_out_path(plugin), record, 'DESC', new_text)
        _invalidate()
        return out
    return _guarded(run, "pre_edit_book", plugin)


@mcp.tool()
def lore_search(query: str, limit: int = 8, source: str | None = None, mode: str = "auto") -> list[dict] | dict:
    """Search the local Elder Scrolls lore database for facts about people, places, factions, history and
    in-game books. Returns snippets with page title, section, url and license; cite them and write original
    text rather than copying. source: 'uesp' or 'game'. mode: 'auto' (hybrid keyword+semantic when vectors
    were built, else keyword), 'keyword' (best for exact names), 'semantic' (best for concepts and
    paraphrase) or 'hybrid'. If no database exists the error says how the user can build one
    (`python -m tools.lore build ...`)."""
    from tools.lore import db, vectors
    return _guarded(lambda: vectors.search(db.connect(), query, max(1, min(limit, 50)), source, mode))


@mcp.tool()
def lore_get(title: str, section: str | None = None, source: str | None = None) -> list[dict] | dict:
    """Full text of one lore page (or one section) from the local lore database, following redirects.
    title: a page title as returned by lore_search, e.g. 'Lore:Dwemer'."""
    from tools.lore import db

    def run():
        rows = db.get_page(db.connect(), title, section, source)
        return rows if rows else {"error": f"no lore page {title!r}; try lore_search"}
    return _guarded(run)


@mcp.tool()
def lore_status() -> dict:
    """Show which lore sources are indexed (license, attribution, build date, size) in the local database."""
    from tools.lore import db
    return _guarded(lambda: db.status(db.connect()))


@mcp.tool()
def build_lore_db(source: str, file: str | None = None, namespaces: list[str] | None = None,
                  plugins: list[str] | None = None) -> dict:
    """Build or refresh one source of the local lore database (replaces that source's rows).
    source 'game-books': index book text from the loaded plugins (defaults to Skyrim.esm).
    source 'uesp-dump': import a UESP MediaWiki XML export (.xml/.gz/.bz2) the user downloaded, given as
    file; namespaces defaults to Lore and Skyrim. The UESP API crawl is only available from the command
    line (`python -m tools.lore build uesp-crawl`) because it is slow.
    source 'vectors': embed chunks for semantic search (needs `pip install fastembed`; downloads a small
    model on first use; can take minutes for the full wiki, so prefer the command line for that)."""
    from tools.lore import db, uesp, vectors

    def run():
        con = db.connect(create=True)
        if source == 'game-books':
            from tools.lore.game import index_books
            n = index_books(con, get_model(plugins))
        elif source == 'uesp-dump':
            if not file:
                raise ValueError("uesp-dump needs file")
            n = uesp.import_dump(con, file, namespaces or uesp.DEFAULT_NAMESPACES)
        elif source == 'vectors':
            n = vectors.build(con)
        else:
            raise ValueError("source must be 'game-books', 'uesp-dump' or 'vectors'")
        return {"source": source, "chunks": n, **db.status(con)}
    return _guarded(run)


@mcp.tool()
def api_search(query: str, limit: int = 8, source: str | None = None, mode: str = "auto") -> list[dict] | dict:
    """Search the local Papyrus API database (separate from lore) for script functions, events, properties,
    actor values and Creation Kit wiki notes. Use it BEFORE writing Papyrus to confirm a hook or function
    really exists. Prefer api_get for an exact script or member name; use this for intent ('detect a sale',
    'restore health over time'). source: 'psc' (signatures), 'actor-values' or 'ckwiki'. mode as in
    lore_search. Members marked [SKSE] need the Script Extender (see detect_skse). If no database exists
    the error says how to build one (`python -m tools.papyrus_api build ...`)."""
    from tools.papyrus_api import api
    return _guarded(lambda: api.search(api.connect(), query, max(1, min(limit, 50)), source, mode))


@mcp.tool()
def api_get(script: str, member: str | None = None) -> dict:
    """Exact Papyrus API lookup from the local API database. api_get('Actor') returns the script header,
    its extends chain and its own functions/events/properties with signatures. api_get('Actor', 'OnHit')
    finds that member on the script or the nearest parent that declares it (e.g. 'DamageActorValue' on Actor,
    'RegisterForSingleUpdate' on Form) with its exact signature. An empty result means the member does
    not exist, except non-native events such as OnInit, which are not indexed (check those with
    check_script). skse=true means it needs SKSE."""
    from tools.papyrus_api import api

    def run():
        con = api.connect()
        out = api.get_script(con, script, member)
        if out is None:
            return {"error": f"no script {script!r}", "similar": api.suggest(con, script)}
        if member and not out['members']:
            out["similar"] = api.suggest(con, member)
        return out
    return _guarded(run)


@mcp.tool()
def api_status() -> dict:
    """Show which Papyrus API sources are indexed (scripts, actor values, CK wiki) with license and size."""
    from tools.papyrus_api import api
    return _guarded(lambda: api.status(api.connect()))


@mcp.tool()
def build_api_db(source: str, file: str | None = None, plugins: list[str] | None = None) -> dict:
    """Build or refresh one source of the local Papyrus API database (replaces that source's rows).
    source 'scripts': index the .psc sources (CK sources extracted for the compiler, plus SKSE sources when
    found); rerun after installing SKSE or changing its version. source 'actor-values': index ActorValueInfo
    records of the loaded plugins (defaults to Skyrim.esm). source 'ckwiki-dump': import a Creation Kit wiki
    XML export given as file. source 'vectors': embed chunks for semantic search (needs fastembed)."""
    from tools.papyrus_api import api
    from tools.papyrus_api.cli import default_script_dirs
    from tools.knowledge import vectors

    def run():
        con = api.connect(create=True)
        if source == 'scripts':
            n = api.index_scripts(con, default_script_dirs())
        elif source == 'actor-values':
            n = api.index_actor_values(con, get_model(plugins))
        elif source == 'ckwiki-dump':
            if not file:
                raise ValueError("ckwiki-dump needs file")
            n = api.import_ckwiki_dump(con, file)
        elif source == 'vectors':
            n = vectors.build(con)
        else:
            raise ValueError("source must be 'scripts', 'actor-values', 'ckwiki-dump' or 'vectors'")
        return {"source": source, "chunks": n, **api.status(con)}
    return _guarded(run)


@mcp.tool()
def lint_text(plugin: str | None = None, text: str | None = None) -> list[dict] | dict:
    """Check text for lore problems (real-world weekdays/months, 'oh my god', 'okay', miles, dollars...)
    and suggest Tamrielic replacements. Pass plugin to lint all its text, or text for a single string."""
    from tools.books.lore import lint_plugin, lint_text as run
    if (plugin is None) == (text is None):
        return {"error": "give plugin or text"}
    return _guarded(lambda: lint_plugin(_out_path(plugin)) if plugin else run(text))


@mcp.tool()
def list_conditions(plugin: str, record: str) -> list[dict] | dict:
    """Show a record's CTDA conditions (operator, value, function, params), e.g. a dialogue response's
    quest-stage checks. record: editor ID or hex object ID."""
    from tools.records.edit_tools import list_conditions as run
    return _guarded(lambda: run(_out_path(plugin), record))


@mcp.tool()
def edit_condition(plugin: str, record: str, index: int, operator: str | None = None,
                   value: float | None = None) -> dict:
    """Change one condition's operator (==, !=, >, >=, <, <=) and/or value in place, e.g. make a topic show
    from stage 20 instead of 10. Use list_conditions for the index. A snapshot is taken first."""
    from tools.records.edit_tools import edit_condition as run
    return _guarded(lambda: run(_out_path(plugin), record, index, operator, value), "pre_edit_condition", plugin)


@mcp.tool()
def edit_script(plugin: str, script: str, source: str | None = None, find: str | None = None,
                replace: str | None = None) -> dict:
    """Read, replace or patch the Papyrus source of any script in an output plugin, then recompile its .pex.

    Works for every script with a .psc in the plugin's Scripts/Source, including enchantment effect scripts
    (e.g. GemCuttersGuild_NotePrice), not only generated fragments. With only script: returns the current
    source. With source: replaces it. With find+replace: patches it in place, so a one-line change needs no
    resend of the whole script. The old source is restored if compilation fails. The MGEF keeps its script
    attachment, so no record edit is needed. Reinstall afterwards (install_plugin).
    """
    from tools.records.edit_tools import edit_script as run
    return _guarded(lambda: run(_out_path(plugin), script, source, find, replace))


@mcp.tool()
def diff_plugin(plugin: str, against: str = "latest") -> dict:
    """Compare an output plugin with a snapshot (file name, label or 'latest'): records added, removed and
    changed, with before/after for changed subrecords (text shown readably)."""
    from tools.records.edit_tools import diff_plugins
    from tools.records.maintenance import list_snapshots as snaps, snapshot_dir

    def run():
        path = _out_path(plugin)
        found = snaps(path)
        if not found:
            raise ValueError(f"no snapshots for {path.name}")
        pick = found[-1] if against == "latest" else next(
            (s for s in reversed(found) if s["name"] == against or s["name"].endswith(f".{against}{path.suffix}")), None)
        if pick is None:
            raise ValueError(f"no snapshot matches {against!r}")
        return {"against": pick["name"], **diff_plugins(path, snapshot_dir(path) / pick["name"])}
    return _guarded(run)


@mcp.tool()
def audit_plugin(plugin: str) -> dict:
    """Design audit for fragile quests: objectives with no alias target (no marker), script properties
    pointing at non-persistent references (can be None at runtime), and unguarded script comparisons."""
    from tools.records.maintenance import audit_plugin as run
    res = _guarded(lambda: run(_out_path(plugin), DATA_DIR))
    if isinstance(res, dict) and "issues" in res:
        voice = audit_voice(plugin)
        res["issues"] += voice.get("issues", [])
        res["ok"] = not res["issues"]
    return res


@mcp.tool()
def audit_voice(plugin: str) -> dict:
    """Voice coverage for each NPC a plugin defines: voice type, lines, recorded audio, and combat lines.

    Per NPC: voice_type, custom_voice_type, lines (direct and scene), recorded (lines with audio under
    Sound/Voice/<plugin>/), combat_lines and a category count. Issues are raised for an NPC with recorded lines or a
    custom voice type but no combat lines (vanilla combat barks are gated by voice type, so it fights silently or
    in the wrong voice; fix with edit_npc combat_lines: true), and for recordings in a voice folder that is not the
    NPC's voice type (never played). audit_plugin includes these issues. See skyrim-dialogue-context.
    """
    from tools.dialogue.voice_audit import audit_voice as run
    try:
        path = _out_path(plugin)
        m = get_model([*DEFAULT_PLUGINS, path])
        return run(m, npc_tools([*DEFAULT_PLUGINS, path]), path, DATA_DIR)
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def get_npc_face(identifier: str, target_plugin: str | None = None, plugins: list[str] | None = None) -> dict:
    """Read an NPC's face: 18 named sliders (-1..1), nose/eye/lip presets, weight, race and head parts.

    Each slider's meaning is returned (e.g. jaw_height: jaw lower (longer face) / higher). With
    target_plugin, reads that plugin's copy of the NPC if it has one.
    """
    try:
        return npc_builder(plugins).get_face(identifier, target_plugin)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def edit_npc_face(identifier: str, changes: dict, target_plugin: str, plugins: list[str] | None = None) -> dict:
    """Change an NPC's face, e.g. {"nose_length": -0.6, "jaw_height": 0.5} for a small nose and longer face.

    changes: absolute values by name (see get_npc_face for the slider names and meanings; sliders
    -1..1, nose_type/eye_type/lip_type preset numbers, weight 0-100). Updates the NPC record in
    target_plugin and regenerates the baked FaceGen mesh next to it (if present; .bak saved). Hair
    and hairline are untouched. Human and elf races only. Run package_plugin afterwards.

    An NPC that takes its looks from a Traits template cannot be edited (no own face, and its beard cannot be
    replaced). Add "detach_template": "<donor NPC editor ID>" to changes to drop the template and start from the
    donor's face, hair, tints and FaceGen files (same race and sex; pick one with the base look you want, e.g.
    no beard), then apply the other changes, e.g. {"detach_template": "SomeBeardlessSoldier", "beard": "HumanBeard13"}.
    """
    try:
        res = npc_builder(plugins).edit_face(identifier, changes, target_plugin)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def paint_npc_face(identifier: str, target_plugin: str, mask: str, color: str, opacity: float = 1.0,
                   plugins: list[str] | None = None) -> dict:
    """Add face paint/warpaint to an NPC by blending a colour through a vanilla tint mask into its FaceTint texture.

    mask: a name from Textures\\Actors\\Character\\Character Assets\\TintMasks, e.g.
    MaleHeadNordWarpaint_01 (also Breton/DarkElf/WoodElf variants, Female...). color: #rrggbb or a
    name (blood red, black, white, blue...). opacity 0-1. Always repaints from the original texture
    (kept as .orig.bak), so repeat calls replace the previous paint. Run package_plugin afterwards.
    """
    try:
        return npc_builder(plugins).paint_face(identifier, target_plugin, mask, color, opacity)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


def _editor(plugins):
    from tools.npcs.npc_builder import Resolver
    from tools.core.plugin_edit import RecordEditor
    m = get_model(plugins)
    return RecordEditor(m, Resolver(m), OUTPUT_DIR, DATA_DIR)


def _invalidate():
    with _lock:
        _models.clear()


def _read_path(plugin):
    """Path of a plugin to read (output folder, then Data folder), official plugins included."""
    path = Path(_plugin_path(plugin))
    if not path.is_file():
        raise FileNotFoundError(f"{plugin} not found in the output or Data folder")
    return path


@mcp.tool()
def diff_records(plugin_a: str, record_a: str, plugin_b: str, record_b: str) -> dict:
    """Compare two records field by field, e.g. a custom magic effect against the vanilla one it imitates.

    Plugins are file names (output folder, then Data folder). Records are editor IDs or hex object IDs.
    Reports subrecords on only one side, flag differences and, for same-size data blobs, the differing
    4-byte words (MGEF DATA words are named, e.g. 'flags', 'base cost', 'archetype'); conditions are decoded
    with function names. Use it first when a custom item behaves unlike a vanilla one.
    """
    from tools.records.record_tools import diff_records as run
    return _guarded(lambda: run(_read_path(plugin_a), record_a, _read_path(plugin_b), record_b))


@mcp.tool()
def copy_subrecords(target_plugin: str, record: str, source_record: str, sigs: list[str] | None = None,
                    skip: list[str] | None = None, keep: list[str] | None = None,
                    source_plugin: str = "Skyrim.esm") -> dict:
    """Replace subrecords of one of your records with those of a vanilla record of the same type.

    Use it to make a custom record behave like a vanilla one (e.g. give a script MGEF the data, keywords,
    sounds and conditions of EnchParalysisFFContact). sigs: only these signatures (default: all except EDID
    and keep). keep: signatures of your record to leave alone (default EDID, VMAD, FULL). skip: never copy
    these. source_plugin must be the target's first master (Skyrim.esm). A snapshot is taken first.
    """
    from tools.records.record_tools import copy_subrecords as run
    return _guarded(lambda: run(_out_path(target_plugin), record, _read_path(source_plugin), source_record,
                                sigs, skip or (), keep or ("EDID", "VMAD", "FULL")),
                    "pre_copy_subrecords", target_plugin)


@mcp.tool()
def drop_conditions(plugin: str, record: str, indexes: list[int]) -> dict:
    """Remove conditions (CTDA) from your record by index (see list_conditions), e.g. the 25% random-chance
    condition vanilla paralysis carries. Returns the conditions removed. A snapshot is taken first."""
    from tools.records.record_tools import drop_conditions as run
    return _guarded(lambda: run(_out_path(plugin), record, indexes), "pre_drop_conditions", plugin)


@mcp.tool()
def remove_records(plugin: str, records: list[str]) -> dict:
    """Delete your own records (editor IDs or hex IDs) and every placed reference to them, e.g. diagnostic
    test items. Reports other records that still point at them. A snapshot is taken first."""
    from tools.records.record_tools import remove_records as run
    return _guarded(lambda: run(_out_path(plugin), records), "pre_remove_records", plugin)


@mcp.tool()
def remove_chat(plugin: str, scene: str) -> dict:
    """Remove a chat or staged fight as one unit: the SCEN (scene editor ID), its line topics, the trigger topic that
    starts it with its branch, and the compiled fragment scripts (output and installed). Pass a trigger topic's editor
    ID instead to remove just that topic (a fight with no after-fight scene). A snapshot is taken first."""
    from tools.quests.chat_builder import remove_chat as run
    return _guarded(lambda: run(_out_path(plugin), scene, DATA_DIR), "pre_remove_chat", plugin)


@mcp.tool()
def reload_tools() -> dict:
    """Developer aid: reload the tools.* Python modules in this running server so edits to them take effect without a
    restart. Changes to server.py itself (tool names, signatures, docstrings) still need a restart."""
    import importlib, sys
    names = [n for n in list(sys.modules) if n == 'tools' or n.startswith('tools.')]
    failed = {}
    for n in names:
        try:
            importlib.reload(sys.modules[n])
        except Exception as e:  # noqa: BLE001
            failed[n] = str(e)
    _invalidate()
    return {'reloaded': len(names) - len(failed), 'failed': failed}


@mcp.tool()
def list_records(plugin: str, query: str | None = None, signature: str | None = None, min_id: int | None = None,
                 max_id: int | None = None, limit: int = 100) -> dict:
    """List the records a plugin in the output folder defines itself: form ID, type, editor ID and name.

    query matches editor ID or name (substring); signature limits the type (SPEL, BOOK...); min_id/max_id
    bound the object ID (decimal, e.g. 2857 for 0xB29). Also returns a count per type. Use it to see what a
    plugin holds before splitting it (see skyrim-plugin-refactoring).
    """
    from tools.records.migrate import list_records as run
    return _guarded(lambda: run(_out_path(plugin), query, signature, min_id, max_id, limit))


@mcp.tool()
def find_dependents(plugin: str, records: list[str] | None = None, query: str | None = None,
                    include_dependencies: bool = False) -> dict:
    """Find everything tied to a group of your own records: what points at them and what they point at.

    Pick the group with records (editor IDs or hex IDs) and/or query (editor-ID substring, e.g. "Midas").
    Returns referenced_by (other records holding their form IDs), placed (references in cells), refers_to
    (own records the group needs that are outside it) and scripts (.psc lines that look them up by object
    ID, e.g. GetFormFromFile). include_dependencies grows the group to everything it needs. Run it before
    move_records or remove_records.
    """
    from tools.records.migrate import find_dependents as run
    return _guarded(lambda: run(_out_path(plugin), records, query, include_dependencies))


@mcp.tool()
def rename_script(plugin: str, old: str, new: str) -> dict:
    """Rename a Papyrus script used by an output plugin: every VMAD that attaches it, the compiled .pex and
    the .psc in Scripts/Source (the old files are removed). A snapshot is taken first; reinstall afterwards.
    Fragment scripts (QF_/TIF_/PF_/SF_) cannot be renamed. Needs the Creation Kit compiler."""
    from tools.records.migrate import rename_script as run
    return _guarded(lambda: run(_out_path(plugin), old, new), "pre_rename_script", plugin)


@mcp.tool()
def move_records(source_plugin: str, target_plugin: str, records: list[str] | None = None,
                 query: str | None = None, rename_prefix: dict | None = None,
                 script_renames: dict | None = None, remove_from_source: bool = True,
                 allow_dangling: bool = False, remap_ids: bool = False) -> dict:
    """Move own records (spells, items, effects...) from one output plugin to another, e.g. to split a mod.

    Pick them with records and/or query (editor-ID substring). Form IDs are kept, unless one is already used
    in the target and remap_ids is true: that record then gets a free ID and references among the moved records
    are rewritten (the result lists remapped_ids; update scripts that look records up by number). target_plugin is created if
    missing; both plugins must have the same master list. rename_prefix {"from": "GCG_", "to": "MT_"} changes
    editor IDs; script_renames {"OldScript": "NewScript"} renames attached scripts and recompiles them for
    the target (plugin file names inside the source are swapped too). remove_from_source deletes the originals
    and every placed reference to them; place the items again with place_item(s) in the target. Placed
    references, cells and dialogue cannot be moved. Fails if a moved record needs one that stays behind
    (see find_dependents) unless allow_dangling. Snapshots of both plugins are taken first.
    """
    from tools.core.plugin_edit import resolve_target_path
    from tools.records.migrate import move_records as run
    try:
        src = _out_path(source_plugin)
        dst = resolve_target_path(target_plugin, OUTPUT_DIR, DATA_DIR)
        _auto_snapshot(target_plugin, "pre_move_records")
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}
    return _guarded(lambda: run(src, dst, records, query, rename_prefix, script_renames, remove_from_source,
                                allow_dangling, remap_ids), "pre_move_records", source_plugin)


@mcp.tool()
def get_record(identifier: str, plugin: str | None = None, signature: str | None = None, full: bool = False,
               plugins: list[str] | None = None) -> dict:
    """Show a record's raw subrecords (hex plus light decoding) to plan an edit_record call.

    identifier: editor ID, name, form ID or 'plugin.esp:hexid'. With `plugin` set, reads the record
    from that plugin file (output folder or Data folder) instead of the loaded winner. full returns the
    whole hex of long subrecords instead of the first 96 bytes. Magic effects, spells, scrolls, enchantments,
    books, weapon charge (EAMT) and placed-charge (XCHG) also get a `fields` dict with named values
    (cast_type, delivery, cost...), which edit_record accepts as {field, value}.
    """
    try:
        return _editor(plugins).get_record(identifier, plugin, signature, full)
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def edit_record(identifier: str, target_plugin: str, edits: list[dict] | None = None,
                remove: list | None = None, editor_id: str | None = None,
                record_flags: int | None = None, signature: str | None = None,
                plugins: list[str] | None = None) -> dict:
    """Spot-edit one record in a plugin. Works as a patch or an in-place edit.

    target_plugin: file name (output folder, then Data folder) or absolute path; created if missing.
    If the record already exists in the target (own record or override) it is edited in place;
    otherwise an override of the loaded record is added to the target (a patch plugin).
    Official masters cannot be targeted. The existing file is backed up to .bak on save.

    edits: list of {sig, <value>, index?, offset?, append?} where <value> is exactly one of
      string, uint8, int8, uint16, int16, uint32, int32, float, hex, or form (an identifier resolved to a
      form ID; optional form_type limits the record signature). offset patches bytes inside the
      subrecord (e.g. ACBS level at offset 8 as uint16); append adds another subrecord of that sig.
    remove: list of 'SIG' or {sig, index}. Use get_record first to see the subrecords. At least one of edits,
    remove, editor_id or record_flags is required (an empty call is an error). For a text subrecord such as an
    effect's description (DNAM) or a name (FULL), edit_text is simpler: edit_text(plugin, record, "DNAM", text).
    Named fields: {field, value} edits a decoded field of MGEF (cast_type, delivery, base_cost, flags...),
      SPEL/SCRL (cost, cast_type, delivery, charge_time...), ENCH (cost, amount, cast_type, delivery),
      BOOK (value, weight), WEAP (charge) or REFR (charge); value is a number or a name such as
      'concentration' or 'touch'. get_record lists them under `fields`.
    """
    try:
        res = _editor(_with_target(plugins, target_plugin)).edit_record(identifier, target_plugin, edits, remove,
                                                                        editor_id, record_flags, signature)
        _invalidate()
        return res
    except (ValueError, FileNotFoundError) as e:
        return {"error": str(e)}


@mcp.tool()
def package_plugin(plugin: str | list[str], zip_path: str | None = None) -> dict:
    """Zip a plugin from the output folder with its loose FaceGen files, ready to install in Vortex.

    In Vortex use "Install From File" (or drag the zip in), then enable the mod and the plugin.
    Re-run after each edit and reinstall/replace the mod. Pass a list of plugins to package several at
    once (one zip each in output/packages; the result is keyed by plugin, and one failing plugin does not
    stop the others); zip_path applies to a single plugin only.
    """
    from tools.core.plugin_edit import package_plugin as pack, resolve_target_path
    if isinstance(plugin, list) and zip_path:
        return {"error": "zip_path can only be used with a single plugin"}

    def one(name):
        try:
            return pack(resolve_target_path(name, OUTPUT_DIR, DATA_DIR, must_exist=True), zip_path)
        except (ValueError, FileNotFoundError) as e:
            return {"error": str(e)}

    return _for_each(plugin, one)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

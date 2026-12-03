# skyrim-mcp-tools

[![M8ven Verified](https://m8ven.ai/badge/mcp/zsliwoski-skyrim-mcp-tools-8yg2yn?variant=verified&v=e8dfc5b06132f3d2821a3d5cc4d4cb49)](https://m8ven.ai/mcp/zsliwoski-skyrim-mcp-tools-8yg2yn?s=readme)

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant read, author and maintain
**Skyrim Special Edition** plugins (`.esp`). It can inspect vanilla and modded data (NPCs, quests,
dialogue, Papyrus scripts, cells) and build new content: NPCs, quests, dialogue, books, items, cells
and face data.

Built on `esplib` for plugin parsing and the Python `mcp` SDK (`MCPServer`).

## Requirements

- Python 3.13
- Skyrim Special Edition (the `Data` folder is read for masters and scripts)
- Python packages from [requirements.txt](requirements.txt): `mcp`, `Pillow` and `numpy` (face painting), `pytest` (tests)
- Optional: [requirements-lore.txt](requirements-lore.txt) (`fastembed`) for semantic lore search
- `esplib`, bundled in [esplib/](esplib) (modified copy; it requires `lz4`). `requirements.txt` installs it, or install it alone with:

```powershell
pip install -e ./esplib
```

## Running

```powershell
python server.py
```

Register it in your MCP client as a stdio server running `python server.py` from this folder.

### Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `SKYRIM_DATA_DIR` | `C:\Program Files (x86)\Steam\steamapps\common\Skyrim Special Edition\Data` | Skyrim `Data` folder |
| `SKYRIM_PLUGINS` | `Skyrim.esm` | Default plugin load list (`;`-separated on Windows) |
| `SKYRIM_OUTPUT_DIR` | `.\output` | Where authored plugins, scripts, snapshots and packages are written |
| `SKYRIM_CK_DIR` | `C:\Program Files (x86)\Steam\steamapps\common\Skyrim` | Creation Kit install folder (Papyrus compiler and `Data\Scripts.rar`) |
| `SKYRIM_PAPYRUS_SOURCES` | `.\papyrus_src` | Cache of vanilla Papyrus sources used when compiling |
| `SKYRIM_SKSE_SOURCES` | (none) | Extra folders of SKSE `.psc` sources (`Data\Scripts\Source` is checked automatically) |
| `SKYRIM_TOOLS_DIR` | `Tools` next to `Data` | Skyrim SE `Tools` folder (voice editor `.fuz` conversion) |
| `SKYRIM_LORE_DB` | `.\lore_db\lore.db` | Local lore database (see [Lore database](#lore-database-optional-built-locally)) |
| `SKYRIM_API_DB` | `.\api_db\api.db` | Local Papyrus API database (see [Papyrus API database](#papyrus-api-database-optional-built-locally-separate-from-lore)) |

Plugin names resolve to the output folder first, then the Data folder. Absolute paths also work.
Tools that modify plugins are serialized with a lock, so batched calls are safe.

### Papyrus sources and compiler

Tools that compile scripts (quest stage scripts, dialogue fragments) need the Creation Kit installed.
The vanilla `.psc` sources in `papyrus_src/` are not part of this repo (they are Bethesda's content and
are git-ignored). On first compile they are extracted automatically from the CK's `Data\Scripts.rar`
using `tar`, so no manual setup is needed beyond installing the Creation Kit and setting
`SKYRIM_CK_DIR` if it is not in the default location. To prepare them ahead of time, run:

```powershell
python -c "from authoring.papyrus_build import ensure_sources; print(ensure_sources())"
```

If SKSE is installed, its `.psc` sources in `Data\Scripts\Source` (or the folders listed in
`SKYRIM_SKSE_SOURCES`) are put ahead of the vanilla ones when compiling, so scripts can call SKSE functions such
as `RegisterForMenu` or `RegisterForAnimationEvent`. Vanilla Papyrus is preferred, but an approved behaviour is
never swapped for a vanilla approximation without asking the user first; use `detect_skse` and `api_get` to check
what a plan needs, and see the `skyrim-skse-scripting` skill.

## Supported features

### Reading and search
- `search_npcs`, `get_npc`, `get_npc_dialogue` – find NPCs and inspect their data and dialogue
- `search_quests`, `get_quest`, `get_quest_structure` – quest stages, objectives, aliases, scenes, topics
- `get_script` – decompile `.pex` scripts to pseudo-source
- `api_get`, `api_search`, `api_status` – look up Papyrus functions and events (see the API database section)
- `detect_skse` – report whether SKSE is installed, whether the compiler can see its sources, and which output scripts use it
- `create_impact_reaction` – per-surface impact hazards, impact set and optional projectile clone; `add_script_trace` – add/remove a Debug.Trace per script event.
- `create_projectile` – clone a vanilla projectile and explosion (model, speed, gravity, damage, radius, force, optional rescaled explosion mesh); `describe_mesh`, `scale_mesh`, `search_models` – inspect, rescale (visual, collision, nodes) and search `.nif` meshes. `edit_record` also has named fields for PROJ (`speed`, `gravity`, `lifetime`...) and EXPL (`damage`, `radius`, `force`, `light`, `placed_object`...).
- `read_papyrus_log` – summarize the game's `Papyrus.0.log` (repeats folded, causes hinted; filter by script, level, `since_minutes` or previous session). Set `SKYRIM_LOG_DIR` if the log isn't under `Documents\My Games\Skyrim Special Edition\Logs\Script`
- `inspect_save` – check a Skyrim SE save for a plugin: was it in the load order, and does each of its quests have saved state and which stages it reached (`list_saves` lists recent saves). Set `SKYRIM_SAVES_DIR` to override the folder. Needs the `lz4` package
- `search_forms`, `search_cells`, `search_references`, `get_cell_contents`, `get_record`
- `get_npc_face`, `read_book`, `list_book_models`, `list_texts`, `audit_dialogue_length`, `list_conditions`

### NPC authoring
- Draft workflow: `describe_npc_fields`, `create_npc_draft`, `update_npc_draft`, `add_npc_dialogue`,
  `get_npc_draft`, `validate_npc_draft`, `write_npc_plugin`
- One-shot `create_npc`, and `edit_npc` for existing NPCs (including follower/hireling setup)
- `create_talking_object`: an object (barrel, statue, door) the player can talk to, via a talking activator
- Face shape and colour: `edit_npc_face`, `paint_npc_face`

### Quest authoring
- `add_quest` with kinds fetch, kill, plant and radiant: `add_fetch_quest`, `add_kill_quest`,
  `add_plant_quest`, `add_radiant_quest`. A fetch quest's item is owned by the player (no theft bounty;
  `stolen: true` keeps the cell owner) and its alias carries the Quest Object flag so it cannot be dropped.
- Custom quests from parts: `build_quest` (whole quest, atomic) or `create_quest`, `add_quest_stage`,
  `add_quest_objective`; aliases with `add_quest_alias` (reference, npc, location or external fill, flags),
  `edit_quest_alias`, `remove_quest_alias`; scripts with `attach_alias_script`, `attach_quest_script`,
  `add_clue_set` (investigation clues); stage-gated NPC lines with `add_quest_dialogue`.
- `add_quest_alias`, `add_quest_stage_script`, `add_npc_chat`, `staged_fight` (`replace` rebuilds one in place), `remove_chat`, `add_follower_controls`, `search_quests`, `quest_console_commands`
- `package_plugin` writes a SEQ file so start-game-enabled quests start on existing saves; the quest-authoring
  skill also describes a bootstrap quest that starts a plugin's quests when it is installed mid-playthrough

### Records, items and world
- `create_record`, `create_faction`, `create_package`, `create_container`, `create_leveled_list`, `add_to_leveled_list`, `create_outfit`, `create_recipe` (crafting and tempering), `create_global`, `create_message`, `create_activator`, `create_light`, `create_sound`, `create_perk` (ability and entry-point perks; with `skill`, `skill_level` and `requires_perks` it gets tree conditions), `add_perk_to_skill_tree` (appends a perk as a node of a skill tree, e.g. Alchemy, by overriding the skill's AVIF from the winning plugin such as Ordinator; add all the base plugin's masters to the patch first), `create_music`, `create_weapon`, `create_armor` (stats by name), `set_npc_schedule` (timed sleep/eat/sandbox packages), `duplicate_assets` (own copy of a mesh and textures), `create_voice_type`, `assign_voice_type`, `import_voice_audio` (installs a recording you supply; no speech synthesis), `clone_record`, `clone_records`, `edit_record` (raw bytes or named fields such as
  `{"sig": "ENCH", "field": "cost", "value": 250}`, or `record_flags`), `copy_subrecords`, `drop_conditions`,
  `remove_records`. `reload_tools` reloads the `tools.*` Python modules in the running server (not `server.py`). `install_plugin` prunes stale fragment scripts and reports a locked file (Skyrim running); `deploy_plugin` validates, packages and installs in one call. `clone_record` clears the Non-Playable flag on ARMO and WEAP clones so they show in the inventory.
- `diff_records` (field-aware comparison of two records) and `get_record(full=...)` with decoded `fields`
- Splitting and refactoring plugins: `list_records`, `find_dependents` (what points at a group of records),
  `move_records` (move records to another plugin, renaming editor-ID prefixes and scripts) and `rename_script`
- `place_item` (coordinates, or `near="<something in the cell>"` to pick a free spot beside it), `place_items`
  (several items on free floor spots), `find_free_spots`, `create_cell`, `link_cells` (a pair of load doors between two cells), `create_location`, `add_map_marker`, `edit_reference` (move, rotate, scale or disable a vanilla placed object), `copy_cell_navmesh`, `make_reference_persistent`;
  `get_cell_contents` takes `x`, `y`, `radius` to list the nearest objects. `search_cells`, `get_cell_contents`
  and `find_free_spots` take `target_plugin` to include the plugin you are authoring
  (`list_records(plugin, signature="CELL")` lists its cells)
- Books: `edit_book` (text and in-world model)
- Generated worldspaces: `create_worldspace` (Perlin or heightmap terrain with slope, height and curvature texturing),
  `scatter_objects` (trees, dead trees by area health, rocks and plants aligned to the ground),
  `generate_worldspace_navmesh`, `generate_terrain_lod`, `generate_tree_lod`, `render_worldspace` (top-down preview PNG
  with object stats), `inspect_asset` (decode `.btt`, `.lst`, `.lod`, `.dds` or dump any asset, from output, Data or
  the BSAs) and `list_landscape_textures` (which LTEX grow grass). `search_references` also returns each placement's
  rotation and scale. See the `skyrim-worldspace-generation`, `skyrim-lod-formats` and `skyrim-landscape-textures`
  skills. Tree LOD reuses Bethesda's Tamriel atlas, so a package that contains it must not be redistributed.
- `run_tool.py` calls any server tool from the command line with the current code, for tools added after the MCP
  server started: `python run_tool.py render_worldspace target_plugin=NoiseLand.esp worldspace=NoiseLand`
  (`--list` lists the tools; arguments are `key=value` pairs, a JSON object or `--file`).
- `create_shader`, `create_unique_item` (clone an item with its own name, enchantment and full charge),
  `item_console_commands` (`player.additem` / `player.addspell` lines for a plugin's items; filter with `query` and `sections`)

### Magic: enchantments, spells and scripts
- `create_enchantment`, `enchant_item`, `create_script_effect` (Papyrus-driven effect with a `delivery` of
  touch, aimed, ray or self; touch is a short-range ray), `create_script_effects` (several effects, each
  attached to its item, in one call), `create_script`, `check_script` (dry-run compile, writes nothing),
  `edit_script` (patch a script's source with find/replace and recompile),
  `enchantment_test_plan` (in-game checklist for an enchanted item), `resolve_form` (editor ID to exact IDs),
  `create_enchanted_item` (clone boots/weapon, scripted enchantment, attach and place, in one call)
- `create_spell`, `create_spell_tome`, `create_scroll`
- `create_spell_set`: one script backing a whole spell family (spells, tomes, scroll, staff) placed in a cell

### Text, conditions and scripts
- `edit_text`, `edit_texts`, `lint_text`, `edit_condition`, `edit_script`

### Lore database (optional, built locally)
- `lore_search`, `lore_get`, `lore_status`, `build_lore_db`

This repo ships no lore text. You build a SQLite full-text index on your own machine, and it is git-ignored
(`lore_db/lore.db`, or set `SKYRIM_LORE_DB`). Sources, each stored with its license and page URL:

| Source | Command | License of the text |
|---|---|---|
| `game`: books in your installed plugins | `python -m tools.lore build game-books` | your own game data, local use only |
| `uesp`: UESP wiki Lore/Skyrim pages, from an XML export you download | `python -m tools.lore build uesp-dump <file.xml.bz2>` | CC BY-SA 2.5, attribute UESP |
| `uesp`: the same through the API (slow, 1 request per second) | `python -m tools.lore build uesp-crawl --limit 500` | CC BY-SA 2.5, attribute UESP |

Then `python -m tools.lore status` and `python -m tools.lore search "Dwemer"` check it. Building a source
replaces that source's rows.

**Optional semantic search.** Keyword search is best for exact names; vectors help with concepts and paraphrase
("who opposes the Thalmor"). Run `pip install -r requirements-lore.txt` (fastembed: CPU only, no PyTorch), then
`python -m tools.lore build vectors`. The model (`BAAI/bge-small-en-v1.5`, about 130 MB) downloads on first
use and everything stays local. Embedding is CPU-bound, so a full UESP import takes a long while (the 1,500
game books alone took several minutes); it is incremental, so an interrupted run resumes and only new chunks
are embedded. Once vectors exist, `lore_search` defaults to a hybrid of keyword and semantic results
(`mode` can force `keyword`, `semantic` or `hybrid`). Rebuilding a source drops its vectors; rerun `build vectors`.

Use the results as reference and cite them; do not paste wiki or game text into
a published plugin or redistribute the database.

### Papyrus API database (optional, built locally, separate from lore)
- `api_get`, `api_search`, `api_status`, `build_api_db`

Functional facts for writing Papyrus live in their own SQLite file (`api_db/api.db`, or set `SKYRIM_API_DB`),
so lore queries never return script text and script lookups never return flavour. Both databases share the
same store and embedding code in [knowledge/](tools/knowledge); `lore_*` tools only touch the lore file and `api_*`
tools only touch this one. Use `api_get(script, member)` for exact lookups and `api_search` for intent. Only
`native` members are indexed, so a missing member means the call does not exist **unless** it is a
non-native engine event such as `OnInit` (declared in the base script type, not natively); those return empty
even though they are valid, so confirm them against the compiler with `check_script`. Each result carries
`skse: true` for members that need the Script Extender (for example `RegisterForKey`, `OnKeyDown`,
`Actor.IsSwimming`), and `api_get` on a member searches the script's parent chain (`OnPlayerLoadGame` is on
`ReferenceAlias`, `Actor` and `ActiveMagicEffect`, not `Form`). Verify every call of a planned script this way
before building, and ask the user before substituting a different behaviour (see the `skyrim-skse-scripting` skill).

| Source | Command | Notes |
|---|---|---|
| `psc`: functions, events and properties of every script | `python -m tools.papyrus_api build scripts` | your own sources (extracted CK sources plus SKSE sources found by `SKYRIM_SKSE_SOURCES` / `Data\Scripts\Source`); members only in the SKSE copy are flagged `[SKSE]`; rerun after changing SKSE. Only scripts declaring `native` members are indexed (engine API); pass `--all-scripts` for everything. Actor values drop the `AV` EditorID prefix (`AVHealth` → `Health`) |
| `actor-values`: ActorValueInfo records | `python -m tools.papyrus_api build actor-values` | your own game data |
| `ckwiki`: Creation Kit wiki pages | `python -m tools.papyrus_api build ckwiki-dump <file.xml.bz2>` or `ckwiki-crawl --limit 500` | CC BY-SA 3.0, attribute the CK wiki |

`python -m tools.papyrus_api get Actor DamageActorValue` and `... search "restore health"` check it. Vectors are
optional and work the same way as for lore (`python -m tools.papyrus_api build vectors`, same model, separate
embeddings).

**Quick setup**
1. Make sure the Papyrus sources exist: install the Creation Kit (`SKYRIM_CK_DIR`) and let a first compile extract
   `Data\Scripts.rar` into `papyrus_src/` (see [Papyrus sources and compiler](#papyrus-sources-and-compiler)). If SKSE
   is installed, its `.psc` files in `Data\Scripts\Source` are picked up automatically.
2. `python -m tools.papyrus_api build scripts` (the essential step; add `--all-scripts` to index non-native
   scripts too), then `python -m tools.papyrus_api build actor-values`.
3. Check it with `python -m tools.papyrus_api status`, or the `api_status` tool.
4. Rerun `build scripts` after installing or updating SKSE, otherwise SKSE-only members are not flagged `[SKSE]`.
   The `build_api_db` tool does the same from inside a session. Restart the MCP server if it was running with no database.

### Plugin lifecycle
- `snapshot_plugin`, `list_snapshots`, `restore_snapshot`, `diff_plugin`
- Patching a released plugin without breaking saves: `seed_ids` (stable ID registry in `output/<Plugin>/ids.json`;
  IDs are never reused and `remove_records` keeps registered records), `release_plugin` (baseline in
  `output/<Plugin>/baselines/`), `check_save_compat` (removed/retyped records, reused IDs, script changes),
  `migrate_plugin` / `plugin_status` (ordered `NNNN_name.py` migrations with `apply(ctx)` in
  `output/<Plugin>/migrations/`, a hashed `ledger.json`, snapshot and rollback per migration) and `attach_script`
  (script properties filled by editor ID; `check_script` warns on hardcoded `GetFormFromFile` IDs)
- `validate_plugin` (also warns about zero-cost enchantments, old header versions, hazards without a model or script, and self-delivered script effects in aimed/touch spells), `audit_plugin`, and
  `audit_voice` (per-NPC voice type, recorded lines and combat lines; `audit_plugin` includes its warnings)
- `install_plugin` (copy to Data, with dry run), `deploy_plugin` (validate, then `mode` "package", "install" or
  "both" for zip plus install; can remove stale loose copies) and
  `package_plugin` (zip); `install_plugin` and `package_plugin` also take a list of plugins

### Voice line editor (`misc/voice_lines_gui.py`)
A Tkinter app for the voiced side of a plugin. Run it from the repo root:

```powershell
python misc/voice_lines_gui.py path\to\Plugin.esp
```

- Lists every spoken dialogue line in the plugin with quest, topic, speaker, voice type and whether audio exists,
  with a text filter and a "Missing audio only" toggle. Audio is found as loose files (output folder, then Data)
  and inside BSAs (the plugin's own archive and any `*voices*` archive in Data).
- **Play** plays `.wav` directly and decodes `.fuz`/`.xwm` (including from BSAs) through ffmpeg.
- **Record** captures the microphone to a 16-bit mono 44.1 kHz WAV; the dropdown beside it picks the input device
  (system default or any recording device, re-scanned when opened so a newly plugged-in mic appears).
  **Upload audio...** copies in a `.wav`, `.fuz` or `.xwm`, or converts `.mp3`/`.ogg`/`.flac`/`.m4a` to WAV.
- **Volume / pitch**: **Adjust selected** / **Adjust all lines** change the volume (dB) and pitch (semitones, length kept so
  lip sync still fits) of the plugin's loose voice files. `.fuz`/`.xwm` are re-encoded (needs `xwmaencode`, below).
  The original is saved once to `<plugin folder>\voice_originals\` (not packaged); **Restore selected originals** /
  **Restore all originals** bring it back. Re-recording or uploading a line discards its saved original.
- The line list supports multi-select (Ctrl/Shift-click); the "selected" buttons act on every selected line.
- **Selected to .fuz** / **All WAVs to .fuz** generate lip sync from the line text, encode xWMA, and pack a `.fuz`
  (the WAV is then removed), so the line lip-syncs in game. A loose WAV also plays in Skyrim SE but with a still face.
- **New voice type...** adds a VTYP record to the plugin (after a snapshot) and can assign it to the line's speaker
  NPCs that are defined in the plugin.
- **Edit response** (for lines whose INFO is defined in the plugin) changes the line text, emotion type and value,
  the "use emotion animation" flag, and the speaker/listener body animations (any loaded `IDLE`, e.g. `IdlePray`).
  Apply snapshots the plugin first (`pre_dialogue_edit`). Changing text doesn't change the audio, so re-record or
  re-convert the line. Localized plugins (string tables) can't be text-edited, and an animation must come from the
  plugin itself or one of its masters.
- **Suggest** fills the emotion fields from the line text using [NRCLex](https://pypi.org/project/NRCLex/) (review,
  then Apply). **Suggest for selected** / **Suggest for all Neutral** set an emotion on the selected (or every) editable line still at Neutral, after a
  confirmation and one `pre_emotion_suggest` snapshot; lines that already have an emotion are untouched. It is a
  word-lookup guess (anger, disgust, fear, sad, happy, surprise; a question with no emotional words becomes Puzzled),
  so it misses sarcasm and negation. Needs `pip install nrclex` (optional).
- **Pack zip** runs `package_plugin`; **Install to Data** copies the plugin and its files into Data.

Voice files are written to `<plugin folder>\Sound\Voice\<Plugin.esp>\<voice type>\<quest>_<topic>_<info id>_<n>`
using the Creation Kit naming (quest cut to 10 characters, topic to 15, load-order byte of the info ID zeroed).
`package_plugin`, `install_plugin` and `validate_plugin` include the `Sound` folder for the plugin.

Requirements:
- Windows (microphone recording uses the built-in waveIn API; playback uses `winsound`), and Python's `tkinter`.
- Skyrim SE `Data` folder (`SKYRIM_DATA_DIR`) for masters and existing audio.
- ffmpeg on `PATH` for playing `.fuz`/`.xwm`, converting non-WAV uploads and adjusting volume/pitch. Plain WAV needs nothing extra.
- For `.fuz` conversion: the Skyrim SE `Tools` folder next to `Data` (installed with the Creation Kit), containing
  `Audio\xwmaencode.exe`, `LipGen\LipGenerator\LipGenerator.exe` (with `FonixData.cdf`) and
  `LipGen\LipFuzer\LIPFuzer.exe`. Set `SKYRIM_TOOLS_DIR` if it lives elsewhere. Lip sync is generated for English.
- A voice type must be chosen for each line before recording or uploading, because the folder is named after it.
  Create one with **New voice type...** if the NPC has none.

### Mesh & texture duplicator (`misc/assets_gui.py`)
A Tkinter app for giving a record its own copy of a model and its textures:

```powershell
python misc/assets_gui.py path\to\Plugin.esp
```

- Lists the plugin's own records that use a mesh (`MODL`/`MOD2`-`MOD5`) or are texture sets (`TXST`); tick
  "Include master records" and type 3+ filter characters to find vanilla ones. Meshes and textures are read from loose
  files (plugin folder, then Data) and from BSAs.
- Selecting a record previews the mesh textured with its diffuse maps (UV-mapped; untick to see plain shading, drag to
  rotate) and lists the textures its NIF names; selecting a texture previews it. Skinned armor is previewed too. DDS
  formats Pillow can't decode show "Can't preview" and render grey.
- **Duplicate...** copies the NIF to `Meshes\<folder>\<model name>.nif` (you choose the name; it defaults to the
  original's), every texture it names to `Textures\<folder>\<model name>\`, and rewrites
  the texture paths inside the copied NIF. Then, your choice: **clone** the record under a new editor ID (works for
  master records too), **repoint** the record itself (for a master's record this adds an override), or **files only**,
  which leaves every record alone. TXST records get their `TX00`-`TX07` paths repointed. A snapshot is taken first
  (not for files only) and the stale `MODT` hash subrecords are dropped.
- **Pack zip** / `package_plugin` include the loose meshes and textures the plugin's records use (model paths, texture
  sets, and textures named inside those meshes), not just FaceGen files.
- **Replace texture...** overwrites a texture in the plugin's own `Textures` folder with another `.dds`.
- **All models...** lists every NIF a record uses: its own models (a weapon's world model, an armor's male/female
  models) plus those of records it points to (a weapon's first-person STAT, an armor's armor addons). Pick one, choose
  a folder and model name, and only that NIF is copied (with its textures) and repointed. A master's linked record is
  cloned (you give the editor ID) and the weapon/armor is pointed at the clone, so other items sharing the vanilla
  record are unaffected.
- **Mesh structure...** shows the NIF's node/shape hierarchy with each shape's shader and textures. `BSTriShape`s can be
  exported to `.obj` (one shape or all) and a shape can be replaced from an `.obj`; the shape keeps its shader,
  textures and vertex format, and normals/tangents are rebuilt. Rigged (skinned) shapes, such as armor, work too: the
  skeleton, bind pose and body-part slots are kept and each new vertex copies its bone weights from the nearest
  original vertex, so reshaping armor works but new bones can't be added. Import edits the mesh in the plugin's own
  `Meshes` folder, so duplicate it first. Only Skyrim SE meshes (`BSTriShape`, plain triangle lists) are handled:
  Skyrim LE meshes (`NiTriShape`/`NiTriStrips`) aren't listed as editable, and a skin partition stored as triangle
  strips is rejected with an error. Convert LE meshes to SE first (Cathedral Assets Optimizer or NifSkope).
- **Use another model...** / **First-person model...** repoint a record at one of your copies, or give a weapon its own
  first-person model. They also detach a weapon/armor's template record (`CNAM`/`TNAM`), whose model would otherwise win.
- Only `BSShaderTextureSet` paths are rewritten; effect-shader textures (`BSEffectShaderProperty`) and alternate
  texture records (`MODS`) still point at the originals. Needs Pillow and numpy (in requirements.txt).

## Project layout

- [server.py](server.py) – MCP tool definitions
- [tools/](tools) – everything `server.py` relies on, grouped by form category:
  [core/](tools/core) (plugin model and editor shared by everything), [quests/](tools/quests), [npcs/](tools/npcs) (including face data),
  [dialogue/](tools/dialogue), [papyrus/](tools/papyrus) (compile and decompile), [books/](tools/books), [cells/](tools/cells)
  (cells, references, item placement), [records/](tools/records) (cloning, generic edits, text, snapshots),
  [lore/](tools/lore) (local lore database builder and search),
  [papyrus_api/](tools/papyrus_api) (local Papyrus API database: scripts, actor values, CK wiki),
  [knowledge/](tools/knowledge) (SQLite/FTS store, embeddings and MediaWiki import shared by both)
- [esplib/](esplib) – bundled, modified plugin-parsing library (MPL 2.0)
- [tests/](tests) – pytest suite
- [.github/skills/](.github/skills) – assistant guidance for common Skyrim modding workflows
- [misc/](misc) – standalone helper scripts (graph/tree viewers, reports, the voice line editor)
- `output/` – generated plugins and sample builds

## Testing

```powershell
pip install -r requirements.txt
python -m pytest
```

GitHub Actions ([tests.yml](.github/workflows/tests.yml)) runs only the tests that don't need game files
(`pytest -m "not game and not compiler"`). Tests marked `fakegame` run against a small synthetic
`Skyrim.esm` built by [tests/fake_master.py](tests/fake_master.py) (only the records the tests use), so they
need no install and run in CI; add a record there when a `fakegame` test needs another vanilla one. Tests
marked `game` need the real Skyrim SE (they load `Skyrim.esm`, about 30 s), and tests marked `compiler` also
need the Creation Kit Papyrus compiler, so run those locally with
`SKYRIM_DATA_DIR` and `SKYRIM_CK_DIR` set if your install isn't in the default Steam location:

```powershell
python -m pytest -m game
python -m pytest -m compiler
```

Without `Skyrim.esm` in the Data folder, `game` tests are skipped automatically.

The slow plugin-writing tests are split by area so you can run only what you changed:
`tests/test_npc_tools.py`, `test_record_tools.py`, `test_quest_tools.py`, `test_package_tools.py`,
`test_enchant_tools.py` (enchantments, script effects, items) and `test_spell_set_tools.py`. Shared fixtures
live in `tests/conftest.py` and shared helpers in `tests/helpers.py`. The CI matrix groups the files the same
way (core, spells, authoring); add new test files to a group in the workflow.

### Coverage

```powershell
python -m pytest --cov=tools --cov-report=term-missing
```

The full suite (562 tests, about 7 minutes with coverage) covers **89%** of `tools/` (12,416 statements, 1,375
missed). Coverage was measured with the real game files for the `game` tests (the worldspace pipeline test needs
them and is skipped in CI); everything else runs against the fixture master. Every tool registered in `server.py`
now has at least one test that calls it, though several (`create_scroll`, `create_spell_tome`, `create_projectile`,
`place_items`, `copy_cell_navmesh`, `copy_subrecords`, `add_quest`, `edit_script`, `add_script_trace`) are only
exercised on their error paths in `tests/test_server_wrappers.py`; their builders are covered by other tests.
`reload_tools` is run in a subprocess because reloading re-creates the exception classes other tests rely on.

| Area | Coverage |
|---|---|
| `tools/records` | 47–99% (`maintenance` 97%, `migrate` 99%, `edit_tools` 83%, `impact` 47%) |
| `tools/quests` | 75–99% (`quest_edit` 75%, `quest_builder` 86%, builders 94–99%) |
| `tools/npcs` | 86–100% (`npc_builder` 88%, `facegen` 86%) |
| `tools/core` | 79–98% (`nif_tools` 79%, `plugin_edit` 80%, `quest_model` 98%) |
| `tools/cells` | 68–100% (worldspace, LOD and scatter modules 92–97%, `world_inspect` 68%) |
| `tools/books` | 89–100% |
| `tools/papyrus`, `tools/papyrus_api` | 78–100% (`pex_tools` 78%) |
| `tools/knowledge`, `tools/lore`, `tools/dialogue` | 83–100% |

Some tests stub the Papyrus compiler or reference persistence, and face-file paths that need real mesh assets
are only partly covered, so the figures are a little generous for those areas. Numbers are a snapshot; rerun the
command above for current ones.

## License

Licensed under the [Mozilla Public License 2.0](LICENSE). The bundled [esplib/](esplib) is a modified
copy of esplib, under the same license ([esplib/LICENSE](esplib/LICENSE)).

Skyrim is a trademark of Bethesda Softworks; this project is unaffiliated.

---
name: skyrim-impact-reactions
description: "Use when a projectile or spell must do something where it lands, or differently per surface: spawn an object at the impact point, stone vs wood vs metal vs flesh reactions, custom projectile model, impact data (IPDS/IPCT), hazards. Triggers: spawn something on impact, different effect per surface, wine bottle projectile, create_impact_reaction, add_script_trace, why does my aimed script effect not fire on walls."
---

# Impact reactions

## Working pattern (confirmed in game)
- IPDS `PNAM` entries pair a material (MATT) with an IPCT. An IPCT with `NAM2` = a HAZD makes the engine create that hazard at the impact point.
- The hazard needs a `MODL` (`Effects\FXEmptyObject.nif` is the invisible vanilla one); without it it never spawns.
- Attach an ObjectReference script to the hazard (`attach_script` accepts HAZD). Its `OnInit` places the item with `PlaceAtMe`. Tell groups apart by the hazard's base form ID, so no properties are needed.
- The MGEF points at the IPDS (`impact_data`) and projectile (`projectile`); `create_script_effect` / `create_spell_set` accept `visuals_from`.

## Fast path
`create_impact_reaction(target_plugin, prefix, groups=[{name, materials:[substrings], item}], projectile_from=, projectile_model=)` builds all of it. The last group is the catch-all. Then point the spell's MGEF at the new IPDS/projectile with `edit_record`.

## Custom projectile, explosion and mesh size
- `create_projectile(target_plugin, editor_id, source="CWCatapultProjectile", model=, speed=, gravity=, explosion_damage=, explosion_radius=, explosion_force=, explosion_mesh_scale=, lifetime=)` clones a PROJ and its EXPL. Gravity above 0 makes it accelerate downward (a falling rock). Point an aimed script effect's `projectile` at it with `edit_record`. To drop it on a target, cast a spell that uses it from an XMarker placed above (`Spell.Cast(marker, target)`).
- `edit_record` has named PROJ fields (`speed`, `gravity`, `lifetime`, `light`, `muzzle_light`, `explosion`) and EXPL fields (`damage`, `radius`, `force`, `light`, `impact_data`, `placed_object`). The cloned catapult explosion carries a fire light, impact set and placed object: set `light`, `impact_data` and `placed_object` to 0 to remove fire.
- Size: `search_models("falling rock")` finds a mesh, `describe_mesh` shows what it is, `scale_mesh(source, dest, ...)` writes a rescaled copy into the plugin. Debris explosions are physics-driven clods and ignore `root_scale`; use `visual_scale` plus `collision_scale`. Install loose files (`install_plugin`, after the file is written) and package.

## Pitfalls
- A script effect (archetype Script) in an aimed or touch spell only starts when an **actor** is hit; walls and ground never run it. Do not poll from it. `validate_plugin` warns about a self-delivered script effect in such a spell.
- PO3's `OnProjectileHit` gives no position or material; the hazard approach avoids needing SKSE.
- A hazard with no MODL is a `validate_plugin` error; with no script and no spell it is a warning.

## Debugging "nothing happens"
1. `add_script_trace(plugin, script)` (adds a Debug.Trace per event), reinstall, restart the game, cast.
2. `read_papyrus_log(filter="TR_<script>", since_minutes=5)`. No lines means the script never started: fix delivery or spawning first, not the logic.
3. `add_script_trace(..., remove=true)` when done.

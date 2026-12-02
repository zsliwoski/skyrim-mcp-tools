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

## Pitfalls
- A script effect (archetype Script) in an aimed or touch spell only starts when an **actor** is hit; walls and ground never run it. Do not poll from it. `validate_plugin` warns about a self-delivered script effect in such a spell.
- PO3's `OnProjectileHit` gives no position or material; the hazard approach avoids needing SKSE.
- A hazard with no MODL is a `validate_plugin` error; with no script and no spell it is a warning.

## Debugging "nothing happens"
1. `add_script_trace(plugin, script)` (adds a Debug.Trace per event), reinstall, restart the game, cast.
2. `read_papyrus_log(filter="TR_<script>", since_minutes=5)`. No lines means the script never started: fix delivery or spawning first, not the logic.
3. `add_script_trace(..., remove=true)` when done.

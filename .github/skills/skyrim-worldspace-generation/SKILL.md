---
name: skyrim-worldspace-generation
description: "Use when generating a whole worldspace (heightmap or Perlin terrain) and filling it with trees, rocks, plants, navmesh and LOD: create_worldspace, scatter_objects, generate_worldspace_navmesh, generate_terrain_lod, generate_tree_lod, render_worldspace. Triggers: generate a worldspace, procedural terrain, populate a world with trees, world has no LOD, preview a worldspace."
---

# Generating a worldspace

## Pipeline (run in this order)
1. `create_worldspace` - terrain, LAND textures (slope, height, curvature, noise), water. `island` defaults to False.
2. `scatter_objects` - trees, dead trees, rocks, plants. Options per layer: `align` (ground tilt), `vigor`, `barren`, `dead_bases`, `dead_snow_bases`. Health decides live vs dead trees.
3. `generate_worldspace_navmesh` - re-run it after every scatter; scatter replaces earlier placements and navmeshes.
4. `generate_terrain_lod` then `generate_tree_lod`.
5. `render_worldspace` - top-down PNG plus stats (object counts, objects by slope band, water fraction). Check it before launching the game.
6. `deploy_plugin` mode "both" (package and install).

## Rules
- Edit the existing plugin in place; do not rebuild from scratch just to tweak scatter or textures.
- REFR rotation: up = (-sin y, cos y sin x, cos y cos x); `search_references` returns `rot` and `scale` so you can compare to vanilla.
- Tree LOD copies the vanilla Tamriel atlas and `.lst`; the package must not be redistributed.
- Grass only grows on LTEX with a grass list. See `skyrim-landscape-textures`. File formats: `skyrim-lod-formats`.
- Tools added after the MCP server started are not live until restart (`reload_tools` cannot register new ones). Use `python run_tool.py <tool> key=value ...` (or `--list`) meanwhile; set `$env:PYTHONPATH='esplib/src;.'`.
- Fast tests: `python -m pytest tests -q -m "not game"`; the `game` marker needs Skyrim Data and is slow.
- Unverified in game unless the user confirms: objects, grass, tree LOD, alignment, navmesh.

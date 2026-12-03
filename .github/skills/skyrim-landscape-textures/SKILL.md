---
name: skyrim-landscape-textures
description: "Use when choosing or debugging landscape textures (LTEX) for generated terrain: which textures grow grass, NoGrass/NoRocks variants, layering by slope and height, no grass in game. Triggers: terrain has no grass, pick landscape textures, list_landscape_textures, LTEX GNAM, BTXT ATXT layers."
---

# Landscape textures

- `list_landscape_textures(query=, grass_only=True)` lists LTEX records with their GNAM grass count. Only LTEX with a grass list spawn grass; `...NoGrass` and `...NoRocks` variants have none.
- Grass-bearing: `LFallForestGrass01`, `LFallForestGrass01NoFern`, `LFieldGrass01`, `LFieldGrass02`, `LTundra01`, `LTundraRocks01`, `LRocks01`, `LCoastBeachGrass01`, `LVolcanicTundraDirt01`, `LReachMossyRocks01`, `LSnowRocks01wGrass`.
- Default NoiseLand set (`LAND_TEXTURES` in `tools/cells/worldspace.py`): base `LFallForestGrass01`, beach `LCoastBeach01`, meadow `LFieldGrass01`, dirt `LDirt01`, tundra `LTundra01`, rock `LRocks01NoRocks`, snow `LSnow02`. Rock and snow stay grassless on purpose.
- Layers per LAND quadrant: one BTXT base plus ATXT layers with VTXT opacity, chosen by slope, height, curvature and noise.
- To fix grass on an existing plugin, remap BTXT/ATXT in its LAND records in place; no rebuild needed.
- `render_worldspace` shows the texture colours as a top-down preview.

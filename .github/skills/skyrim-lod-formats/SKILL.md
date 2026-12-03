---
name: skyrim-lod-formats
description: "Use when inspecting or generating Skyrim LOD binary assets: terrain BTR, tree BTT, tree .lst, lodsettings .lod, tree LOD atlas DDS. Triggers: why is distant terrain or tree LOD missing, decode a btt, inspect_asset, tree LOD atlas, lodsettings, vanilla LOD file layout."
---

# LOD file formats

Use `inspect_asset(source=...)` first; it reads output, loose Data, then the Data BSAs, and decodes by extension (unknown types get an annotated dword/float dump).

| File | Location | Layout |
|---|---|---|
| `.btt` tree chunk | `Meshes\Terrain\<ws>\Trees\<ws>.4.<x>.<y>.btt` | `u32 type count`; per type `u32 type, u32 count`, then 32-byte instances `<x y z rot scale refFormID u32 u32>`. The last two u32 are unknown; we write 0. |
| `.lst` | `Meshes\Terrain\<ws>\Trees\<ws>.lst` | `u32 count`, 32-byte entries `<I 6f I>` (type, atlas rect and size). |
| atlas | `Textures\Terrain\<ws>\Trees\<ws>TreeLOD.dds` | Vanilla atlas reused; do not redistribute. |
| `.lod` | `lodsettings\<ws>.lod` (in `Skyrim - Meshes0.bsa`) | 16 bytes: SW cell x,y, size in cells, lowest and highest level. |
| `.btr` terrain | `Meshes\Terrain\<ws>\<ws>.<level>.<x>.<y>.btr` | Produced by `generate_terrain_lod`. |

- Tree types map to TREE bases via `TAMRIEL_TREE_TYPES` in `tools/cells/tree_lod.py` (34 Tamriel types).
- Level 4 chunks cover 4x4 cells. A missing chunk means no distant trees there.
- To learn a format, inspect several vanilla files with `inspect_asset` and compare with the generated ones.

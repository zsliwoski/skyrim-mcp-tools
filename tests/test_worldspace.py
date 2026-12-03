"""Terrain encoding for generated worldspaces."""
import struct

import numpy as np
import pytest

from tools.cells import worldspace


def decode_vhgt(data):
    offset = struct.unpack_from('<f', data)[0]
    deltas = np.frombuffer(data[4:4 + 1089], dtype=np.int8).reshape(33, 33).astype(float)
    heights = np.zeros((33, 33))
    row_start = offset
    for y in range(33):
        row_start += deltas[y, 0]
        value = row_start
        heights[y, 0] = value
        for x in range(1, 33):
            value += deltas[y, x]
            heights[y, x] = value
    return heights * worldspace.HEIGHT_QUANTUM


def test_vhgt_round_trip_and_size():
    field = worldspace.noise_heightmap(2, 2, seed=3)
    field = np.rint(field / 8) * 8
    data = worldspace.encode_vhgt(field[:33, :33])
    assert len(data) == 1096
    assert np.array_equal(decode_vhgt(data), field[:33, :33])


def test_adjacent_cells_share_edge_heights():
    field = np.rint(worldspace.noise_heightmap(2, 1, seed=5) / 8) * 8
    left = decode_vhgt(worldspace.encode_vhgt(field[0:33, 0:33]))
    right = decode_vhgt(worldspace.encode_vhgt(field[0:33, 32:65]))
    assert np.array_equal(left[:, 32], right[:, 0])


def test_too_steep_terrain_is_rejected():
    block = np.zeros((33, 33))
    block[:, 16:] = 5000.0
    with pytest.raises(ValueError, match="too steep"):
        worldspace.encode_vhgt(block)


def test_texture_fields_seamless_and_varied():
    import numpy as np
    from tools.cells.worldspace import noise_heightmap, texture_fields
    h = np.rint(noise_heightmap(2, 2, 3, 6000.0, 1.0) / 8) * 8
    f = texture_fields(h, 4200.0, 120.0, 3)
    assert all(g.shape == h.shape and 0 <= g.min() and g.max() <= 1 for g in f.values())
    assert sum(g.max() > 0.5 for g in f.values()) >= 4
    assert all(np.array_equal(g, texture_fields(h, 4200.0, 120.0, 3)[k]) for k, g in f.items())


def test_terrain_lod_chunk_roundtrip():
    import numpy as np
    from tools.cells.terrain_lod import chunk_mesh, build_btr, dds_bgrx
    from tools.core import nif_tools
    h = np.add.outer(np.arange(65.0), np.arange(65.0)) * 16
    verts, tris, window = chunk_mesh(h, 4, 0, 0)
    assert window == (0, 64, 0, 64) and len(tris) == 2 * 64 * 64
    nif = nif_tools.parse(build_btr(verts, tris, 4, 'Data\\Textures\\Terrain\\W\\W.4.0.0'))
    _, out, out_tris, uvs, _ = nif_tools._shape(nif, 1)
    assert abs(out[-1][0] - 64 * 128) < 1e-3 and abs(out[-1][2] - h[-1, -1]) < 1e-3 and len(out_tris) == len(tris)
    assert dds_bgrx(np.zeros((256, 256, 3), np.uint8))[:4] == b'DDS '


def test_navmesh_blob_layout_and_obstacles():
    from tools.cells.world_features import NAV_GRID, _cell_mesh, _nvnm
    h = np.zeros((33, 33))
    block, tris = _cell_mesh(h, 0, 0, 0, 0, 50.0, -1.0, {})
    assert len(tris) == 2 * 32 * 32
    _, with_tree = _cell_mesh(h, 0, 0, 0, 0, 50.0, -1.0, {(0, 0): [(60.0, 40.0, 40.0)]})
    assert 0 < len(tris) - len(with_tree) <= 2
    _, wet = _cell_mesh(h, 0, 0, 0, 0, 50.0, 10.0, {})
    assert wet == []
    d = _nvnm(0x01000800, 0, 0, block, tris, [[-1, -1, -1]] * len(tris), [0] * len(tris), [])
    nv, = struct.unpack_from('<I', d, 16)
    o = 20 + 12 * nv
    nt, = struct.unpack_from('<I', d, o)
    o += 4 + 16 * nt + 4 + 8  # no links, door and cover counts
    assert (nv, nt) == (33 * 33, len(tris)) and struct.unpack_from('<I', d, o)[0] == NAV_GRID
    o += 36
    for _ in range(NAV_GRID * NAV_GRID):
        o += 4 + 2 * struct.unpack_from('<I', d, o)[0]
    assert o == len(d)



def test_inspect_decodes_btt_and_lst():
    from tools.cells import tree_lod, world_inspect
    d = world_inspect._decode_btt(tree_lod.build_btt([(24, 1.0, 2.0, 3.0, 0.5, 0.1, 7), (30, 0.0, 0.0, 0.0, 1.0, 0.0, 9)]))
    assert d['complete'] and [t['type'] for t in d['types']] == [24, 30]
    assert d['types'][0]['first'][0]['ref'] == 7
    lst = struct.pack('<I', 1) + struct.pack('<I6fI', 3, 0, 0, 1, 1, 2, 2, 0)
    assert world_inspect._decode_lst(lst)['complete']


def test_tree_lod_chunk_layout_and_tilt():
    from tools.cells import tree_lod, world_features
    blob = tree_lod.build_btt([(24, 1.0, 2.0, 3.0, 0.5, 0.1, 7), (24, 4.0, 5.0, 6.0, 1.0, 0.2, 8), (30, 0.0, 0.0, 0.0, 1.0, 0.0, 9)])
    assert struct.unpack_from('<I', blob)[0] == 2 and len(blob) == 4 + 2 * 8 + 3 * 32
    assert struct.unpack_from('<II', blob, 4) == (24, 2)
    rx, ry = world_features._tilt(0.0, 0.0, 1.0, 1.0)
    assert abs(rx) < 1e-9 and abs(ry) < 1e-9
    rx, ry = world_features._tilt(0.0, 0.5, 0.866, 1.0)
    assert rx == pytest.approx(np.arctan2(0.5, 0.866), abs=1e-3) and abs(ry) < 1e-9


@pytest.mark.game
def test_worldspace_pipeline_end_to_end(sandbox):
    import server
    res = server.create_worldspace("Tiny.esp", "TinyLand", "Tiny Land", cells_x=2, cells_y=2, seed=3, amplitude=3000.0)
    assert "error" not in res, res
    sc = server.scatter_objects("Tiny.esp", "TinyLand", seed=3)
    assert "error" not in sc, sc
    nav = server.generate_worldspace_navmesh("Tiny.esp", "TinyLand")
    assert "error" not in nav, nav
    assert "error" not in server.generate_terrain_lod("Tiny.esp", "TinyLand")
    assert "error" not in server.generate_tree_lod("Tiny.esp", "TinyLand")
    assert list((sandbox / "Meshes" / "Terrain" / "TinyLand").glob("*.btr"))
    assert (sandbox / "LODSettings" / "TinyLand.lod").is_file()
    png = server.render_worldspace("Tiny.esp", "TinyLand")
    assert "error" not in png, png
    assert png["cells"] == 4 and (sandbox / "TinyLand_preview.png").is_file()
    assert sum(png["objects"].values()) > 0


@pytest.mark.game
def test_landscape_texture_lister_filters_grass():
    import server
    rows = server.list_landscape_textures(grass_only=True, limit=500)
    assert rows and all(r["has_grass_list"] for r in rows)
    assert "LFieldGrass01" in {r["editor_id"] for r in rows}


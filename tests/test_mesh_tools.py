"""Mesh inspection, rescaling and search, and the PROJ/EXPL named fields."""
import struct

import pytest

from test_npc_builder_more import build_nif as _build


def build_nif(types, blocks, strings):
    return _build(types, blocks, strings).replace(b'Gamebryo File Format\n', b'Gamebryo File Format, Version 20.2.0.7\n', 1)
from tools.core import mesh_tools, nif_tools
from tools.records.fields import decode_fields, encode_field


def node(scale=1.0):
    b = bytearray(100)
    struct.pack_into('<I', b, 0, 0)
    struct.pack_into('<f', b, 64, scale)
    return bytes(b)


def convex():
    b = struct.pack('<If', 0, 0.5) + bytes(24) + struct.pack('<I', 2)
    b += struct.pack('<4f', 2.0, 4.0, 6.0, 0.0) + struct.pack('<4f', -2.0, -4.0, -6.0, 0.0)
    return b + struct.pack('<I', 1) + struct.pack('<4f', 0.0, 0.0, 1.0, 8.0)


@pytest.fixture
def mesh(tmp_path):
    data = build_nif(['BSFadeNode', 'NiNode', 'BSTriShape', 'bhkConvexVerticesShape'],
                     [('BSFadeNode', node()), ('NiNode', node()), ('BSTriShape', node(2.0)),
                      ('bhkConvexVerticesShape', convex())], ['Root'])
    f = tmp_path / 'Meshes' / 'Fx' / 'Blast.nif'
    f.parent.mkdir(parents=True)
    f.write_bytes(data)
    return tmp_path


def floats(path, block, offset, n=1):
    nif = nif_tools.parse(path.read_bytes())
    return struct.unpack_from(f'<{n}f', nif.block(block)[1], offset)


def test_describe_lists_scales_and_collision(mesh):
    info = mesh_tools.describe_mesh(mesh, None, 'Fx\\Blast.nif')
    assert [s['scale'] for s in info['shapes']] == [2.0]
    assert info['collision'][0]['vertices'] == 2 and info['collision'][0]['extent'] == [4.0, 8.0, 12.0]


def test_scale_mesh_scales_visuals_and_collision(mesh):
    res = mesh_tools.scale_mesh(mesh, None, 'Fx\\Blast.nif', 'Mine\\Small.nif', visual_scale=0.5, collision_scale=0.25)
    assert res['changed'] == {'root': 0, 'nodes': 0, 'shapes': 1, 'collision': 1}
    out = mesh / 'Meshes' / 'Mine' / 'Small.nif'
    assert floats(out, 2, 64) == (1.0,) and floats(out, 0, 64) == (1.0,)
    assert floats(out, 3, 4) == (0.125,)
    assert floats(out, 3, 36, 3) == (0.5, 1.0, 1.5)
    assert floats(out, 3, 36 + 32 + 4 + 12) == (2.0,)
    assert nif_tools.parse((mesh / 'Meshes' / 'Fx' / 'Blast.nif').read_bytes())


def test_scale_mesh_needs_a_factor(mesh):
    with pytest.raises(ValueError):
        mesh_tools.scale_mesh(mesh, None, 'Fx\\Blast.nif', 'Mine\\Small.nif')


def test_search_models_matches_every_word(mesh):
    assert mesh_tools.search_models(mesh, None, 'fx blast')['models'] == ['fx\\blast.nif']
    assert mesh_tools.search_models(mesh, None, 'fx missing')['total'] == 0


def test_projectile_and_explosion_fields():
    assert encode_field('PROJ', 'speed', 450) == ('DATA', 8, struct.pack('<f', 450.0))
    sub, off, raw = encode_field('EXPL', 'damage', 90)
    assert (sub, off) == ('DATA', 28)
    data = bytearray(52)
    struct.pack_into('<f', data, 32, 100.0)
    assert decode_fields('EXPL', 'DATA', bytes(data))['radius'] == 100.0

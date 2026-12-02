"""Inspect, search and rescale NIF meshes (vanilla ones come out of the BSA archives)."""
import struct
import sys
from pathlib import Path

from tools.core import nif_tools

_MISC = str(Path(__file__).resolve().parents[2] / 'misc')
if _MISC not in sys.path:
    sys.path.insert(0, _MISC)

import assets_model as am  # noqa: E402

NODE_TYPES = ('NiNode', 'BSFadeNode', 'BSValueNode', 'BSOrderedNode', 'BSMultiBoundNode')
SHAPE_TYPES = ('BSTriShape', 'BSSubIndexTriShape', 'BSDynamicTriShape')


def _rel(source):
    rel = str(source).replace('/', '\\').lstrip('\\')
    return rel[len('meshes\\'):] if rel.lower().startswith('meshes\\') else rel


def _dirs(output_dir, data_dir):
    return [d for d in (Path(output_dir), Path(data_dir) if data_dir else None) if d and d.is_dir()]


def load_mesh(output_dir, data_dir, source):
    """(bytes, origin) of a mesh path (relative to Meshes) from output, Data or a BSA; raises when not found."""
    dirs = _dirs(output_dir, data_dir)
    data, origin = am.read_asset('meshes', _rel(source), dirs, am.archive_index(dirs, 'x.esp'))
    if data is None:
        raise ValueError(f"mesh not found: {source}")
    return data, origin


def _scale_at(nif, i):
    start, b = nif.block(i)
    return start + 64 + 4 * struct.unpack_from('<I', b, 4)[0]


def _convex(nif, i):
    """(radius offset, [(vertex offset)], [(normal w offset)]) of a bhkConvexVerticesShape block."""
    s, b = nif.block(i)
    nv = struct.unpack_from('<I', b, 32)[0]
    nn_at = 36 + 16 * nv
    nn = struct.unpack_from('<I', b, nn_at)[0]
    return (s + 4, [s + 36 + 16 * k for k in range(nv)], [s + nn_at + 4 + 16 * k + 12 for k in range(nn)])


def describe_mesh(output_dir, data_dir, source):
    """Block summary of a mesh: counts by type, named nodes, scales, shapes and collision."""
    data, origin = load_mesh(output_dir, data_dir, source)
    nif = nif_tools.parse(data)
    counts = {}
    for t in nif.types:
        counts[t] = counts.get(t, 0) + 1
    f = lambda off: round(struct.unpack_from('<f', data, off)[0], 4)  # noqa: E731
    nodes = [{'block': i, 'type': t, 'name': nif_tools._name(nif, nif.block(i)[1]), 'scale': f(_scale_at(nif, i))}
             for i, t in enumerate(nif.types) if t in NODE_TYPES]
    shapes = [{'block': i, 'type': t, 'name': nif_tools._name(nif, nif.block(i)[1]), 'scale': f(_scale_at(nif, i))}
              for i, t in enumerate(nif.types) if t in SHAPE_TYPES]
    collision = []
    for i, t in enumerate(nif.types):
        if t == 'bhkConvexVerticesShape':
            r, verts, _ = _convex(nif, i)
            xs = [struct.unpack_from('<3f', data, o) for o in verts]
            extent = [round(max(abs(v[k]) for v in xs) * 2, 4) for k in range(3)] if xs else []
            collision.append({'block': i, 'type': t, 'radius': f(r), 'vertices': len(verts), 'extent': extent})
        elif t.startswith('bhk') and t.endswith('Shape'):
            collision.append({'block': i, 'type': t, 'note': 'not rescalable by scale_mesh'})
    particles = sorted(t for t in counts if 'Particle' in t or t.startswith('NiPS') or 'Emitter' in t)
    return {'source': origin, 'blocks': len(nif.types), 'counts': counts, 'nodes': nodes, 'shapes': shapes,
            'collision': collision, 'particle_blocks': particles,
            'physics_driven': counts.get('bhkRigidBody', 0) > 0}


def scale_mesh(output_dir, data_dir, source, dest, root_scale=None, node_scale=None, visual_scale=None,
               collision_scale=None):
    """Write a rescaled copy of a mesh to output/Meshes/<dest>.

    Each factor multiplies the existing value. root_scale: the root node. node_scale: every other node.
    visual_scale: every shape (the visible geometry). collision_scale: the radius and vertices of convex collision
    shapes. A physics-driven effect (debris, rigid bodies) ignores root_scale, so use visual_scale together with
    collision_scale there."""
    factors = {'root_scale': root_scale, 'node_scale': node_scale, 'visual_scale': visual_scale,
               'collision_scale': collision_scale}
    if not any(v is not None for v in factors.values()):
        raise ValueError("give at least one of root_scale, node_scale, visual_scale, collision_scale")
    if any(v is not None and v <= 0 for v in factors.values()):
        raise ValueError("scale factors must be positive")
    data, origin = load_mesh(output_dir, data_dir, source)
    nif = nif_tools.parse(data)
    buf = bytearray(data)

    def mul(off, k):
        struct.pack_into('<f', buf, off, struct.unpack_from('<f', buf, off)[0] * k)

    changed = {'root': 0, 'nodes': 0, 'shapes': 0, 'collision': 0}
    for i, t in enumerate(nif.types):
        if i == 0 and root_scale is not None and t in NODE_TYPES:
            mul(_scale_at(nif, i), root_scale)
            changed['root'] += 1
        elif i != 0 and t == 'NiNode' and node_scale is not None:
            mul(_scale_at(nif, i), node_scale)
            changed['nodes'] += 1
        elif t in SHAPE_TYPES and visual_scale is not None:
            mul(_scale_at(nif, i), visual_scale)
            changed['shapes'] += 1
        elif t == 'bhkConvexVerticesShape' and collision_scale is not None:
            radius, verts, normals = _convex(nif, i)
            mul(radius, collision_scale)
            for o in verts:
                for k in range(3):
                    mul(o + 4 * k, collision_scale)
            for o in normals:
                mul(o, collision_scale)
            changed['collision'] += 1
    out = Path(output_dir) / 'Meshes' / _rel(dest)
    if out.suffix.lower() != '.nif':
        raise ValueError("dest must be a .nif path relative to Meshes")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(buf))
    return {'source': origin, 'file': str(out), 'model_path': _rel(dest), 'changed': changed}


def search_models(output_dir, data_dir, query, limit=40):
    """Mesh paths (loose in output/Data, or in the BSAs) containing every word of the query."""
    words = [w.lower() for w in str(query).replace('\\', ' ').replace('/', ' ').split() if w]
    if not words:
        raise ValueError("give a search query")
    dirs = _dirs(output_dir, data_dir)
    names = set(am.archive_index(dirs, 'x.esp'))
    for d in dirs:
        base = d / 'Meshes'
        if base.is_dir():
            names.update('meshes\\' + str(p.relative_to(base)).lower() for p in base.rglob('*.nif'))
    hits = sorted(n for n in names if n.endswith('.nif') and all(w in n for w in words))
    return {'query': query, 'total': len(hits), 'models': [h[len('meshes\\'):] for h in hits[:limit]]}

"""Populate a generated worldspace: scatter trees, rocks and plants by terrain, and build a navmesh from the terrain."""
import math
import struct

import numpy as np

from esplib.record import GroupRecord, Record
from esplib.utils import FormID

from tools.cells.terrain_lod import QUADS, UNIT, VERTS, decode_vhgt, read_worldspace
from tools.cells.worldspace import perlin, smoothstep
from tools.core.plugin_edit import Target, resolve_target_path
from tools.npcs.npc_builder import Plan, fid_bytes

CELL = 4096.0
NAVM_MAGIC = 0xA5E9A03C
NAV_GRID = 8
BASE_KINDS = ['TREE', 'STAT', 'MSTT', 'FLOR']
BLOCK_CELL = 256.0

# One entry per layer, placed in this order; later layers keep clear of earlier ones by their radius.
# spacing: jittered grid step; chance: chance at a grid point; cluster 0..1: how much a noise field breaks it into
# patches; heights are in game units, slopes in degrees; snow_bases replace bases above snow_from.
DEFAULT_LAYERS = [
    {'name': 'boulders', 'bases': ['RockL01', 'RockL02', 'RockL03', 'RockL04', 'RockL05'],
     'snow_bases': ['RockL01Snow', 'RockL02Snow', 'RockL03Snow', 'RockL04Snow', 'RockL05Snow'], 'snow_from': 0.8,
     'spacing': 650, 'chance': 0.3, 'cluster': 0.6, 'min_height': 120, 'max_slope': 75, 'scale': (0.8, 1.6),
     'radius': 110, 'sink': 12, 'align': 0.75},
    {'name': 'rocks', 'bases': ['RockM01', 'RockM02', 'RockM03', 'RockS01', 'RockS02', 'RockS03'],
     'snow_bases': ['RockM01Snow', 'RockM02Snow', 'RockM03Snow', 'RockS01Snow', 'RockS02Snow', 'RockS03Snow'],
     'snow_from': 0.8, 'spacing': 280, 'chance': 0.35, 'cluster': 0.7, 'min_height': 120, 'max_slope': 70,
     'scale': (0.7, 1.5), 'radius': 50, 'sink': 6, 'align': 0.8},
    {'name': 'pines', 'bases': ['TreePineForest01', 'TreePineForest02', 'TreePineForest03', 'TreePineForest04',
                                 'TreePineForest05'],
     'snow_bases': ['TreePineForestSnow01', 'TreePineForestSnow02', 'TreePineForestSnow03', 'TreePineForestSnow04',
                    'TreePineForestSnow05'],
     'dead_bases': ['TreePineForest01Dead', 'TreePineForest02Dead', 'TreePineForest03Dead', 'TreePineForest04Dead',
                    'TreePineForest05Dead'],
     'dead_snow_bases': ['TreePineForestSnow01', 'TreePineForestSnow02Dead', 'TreePineForestSnow03Dead',
                         'TreePineForestSnow04Dead', 'TreePineForestSnow05Dead'],
     'snow_from': 0.7, 'spacing': 300, 'chance': 0.55, 'cluster': 0.45, 'vigor': True,
     'min_height': 280, 'max_height': 0.92, 'max_slope': 28, 'scale': (0.85, 1.3), 'radius': 110, 'sink': 5,
     'align': 0.12},
    {'name': 'aspens', 'bases': ['TreeAspen01', 'TreeAspen02', 'TreeAspen03', 'TreeAspen04', 'TreeAspen05',
                                  'TreeAspen06'],
     'spacing': 340, 'chance': 0.5, 'cluster': 0.5, 'vigor': True, 'min_height': 250, 'max_height': 0.5,
     'max_slope': 24, 'scale': (0.85, 1.25), 'radius': 100, 'sink': 5, 'align': 0.12},
    {'name': 'deadwood', 'bases': ['TreeDeadShrub'], 'snow_bases': ['TreeDeadShrubSnow'], 'snow_from': 0.7,
     'spacing': 260, 'chance': 0.2, 'cluster': 0.3, 'barren': True, 'min_height': 200, 'max_height': 0.95,
     'max_slope': 35, 'scale': (0.8, 1.3), 'radius': 40, 'sink': 3, 'align': 0.4},
    {'name': 'shrubs', 'bases': ['TreePineShrub01', 'TreePineShrub02', 'TreePineShrub03', 'TreeFallForestShrub01',
                                  'TreeFallForestShrub02', 'TreeFallForestFernCluster01', 'TreeFallForestFernCluster02',
                                  'TreeFallForestFernCluster03', 'TreeFallForestFernCluster04'],
     'snow_bases': ['TreePineShrub01Snow', 'TreePineShrub02Snow', 'TreePineShrub03Snow'], 'snow_from': 0.8,
     'spacing': 110, 'chance': 0.55, 'cluster': 0.8, 'vigor': True, 'min_height': 220, 'max_height': 0.95,
     'max_slope': 35, 'scale': (0.8, 1.3), 'radius': 30, 'sink': 3, 'align': 0.5},
    {'name': 'flowers', 'bases': ['TreeFloraMountainFlower01Blue', 'TreeFloraMountainFlower01Purple',
                                   'TreeFloraMountainFlower01Red', 'TreeFloraMountainFlower02Blue',
                                   'TreeFloraMountainFlower02Purple', 'TreeFloraMountainFlower02Red',
                                   'TreeFloraLavender01', 'TreeFloraSpikyGrass01', 'TreeFloraSpikyGrass02'],
     'spacing': 150, 'chance': 0.4, 'cluster': 0.95, 'vigor': True, 'min_height': 240, 'max_height': 0.85,
     'max_slope': 25, 'scale': (0.9, 1.3), 'radius': 20, 'sink': 2, 'align': 0.5},
]


def _max_id(group_or_plugin, own, found=None):
    """Highest object ID owned by the plugin, searching nested groups."""
    best = 0
    for r in (group_or_plugin.groups if hasattr(group_or_plugin, 'groups') else group_or_plugin.records):
        if isinstance(r, GroupRecord):
            best = max(best, _max_id(r, own))
        elif (r.form_id.value >> 24) == own:
            best = max(best, r.form_id.value & 0xFFFFFF)
    return best


def _world(plugin, worldspace):
    """(WRLD record, {(cx, cy): LAND}, {(cx, cy): temporary child group}, height grid, (x0, y0))."""
    lands = read_worldspace(plugin, worldspace)
    wrld = next(r for r in plugin.records if r.signature == 'WRLD' and (r.editor_id or '').lower() ==
                worldspace.lower())
    ids, temps = {}, {}

    def walk(group):
        for r in group.records:
            if isinstance(r, GroupRecord):
                if r.group_type == 6 and r.label in ids:
                    for t in r.records:
                        if isinstance(t, GroupRecord) and t.group_type == 9:
                            temps[ids[r.label]] = t
                else:
                    walk(r)
            elif r.signature == 'CELL':
                xclc = r.get_subrecord('XCLC')
                if xclc is not None:
                    ids[r.form_id.value] = struct.unpack_from('<ii', xclc.data)[:2]

    def find(group):
        for r in group.records:
            if isinstance(r, GroupRecord):
                if r.group_type == 1 and r.label == wrld.form_id.value:
                    walk(r)
                else:
                    find(r)

    for g in plugin.groups:
        find(g)
    x0, y0 = min(c[0] for c in lands), min(c[1] for c in lands)
    x1, y1 = max(c[0] for c in lands), max(c[1] for c in lands)
    heights = np.zeros(((y1 - y0 + 1) * QUADS + 1, (x1 - x0 + 1) * QUADS + 1))
    for (cx, cy), land in lands.items():
        vh = land.get_subrecord('VHGT')
        if vh is not None:
            r, c = (cy - y0) * QUADS, (cx - x0) * QUADS
            heights[r:r + VERTS, c:c + VERTS] = decode_vhgt(vh.data)
    missing = [c for c in lands if c not in temps]
    if missing:
        raise ValueError(f"cells without a child group: {missing[:5]}")
    return wrld, lands, temps, heights, (x0, y0)


def _sample(grid, x, y):
    """Bilinear sample of a vertex grid at world offsets x, y (units from the south-west corner)."""
    gx = np.clip(x / UNIT, 0, grid.shape[1] - 1.001)
    gy = np.clip(y / UNIT, 0, grid.shape[0] - 1.001)
    i, j = gx.astype(int), gy.astype(int)
    fx, fy = gx - i, gy - j
    return (grid[j, i] * (1 - fx) + grid[j, i + 1] * fx) * (1 - fy) + (grid[j + 1, i] * (1 - fx) + grid[j + 1, i + 1] * fx) * fy


def _slopes(heights):
    gy, gx = np.gradient(heights, UNIT)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def _health_field(heights, snow_line, rng):
    """0 (barren) .. 1 (lush): a noise field, lowered towards the snow line."""
    n = perlin(heights.shape, 22.0, np.random.default_rng(rng.integers(1 << 30)))
    return np.clip(smoothstep(n, -0.35, 0.35) - 0.3 * np.clip(heights / snow_line, 0, 1), 0, 1)


def _tilt(nx, ny, nz, amount):
    """REFR (rot_x, rot_y) that lean an object `amount` (0..1) of the way from upright to the terrain normal.

    Vanilla placements fit up = (-sin y, cos y * sin x, cos y * cos x) best, so x and y turn about world axes."""
    tx, ty, tz = amount * nx, amount * ny, (1 - amount) + amount * nz
    length = np.sqrt(tx * tx + ty * ty + tz * tz)
    tx, ty, tz = tx / length, ty / length, tz / length
    return np.arctan2(ty, tz), -np.arcsin(np.clip(tx, -1, 1))


def _place_layer(layer, names, heights, slopes, noise, rng, blocked, snow_line, health=None, normals=None):
    """Candidate (x, y, z, base name, scale, rot_x, rot_y, rot_z) tuples for one layer, honouring `blocked`."""
    h_world, w_world = (heights.shape[0] - 1) * UNIT, (heights.shape[1] - 1) * UNIT
    sp = float(layer['spacing'])
    gx, gy = np.meshgrid(np.arange(sp / 2, w_world, sp), np.arange(sp / 2, h_world, sp))
    px = gx + rng.uniform(-0.45, 0.45, gx.shape) * sp
    py = gy + rng.uniform(-0.45, 0.45, gy.shape) * sp
    px, py = np.clip(px, 0, w_world - 1), np.clip(py, 0, h_world - 1)
    h, s, n = _sample(heights, px, py), _sample(slopes, px, py), _sample(noise, px, py)
    hv = _sample(health, px, py) if health is not None else np.full(h.shape, 0.7)
    lo = layer.get('min_height', 120)
    hi = layer.get('max_height', 1e9)
    hi = hi * snow_line if hi <= 1.5 else hi
    cluster = layer.get('cluster', 0.0)
    prob = layer.get('chance', 0.5) * ((1 - cluster) + cluster * smoothstep(n, -0.05, 0.35))
    if layer.get('vigor'):
        prob = prob * (0.3 + 0.7 * hv)
    if layer.get('barren'):
        prob = prob * (1 - hv) ** 1.5
    keep = ((h >= lo) & (h <= hi) & (s >= layer.get('min_slope', 0)) & (s <= layer.get('max_slope', 90)) &
            (rng.random(h.shape) < prob))
    plain, snowy = layer['bases'], layer.get('snow_bases') or []
    dead, dead_snowy = layer.get('dead_bases') or [], layer.get('dead_snow_bases') or []
    snow_at = layer.get('snow_from', 0.8) * snow_line
    radius = float(layer.get('radius', 50))
    scale_lo, scale_hi = layer.get('scale', (0.9, 1.2))
    align = float(layer.get('align', 0.0))
    ngx = _sample(normals[0], px, py) if normals is not None else None
    ngy = _sample(normals[1], px, py) if normals is not None else None
    flat_hv, flat_px, flat_py = hv.ravel(), px.ravel(), py.ravel()
    out = []
    for k in np.flatnonzero(keep.ravel()):
        x, y, z = float(flat_px[k]), float(flat_py[k]), float(h.ravel()[k])
        key = (int(x // BLOCK_CELL), int(y // BLOCK_CELL))
        if any(math.hypot(x - ox, y - oy) < radius + orad for dx in (-1, 0, 1) for dy in (-1, 0, 1)
               for ox, oy, orad in blocked.get((key[0] + dx, key[1] + dy), ())):
            continue
        is_snowy = z >= snow_at
        dead_chance = min(max((0.55 - float(flat_hv[k])) / 0.45, 0.0), 1.0) ** 1.5 if dead else 0.0
        if dead and rng.random() < dead_chance:
            pool = dead_snowy if dead_snowy and is_snowy else dead
        else:
            pool = snowy if snowy and is_snowy else plain
        base = pool[int(rng.integers(len(pool)))]
        scale = float(rng.uniform(scale_lo, scale_hi))
        rx = ry = 0.0
        if align and ngx is not None:
            gxk, gyk = float(ngx.ravel()[k]), float(ngy.ravel()[k])
            nz = 1.0 / math.sqrt(1 + gxk * gxk + gyk * gyk)
            rx, ry = (float(v) for v in _tilt(-gxk * nz, -gyk * nz, nz, align))
        out.append((x, y, z - layer.get('sink', 4) * scale, base, scale, rx, ry, float(rng.uniform(0, 2 * math.pi))))
        blocked.setdefault(key, []).append((x, y, radius))
    return out



def scatter_objects(b, target_plugin, worldspace, seed=1, snow_line=2000.0, layers=None, density=1.0):
    """Place trees, rocks and plants over a generated worldspace by height, slope and a clustering noise field."""
    path = resolve_target_path(target_plugin, b.output_dir, b.data_dir, must_exist=True)
    target = Target(b.m, b.names, path, create=False)
    plugin = target.plugin
    wrld, lands, temps, heights, (x0, y0) = _world(plugin, worldspace)
    layers = layers if layers is not None else DEFAULT_LAYERS
    if not layers:
        raise ValueError("no layers to place")

    resolved, report, fids = [], {}, {}
    for layer in layers:
        names = (list(layer['bases']) + list(layer.get('snow_bases') or []) + list(layer.get('dead_bases') or []) +
                 list(layer.get('dead_snow_bases') or []))
        ok = {}
        for name in names:
            try:
                fid, _ = b.resolver.lookup(name, BASE_KINDS)
            except ValueError:
                continue
            ok[name] = fid
        bases = [n for n in layer['bases'] if n in ok]
        if not bases:
            report[layer.get('name', '?')] = {'placed': 0, 'skipped': 'no base records found'}
            continue
        snow = [n for n in layer.get('snow_bases') or [] if n in ok]
        resolved.append(dict(layer, bases=bases, snow_bases=snow,
                             dead_bases=[n for n in layer.get('dead_bases') or [] if n in ok],
                             dead_snow_bases=[n for n in layer.get('dead_snow_bases') or [] if n in ok],
                             chance=layer.get('chance', 0.5) * density))
        fids.update(ok)

    plan = Plan()
    plan.abs_ids.update(fids.values())
    b.target, b.plugin = target, plugin
    b.add_masters(plugin, plan)
    local = {name: b.local(fid) for name, fid in fids.items()}
    own = len(plugin.header.masters)

    # earlier scatter of the same bases is replaced so the tool can be re-run with another seed
    replaced = 0
    mine = set(local.values())
    for temp in temps.values():
        before = len(temp.records)
        temp.records[:] = [r for r in temp.records if isinstance(r, GroupRecord) or r.signature != 'REFR' or
                           not any(s.signature == 'NAME' and struct.unpack_from('<I', s.data)[0] in mine
                                   for s in r.subrecords)]
        replaced += before - len(temp.records)

    next_id = max(plugin.header.next_object_id, 0x800, _max_id(plugin, own) + 1)
    slopes = _slopes(heights)
    rng = np.random.default_rng(seed)
    health = _health_field(heights, snow_line, rng)
    normals = np.gradient(heights, UNIT)[::-1]  # (dz/dx, dz/dy)
    blocked = {}
    origin_x, origin_y = x0 * CELL, y0 * CELL
    placed_total = 0
    for layer in resolved:
        noise = perlin(heights.shape, layer.get('noise_scale', 14.0), np.random.default_rng(rng.integers(1 << 30)))
        items = _place_layer(layer, layer['bases'], heights, slopes, noise, rng, blocked, snow_line, health, normals)
        for x, y, z, base, scale, rot_x, rot_y, rot in items:
            wx, wy = origin_x + x, origin_y + y
            cell = (int(wx // CELL), int(wy // CELL))
            temp = temps.get(cell)
            if temp is None:
                continue
            ref = Record('REFR', FormID((own << 24) | next_id), 0)
            next_id += 1
            ref.add_subrecord('NAME', fid_bytes(local[base]))
            ref.add_subrecord('XSCL', struct.pack('<f', scale))
            ref.add_subrecord('DATA', struct.pack('<6f', wx, wy, z, rot_x, rot_y, rot))
            temp.records.append(ref)
            placed_total += 1
        report[layer.get('name', '?')] = {'placed': len(items), 'bases': layer['bases']}
    plugin.header.next_object_id = next_id
    target.save()
    return {'path': str(path), 'worldspace': worldspace, 'placed': placed_total, 'replaced_earlier': replaced,
            'layers': report,
            'note': "References are in each cell's temporary group. Run generate_worldspace_navmesh afterwards so "
                    "the navmesh avoids the larger objects; there is no object or tree LOD."}


def _object_blockers(b, plugin, temps):
    """Spatial hash of (x, y, radius) for placed rocks and full-size trees, read from each cell's REFRs."""
    masters = [m.lower() for m in plugin.header.masters]
    radius_of = {}
    blocked = {}
    for temp in temps.values():
        for r in temp.records:
            if isinstance(r, GroupRecord) or r.signature != 'REFR':
                continue
            name, data = r.get_subrecord('NAME'), r.get_subrecord('DATA')
            if name is None or data is None:
                continue
            raw = struct.unpack_from('<I', name.data)[0]
            if raw not in radius_of:
                radius_of[raw] = None
                idx = raw >> 24
                slot = b.m.slots.get(masters[idx]) if idx < len(masters) else None
                base = b.m.records.get((slot << 24) | (raw & 0xFFFFFF)) if slot is not None else None
                obnd = base.get_subrecord('OBND') if base is not None else None
                if obnd is not None and len(obnd.data) >= 12:
                    x1, y1, _, x2, y2, _ = struct.unpack_from('<6h', obnd.data)
                    width = max(abs(x2 - x1), abs(y2 - y1))
                    if base.signature == 'TREE':
                        radius_of[raw] = 40.0 if width >= 250 else None
                    elif base.signature in ('STAT', 'MSTT') and width >= 90:
                        radius_of[raw] = min(width * 0.4, 350.0)
            base_radius = radius_of[raw]
            if base_radius is None:
                continue
            x, y = struct.unpack_from('<2f', data.data)
            scale = struct.unpack_from('<f', r.get_subrecord('XSCL').data)[0] if r.get_subrecord('XSCL') else 1.0
            blocked.setdefault((int(x // BLOCK_CELL), int(y // BLOCK_CELL)), []).append((x, y, base_radius * scale))
    return blocked


def _blocked_at(blocked, x, y):
    key = (int(x // BLOCK_CELL), int(y // BLOCK_CELL))
    return any(math.hypot(x - ox, y - oy) < r for dx in (-1, 0, 1) for dy in (-1, 0, 1)
               for ox, oy, r in blocked.get((key[0] + dx, key[1] + dy), ()))


def _cell_mesh(heights, cx, cy, x0, y0, max_slope, water, blocked):
    """Walkable triangles of one cell as (vertex list, triangle list of vertex-coordinate triples (i, j))."""
    r0, c0 = (cy - y0) * QUADS, (cx - x0) * QUADS
    block = heights[r0:r0 + VERTS, c0:c0 + VERTS]
    ox, oy = cx * CELL, cy * CELL
    cos_max = math.cos(math.radians(max_slope))
    tris = []
    for j in range(QUADS):
        for i in range(QUADS):
            for corners in (((0, 0), (1, 0), (1, 1)), ((0, 0), (1, 1), (0, 1))):
                pts = [(i + di, j + dj) for di, dj in corners]
                p = [(ox + a * UNIT, oy + c * UNIT, float(block[c, a])) for a, c in pts]
                e1 = (p[1][0] - p[0][0], p[1][1] - p[0][1], p[1][2] - p[0][2])
                e2 = (p[2][0] - p[0][0], p[2][1] - p[0][1], p[2][2] - p[0][2])
                nx, ny = e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2]
                nz = e1[0] * e2[1] - e1[1] * e2[0]
                if nz / math.sqrt(nx * nx + ny * ny + nz * nz) < cos_max:
                    continue
                gx, gy, gz = (sum(q[k] for q in p) / 3 for k in range(3))
                if gz <= water or _blocked_at(blocked, gx, gy):
                    continue
                tris.append(pts)
    return block, tris


def _nvnm(wrld_id, cx, cy, block, tris, edge_values, flags, links):
    ox, oy = cx * CELL, cy * CELL
    index, verts = {}, []
    for pts in tris:
        for pt in pts:
            if pt not in index:
                index[pt] = len(verts)
                verts.append((ox + pt[0] * UNIT, oy + pt[1] * UNIT, float(block[pt[1], pt[0]])))
    d = bytearray(struct.pack('<IIIhh', 12, NAVM_MAGIC, wrld_id, cy, cx))
    d += struct.pack('<I', len(verts)) + b''.join(struct.pack('<3f', *v) for v in verts)
    d += struct.pack('<I', len(tris))
    for pts, ev, fl in zip(tris, edge_values, flags):
        d += struct.pack('<3H3hHH', index[pts[0]], index[pts[1]], index[pts[2]], *ev, 0x800 | fl, 0)
    d += struct.pack('<I', len(links)) + b''.join(struct.pack('<IIH', 0, nav, tri) for nav, tri in links)
    d += struct.pack('<II', 0, 0)  # no door triangles, no cover triangles
    zs = [v[2] for v in verts]
    size = CELL / NAV_GRID
    d += struct.pack('<I8f', NAV_GRID, size, size, ox, oy, min(zs) - 1, ox + CELL, oy + CELL, max(zs) + 1)
    buckets = [[] for _ in range(NAV_GRID * NAV_GRID)]
    for t, pts in enumerate(tris):
        xs, ys = [p[0] * UNIT for p in pts], [p[1] * UNIT for p in pts]
        for gy in range(int(min(ys) // size), min(int(max(ys) // size), NAV_GRID - 1) + 1):
            for gx in range(int(min(xs) // size), min(int(max(xs) // size), NAV_GRID - 1) + 1):
                buckets[gy * NAV_GRID + gx].append(t)
    for cell in buckets:
        d += struct.pack('<I', len(cell)) + struct.pack(f'<{len(cell)}H', *cell)
    return bytes(d)


def generate_navmesh(b, target_plugin, worldspace, max_slope=50.0, water_level=0.0, avoid_objects=True):
    """One NAVM per exterior cell from the terrain triangles, linked to its neighbours across cell borders."""
    path = resolve_target_path(target_plugin, b.output_dir, b.data_dir, must_exist=True)
    target = Target(b.m, b.names, path, create=False)
    plugin = target.plugin
    wrld, lands, temps, heights, (x0, y0) = _world(plugin, worldspace)
    own = len(plugin.header.masters)

    removed = 0
    for temp in temps.values():
        before = len(temp.records)
        temp.records[:] = [r for r in temp.records if isinstance(r, GroupRecord) or r.signature != 'NAVM']
        removed += before - len(temp.records)
    blocked = _object_blockers(b, plugin, temps) if avoid_objects else {}

    meshes, border = {}, {}
    for cell in sorted(lands):
        block, tris = _cell_mesh(heights, cell[0], cell[1], x0, y0, max_slope, water_level, blocked)
        if not tris:
            continue
        meshes[cell] = (block, tris)
        for t, pts in enumerate(tris):
            for k in range(3):
                a, c = pts[k], pts[(k + 1) % 3]
                if (a[0] == c[0] and a[0] in (0, QUADS)) or (a[1] == c[1] and a[1] in (0, QUADS)):
                    ga = (cell[0] * QUADS + a[0], cell[1] * QUADS + a[1])
                    gc = (cell[0] * QUADS + c[0], cell[1] * QUADS + c[1])
                    border.setdefault((min(ga, gc), max(ga, gc)), {})[cell] = t

    next_id = max(plugin.header.next_object_id, 0x800, _max_id(plugin, own) + 1)
    nav_ids = {}
    for cell in meshes:
        nav_ids[cell] = (own << 24) | next_id
        next_id += 1

    stats = {'navmeshes': 0, 'triangles': 0, 'links': 0}
    for cell, (block, tris) in meshes.items():
        inside = {}
        for t, pts in enumerate(tris):
            for k in range(3):
                a, c = pts[k], pts[(k + 1) % 3]
                inside.setdefault((min(a, c), max(a, c)), []).append(t)
        edge_values, flags, links = [], [], []
        for t, pts in enumerate(tris):
            ev, fl = [], 0
            for k in range(3):
                a, c = pts[k], pts[(k + 1) % 3]
                neighbours = [n for n in inside[(min(a, c), max(a, c))] if n != t]
                value = neighbours[0] if neighbours else -1
                if not neighbours:
                    ga = (cell[0] * QUADS + a[0], cell[1] * QUADS + a[1])
                    gc = (cell[0] * QUADS + c[0], cell[1] * QUADS + c[1])
                    other = [(oc, ot) for oc, ot in border.get((min(ga, gc), max(ga, gc)), {}).items() if oc != cell]
                    if other:
                        value, fl = len(links), fl | (1 << k)
                        links.append((nav_ids[other[0][0]], other[0][1]))
                ev.append(value)
            edge_values.append(ev)
            flags.append(fl)
        nav = Record('NAVM', FormID(nav_ids[cell]), 0)
        nav.add_subrecord('NVNM', _nvnm(wrld.form_id.value, cell[0], cell[1], block, tris, edge_values, flags, links))
        temp = temps[cell]
        at = next((i + 1 for i, r in enumerate(temp.records) if not isinstance(r, GroupRecord) and
                   r.signature == 'LAND'), 0)
        temp.records.insert(at, nav)
        stats['navmeshes'] += 1
        stats['triangles'] += len(tris)
        stats['links'] += len(links)
    plugin.header.next_object_id = next_id
    target.save()
    return {'path': str(path), 'worldspace': worldspace, 'replaced_earlier': removed,
            'cells_without_navmesh': len(lands) - len(meshes), **stats,
            'note': "Walkable terrain triangles (slope and water limited) with edges linked across cell borders, and "
                    "gaps around rocks and large trees. No NAVI record is written and nothing is verified in game: "
                    "check with `tcl`, `tgm` and `prid` on an NPC, or run the CK's Finalize if actors will not path."}

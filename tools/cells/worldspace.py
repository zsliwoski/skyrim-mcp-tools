"""Generate a new exterior worldspace (WRLD, exterior CELLs, LAND terrain) from a heightmap or Perlin noise."""
import re
import struct

import numpy as np

from esplib.record import GroupRecord, Record
from esplib.utils import FormID

from tools.core.plugin_edit import Target, resolve_target_path

CELL_UNITS = 4096
VERTS = 33
STEP = CELL_UNITS / (VERTS - 1)
HEIGHT_QUANTUM = 8.0
FLT_MAX = struct.pack('<I', 0x7F7FFFFF)
# Skyrim.esm records that every new worldspace points at
DEFAULT_CLIMATE = 0x00000812
DEFAULT_WATER = 0x00000018
LAND_TEXTURES = {'base': 'LFallForestGrass01', 'beach': 'LCoastBeach01', 'meadow': 'LFieldGrass01',
                 'dirt': 'LDirt01', 'tundra': 'LTundra01', 'rock': 'LRocks01NoRocks', 'snow': 'LSnow02'}


def z(text):
    return text.encode('cp1252') + b'\0'


def perlin(shape, scale, rng):
    """2D gradient noise in roughly [-1, 1]; `scale` is the lattice spacing in samples."""
    h, w = shape
    gh, gw = int(np.ceil(h / scale)) + 2, int(np.ceil(w / scale)) + 2
    ang = rng.uniform(0, 2 * np.pi, (gh, gw))
    gx, gy = np.cos(ang), np.sin(ang)
    ys, xs = np.mgrid[0:h, 0:w] / scale
    y0, x0 = ys.astype(int), xs.astype(int)
    fy, fx = ys - y0, xs - x0

    def dot(iy, ix, dy, dx):
        return gx[iy, ix] * dx + gy[iy, ix] * dy

    def fade(t):
        return t * t * t * (t * (t * 6 - 15) + 10)

    u, v = fade(fx), fade(fy)
    n00 = dot(y0, x0, fy, fx)
    n10 = dot(y0, x0 + 1, fy, fx - 1)
    n01 = dot(y0 + 1, x0, fy - 1, fx)
    n11 = dot(y0 + 1, x0 + 1, fy - 1, fx - 1)
    return (n00 * (1 - u) + n10 * u) * (1 - v) + (n01 * (1 - u) + n11 * u) * v


def noise_heightmap(cells_x, cells_y, seed=1, amplitude=6000.0, feature_cells=3.0, octaves=5, sea_level=0.0,
                    island=False):
    """Height field in game units with (32 * cells + 1) samples per axis. With `island` the edges fall to a flat sea floor."""
    rng = np.random.default_rng(seed)
    shape = ((VERTS - 1) * cells_y + 1, (VERTS - 1) * cells_x + 1)
    total = np.zeros(shape)
    norm = 0.0
    for o in range(octaves):
        weight = 0.5 ** o
        total += weight * perlin(shape, (VERTS - 1) * feature_cells / (2 ** o), rng)
        norm += weight
    total = (total / norm + 0.5) * amplitude
    if island:
        ys, xs = np.mgrid[0:shape[0], 0:shape[1]]
        dy = np.abs(ys / (shape[0] - 1) - 0.5) * 2
        dx = np.abs(xs / (shape[1] - 1) - 0.5) * 2
        edge = np.clip(np.maximum(dx, dy), 0, 1)
        mask = np.clip((edge - 0.55) / 0.45, 0, 1)
        mask = mask * mask * (3 - 2 * mask)
        total = total * (1 - mask) + (-1500.0 + sea_level) * mask
    return total


def load_heightmap(path, cells_x, cells_y, amplitude=6000.0, sea_level=0.0):
    """Grey-scale image (black = -amplitude/4 below sea level, white = amplitude) resampled to the vertex grid."""
    from PIL import Image
    shape = ((VERTS - 1) * cells_y + 1, (VERTS - 1) * cells_x + 1)
    img = Image.open(path).convert('F').resize((shape[1], shape[0]), Image.BILINEAR)
    arr = np.asarray(img, dtype=float)
    arr = (arr - arr.min()) / max(arr.max() - arr.min(), 1e-9)
    # image rows run north to south; the world grid runs south to north
    return np.flipud(arr) * amplitude * 1.25 - amplitude * 0.25 + sea_level


def encode_vhgt(block):
    """VHGT for one 33x33 block of heights already quantised to 8-unit steps (shared edges stay identical)."""
    q = np.rint(block / HEIGHT_QUANTUM).astype(np.int64)
    d = np.zeros((VERTS, VERTS), dtype=np.int64)
    d[:, 1:] = q[:, 1:] - q[:, :-1]
    d[1:, 0] = q[1:, 0] - q[:-1, 0]
    if np.abs(d).max() > 127:
        raise ValueError("terrain too steep for the VHGT encoding (more than 1016 units between adjacent vertices); "
                         "lower the amplitude or feature size")
    return struct.pack('<f', float(q[0, 0])) + d.astype(np.int8).tobytes() + b'\0\0\0'


def encode_normals(heights, y0, x0):
    """VNML for a cell, from central differences over the whole field so neighbouring cells shade seamlessly."""
    gy, gx = np.gradient(heights, STEP)
    nx, ny, nz = -gx, -gy, np.ones_like(gx)
    length = np.sqrt(nx * nx + ny * ny + nz * nz)
    out = np.stack([nx / length, ny / length, nz / length], axis=-1)[y0:y0 + VERTS, x0:x0 + VERTS]
    return np.rint(out * 127).astype(np.int8).tobytes(), np.sqrt(gx * gx + gy * gy)[y0:y0 + VERTS, x0:x0 + VERTS]


def smoothstep(x, lo, hi):
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def texture_fields(heights, snow_line, beach_height, seed=1):
    """Whole-world opacity grids per layer, driven by height, slope, curvature and seeded noise.

    Computed over the full field so layers stay continuous across cell borders."""
    gy, gx = np.gradient(heights, STEP)
    slope = np.sqrt(gx * gx + gy * gy)
    # curvature: positive on ridges and shoulders (convex), negative in hollows (concave)
    lap = (np.roll(heights, 1, 0) + np.roll(heights, -1, 0) + np.roll(heights, 1, 1) + np.roll(heights, -1, 1)
           - 4 * heights) / (STEP * STEP)
    lap[0, :] = lap[-1, :] = 0
    lap[:, 0] = lap[:, -1] = 0
    scale = max(np.percentile(np.abs(lap), 95), 1e-9)
    convex = np.clip(-lap / scale, -1, 1)
    rng = np.random.default_rng(seed + 1000)
    shape = heights.shape
    fine = perlin(shape, 12.0, rng)
    broad = perlin(shape, 48.0, rng)
    patch = np.clip(broad * 1.8 + fine * 0.6 + 0.5, 0, 1)
    speckle = np.clip(fine * 1.5 + 0.5, 0, 1)

    rock = smoothstep(slope + 0.18 * np.clip(convex, 0, 1) + 0.08 * (fine - 0.0), 0.40, 0.75)
    beach = smoothstep(beach_height - heights, 0, beach_height * 0.5 + 1) * (1 - rock)
    snow_n = heights + 0.12 * snow_line * fine
    snow = smoothstep(snow_n, snow_line, snow_line * 1.25 + 1) * (1 - 0.7 * rock)
    tundra = smoothstep(heights, snow_line * 0.55, snow_line * 0.8) * (1 - snow) * (1 - rock)
    # dirt collects in hollows and wears through on exposed shoulders, broken up by noise
    dirt = np.clip(0.55 * np.clip(-convex, 0, 1) + 0.45 * np.clip(convex, 0, 1) * (1 - rock) + 0.5 * (speckle - 0.5) * 2
                   - 0.25, 0, 1)
    dirt = smoothstep(dirt, 0.15, 0.7) * (1 - rock) * (1 - snow) * (1 - beach)
    meadow = smoothstep(patch, 0.45, 0.65) * (1 - rock) * (1 - snow) * (1 - tundra) * (1 - beach)
    return {'beach': beach, 'meadow': meadow, 'dirt': dirt, 'tundra': tundra, 'rock': rock, 'snow': snow}


def land_subrecords(heights, cx, cy, ltex, fields):
    y0, x0 = cy * (VERTS - 1), cx * (VERTS - 1)
    block = heights[y0:y0 + VERTS, x0:x0 + VERTS]
    normals, _ = encode_normals(heights, y0, x0)
    subs = [('DATA', struct.pack('<I', 0x1F)), ('VNML', normals), ('VHGT', encode_vhgt(block)),
            ('VCLR', b'\xff' * (VERTS * VERTS * 3))]
    layers = [(name, grid[y0:y0 + VERTS, x0:x0 + VERTS]) for name, grid in fields.items()]
    for quadrant in range(4):
        qy, qx = (quadrant // 2) * 16, (quadrant % 2) * 16
        subs.append(('BTXT', struct.pack('<IBBh', ltex['base'], quadrant, 0, -1)))
        layer_no = 0
        for name, grid in layers:
            sub = grid[qy:qy + 17, qx:qx + 17]
            if sub.max() < 0.05:
                continue
            subs.append(('ATXT', struct.pack('<IBBH', ltex[name], quadrant, 0, layer_no)))
            entries = b''.join(struct.pack('<HHf', int(py * 17 + px), 0, float(sub[py, px]))
                               for py in range(17) for px in range(17) if sub[py, px] >= 0.02)
            subs.append(('VTXT', entries))
            layer_no += 1
    return subs


def block_label(x, y):
    return ((x & 0xFFFF) << 16) | (y & 0xFFFF)


def find_group(parent, gtype, label):
    group = next((g for g in parent.records if isinstance(g, GroupRecord) and g.group_type == gtype
                  and g.label == label), None)
    if group is None:
        group = GroupRecord(gtype, label)
        parent.records.append(group)
    return group


def resolve_textures(b):
    wanted = {v.lower(): k for k, v in LAND_TEXTURES.items()}
    found = {}
    for rec in b.m.records.values():
        if rec.signature == 'LTEX' and (rec.editor_id or '').lower() in wanted:
            found[wanted[rec.editor_id.lower()]] = rec.form_id.value
    missing = set(LAND_TEXTURES) - set(found)
    if missing:
        raise ValueError(f"landscape textures not found in the loaded masters: "
                         f"{', '.join(LAND_TEXTURES[m] for m in sorted(missing))}")
    return found


def create_worldspace(b, target_plugin, editor_id, name, cells_x=8, cells_y=None, seed=1, amplitude=6000.0,
                      feature_cells=3.0, heightmap=None, island=False, snow_line=4200.0, climate=None,
                      water=None, base_height=0.0):
    """Add a new exterior worldspace with generated terrain to target_plugin (created if it does not exist)."""
    cells_y = cells_y or cells_x
    if not re.fullmatch(r'[A-Za-z0-9_]+', editor_id or ''):
        raise ValueError("editor_id may contain only letters, digits and underscores")
    if not (1 <= cells_x <= 64 and 1 <= cells_y <= 64):
        raise ValueError("cells_x and cells_y must be between 1 and 64")
    path = resolve_target_path(target_plugin, b.output_dir, b.data_dir)
    target = Target(b.m, b.names, path, create=True)
    plugin = target.plugin
    target.ensure_master('Skyrim.esm')
    low = editor_id.lower()
    if any((r.editor_id or '').lower() == low for r in b.m.records.values()) or \
            any((r.editor_id or '').lower() == low for r in plugin.records):
        raise ValueError(f"editor_id {editor_id!r} already exists")
    ltex = resolve_textures(b)
    own = len(plugin.header.masters)
    existing = [r.form_id.value & 0xFFFFFF for r in plugin.records if (r.form_id.value >> 24) == own]
    counter = {'n': max([plugin.header.next_object_id, 0x800] + [u + 1 for u in existing])}

    def next_id():
        counter['n'] += 1
        return (own << 24) | (counter['n'] - 1)

    heights = load_heightmap(heightmap, cells_x, cells_y, amplitude) if heightmap else \
        noise_heightmap(cells_x, cells_y, seed, amplitude, feature_cells, island=island)
    heights = np.rint((heights + base_height) / HEIGHT_QUANTUM) * HEIGHT_QUANTUM

    wrld = Record('WRLD', FormID(next_id()), 0)
    persistent = Record('CELL', FormID(next_id()), 0)
    add = wrld.add_subrecord
    add('EDID', z(editor_id))
    add('FULL', z(name))
    add('CNAM', struct.pack('<I', climate if climate is not None else DEFAULT_CLIMATE))
    add('NAM2', struct.pack('<I', water if water is not None else DEFAULT_WATER))
    add('NAM3', struct.pack('<I', water if water is not None else DEFAULT_WATER))
    add('NAM4', struct.pack('<f', 0.0))
    add('DNAM', struct.pack('<ff', -2048.0, 0.0))
    add('MNAM', struct.pack('<iihhhhfff', 0, 0, 0, cells_y - 1, cells_x - 1, 0, 50000.0, 80000.0, 50.0))
    add('ONAM', struct.pack('<ffff', 1.0, 0.0, 0.0, 0.0))
    add('NAMA', struct.pack('<f', 1.0))
    add('DATA', b'\x00')
    add('NAM0', struct.pack('<ff', 0.0, 0.0))
    add('NAM9', struct.pack('<ff', cells_x * float(CELL_UNITS), cells_y * float(CELL_UNITS)))

    persistent.add_subrecord('DATA', struct.pack('<H', 0x0002))
    persistent.add_subrecord('XCLC', struct.pack('<iiI', 0, 0, 0))
    persistent.add_subrecord('LTMP', struct.pack('<I', 0))
    persistent.add_subrecord('XCLW', struct.pack('<I', 0xCF000000))

    children = GroupRecord(1, wrld.form_id.value)
    children.records.append(persistent)
    pgroup = GroupRecord(6, persistent.form_id.value)
    pgroup.records.append(GroupRecord(8, persistent.form_id.value))
    children.records.append(pgroup)

    fields = texture_fields(heights, snow_line, 200.0, seed)
    for cy in range(cells_y):
        for cx in range(cells_x):
            cell = Record('CELL', FormID(next_id()), 0)
            cell.add_subrecord('DATA', struct.pack('<H', 0x0002))
            cell.add_subrecord('XCLC', struct.pack('<iiI', cx, cy, 0))
            cell.add_subrecord('LTMP', struct.pack('<I', 0))
            y0, x0 = cy * (VERTS - 1), cx * (VERTS - 1)
            wet = heights[y0:y0 + VERTS, x0:x0 + VERTS].min() < 0
            cell.add_subrecord('XCLW', struct.pack('<f', 0.0) if wet else FLT_MAX)
            land = Record('LAND', FormID(next_id()), 0)
            for sig, data in land_subrecords(heights, cx, cy, ltex, fields):
                land.add_subrecord(sig, data)
            block = find_group(children, 4, block_label(cx // 32, cy // 32))
            sub = find_group(block, 5, block_label(cx // 8, cy // 8))
            sub.records.append(cell)
            holder = GroupRecord(6, cell.form_id.value)
            temp = GroupRecord(9, cell.form_id.value)
            temp.records.append(land)
            holder.records.append(temp)
            sub.records.append(holder)

    top = next((g for g in plugin.groups if g.group_type == 0 and g.label == 'WRLD'), None)
    if top is None:
        top = GroupRecord(0, 'WRLD')
        plugin.groups.append(top)
    top.records.extend([wrld, children])
    plugin.header.next_object_id = counter['n']
    target.save()
    return {'path': str(path), 'created': {'type': 'WRLD', 'editor_id': editor_id, 'name': name,
                                          'form_id': f"{wrld.form_id.value:08X}", 'cells': cells_x * cells_y,
                                          'size_cells': [cells_x, cells_y],
                                          'height_range': [float(heights.min()), float(heights.max())]},
            'masters': list(plugin.header.masters),
            'note': f"In game use: cow {editor_id} 0 0 (cell coordinates run 0..{cells_x - 1}, 0..{cells_y - 1}). "
                    "No LOD, navmesh or region data is generated."}

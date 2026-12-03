"""Read-only helpers for worldspace work: decode vanilla binary assets, list landscape textures, render a worldspace."""
import struct
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from esplib import Plugin
from esplib.bsa import BsaReader
from esplib.record import GroupRecord

from tools.cells.terrain_lod import UNIT, TextureColors, build_fields
from tools.cells.world_features import _slopes, _world
from tools.core.plugin_edit import resolve_target_path


def read_game_file(output_dir, data_dir, rel):
    """(bytes, origin) of a Data-relative file from the output folder, loose Data, or the Data BSAs."""
    rel = str(rel).replace('/', '\\').lstrip('\\')
    for root in (Path(output_dir), Path(data_dir)):
        f = root / rel
        if f.is_file():
            return f.read_bytes(), str(f)
    key = rel.lower()
    for bsa in sorted(Path(data_dir).glob('*.bsa')):
        try:
            with BsaReader(str(bsa)) as r:
                if r.has_file(key):
                    return r.read_file(key), f"{bsa.name} :: {key}"
        except Exception:  # noqa: BLE001
            continue
    raise FileNotFoundError(f"not found in output, Data or any BSA: {rel}")


def _words(data, start, limit):
    """Annotated dwords: offset, hex, float (when it looks like one) as a compact list of strings."""
    out = []
    for off in range(start, min(len(data) - 3, start + limit * 4), 4):
        u = struct.unpack_from('<I', data, off)[0]
        f = struct.unpack_from('<f', data, off)[0]
        shown = f"{f:.4g}" if f == f and 1e-6 < abs(f) < 1e7 else ''
        out.append(f"{off}: {u:#010x} {u}" + (f"  ~{shown}" if shown else ''))
    return out


def _decode_btt(data):
    count = struct.unpack_from('<I', data, 0)[0]
    off, groups = 4, []
    for _ in range(count):
        typ, n = struct.unpack_from('<II', data, off)
        off += 8
        inst = [struct.unpack_from('<5fIII', data, off + 32 * i) for i in range(n)]
        off += 32 * n
        groups.append({'type': typ, 'count': n,
                       'first': [dict(zip(('x', 'y', 'z', 'rot_z', 'scale', 'ref', 'u1', 'u2'), i)) for i in inst[:2]]})
    return {'format': 'BTT tree LOD chunk: u32 types, per type (u32 type, u32 count, 32-byte instances '
                      '<x y z rot scale ref(form id) u32 u32>)',
            'types': groups, 'parsed_bytes': off, 'size': len(data), 'complete': off == len(data)}


def _decode_lst(data):
    n = struct.unpack_from('<I', data, 0)[0]
    return {'format': 'LST tree LOD type list: u32 count, 32-byte entries <u32 type, 6 floats (atlas uv rect and '
                      'size), u32>',
            'entries': [struct.unpack_from('<I6fI', data, 4 + 32 * i) for i in range(n)],
            'complete': 4 + 32 * n == len(data)}


def _decode_dds(data):
    h, w, mips = struct.unpack_from('<III', data, 12)[0], struct.unpack_from('<I', data, 16)[0], \
        struct.unpack_from('<I', data, 28)[0]
    return {'format': 'DDS', 'width': w, 'height': h, 'mips': mips, 'fourcc': data[84:88].decode('latin1').strip('\0'),
            'size': len(data)}


def inspect_asset(output_dir, data_dir, source, words=64, offset=0):
    """Decode a game or output file. .btt, .lst, .lod and .dds are parsed; anything else gets an annotated dword dump."""
    data, origin = read_game_file(output_dir, data_dir, source)
    ext = Path(str(source)).suffix.lower()
    info = {'source': origin, 'size': len(data)}
    try:
        if ext == '.btt':
            info.update(_decode_btt(data))
        elif ext == '.lst':
            info.update(_decode_lst(data))
        elif ext == '.lod' and len(data) == 16:
            sx, sy, size, lo, hi = struct.unpack('<hhIII', data)
            info.update({'format': 'LODSettings .lod', 'sw_cell': [sx, sy], 'size_cells': size, 'lowest_level': lo,
                         'highest_level': hi})
        elif ext == '.dds' and data[:4] == b'DDS ':
            info.update(_decode_dds(data))
    except (struct.error, IndexError) as e:
        info['decode_error'] = f"{type(e).__name__}: {e}"
    if 'format' not in info or 'decode_error' in info:
        info['dwords'] = _words(data, offset, words)
    return info


def list_landscape_textures(builder, query=None, grass_only=False, limit=100):
    """LTEX records: editor ID, form ID, diffuse path and the number of grass records (GNAM) it grows."""
    out = []
    for rec in builder.m.records.values():
        if rec.signature != 'LTEX':
            continue
        eid = rec.editor_id or ''
        if query and query.lower() not in eid.lower():
            continue
        grass = sum(1 for s in rec.subrecords if s.signature == 'GNAM')
        if grass_only and not grass:
            continue
        tnam = rec.get_subrecord('TNAM')
        out.append({'editor_id': eid, 'form_id': f"{rec.form_id.value:08X}", 'grass': grass,
                    'has_grass_list': bool(grass), 'texture_set': f"{struct.unpack_from('<I', tnam.data)[0]:08X}"
                    if tnam is not None and len(tnam.data) >= 4 else None})
    out.sort(key=lambda r: r['editor_id'].lower())
    return out[:limit]


CATEGORY_COLORS = {'tree': (30, 140, 40), 'dead': (150, 90, 40), 'rock': (200, 200, 200), 'plant': (230, 220, 60)}


def _categorise(builder, plugin, raw, cache):
    if raw not in cache:
        masters = [m.lower() for m in plugin.header.masters]
        idx = raw >> 24
        slot = builder.m.slots.get(masters[idx]) if idx < len(masters) else None
        base = builder.m.records.get((slot << 24) | (raw & 0xFFFFFF)) if slot is not None else None
        eid = (base.editor_id or '') if base is not None else ''
        if base is None:
            cache[raw] = (None, eid)
        elif 'dead' in eid.lower():
            cache[raw] = ('dead', eid)
        elif base.signature == 'TREE':
            obnd = base.get_subrecord('OBND')
            wide = obnd is not None and len(obnd.data) >= 12 and \
                max(abs(v) for v in struct.unpack_from('<6h', obnd.data)) >= 250
            cache[raw] = ('tree' if wide else 'plant', eid)
        elif eid.lower().startswith('rock'):
            cache[raw] = ('rock', eid)
        else:
            cache[raw] = ('plant', eid)
    return cache[raw]


def render_worldspace(builder, target_plugin, worldspace, out=None, scale=4, textures=True, objects=True):
    """Top-down PNG (north up): hillshaded landscape colours, water, and object dots. Returns stats for checking it."""
    path = resolve_target_path(target_plugin, builder.output_dir, builder.data_dir, must_exist=True)
    plugin = Plugin.load(str(path))
    _, lands, temps, heights, (x0, y0) = _world(plugin, worldspace)
    if textures:
        tex = TextureColors(plugin, builder.data_dir)
        try:
            _, colors, _, _ = build_fields(lands, tex)
        finally:
            tex.close()
    else:
        colors = np.tile(np.array([110.0, 105.0, 90.0]), heights.shape + (1,))
    gy, gx = np.gradient(heights, UNIT)
    shade = np.clip(0.75 + 0.9 * (-gx * 0.7 + -gy * 0.7) / np.sqrt(1 + gx * gx + gy * gy), 0.35, 1.3)
    img = np.clip(colors * 1.6 * shade[..., None], 0, 255)
    water = heights < 0
    img[water] = img[water] * 0.4 + np.array([30, 70, 130]) * 0.6
    img = img[::-1]  # north up
    img = np.repeat(np.repeat(img, scale, axis=0), scale, axis=1).astype(np.uint8)
    counts, cache, slope_bands = Counter(), {}, Counter()
    slopes = _slopes(heights)
    if objects:
        h_px = img.shape[0]
        cell_x0, cell_y0 = x0 * 4096.0, y0 * 4096.0
        for temp in temps.values():
            for r in temp.records:
                if isinstance(r, GroupRecord) or r.signature != 'REFR':
                    continue
                name, data = r.get_subrecord('NAME'), r.get_subrecord('DATA')
                if name is None or data is None:
                    continue
                cat, eid = _categorise(builder, plugin, struct.unpack_from('<I', name.data)[0], cache)
                if cat is None:
                    continue
                x, y = struct.unpack_from('<2f', data.data)
                counts[cat] += 1
                gxv, gyv = int((x - cell_x0) / UNIT), int((y - cell_y0) / UNIT)
                gxv, gyv = min(gxv, slopes.shape[1] - 1), min(gyv, slopes.shape[0] - 1)
                slope_bands[(cat, int(slopes[gyv, gxv] // 10) * 10)] += 1
                px = int((x - cell_x0) / UNIT * scale)
                py = h_px - 1 - int((y - cell_y0) / UNIT * scale)
                if 0 <= px < img.shape[1] and 0 <= py < h_px:
                    img[py, px] = CATEGORY_COLORS[cat]
    out = Path(out) if out else Path(builder.output_dir) / f"{worldspace}_preview.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img).save(out)
    return {'png': str(out), 'size': [img.shape[1], img.shape[0]], 'cells': len(lands),
            'height_min': round(float(heights.min())), 'height_max': round(float(heights.max())),
            'water_fraction': round(float(water.mean()), 3), 'objects': dict(counts),
            'object_slope_bands': {f"{c}@{b}-{b + 10}deg": n for (c, b), n in sorted(slope_bands.items())},
            'legend': {k: f"rgb{v}" for k, v in CATEGORY_COLORS.items()}}

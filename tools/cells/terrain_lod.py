"""Generate terrain LOD (BTR meshes, diffuse/normal DDS and the LODSettings .lod) for a worldspace in a plugin.

Heights and texture blending are read back from the plugin's own LAND records, so it works for any worldspace
whose cells are in that plugin (create_worldspace output or hand-built). Object and tree LOD are not produced.
"""
import io
import struct
from pathlib import Path

import numpy as np
from PIL import Image

from esplib import Plugin
from esplib.bsa import BsaReader
from esplib.record import GroupRecord

from tools.core.plugin_edit import resolve_target_path

LEVELS = (4, 8, 16, 32)
VERTS = 33
QUADS = 32
UNIT = 128.0  # world units between LAND vertices
TEX = 256
GRID = 129  # vertices per axis in a chunk mesh
FALLBACK_COLOR = (110, 105, 90)
# average landscape texture colours come out about half as bright as vanilla LOD diffuse maps
COLOR_GAIN = 2.0

# Header, root node, shader property and footer of a vanilla single-shape terrain chunk (Skyrim SE NIF 20.2.0.7)
_PREFIX = bytes.fromhex(
    '47616d656272796f2046696c6520466f726d61742c2056657273696f6e2032302e322e302e370a07000214010c0000000600000064000000'
    '01000100010006001000000042534d756c7469426f756e644e6f64650a000000425354726953686170651800000042534c69676874696e67'
    '53686164657250726f7065727479120000004253536861646572546578747572655365740c00000042534d756c7469426f756e641000000042'
    '534d756c7469426f756e6441414242000001000200030004000500')
_SUFFIX = bytes.fromhex('0200000005000000050000006368756e6b040000006c616e6400000000')
_ROOT = bytes.fromhex(
    '0000000000000000ffffffff0e0000000000000000000000000000000000803f0000000000000000000000000000803f000000000000000000'
    '0000000000803f0000803fffffffff0100000001000000000000000400000001000000')
_SHADER = bytes.fromhex(
    '12000000ffffffff00000000ffffffff001040800300000000000000000000000000803f0000803f030000000000000000000000000000000'
    '000803f000000000000803f000000000000803f0000803f0000803f0000803f0000803f0000000000000000')
_MULTIBOUND = bytes.fromhex('05000000')
_FOOTER = bytes.fromhex('0100000000000000')
_VERTEX_DESC = 0x300000000405  # 20 byte vertices: float3 position, 4 spare bytes, half2 UV


def decode_vhgt(data):
    """33x33 heights in game units, row 0 = south."""
    offset = struct.unpack_from('<f', data, 0)[0]
    d = np.frombuffer(data[4:4 + VERTS * VERTS], dtype=np.int8).astype(np.float64).reshape(VERTS, VERTS)
    col0 = np.cumsum(d[:, 0])
    h = np.cumsum(np.concatenate([np.zeros((VERTS, 1)), d[:, 1:]], axis=1), axis=1) + col0[:, None]
    return (h + offset) * 8.0


def _walk(group, visit):
    for r in group.records:
        if isinstance(r, GroupRecord):
            visit(r)
            _walk(r, visit)


def read_worldspace(plugin, editor_id):
    """{(cell x, cell y): LAND record} for the worldspace `editor_id` in a loaded plugin."""
    wrld = next((r for r in plugin.records if r.signature == 'WRLD' and (r.editor_id or '').lower() ==
                 editor_id.lower()), None)
    if wrld is None:
        raise ValueError(f"worldspace {editor_id!r} not found in {plugin.file_path.name}")
    cells, lands = {}, {}
    wid = wrld.form_id.value

    def collect(group):
        for r in group.records:
            if isinstance(r, GroupRecord):
                if r.group_type == 9:
                    for item in r.records:
                        if getattr(item, 'signature', None) == 'LAND':
                            lands[r.label] = item
                collect(r)
            elif r.signature == 'CELL':
                xclc = r.get_subrecord('XCLC')
                if xclc is not None:
                    cells[r.form_id.value] = struct.unpack_from('<ii', xclc.data)

    def find(group):
        for r in group.records:
            if isinstance(r, GroupRecord):
                if r.group_type == 1 and r.label == wid:
                    collect(r)
                else:
                    find(r)

    for g in plugin.groups:
        find(g)
    out = {cells[cid]: land for cid, land in lands.items() if cid in cells}
    if not out:
        raise ValueError(f"worldspace {editor_id!r} has no exterior cells with LAND records")
    return out


class TextureColors:
    """Average colour of landscape textures, resolved from LTEX -> TXST -> the DDS in loose files or BSAs."""

    def __init__(self, plugin, data_dir):
        self.plugin = plugin
        self.data_dir = Path(data_dir) if data_dir else None
        self.sources = {}
        self.colors = {}
        self.archives = None
        self.missing = set()

    def _source(self, name):
        if name not in self.sources:
            path = self.data_dir / name if self.data_dir else None
            if path is None or not path.is_file():
                self.sources[name] = None
            else:
                src = Plugin.load_cached(str(path), only_signatures={'LTEX', 'TXST'})
                self.sources[name] = (src, {r.form_id.value & 0xFFFFFF: r for r in src.records})
        return self.sources[name]

    def _lookup(self, owner, fid, signature):
        masters = list(owner.header.masters)
        idx, local = fid >> 24, fid & 0xFFFFFF
        if idx < len(masters):
            src = self._source(masters[idx])
        else:
            src = (owner, {r.form_id.value & 0xFFFFFF: r for r in owner.records})
        if src is None:
            return None, None
        rec = src[1].get(local)
        return (src[0], rec) if rec is not None and rec.signature == signature else (None, None)

    def _archives(self):
        if self.archives is None:
            self.archives = []
            if self.data_dir and self.data_dir.is_dir():
                for bsa in sorted(self.data_dir.glob('*Textures*.bsa')):
                    try:
                        reader = BsaReader(bsa)
                        reader.open()
                        self.archives.append(reader)
                    except Exception:
                        pass
        return self.archives

    def _read(self, rel):
        rel = rel.replace('/', '\\').lstrip('\\')
        if not rel.lower().startswith('textures\\'):
            rel = 'textures\\' + rel
        if self.data_dir:
            loose = self.data_dir / rel.replace('\\', '/')
            if loose.is_file():
                return loose.read_bytes()
        for reader in self._archives():
            if reader.has_file(rel.lower()):
                return reader.read_file(rel.lower())
        return None

    def color(self, ltex_id):
        if ltex_id in self.colors:
            return self.colors[ltex_id]
        rgb = FALLBACK_COLOR
        owner, ltex = self._lookup(self.plugin, ltex_id, 'LTEX')
        if ltex is not None:
            tnam = ltex.get_subrecord('TNAM')
            if tnam is not None:
                src, txst = self._lookup(owner, struct.unpack_from('<I', tnam.data)[0], 'TXST')
                tx00 = txst.get_subrecord('TX00') if txst is not None else None
                if tx00 is not None:
                    path = bytes(tx00.data).split(b'\0')[0].decode('cp1252')
                    data = self._read(path)
                    try:
                        img = Image.open(io.BytesIO(data)).convert('RGB')
                        rgb = tuple(float(v) for v in np.asarray(img, dtype=float).reshape(-1, 3).mean(0))
                    except Exception:
                        self.missing.add(path)
                    if data is None:
                        self.missing.add(path)
        self.colors[ltex_id] = rgb
        return rgb

    def close(self):
        for reader in self.archives or []:
            reader.close()


def _cell_colors(land, textures):
    """17x17-per-quadrant blend of the cell's base and additional textures as a 33x33x3 float array."""
    out = np.tile(np.array(FALLBACK_COLOR, dtype=float), (VERTS, VERTS, 1))
    base = {}
    layers = {q: [] for q in range(4)}
    pending = None
    for sub in land.subrecords:
        if sub.signature == 'BTXT':
            fid, quad = struct.unpack_from('<IB', sub.data)
            base[quad] = fid
        elif sub.signature == 'ATXT':
            fid, quad = struct.unpack_from('<IB', sub.data)
            pending = (fid, quad)
        elif sub.signature == 'VTXT' and pending is not None:
            n = len(sub.data) // 8
            entries = [struct.unpack_from('<HHf', sub.data, i * 8) for i in range(n)]
            layers[pending[1]].append((pending[0], entries))
            pending = None
    for quad in range(4):
        qy, qx = (quad // 2) * 16, (quad % 2) * 16
        block = np.tile(np.array(textures.color(base[quad]) if quad in base else FALLBACK_COLOR, dtype=float),
                        (17, 17, 1))
        for fid, entries in layers[quad]:
            colour = np.array(textures.color(fid), dtype=float)
            for pos, _, opacity in entries:
                y, x = divmod(pos, 17)
                if y < 17:
                    block[y, x] = block[y, x] * (1 - opacity) + colour * opacity
        out[qy:qy + 17, qx:qx + 17] = block
    return out


def build_fields(lands, textures):
    """World height grid, colour grid and the minimum cell: arrays are indexed [y vertex, x vertex], south-west first."""
    xs = [c[0] for c in lands]
    ys = [c[1] for c in lands]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    shape = ((y1 - y0 + 1) * QUADS + 1, (x1 - x0 + 1) * QUADS + 1)
    heights = np.zeros(shape)
    colors = np.tile(np.array(FALLBACK_COLOR, dtype=float), shape + (1,))
    have = np.zeros(shape, dtype=bool)
    for (cx, cy), land in lands.items():
        vh = land.get_subrecord('VHGT')
        if vh is None:
            continue
        r, c = (cy - y0) * QUADS, (cx - x0) * QUADS
        heights[r:r + VERTS, c:c + VERTS] = decode_vhgt(vh.data)
        colors[r:r + VERTS, c:c + VERTS] = _cell_colors(land, textures)
        have[r:r + VERTS, c:c + VERTS] = True
    return heights, colors, have, (x0, y0)


def _normals(heights):
    gy, gx = np.gradient(heights, UNIT)
    n = np.stack([-gx, -gy, np.ones_like(gx)], axis=-1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def _resize(arr, size):
    chans = [np.asarray(Image.fromarray(arr[..., i].astype('f4'), 'F').resize((size, size), Image.BILINEAR))
             for i in range(arr.shape[-1])]
    return np.stack(chans, axis=-1)


def dds_bgrx(rgb):
    """Uncompressed 32-bit DDS with a full mip chain down to 2x2, from a square uint8 RGB image (row 0 = north)."""
    img = Image.fromarray(rgb, 'RGB')
    size = img.width
    levels = []
    while size >= 2:
        level = np.asarray(img.resize((size, size), Image.BOX if size < img.width else Image.NEAREST))
        bgrx = np.zeros((size, size, 4), dtype=np.uint8)
        bgrx[..., 0], bgrx[..., 1], bgrx[..., 2] = level[..., 2], level[..., 1], level[..., 0]
        levels.append(bgrx.tobytes())
        size //= 2
    header = (b'DDS ' + struct.pack('<7I', 124, 0x2100F, img.height, img.width, img.width * 4, 1, len(levels)) +
              b'\0' * 44 + struct.pack('<8I', 32, 0x40, 0, 32, 0xFF0000, 0xFF00, 0xFF, 0) +
              struct.pack('<5I', 0x401008, 0, 0, 0, 0))
    return header + b''.join(levels)


def chunk_mesh(heights, level, vx0, vy0):
    """(vertices local to the chunk, triangles, vertex window x0 x1 y0 y1) of the chunk whose south-west vertex is
    (vx0, vy0), or None. Only vertices inside the world are produced."""
    stride = level // 4
    ny, nx = heights.shape
    gxs = [g for g in range(GRID) if 0 <= vx0 + g * stride < nx]
    gys = [g for g in range(GRID) if 0 <= vy0 + g * stride < ny]
    if len(gxs) < 2 or len(gys) < 2:
        return None
    ix = np.array([vx0 + g * stride for g in gxs])
    iy = np.array([vy0 + g * stride for g in gys])
    z = heights[np.ix_(iy, ix)] / level
    gx, gy = np.meshgrid((np.array(gxs) * UNIT * stride / level), (np.array(gys) * UNIT * stride / level))
    verts = np.stack([gx, gy, z], axis=-1).reshape(-1, 3).astype('<f4')
    w = len(gxs)
    idx = np.arange(len(gxs) * len(gys)).reshape(len(gys), w)
    sw, se, nw, ne = idx[:-1, :-1], idx[:-1, 1:], idx[1:, :-1], idx[1:, 1:]
    tris = np.concatenate([np.stack([sw, se, nw], -1).reshape(-1, 3), np.stack([se, ne, nw], -1).reshape(-1, 3)])
    return verts, tris.astype('<u2'), (ix[0], ix[-1], iy[0], iy[-1])


def build_btr(verts, tris, level, tex_path):
    """A terrain chunk NIF: one BSTriShape with a diffuse and normal texture set."""
    nv, nt = len(verts), len(tris)
    lo, hi = verts.min(0), verts.max(0)
    centre = (lo + hi) / 2
    radius = float(np.linalg.norm(hi - centre))
    # the texture covers just the part of the chunk that has terrain
    span = np.maximum(hi - lo, 1e-6)
    uv = np.stack([(verts[:, 0] - lo[0]) / span[0], 1.0 - (verts[:, 1] - lo[1]) / span[1]], axis=-1).astype('<f2')
    vb = np.zeros((nv, 20), dtype=np.uint8)
    vb[:, :12] = np.frombuffer(verts.tobytes(), dtype=np.uint8).reshape(nv, 12)
    vb[:, 16:] = np.frombuffer(uv.tobytes(), dtype=np.uint8).reshape(nv, 4)
    land = (struct.pack('<iIiI', 1, 0, -1, 0x0E) + struct.pack('<3f', 0, 0, 0) +
            struct.pack('<9f', 1, 0, 0, 0, 1, 0, 0, 0, 1) + struct.pack('<f', float(level)) + struct.pack('<i', -1) +
            struct.pack('<4f', *[float(v) for v in centre], radius) + struct.pack('<iii', -1, 2, -1) +
            struct.pack('<Q', _VERTEX_DESC) + struct.pack('<HHI', nt, nv, nv * 20 + nt * 6) + vb.tobytes() +
            tris.tobytes() + struct.pack('<I', 0))
    d, n = tex_path + '.DDS', tex_path + '_n.DDS'
    texset = (struct.pack('<I', 9) + struct.pack('<I', len(d)) + d.encode() + struct.pack('<I', len(n)) + n.encode() +
              b'\0' * 28)
    c, h = centre * level, (hi - lo) / 2 * level
    aabb = struct.pack('<6f', *[float(v) for v in c], *[float(v) for v in h])
    blocks = [_ROOT, land, _SHADER, texset, _MULTIBOUND, aabb]
    sizes = struct.pack('<6I', *[len(b) for b in blocks])
    return _PREFIX + sizes + _SUFFIX + b''.join(blocks) + _FOOTER


def lod_settings(x0, y0, cells_x, cells_y):
    """SW cell (aligned to the largest chunk), size in cells (power of two), lowest and highest LOD level."""
    sx, sy = (x0 // 32) * 32, (y0 // 32) * 32
    extent = max(x0 + cells_x - sx, y0 + cells_y - sy, 32)
    size = 1
    while size < extent:
        size *= 2
    return sx, sy, struct.pack('<hhIII', sx, sy, size, LEVELS[0], LEVELS[-1])


def generate_terrain_lod(b, target_plugin, worldspace, levels=LEVELS):
    path = resolve_target_path(target_plugin, b.output_dir, b.data_dir, must_exist=True)
    plugin = Plugin.load(str(path))
    lands = read_worldspace(plugin, worldspace)
    textures = TextureColors(plugin, b.data_dir)
    try:
        heights, colors, have, (x0, y0) = build_fields(lands, textures)
    finally:
        textures.close()
    normals = _normals(heights)
    xs = [c[0] for c in lands]
    ys = [c[1] for c in lands]
    cells_x, cells_y = max(xs) - x0 + 1, max(ys) - y0 + 1
    base = path.parent
    ws = worldspace
    mesh_dir = base / 'Meshes' / 'Terrain' / ws
    tex_dir = base / 'Textures' / 'Terrain' / ws
    mesh_dir.mkdir(parents=True, exist_ok=True)
    tex_dir.mkdir(parents=True, exist_ok=True)
    written = {'meshes': 0, 'textures': 0}
    for level in levels:
        origins = sorted({((cx // level) * level, (cy // level) * level) for cx, cy in lands})
        for ox, oy in origins:
            vx0, vy0 = (ox - x0) * QUADS, (oy - y0) * QUADS
            mesh = chunk_mesh(heights, level, vx0, vy0)
            if mesh is None:
                continue
            name = f"{ws}.{level}.{ox}.{oy}"
            tex_rel = f"Data\\Textures\\Terrain\\{ws}\\{name}"
            (mesh_dir / f"{name}.btr").write_bytes(build_btr(mesh[0], mesh[1], level, tex_rel))
            xa, xb, ya, yb = mesh[2]
            color = _resize(colors[ya:yb + 1, xa:xb + 1][::-1], TEX)
            normal = _resize(normals[ya:yb + 1, xa:xb + 1][::-1], TEX)
            normal /= np.maximum(np.linalg.norm(normal, axis=-1, keepdims=True), 1e-6)
            diffuse = np.clip(color * COLOR_GAIN, 0, 255).astype(np.uint8)
            # vanilla terrain normal maps are swizzled: R = east, G = up, B = north
            swz = np.stack([normal[..., 0], normal[..., 2], normal[..., 1]], axis=-1)
            nmap = np.clip(swz * 127.5 + 127.5, 0, 255).astype(np.uint8)
            (tex_dir / f"{name}.dds").write_bytes(dds_bgrx(diffuse))
            (tex_dir / f"{name}_n.dds").write_bytes(dds_bgrx(nmap))
            written['meshes'] += 1
            written['textures'] += 2
    sx, sy, blob = lod_settings(x0, y0, cells_x, cells_y)
    settings = base / 'LODSettings' / f"{ws}.lod"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_bytes(blob)
    return {'plugin': str(path), 'worldspace': ws, 'levels': list(levels), 'btr_files': written['meshes'],
            'texture_files': written['textures'], 'lod_settings': str(settings),
            'lod_origin': [sx, sy], 'unresolved_textures': sorted(textures.missing),
            'note': "Terrain LOD only; no object, tree or water LOD. Package the plugin again to include these files."}

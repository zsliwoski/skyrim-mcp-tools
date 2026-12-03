"""Tree LOD (BTT chunks, type list and billboard atlas) for a generated worldspace.

The billboard atlas and type list are taken from the player's own Tamriel tree LOD, so a placed tree gets a
distant billboard only if its base is one of the vanilla Tamriel tree types listed in TAMRIEL_TREE_TYPES."""
import struct

from esplib import Plugin
from esplib.record import GroupRecord

from tools.cells.terrain_lod import lod_settings, read_worldspace
from tools.core.plugin_edit import resolve_target_path

CELL = 4096.0
CHUNK = 4  # tree LOD chunks are 4x4 cells

# Index of each tree base in tamriel.lst (the BTT "type").
TAMRIEL_TREE_TYPES = {
    'TreePineForestSnowL05': 0, 'TreePineForestSnowL03': 1, 'TreePineForestSnowL02': 2, 'TreePineForestSnowL04': 3,
    'TreePineForestSnow03': 4, 'TreePineForestSnow02': 5, 'TreePineForestSnow05': 6, 'TreePineForestSnow04': 7,
    'TreePineForest04': 8, 'TreePineForest03': 9, 'TreePineForest05': 10, 'TreePineForest02': 11,
    'TreePineForest03Dead': 12, 'TreePineForest05Dead': 13, 'TreePineForest02Dead': 14,
    'TreePineForestSnow03Dead': 15, 'TreePineForestSnow01': 16, 'TreePineForestSnowL02Dead': 17,
    'TreePineForestSnow04Dead': 18, 'TreePineForestSnow02Dead': 19, 'TreePineForestSnowL01': 20,
    'TreePineForestSnowL03Dead': 21, 'TreePineForestSnowL04Dead': 22, 'TreePineForest04Dead': 23,
    'TreePineForest01': 24, 'TreePineForestSnowL05Dead': 25, 'TreePineForestSnow05Dead': 26,
    'TreePineForestSnowL01Dead': 27, 'TreePineForest01Dead': 28, 'TreeAspen05': 29, 'TreeAspen01': 30,
    'TreeAspen06': 31, 'TreeAspen02': 32, 'TreeAspen03': 33,
}
LST_SOURCE = 'meshes\\terrain\\tamriel\\trees\\tamriel.lst'
ATLAS_SOURCE = 'textures\\terrain\\tamriel\\trees\\tamrieltreelod.dds'


def build_btt(trees):
    """BTT bytes for one chunk; trees are (type, x, y, z, scale, rotation, form id) tuples."""
    by_type = {}
    for t in trees:
        by_type.setdefault(t[0], []).append(t)
    out = bytearray(struct.pack('<I', len(by_type)))
    for typ in sorted(by_type):
        out += struct.pack('<II', typ, len(by_type[typ]))
        for _, x, y, z, scale, rot, form in by_type[typ]:
            out += struct.pack('<5fIII', x, y, z, rot, scale, form, 0, 0)
    return bytes(out)


def _tree_refs(b, plugin):
    """(type, x, y, z, scale, rot_z, form id) for every placed REFR whose base has a LOD type."""
    masters = [m.lower() for m in plugin.header.masters]
    names = {}
    refs = []

    def base_name(raw):
        if raw not in names:
            idx = raw >> 24
            slot = b.m.slots.get(masters[idx]) if idx < len(masters) else None
            base = b.m.records.get((slot << 24) | (raw & 0xFFFFFF)) if slot is not None else None
            names[raw] = base.editor_id if base is not None and base.signature == 'TREE' else None
        return names[raw]

    def walk(group):
        for r in group.records:
            if isinstance(r, GroupRecord):
                walk(r)
            elif r.signature == 'REFR':
                name, data = r.get_subrecord('NAME'), r.get_subrecord('DATA')
                if name is None or data is None:
                    continue
                typ = TAMRIEL_TREE_TYPES.get(base_name(struct.unpack_from('<I', name.data)[0]))
                if typ is None:
                    continue
                x, y, z, _, _, rot = struct.unpack_from('<6f', data.data)
                xscl = r.get_subrecord('XSCL')
                scale = struct.unpack_from('<f', xscl.data)[0] if xscl else 1.0
                refs.append((typ, x, y, z, scale, rot, r.form_id.value))

    for g in plugin.groups:
        walk(g)
    return refs


def generate_tree_lod(b, target_plugin, worldspace):
    path = resolve_target_path(target_plugin, b.output_dir, b.data_dir, must_exist=True)
    plugin = Plugin.load(str(path))
    lands = read_worldspace(plugin, worldspace)
    lst, atlas = b.find_asset(LST_SOURCE), b.find_asset(ATLAS_SOURCE)
    if lst is None or atlas is None:
        raise ValueError("vanilla Tamriel tree LOD files (tamriel.lst, tamrieltreelod.dds) were not found in Data")
    refs = _tree_refs(b, plugin)
    chunks = {}
    for ref in refs:
        key = (int(ref[1] // CELL) // CHUNK * CHUNK, int(ref[2] // CELL) // CHUNK * CHUNK)
        chunks.setdefault(key, []).append(ref)
    base = path.parent
    ws = worldspace
    mesh_dir = base / 'Meshes' / 'Terrain' / ws / 'Trees'
    tex_dir = base / 'Textures' / 'Terrain' / ws / 'Trees'
    mesh_dir.mkdir(parents=True, exist_ok=True)
    tex_dir.mkdir(parents=True, exist_ok=True)
    for old in mesh_dir.glob('*.btt'):
        old.unlink()
    for (cx, cy), trees in chunks.items():
        (mesh_dir / f"{ws}.{CHUNK}.{cx}.{cy}.btt").write_bytes(build_btt(trees))
    (mesh_dir / f"{ws}.lst").write_bytes(lst)
    (tex_dir / f"{ws}TreeLOD.dds").write_bytes(atlas)
    xs, ys = [c[0] for c in lands], [c[1] for c in lands]
    x0, y0 = min(xs), min(ys)
    _, _, blob = lod_settings(x0, y0, max(xs) - x0 + 1, max(ys) - y0 + 1)
    settings = base / 'LODSettings' / f"{ws}.lod"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_bytes(blob)
    return {'plugin': str(path), 'worldspace': ws, 'trees': len(refs), 'btt_files': len(chunks),
            'files': str(mesh_dir), 'atlas': str(tex_dir / f"{ws}TreeLOD.dds"),
            'note': "Billboards use the vanilla Tamriel atlas, so only vanilla pine and aspen tree types have LOD "
                    "(shrubs and flowers do not). Package the plugin again to include these files."}

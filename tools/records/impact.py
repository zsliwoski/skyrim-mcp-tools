"""Per-surface impact reactions: a projectile's impact data set whose every material spawns a hazard.

The mechanism (confirmed in game): IPDS PNAM (material, IPCT) -> IPCT NAM2 (hazard) -> the engine creates the
hazard reference at the impact point -> a script on the hazard (OnInit) does the reaction. A HAZD needs a MODL
(Effects\\FXEmptyObject.nif is the vanilla invisible one) or it never spawns. No SKSE is needed.
"""
import re
import struct
from pathlib import Path

from esplib import Plugin
from esplib.record import Record
from esplib.utils import FormID
from esplib.vmad import VmadData, VmadScript

from tools.core.plugin_edit import hi, new_plugin, resolve_target_path
from tools.papyrus.papyrus_build import compile_script
from tools.records.maintenance import all_records

EMPTY_MODEL = 'Effects\\FXEmptyObject.nif'
DEFAULT_SOURCE_SET = 'MAGFirebolt01ImpactSet'
SKYRIM = 'Skyrim.esm'


def z(text):
    return text.encode('cp1252') + b'\0'


def group_for(material, groups):
    """Name of the first group with a material substring found in the editor ID (without 'Material'), else the last."""
    name = material[8:] if material.startswith('Material') else material
    for g in groups:
        if any(k in name for k in g.get('materials', [])):
            return g['name']
    return groups[-1]['name']


def hazard_script_source(script_name, group_items):
    """Papyrus for an ObjectReference script that places the item of the hazard's group at its own position.

    group_items: [(hazard local object id, item form id)]. The group is told apart by the hazard's own form ID."""
    lines = [f'Scriptname {script_name} Extends ObjectReference', '', 'bool done = false', '',
             'Function Spawn()', '\tif done', '\t\treturn', '\tendif', '\tdone = true',
             '\tint id = Math.LogicalAnd(GetBaseObject().GetFormID(), 0xFFFFFF)', '\tint item = 0']
    for haz, item in group_items:
        lines.append(f'\tif id == 0x{haz:06X}\n\t\titem = 0x{item:06X}\n\tendif')
    lines += ['\tif item', '\t\tPlaceAtMe(Game.GetForm(item), 1, false, false)', '\tendif', 'EndFunction', '',
              'Event OnInit()', '\tSpawn()', 'EndEvent', '', 'Event OnLoad()', '\tSpawn()', 'EndEvent', '']
    return '\n'.join(lines)


def _vanilla(data_dir):
    """{signature: {object id: record}} and {editor id (lower): object id} for Skyrim.esm."""
    plugin = Plugin.load(str(Path(data_dir) / SKYRIM))
    by, edids = {}, {}
    for r in all_records(plugin):
        oid = r.form_id.value & 0xFFFFFF
        by.setdefault(r.signature, {})[oid] = r
        if r.editor_id:
            edids.setdefault(r.editor_id.lower(), oid)
    return by, edids


def _find(by, edids, sig, ident):
    """Object id of the vanilla record of type sig named ident (editor ID, or a hex / int form ID)."""
    if isinstance(ident, int) or re.fullmatch(r'(0x)?[0-9A-Fa-f]{6,8}', str(ident)):
        oid = (ident if isinstance(ident, int) else int(str(ident), 16)) & 0xFFFFFF
        if oid in by.get(sig, {}):
            return oid
    oid = edids.get(str(ident).lower())
    if oid is None or oid not in by.get(sig, {}):
        raise ValueError(f"{sig} {ident!r} not found in {SKYRIM}")
    return oid


def create_impact_reaction(output_dir, data_dir, target_plugin, prefix, groups, source_set=DEFAULT_SOURCE_SET,
                           projectile_from=None, projectile_model=None, script_name=None, lifetime=6.0):
    """Build the impact set, impact records and hazards for a per-surface reaction.

    groups: ordered [{name, materials: [substring of the material editor ID], item: vanilla editor ID or form ID
    of a record to spawn, optional}]. The first group whose substring matches a material wins; materials that match
    none go to the last group (so make it the catch-all). Every material of source_set (a vanilla IPDS; the default
    is Firebolt's, which covers all surfaces) gets its own IPCT copy that points at its group's hazard.
    projectile_from: a vanilla PROJ to clone (e.g. FireboltProjectile01); projectile_model: its .nif path.
    When any group has an item, a script (script_name, default <prefix>_Haz) is compiled and attached to every
    hazard; it places that group's item at the impact. Without items the hazards are bare, so attach your own
    script with attach_script. Wire the impact set (and projectile) into an effect with
    set_fields {'impact_data': ..., 'projectile': ...}. Returns the new form IDs."""
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', prefix):
        raise ValueError("prefix may contain only letters, digits and underscores")
    if not groups or len({g['name'] for g in groups}) != len(groups):
        raise ValueError("give at least one group, each with a unique name")
    for g in groups:
        if not re.fullmatch(r'[A-Za-z0-9]+', str(g.get('name', ''))):
            raise ValueError(f"group name {g.get('name')!r} may contain only letters and digits")
    path = resolve_target_path(target_plugin, output_dir, data_dir)
    by, edids = _vanilla(data_dir)
    items = {g['name']: _find_any(by, edids, g['item']) for g in groups if g.get('item') is not None}
    set_oid = _find(by, edids, 'IPDS', source_set)
    proj_oid = _find(by, edids, 'PROJ', projectile_from) if projectile_from else None

    if path.exists():
        plugin = Plugin.load(str(path))
        if SKYRIM not in plugin.header.masters:
            raise ValueError(f"{path.name} has no {SKYRIM} master; adding one would renumber its records")
    else:
        plugin = new_plugin(str(path))
        plugin.header.masters.append(SKYRIM)
    own = len(plugin.header.masters)
    van = plugin.header.masters.index(SKYRIM)
    used = [r.form_id.value & 0xFFFFFF for r in plugin.records if hi(r.form_id.value) == own]
    existing = {(r.editor_id or '').lower() for r in all_records(plugin)}
    nxt = [max([plugin.header.next_object_id, 0x800] + [u + 1 for u in used])]

    def add(sig, edid, subs):
        if edid.lower() in existing:
            raise ValueError(f"editor_id {edid!r} already exists")
        existing.add(edid.lower())
        form = (own << 24) | nxt[0]
        rec = Record(sig, FormID(form), 0)
        rec.add_subrecord('EDID', z(edid))
        for s, d in subs:
            rec.add_subrecord(s, d)
        plugin.add_record(rec)
        nxt[0] += 1
        return form

    def vform(oid):
        return (van << 24) | oid

    result = {'plugin': path.name}
    if proj_oid is not None:
        subs = []
        for s in by['PROJ'][proj_oid].subrecords:
            if s.signature == 'EDID' or (s.signature == 'MODT' and projectile_model):
                continue  # the model texture hashes belong to the old model
            if s.signature == 'MODL' and projectile_model:
                subs.append(('MODL', z(projectile_model)))
            else:
                subs.append((s.signature, bytes(s.data)))
        result['projectile'] = f"{add('PROJ', prefix + 'Projectile', subs):08X}"

    hazards = {}
    for g in groups:
        # limit, radius, lifetime, image space radius, target interval, flags, spell, light, impact set, sound
        data = struct.pack('<IffffIIIII', 0, 1.0, float(lifetime), 0.0, 1.0, 0, 0, 0, 0, 0)
        hazards[g['name']] = add('HAZD', f"{prefix}Haz{g['name']}",
                                 [('OBND', bytes(12)), ('MODL', z(EMPTY_MODEL)), ('DATA', data)])

    pnam, per_group = [], {g['name']: [] for g in groups}
    for s in by['IPDS'][set_oid].get_subrecords('PNAM'):
        mat, ipct = struct.unpack('<II', bytes(s.data))
        mat &= 0xFFFFFF
        ipct &= 0xFFFFFF
        name = by['MATT'][mat].editor_id
        g = group_for(name, groups)
        per_group[g].append(name)
        isubs = [(x.signature, bytes(x.data)) for x in by['IPCT'][ipct].subrecords
                 if x.signature not in ('EDID', 'NAM2')]
        isubs.append(('NAM2', struct.pack('<I', hazards[g])))
        new = add('IPCT', f"{prefix}Impact{re.sub('^Material', '', name)}", isubs)
        pnam.append(('PNAM', struct.pack('<II', vform(mat), new)))
    result['impact_set'] = f"{add('IPDS', prefix + 'ImpactSet', pnam):08X}"
    plugin.header.next_object_id = nxt[0]
    result['hazards'] = {n: f"{h:08X}" for n, h in hazards.items()}
    result['materials'] = {n: m for n, m in per_group.items()}

    if items:
        name = script_name or f'{prefix}_Haz'
        source = hazard_script_source(name, [(hazards[n] & 0xFFFFFF, i) for n, i in items.items()])
        pex = compile_script(name, source, path.parent / 'Scripts')
        vmad = VmadData(version=5, obj_format=2, scripts=[VmadScript(name=name, flags=0, properties=[])])
        for r in plugin.records:
            if r.signature == 'HAZD' and (r.form_id.value & 0xFFFFFF) in {h & 0xFFFFFF for h in hazards.values()}:
                r.insert_subrecord(1, 'VMAD', vmad.to_bytes('HAZD'))
        result['script'] = str(pex)
        result['items'] = {n: f'{i:06X}' for n, i in items.items()}
    plugin.modified = True
    plugin.save(str(path))
    return result


def create_projectile(output_dir, data_dir, target_plugin, editor_id, source, model=None, speed=None, gravity=None,
                      explosion_damage=None, explosion_radius=None, explosion_force=None, lifetime=None,
                      explosion_mesh_scale=None):
    """Clone a vanilla PROJ (and, when it has one, its EXPL) into target_plugin with changes.

    source: a vanilla projectile editor ID (CWCatapultProjectile is a heavy arcing missile with an explosion).
    model: replacement .nif path. speed and gravity override the projectile's; gravity pulls it down
    (vanilla bolts use 0, a catapult rock 1.0, arrows 0.35). The explosion is cloned as <editor_id>Explosion
    when any explosion_* value is given and changed there: damage, radius (units) and force; explosion_mesh_scale
    also writes a rescaled copy of its mesh (visual and collision) to Meshes\\<plugin>\\. lifetime is the
    PROJ's seconds before it is removed. Wire the result into an aimed effect with edit_record field
    `projectile`. Returns the new form IDs."""
    path = resolve_target_path(target_plugin, output_dir, data_dir)
    by, edids = _vanilla(data_dir)
    proj_oid = _find(by, edids, 'PROJ', source)
    if path.exists():
        plugin = Plugin.load(str(path))
        if SKYRIM not in plugin.header.masters:
            raise ValueError(f"{path.name} has no {SKYRIM} master; adding one would renumber its records")
    else:
        plugin = new_plugin(str(path))
        plugin.header.masters.append(SKYRIM)
    own = len(plugin.header.masters)
    van = plugin.header.masters.index(SKYRIM)
    used = [r.form_id.value & 0xFFFFFF for r in plugin.records if hi(r.form_id.value) == own]
    existing = {(r.editor_id or '').lower() for r in all_records(plugin)}
    nxt = max([plugin.header.next_object_id, 0x800] + [u + 1 for u in used])

    def add(sig, edid, subs):
        nonlocal nxt
        if edid.lower() in existing:
            raise ValueError(f"editor_id {edid!r} already exists")
        existing.add(edid.lower())
        form = (own << 24) | nxt
        rec = Record(sig, FormID(form), 0)
        rec.add_subrecord('EDID', z(edid))
        for s, d in subs:
            rec.add_subrecord(s, d)
        plugin.add_record(rec)
        nxt += 1
        return form

    result = {'plugin': path.name}
    src = by['PROJ'][proj_oid]
    data = bytearray(src.get_subrecord('DATA').data)
    if speed is not None:
        struct.pack_into('<f', data, 8, float(speed))
    if gravity is not None:
        struct.pack_into('<f', data, 4, float(gravity))
    if lifetime is not None:
        struct.pack_into('<f', data, 76, float(lifetime))
    expl_oid = struct.unpack_from('<I', data, 36)[0] & 0xFFFFFF
    if any(v is not None for v in (explosion_damage, explosion_radius, explosion_force, explosion_mesh_scale)):
        if expl_oid not in by.get('EXPL', {}):
            raise ValueError(f"{source} has no explosion to change")
        esubs = [(s.signature, bytes(s.data)) for s in by['EXPL'][expl_oid].subrecords if s.signature != 'EDID']
        esubs = [(s, bytearray(d) if s == 'DATA' else d) for s, d in esubs]
        edata = next(d for s, d in esubs if s == 'DATA')
        if explosion_force is not None:
            struct.pack_into('<f', edata, 24, float(explosion_force))
        if explosion_damage is not None:
            struct.pack_into('<f', edata, 28, float(explosion_damage))
        if explosion_radius is not None:
            struct.pack_into('<f', edata, 32, float(explosion_radius))
        esubs = [(s, bytes(d)) for s, d in esubs]
        if explosion_mesh_scale is not None:
            from tools.core.mesh_tools import scale_mesh
            old = next((d.split(b'\0')[0].decode('cp1252') for s, d in esubs if s == 'MODL'), None)
            if not old:
                raise ValueError(f"{source}'s explosion has no model to scale")
            dest = f"{path.stem}\\{editor_id}Explosion.nif"
            k = float(explosion_mesh_scale)
            res = scale_mesh(output_dir, data_dir, old, dest, root_scale=k, visual_scale=k, collision_scale=k)
            esubs = [('MODL', z(dest)) if s == 'MODL' else (s, d) for s, d in esubs if s != 'MODT']
            result['explosion_mesh'] = res['file']
        new_expl = add('EXPL', editor_id + 'Explosion', esubs)
        struct.pack_into('<I', data, 36, new_expl)
        result['explosion'] = f'{new_expl:08X}'
    subs = []
    for s in src.subrecords:
        if s.signature == 'EDID' or (s.signature == 'MODT' and model):
            continue  # the model texture hashes belong to the old model
        if s.signature == 'MODL' and model:
            subs.append(('MODL', z(model)))
        elif s.signature == 'DATA':
            subs.append(('DATA', bytes(data)))
        else:
            subs.append((s.signature, bytes(s.data)))
    result['projectile'] = f"{add('PROJ', editor_id, subs):08X}"
    plugin.header.next_object_id = nxt
    plugin.modified = True
    plugin.save(str(path))
    return result


def _find_any(by, edids, ident):
    """Object id of any vanilla record named ident (hex form ID, or editor ID)."""
    if isinstance(ident, int) or re.fullmatch(r'(0x)?[0-9A-Fa-f]{6,8}', str(ident)):
        return (ident if isinstance(ident, int) else int(str(ident), 16)) & 0xFFFFFF
    oid = edids.get(str(ident).lower())
    if oid is None:
        raise ValueError(f"record {ident!r} not found in {SKYRIM}")
    return oid

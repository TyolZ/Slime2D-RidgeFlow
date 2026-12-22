# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D Pad Operations: Polar-grid pad creation, safe add/remove, empty sync, and viewport materials.
"""
import math
import bpy
import bmesh
import numpy as np
from mathutils import Vector

from . import ownership

NSEG = 32
RINGS = 8
PER = 1 + NSEG * RINGS

PAD_CLEAN_MAT_NAME = "Slime2D_Mat_PadClean"
PAD_RINGS_MAT_NAME = "Slime2D_Mat_PadRings"


def polar_harmonic_weights(rings=RINGS, nseg=NSEG):
    """Exact zero-drift polar harmonic weights (exact for any circle, ellipse, rotation, or shear)."""
    dtheta = 2.0 * math.pi / nseg
    omc = 1.0 - math.cos(dtheta)
    out = []
    for j in range(rings):
        c_side = 1.0
        delta = 2.0 * c_side * (j + 1) * omc
        c_out = 1.0 + 0.5 * delta
        c_in = 1.0 - 0.5 * delta
        s_tot = c_in + c_out + 2.0 * c_side
        out.append((c_in / s_tot, c_out / s_tot, c_side / s_tot))
    return out


def write_topology_attributes(me, n_blobs):
    """Write static topological index & harmonic attributes for `n_blobs` polar-grid pads (supports 0 pads!)."""
    n_verts = n_blobs * PER
    if len(me.vertices) != n_verts:
        raise ValueError(
            f"Slime2D 网格顶点数 ({len(me.vertices)}) 与 {n_blobs} 片拓扑 ({n_verts}) 不符，"
            "请勿在编辑模式下增删顶点或面。"
        )
    if n_blobs == 0:
        for name in (
            "blob_id", "is_outer", "is_hub", "is_ring0",
            "idx_prev", "idx_next", "idx_prev2", "idx_next2",
            "idx_in", "idx_out", "w_in", "w_out", "w_side", "ring_frac",
        ):
            if name in me.attributes:
                me.attributes.remove(me.attributes[name])
        me.update()
        return

    hw = polar_harmonic_weights(RINGS, NSEG)

    a_blob_id = [0] * n_verts
    a_is_outer = [False] * n_verts
    a_is_hub = [False] * n_verts
    a_is_ring0 = [False] * n_verts
    a_idx_prev = [0] * n_verts
    a_idx_next = [0] * n_verts
    a_idx_prev2 = [0] * n_verts
    a_idx_next2 = [0] * n_verts
    a_idx_in = [0] * n_verts
    a_idx_out = [0] * n_verts
    a_w_in = [0.0] * n_verts
    a_w_out = [0.0] * n_verts
    a_w_side = [0.0] * n_verts
    a_ring_frac = [0.0] * n_verts

    for b in range(n_blobs):
        base = b * PER
        a_blob_id[base] = b
        a_is_hub[base] = True
        a_idx_prev[base] = base
        a_idx_next[base] = base
        a_idx_prev2[base] = base
        a_idx_next2[base] = base
        a_idx_in[base] = base
        a_idx_out[base] = base
        a_ring_frac[base] = 1.0

        for j in range(RINGS):
            w_in, w_out, w_side = hw[j]
            rf = max(0.0, 1.0 - (j + 1) / RINGS)
            for s in range(NSEG):
                idx = base + 1 + j * NSEG + s
                a_blob_id[idx] = b
                a_is_outer[idx] = (j == RINGS - 1)
                a_is_ring0[idx] = (j == 0)
                a_idx_prev[idx] = base + 1 + j * NSEG + ((s - 1) % NSEG)
                a_idx_next[idx] = base + 1 + j * NSEG + ((s + 1) % NSEG)
                a_idx_prev2[idx] = base + 1 + j * NSEG + ((s - 2) % NSEG)
                a_idx_next2[idx] = base + 1 + j * NSEG + ((s + 2) % NSEG)
                a_idx_in[idx] = base if j == 0 else (base + 1 + (j - 1) * NSEG + s)
                a_idx_out[idx] = idx if j == RINGS - 1 else (base + 1 + (j + 1) * NSEG + s)
                a_w_in[idx] = w_in
                a_w_out[idx] = w_out
                a_w_side[idx] = w_side
                a_ring_frac[idx] = rf

    def _set(name, dtype, vals):
        if name in me.attributes:
            me.attributes.remove(me.attributes[name])
        attr = me.attributes.new(name, dtype, 'POINT')
        attr.data.foreach_set("value", vals)

    _set("blob_id", 'INT', a_blob_id)
    _set("is_outer", 'BOOLEAN', a_is_outer)
    _set("is_hub", 'BOOLEAN', a_is_hub)
    _set("is_ring0", 'BOOLEAN', a_is_ring0)
    _set("idx_prev", 'INT', a_idx_prev)
    _set("idx_next", 'INT', a_idx_next)
    _set("idx_prev2", 'INT', a_idx_prev2)
    _set("idx_next2", 'INT', a_idx_next2)
    _set("idx_in", 'INT', a_idx_in)
    _set("idx_out", 'INT', a_idx_out)
    _set("w_in", 'FLOAT', a_w_in)
    _set("w_out", 'FLOAT', a_w_out)
    _set("w_side", 'FLOAT', a_w_side)
    _set("ring_frac", 'FLOAT', a_ring_frac)
    me.update()


def add_pad_to_bmesh(bm, cx, cy, rx, ry, angle_rad=0.0):
    """Append one 1+NSEG*RINGS polar-grid pad (circle or rotated ellipse) in Z=0 to `bm`."""
    dtheta = 2.0 * math.pi / NSEG
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)

    hub = bm.verts.new(Vector((cx, cy, 0.0)))
    rr = []
    for j in range(RINGS):
        frac = (j + 1) / RINGS
        ring = []
        for s in range(NSEG):
            th = dtheta * s
            lx = rx * frac * math.cos(th)
            ly = ry * frac * math.sin(th)
            wx = cx + lx * ca - ly * sa
            wy = cy + lx * sa + ly * ca
            ring.append(bm.verts.new(Vector((wx, wy, 0.0))))
        rr.append(ring)

    for s in range(NSEG):
        bm.faces.new((hub, rr[0][s], rr[0][(s + 1) % NSEG]))
    for j in range(RINGS - 1):
        for s in range(NSEG):
            bm.faces.new((
                rr[j][s],
                rr[j][(s + 1) % NSEG],
                rr[j + 1][(s + 1) % NSEG],
                rr[j + 1][s],
            ))


_PAD_ORDER = "_rf_pad_order"
_TOPOLOGY_ERROR = "圆片拓扑或编号损坏。请撤销增删顶点、边或面的操作，或从备份恢复。"
_PAIR_ERROR = "控制点与标记无法唯一配对。请检查集合中缺失、重复或额外的对象。"


def _expected_loops():
    indices = []
    for ring in range(RINGS):
        for i in range(NSEG):
            a = ring * NSEG + 1 + i
            b = ring * NSEG + 1 + (i + 1) % NSEG
            indices.extend((a-NSEG, b-NSEG, b, a) if ring else (0, a, b))
    return np.array(indices, dtype=np.int32)


_RING_LOOPS = _expected_loops()


def validate_topology(me):
    count, extra = divmod(len(me.vertices), PER)
    if (extra or me.shape_keys or len(me.polygons) != count * (PER-1)
            or len(me.loops) != count * len(_RING_LOOPS) or len(me.edges) != count * 2 * (PER-1)):
        raise ValueError(_TOPOLOGY_ERROR)
    if not count:
        return count
    ids = me.attributes.get("blob_id")
    if not ids or ids.domain != 'POINT' or ids.data_type != 'INT':
        raise ValueError(_TOPOLOGY_ERROR)
    blob = np.empty(len(me.vertices), dtype=np.int32)
    ids.data.foreach_get("value", blob)
    loops = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loops)
    base = np.arange(count, dtype=np.int32)[:, None]
    if (not np.all(blob.reshape(count, PER) == base)
            or not np.all(loops.reshape(count, -1) == _RING_LOOPS + base * PER)):
        raise ValueError(_TOPOLOGY_ERROR)
    return count


def _stamp_order(me, controls):
    me[_PAD_ORDER] = ",".join(ownership.pad_key(o) for o in controls)


def ensure_instance_order(controls, prefix):
    # Collection Info enumerates children in name order. Never infer identity
    # from that order. Normalize only when it actually disagrees with blob_id.
    if any(a.name >= b.name for a, b in zip(controls, controls[1:])):
        for i, ob in enumerate(controls):
            ob.name = f"{prefix}{i:06d}"


def _validate_slots(col, uid, role, count):
    items = ownership.list_owned_objects(col, uid, role)
    if (len(items) != count or len(col.objects) != count or len(col.children)
            or any(ownership.pad_slot(ob) != i or ob.type != 'EMPTY' or
                   not ownership.is_registered(col, ob) for i, ob in enumerate(items))):
        raise ValueError(_PAIR_ERROR)
    return items


def validate_controls(ob, col, uid):
    if not ob or not col or not ownership.is_owned_by(ob, uid, "slime_obj"):
        raise ValueError(_PAIR_ERROR)
    if ob.mode == 'EDIT':
        ob.update_from_editmode()
    count = validate_topology(ob.data)
    items = _validate_slots(col, uid, "ctrl_empty", count)
    if ob.data.get(_PAD_ORDER) != ",".join(ownership.pad_key(o) for o in items):
        raise ValueError(_PAIR_ERROR)
    return items


def prepare_pads(cfg, names, migrate=False):
    ob, ctrl, marks, uid = cfg.slime_obj_ref, cfg.ctrl_col_ref, cfg.mark_col_ref, cfg.group_uid
    if not ob or not ctrl or not ownership.is_owned_by(ctrl, uid, "ctrl_col"):
        raise ValueError(_PAIR_ERROR)
    if migrate and _PAD_ORDER not in ob.data and ob.mode == 'OBJECT':
        _migrate_pads(cfg, names)
    items = validate_controls(ob, ctrl, uid)
    if marks and len(marks.objects):
        ordered = _validate_slots(marks, uid, "mark_3d", len(items))
        if any(m.get(ownership.PAD_CONTROL) != ownership.pad_key(c) for m, c in zip(ordered, items)):
            raise ValueError(_PAIR_ERROR)
    ensure_instance_order(items, names["ctrl_prefix"])
    return items


def _migrate_pads(cfg, names):
    ob, uid = cfg.slime_obj_ref, cfg.group_uid
    count = validate_topology(ob.data)
    if not ownership.is_owned_by(ob.data, uid, "slime_obj_data") or ob.data.users != 1:
        raise ValueError(_PAIR_ERROR)
    # Accept only complete sets matching both the solver's real collections
    # and the exact old signatures. Do not partially claim user empties.
    pairs = []
    for col, role, prefix in ((cfg.ctrl_col_ref, "ctrl_empty", names["ctrl_prefix"]),
                              (cfg.mark_col_ref, "mark_3d", names["mark_prefix"])):
        if role == "mark_3d" and (not col or not col.objects):
            continue
        if (not col or len(col.objects) != count or col.children
                or not ownership.is_owned_by(col, uid, "ctrl_col" if role == "ctrl_empty" else "mark_col")):
            raise ValueError(_PAIR_ERROR)
        for i in range(count):
            item = col.objects.get(f"{prefix}{i:02d}")
            if not item or item.type != 'EMPTY' or item.library or item.parent or item.animation_data:
                raise ValueError(_PAIR_ERROR)
            if role == "ctrl_empty":
                if not ownership.is_plugin_ctrl_empty_signature(item) or item.constraints:
                    raise ValueError(_PAIR_ERROR)
            elif (item.empty_display_type != 'SPHERE' or len(item.constraints) != 1
                  or item.constraints[0].type != 'SHRINKWRAP' or item.constraints[0].target != cfg.target_obj):
                raise ValueError(_PAIR_ERROR)
            if ownership.is_owned(item) and not ownership.is_owned_by(item, uid, role):
                raise ValueError(_PAIR_ERROR)
            if ownership.has_instance_key(item) and not ownership.is_registered(col, item):
                raise ValueError(_PAIR_ERROR)
            pairs.append((col, item, role, i))
    managed = [ownership.is_owned(item) for _, item, _, _ in pairs]
    if any(managed) and not all(managed):
        raise ValueError(_PAIR_ERROR)
    backup = None
    if pairs and not any(managed):
        backup = bpy.data.collections.new("RidgeFlow Legacy " + cfg.gid)
        backup.hide_viewport = backup.hide_render = True
        cfg.id_data.collection.children.link(backup)
    for col, item, role, i in pairs:
        if backup:
            backup.objects.link(item)
            copy = item.copy()
            col.objects.link(copy)
            col.objects.unlink(item)
            item = copy
            ownership.tag_owned(item, uid, role)
        if not ownership.is_registered(col, item):
            ownership.register_instance(col, item)
        item[ownership.PAD_SLOT] = i
    controls = _get_ctrl_empties(cfg.ctrl_col_ref, uid)
    for marker in ownership.list_owned_objects(cfg.mark_col_ref, uid, "mark_3d"):
        marker[ownership.PAD_CONTROL] = ownership.pad_key(controls[ownership.pad_slot(marker)])
    _stamp_order(ob.data, controls)
    if backup:
        cfg.mat_status_msg = "已建立完整受管副本，旧控制点和标记保留在隐藏的 RidgeFlow Legacy 集合中。"


def _get_ctrl_empties(ctrl_col, group_uid=""):
    if ctrl_col is None:
        return []
    if group_uid:
        return ownership.list_owned_objects(ctrl_col, group_uid, role="ctrl_empty")
    return sorted([o for o in ctrl_col.objects if o.type == 'EMPTY'], key=lambda o: o.name)


def create_ctrl_empty(ctrl_col, idx, cx, cy, angle_rad=0.0, prefix="SlimePad_Ctrl_", group_uid="",
                      *, replace=True):
    base_name = f"{prefix}{idx:06d}"
    old = bpy.data.objects.get(base_name)
    if replace and old is not None:
        if not group_uid or ownership.is_owned_by(old, group_uid, role="ctrl_empty"):
            ownership.safe_remove_object(old, group_uid, owned_cols={ctrl_col}, allowed_roles="ctrl_empty")
    name = ownership.pick_unique_name(bpy.data.objects, base_name, group_uid) if group_uid else base_name
    o = bpy.data.objects.new(name, None)
    o[ownership.PAD_SLOT] = idx
    o.empty_display_type = 'ARROWS'
    o.empty_display_size = 0.20
    o.location = (cx, cy, 0.0)
    o.rotation_euler = (0.0, 0.0, angle_rad)
    o.lock_location[2] = True
    o.lock_rotation[0] = True
    o.lock_rotation[1] = True
    if group_uid:
        ownership.tag_owned(o, group_uid, "ctrl_empty")
    ctrl_col.objects.link(o)
    ownership.register_instance(ctrl_col, o)
    return o


def get_or_build_clean_pad_material(rebuild=False):
    """Minimal eye-friendly viewport material: translucent body + crisp rim + warm coral center dot."""
    mat = bpy.data.materials.get(PAD_CLEAN_MAT_NAME)
    if mat is not None and not rebuild:
        return mat
    if mat is not None:
        bpy.data.materials.remove(mat)

    mat = ownership.new_node_material(PAD_CLEAN_MAT_NAME)
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = 'BLENDED'

    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial"); out.location = (950, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (640, 0)
    bsdf.inputs["Roughness"].default_value = 0.65
    nt.links.new(bsdf.outputs[0], out.inputs[0])

    attr = nt.nodes.new("ShaderNodeAttribute"); attr.location = (-600, 0)
    attr.attribute_name = "ring_frac"

    mr_dot = nt.nodes.new("ShaderNodeMapRange"); mr_dot.location = (-340, 200)
    mr_dot.interpolation_type = 'SMOOTHSTEP'; mr_dot.clamp = True
    mr_dot.inputs["From Min"].default_value = 0.905
    mr_dot.inputs["From Max"].default_value = 0.945
    nt.links.new(attr.outputs["Fac"], mr_dot.inputs["Value"])

    mr_rim = nt.nodes.new("ShaderNodeMapRange"); mr_rim.location = (-340, -100)
    mr_rim.interpolation_type = 'SMOOTHSTEP'; mr_rim.clamp = True
    mr_rim.inputs["From Min"].default_value = 0.0
    mr_rim.inputs["From Max"].default_value = 0.038
    mr_rim.inputs["To Min"].default_value = 1.0
    mr_rim.inputs["To Max"].default_value = 0.0
    nt.links.new(attr.outputs["Fac"], mr_rim.inputs["Value"])

    mix_rim = nt.nodes.new("ShaderNodeMix"); mix_rim.data_type = 'RGBA'; mix_rim.location = (-40, 120)
    nt.links.new(mr_rim.outputs["Result"], mix_rim.inputs[0])
    mix_rim.inputs[6].default_value = (0.85, 0.89, 0.94, 1.0)
    mix_rim.inputs[7].default_value = (0.16, 0.28, 0.44, 1.0)

    mix_dot = nt.nodes.new("ShaderNodeMix"); mix_dot.data_type = 'RGBA'; mix_dot.location = (220, 180)
    nt.links.new(mr_dot.outputs["Result"], mix_dot.inputs[0])
    nt.links.new(mix_rim.outputs[2], mix_dot.inputs[6])
    mix_dot.inputs[7].default_value = (0.96, 0.26, 0.18, 1.0)
    nt.links.new(mix_dot.outputs[2], bsdf.inputs["Base Color"])

    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (0.96, 0.26, 0.18, 1.0)
        em_s = nt.nodes.new("ShaderNodeMath"); em_s.operation = 'MULTIPLY'; em_s.location = (220, -40)
        nt.links.new(mr_dot.outputs["Result"], em_s.inputs[0])
        em_s.inputs[1].default_value = 0.75
        nt.links.new(em_s.outputs[0], bsdf.inputs["Emission Strength"])

    a_rim = nt.nodes.new("ShaderNodeMix"); a_rim.data_type = 'FLOAT'; a_rim.location = (-40, -220)
    nt.links.new(mr_rim.outputs["Result"], a_rim.inputs[0])
    a_rim.inputs[2].default_value = 0.42
    a_rim.inputs[3].default_value = 0.92

    a_dot = nt.nodes.new("ShaderNodeMix"); a_dot.data_type = 'FLOAT'; a_dot.location = (220, -220)
    nt.links.new(mr_dot.outputs["Result"], a_dot.inputs[0])
    nt.links.new(a_rim.outputs[0], a_dot.inputs[2])
    a_dot.inputs[3].default_value = 1.0
    nt.links.new(a_dot.outputs[0], bsdf.inputs["Alpha"])

    return mat


def get_or_build_rings_pad_material(rebuild=False):
    """Self-contained B&W concentric ring debug material (does not depend on external scene materials)."""
    mat = bpy.data.materials.get(PAD_RINGS_MAT_NAME)
    if mat is not None and not rebuild:
        return mat
    if mat is not None:
        bpy.data.materials.remove(mat)

    mat = ownership.new_node_material(PAD_RINGS_MAT_NAME)
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial"); out.location = (700, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (420, 0)
    bsdf.inputs["Roughness"].default_value = 0.7
    nt.links.new(bsdf.outputs[0], out.inputs[0])

    a_phi = nt.nodes.new("ShaderNodeAttribute"); a_phi.location = (-460, 0)
    a_phi.attribute_name = "slime_phi"

    mul = nt.nodes.new("ShaderNodeMath"); mul.operation = 'MULTIPLY'; mul.location = (-240, 0)
    nt.links.new(a_phi.outputs["Fac"], mul.inputs[0])
    mul.inputs[1].default_value = 28.0

    frac = nt.nodes.new("ShaderNodeMath"); frac.operation = 'FRACT'; frac.location = (-60, 0)
    nt.links.new(mul.outputs[0], frac.inputs[0])

    ramp = nt.nodes.new("ShaderNodeValToRGB"); ramp.location = (120, 0)
    ramp.color_ramp.interpolation = 'CONSTANT'
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.04, 0.04, 0.04, 1.0)
    ramp.color_ramp.elements[1].position = 0.5
    ramp.color_ramp.elements[1].color = (0.94, 0.94, 0.94, 1.0)
    nt.links.new(frac.outputs[0], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def build_slime_pads_object(col, ctrl_col, obj_name, pad_specs, visual_mode='CLEAN',
                            ctrl_prefix="SlimePad_Ctrl_", group_uid="", existing_ob=None):
    """Create `obj_name` mesh with `pad_specs` and paired empties in `ctrl_col` (protecting any user objects!)."""
    old = existing_ob if (existing_ob is not None and ownership.is_datablock_valid(existing_ob, bpy.data.objects)) else bpy.data.objects.get(obj_name)
    if old is not None:
        if not group_uid or ownership.is_owned_by(old, group_uid, role="slime_obj"):
            ownership.safe_remove_object(old, group_uid, owned_cols={col}, allowed_roles="slime_obj")

    if group_uid:
        ownership.safe_clear_owned_objects(ctrl_col, group_uid, allowed_roles="ctrl_empty")
    else:
        for o in list(ctrl_col.objects):
            if o.type == 'EMPTY' and o.name.startswith(ctrl_prefix):
                bpy.data.objects.remove(o, do_unlink=True)

    final_name = ownership.pick_unique_name(bpy.data.objects, obj_name, group_uid) if group_uid else obj_name
    me_name = ownership.pick_unique_name(bpy.data.meshes, final_name, group_uid) if group_uid else final_name
    me = bpy.data.meshes.new(me_name)
    ob = bpy.data.objects.new(final_name, me)
    if group_uid:
        ownership.tag_owned(me, group_uid, "slime_obj_data")
        ownership.tag_owned(ob, group_uid, "slime_obj")
    col.objects.link(ob)
    ownership.register_instance(col, ob)

    bm = bmesh.new()
    try:
        for idx, spec in enumerate(pad_specs):
            cx, cy, rx, ry, ang_deg, tcx, tcy, tang_deg = spec
            add_pad_to_bmesh(bm, cx, cy, rx, ry, math.radians(ang_deg))
            create_ctrl_empty(ctrl_col, idx, tcx, tcy, math.radians(tang_deg),
                              prefix=ctrl_prefix, group_uid=group_uid)

        bm.normal_update()
        bm.to_mesh(me)
    finally:
        bm.free()
    me.update()

    write_topology_attributes(me, len(pad_specs))
    _stamp_order(me, _get_ctrl_empties(ctrl_col, group_uid))

    mat = get_or_build_clean_pad_material() if visual_mode == 'CLEAN' else get_or_build_rings_pad_material()
    ob.data.materials.append(mat)
    # Prevent accidental 3D tilting of the simulation object itself in Object Mode
    ob.lock_location = (True, True, True)
    ob.lock_rotation = (True, True, True)
    ob.lock_scale = (True, True, True)
    return ob


def _stage_pad_change(ob, count, edit):
    staged = ob.data.copy()
    bm = bmesh.new()
    try:
        bm.from_mesh(ob.data)
        bm.verts.ensure_lookup_table()
        edit(bm)
        bm.normal_update()
        bm.to_mesh(staged)
        write_topology_attributes(staged, count)
        validate_topology(staged)
        return staged
    except Exception:
        bpy.data.meshes.remove(staged)
        raise
    finally:
        bm.free()


def _swap_mesh(ob, staged, uid):
    old = ob.data
    ob.data = staged
    if not old.users and ownership.is_owned_by(old, uid, "slime_obj_data"):
        name = old.name
        bpy.data.meshes.remove(old)
        staged.name = name


def append_pad_at_pos(slime_ob, ctrl_col, cx, cy, radius=0.28, aspect=1.0, angle_deg=0.0,
                      ctrl_prefix="SlimePad_Ctrl_", group_uid=""):
    """Append one editable circle/ellipse pad + paired empty at exact 2D sim coordinate `(cx, cy)`."""
    controls = validate_controls(slime_ob, ctrl_col, group_uid)
    if bpy.context.mode == 'EDIT_MESH':
        bpy.ops.object.mode_set(mode='OBJECT')
    n_old = len(controls)
    aspect = max(0.3, min(4.0, float(aspect)))
    rx = radius * math.sqrt(aspect)
    ry = radius / math.sqrt(aspect)
    ang_rad = math.radians(angle_deg)

    staged = _stage_pad_change(slime_ob, n_old+1,
                               lambda bm: add_pad_to_bmesh(bm, float(cx), float(cy), rx, ry, ang_rad))
    emp = None
    try:
        emp = create_ctrl_empty(ctrl_col, n_old, float(cx), float(cy), ang_rad,
                                prefix=ctrl_prefix, group_uid=group_uid, replace=False)
        controls.append(emp)
        _stamp_order(staged, controls)
        ensure_instance_order(controls, ctrl_prefix)
        _swap_mesh(slime_ob, staged, group_uid)
    except Exception:
        if not staged.users:
            bpy.data.meshes.remove(staged)
            if emp:
                ownership.safe_remove_object(emp, group_uid, {ctrl_col}, "ctrl_empty")
        raise

    bpy.context.scene.frame_set(0)
    slime_ob.update_tag()
    bpy.context.view_layer.update()
    return n_old + 1, emp


def append_pad(slime_ob, ctrl_col, orig_ref_ob=None, radius=0.28, aspect=1.0, angle_deg=0.0,
               ctrl_prefix="SlimePad_Ctrl_", group_uid=""):
    """Append one editable circle/ellipse pad + paired empty without disturbing existing edits."""
    n_old = len(slime_ob.data.vertices) // PER
    if orig_ref_ob and len(orig_ref_ob.data.vertices) > 0:
        pts = [orig_ref_ob.matrix_world @ v.co for v in orig_ref_ob.data.vertices]
        cx = sum(p.x for p in pts) / len(pts)
        cy = sum(p.y for p in pts) / len(pts)
    else:
        cx, cy = 0.0, 0.0

    ang_off = n_old * 1.25
    cx += 0.20 * math.cos(ang_off)
    cy += 0.16 * math.sin(ang_off)
    return append_pad_at_pos(slime_ob, ctrl_col, cx, cy, radius=radius, aspect=aspect,
                             angle_deg=angle_deg, ctrl_prefix=ctrl_prefix, group_uid=group_uid)


def remove_pad_at_index(slime_ob, ctrl_col, pad_idx=None, ctrl_prefix="SlimePad_Ctrl_", group_uid=""):
    """
    Safely remove pad `pad_idx` (or the last pad if None) and its paired empty,
    allowing deletion ALL THE WAY DOWN TO 0 PADS! Renumbers remaining owned empties cleanly
    without ever touching user objects placed inside `ctrl_col`.
    """
    empties = validate_controls(slime_ob, ctrl_col, group_uid)
    if not empties:
        return 0
    if pad_idx is None:
        pad_idx = len(empties) - 1
    if not 0 <= pad_idx < len(empties):
        raise ValueError(_PAIR_ERROR)
    if bpy.context.mode == 'EDIT_MESH':
        bpy.ops.object.mode_set(mode='OBJECT')
    target = empties.pop(pad_idx)
    n_new = len(empties)

    def remove(bm):
        bmesh.ops.delete(bm, geom=bm.verts[pad_idx * PER:(pad_idx + 1) * PER], context='VERTS')

    staged = _stage_pad_change(slime_ob, n_new, remove)
    _stamp_order(staged, empties)
    _swap_mesh(slime_ob, staged, group_uid)
    ownership.safe_remove_object(target, group_uid, owned_cols={ctrl_col}, allowed_roles="ctrl_empty")
    for i, ob in enumerate(empties):
        ob[ownership.PAD_SLOT] = i
    ensure_instance_order(empties, ctrl_prefix)

    bpy.context.scene.frame_set(0)
    slime_ob.update_tag()
    bpy.context.view_layer.update()
    return n_new


def remove_last_pad(slime_ob, ctrl_col, ctrl_prefix="SlimePad_Ctrl_", group_uid=""):
    """Safely remove the last pad and its paired empty (allows deleting down to 0 pads!)."""
    return remove_pad_at_index(slime_ob, ctrl_col, pad_idx=None, ctrl_prefix=ctrl_prefix, group_uid=group_uid)


def move_single_pad_base_to(slime_ob, pad_idx, tx, ty):
    """Fast shift of a single pad's base mesh vertices to `(tx, ty, 0)` (used for paused Frame-0 live drag!)."""
    if slime_ob is None or slime_ob.type != 'MESH' or slime_ob.mode != 'OBJECT':
        return False
    me = slime_ob.data
    n_blobs = len(me.vertices) // PER
    if pad_idx < 0 or pad_idx >= n_blobs:
        return False
    base = pad_idx * PER
    outer_start = base + 1 + (RINGS - 1) * NSEG
    cx = sum(me.vertices[outer_start + s].co.x for s in range(NSEG)) / NSEG
    cy = sum(me.vertices[outer_start + s].co.y for s in range(NSEG)) / NSEG
    dx = float(tx) - cx
    dy = float(ty) - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return False
    for k in range(PER):
        v = me.vertices[base + k]
        v.co.x += dx
        v.co.y += dy
        v.co.z = 0.0
    me.update()
    slime_ob.update_tag()
    return True


def sync_empties_to_edited_pads(slime_ob, ctrl_col, group_uid=""):
    """Align every owned control empty XY to the current Edit-Mode centroid of its paired pad."""
    if bpy.context.mode == 'EDIT_MESH':
        bpy.ops.object.mode_set(mode='OBJECT')

    n_blobs = len(slime_ob.data.vertices) // PER
    empties = _get_ctrl_empties(ctrl_col, group_uid=group_uid)
    count = min(n_blobs, len(empties))
    for b in range(count):
        outer_start = b * PER + 1 + (RINGS - 1) * NSEG
        pts = [slime_ob.data.vertices[outer_start + s].co for s in range(NSEG)]
        empties[b].location.x = sum(p.x for p in pts) / NSEG
        empties[b].location.y = sum(p.y for p in pts) / NSEG
        empties[b].location.z = 0.0
    bpy.context.scene.frame_set(0)
    bpy.context.view_layer.update()
    return count


def sync_pads_to_empties(slime_ob, ctrl_col, sync_rotation=True, group_uid=""):
    """
    Reverse sync: move (and optionally rotate) each pad's base mesh in `slime_ob`
    to match its paired control empty's XY location & Z rotation, flattening to Z=0.
    Resets empty Z rotation to 0 after baking rotation into base mesh so repeat clicks
    use the intended rotation at frame 0.
    """
    if bpy.context.mode == 'EDIT_MESH':
        bpy.ops.object.mode_set(mode='OBJECT')

    me = slime_ob.data
    n_blobs = len(me.vertices) // PER
    empties = _get_ctrl_empties(ctrl_col, group_uid=group_uid)
    count = min(n_blobs, len(empties))

    for b in range(count):
        emp = empties[b]
        emp.location.z = 0.0
        tx, ty = float(emp.location.x), float(emp.location.y)
        rz = float(emp.rotation_euler.z) if sync_rotation else 0.0
        ca, sa = math.cos(rz), math.sin(rz)

        base = b * PER
        outer_start = base + 1 + (RINGS - 1) * NSEG
        cx = sum(me.vertices[outer_start + s].co.x for s in range(NSEG)) / NSEG
        cy = sum(me.vertices[outer_start + s].co.y for s in range(NSEG)) / NSEG

        for k in range(PER):
            v = me.vertices[base + k]
            dx = v.co.x - cx
            dy = v.co.y - cy
            if abs(rz) > 1e-5:
                rx = dx * ca - dy * sa
                ry = dx * sa + dy * ca
                v.co.x = tx + rx
                v.co.y = ty + ry
            else:
                v.co.x = tx + dx
                v.co.y = ty + dy
            v.co.z = 0.0

        if sync_rotation and abs(rz) > 1e-5:
            emp.rotation_euler.x = 0.0
            emp.rotation_euler.y = 0.0
            emp.rotation_euler.z = 0.0

    me.update()
    bpy.context.scene.frame_set(0)
    slime_ob.update_tag()
    bpy.context.view_layer.update()
    return count


def _resample_closed_polyline_uniform(poly_xy, n_out=NSEG):
    """Ensure CCW closed polygon and resample uniformly by arc length to `n_out` points."""
    p = np.asarray(poly_xy, dtype=np.float32)
    if len(p) < 3:
        raise ValueError("轮廓点数不足 3 个，无法生成软体片。")
    if not np.all(np.isfinite(p)):
        raise ValueError("轮廓中存在无效坐标。")
    # Center before computing the signed area so distant simulation origins
    # cannot turn a zero-area stroke into a valid contour by cancellation.
    local = p.astype(np.float64) - p[0]
    x, y = local.T
    area = 0.5 * float(np.sum(x * np.roll(y, -1) - y * np.roll(x, -1)))
    if abs(area) < 1e-6:
        raise ValueError("轮廓面积过小或退化为直线，请画出一个闭合区域。")
    if area < 0.0:
        p = p[::-1].copy()

    closed = np.vstack([p, p[0:1]])
    seg = np.diff(closed, axis=0)
    lens = np.hypot(seg[:, 0], seg[:, 1])
    cum = np.concatenate([[0.0], np.cumsum(lens)])
    tot = float(cum[-1])
    if tot < 1e-5:
        raise ValueError("轮廓周长过短。")

    ts = np.linspace(0.0, tot, n_out, endpoint=False, dtype=np.float32)
    out = np.empty((n_out, 2), dtype=np.float32)
    for k, s in enumerate(ts):
        idx = int(np.searchsorted(cum, s, side='right')) - 1
        idx = max(0, min(len(p) - 1, idx))
        seg_l = max(float(lens[idx]), 1e-8)
        f = (float(s) - float(cum[idx])) / seg_l
        out[k] = closed[idx] * (1.0 - f) + closed[idx + 1] * f
    return out


def append_pad_from_contour(slime_ob, ctrl_col, poly_xy, ctrl_prefix="SlimePad_Ctrl_", group_uid=""):
    """
    Convert any user-drawn 2D closed contour `poly_xy` into a standard 1+NSEG*RINGS
    polar-grid soft pad with harmonic-relaxed interior rings + paired control empty.
    """
    if bpy.context.mode == 'EDIT_MESH':
        bpy.ops.object.mode_set(mode='OBJECT')

    rim = _resample_closed_polyline_uniform(poly_xy, n_out=NSEG)
    # Area centroid
    x, y = (rim.astype(np.float64) - rim[0]).T
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    cross = x * yn - y * xn
    area = 0.5 * float(np.sum(cross))
    if not math.isfinite(area) or area < 1e-6:
        raise ValueError("重采样后的轮廓面积过小。")
    cx = float(rim[0, 0]) + float(np.sum((x + xn) * cross)) / (6.0 * area)
    cy = float(rim[0, 1]) + float(np.sum((y + yn) * cross)) / (6.0 * area)

    # Initial linear interpolation from hub to rim, then harmonic-relax interior rings
    # to reduce quad folding for slightly concave shapes.
    rings_xy = np.empty((RINGS, NSEG, 2), dtype=np.float32)
    hub_xy = np.array([cx, cy], dtype=np.float32)
    for j in range(RINGS):
        frac = (j + 1) / RINGS
        rings_xy[j] = hub_xy[None, :] * (1.0 - frac) + rim * frac

    hw = polar_harmonic_weights(RINGS, NSEG)
    for _ in range(24):
        new_r = rings_xy.copy()
        for j in range(RINGS - 1):
            w_in, w_out, w_side = hw[j]
            p_in = np.broadcast_to(hub_xy, (NSEG, 2)) if j == 0 else rings_xy[j - 1]
            p_out = rings_xy[j + 1]
            p_prv = np.roll(rings_xy[j], 1, axis=0)
            p_nxt = np.roll(rings_xy[j], -1, axis=0)
            new_r[j] = w_in * p_in + w_out * p_out + w_side * (p_prv + p_nxt)
        rings_xy = new_r
        hub_xy = rings_xy[0].mean(axis=0)

    original = slime_ob.data
    controls = validate_controls(slime_ob, ctrl_col, group_uid)
    n_old = len(controls)
    bm = bmesh.new()
    try:
        bm.from_mesh(slime_ob.data)
        hub_v = bm.verts.new(Vector((float(hub_xy[0]), float(hub_xy[1]), 0.0)))
        rr = []
        for j in range(RINGS):
            ring_v = [bm.verts.new(Vector((float(rings_xy[j, s, 0]), float(rings_xy[j, s, 1]), 0.0))) for s in range(NSEG)]
            rr.append(ring_v)
        for s in range(NSEG):
            bm.faces.new((hub_v, rr[0][s], rr[0][(s + 1) % NSEG]))
        for j in range(RINGS - 1):
            for s in range(NSEG):
                bm.faces.new((rr[j][s], rr[j][(s + 1) % NSEG], rr[j + 1][(s + 1) % NSEG], rr[j + 1][s]))
        bm.normal_update()
        # Validate the complete new topology on a private mesh. Cancellation
        # must leave the original object, mesh and the source curve untouched.
        staged = original.copy()
        emp = None
        try:
            bm.to_mesh(staged)
            write_topology_attributes(staged, n_old + 1)
            emp = create_ctrl_empty(ctrl_col, n_old, float(hub_xy[0]), float(hub_xy[1]),
                                    prefix=ctrl_prefix, group_uid=group_uid, replace=False)
            validate_topology(staged)
            _stamp_order(staged, controls + [emp])
            ensure_instance_order(controls + [emp], ctrl_prefix)
            slime_ob.data = staged
        except Exception:
            if emp is not None:
                ownership.safe_remove_object(emp, group_uid, {ctrl_col}, "ctrl_empty")
            if staged.users == 0:
                bpy.data.meshes.remove(staged)
            raise
    finally:
        bm.free()
    if original.users == 0 and ownership.is_owned_by(original, group_uid, "slime_obj_data"):
        name = original.name
        bpy.data.meshes.remove(original)
        staged.name = name

    bpy.context.scene.frame_set(0)
    slime_ob.update_tag()
    bpy.context.view_layer.update()
    return n_old + 1, emp

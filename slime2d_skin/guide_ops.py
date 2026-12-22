# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D Guide Curve Operations:
  - 2D Curve Draw brush locked to Z=0 plane
  - 3-in-1 Guide Modes:
      (1) Physical Collision Baffle (edges fed into XPBD solver)
      (2) Hard Flow Guide (influence = 1.0, optional phase lock)
      (3) Soft Trend Guide (influence in 0.0 ~ 1.0 smooth harmonic pull)
  - Closed-stroke to Polar-Grid Soft Pad converter
"""
import math
import uuid

import bpy
from . import diagnostics
import bmesh
import numpy as np
from mathutils import Vector, Quaternion

from . import ownership

GUIDE_COL_NAME = "Slime2D_引导线"
BAFFLE_MESH_NAME = "Slime2D_隔断碰撞边"
FLOW_CURVE_NAME = "Slime2D_流向引导线"
BAFFLE_CURVE_NAME = "Slime2D_物理隔断线"


GUIDE_3D = "guide_3d"
CTRL = "guide_2d_ctrl"
PROJ = "guide_2d_proj"
PAIR_ROLES = (GUIDE_3D, CTRL, PROJ)
PAIR_WARNING = "引导线配对缺失、重复或数据共享。请恢复原配对或新建独立线，原曲线已保留。"


def valid_guide(ob, col, uid, roles=PAIR_ROLES, *, legacy=False):
    """Membership or a property present on every Blender Object is insufficient."""
    if not ob or ob.type != 'CURVE' or ob.library or ob.data is None or ob.data.library:
        return False
    if ob.data.users != 1 or not ownership.is_owned_by(ob, uid, roles):
        return False
    role = ownership.get_role(ob)
    col_role = "guide3d_col" if role == GUIDE_3D else "guide_col"
    if (not ownership.is_owned_by(col, uid, col_role) or col.library
            or col.objects.get(ob.name) != ob
            or not ownership.is_owned_by(ob.data, uid, role + "_data")):
        return False
    gp = ob.slime2d_guide
    return (gp.is_guide and gp.is_control_proxy == (role == CTRL)
            and (legacy or ownership.is_registered(col, ob)))


def _editable_guide(ob):
    if not ob or ob.type != 'CURVE':
        return False
    cols = ob.users_collection
    return len(cols) == 1 and valid_guide(ob, cols[0], ownership.get_owner_uid(ob))


def bind_trio(source, ctrl, proj, key, pair_id=None):
    """Only called on new trios or a verified local migration."""
    token = pair_id or uuid.uuid4().hex
    for ob in (source, ctrl, proj):
        gp = ob.slime2d_guide
        gp.pair_id = token
        gp.source_3d_name = source.name  # human-readable hint for older versions
        if ob != source:
            gp.source_3d_ref = source
    source.slime2d_guide.drawing_key = key


def resolve_trio(ob, col3, col2, uid):
    """Resolve strictly inside this physical group, even before scene detachment."""
    if not ob or not col3 or not col2:
        return None
    role = ownership.get_role(ob)
    if not valid_guide(ob, col3 if role == GUIDE_3D else col2, uid):
        return None
    token = ob.slime2d_guide.pair_id
    if not token:
        return None
    result = []
    for expected, col in ((GUIDE_3D, col3), (CTRL, col2), (PROJ, col2)):
        matches = [o for o in col.objects if ownership.get_role(o) == expected
                   and o.slime2d_guide.pair_id == token and valid_guide(o, col, uid, expected)]
        if len(matches) != 1:
            return None
        result.append(matches[0])
    source, ctrl, proj = result
    if ob not in result or any(len(o.users_collection) != 1 for o in result):
        return None
    if any(o.slime2d_guide.source_3d_ref != source for o in (ctrl, proj)):
        return None
    return source, ctrl, proj


def restore_trios(cfg, *, copied=False):
    """Migrate only complete, unambiguous legacy trios. Never look up a global name."""
    col3, col2, uid = cfg.guide3d_col_ref, cfg.guide_col_ref, cfg.group_uid
    if not col3 or not col2:
        return
    groups = {}
    for col, roles in ((col3, (GUIDE_3D,)), (col2, (CTRL, PROJ))):
        for ob in col.objects:
            if not valid_guide(ob, col, uid, roles, legacy=True):
                continue
            gp = ob.slime2d_guide
            if gp.pair_id:
                if not copied or not ownership.is_registered(col, ob):
                    continue
                key = ("id", gp.pair_id)
            elif gp.source_3d_name and not ownership.has_instance_key(ob):
                key = ("legacy", gp.source_3d_name)
            else:
                continue
            groups.setdefault(key, {}).setdefault(ownership.get_role(ob), []).append(ob)
    for (kind, key), by_role in groups.items():
        if any(len(by_role.get(role, ())) != 1 for role in PAIR_ROLES):
            continue
        src, ctrl, proj = (by_role[role][0] for role in PAIR_ROLES)
        if kind == "legacy":
            for item in (src, ctrl, proj):
                ownership.register_instance(col3 if item == src else col2, item)
            bind_trio(src, ctrl, proj, key)
        else:
            bind_trio(src, ctrl, proj, src.slime2d_guide.drawing_key, pair_id=key)


def get_or_create_guide_col(sim_col, col_name=GUIDE_COL_NAME, group_uid="", existing_col=None):
    col = existing_col if (existing_col is not None and ownership.is_datablock_valid(existing_col, bpy.data.collections)) else None
    if col is None:
        cand = bpy.data.collections.get(col_name)
        if cand is not None and (not group_uid or ownership.is_owned_by(cand, group_uid, role="guide_col")):
            col = cand
    if col is None:
        final_name = ownership.pick_unique_name(bpy.data.collections, col_name, group_uid) if group_uid else col_name
        col = bpy.data.collections.new(final_name)
        if group_uid:
            ownership.tag_owned(col, group_uid, "guide_col")
        if sim_col is not None:
            sim_col.children.link(col)
        else:
            bpy.context.scene.collection.children.link(col)
    elif group_uid and not ownership.is_owned(col):
        ownership.tag_owned(col, group_uid, "guide_col")
    col.hide_viewport = False
    col.hide_render = True
    return col


def _get_or_build_guide_mat(name, color):
    # An unrelated namesake (or a user of our display material) is read-only.
    for mat in bpy.data.materials:
        if mat.get("_slime2d_guide_style") == name:
            return mat
    mat = ownership.new_node_material(name)
    mat["_slime2d_guide_style"] = name
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled'), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = color
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = color
            bsdf.inputs["Emission Strength"].default_value = 0.90
    return mat


def update_guide_visual_style(ob):
    """Color-code guide curve object cleanly: Orange-Red=Baffle, Green=Hard Flow, Cyan-Purple=Soft Trend."""
    if not _editable_guide(ob):
        return
    gp = ob.slime2d_guide
    if getattr(gp, "is_control_proxy", False):
        # 2D control-point proxy never self-renders thick geometry; display comes from exact 3D->2D projection
        ob.data.bevel_depth = 0.0
        ob.hide_render = True
        ob.data.materials.clear()
        return
    if gp.is_baffle:
        mat = _get_or_build_guide_mat("Slime2D_Mat_GuideBaffle", (1.0, 0.30, 0.12, 1.0))
    elif gp.influence >= 0.85:
        mat = _get_or_build_guide_mat("Slime2D_Mat_GuideHard", (0.18, 0.95, 0.45, 1.0))
    else:
        mat = _get_or_build_guide_mat("Slime2D_Mat_GuideSoft", (0.62, 0.48, 1.0, 1.0))
    ob.data.materials.clear()
    ob.data.materials.append(mat)


def get_or_create_guide_curve(guide_col, name, is_baffle=False, influence=0.75,
                              falloff=0.08, phase_lock=False, is_control_proxy=False,
                              source_3d_name="", group_uid="", role=None):
    eff_role = role or ("guide_2d_ctrl" if is_control_proxy else "guide_2d_proj")
    # Creation only. Reuse is exclusively handled by resolve_trio().
    final_name = ownership.pick_unique_name(bpy.data.objects, name, group_uid) if group_uid else name
    cu_name = ownership.pick_unique_name(bpy.data.curves, final_name, group_uid) if group_uid else final_name
    cu = bpy.data.curves.new(cu_name, type='CURVE')
    cu.dimensions = '2D'
    cu.fill_mode = 'NONE'
    cu.bevel_depth = 0.0 if is_control_proxy else 0.010
    cu.bevel_resolution = 1
    cu.resolution_u = 16

    ob = bpy.data.objects.new(final_name, cu)
    ob.location = (0.0, 0.0, 0.0)
    ob.lock_location[2] = True
    ob.lock_rotation[0] = True
    ob.lock_rotation[1] = True
    ob.hide_render = True
    if group_uid:
        ownership.tag_owned(cu, group_uid, f"{eff_role}_data")
        ownership.tag_owned(ob, group_uid, eff_role)
    guide_col.objects.link(ob)
    ownership.register_instance(guide_col, ob)

    if hasattr(ob, "slime2d_guide"):
        gp = ob.slime2d_guide
        gp.is_guide = True
        gp.is_baffle = bool(is_baffle)
        gp.influence = float(influence)
        gp.falloff = float(falloff)
        gp.phase_lock = bool(phase_lock)
        gp.is_control_proxy = bool(is_control_proxy)
        gp.source_3d_name = source_3d_name or ""
    update_guide_visual_style(ob)
    return ob


def flatten_curve_to_z0(ob):
    """Ensure all spline points of a guide curve lie strictly on Z=0 in world space."""
    if not _editable_guide(ob) or ownership.get_role(ob) != CTRL:
        return
    ob.location.z = 0.0
    ob.rotation_euler.x = 0.0
    ob.rotation_euler.y = 0.0
    cu = ob.data
    cu.dimensions = '2D'
    for sp in cu.splines:
        if sp.type == 'BEZIER':
            for bp in sp.bezier_points:
                bp.co.z = 0.0
                bp.handle_left.z = 0.0
                bp.handle_right.z = 0.0
        else:
            for pt in sp.points:
                pt.co.z = 0.0


def selected_closed_spline(ob):
    """Object mode is unambiguous only for one spline. In Edit mode use point selection."""
    if not ob.select_get() or ob.mode not in {'EDIT', 'OBJECT'}:
        return None
    indices = []
    for index, sp in enumerate(ob.data.splines):
        if ob.mode == 'OBJECT':
            selected = True
        elif sp.type == 'BEZIER':
            selected = any(p.select_control_point or p.select_left_handle or p.select_right_handle
                           for p in sp.bezier_points)
        else:
            selected = any(p.select for p in sp.points)
        if selected:
            indices.append(index)
    if len(indices) != 1:
        return None
    sp = ob.data.splines[indices[0]]
    points = sp.bezier_points if sp.type == 'BEZIER' else sp.points
    if sp.type not in {'POLY', 'BEZIER'} or not sp.use_cyclic_u or len(points) < 3:
        return None
    return indices[0]


def _sample_spline_world_2d(ob, sp, step_world=0.025):
    """Evaluate a Blender curve spline into evenly-spaced 2D world points (Mx2 float32)."""
    mw = ob.matrix_world
    pts = []
    if sp.type == 'BEZIER':
        bps = sp.bezier_points
        n = len(bps)
        if n < 2:
            return None
        segs = n if sp.use_cyclic_u else (n - 1)
        for i in range(segs):
            b0 = bps[i]
            b1 = bps[(i + 1) % n]
            p0 = mw @ b0.co
            h0 = mw @ b0.handle_right
            h1 = mw @ b1.handle_left
            p1 = mw @ b1.co
            chord = (p1 - p0).length + (h0 - p0).length + (p1 - h1).length
            sub = max(4, min(64, int(math.ceil(chord / max(step_world, 1e-3)))))
            for k in range(sub):
                t = k / sub
                mt = 1.0 - t
                p = (mt ** 3) * p0 + 3.0 * (mt ** 2) * t * h0 + 3.0 * mt * (t ** 2) * h1 + (t ** 3) * p1
                pts.append((float(p.x), float(p.y)))
        if not sp.use_cyclic_u:
            pend = mw @ bps[-1].co
            pts.append((float(pend.x), float(pend.y)))
    else:
        raw = [mw @ Vector((pt.co.x, pt.co.y, 0.0)) for pt in sp.points]
        if len(raw) < 2:
            return None
        n = len(raw)
        segs = n if sp.use_cyclic_u else (n - 1)
        for i in range(segs):
            p0, p1 = raw[i], raw[(i + 1) % n]
            ln = (p1 - p0).length
            sub = max(1, min(32, int(math.ceil(ln / max(step_world, 1e-3)))))
            for k in range(sub):
                t = k / sub
                p = p0.lerp(p1, t)
                pts.append((float(p.x), float(p.y)))
        if not sp.use_cyclic_u:
            pts.append((float(raw[-1].x), float(raw[-1].y)))

    if len(pts) < 2:
        return None
    # Deduplicate near-identical consecutive samples
    clean = [pts[0]]
    for p in pts[1:]:
        if math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-5:
            clean.append(p)
    if len(clean) < 2:
        return None
    return np.array(clean, dtype=np.float32)


def collect_guide_strokes(guide_col, global_influence=0.75, global_falloff=0.08):
    """
    Collect all visible guide curve strokes in `guide_col`.
    Returns list of dicts:
      {pts: Mx2 float32, cyclic: bool, is_baffle: bool, influence: float, falloff: float, phase_lock: bool, obj: Object}
    """
    strokes = []
    if guide_col is None:
        return strokes
    for ob in guide_col.objects:
        if (not valid_guide(ob, guide_col, ownership.get_owner_uid(guide_col), PROJ)
                or ob.hide_viewport or ob.hide_get()):
            continue
        gp = ob.slime2d_guide
        source = gp.source_3d_ref
        if (not source or not gp.pair_id or source.slime2d_guide.pair_id != gp.pair_id
                or not ownership.is_owned_by(source, ownership.get_owner_uid(guide_col), GUIDE_3D)
                or not _editable_guide(source) or not source.data.splines
                or source.hide_viewport or source.hide_get()):
            continue
        is_baffle = bool(gp.is_baffle) if gp else False
        infl = float(gp.influence) if gp else float(global_influence)
        falloff = float(gp.falloff) if gp else float(global_falloff)
        phase_lock = bool(gp.phase_lock) if gp else False

        for sp in ob.data.splines:
            pts = _sample_spline_world_2d(ob, sp, step_world=0.025)
            if pts is not None and len(pts) >= 2:
                strokes.append({
                    "pts": pts,
                    "cyclic": bool(sp.use_cyclic_u),
                    "is_baffle": is_baffle,
                    "influence": max(0.0, min(1.0, infl)),
                    "falloff": max(0.01, falloff),
                    "phase_lock": phase_lock,
                    "obj": ob,
                })
    return strokes


def rebuild_baffle_collision_mesh(sim_col, guide_col, baffle_mesh_name=BAFFLE_MESH_NAME,
                                  group_uid="", existing_ob=None):
    """
    Rebuild the hidden 2D edge mesh `baffle_mesh_name` from all `is_baffle == True` curves.
    Use an empty mesh as the GN baffle input when no baffles exist.
    """
    ob = existing_ob if (existing_ob is not None and ownership.is_datablock_valid(existing_ob, bpy.data.objects) and existing_ob.type == 'MESH') else None
    if ob is not None and group_uid and (ob.library or ob.override_library or not sim_col
            or sim_col.objects.get(ob.name) != ob or not ownership.is_owned_by(ob, group_uid, "baffle_mesh")
            or (ownership.has_instance_key(ob) and not ownership.is_registered(sim_col, ob))):
        ob = None
    if ob is None and not group_uid:
        cand = bpy.data.objects.get(baffle_mesh_name)
        if cand is not None and cand.type == 'MESH':
            ob = cand
    if ob is None:
        final_name = ownership.pick_unique_name(bpy.data.objects, baffle_mesh_name, group_uid) if group_uid else baffle_mesh_name
        me_name = ownership.pick_unique_name(bpy.data.meshes, final_name, group_uid) if group_uid else final_name
        me = bpy.data.meshes.new(me_name)
        ob = bpy.data.objects.new(final_name, me)
        if group_uid:
            ownership.tag_owned(me, group_uid, "baffle_mesh_data")
            ownership.tag_owned(ob, group_uid, "baffle_mesh")
        if sim_col is not None:
            sim_col.objects.link(ob)
            ownership.register_instance(sim_col, ob)
        else:
            bpy.context.scene.collection.objects.link(ob)
    else:
        me = ob.data

    strokes = collect_guide_strokes(guide_col)
    bm = bmesh.new()
    staged = None
    try:
        for st in strokes:
            if not st["is_baffle"]:
                continue
            pts = st["pts"]
            vs = [bm.verts.new(Vector((float(px), float(py), 0.0))) for px, py in pts]
            for i in range(len(vs) - 1):
                try:
                    bm.edges.new((vs[i], vs[i + 1]))
                except ValueError:
                    pass
            if st["cyclic"] and len(vs) >= 3:
                try:
                    bm.edges.new((vs[-1], vs[0]))
                except ValueError:
                    pass
    
        staged = bpy.data.meshes.new(baffle_mesh_name)
        ownership.tag_owned(staged, group_uid, "baffle_mesh_data")
        bm.to_mesh(staged)
        staged.update()
        ob.data = staged
    finally:
        bm.free()
        if staged is not None and not staged.users:
            bpy.data.meshes.remove(staged)
    if (not me.library and not me.users
            and ownership.is_owned_by(me, group_uid, "baffle_mesh_data")):
        bpy.data.meshes.remove(me)
    me = ob.data

    ob.location = (0.0, 0.0, 0.0)
    ob.rotation_euler = (0.0, 0.0, 0.0)
    ob.scale = (1.0, 1.0, 1.0)
    ob.display_type = 'WIRE'
    ob.hide_set(True)
    ob.hide_render = True
    ob.update_tag()
    return ob, len(me.edges)


def enter_2d_curve_draw_mode(context, curve_ob, ref_ob=None, sim_scale=3.0):
    """Switch cleanly to Top Orthographic 2D Curve Draw mode on `curve_ob` locked to Z=0."""
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    flatten_curve_to_z0(curve_ob)
    bpy.ops.object.select_all(action='DESELECT')
    curve_ob.select_set(True)
    context.view_layer.objects.active = curve_ob
    bpy.ops.object.mode_set(mode='EDIT')

    # Configure Curve Draw brush to project cleanly onto Z=0 cursor plane
    try:
        context.scene.cursor.location.z = 0.0
        cps = context.tool_settings.curve_paint_settings
        cps.curve_type = 'BEZIER'
        cps.depth_mode = 'CURSOR'
        cps.error_threshold = 4
        cps.use_corners_detect = False
        bpy.ops.wm.tool_set_by_id(name="builtin.draw")
    except (AttributeError, TypeError, ReferenceError, RuntimeError) as exc:
        diagnostics.report("guide_ops.paint_tool", exc)

    sp = context.space_data
    if sp and sp.type == 'VIEW_3D' and sp.region_3d:
        r3d = sp.region_3d
        r3d.view_perspective = 'ORTHO'
        r3d.view_rotation = Quaternion((1.0, 0.0, 0.0, 0.0))
        if ref_ob and ref_ob.type == 'MESH' and len(ref_ob.data.vertices) > 0:
            pts = [ref_ob.matrix_world @ v.co for v in ref_ob.data.vertices]
            cx = 0.5 * (min(p.x for p in pts) + max(p.x for p in pts))
            cy = 0.5 * (min(p.y for p in pts) + max(p.y for p in pts))
            r3d.view_location = Vector((cx, cy, 0.0))
            r3d.view_distance = max(3.5, sim_scale * 1.35)

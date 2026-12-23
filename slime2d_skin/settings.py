# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Persistent Blender settings, guarded property callbacks and deferred updates."""

import bpy
from .i18n import CTX
from bpy.props import (
    BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty,
)
from . import (
    pad_ops, solver_gn, uv_wall, guide_ops, surface_map, ownership, l4_jobs, preview, bindings, diagnostics,
)
from .bindings import (
    _ensure_group_ready, _get_bump_sh_ng, _get_sim_col, _get_slime_obj, _get_xpbd_mod_name,
    _get_xpbd_ng, _poll_mesh, _set_collection_tree_hide, _sync_baffle_to_solver, group_names,
)


def _prepare_group_for_prop_write(cfg, context):
    """
    Guarantee `cfg` is claimed & detached from any `FULL_COPY` sibling scene BEFORE mutating
    any material, shader node group, modifier, or collection from a Property update callback!
    Completely decoupled from `live_3d_sync` and `is_frozen`.
    """
    sc = getattr(cfg, "id_data", None)
    if not isinstance(sc, bpy.types.Scene):
        sc = getattr(context, "scene", None) if context is not None else getattr(bpy.context, "scene", None)
    if sc is not None:
        _ensure_group_ready(sc, cfg, allow_mutate=True)


# ---------------------------------------------------------------------------
# Property Update Callbacks (scoped strictly to `self` group via direct refs!)
# ---------------------------------------------------------------------------
_writes_paused = l4_jobs.writes_paused
_deferred_updates = set()


def _main_update(callback):
    def guarded(self, context):
        if _writes_paused():
            # Never keep a live RNA reference across undo or file loads.
            _deferred_updates.add((callback, self.as_pointer()))
            return
        callback(self, context)
    return guarded


def _flush_updates():
    if not _deferred_updates:
        return
    pending = _deferred_updates.copy()
    _deferred_updates.difference_update(pending)
    refs = {cfg.as_pointer(): cfg for sc in bpy.data.scenes for cfg in sc.slime2d_groups}
    if any(cb.__name__ == "_upd_guide_obj" for cb, _ in pending):
        for ob in bpy.data.objects:
            if ob.type == 'CURVE' and ownership.is_owned(ob):
                refs[ob.slime2d_guide.as_pointer()] = ob.slime2d_guide
    for cb, key in sorted(pending, key=lambda item: item[0].__name__):
        if key in refs:
            try:
                cb(refs[key], bpy.context)
            except Exception as exc:
                diagnostics.report("deferred." + cb.__name__, exc, refs[key])


@_main_update
def _keep_bound_target(self, context):
    if (self.bound_target or self.sim_col_ref) and self.target_obj != self.bound_target:
        self.target_obj = self.bound_target


def _set_render_visibility(cfg):
    ob = _get_slime_obj(cfg)
    if ob is not None:
        ob.hide_render = cfg.is_frozen or not cfg.render_pads


@_main_update
def _upd_frozen(self, context):
    _prepare_group_for_prop_write(self, context)
    sim_col = _get_sim_col(self)
    _set_collection_tree_hide(sim_col, self.is_frozen, group_uid=self.group_uid)
    slime_ob = _get_slime_obj(self)
    if slime_ob:
        mod = slime_ob.modifiers.get(_get_xpbd_mod_name(self))
        if mod is not None:
            mod.show_viewport = not bool(self.is_frozen)
    _set_render_visibility(self)
    _refresh_live(self)


@_main_update
def _upd_hardness(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Hardness", float(self.hardness))


@_main_update
def _upd_deform(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Deformability", float(self.deformability))


@_main_update
def _upd_rot_k(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Rotation Stiffness", float(self.rot_stiffness))


@_main_update
def _upd_iters(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Iterations", int(self.iterations))


@_main_update
def _upd_gap(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Disk Gap", float(self.disk_gap))


@_main_update
def _upd_en_wall(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Enable Wall", bool(self.enable_wall))


@_main_update
def _upd_en_baffles(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Enable Baffles", bool(self.enable_baffles))


@_main_update
def _upd_baf_margin(self, context):
    _prepare_group_for_prop_write(self, context)
    solver_gn.set_gn_modifier_input(_get_slime_obj(self), _get_xpbd_mod_name(self), "Baffle Margin", float(self.baffle_margin))


@_main_update
def _upd_pad_visual(self, context):
    _prepare_group_for_prop_write(self, context)
    ob = _get_slime_obj(self)
    if not ob:
        return
    mat = (pad_ops.get_or_build_clean_pad_material()
           if self.pad_visual == 'CLEAN'
           else pad_ops.get_or_build_rings_pad_material())
    ob.data.materials.clear()
    ob.data.materials.append(mat)
    ng = _get_xpbd_ng(self)
    if ng:
        for n in ng.nodes:
            if n.bl_idname == 'GeometryNodeSetMaterial' and n.label == "Viewport Pad Material":
                n.inputs[2].default_value = mat
                break
    ob.update_tag()


def _refresh_live(cfg):
    if cfg.target_obj and cfg.uv_transfer_ng_ref:
        preview.update(cfg.id_data, cfg.target_obj)


@_main_update
def _upd_display_mode(self, context):
    _prepare_group_for_prop_write(self, context)
    gn = group_names(self.gid)
    uv_wall.update_bump_shader_params(
        use_l4=(self.display_mode == 'L4'),
        bump_sh_group_name=gn["bump_sh_ng"],
        bump_sh_ng=_get_bump_sh_ng(self),
        group_uid=self.group_uid,
    )
    _refresh_live(self)


@_main_update
def _upd_preview_subdiv(self, context):
    if not self.target_obj or not self.uv_transfer_ng_ref:
        return
    _prepare_group_for_prop_write(self, context)
    preview.update(self.id_data, self.target_obj, activate=self)


@_main_update
def _upd_bump_params(self, context):
    _prepare_group_for_prop_write(self, context)
    gn = group_names(self.gid)
    uv_wall.update_bump_shader_params(
        ridge_density=float(self.ridge_density),
        bump_strength=float(self.bump_strength),
        bump_distance=float(self.bump_distance),
        bump_sh_group_name=gn["bump_sh_ng"],
        bump_sh_ng=_get_bump_sh_ng(self),
        group_uid=self.group_uid,
    )


_GUIDE_PROP_BUSY = False


@_main_update
def _upd_guide_obj(self, context):
    global _GUIDE_PROP_BUSY
    ob = getattr(self, "id_data", None)
    sc = getattr(context, "scene", None)
    if (_GUIDE_PROP_BUSY or bindings._DETACH_BUSY or not ob or ob.type != 'CURVE' or not self.is_guide
            or not ownership.is_owned(ob) or not sc or not hasattr(sc, "slime2d_groups")
            or sc.objects.get(ob.name) != ob):
        return
    _GUIDE_PROP_BUSY = True
    try:
        for cfg in sc.slime2d_groups:
            if not ownership.is_owned_by(ob, cfg.group_uid):
                continue
            _ensure_group_ready(sc, cfg)
            trio = guide_ops.resolve_trio(ob, cfg.guide3d_col_ref, cfg.guide_col_ref, cfg.group_uid)
            if not trio:
                continue
            source, ctrl, proj = trio
            guide_ops.update_guide_visual_style(ob)
            for dst in trio:
                if dst != ob:
                    surface_map._copy_guide_props(ob, dst, is_control_proxy=(dst == ctrl),
                                                  source_3d_name=source.name)
            _sync_baffle_to_solver(cfg)
            return
    finally:
        _GUIDE_PROP_BUSY = False


def _upd_active_idx(self, context):
    # Property callbacks run after the registration of all RNA types.
    from .live_sync import _reset_sync_snap
    _reset_sync_snap()


# ---------------------------------------------------------------------------
# Per-Guide-Object Properties
# ---------------------------------------------------------------------------
class Slime2DGuideProps(bpy.types.PropertyGroup):
    is_guide: BoolProperty(name="RidgeFlow Guide", translation_context=CTX, default=False)
    is_control_proxy: BoolProperty(
        name="2D Control Curve", translation_context=CTX,
        default=False,
        description="Edit control points and handles in 2D. The precise projection from 3D is used for display and baking",
    )
    source_3d_name: StringProperty(name="Paired 3D Curve", translation_context=CTX, default="")
    source_3d_ref: PointerProperty(type=bpy.types.Object)
    pair_id: StringProperty(default="")
    drawing_key: StringProperty(default="")
    is_baffle: BoolProperty(
        name="Use as Barrier", translation_context=CTX,
        default=False,
        description="Make this guide collide with the simulated discs to compress or shape them",
        update=_upd_guide_obj,
    )
    influence: FloatProperty(
        name="Guide Influence", translation_context=CTX,
        default=0.75, min=0.0, max=1.0, step=5, precision=2,
        description="At 0, ridges spread out from discs. Increase the value to steer the ridges. At 1, they follow the stroke closely",
        update=_upd_guide_obj,
    )
    falloff: FloatProperty(
        name="Influence Radius", translation_context=CTX,
        default=0.08, min=0.015, max=0.50, step=1, precision=3,
        description="Gaussian radius of the guide in simulation space. Higher values give a wider transition",
        update=_upd_guide_obj,
    )
    phase_lock: BoolProperty(
        name="Lock Ridge to Guide", translation_context=CTX,
        default=False,
        description="At an influence of 0.5 or higher, try to align a single continuous ridge crest with the stroke",
        update=_upd_guide_obj,
    )


# ---------------------------------------------------------------------------
# Per-Group Simulation Settings PropertyGroup
# ---------------------------------------------------------------------------
class Slime2DSettings(bpy.types.PropertyGroup):
    gid: StringProperty(name="Group ID", translation_context=CTX, default="G01")
    group_uid: StringProperty(name="Unique Internal ID", translation_context=CTX, default="")
    origin_scene_name: StringProperty(name="Source Scene", translation_context=CTX, default="")
    name: StringProperty(name="Group Name", translation_context=CTX, default="模拟组 G01")
    island_attr_name: StringProperty(name="Island Mask Attribute", translation_context=CTX, default="")
    phi_attr_name: StringProperty(name="Live Phase Attribute", translation_context=CTX, default="")
    uv_transfer_mod_name: StringProperty(name="UV Transfer Modifier", translation_context=CTX, default="")
    bump_inject_label: StringProperty(name="Bump Group Label", translation_context=CTX, default="")
    mat_status_msg: StringProperty(name="Material Notes", translation_context=CTX, default="")
    l4_pack_status: StringProperty(name="L4 Packing Status", translation_context=CTX, default="")
    needs_replay: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    l4_status_msg: StringProperty(name="L4 Status", translation_context=CTX, default="", options={'SKIP_SAVE'})
    sync_error_key: StringProperty(name="Sync Error Type", translation_context=CTX, default="")
    sync_error_msg: StringProperty(name="Sync Error Details", translation_context=CTX, default="")
    sync_error_count: IntProperty(name="Occurrences", translation_context=CTX, default=0)

    # Direct datablock references (immune to user renames & deleted/recreated G01 collisions)
    sim_col_ref: PointerProperty(type=bpy.types.Collection)
    ctrl_col_ref: PointerProperty(type=bpy.types.Collection)
    guide_col_ref: PointerProperty(type=bpy.types.Collection)
    guide3d_col_ref: PointerProperty(type=bpy.types.Collection)
    guide_bindings_checked: BoolProperty(default=False, options={'HIDDEN'})
    mark_col_ref: PointerProperty(type=bpy.types.Collection)
    slime_obj_ref: PointerProperty(type=bpy.types.Object)
    wall_exp_ref: PointerProperty(type=bpy.types.Object)
    wall_orig_ref: PointerProperty(type=bpy.types.Object)
    wall_exp_rib_ref: PointerProperty(type=bpy.types.Object)
    uv_frame_ref: PointerProperty(type=bpy.types.Object)
    baffle_obj_ref: PointerProperty(type=bpy.types.Object)
    xpbd_ng_ref: PointerProperty(type=bpy.types.NodeTree)
    uv_transfer_ng_ref: PointerProperty(type=bpy.types.NodeTree)
    bump_sh_ng_ref: PointerProperty(type=bpy.types.NodeTree)
    l4_img_ref: PointerProperty(type=bpy.types.Image)
    preview_mat_ref: PointerProperty(type=bpy.types.Material)

    is_frozen: BoolProperty(
        name="Freeze and Hide Simulation", translation_context=CTX,
        default=False,
        description="Pause this group and hide its 2D workspace and 3D markers. Its ridges still render on the model",
        update=_upd_frozen,
    )

    # Section 1: Target & UV Island
    bound_target: PointerProperty(type=bpy.types.Object, options={'HIDDEN'})
    render_pads: BoolProperty(name="Render Discs", translation_context=CTX, default=False, update=_upd_frozen,
                              description="Include helper discs in the final render. Frozen groups always hide them")
    target_obj: PointerProperty(
        name="Target Mesh", translation_context=CTX,
        description="A UV-mapped mesh such as a hand or foot to receive the ridges",
        type=bpy.types.Object,
        poll=_poll_mesh, update=_keep_bound_target,
    )
    active_uv_name: StringProperty(name="Simulation UV Map", translation_context=CTX, default="")
    island_idx: IntProperty(
        name="UV Island", translation_context=CTX,
        description="Index of the UV island, sorted by area from largest to smallest. Select faces in Edit Mode to detect the island",
        default=0, min=0,
    )
    island_count: IntProperty(name="Island Count", translation_context=CTX, default=0)
    wall_scale: FloatProperty(
        name="Wall Scale", translation_context=CTX,
        description="Scale the collision wall around the UV island center. Values above 1 let discs extend past the UV boundary for more natural edges",
        default=1.28, min=0.80, max=2.50, step=2, precision=2,
    )
    wall_inflate: FloatProperty(
        name="Wall Offset", translation_context=CTX,
        description="Expand the wall along the outward normals. If the contour intersects itself, use a distance field instead",
        default=0.05, min=-0.10, max=0.50, step=1, precision=3,
    )
    preserve_material: BoolProperty(
        name="Keep Material + Bump", translation_context=CTX,
        description="Keep the current materials and textures. Insert a ridge bump group before the Normal input of the Principled BSDF",
        default=True,
    )
    sim_ox: FloatProperty(name="Simulation Offset X", translation_context=CTX, default=-4.2, precision=2)
    sim_oy: FloatProperty(name="Simulation Offset Y", translation_context=CTX, default=-1.5, precision=2)
    sim_scale: FloatProperty(name="Simulation UV Scale", translation_context=CTX, default=3.0, min=0.5, max=20.0, precision=2)

    # Section 2: Multi-Pad Management
    new_pad_radius: FloatProperty(name="Disc Radius", translation_context=CTX, default=0.28, min=0.08, max=0.90, step=2, precision=2)
    new_pad_aspect: FloatProperty(
        name="Aspect Ratio", translation_context=CTX, default=1.00, min=0.35, max=3.50, step=5, precision=2,
        description="Use 1 for a circle or try 1.5 to 2.5 for an ellipse",
    )
    new_pad_angle: FloatProperty(name="Initial Angle (°)", translation_context=CTX, default=0.0, min=-180.0, max=180.0, step=500, precision=1)
    pad_visual: EnumProperty(
        name="Disc Display", translation_context=CTX,
        items=[
            ('CLEAN', "Centers", "Show a translucent disc, a thin outline and a distinct whorl center. The 3D ridges are unaffected"),
            ('RINGS', "Debug Rings", "Show concentric rings to inspect how compression propagates through the disc"),
        ],
        default='CLEAN',
        update=_upd_pad_visual,
    )
    lock_2d_edit: BoolProperty(
        name="Lock Edits to XY", translation_context=CTX,
        description="Constrain move and scale to XY, rotate around Z and flatten the discs to Z = 0. Other meshes are unaffected",
        default=True,
    )
    live_3d_sync: BoolProperty(
        name="Sync Markers and Empties", translation_context=CTX,
        description="Moving a 3D marker drives its 2D control empty and snaps the marker to the surface. Moving the empty updates the marker",
        default=True,
    )

    # Section 3: Guide Curves Defaults
    guide_default_influence: FloatProperty(
        name="Default Influence", translation_context=CTX, default=0.75, min=0.0, max=1.0, step=5, precision=2,
        description="Influence for new flow guides. At 0, ridges spread out from discs. At 1, they follow the stroke closely",
    )
    guide_default_falloff: FloatProperty(
        name="Default Radius", translation_context=CTX, default=0.08, min=0.015, max=0.50, step=1, precision=3,
        description="Gaussian influence radius for new guides",
    )

    # Section 4: Physics Feel
    hardness: FloatProperty(
        name="Hardness", translation_context=CTX, default=0.35, min=0.0, max=1.0, step=2, precision=2,
        description="How strongly the disc recovers its shape. At 0 it holds dents, at 0.35 it springs back and at 1 it recovers quickly",
        update=_upd_hardness,
    )
    deformability: FloatProperty(
        name="Deformability", translation_context=CTX, default=0.75, min=0.0, max=1.0, step=2, precision=2,
        description="Higher values let discs flatten on contact. Lower values let each disc move aside with less change in shape",
        update=_upd_deform,
    )
    rot_stiffness: FloatProperty(
        name="Rotation Stiffness", translation_context=CTX, default=4.0, min=0.0, max=20.0, step=50, precision=1,
        description="How closely the disc follows its control empty as it rotates. Set to 0 for free rotation",
        update=_upd_rot_k,
    )
    iterations: IntProperty(
        name="Solver Iterations", translation_context=CTX, default=12, min=4, max=36,
        description="Try 8–12 for interactive editing or 16–24 for the final simulation",
        update=_upd_iters,
    )
    disk_gap: FloatProperty(
        name="Disc Gap", translation_context=CTX, default=0.035, min=0.0, max=0.25, step=1, precision=3,
        description="Gap between compressed discs. Each disc reserves half the gap",
        update=_upd_gap,
    )
    enable_wall: BoolProperty(
        name="Enable Wall Collisions", translation_context=CTX, default=True,
        update=_upd_en_wall,
    )
    enable_baffles: BoolProperty(
        name="Barrier Collisions", translation_context=CTX, default=True,
        update=_upd_en_baffles,
    )
    baffle_margin: FloatProperty(
        name="Barrier Gap", translation_context=CTX, default=0.035, min=0.005, max=0.20, step=1, precision=3,
        update=_upd_baf_margin,
    )

    # Section 5: Dual-Channel Preview & L4 Output
    display_mode: EnumProperty(
        name="Surface Preview", translation_context=CTX,
        items=[
            ('L4', "L4 Map", "Use the latest L4 ridge height map. Ridges may break across UV seams"),
            ('LIVE', "Live GN", "Update the 3D bump preview as you move control empties or markers"),
        ],
        default='L4',
        update=_upd_display_mode,
    )
    # Existing files keep their saved inputs. Only new groups opt in by default.
    preview_auto: BoolProperty(
        name="Auto Subdivision", translation_context=CTX, default=False,
        description="Set live sampling from the bound UV island and the smallest disc. Groups on the same mesh share one subdivision step",
        update=_upd_preview_subdiv,
    )
    preview_subdiv: IntProperty(
        name="Subdivision Level", translation_context=CTX, default=0, min=0, max=preview.MAX_LEVEL,
        description="Set a manual preview level. Zero adds no subdivision. Shared mesh and face count limits still apply",
        update=_upd_preview_subdiv,
    )
    preview_effective: IntProperty(default=0)
    preview_note: StringProperty(default="")
    fill_mode: EnumProperty(
        name="L4 Fill Mode", translation_context=CTX,
        items=[
            ('WALL', "Inside Wall", "Generate ridges inside the expanded wall using the compression field and flow guides"),
            ('FULL', "Full UV Canvas", "Extend the field smoothly over the entire 0–1 UV square"),
            ('DISKS', "Discs and Gaps", "Show ridges only on the discs and at junctions between adjacent discs"),
        ],
        default='WALL',
    )
    wall_align: FloatProperty(
        name="Wall Alignment", translation_context=CTX, default=0.15, min=0.0, max=1.0, step=5, precision=2,
        description="Bend outer ridges to follow the wall. At 0, ridges can cross the boundary freely",
    )
    ridge_density: FloatProperty(
        name="Ridge Density", translation_context=CTX, default=48.0, min=15.0, soft_max=200.0, max=400.0, step=100, precision=1,
        description="Ridge cycles per simulation unit, up to 400. Raise the resolution limit for denser ridges",
        update=_upd_bump_params,
    )
    auto_res: BoolProperty(
        name="Auto Resolution", translation_context=CTX, default=True,
        description="Match the resolution to ridge density, aiming for about 7.8 pixels between ridge crests",
    )
    auto_res_cap: EnumProperty(
        name="Resolution Limit", translation_context=CTX,
        items=[
            ('1600', "1600 px (Fast)", "Up to 1600 × 1600 for quick tests"),
            ('2048', "2048 px (Recommended)", "Up to 2048 × 2048 for a balance of speed and detail"),
            ('3072', "3072 px (Fine)", "Up to 3072 × 3072 for dense palm and sole ridges"),
            ('4096', "4096 px (Ultra)", "Up to 4096 × 4096 for very dense detail on small islands. Takes longer to compute"),
        ],
        default='2048',
    )
    manual_res: IntProperty(name="Map Size", translation_context=CTX, default=1024, min=256, max=4096, step=64)
    gabor_mode: EnumProperty(
        name="Gabor Iteration Mode", translation_context=CTX, default='AUTO',
        items=[('AUTO', "Auto", "Increase passes with ridge density, using the specified minimum as in earlier versions"),
               ('MANUAL', "Manual", "Use exactly the specified number of passes. Fewer passes are faster but may leave gaps")])
    gabor_iters: IntProperty(name="Gabor Iterations", translation_context=CTX, default=22, min=8, max=50)
    l4_flow: EnumProperty(
        name="Ridge Transitions", translation_context=CTX, default='CLASSIC',
        items=[('CLASSIC', "Classic", "Use the v1.4.3 behavior. Refresh L4 to apply"),
               ('ELASTIC', "Elastic", "Adjust direction, spacing and compression between turns and adjacent flow guides. Refresh L4 to apply")])
    l4_pressure: FloatProperty(
        name="Pressure", translation_context=CTX, default=1.0, min=0.0, max=2.0, precision=2, step=5,
        description="Let overlapping influence regions push ridges apart. At 0, transitions still align. Try 1 to start. Refresh L4 to apply")
    hairpin_note: StringProperty(default="", options={'SKIP_SAVE'})
    hairpin_outer: FloatProperty(
        name="Outer Ridges", translation_context=CTX, default=0.0, min=0.0, max=1.0, precision=3, step=1,
        description="Add straight ridges from the outside of a hairpin turn inward. At zero inner amount, the core stays curved. Inner ridges take priority. Refresh L4 to apply",
    )
    hairpin_split: FloatProperty(
        name="Hairpin Ridges", translation_context=CTX, default=0.0, min=0.0, max=1.0, precision=3, step=1,
        description="At 0, ridges form nested curves inside a hairpin. Increase to add more straight ridges toward the tip. Refresh L4 to apply",
    )
    bump_strength: FloatProperty(
        name="Bump Strength", translation_context=CTX, default=0.90, min=0.0, max=2.0, step=5, precision=2,
        update=_upd_bump_params,
    )
    bump_distance: FloatProperty(
        name="Bump Distance", translation_context=CTX, default=0.020, min=0.001, max=0.15, step=1, precision=3,
        update=_upd_bump_params,
    )
    compact_pack: BoolProperty(
        name="Compress Packed Map", translation_context=CTX, default=True,
        description="Try lossless ZIP compression in a temporary EXR for float L4 maps of 1024 px or larger. Use it only if smaller than the default packed image")
    auto_pack: BoolProperty(
        name="Auto Pack L4", translation_context=CTX, default=True,
        description="Pack the L4 map into the .blend after a refresh so the texture remains available when the file reopens",
    )

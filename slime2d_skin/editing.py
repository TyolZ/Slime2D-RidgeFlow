# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Disc, marker, curve and planar editing operators."""

import math
import bpy
from .i18n import CTX, report_detail, rpt
import bmesh
from mathutils import Vector, Quaternion
from bpy.props import EnumProperty
from . import pad_ops, guide_ops, surface_map, ownership
from .bindings import (
    _get_ctrl_col, _get_guide3d_col, _get_guide_col, _get_island_attr, _get_mark_col,
    _get_sim_col, _get_slime_obj, _get_wall_exp_rib, _get_wall_orig, _pads_ready,
    _sync_baffle_to_solver, get_active_group, group_names,
)
from .settings import _refresh_live
from .live_sync import (
    _CURVE_FP_CACHE, _clear_group_sync_error, _is_editing_slime, _record_group_sync_error,
    _reset_sync_snap,
)


class SLIME2D_OT_add_pad(bpy.types.Operator):
    bl_idname = "slime2d.addon_add_pad"
    bl_label = "Add Disc"
    bl_translation_context = CTX
    bl_description = "Add a circular or elliptical soft disc and its control empty to this group"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg, check_mapping=True):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not slime_ob or not ctrl_col:
            self.report({'WARNING'}, rpt("Create a 2D simulator for this group first."))
            return {'CANCELLED'}
        try:
            n_tot, emp = pad_ops.append_pad(
                slime_ob, ctrl_col,
                orig_ref_ob=_get_wall_orig(cfg),
                radius=cfg.new_pad_radius, aspect=cfg.new_pad_aspect, angle_deg=cfg.new_pad_angle,
                ctrl_prefix=gn["ctrl_prefix"],
                group_uid=guid,
            )
            sim_col = _get_sim_col(cfg)
            mark_col = _get_mark_col(cfg)
            if cfg.target_obj and mark_col:
                mcol, _ = surface_map.sync_3d_marker_names(
                    sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                    uv_name=(cfg.active_uv_name or None),
                    mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                    island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
                )
                cfg.mark_col_ref = mcol
                _reset_sync_snap()
            _refresh_live(cfg)
            self.report({'INFO'}, rpt("[{}] Added disc {} ({})", cfg.gid, n_tot, emp.name))
        except (RuntimeError, ValueError, ReferenceError) as e:
            self.report({'ERROR'}, report_detail(e))
            return {'CANCELLED'}
        return {'FINISHED'}


class SLIME2D_OT_remove_pad(bpy.types.Operator):
    bl_idname = "slime2d.addon_remove_pad"
    bl_label = "Remove Disc"
    bl_translation_context = CTX
    bl_description = "Remove the disc for the selected control empty or 3D marker. With no selection, remove the last disc. You can remove all discs"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg, check_mapping=True):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not slime_ob or not ctrl_col:
            return {'CANCELLED'}

        pad_idx = None
        act = context.active_object
        if act is not None:
            empties = ownership.list_owned_objects(ctrl_col, guid, role="ctrl_empty") if guid else sorted(list(ctrl_col.objects), key=lambda o: o.name)
            if act in empties:
                pad_idx = empties.index(act)
            else:
                mark_col = _get_mark_col(cfg)
                if mark_col:
                    marks = ownership.list_owned_objects(mark_col, guid, role="mark_3d") if guid else sorted(list(mark_col.objects), key=lambda o: o.name)
                    if act in marks:
                        pad_idx = marks.index(act)

        if act and act.type == 'EMPTY' and pad_idx is None:
            self.report({'WARNING'}, rpt("The selected empty belongs to another group. No disc was removed."))
            return {'CANCELLED'}
        n_rem = pad_ops.remove_pad_at_index(
            slime_ob, ctrl_col, pad_idx=pad_idx, ctrl_prefix=gn["ctrl_prefix"], group_uid=guid
        )
        sim_col = _get_sim_col(cfg)
        mark_col = _get_mark_col(cfg)
        if cfg.target_obj and mark_col:
            mcol, _ = surface_map.sync_3d_marker_names(
                sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=(cfg.active_uv_name or None),
                mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
            )
            cfg.mark_col_ref = mcol
            _reset_sync_snap()
        _refresh_live(cfg)
        self.report({'INFO'}, rpt("[{}] Disc removed. Discs left: {}", cfg.gid, n_rem) + (rpt(" (guides only)") if n_rem == 0 else ""))
        return {'FINISHED'}


class SLIME2D_OT_toggle_3d_markers(bpy.types.Operator):
    bl_idname = "slime2d.toggle_3d_markers"
    bl_label = "Refresh 3D Markers"
    bl_translation_context = CTX
    bl_description = "Create spherical empties on the target surface. Move them to update the 2D discs without displaying discs in 3D"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg, check_mapping=True):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        sim_col = _get_sim_col(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not cfg.target_obj or not sim_col or not ctrl_col:
            self.report({'WARNING'}, rpt("Create a 2D simulator first."))
            return {'CANCELLED'}
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'ERROR'}, rpt("[{}] Could not refresh the 3D markers. {} {}", cfg.gid, report_detail(detail), report_detail(rec)))
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        mcol, cnt = surface_map.rebuild_all_3d_markers(
            sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
            uv_name=(cfg.active_uv_name or None),
            mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
            island_attr_name=isl_attr, group_uid=guid, existing_mark_col=_get_mark_col(cfg),
        )
        cfg.mark_col_ref = mcol
        _clear_group_sync_error(cfg)
        _reset_sync_snap()
        self.report({'INFO'}, rpt("[{}] Created markers on '{}'. Total: {}", cfg.gid, cfg.target_obj.name, cnt))
        return {'FINISHED'}


class SLIME2D_OT_add_pad_at_3d_cursor(bpy.types.Operator):
    bl_idname = "slime2d.add_pad_at_3d_cursor"
    bl_label = "Place Disc at 3D Cursor"
    bl_translation_context = CTX
    bl_description = "Shift-right-click the target surface to place the 3D cursor, then add a 3D marker and a matching 2D disc here"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        sim_col = _get_sim_col(cfg)
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not cfg.target_obj or not sim_col or not slime_ob or not ctrl_col:
            self.report({'WARNING'}, rpt("Create a 2D simulator first."))
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        mapper = surface_map.get_cached_mapper(
            cfg.target_obj, uv_name=(cfg.active_uv_name or None),
            island_attr_name=isl_attr, group_uid=guid,
        )
        if mapper is None:
            reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
            _record_group_sync_error(cfg, reason or "MAPPER_BUILD_ERROR", detail or "无法建立 3D 表面与 UV 的映射关系。", rec)
            self.report({'ERROR'}, rpt("[{}] Projection failed. {} {}", cfg.gid, report_detail(detail or '无法建立 3D 表面与 UV 的映射关系。'), report_detail(rec)))
            return {'CANCELLED'}

        res = mapper.world_3d_to_sim_2d(context.scene.cursor.location, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale)
        if res is None:
            self.report({'WARNING'}, rpt("Could not project the 3D cursor onto the target surface."))
            return {'CANCELLED'}
        sx, sy, loc_3d, nrm_3d, in_isl = res
        if not in_isl:
            self.report({'WARNING'}, rpt("The 3D cursor lies outside the selected UV island. Shift-right-click the intended surface to place the cursor."))
            return {'CANCELLED'}

        n_tot, emp = pad_ops.append_pad_at_pos(
            slime_ob, ctrl_col, sx, sy,
            radius=cfg.new_pad_radius, aspect=cfg.new_pad_aspect, angle_deg=cfg.new_pad_angle,
            ctrl_prefix=gn["ctrl_prefix"], group_uid=guid,
        )
        _refresh_live(cfg)
        mark_col = surface_map.get_or_create_mark_col(
            sim_col, col_name=gn["mark_col"], group_uid=guid, existing_col=_get_mark_col(cfg)
        )
        cfg.mark_col_ref = mark_col
        owned_marks = ownership.list_owned_objects(mark_col, guid, role="mark_3d") if guid else list(mark_col.objects)
        if len(owned_marks) != n_tot - 1:
            surface_map.rebuild_all_3d_markers(
                sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=(cfg.active_uv_name or None),
                mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
            )
        else:
            mk = surface_map.create_3d_marker(
                mark_col, cfg.target_obj, n_tot - 1, loc_3d, nrm_3d,
                bbox_diag=mapper.bbox_diag, mark_prefix=gn["mark_prefix"], group_uid=guid,
            )
            bpy.ops.object.select_all(action='DESELECT')
            mk[ownership.PAD_CONTROL] = ownership.pad_key(emp)
            mk.select_set(True)
            context.view_layer.objects.active = mk

        _reset_sync_snap()
        self.report({'INFO'}, rpt("[{}] Placed disc {} on the surface ({})", cfg.gid, n_tot, emp.name))
        return {'FINISHED'}


class SLIME2D_OT_sync_empties(bpy.types.Operator):
    bl_idname = "slime2d.addon_sync_empties"
    bl_label = "Align Empties"
    bl_translation_context = CTX
    bl_description = "After reshaping discs in Edit Mode, move the control empties and 3D markers to their disc centers"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg, check_mapping=True):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not slime_ob or not ctrl_col:
            return {'CANCELLED'}
        cnt = pad_ops.sync_empties_to_edited_pads(slime_ob, ctrl_col, group_uid=guid)
        _refresh_live(cfg)
        sim_col = _get_sim_col(cfg)
        mark_col = _get_mark_col(cfg)
        if cfg.target_obj and mark_col:
            mcol, _ = surface_map.rebuild_all_3d_markers(
                sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=(cfg.active_uv_name or None),
                mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
            )
            cfg.mark_col_ref = mcol
            _reset_sync_snap()
        self.report({'INFO'}, rpt("[{}] Control empties aligned to disc centers: {}", cfg.gid, cnt))
        return {'FINISHED'}


class SLIME2D_OT_sync_pads_to_empties(bpy.types.Operator):
    bl_idname = "slime2d.addon_sync_pads_to_empties"
    bl_label = "Align Discs"
    bl_translation_context = CTX
    bl_description = "After positioning empties or markers in Object Mode, match the discs to the empties at frame 0, including rotation"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not slime_ob or not ctrl_col:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg):
            return {'CANCELLED'}
        cnt = pad_ops.sync_pads_to_empties(slime_ob, ctrl_col, sync_rotation=True, group_uid=cfg.group_uid)
        self.report({'INFO'}, rpt("[{}] Discs aligned to control empties: {}. Rotations synced and frame 0 reset.", cfg.gid, cnt))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Unified 3D <-> 2D Guide Curve Operators (Separate 3D/2D Entry, 1:1 Interoperable!)
# ---------------------------------------------------------------------------

class SLIME2D_OT_draw_3d_guide(bpy.types.Operator):
    bl_idname = "slime2d.draw_3d_guide"
    bl_label = "Draw 3D Guide"
    bl_translation_context = CTX
    bl_description = "Draw a flow guide or barrier on the surface. Edit either the 3D curve or its matching 2D controls to update the projection"
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(
        name="3D Stroke Type", translation_context=CTX,
        items=[
            ('FLOW', "3D Flow Guide", "Draw a curve on the surface to steer the ridges"),
            ('BAFFLE', "3D Collision Barrier", "Draw a barrier on the surface to block and compress discs"),
            ('NEW', "New 3D Guide", "Start a separate guide with linked 3D and 2D controls"),
        ],
        default='FLOW',
    )

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        sim_col = _get_sim_col(cfg)
        if not cfg.target_obj or sim_col is None:
            self.report({'WARNING'}, rpt("Create a 2D simulator first."))
            return {'CANCELLED'}

        col_3d = surface_map.get_or_create_3d_guide_col(
            sim_col, col_name=gn["guide3d_col"], group_uid=guid, existing_col=_get_guide3d_col(cfg)
        )
        cfg.guide3d_col_ref = col_3d
        guide_col = guide_ops.get_or_create_guide_col(
            sim_col, col_name=gn["guide_col"], group_uid=guid, existing_col=_get_guide_col(cfg)
        )
        cfg.guide_col_ref = guide_col
        mapper = surface_map.get_cached_mapper(
            cfg.target_obj, uv_name=(cfg.active_uv_name or None),
            island_attr_name=isl_attr, group_uid=guid,
        )
        bdiag = mapper.bbox_diag if mapper else 2.0

        if self.mode == 'BAFFLE':
            ob3d, _, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, gn["baffle3d_curve"],
                is_baffle=True, influence=0.35, falloff=cfg.guide_default_falloff,
                phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = rpt("[{}] Draw a red-orange 3D barrier. Its 2D controls and projection update automatically.", cfg.gid)
        elif self.mode == 'NEW':
            idx = sum(1 for o in col_3d.objects if o.type == 'CURVE')
            name = f"Slime2D_{cfg.gid}_引导线_{idx:02d}"
            while bpy.data.objects.get(name) is not None:
                idx += 1
                name = f"Slime2D_{cfg.gid}_引导线_{idx:02d}"
            ob3d, _, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, name,
                is_baffle=False, influence=cfg.guide_default_influence,
                falloff=cfg.guide_default_falloff, phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = rpt("[{}] Started linked guide '{}' in 3D.", cfg.gid, ob3d.name)
        else:
            ob3d, _, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, gn["flow3d_curve"],
                is_baffle=False, influence=cfg.guide_default_influence,
                falloff=cfg.guide_default_falloff, phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = rpt("[{}] Draw a flow guide on the surface. Its 2D controls and projection update automatically.", cfg.gid)

        if ob3d is None:
            self.report({'WARNING'}, report_detail(guide_ops.PAIR_WARNING))
            return {'CANCELLED'}
        surface_map.enter_3d_surface_draw_mode(context, ob3d)
        _CURVE_FP_CACHE[ob3d.name] = surface_map.curve_geometry_fingerprint(ob3d)
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class SLIME2D_OT_sync_3d_guides(bpy.types.Operator):
    bl_idname = "slime2d.sync_3d_guides"
    bl_label = "Finish 3D and Sync to 2D"
    bl_translation_context = CTX
    bl_description = "Sync the 3D curves, handles and projections to the 2D workspace and update barrier edges"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        sim_col = _get_sim_col(cfg)
        if not cfg.target_obj or sim_col is None:
            self.report({'WARNING'}, rpt("Create a 2D simulator first."))
            return {'CANCELLED'}
        active = context.active_object
        if (active and active.type == 'CURVE'
                and not guide_ops.resolve_trio(active, cfg.guide3d_col_ref, cfg.guide_col_ref, guid)):
            self.report({'WARNING'}, report_detail(guide_ops.PAIR_WARNING))
            return {'CANCELLED'}
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'ERROR'}, rpt("[{}] 3D to 2D projection failed. {} {}", cfg.gid, report_detail(detail), report_detail(rec)))
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        n_cu, n_seg = surface_map.sync_all_3d_guides_to_2d(
            sim_col, cfg.target_obj, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
            uv_name=(cfg.active_uv_name or None),
            guide3d_col_name=gn["guide3d_col"],
            guide_col_name=gn["guide_col"],
            ctrl_2d_prefix=gn["ctrl2d_prefix"],
            synced_2d_prefix=gn["synced2d_prefix"],
            island_attr_name=isl_attr, group_uid=guid,
            existing_col_3d=_get_guide3d_col(cfg), existing_guide_col=_get_guide_col(cfg),
        )
        if n_cu < 0:
            self.report({'WARNING'}, rpt("No visible guide or valid UV island found. Kept the previous projection."))
            return {'CANCELLED'}
        _, n_edges = _sync_baffle_to_solver(cfg)
        _clear_group_sync_error(cfg)
        _CURVE_FP_CACHE.clear()
        context.scene.frame_set(0)
        context.view_layer.update()
        self.report({'INFO'}, rpt("[{}] 3D guides synced to 2D: {}. Projected segments: {}. Barrier edges: {}.", cfg.gid, n_cu, n_seg, n_edges))
        return {'FINISHED'}


class SLIME2D_OT_clear_3d_guides(bpy.types.Operator):
    bl_idname = "slime2d.clear_3d_guides"
    bl_label = "Clear Guides"
    bl_translation_context = CTX
    bl_description = "Remove only linked guides created by RidgeFlow in this group. Keep other objects in the collection"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        guid = cfg.group_uid
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        cnt = 0
        protected = []
        col_3d = _get_guide3d_col(cfg)
        col_2d = _get_guide_col(cfg)
        if col_3d is not None:
            cnt += ownership.safe_clear_owned_objects(
                col_3d, guid, allowed_roles=("guide_3d",),
                fallback_col=context.scene.collection, protected_log=protected,
            )
        if col_2d is not None:
            cnt += ownership.safe_clear_owned_objects(
                col_2d, guid, allowed_roles=("guide_2d_ctrl", "guide_2d_proj", "guide_2d_legacy", "guide_2d"),
                fallback_col=context.scene.collection, protected_log=protected,
            )
        _sync_baffle_to_solver(cfg)
        _CURVE_FP_CACHE.clear()
        context.scene.frame_set(0)
        if protected:
            self.report({'WARNING'}, rpt("[{}] Removed {} RidgeFlow guides. Kept {} other objects.", cfg.gid, cnt, len(protected)))
        else:
            self.report({'INFO'}, rpt("[{}] Cleared the guides in this group. Curve data-blocks removed: {}.", cfg.gid, cnt))
        return {'FINISHED'}


class SLIME2D_OT_draw_guide(bpy.types.Operator):
    bl_idname = "slime2d.draw_guide"
    bl_label = "Draw 2D Guide"
    bl_translation_context = CTX
    bl_description = "Edit points and handles in the 2D top view. The curve syncs to the surface and projects back to 2D"
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(
        name="2D Stroke Type", translation_context=CTX,
        items=[
            ('FLOW', "2D Flow Guide", "Edit flow guide points in 2D and sync them to the 3D surface"),
            ('BAFFLE', "2D Collision Barrier", "Edit a barrier in 2D and sync it to the 3D surface"),
            ('NEW', "New 2D Guide", "Start a separate guide with linked 2D and 3D controls"),
        ],
        default='FLOW',
    )

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        sim_col = _get_sim_col(cfg)
        if sim_col is None or cfg.target_obj is None:
            self.report({'WARNING'}, rpt("Click Create First Simulator or Create 2D Simulator first."))
            return {'CANCELLED'}

        col_3d = surface_map.get_or_create_3d_guide_col(
            sim_col, col_name=gn["guide3d_col"], group_uid=guid, existing_col=_get_guide3d_col(cfg)
        )
        cfg.guide3d_col_ref = col_3d
        guide_col = guide_ops.get_or_create_guide_col(
            sim_col, col_name=gn["guide_col"], group_uid=guid, existing_col=_get_guide_col(cfg)
        )
        cfg.guide_col_ref = guide_col
        mapper = surface_map.get_cached_mapper(
            cfg.target_obj, uv_name=(cfg.active_uv_name or None),
            island_attr_name=isl_attr, group_uid=guid,
        )
        bdiag = mapper.bbox_diag if mapper else 2.0

        if self.mode == 'BAFFLE':
            ob3d, ob2d_ctrl, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, gn["baffle3d_curve"],
                is_baffle=True, influence=0.35, falloff=cfg.guide_default_falloff,
                phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = rpt("[{}] Draw a barrier using the 2D controls. The curve syncs to the surface.", cfg.gid)
        elif self.mode == 'NEW':
            idx = sum(1 for o in col_3d.objects if o.type == 'CURVE')
            name = f"Slime2D_{cfg.gid}_引导线_{idx:02d}"
            while bpy.data.objects.get(name) is not None:
                idx += 1
                name = f"Slime2D_{cfg.gid}_引导线_{idx:02d}"
            ob3d, ob2d_ctrl, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, name,
                is_baffle=False, influence=cfg.guide_default_influence,
                falloff=cfg.guide_default_falloff, phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = rpt("[{}] Started linked guide '{}' in 2D.", cfg.gid, ob3d.name)
        else:
            ob3d, ob2d_ctrl, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, gn["flow3d_curve"],
                is_baffle=False, influence=cfg.guide_default_influence,
                falloff=cfg.guide_default_falloff, phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = rpt("[{}] Draw a flow guide using the 2D controls. The curve syncs to the surface.", cfg.gid)

        if ob3d is None or ob2d_ctrl is None:
            self.report({'WARNING'}, report_detail(guide_ops.PAIR_WARNING))
            return {'CANCELLED'}
        if len(ob3d.data.splines) > 0 and len(ob2d_ctrl.data.splines) == 0 and mapper is not None:
            surface_map.sync_3d_curve_to_2d_ctrl(ob3d, ob2d_ctrl, mapper, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale)

        ref_ob = _get_wall_exp_rib(cfg) or _get_slime_obj(cfg)
        guide_ops.enter_2d_curve_draw_mode(context, ob2d_ctrl, ref_ob=ref_ob, sim_scale=cfg.sim_scale)
        _CURVE_FP_CACHE[ob2d_ctrl.name] = surface_map.curve_geometry_fingerprint(ob2d_ctrl)
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class SLIME2D_OT_finish_guide_draw(bpy.types.Operator):
    bl_idname = "slime2d.finish_guide_draw"
    bl_label = "Finish 2D and Sync to 3D"
    bl_translation_context = CTX
    bl_description = "Flatten the 2D controls to Z = 0, finish editing, sync points and handles to 3D, and update the projection and barrier edges"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        sim_col = _get_sim_col(cfg)
        act = context.active_object
        guide_col, col_3d = cfg.guide_col_ref, cfg.guide3d_col_ref
        n_synced = 0
        if not guide_col or not col_3d or not sim_col:
            self.report({'WARNING'}, rpt("Create and select a 2D control curve in this group first."))
            return {'CANCELLED'}
        if act and act.type == 'CURVE':
            targets = [act]
        else:
            targets = [ob for ob in guide_col.objects
                       if ownership.is_owned_by(ob, guid, guide_ops.CTRL)]
        for ob in targets:
            trio = guide_ops.resolve_trio(ob, col_3d, guide_col, guid)
            if not trio or ob != trio[1]:
                self.report({'WARNING'}, report_detail(guide_ops.PAIR_WARNING))
                return {'CANCELLED'}
        if not targets:
            self.report({'WARNING'}, rpt("No 2D control curve in the current group."))
            return {'CANCELLED'}
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'ERROR'}, rpt("[{}] 2D to 3D projection failed. {} {}", cfg.gid, report_detail(detail), report_detail(rec)))
            return {'CANCELLED'}
        mapper = surface_map.get_cached_mapper(
            cfg.target_obj, uv_name=(cfg.active_uv_name or None),
            island_attr_name=isl_attr, group_uid=guid, force_rebuild=True,
        )
        if mapper is None:
            self.report({'WARNING'}, rpt("Could not build a UV mapping for this group."))
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for ob2d_ctrl in targets:
            guide_ops.flatten_curve_to_z0(ob2d_ctrl)
            count = surface_map.sync_single_2d_ctrl_to_3d(
                sim_col, cfg.target_obj, ob2d_ctrl, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=(cfg.active_uv_name or None),
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                mapper=mapper, island_attr_name=isl_attr, group_uid=guid,
                existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            if count < 1:
                self.report({'WARNING'}, rpt("The curve produced no valid projection. Check its control points and the UV island."))
                return {'CANCELLED'}
            n_synced += 1

        _, n_edges = _sync_baffle_to_solver(cfg)
        _CURVE_FP_CACHE.clear()
        context.scene.frame_set(0)
        context.view_layer.update()
        self.report({'INFO'}, rpt("[{}] 2D control curves synced to 3D: {}. Projection updated. Barrier edges: {}.", cfg.gid, n_synced, n_edges))
        return {'FINISHED'}


class SLIME2D_OT_guide_to_pad(bpy.types.Operator):
    bl_idname = "slime2d.guide_to_pad"
    bl_label = "Convert Closed Guide to Disc"
    bl_translation_context = CTX
    bl_description = "Create a disc from a closed guide in this group and keep the stroke. If it has several splines, select just one in Edit Mode"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg, check_mapping=True):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        guide_col = _get_guide_col(cfg)
        col_3d = _get_guide3d_col(cfg)
        sim_col = _get_sim_col(cfg)
        if not slime_ob or not ctrl_col:
            self.report({'WARNING'}, rpt("Create a 2D simulator first."))
            return {'CANCELLED'}

        target_curve = context.active_object
        trio = guide_ops.resolve_trio(target_curve, col_3d, guide_col, guid)
        if not trio or target_curve == trio[2]:
            self.report({'WARNING'}, rpt("Select a separate 3D guide or 2D control curve from this group."))
            return {'CANCELLED'}
        sp_idx = guide_ops.selected_closed_spline(target_curve)
        if sp_idx is None:
            self.report({'WARNING'}, rpt("Select a closed spline with at least three points. If there are several splines, select only one in Edit Mode."))
            return {'CANCELLED'}
        if (not cfg.target_obj or cfg.target_obj.type != 'MESH'
                or not cfg.target_obj.data.uv_layers.get(cfg.active_uv_name)
                or not cfg.target_obj.data.attributes.get(isl_attr)):
            self.report({'WARNING'}, rpt("Check the target mesh and UV map, then update the wall."))
            return {'CANCELLED'}
        if (not ownership.is_owned_by(slime_ob, guid, "slime_obj") or slime_ob.data.users != 1
                or not ownership.is_owned_by(slime_ob.data, guid, "slime_obj_data")
                or not ownership.is_owned_by(ctrl_col, guid, "ctrl_col")):
            self.report({'WARNING'}, rpt("The disc data is shared or its owner is unclear. Conversion canceled."))
            return {'CANCELLED'}

        src_mode = '3D' if target_curve == trio[0] else '2D'
        try:
            if src_mode == '3D':
                pts = surface_map.project_3d_spline_to_2d_contour(
                    cfg.target_obj, target_curve, sp_idx, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                    uv_name=(cfg.active_uv_name or None), island_attr_name=isl_attr, group_uid=guid,
                )
            else:
                # Sample the source read-only. Never flatten, remove or resync it on conversion.
                pts = guide_ops._sample_spline_world_2d(
                    target_curve, target_curve.data.splines[sp_idx], step_world=0.02)
                mapper = surface_map.get_cached_mapper(
                    cfg.target_obj, uv_name=(cfg.active_uv_name or None),
                    island_attr_name=isl_attr, group_uid=guid)
                if pts is not None and mapper:
                    for x, y in pts:
                        hit = mapper.sim_2d_to_world_3d(x, y, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale)
                        if hit is None or not math.isfinite(hit[2]) or hit[2] > 1e-5:
                            pts = None
                            break
                else:
                    pts = None
            if pts is None or len(pts) < 3:
                raise ValueError("请确保完整的闭合轮廓位于当前 UV 岛内。")
            n_tot, emp = pad_ops.append_pad_from_contour(
                slime_ob, ctrl_col, pts, ctrl_prefix=gn["ctrl_prefix"], group_uid=guid
            )
        except (ValueError, OverflowError) as e:
            self.report({'WARNING'}, rpt("Cannot create a disc. {}", report_detail(e)))
            return {'CANCELLED'}
        except RuntimeError as e:
            self.report({'WARNING'}, rpt("Conversion failed. {}", report_detail(e)))
            return {'CANCELLED'}

        _sync_baffle_to_solver(cfg)
        _CURVE_FP_CACHE.clear()
        mark_col = _get_mark_col(cfg)
        if cfg.target_obj and mark_col:
            mcol, _ = surface_map.sync_3d_marker_names(
                sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=(cfg.active_uv_name or None),
                mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
            )
            cfg.mark_col_ref = mcol
            _reset_sync_snap()
        _refresh_live(cfg)
        self.report({'INFO'}, rpt("[{}] Converted the closed {} outline to disc {} ({}). Kept the original stroke.", cfg.gid, src_mode, n_tot, emp.name))
        return {'FINISHED'}


class SLIME2D_OT_clear_guides(bpy.types.Operator):
    bl_idname = "slime2d.clear_guides"
    bl_label = "Clear All Guides"
    bl_translation_context = CTX
    bl_description = "Delete all linked 3D and 2D guides and their projections in this group"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        return bpy.ops.slime2d.clear_3d_guides()

class SLIME2D_OT_edit_translate_2d(bpy.types.Operator):
    bl_idname = "slime2d.edit_translate_2d"
    bl_label = "Move in XY (Z = 0)"
    bl_translation_context = CTX
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if not _is_editing_slime(context):
            return {'PASS_THROUGH'}
        bpy.ops.transform.translate('INVOKE_DEFAULT', constraint_axis=(True, True, False), orient_type='GLOBAL')
        return {'FINISHED'}


class SLIME2D_OT_edit_rotate_2d(bpy.types.Operator):
    bl_idname = "slime2d.edit_rotate_2d"
    bl_label = "Rotate Around Z"
    bl_translation_context = CTX
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if not _is_editing_slime(context):
            return {'PASS_THROUGH'}
        bpy.ops.transform.rotate('INVOKE_DEFAULT', constraint_axis=(False, False, True), orient_type='GLOBAL')
        return {'FINISHED'}


class SLIME2D_OT_edit_scale_2d(bpy.types.Operator):
    bl_idname = "slime2d.edit_scale_2d"
    bl_label = "Scale in XY (Z = 0)"
    bl_translation_context = CTX
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if not _is_editing_slime(context):
            return {'PASS_THROUGH'}
        bpy.ops.transform.resize('INVOKE_DEFAULT', constraint_axis=(True, True, False), orient_type='GLOBAL')
        return {'FINISHED'}


class SLIME2D_OT_toggle_2d_edit(bpy.types.Operator):
    bl_idname = "slime2d.toggle_2d_edit"
    bl_label = "Toggle 2D Disc Editing"
    bl_translation_context = CTX
    bl_description = "Switch to orthographic top view to reshape the discs. Click again to flatten them to Z = 0, leave Edit Mode and sync the empties"

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        if not _pads_ready(self, cfg):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        slime_ob = _get_slime_obj(cfg)
        ctrl_col = _get_ctrl_col(cfg)
        if not slime_ob:
            self.report({'WARNING'}, rpt("Create a 2D simulator first."))
            return {'CANCELLED'}

        if context.active_object == slime_ob and context.mode == 'EDIT_MESH':
            bm = bmesh.from_edit_mesh(slime_ob.data)
            for v in bm.verts:
                v.co.z = 0.0
            bmesh.update_edit_mesh(slime_ob.data, loop_triangles=False, destructive=False)
            bpy.ops.object.mode_set(mode='OBJECT')
            if ctrl_col:
                pad_ops.sync_empties_to_edited_pads(slime_ob, ctrl_col, group_uid=guid)
                sim_col = _get_sim_col(cfg)
                mark_col = _get_mark_col(cfg)
                if cfg.target_obj and mark_col:
                    mcol, _ = surface_map.rebuild_all_3d_markers(
                        sim_col, cfg.target_obj, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                        uv_name=(cfg.active_uv_name or None),
                        mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                        island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
                    )
                    cfg.mark_col_ref = mcol
                    _reset_sync_snap()
            _refresh_live(cfg)
            self.report({'INFO'}, rpt("[{}] Finished editing, flattened the discs to Z = 0 and synced the control empties.", cfg.gid))
            return {'FINISHED'}

        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        bpy.ops.object.select_all(action='DESELECT')
        slime_ob.select_set(True)
        context.view_layer.objects.active = slime_ob
        context.scene.frame_set(0)
        bpy.ops.object.mode_set(mode='EDIT')

        sp = context.space_data
        if sp and sp.type == 'VIEW_3D' and sp.region_3d:
            r3d = sp.region_3d
            r3d.view_perspective = 'ORTHO'
            r3d.view_rotation = Quaternion((1.0, 0.0, 0.0, 0.0))
            pts = [slime_ob.matrix_world @ v.co for v in slime_ob.data.vertices]
            if pts:
                cx = 0.5 * (min(p.x for p in pts) + max(p.x for p in pts))
                cy = 0.5 * (min(p.y for p in pts) + max(p.y for p in pts))
                r3d.view_location = Vector((cx, cy, 0.0))
                r3d.view_distance = max(3.5, cfg.sim_scale * 1.35)

        self.report({'INFO'}, rpt("[{}] Top view. Press L to select a disc. G, R and S stay in XY. Keep all vertices and faces intact.", cfg.gid))
        return {'FINISHED'}

# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Slime2D group list, sidebar and diagnostic summary dialog."""

import re
import unicodedata
import bpy
from .i18n import CTX, iface, rpt, status
from bpy.props import EnumProperty
from . import about, pad_ops, guide_ops, ownership, l4_jobs, preview
from .bindings import (
    _get_guide3d_col, _get_guide_col, _get_l4_img, _get_slime_obj, get_active_group,
    group_names,
)
from .texture_ops import _image_width, _passes


class SLIME2D_UL_groups(bpy.types.UIList):
    bl_idname = "SLIME2D_UL_groups"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            row = layout.row(align=True)
            row.prop(item, "name", text="", emboss=False, icon='OUTLINER_COLLECTION')
            if context.region.width >= 280 * context.preferences.system.ui_scale:
                t_lbl = item.target_obj.name if item.target_obj else iface("Unbound")
                sub = row.row()
                sub.scale_x = 0.72
                sub.label(text=f"[{t_lbl}]", translate=False)
            row.prop(item, "is_frozen", text="", emboss=False,
                     icon=('HIDE_ON' if item.is_frozen else 'HIDE_OFF'))
        elif self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            layout.label(text=item.gid, icon='OUTLINER_COLLECTION', translate=False)

def _char_display_px(ch, ui_scale):
    if ch in ("\t", " "):
        return 4.5 * ui_scale
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ('W', 'F'):
        return 13.0 * ui_scale
    return 7.0 * ui_scale


def _wrap_text_for_region(text, context, pad_px=48):
    """Wrap mixed Chinese/ASCII status text dynamically to fit the current N-panel region width without clipping."""
    if not text:
        return []
    reg = getattr(context, "region", None) if context is not None else None
    reg_w = getattr(reg, "width", 260) or 260
    try:
        ui_scale = float(context.preferences.system.ui_scale)
    except (AttributeError, ReferenceError, TypeError, ValueError):
        ui_scale = 1.0
    ui_scale = max(0.5, ui_scale)
    avail_px = max(96.0 * ui_scale, float(reg_w) - pad_px * ui_scale)

    return _wrap_lines(text, avail_px / ui_scale)


def _wrap_lines(text, width):
    """Keep Latin words together. Split wide identifiers and CJK as needed."""
    lines = []
    for para in str(text).splitlines():
        current = ""
        used = 0
        for token in re.findall(r"[a-zA-Z0-9_./%+\-]+|.", para):
            size = sum(_char_display_px(ch, 1) for ch in token)
            if current and used + size > width:
                lines.append(current.rstrip())
                current, used = "", 0
            if not current and token.isspace():
                continue
            if size <= width:
                current += token
                used += size
                continue
            for ch in token:
                size = _char_display_px(ch, 1)
                if current and used + size > width:
                    lines.append(current)
                    current, used = "", 0
                current += ch
                used += size
        if current or not para:
            lines.append(current.rstrip())
    return lines


def _draw_wrapped_lines(layout, context, text, pad_px=52):
    col = layout.column(align=True)
    col.scale_y = 0.85
    for line in _wrap_text_for_region(status(text), context, pad_px=pad_px):
        col.label(text=line, translate=False)


class SLIME2D_OT_show_status_detail(bpy.types.Operator):
    bl_idname = "slime2d.show_status_detail"
    bl_label = "Status Details"
    bl_translation_context = CTX
    bl_description = "View the full message. Confirm to copy a summary without file paths or object names"

    kind: EnumProperty(
        name="Message Type", translation_context=CTX,
        items=[
            ('SYNC', "Sync and Projection Errors", ""),
            ('MAT', "Material Notes", ""),
            ('L4', "L4 Packing and Export", ""),
        ],
        default='SYNC',
    )

    def _get_message(self, context):
        cfg = get_active_group(context.scene, auto_create=False, allow_mutate=False)
        if cfg is None:
            return iface("No active group"), ""
        if self.kind == 'MAT':
            return iface("[{}] Material Notes", cfg.gid), cfg.mat_status_msg or iface("No notes")
        if self.kind == 'L4':
            return iface("[{}] L4 Status and Export", cfg.gid), cfg.l4_status_msg or iface("OK")
        return iface("[{}] Sync error [{}] (×{})", cfg.gid, cfg.sync_error_key, max(1, cfg.sync_error_count)), cfg.sync_error_msg or iface("No errors")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        layout = self.layout
        title, msg = self._get_message(context)
        layout.label(text=title, icon='INFO', translate=False)
        box = layout.box()
        col = box.column(align=True)
        col.scale_y = 0.9
        for line in _wrap_lines(status(msg), 450):
            col.label(text=line, translate=False)
        layout.label(text=iface("OK copies a summary without names, paths or raw errors."), icon='COPYDOWN', translate=False)

    def execute(self, context):
        cfg = get_active_group(context.scene, auto_create=False, allow_mutate=False)
        if not cfg:
            return {'CANCELLED'}
        full = (f"RidgeFlow / {self.kind} / Blender {bpy.app.version_string} / "
                f"L4 {cfg.l4_pack_status} / sync errors {cfg.sync_error_count}")
        if context.window_manager is not None:
            context.window_manager.clipboard = full
        self.report({'INFO'}, rpt("Copied the status summary."))
        return {'FINISHED'}

class SLIME2D_PT_main(bpy.types.Panel):
    bl_label = "Slime2D · RidgeFlow"
    bl_translation_context = CTX
    bl_idname = "SLIME2D_PT_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Slime2D"

    def draw_header_preset(self, context):
        if context.region.width >= 270 * context.preferences.system.ui_scale:
            version = self.layout.row()
            version.active = False
            version.label(text=f"v{about.VERSION}  LIVE", translate=False)

    def draw(self, context):
        layout = self.layout
        sc = context.scene
        width_px = context.region.width / max(0.5, context.preferences.system.ui_scale)
        compact = width_px < 280
        narrow = width_px < 245

        def caption_for(full, short, *args):
            return iface(short if narrow else full, *args)

        caption = layout.column(align=True)
        caption.active = False
        caption.scale_y = 0.82
        if context.region.width >= 255 * context.preferences.system.ui_scale:
            caption.label(text=iface("Procedural Skin Ridge Generator"), translate=False)
        else:
            caption.label(text=iface("Procedural Skin"), translate=False)
            caption.label(text=iface("Ridge Generator"), translate=False)

        # 0. Multi-Group Session Switcher
        box0 = layout.box()
        box0.label(text=caption_for("⓪ Simulation Groups ({})", "⓪ Groups ({})", len(sc.slime2d_groups)), icon='OUTLINER_COLLECTION', translate=False)
        row_ul = box0.row()
        row_ul.template_list("SLIME2D_UL_groups", "", sc, "slime2d_groups", sc, "slime2d_active_idx", rows=3)
        col_btn = row_ul.column(align=True)
        col_btn.operator("slime2d.add_group", text="", icon='ADD')
        col_btn.operator("slime2d.remove_group", text="", icon='REMOVE')

        cfg = get_active_group(sc, auto_create=False, allow_mutate=False)
        if cfg is None:
            if l4_jobs.busy():
                # Pending cleanup may outlive the group that launched the job.
                l4_jobs.draw(box0, _draw_wrapped_lines, context)
            row_init = box0.row()
            row_init.scale_y = 1.35
            row_init.operator("slime2d.create_simulator", text=caption_for("Create First Simulator", "New Simulator"), icon='PLAY', translate=False)
            return

        gn = group_names(cfg.gid)
        l4_img = _get_l4_img(cfg)

        if cfg.is_frozen:
            warn = box0.row()
            warn.prop(cfg, "is_frozen", text=iface("Frozen · Unfreeze") if narrow else iface("[{}] Frozen · Click to Unfreeze", cfg.gid), icon='HIDE_ON', toggle=True, translate=False)

        if cfg.sync_error_msg:
            err_box = box0.box()
            err_box.alert = True
            _draw_wrapped_lines(err_box, context, iface("Sync error [{}] (×{})", cfg.sync_error_key, max(1, cfg.sync_error_count)))
            _draw_wrapped_lines(err_box, context, cfg.sync_error_msg)
            row_eb = err_box.column(align=True) if compact else err_box.row(align=True)
            row_eb.operator("slime2d.clear_group_errors", text=iface("Retry Sync"), icon='FILE_REFRESH', translate=False)
            op_ed = row_eb.operator("slime2d.show_status_detail", text=iface("Details"), icon='COPYDOWN', translate=False)
            op_ed.kind = 'SYNC'

        # 1. Target Model & One-Click UV Island Simulator Creation
        box1 = layout.box()
        box1.label(text=caption_for("① Target and UVs [{}]", "① UVs [{}]", cfg.gid), icon='UV', translate=False)
        col1 = box1.column(align=True)
        target_row = col1.row()
        target_row.enabled = not cfg.sim_col_ref
        target_row.prop(cfg, "target_obj", text=iface("Target"), translate=False)
        if cfg.sim_col_ref:
            _draw_wrapped_lines(col1, context, iface("Select a new mesh, then add a group."))
            col1.prop(cfg, "render_pads")
        row_i = col1.row(align=True) if not compact else col1.column(align=True)
        row_i.prop(cfg, "island_idx", text=iface("UV Island"), translate=False)
        if cfg.island_count > 0:
            row_i.label(text=iface("/ {} total", cfg.island_count), translate=False)
        if cfg.active_uv_name:
            img_lbl = l4_img.name if l4_img else gn["l4_img"]
            if width_px < 365:
                col1.label(text=iface("UV: {}", cfg.active_uv_name), icon='GROUP_UVS', translate=False)
                col1.label(text=iface("Map: {}", img_lbl), icon='IMAGE_DATA', translate=False)
            else:
                col1.label(text=iface("UV: {} | Map: {}", cfg.active_uv_name, img_lbl), icon='GROUP_UVS', translate=False)
        col1.prop(cfg, "wall_scale", text=iface("Wall Scale"), translate=False)
        col1.prop(cfg, "wall_inflate", text=iface("Wall Offset"), translate=False)
        col1.prop(cfg, "preserve_material", text=caption_for("Keep Material + Bump", "Keep + Bump"), translate=False)
        if not cfg.preserve_material:
            _draw_wrapped_lines(col1, context, iface("Replaces this island's material slot with a preview material on creation."))
        if cfg.mat_status_msg:
            note = box1.box()
            _draw_wrapped_lines(note, context, iface("Material notes · Original data kept"))
            _draw_wrapped_lines(note, context, cfg.mat_status_msg)
            op_md = note.operator("slime2d.show_status_detail", text=caption_for("Details and Copy Summary", "Details and Copy"), icon='COPYDOWN', translate=False)
            op_md.kind = 'MAT'
        box1.separator()
        row_go = box1.row()
        row_go.scale_y = 1.3
        row_go.operator("slime2d.create_simulator", text=caption_for("Create 2D Simulator", "Create Simulator"), icon='PLAY', translate=False)
        box1.operator("slime2d.update_uv_wall", text=caption_for("Update UV Island and Wall", "Update Wall"), icon='MOD_SOLIDIFY', translate=False)

        # 2. Multi-Pad Management + 3D Surface Vortex Markers + Bidirectional Sync
        slime_ob = _get_slime_obj(cfg)
        n_pads = (len(slime_ob.data.vertices) // pad_ops.PER) if slime_ob else 0
        box2 = layout.box()
        box2.label(text=caption_for("② Discs ({})", "② Discs · {}", n_pads), icon='MESH_CIRCLE', translate=False)
        col2 = box2.column(align=True)
        col2.prop(cfg, "new_pad_radius", text=caption_for("Disc Radius", "Radius"), translate=False)
        col2.prop(cfg, "new_pad_aspect", text=caption_for("Aspect (1 = Circle)", "Aspect"), translate=False)
        col2.prop(cfg, "new_pad_angle", text=caption_for("Initial Angle (°)", "Rotation"), translate=False)
        row2 = box2.column(align=True) if compact else box2.row(align=True)
        row2.operator("slime2d.addon_add_pad", icon='ADD')
        row2.operator("slime2d.addon_remove_pad", icon='REMOVE')
        row3d = box2.column(align=True) if compact else box2.row(align=True)
        row3d.operator("slime2d.toggle_3d_markers", text=iface("Markers"), icon='SPHERE', translate=False)
        row3d.operator("slime2d.add_pad_at_3d_cursor", text=iface("Add at Cursor"), icon='CURSOR', translate=False)
        box2.prop(cfg, "live_3d_sync", text=caption_for("Live 3D ↔ 2D Sync", "Live Sync"), translate=False)

        is_ed = (context.active_object == slime_ob and slime_ob is not None and context.mode == 'EDIT_MESH')
        ed_label = caption_for("Finish and Sync Empties", "Finish Editing") if is_ed else caption_for("Edit Discs in Top View", "Edit Discs")
        box2.operator("slime2d.toggle_2d_edit", text=ed_label, icon='EDITMODE_HLT', depress=is_ed, translate=False)
        row_sync = box2.column(align=True) if compact else box2.row(align=True)
        row_sync.operator("slime2d.addon_sync_empties", icon='PIVOT_MEDIAN')
        row_sync.operator("slime2d.addon_sync_pads_to_empties", icon='OBJECT_ORIGIN')
        box2.prop(cfg, "lock_2d_edit", text=caption_for("Lock Edits to XY (Z = 0)", "Z Lock"), translate=False)
        box2.prop(cfg, "pad_visual", text=iface("Disc View"), translate=False)

        # 3. Unified Interoperable 3D <-> 2D Brush Guide Curves
        guide_col = _get_guide_col(cfg)
        col_3d = _get_guide3d_col(cfg)
        n_3d = sum(len(o.data.splines) for o in col_3d.objects
                   if guide_ops.valid_guide(o, col_3d, cfg.group_uid, guide_ops.GUIDE_3D)) if col_3d else 0
        n_proj = sum(
            len(o.data.splines) for o in guide_col.objects
            if guide_ops.valid_guide(o, guide_col, cfg.group_uid, guide_ops.PROJ)
        ) if guide_col else 0
        box_g = layout.box()
        _draw_wrapped_lines(box_g, context, caption_for("③ Guides ({}) · Segments ({})", "③ Guides {} / {}", n_3d, n_proj))

        act = context.active_object
        active_trio = guide_ops.resolve_trio(act, col_3d, guide_col, cfg.group_uid)
        is_draw_3d = context.mode == 'EDIT_CURVE' and active_trio and act == active_trio[0]
        is_draw_2d = context.mode == 'EDIT_CURVE' and active_trio and act == active_trio[1]

        sub3d = box_g.box()
        sub3d.label(text=caption_for("3D Surface · Live Sync", "3D Surface"), icon='SURFACE_NCURVE', translate=False)
        if is_draw_3d:
            row_f3 = sub3d.row()
            row_f3.scale_y = 1.3
            row_f3.operator("slime2d.sync_3d_guides", text=caption_for("Finish 3D and Sync to 2D", "3D → 2D"), icon='CHECKMARK', depress=True, translate=False)
        else:
            row_3a = sub3d.column(align=True) if narrow else sub3d.row(align=True)
            op3f = row_3a.operator("slime2d.draw_3d_guide", text=iface("3D Flow"), icon='CURVE_PATH', translate=False)
            op3f.mode = 'FLOW'
            op3b = row_3a.operator("slime2d.draw_3d_guide", text=iface("3D Barrier"), icon='MOD_BUILD', translate=False)
            op3b.mode = 'BAFFLE'
        row_3b = sub3d.column(align=True) if narrow else sub3d.row(align=True)
        op3n = row_3b.operator("slime2d.draw_3d_guide", text=iface("New 3D"), icon='ADD', translate=False)
        op3n.mode = 'NEW'
        row_3b.operator("slime2d.guide_to_pad", text=iface("To Disc"), icon='MESH_CIRCLE', translate=False)
        if width_px < 360:
            row_3b = sub3d.column(align=True) if narrow else sub3d.row(align=True)
        row_3b.operator("slime2d.sync_3d_guides", text="3D→2D", icon='FILE_REFRESH', translate=False)

        sub2d = box_g.box()
        sub2d.label(text=caption_for("2D Controls · Live Sync", "2D Controls"), icon='CURVE_BEZCURVE', translate=False)
        if is_draw_2d:
            row_fin = sub2d.row()
            row_fin.scale_y = 1.3
            row_fin.operator("slime2d.finish_guide_draw", text=caption_for("Finish 2D and Sync to 3D", "2D → 3D"), icon='CHECKMARK', depress=True, translate=False)
        else:
            row_g1 = sub2d.column(align=True) if narrow else sub2d.row(align=True)
            op_f = row_g1.operator("slime2d.draw_guide", text=iface("2D Flow"), icon='CURVE_PATH', translate=False)
            op_f.mode = 'FLOW'
            op_b = row_g1.operator("slime2d.draw_guide", text=iface("2D Barrier"), icon='MOD_BUILD', translate=False)
            op_b.mode = 'BAFFLE'

        row_g2 = sub2d.column(align=True) if narrow else sub2d.row(align=True)
        op_n = row_g2.operator("slime2d.draw_guide", text=iface("New 2D"), icon='ADD', translate=False)
        op_n.mode = 'NEW'
        row_g2.operator("slime2d.guide_to_pad", text=iface("To Disc"), icon='MESH_CIRCLE', translate=False)
        if width_px < 380:
            row_g2 = sub2d.column(align=True) if narrow else sub2d.row(align=True)
        row_g2.operator("slime2d.finish_guide_draw", text="2D→3D", icon='FILE_REFRESH', translate=False)
        row_g2.operator("slime2d.clear_guides", text=iface("Clear"), icon='TRASH', translate=False)

        if active_trio:
            gp = act.slime2d_guide
            sub = box_g.box()
            sub.label(text=iface("Guide: {}", act.name), icon='OUTLINER_OB_CURVE', translate=False)
            sub.prop(gp, "is_baffle", text=iface("Use as Collision Barrier"), translate=False)
            sub.prop(gp, "influence", text=iface("Influence"), slider=True, translate=False)
            sub.prop(gp, "falloff", text=iface("Influence Radius"), translate=False)
            sub.prop(gp, "phase_lock", text=iface("Align Ridge Crest to Guide"), translate=False)
        else:
            col_gd = box_g.column(align=True)
            col_gd.prop(cfg, "guide_default_influence", text=caption_for("Default Influence", "Influence"), slider=True, translate=False)
            col_gd.prop(cfg, "guide_default_falloff", text=caption_for("Default Radius", "Radius"), translate=False)

        # 4. Physics Feel
        box3 = layout.box()
        box3.label(text=iface("④ Disc Physics"), icon='PHYSICS', translate=False)
        col3 = box3.column(align=True)
        col3.prop(cfg, "hardness", text=caption_for("Hardness (Rebound)", "Rebound"), slider=True, translate=False)
        col3.prop(cfg, "deformability", text=caption_for("Deformability (Flatten)", "Flattening"), slider=True, translate=False)
        col3.separator()
        col3.prop(cfg, "rot_stiffness", text=caption_for("Rotation Stiffness", "Stiffness"), translate=False)
        col3.prop(cfg, "iterations", text=caption_for("Solver Iterations", "Iterations"), translate=False)
        col3.prop(cfg, "disk_gap", text=iface("Disc Gap"), translate=False)
        col3.prop(cfg, "enable_wall", text=iface("Wall Collisions"), translate=False)
        col3.prop(cfg, "enable_baffles", text=iface("Barrier Collisions"), translate=False)
        if cfg.enable_baffles:
            col3.prop(cfg, "baffle_margin", text=iface("Barrier Gap"), translate=False)

        # 5. Dual-Channel Preview & L4 Synthesis / Export
        box4 = layout.box()
        box4.label(text=caption_for("⑤ Preview and L4", "⑤ L4 Preview"), icon='IMAGE_DATA', translate=False)
        col4 = box4.column(align=True)
        col4.prop(cfg, "display_mode", text=iface("Preview"), translate=False)
        row = col4.row(align=True)
        row.prop(cfg, "preview_auto", text=caption_for("Auto Subdivision", "Auto Subdiv"), translate=False)
        if cfg.preview_auto:
            row.operator("slime2d.recalculate_preview", text="", icon='FILE_REFRESH')
        else:
            col4.prop(cfg, "preview_subdiv", text=caption_for("Subdivision Level", "Subdiv"), translate=False)
        if cfg.uv_transfer_ng_ref:
            if cfg.uv_transfer_ng_ref.get(preview.GUARD):
                if cfg.display_mode == 'LIVE' or not cfg.preview_auto:
                    col4.label(text=caption_for("Max subdivision: {}", "Max Level: {}", cfg.preview_effective), translate=False)
            if cfg.preview_note:
                _draw_wrapped_lines(col4, context, cfg.preview_note)
        col4.separator()
        col4.prop(cfg, "fill_mode", text=iface("Fill"), translate=False)
        if cfg.fill_mode in ('WALL', 'FULL'):
            col4.prop(cfg, "wall_align", text=caption_for("Wall Alignment", "Alignment"), translate=False)
            col4.row(align=True).prop(cfg, "l4_flow", expand=True)
            if cfg.l4_flow == 'ELASTIC':
                col4.prop(cfg, "l4_pressure", slider=True)
                col4.prop(cfg, "hairpin_split", text=caption_for("Inner Ridges", "Inner"), slider=True, translate=False)
                col4.prop(cfg, "hairpin_outer", text=caption_for("Outer Ridges", "Outer"), slider=True, translate=False)
            else:
                col4.prop(cfg, "hairpin_split", slider=True)
            if cfg.display_mode == 'LIVE':
                _draw_wrapped_lines(col4, context, iface("Transitions and straight ridges affect only L4. Refresh and switch to L4 to see the result."))
            elif cfg.hairpin_note:
                _draw_wrapped_lines(col4, context, cfg.hairpin_note)
        col4.prop(cfg, "ridge_density", text=caption_for("Density (max 400)", "Density"), translate=False)
        col4.prop(cfg, "auto_res", text=caption_for("Auto Resolution", "Auto Size"), translate=False)
        if cfg.auto_res:
            col4.prop(cfg, "auto_res_cap", text=caption_for("Resolution Limit", "Limit"), translate=False)
        else:
            col4.prop(cfg, "manual_res", text=iface("Map Size"), translate=False)
        width = _image_width(cfg)
        scale = max(1.e-6, cfg.sim_scale)
        pitch = (width - 1) / (scale * max(1, cfg.ridge_density))
        _draw_wrapped_lines(col4, context, iface("{} px · Ridge spacing {:.2f} px", width, pitch))
        if pitch < 3.5 and cfg.fill_mode in {'WALL', 'FULL'}:
            _draw_wrapped_lines(col4, context, iface("Below 3.5 px, turns and Elastic are disabled. Increase resolution or set density below {}.", int((width - 1) / (3.5 * scale))))
        if width >= 2048:
            rgba_mib = width * width * 16 / 1048576
            _draw_wrapped_lines(col4, context, iface("One float image needs about {:.0f} MiB. Generation and packing need more. The first map runs in the background and can be canceled.", rgba_mib))
        if cfg.fill_mode == 'FULL' and cfg.slime_obj_ref and not cfg.slime_obj_ref.data.vertices:
            _draw_wrapped_lines(col4, context, iface("Without discs on the full canvas, influence works much like a switch for direction blending. Adjust the radius instead. Phase and turns have separate controls."))
        col4.prop(cfg, "gabor_mode", expand=True)
        col4.prop(cfg, "gabor_iters", text=caption_for("Min Gabor Passes", "Gabor Min") if cfg.gabor_mode == 'AUTO' else caption_for("Gabor Passes", "Gabor Iterations"), translate=False)
        col4.label(text=iface("Passes this time: {}", _passes(cfg)), translate=False)
        col4.separator()
        col4.prop(cfg, "bump_strength", text=iface("Bump Strength"), translate=False)
        col4.prop(cfg, "bump_distance", text=iface("Bump Distance"), translate=False)
        col4.prop(cfg, "auto_pack", text=caption_for("Auto Pack L4", "Pack Map"), translate=False)
        if cfg.auto_pack:
            col4.prop(cfg, "compact_pack", text=caption_for("Compress Packed Map", "Compress"), translate=False)
        box4.separator()
        if l4_img is not None:
            prec_s = iface("32-bit float") if l4_img.is_float else iface("8-bit (refresh to upgrade)")
            fresh = not l4_img.is_dirty and cfg.l4_pack_status not in {"UNPACKED", "PACK_FAILED"}
            pack_s = iface("Packed") if fresh and l4_img.packed_file is not None else iface("Unpacked")
            _draw_wrapped_lines(box4, context, f"L4 · {l4_img.size[0]}² · {prec_s} · {pack_s}")
            if (l4_img.is_dirty or cfg.l4_pack_status == "UNPACKED") and ownership.is_owned_by(l4_img, cfg.group_uid, "l4_img"):
                pack_row = box4.row()
                pack_row.enabled = not l4_jobs.busy()
                pack_row.operator("slime2d.retry_pack_l4", text=iface("Pack Current L4"), icon='PACKAGE', translate=False)
        if cfg.l4_status_msg:
            l4_box = box4.box()
            if cfg.l4_pack_status == "PACK_FAILED" or "失败" in cfg.l4_status_msg:
                l4_box.alert = True
            _draw_wrapped_lines(l4_box, context, cfg.l4_status_msg)
            row_lb = l4_box.column(align=True) if compact else l4_box.row(align=True)
            if (ownership.is_owned_by(l4_img, cfg.group_uid, "l4_img") and not l4_jobs.busy()
                    and (cfg.l4_pack_status == "PACK_FAILED" or not l4_img.packed_file)):
                row_lb.operator("slime2d.retry_pack_l4", text=iface("Repack"), icon='PACKAGE', translate=False)
            op_ld = row_lb.operator("slime2d.show_status_detail", text=iface("Details"), icon='COPYDOWN', translate=False)
            op_ld.kind = 'L4'
        if cfg.needs_replay:
            _draw_wrapped_lines(box4, context, iface("Replay after reopening. This evaluates the entire scene frame by frame and restores the current frame."))
            box4.operator("slime2d.replay_simulation", text=caption_for("Replay from Frame 0", "Replay"), translate=False)
        can_refresh = not cfg.is_frozen and not l4_jobs.busy()
        row_l4 = box4.row()
        row_l4.scale_y = 1.25
        row_l4.enabled = can_refresh
        row_l4.operator("slime2d.addon_refresh_l4", text=caption_for("Refresh L4 Height Map", "Refresh L4"), icon='FILE_REFRESH', translate=False).background = False
        row_bg = box4.row()
        row_bg.enabled = can_refresh
        row_bg.operator("slime2d.addon_refresh_l4", text=caption_for("Refresh L4 in Background", "Background L4"), icon='TIME', translate=False).background = True
        l4_jobs.draw(box4, _draw_wrapped_lines, context)
        box4.operator("slime2d.export_l4", text=caption_for("Export L4 Map (PNG/EXR)", "Export L4"), icon='EXPORT', translate=False)

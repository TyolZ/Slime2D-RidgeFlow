# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Create, reset and remove simulation groups and update their walls."""

import bpy
from .i18n import CTX, iface, report_detail, rpt
from mathutils import Vector
from bpy.props import BoolProperty
from . import (
    pad_ops, solver_gn, uv_wall, l4_synth, guide_ops, surface_map, ownership, l4_jobs, preview,
)
from .bindings import (
    _ensure_all_scene_groups_claimed, _ensure_group_ready, _get_baffle_obj, _get_bump_label,
    _get_bump_sh_ng, _get_ctrl_col, _get_guide3d_col, _get_guide_col, _get_island_attr,
    _get_l4_img, _get_mark_col, _get_or_create_owned_col, _get_phi_attr, _get_sim_col,
    _get_slime_obj, _get_uv_mod_name, _get_wall_exp, _get_wall_exp_rib, _get_wall_orig,
    _get_xpbd_mod_name, _get_xpbd_ng, _init_new_group_identity, _next_unique_gid, _pads_ready,
    _poll_mesh, _sync_baffle_to_solver, get_active_group, group_names,
)
from .settings import (
    _refresh_live, _set_render_visibility, _upd_baf_margin, _upd_deform, _upd_en_baffles,
    _upd_en_wall, _upd_gap, _upd_hardness, _upd_iters, _upd_preview_subdiv, _upd_rot_k,
    _writes_paused,
)
from .live_sync import _clear_group_sync_error, _reset_sync_snap
from .texture_ops import (
    _adopt_height, _apply_l4_pack_status, _finish_job, _hairpin_note, _image_width, _passes,
    _read_job,
)


class SLIME2D_OT_add_group(bpy.types.Operator):
    bl_idname = "slime2d.add_group"
    bl_label = "Add Simulation Group"
    bl_translation_context = CTX
    bl_description = "Create a group with its own discs, wall, guides, node groups and L4 map"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        sc = context.scene
        _ensure_all_scene_groups_claimed(sc)
        gid = _next_unique_gid(sc)
        g = sc.slime2d_groups.add()
        _init_new_group_identity(g, gid)
        act = context.active_object
        if act is not None and _poll_mesh(g, act) and act.name in sc.objects:
            g.target_obj = act
            g.name = f"{gid} · {act.name}"
        else:
            g.name = iface("Group {}", gid)
        sc.slime2d_active_idx = len(sc.slime2d_groups) - 1
        _reset_sync_snap()
        self.report({'INFO'}, rpt("Created simulation group '{}'.", g.name))
        return {'FINISHED'}


class SLIME2D_OT_remove_group(bpy.types.Operator):
    bl_idname = "slime2d.remove_group"
    bl_label = "Remove Simulation Group"
    bl_translation_context = CTX
    bl_description = "Remove only RidgeFlow resources in this group. Keep user objects, child collections and externally used images and materials"
    bl_options = {'REGISTER', 'UNDO'}

    restore_material: BoolProperty(name="Restore original normal links and preview material slots", translation_context=CTX, default=False,
                                   options={'SKIP_SAVE'})

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=460)

    def draw(self, context):
        self.layout.label(text=iface("Keep materials, bump nodes, images and masks by default."), icon='INFO', translate=False)
        self.layout.label(text=iface("Effects may stack. Edited, shared or unverified links are kept."), translate=False)
        self.layout.prop(self, "restore_material")

    def execute(self, context):
        sc = context.scene
        if len(sc.slime2d_groups) == 0:
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        idx = max(0, min(len(sc.slime2d_groups) - 1, sc.slime2d_active_idx))
        cfg = sc.slime2d_groups[idx]
        _ensure_group_ready(sc, cfg, allow_mutate=True)
        gname = cfg.name
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)

        # Capture direct refs BEFORE removing the group entry
        sim_col = cfg.sim_col_ref
        xpbd_ng = cfg.xpbd_ng_ref
        uvt_ng = cfg.uv_transfer_ng_ref
        bump_ng = _get_bump_sh_ng(cfg)
        l4_img = _get_l4_img(cfg)
        pmat = cfg.preview_mat_ref if ownership.is_datablock_valid(cfg.preview_mat_ref, bpy.data.materials) else None
        target = cfg.target_obj

        # Scan ALL other scenes & groups FIRST (protects LINK_COPY shared scenes & cross-scene links!)
        other_refs = ownership.collect_other_group_refs(sc, cfg)
        is_shared_link_copy = (
            (guid and guid in other_refs["uids"])
            or (sim_col is not None and sim_col in other_refs["collections"])
        )

        if is_shared_link_copy:
            # LINK_COPY scenes may share objects, collections and target modifiers.
            # Only unlink `sim_col` from THIS scene's root collection (if directly linked here) and drop this scene's group entry.
            if sim_col is not None and sim_col.name in sc.collection.children:
                try:
                    sc.collection.children.unlink(sim_col)
                except RuntimeError:
                    self.report({'ERROR'}, rpt("Could not unlink the shared collection. Kept this scene's group."))
                    return {'CANCELLED'}
            for attr in (
                "sim_col_ref", "ctrl_col_ref", "guide_col_ref", "guide3d_col_ref", "mark_col_ref",
                "slime_obj_ref", "wall_exp_ref", "wall_orig_ref", "wall_exp_rib_ref", "uv_frame_ref",
                "baffle_obj_ref", "xpbd_ng_ref", "uv_transfer_ng_ref", "bump_sh_ng_ref", "l4_img_ref",
                "preview_mat_ref",
            ):
                setattr(cfg, attr, None)
            sc.slime2d_groups.remove(idx)
            sc.slime2d_active_idx = max(0, min(len(sc.slime2d_groups) - 1, idx - 1))
            _reset_sync_snap()
            self.report({'INFO'}, rpt("Removed the link to '{}' from this scene. Kept the collections, objects and modifiers shared with other scenes.", gname))
            return {'FINISHED'}

        # Identify the UV transfer modifier by its node group reference.
        mod_protected_notes = []
        if target is not None and ownership.is_datablock_valid(target, bpy.data.objects):
            if ((target, uvt_ng) not in other_refs["targets_with_mod"]
                    and ownership.managed_geometry_tree(uvt_ng, guid, "uv_transfer_ng")):
                mod, mod_st = uv_wall.resolve_owned_uv_transfer_modifier(
                    target, group_uid=guid, uvt_ng=uvt_ng, expected_mod_name=_get_uv_mod_name(cfg),
                )
                if mod is not None:
                    # Drop the GN object socket first: Blender may otherwise keep
                    # an extra ID user until the next dependency graph update.
                    if solver_gn.get_gn_modifier_input_on_mod(mod, "Source Slime") == cfg.slime_obj_ref:
                        solver_gn.set_gn_modifier_input_on_mod(mod, "Source Slime", None)
                    target.modifiers.remove(mod)
                elif mod_st == 'AMBIGUOUS':
                    mod_protected_notes.append(f"物体 '{target.name}' 上存在多个候选 UV_Transfer 修改器（归属不唯一，已保留）")
                elif mod_st == 'UNVERIFIED_CANDIDATE':
                    mod_protected_notes.append(f"物体 '{target.name}' 缺少原 UV_Transfer 节点组直接引用，已保守保留疑似副本修改器")
            surface_map.invalidate_mapper_cache(target.name, island_attr_name=isl_attr, group_uid=guid)

        # 2. Safely remove ONLY owned objects/collections; evacuate user items to scene root!
        if self.restore_material and bump_ng not in other_refs["node_groups"]:
            restored = uv_wall.restore_materials(target, guid, bump_ng, pmat)
            if not restored:
                mod_protected_notes.append("接线已改动、共享或无法验证，保留成品")
        _, protected_log = ownership.safe_remove_collection_tree(sc, cfg, other_refs)
        if mod_protected_notes:
            protected_log = mod_protected_notes + protected_log

        # Remove unused owned datablocks after checking external references.
        for attr in (
            "sim_col_ref", "ctrl_col_ref", "guide_col_ref", "guide3d_col_ref", "mark_col_ref",
            "slime_obj_ref", "wall_exp_ref", "wall_orig_ref", "wall_exp_rib_ref", "uv_frame_ref",
            "baffle_obj_ref", "xpbd_ng_ref", "uv_transfer_ng_ref", "bump_sh_ng_ref", "l4_img_ref",
            "preview_mat_ref",
        ):
            setattr(cfg, attr, None)

        sc.slime2d_groups.remove(idx)
        sc.slime2d_active_idx = max(0, min(len(sc.slime2d_groups) - 1, idx - 1))

        if pmat is not None and ownership.is_datablock_valid(pmat, bpy.data.materials):
            if pmat not in other_refs["materials"] and ownership.is_owned_by(pmat, guid) and pmat.users == 0:
                bpy.data.materials.remove(pmat)

        for ng in (xpbd_ng, uvt_ng, bump_ng):
            if ng is not None and ownership.is_datablock_valid(ng, bpy.data.node_groups):
                if ng not in other_refs["node_groups"] and ownership.is_owned_by(ng, guid) and ng.users == 0:
                    bpy.data.node_groups.remove(ng)

        if l4_img is not None and ownership.is_datablock_valid(l4_img, bpy.data.images):
            if l4_img not in other_refs["images"] and ownership.is_owned_by(l4_img, guid) and l4_img.users == 0:
                bpy.data.images.remove(l4_img)

        # Remove per-group isolated island mask attribute ONLY if bump_ng was no longer referenced anywhere
        bump_still_alive = (bump_ng is not None and ownership.is_datablock_valid(bump_ng, bpy.data.node_groups))
        if (not bump_still_alive and target is not None and ownership.is_datablock_valid(target, bpy.data.objects)
                and target.type == 'MESH' and target.data.users == 1
                and ownership.owns_mask(target.data, isl_attr, guid)):
            attr_layer = target.data.attributes.get(isl_attr)
            if attr_layer is not None:
                target.data.attributes.remove(attr_layer)
                del target.data[ownership.mask_key(isl_attr)]

        preview.update(sc, target)
        _reset_sync_snap()
        if protected_log:
            shown = ", ".join(report_detail(item) for item in protected_log[:4])
            if len(protected_log) > 4:
                shown += rpt(" ({} items in total)", len(protected_log))
            self.report({'WARNING'}, rpt("Removed group '{}'. Kept copies or externally referenced items: {}", gname, shown))
        else:
            self.report({'INFO'}, rpt("Safely removed group '{}'.", gname))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Core Simulator & Pad Operators (all group-isolated!)
# ---------------------------------------------------------------------------
def _compute_staggered_sim_origin(scene, cur_cfg, target):
    """Place a group's 2D sim area cleanly to the left of `target`, avoiding overlap with any other group!"""
    bb = [target.matrix_world @ Vector(corner) for corner in target.bound_box]
    min_x = min(p.x for p in bb)
    mid_y = 0.5 * (min(p.y for p in bb) + max(p.y for p in bb))
    scale = 3.0
    ox = round(min_x - scale - 0.8, 2)
    oy = round(mid_y - 0.5 * scale, 2)

    occupied = []
    for g in scene.slime2d_groups:
        if g == cur_cfg:
            continue
        if _get_slime_obj(g) is not None:
            occupied.append((g.sim_ox, g.sim_oy, g.sim_scale))

    for _ in range(20):
        clash = False
        for o_ox, o_oy, o_sc in occupied:
            if (ox < o_ox + o_sc + 0.5 and ox + scale + 0.5 > o_ox and
                    oy < o_oy + o_sc + 0.5 and oy + scale + 0.5 > o_oy):
                clash = True
                break
        if not clash:
            break
        oy = round(oy - (scale + 0.9), 2)
    return ox, oy, scale


def _validate_island(target, context, index):
    if not target or target.type != 'MESH' or context.scene.objects.get(target.name) != target:
        raise ValueError("请选择本场景带 UV 的网格模型。")
    if target.library or target.override_library or target.data.library:
        raise ValueError("请先建立本地可编辑的模型副本。")
    if context.mode not in {'OBJECT', 'EDIT_MESH'}:
        raise ValueError("请先退出当前编辑工具。")
    if context.mode == 'EDIT_MESH':
        if context.active_object != target:
            raise ValueError("请在当前组目标上选面。")
        target.update_from_editmode()
    islands = uv_wall.detect_uv_islands(target)
    if not islands:
        raise ValueError("未找到有效 UV 岛。")
    if context.mode == 'EDIT_MESH':
        selected = [isl["index"] for isl in islands if isl["has_selected"]]
        if len(selected) != 1:
            raise ValueError("请只在一个有效 UV 岛上选面，或在物体模式指定编号。")
        index = selected[0]
    if not 0 <= index < len(islands):
        raise ValueError(f"当前网格只有 {len(islands)} 个岛，请重新选择。")
    return islands, index


def _bind_mask(cfg, target):
    me = target.data
    if me.users > 1:
        target.data = me.copy()
        me = target.data
    old = cfg.island_attr_name
    if not ownership.owns_mask(me, old, cfg.group_uid):
        cfg.island_attr_name = ownership.free_attribute(me, old)
        if old != cfg.island_attr_name:
            tree = cfg.bump_sh_ng_ref
            if ownership.is_owned_by(tree, cfg.group_uid, "bump_sh_ng"):
                nodes = [n for n in tree.nodes if n.type == 'ATTRIBUTE' and n.attribute_name == old]
                if len(nodes) == 1:
                    nodes[0].attribute_name = cfg.island_attr_name
    if not cfg.uv_transfer_ng_ref:
        cfg.phi_attr_name = ownership.free_attribute(me, cfg.phi_attr_name)


class SLIME2D_OT_create_simulator(bpy.types.Operator):
    bl_idname = "slime2d.create_simulator"
    bl_label = "Create 2D Simulator"
    bl_translation_context = CTX
    bl_description = "Start with three discs. Changing meshes creates a new group. Confirm before resetting an existing group. Simulation stops at frame 40. Large maps run in the background"
    bl_options = {'REGISTER', 'UNDO'}

    reset_existing: BoolProperty(default=False, options={'SKIP_SAVE', 'HIDDEN'})

    def _can_reset(self, scene, cfg):
        # FULL_COPY can temporarily share a UID without sharing the simulator.
        if len(bpy.data.scenes) > 1:
            refs = ownership.collect_other_group_refs(scene, cfg)
            if (cfg.sim_col_ref in refs["collections"] or cfg.slime_obj_ref in refs["objects"]
                    or cfg.wall_exp_ref in refs["objects"]):
                self.report({'WARNING'}, rpt("Several scenes share this simulator. Create an independent group to reset it separately."))
                return False
        return True

    def invoke(self, context, event):
        cfg = get_active_group(context.scene, allow_mutate=False)
        act = context.active_object
        if cfg and cfg.sim_col_ref and not (act and act != cfg.target_obj and _poll_mesh(cfg, act)
                                           and act.select_get()):
            if not self._can_reset(context.scene, cfg):
                return {'CANCELLED'}
            self.reset_existing = True
            return context.window_manager.invoke_confirm(
                self, event, title=iface("Reset this group to three discs?"),
                message=iface("This replaces its discs, controls, simulation and L4 map. Create a new group to keep them."),
                confirm_text=iface("Reset Group"))
        return self.execute(context)

    def execute(self, context):
        sc = context.scene
        if l4_jobs.busy() or _writes_paused():
            self.report({'WARNING'}, rpt("Wait for the render to finish or cancel the active L4 job first."))
            return {'CANCELLED'}
        cfg = get_active_group(sc, allow_mutate=False)
        act = context.active_object
        target = cfg.target_obj if cfg else None
        if act and _poll_mesh(cfg, act) and (not target or act.select_get() or context.mode == 'EDIT_MESH'):
            target = act
        built = bool(cfg and (cfg.sim_col_ref or cfg.bound_target or cfg.uv_transfer_ng_ref))
        new_group = built and target != cfg.target_obj
        if built and not new_group:
            if not self.reset_existing:
                self.report({'WARNING'}, rpt("This group already exists. Confirm the reset first."))
                return {'CANCELLED'}
            if not self._can_reset(sc, cfg):
                return {'CANCELLED'}
        try:
            islands, picked = _validate_island(target, context, cfg.island_idx if cfg and not new_group else 0)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, report_detail(error))
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        _ensure_all_scene_groups_claimed(sc)
        if new_group:
            gid = _next_unique_gid(sc)
            cfg = sc.slime2d_groups.add()
            _init_new_group_identity(cfg, gid)
            sc.slime2d_active_idx = len(sc.slime2d_groups) - 1
            cfg.name = f"{gid} · {target.name}"
        else:
            cfg = get_active_group(sc, auto_create=True)
        cfg.target_obj = target
        cfg.bound_target = target
        if cfg.name in {f"模拟组 {cfg.gid}", f"Group {cfg.gid}"}:
            cfg.name = f"{cfg.gid} · {target.name}"
        if cfg.is_frozen:
            cfg.is_frozen = False
        _bind_mask(cfg, target)
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        phi_attr = _get_phi_attr(cfg)
        cfg.island_idx = picked
        cfg.island_count = len(islands)

        cfg.sim_ox, cfg.sim_oy, cfg.sim_scale = _compute_staggered_sim_origin(sc, cfg, target)

        sim_col = _get_or_create_owned_col(gn["sim_col"], guid, "sim_col", existing_col=_get_sim_col(cfg))
        cfg.sim_col_ref = sim_col
        ctrl_col = _get_or_create_owned_col(gn["ctrl_col"], guid, "ctrl_col", parent=sim_col, existing_col=_get_ctrl_col(cfg))
        ctrl_col.hide_render = True
        cfg.ctrl_col_ref = ctrl_col
        guide_col = guide_ops.get_or_create_guide_col(
            sim_col, col_name=gn["guide_col"], group_uid=guid, existing_col=_get_guide_col(cfg)
        )
        cfg.guide_col_ref = guide_col

        # 1. Extract UV island & build isolated original reference + expanded CDT collision wall
        wall_existing = {
            "wall_exp": _get_wall_exp(cfg),
            "wall_orig": _get_wall_orig(cfg),
            "wall_exp_rib": _get_wall_exp_rib(cfg),
            "uv_frame": cfg.uv_frame_ref if ownership.is_datablock_valid(cfg.uv_frame_ref, bpy.data.objects) else None,
        }
        wall_out = {}
        isl, n_isl, orig_sim, exp_sim, wall_ob, orig_ob = uv_wall.build_uv_walls(
            sim_col, target,
            island_idx=cfg.island_idx,
            wall_scale=cfg.wall_scale,
            wall_inflate=cfg.wall_inflate,
            sim_ox=cfg.sim_ox, sim_oy=cfg.sim_oy, sim_scale=cfg.sim_scale,
            wall_exp_name=gn["wall_exp"],
            wall_orig_name=gn["wall_orig"],
            wall_exp_rib_name=gn["wall_exp_rib"],
            uv_frame_name=gn["uv_frame"],
            island_attr_name=isl_attr,
            group_uid=guid,
            existing_refs=wall_existing,
            out_refs=wall_out, islands=islands,
        )
        cfg.wall_exp_ref = wall_out.get("wall_exp", wall_ob)
        cfg.wall_orig_ref = wall_out.get("wall_orig", orig_ob)
        cfg.wall_exp_rib_ref = wall_out.get("wall_exp_rib")
        cfg.uv_frame_ref = wall_out.get("uv_frame")
        cfg.active_uv_name = isl["uv_layer_name"]

        baffle_ob, _ = guide_ops.rebuild_baffle_collision_mesh(
            sim_col, guide_col, baffle_mesh_name=gn["baffle_mesh"],
            group_uid=guid, existing_ob=_get_baffle_obj(cfg),
        )
        cfg.baffle_obj_ref = baffle_ob

        # 2. Auto-size & place 3 default non-overlapping circles cleanly inside the expanded wall
        cx = 0.5 * (float(orig_sim[:, 0].min()) + float(orig_sim[:, 0].max()))
        cy = 0.5 * (float(orig_sim[:, 1].min()) + float(orig_sim[:, 1].max()))
        sx = max(0.3, float(orig_sim[:, 0].max() - orig_sim[:, 0].min()))
        sy = max(0.3, float(orig_sim[:, 1].max() - orig_sim[:, 1].min()))
        r_base = max(0.10, min(sx, sy) * 0.20)
        cfg.new_pad_radius = round(r_base, 2)

        dx = max(r_base * 2.20, sx * 0.26)
        dy = max(r_base * 1.15, sy * 0.16)
        r0, r1, r2 = r_base * 1.04, r_base * 0.92, r_base * 0.96
        pad_specs = [
            (cx - dx * 0.85, cy - dy * 0.15, r0, r0, 0.0, cx - dx * 0.65, cy - dy * 0.10, 0.0),
            (cx + dx * 0.05, cy + dy * 0.85, r1, r1, 0.0, cx + dx * 0.05, cy + dy * 0.50, 0.0),
            (cx + dx * 0.85, cy - dy * 0.55, r2, r2, 0.0, cx + dx * 0.60, cy - dy * 0.35, 0.0),
        ]

        slime_ob = pad_ops.build_slime_pads_object(
            sim_col, ctrl_col, gn["slime_obj"], pad_specs,
            visual_mode=cfg.pad_visual, ctrl_prefix=gn["ctrl_prefix"],
            group_uid=guid, existing_ob=_get_slime_obj(cfg),
        )
        cfg.slime_obj_ref = slime_ob
        _set_render_visibility(cfg)

        # 3. Attach per-group XPBD Solver
        pad_mat = (pad_ops.get_or_build_clean_pad_material()
                   if cfg.pad_visual == 'CLEAN'
                   else pad_ops.get_or_build_rings_pad_material())
        old_solver = cfg.xpbd_ng_ref
        ng_sim = solver_gn.build_xpbd_node_group(
            gn["xpbd_ng"], ctrl_col, wall_ob, pad_mat=pad_mat, baffle_obj=baffle_ob,
            group_uid=guid,
        )
        cfg.xpbd_ng_ref = ng_sim
        ownership.release_unused_tree(old_solver, guid, "xpbd_ng")
        mod_sim = slime_ob.modifiers.new(gn["xpbd_mod"], 'NODES')
        mod_sim.node_group = ng_sim

        _upd_hardness(cfg, context)
        _upd_deform(cfg, context)
        _upd_rot_k(cfg, context)
        _upd_iters(cfg, context)
        _upd_gap(cfg, context)
        _upd_en_wall(cfg, context)
        _upd_en_baffles(cfg, context)
        _upd_baf_margin(cfg, context)

        # 4. Start at zero. Only the first managed transfer adds geometry.
        old_transfer = cfg.uv_transfer_ng_ref
        mod_uvt, ng_uvt = uv_wall.attach_uv_transfer_modifier(
            target, slime_ob,
            sim_ox=cfg.sim_ox, sim_oy=cfg.sim_oy, sim_scale=cfg.sim_scale,
            preview_subdiv=0,
            uv_map_name=cfg.active_uv_name,
            uv_transfer_ng_name=gn["uv_transfer_ng"],
            uv_transfer_mod_name=_get_uv_mod_name(cfg),
            phi_attr_name=phi_attr,
            group_uid=guid,
            existing_ng=old_transfer,
        )
        cfg.uv_transfer_ng_ref = ng_uvt
        ownership.release_unused_tree(old_transfer, guid, 'uv_transfer_ng')
        cfg.uv_transfer_mod_name = mod_uvt.name
        preview.protect(ng_uvt)
        _refresh_live(cfg)

        # 5. Isolated per-group RAM image (32-bit float buffer from birth; collision-free naming!)
        img = _get_l4_img(cfg)
        if img is None:
            final_img_name = ownership.pick_unique_name(bpy.data.images, gn["l4_img"], guid)
            img = bpy.data.images.new(final_img_name, width=1024, height=1024, alpha=False, float_buffer=True)
            img.colorspace_settings.name = 'Non-Color'
            ownership.tag_owned(img, guid, "l4_img")
            cfg.l4_img_ref = img

        mat_rep = uv_wall.inject_or_create_target_material(
            target, img,
            preserve_existing=cfg.preserve_material,
            use_l4=(cfg.display_mode == 'L4'),
            ridge_density=cfg.ridge_density,
            bump_strength=cfg.bump_strength,
            bump_distance=cfg.bump_distance,
            uv_map_name=cfg.active_uv_name,
            bump_sh_group_name=gn["bump_sh_ng"],
            bump_inject_label=_get_bump_label(cfg),
            default_skin_mat_name=gn["default_skin_mat"],
            island_attr_name=isl_attr,
            phi_attr_name=phi_attr,
            target_face_indices=isl["face_indices"],
            group_uid=guid,
            gid=cfg.gid,
            existing_sh_ng=_get_bump_sh_ng(cfg),
            existing_preview_mat=(
                cfg.preview_mat_ref if ownership.is_datablock_valid(cfg.preview_mat_ref, bpy.data.materials) else None
            ),
        )
        cfg.bump_sh_ng_ref = mat_rep["sh_grp"]
        if mat_rep["preview_mat"] is not None:
            cfg.preview_mat_ref = mat_rep["preview_mat"]

        if mat_rep["status"] in ('MANUAL_REQUIRED', 'PARTIAL') or mat_rep["localized_mats"]:
            cfg.mat_status_msg = " ".join(mat_rep["messages"])
        else:
            cfg.mat_status_msg = ""

        # 6. Initial 40-frame settle, 3D sphere markers & initial L4 bake
        sc.frame_set(0)
        for f in range(1, 41):
            sc.frame_set(f)
        context.view_layer.update()

        surface_map.invalidate_mapper_cache(target.name, island_attr_name=isl_attr, group_uid=guid)
        mark_col, _ = surface_map.rebuild_all_3d_markers(
            sim_col, target, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
            uv_name=cfg.active_uv_name,
            mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
            island_attr_name=isl_attr, group_uid=guid, existing_mark_col=_get_mark_col(cfg),
        )
        cfg.mark_col_ref = mark_col
        _clear_group_sync_error(cfg)
        _reset_sync_snap()

        guide_strokes = guide_ops.collect_guide_strokes(
            guide_col, global_influence=cfg.guide_default_influence, global_falloff=cfg.guide_default_falloff
        )
        cfg.needs_replay = False
        l4_status = {}
        try:
            if _image_width(cfg) >= 2048:
                l4_jobs.start(_read_job(), _read_job, _finish_job)
                if not img.packed_file and not img.is_dirty:
                    cfg.l4_status_msg = "首次 L4 尚未生成，当前为空白占位图。取消后可降低分辨率再刷新。"
                self.report({'INFO'}, rpt("Simulation stopped at frame 40. The first L4 map is running in the background. Save the project when it finishes."))
                return {'FINISHED'}
            img_out, ms = l4_synth.synthesize_l4_texture(
                slime_ob, wall_ob, img.name,
                sim_ox=cfg.sim_ox, sim_oy=cfg.sim_oy, sim_scale=cfg.sim_scale,
                ridge_density=cfg.ridge_density, auto_res=cfg.auto_res, manual_res=cfg.manual_res,
                auto_res_cap=int(cfg.auto_res_cap),
                fill_mode=cfg.fill_mode, wall_align=cfg.wall_align, gabor_iters=cfg.gabor_iters, gabor_mode=cfg.gabor_mode,
                hairpin_split=cfg.hairpin_split, **l4_synth.flow_settings(cfg),
                auto_pack=cfg.auto_pack, compact_pack=cfg.compact_pack, guide_strokes=guide_strokes,
                uv_map_name=cfg.active_uv_name,
                bump_sh_group_name=cfg.bump_sh_ng_ref.name if cfg.bump_sh_ng_ref else gn["bump_sh_ng"],
                group_uid=guid, img_ref=img, bump_sh_ng=cfg.bump_sh_ng_ref,
                float_buffer=True, status_out=l4_status,
            )
        except Exception as exc:
            cfg.l4_status_msg = "模拟器已创建，首次 L4 生成失败，请检查外扩墙、分辨率和打包设置后刷新。"
            self.report({'WARNING'}, report_detail(cfg.l4_status_msg) + f" ({type(exc).__name__})")
            return {'FINISHED'}
        _adopt_height(cfg, img_out)
        cfg.hairpin_note = _hairpin_note(cfg, l4_status)
        pack_warn = _apply_l4_pack_status(cfg, l4_status)

        base_msg = rpt("[{}] Created a simulator for '{}' on UV map '{}', island #{}/{}. Simulated to frame 40. L4 float32, {} passes, {:.0f} ms.", cfg.gid, target.name, cfg.active_uv_name, cfg.island_idx, n_isl, _passes(cfg), ms)
        warns = []
        if mat_rep["status"] in ('MANUAL_REQUIRED', 'PARTIAL'):
            warns.append(rpt("Connect the material manually. {}", report_detail(' '.join(mat_rep['messages']))))
        if pack_warn:
            warns.append(report_detail(pack_warn))
        if warns:
            self.report({'WARNING'}, " ".join([base_msg, *warns]))
        elif mat_rep["localized_mats"]:
            shared = (report_detail(m) for m in mat_rep['messages'] if '共用' in m)
            self.report({'INFO'}, " ".join([base_msg, *shared]))
        else:
            self.report({'INFO'}, base_msg)
        return {'FINISHED'}


class SLIME2D_OT_recalculate_preview(bpy.types.Operator):
    bl_idname = "slime2d.recalculate_preview"
    bl_label = "Recalculate Subdivision"
    bl_translation_context = CTX
    bl_description = "Recalculate live subdivision from the bound island and discs without rebuilding the simulator or refreshing L4"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if not cfg or not cfg.target_obj or not cfg.uv_transfer_ng_ref:
            self.report({'WARNING'}, rpt("Create a simulator first."))
            return {'CANCELLED'}
        if cfg.target_obj.data.is_editmode:
            self.report({'WARNING'}, rpt("Leave Edit Mode on the target mesh first."))
            return {'CANCELLED'}
        _upd_preview_subdiv(cfg, context)
        return {'FINISHED'}


class SLIME2D_OT_update_uv_wall(bpy.types.Operator):
    bl_idname = "slime2d.update_uv_wall"
    bl_label = "Update UV Island and Wall"
    bl_translation_context = CTX
    bl_description = "Rebuild the collision wall using this group's island, wall scale and offset. Keep discs and guides"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            self.report({'WARNING'}, rpt("Create a simulation group first."))
            return {'CANCELLED'}
        if not _pads_ready(self, cfg):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        target, sim_col = cfg.target_obj, _get_sim_col(cfg)
        if not sim_col or not target or cfg.bound_target != target:
            self.report({'WARNING'}, rpt("No valid simulation binding. Create the simulator for this group first."))
            return {'CANCELLED'}
        try:
            islands, picked = _validate_island(target, context, cfg.island_idx)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, report_detail(error))
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        _bind_mask(cfg, target)
        isl_attr = _get_island_attr(cfg)
        cfg.island_idx = picked
        cfg.island_count = len(islands)

        wall_existing = {
            "wall_exp": _get_wall_exp(cfg),
            "wall_orig": _get_wall_orig(cfg),
            "wall_exp_rib": _get_wall_exp_rib(cfg),
            "uv_frame": cfg.uv_frame_ref if ownership.is_datablock_valid(cfg.uv_frame_ref, bpy.data.objects) else None,
        }
        wall_out = {}
        isl, _, _, _, wall_ob, orig_ob = uv_wall.build_uv_walls(
            sim_col, target,
            island_idx=cfg.island_idx,
            wall_scale=cfg.wall_scale,
            wall_inflate=cfg.wall_inflate,
            sim_ox=cfg.sim_ox, sim_oy=cfg.sim_oy, sim_scale=cfg.sim_scale,
            wall_exp_name=gn["wall_exp"],
            wall_orig_name=gn["wall_orig"],
            wall_exp_rib_name=gn["wall_exp_rib"],
            uv_frame_name=gn["uv_frame"],
            island_attr_name=isl_attr,
            group_uid=guid,
            existing_refs=wall_existing,
            out_refs=wall_out, islands=islands,
        )
        cfg.wall_exp_ref = wall_out.get("wall_exp", wall_ob)
        cfg.wall_orig_ref = wall_out.get("wall_orig", orig_ob)
        cfg.wall_exp_rib_ref = wall_out.get("wall_exp_rib")
        cfg.uv_frame_ref = wall_out.get("uv_frame")
        cfg.active_uv_name = isl["uv_layer_name"]
        preview.bind_uv(cfg)
        _refresh_live(cfg)

        bump_ng = _get_bump_sh_ng(cfg)
        uv_wall.update_bump_shader_params(
            uv_map_name=cfg.active_uv_name,
            bump_sh_group_name=bump_ng.name if bump_ng else gn["bump_sh_ng"],
            bump_sh_ng=bump_ng,
            group_uid=guid,
        )
        # A wall edit does not authorize changing material slots or rebuilding a shader.
        if any(not any(n.type == 'GROUP' and n.node_tree == bump_ng for n in mat.node_tree.nodes)
               for mat in {target.material_slots[target.data.polygons[i].material_index].material
                           for i in isl["face_indices"]
                           if target.data.polygons[i].material_index < len(target.material_slots)}
               if mat and mat.node_tree):
            cfg.mat_status_msg = "新选岛使用其他材质，已保留原接线。需要时请手动连接本组凹凸节点。"
        surface_map.invalidate_mapper_cache(target.name, island_attr_name=isl_attr, group_uid=guid)

        slime_ob = _get_slime_obj(cfg)
        if slime_ob:
            solver_gn.set_gn_modifier_input(slime_ob, _get_xpbd_mod_name(cfg), "Wall Object", wall_ob)
            ng = _get_xpbd_ng(cfg)
            if ng:
                for s in ng.interface.items_tree:
                    if getattr(s, "in_out", None) == 'INPUT' and s.name == "Wall Object":
                        s.default_value = wall_ob

        ctrl_col = _get_ctrl_col(cfg)
        mark_col = _get_mark_col(cfg)
        if mark_col and ctrl_col:
            mcol, _ = surface_map.rebuild_all_3d_markers(
                sim_col, target, ctrl_col, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=cfg.active_uv_name,
                mark_col_name=gn["mark_col"], mark_prefix=gn["mark_prefix"],
                island_attr_name=isl_attr, group_uid=guid, existing_mark_col=mark_col,
            )
            cfg.mark_col_ref = mcol
            _reset_sync_snap()
        col_3d = _get_guide3d_col(cfg)
        if col_3d:
            surface_map.sync_all_3d_guides_to_2d(
                sim_col, target, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                uv_name=cfg.active_uv_name,
                guide3d_col_name=gn["guide3d_col"],
                guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"],
                synced_2d_prefix=gn["synced2d_prefix"],
                island_attr_name=isl_attr, group_uid=guid,
                existing_col_3d=col_3d, existing_guide_col=_get_guide_col(cfg),
            )
            _sync_baffle_to_solver(cfg)
        self.report({'INFO'}, rpt("[{}] Updated the wall for UV island #{}.", cfg.gid, cfg.island_idx))
        return {'FINISHED'}

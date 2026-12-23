# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""L4 replay, synthesis, asynchronous result adoption and packing."""

import bpy
from .i18n import CTX, report_detail, rpt
from bpy.props import BoolProperty
from . import diagnostics, pad_ops, l4_synth, guide_ops, surface_map, ownership, l4_jobs
from .bindings import (
    _ensure_group_ready, _get_bump_sh_ng, _get_ctrl_col, _get_guide3d_col, _get_guide_col, _get_island_attr,
    _get_l4_img, _get_sim_col, _get_slime_obj, _get_wall_exp, _pads_ready,
    _sync_baffle_to_solver, get_active_group, group_names,
)
from .settings import _writes_paused
from .live_sync import _clear_group_sync_error, _record_group_sync_error, _reset_sync_snap


def _sync_active_curve(context, cfg, gn, sim_col, col_3d, guide_col):
    """Commit edits in this group before projecting all its guides for L4."""
    act = getattr(context, "active_object", None)
    if act is None or act.type != 'CURVE' or not cfg.target_obj:
        return
    trio = guide_ops.resolve_trio(act, col_3d, guide_col, cfg.group_uid)
    if not trio or act == trio[2]:
        return
    if act == trio[0]:
        sync = surface_map.sync_single_3d_to_2d
    elif act == trio[1] and act.slime2d_guide.is_control_proxy:
        guide_ops.flatten_curve_to_z0(act)
        sync = surface_map.sync_single_2d_ctrl_to_3d
    else:
        return
    segments = sync(
        sim_col, cfg.target_obj, act, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
        uv_name=(cfg.active_uv_name or None),
        guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
        ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
        island_attr_name=_get_island_attr(cfg), group_uid=cfg.group_uid,
        existing_col_3d=col_3d, existing_guide_col=guide_col,
    )
    if not segments and act.data.splines:
        raise ValueError("Active guide could not be projected")
    _sync_baffle_to_solver(cfg)


def _apply_l4_pack_status(cfg, l4_status):
    """Apply separate L4 synthesis & pack status onto `cfg`; return warning string if pack failed."""
    if not isinstance(l4_status, dict):
        return ""
    if l4_status.get("pack_attempted", False):
        if l4_status.get("pack_ok", False):
            cfg.l4_pack_status = "PACKED"
            cfg.l4_status_msg = ""
            return ""
        err = l4_status.get("pack_error", "未知打包异常")
        cfg.l4_pack_status = "PACK_FAILED"
        cfg.l4_status_msg = (
            f"L4 贴图已在内存中生成可用，但自动打包进 .blend 失败：{err}。"
            f"贴图尚未写入工程，请检查权限或保存工程后点“重新打包 L4”或直接导出副本。"
        )
        return f"自动打包失败（内存贴图已保留，请手动重试打包或导出）：{err}"
    cfg.l4_pack_status = "UNPACKED"
    cfg.l4_status_msg = ""
    return ""

class SLIME2D_OT_retry_pack_l4(bpy.types.Operator):
    bl_idname = "slime2d.retry_pack_l4"
    bl_label = "Repack L4 Map"
    bl_translation_context = CTX
    bl_description = "Pack this group's current L4 height map into the .blend"

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        img = _get_l4_img(cfg)
        if l4_jobs.busy() or not ownership.is_owned_by(img, cfg.group_uid, "l4_img"):
            self.report({'WARNING'}, rpt("Packing skipped. A job is running or the image does not belong to this group."))
            return {'CANCELLED'}
        ok, err = l4_synth.pack_l4_image(img) if cfg.compact_pack else l4_synth.pack_l4_image(img, False)
        if ok:
            cfg.l4_pack_status = "PACKED"
            cfg.l4_status_msg = ""
            self.report({'INFO'}, rpt("[{}] Packed L4 height map '{}' into the project.", cfg.gid, img.name))
            return {'FINISHED'}
        cfg.l4_pack_status = "PACK_FAILED"
        cfg.l4_status_msg = "重新打包失败，请先导出副本备份。"
        self.report({'ERROR'}, rpt("[{}] Packing failed. {}", cfg.gid, report_detail(err)))
        return {'CANCELLED'}


class SLIME2D_OT_clear_group_errors(bpy.types.Operator):
    bl_idname = "slime2d.clear_group_errors"
    bl_label = "Clear Errors and Retry"
    bl_translation_context = CTX
    bl_description = "Clear the projection cache and errors for this group, then try to rebuild the mapping between 3D and 2D"

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        if cfg.target_obj is not None and ownership.is_datablock_valid(cfg.target_obj, bpy.data.objects):
            surface_map.invalidate_mapper_cache(cfg.target_obj.name, island_attr_name=isl_attr, group_uid=guid)
        else:
            surface_map.invalidate_mapper_cache(group_uid=guid)
        _clear_group_sync_error(cfg)
        cfg.l4_status_msg = ""
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'WARNING'}, rpt("[{}] Mapping still failed. {} {}", cfg.gid, report_detail(detail), report_detail(rec)))
            return {'FINISHED'}
        _reset_sync_snap(context.scene)
        self.report({'INFO'}, rpt("[{}] Refreshed the projection cache and cleared the status messages.", cfg.gid))
        return {'FINISHED'}


def _passes(cfg):
    return l4_synth.l4_kernel.effective_iterations(cfg.ridge_density, cfg.gabor_iters, cfg.gabor_mode)


def _guide_stamp(cfg):
    col = _get_guide3d_col(cfg)
    return [(o.as_pointer(), surface_map.curve_geometry_fingerprint(o))
            for o in col.objects if guide_ops.valid_guide(o, col, cfg.group_uid, guide_ops.GUIDE_3D)] if col else []


def _read_job():
    ctx = bpy.context
    cfg = get_active_group(ctx.scene, allow_mutate=False)
    if cfg is None or ctx.mode == 'EDIT_CURVE':
        return None
    slime = _get_slime_obj(cfg)
    if slime is None:
        return None
    pad_ops.validate_controls(slime, _get_ctrl_col(cfg), cfg.group_uid)
    guides = guide_ops.collect_guide_strokes(
        _get_guide_col(cfg), global_influence=cfg.guide_default_influence,
        global_falloff=cfg.guide_default_falloff)
    return (ctx.scene, cfg, slime, _get_wall_exp(cfg), guides, _get_l4_img(cfg),
            _get_bump_sh_ng(cfg), _guide_stamp(cfg))


def _hairpin_note(cfg, status):
    """Report only applied constraints from a successfully committed L4."""
    if cfg.fill_mode not in ('WALL', 'FULL'):
        return ""
    count = status.get("hairpin_count", 0)
    if status.get("elastic_applied"):
        note = "上次 L4 · 弹性"
        if count:
            note += f" · {count} 处弯\n内 {cfg.hairpin_split:.3f} · 外 {cfg.hairpin_outer:.3f}"
            outer_count = status.get("elastic_stats", {}).get("outer_folds", 0)
            if cfg.hairpin_outer > 0. and outer_count < count:
                note += f"\n可调外圈 {outer_count}/{count}，可降低内部量"
        else:
            note += " · 无回弯"
        if status.get("elastic_stats", {}).get("contact_peak_pitch", 0.) > 1.e-5:
            return note + f"\n已应用挤压力 {cfg.l4_pressure:.2f}"
        return note + ("\n仅协调纹路，挤压力为 0" if not cfg.l4_pressure else "\n本次无接触，未产生挤压")
    if count:
        return f"上次 L4 · 经典 · {count} 处弯 · {cfg.hairpin_split:.3f}"
    if not status.get("hairpin_guides"):
        return "上次 L4 没有有效流向线" if cfg.hairpin_split or cfg.l4_flow == 'ELASTIC' else ""
    if status.get("hairpin_undersampled"):
        return "上次 L4 纹距不足 3.5 像素。请提高贴图尺寸或降低脊线密度，再刷新"
    if cfg.l4_flow == 'ELASTIC':
        return "上次 L4 沿用经典。请添加回弯或两条流向线，检查是否被圆片覆盖"
    return "上次 L4 没有可调发卡弯。请检查流向线是否回折，弯心是否被圆片覆盖"


def _image_width(cfg):
    return l4_synth.l4_kernel.resolution(cfg.ridge_density, cfg.sim_scale, cfg.auto_res,
                                         cfg.manual_res, int(cfg.auto_res_cap))


def _adopt_height(cfg, img):
    """Swap only linked siblings. Leave artist references and other groups intact."""
    old = cfg.l4_img_ref
    cfg.l4_img_ref = img
    if not old or old == img:
        return
    if cfg.sim_col_ref:
        for scene in bpy.data.scenes:
            for mate in scene.slime2d_groups:
                if (mate.group_uid == cfg.group_uid and mate.sim_col_ref == cfg.sim_col_ref
                        and mate.l4_img_ref == old):
                    mate.l4_img_ref = img
                    mate.l4_pack_status = "PACKED" if img.packed_file and not img.is_dirty else "UNPACKED"
    if old.users == 0 and ownership.is_owned_by(old, cfg.group_uid, "l4_img"):
        name = old.name
        bpy.data.images.remove(old)
        img.name = name


def _finish_job(current, result, started, status):
    scene, cfg, slime, wall, strokes, img, ng, stamp = current
    gn = group_names(cfg.gid)
    out, ms = l4_synth.commit_height(
        result, img.name if img else gn["l4_img"], cfg.ridge_density, cfg.auto_pack,
        cfg.active_uv_name or None, ng.name if ng else gn["bump_sh_ng"], cfg.group_uid,
        img, ng, True, status, started, cfg.compact_pack)
    _adopt_height(cfg, out)
    cfg.hairpin_note = _hairpin_note(cfg, status)
    warn = _apply_l4_pack_status(cfg, status)
    if not status.get('bump_updated'):
        warn += "未找到本组凹凸节点，已保留现有材质。"
    return f"[{cfg.gid}] 后台已完成 {len(result)}²，{_passes(cfg)} 次，耗时 {ms/1000:.1f} 秒。{warn}"


class SLIME2D_OT_cancel_l4(bpy.types.Operator):
    bl_idname = "slime2d.cancel_l4"
    bl_label = "Cancel Background Refresh"
    bl_translation_context = CTX

    def execute(self, context):
        if not l4_jobs.cancel():
            self.report({'WARNING'}, report_detail(l4_jobs.message))
            return {'CANCELLED'}
        return {'FINISHED'}


class SLIME2D_OT_replay_simulation(bpy.types.Operator):
    bl_idname = "slime2d.replay_simulation"
    bl_label = "Replay from Frame 0"
    bl_translation_context = CTX
    bl_description = "Play the entire scene frame by frame to restore the simulation cache. Save first as long animations may take time"

    def execute(self, context):
        scene = context.scene
        cfg = get_active_group(scene)
        if (not cfg or not _get_slime_obj(cfg) or cfg.is_frozen or l4_jobs.busy()
                or _writes_paused() or context.mode != 'OBJECT' or scene.frame_current < 0):
            self.report({'WARNING'}, rpt("Unfreeze this group, switch to Object Mode and use a nonnegative frame before replaying."))
            return {'CANCELLED'}
        end, sub = scene.frame_current, scene.frame_subframe
        try:
            for frame in range(end + 1):
                scene.frame_set(frame)
        finally:
            scene.frame_set(end, subframe=sub)
        context.view_layer.update()
        cfg.needs_replay = False
        return {'FINISHED'}


class SLIME2D_OT_refresh_l4(bpy.types.Operator):
    bl_idname = "slime2d.addon_refresh_l4"
    bl_label = "Refresh L4 Height Map"
    bl_translation_context = CTX
    bl_description = "Generate a 32-bit float L4 height map in memory from this group's simulated discs and 3D and 2D guides"

    background: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        if l4_jobs.busy():
            self.report({'WARNING'}, rpt("Cancel the current background job or wait for it to finish."))
            return {'CANCELLED'}
        cfg = get_active_group(context.scene, allow_mutate=False)
        if cfg is None:
            return {'CANCELLED'}
        if cfg.is_frozen:
            self.report({'WARNING'}, rpt("This group is frozen. Unfreeze it before refreshing L4. You can still export the existing map."))
            return {'CANCELLED'}
        l4_jobs.message = ""
        _ensure_group_ready(context.scene, cfg)
        if not _pads_ready(self, cfg):
            return {'CANCELLED'}
        gn = group_names(cfg.gid)
        guid = cfg.group_uid
        isl_attr = _get_island_attr(cfg)
        slime_ob = _get_slime_obj(cfg)
        if not slime_ob:
            self.report({'WARNING'}, rpt("Create a 2D simulator for this group first."))
            return {'CANCELLED'}

        if _writes_paused() or (cfg.needs_replay and context.scene.frame_current != 0):
            self.report({'WARNING'}, rpt("Replay the simulation after reopening the file. Kept the existing map."))
            return {'CANCELLED'}
        cfg.needs_replay = False
        # A manual refresh must stop on a sync failure instead of baking stale guides.
        try:
            sim_col = _get_sim_col(cfg)
            col_3d = _get_guide3d_col(cfg)
            guide_col = _get_guide_col(cfg)
            _sync_active_curve(context, cfg, gn, sim_col, col_3d, guide_col)
            if context.mode == 'EDIT_CURVE':
                bpy.ops.object.mode_set(mode='OBJECT')
            if sim_col and col_3d and any(guide_ops.valid_guide(o, col_3d, cfg.group_uid, guide_ops.GUIDE_3D)
                                         and len(o.data.splines) > 0 for o in col_3d.objects):
                reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
                if reason is not None:
                    _record_group_sync_error(cfg, reason, detail, rec)
                    self.report({'WARNING'}, rpt("Could not project the guides. Kept the existing map. Check the UV map and island mask."))
                    return {'CANCELLED'}
                else:
                    synced, _ = surface_map.sync_all_3d_guides_to_2d(
                        sim_col, cfg.target_obj, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                        uv_name=(cfg.active_uv_name or None),
                        guide3d_col_name=gn["guide3d_col"],
                        guide_col_name=gn["guide_col"],
                        ctrl_2d_prefix=gn["ctrl2d_prefix"],
                        synced_2d_prefix=gn["synced2d_prefix"],
                        force_rebuild_mapper=True,
                        island_attr_name=isl_attr, group_uid=guid,
                        existing_col_3d=col_3d, existing_guide_col=guide_col,
                    )
                    if synced < 0:
                        self.report({'WARNING'}, rpt("No valid mapping for this island. Kept the previous map and projection."))
                        return {'CANCELLED'}
                    _clear_group_sync_error(cfg)
                    _sync_baffle_to_solver(cfg)

            guide_strokes = guide_ops.collect_guide_strokes(
                guide_col, global_influence=cfg.guide_default_influence, global_falloff=cfg.guide_default_falloff
            )
        except Exception as exc:
            diagnostics.report("refresh.guides", exc, cfg)
            warning = "引导线同步失败，已停止刷新并保留原图。请检查引导线配对和 UV。"
            _record_group_sync_error(cfg, "SYNC_FAILED", warning)
            self.report({'WARNING'}, report_detail(warning))
            return {'CANCELLED'}

        wall_ob = _get_wall_exp(cfg)

        img_ref = _get_l4_img(cfg)
        bump_ng = _get_bump_sh_ng(cfg)
        l4_status = {}
        try:
            if self.background:
                inputs = (context.scene, cfg, slime_ob, wall_ob, guide_strokes, img_ref,
                          bump_ng, _guide_stamp(cfg))
                l4_jobs.start(inputs, _read_job, _finish_job)
                return {'FINISHED'}
            img, ms = l4_synth.synthesize_l4_texture(
                slime_ob, wall_ob, (img_ref.name if img_ref else gn["l4_img"]),
                sim_ox=cfg.sim_ox, sim_oy=cfg.sim_oy, sim_scale=cfg.sim_scale,
                ridge_density=cfg.ridge_density, auto_res=cfg.auto_res, manual_res=cfg.manual_res,
                auto_res_cap=int(cfg.auto_res_cap),
                fill_mode=cfg.fill_mode, wall_align=cfg.wall_align, gabor_iters=cfg.gabor_iters, gabor_mode=cfg.gabor_mode,
                hairpin_split=cfg.hairpin_split, **l4_synth.flow_settings(cfg),
                auto_pack=cfg.auto_pack, compact_pack=cfg.compact_pack, guide_strokes=guide_strokes,
                uv_map_name=(cfg.active_uv_name or None),
                bump_sh_group_name=(bump_ng.name if bump_ng else gn["bump_sh_ng"]),
                group_uid=guid, img_ref=img_ref, bump_sh_ng=bump_ng,
                float_buffer=True, status_out=l4_status,
            )
        except Exception as e:
            cfg.l4_status_msg = "L4 合成失败，未替换原图。请检查外扩墙、内存和打包设置。"
            self.report({'WARNING'}, f"[{cfg.gid}] {report_detail(cfg.l4_status_msg)} ({type(e).__name__})")
            return {'CANCELLED'}

        _adopt_height(cfg, img)
        cfg.hairpin_note = _hairpin_note(cfg, l4_status)
        pack_warn = _apply_l4_pack_status(cfg, l4_status)
        bump_warn = ""
        if l4_status.get("bump_updated") is False:
            bump_warn = "未定位到本组归属的凹凸节点组，已跳过材质贴图写入以保护同名用户节点组；请检查材质节点或手动连接新贴图。"
            if bump_warn not in (cfg.mat_status_msg or ""):
                cfg.mat_status_msg = f"{cfg.mat_status_msg} {bump_warn}".strip()
        g_info = rpt(", guides: {}", len(guide_strokes)) if guide_strokes else ""
        prec_lbl = rpt("32-bit float") if img.is_float else rpt("8-bit")
        base_msg = rpt("[{}] Refreshed L4, {}×{} ({}){}. {} passes, {:.0f} ms.", cfg.gid, img.size[0], img.size[1], prec_lbl, g_info, _passes(cfg), ms)
        warns = [report_detail(w) for w in (pack_warn, bump_warn) if w]
        if warns:
            self.report({'WARNING'}, " ".join([base_msg, *warns]))
        else:
            self.report({'INFO'}, base_msg)
        return {'FINISHED'}

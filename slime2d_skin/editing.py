# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Disc, marker, curve and planar editing operators."""

import math
import bpy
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
    bl_label = "+ 添加圆片/椭圆"
    bl_description = "为当前分组追加一个新软体片及配对空物体"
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
            self.report({'WARNING'}, "请先为当前分组创建 2D 挤压模拟器。")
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
            self.report({'INFO'}, f"[{cfg.gid}] 已添加第 {n_tot} 片 ({emp.name})")
        except (RuntimeError, ValueError, ReferenceError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        return {'FINISHED'}


class SLIME2D_OT_remove_pad(bpy.types.Operator):
    bl_idname = "slime2d.addon_remove_pad"
    bl_label = "- 删除选中/最后片"
    bl_description = "删除当前选中的控制空物体/3D球形标记对应的软体片（未选则删最后一片），支持全部删至 0 片"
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
            self.report({'WARNING'}, "所选空物体不属于本组，已取消删片。")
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
        self.report({'INFO'}, f"[{cfg.gid}] 已删除软体片，当前剩余 {n_rem} 片" + ("（0 片纯画笔模式）" if n_rem == 0 else ""))
        return {'FINISHED'}


class SLIME2D_OT_toggle_3d_markers(bpy.types.Operator):
    bl_idname = "slime2d.toggle_3d_markers"
    bl_label = "刷新 3D 球形标记"
    bl_description = "在当前分组 3D 模型表面生成贴合表面的球形空物体标记（不显示 3D 圆片本体，拖动实时同步 2D）"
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
            self.report({'WARNING'}, "请先创建 2D 挤压模拟器。")
            return {'CANCELLED'}
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'ERROR'}, f"[{cfg.gid}] 刷新 3D 标记失败：{detail} {rec}")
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
        self.report({'INFO'}, f"[{cfg.gid}] 已在 '{cfg.target_obj.name}' 表面生成 {cnt} 个 3D 球形标记")
        return {'FINISHED'}


class SLIME2D_OT_add_pad_at_3d_cursor(bpy.types.Operator):
    bl_idname = "slime2d.add_pad_at_3d_cursor"
    bl_label = "+ 3D 游标放片"
    bl_description = "按 Shift+右键将 3D 游标点在模型表面，再点此按钮即可在该位置同步放置 3D 球形标记与 2D 软体片"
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
            self.report({'WARNING'}, "请先创建 2D 挤压模拟器。")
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
            self.report({'ERROR'}, f"[{cfg.gid}] 投影失败：{detail or '无法建立 3D 表面与 UV 的映射关系。'} {rec}")
            return {'CANCELLED'}

        res = mapper.world_3d_to_sim_2d(context.scene.cursor.location, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale)
        if res is None:
            self.report({'WARNING'}, "3D 游标未能投影到目标模型表面。")
            return {'CANCELLED'}
        sx, sy, loc_3d, nrm_3d, in_isl = res
        if not in_isl:
            self.report({'WARNING'}, "3D 游标所在位置不在目标 UV 岛内，请用 Shift+右键将游标点到目标区域表面。")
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
        self.report({'INFO'}, f"[{cfg.gid}] 已在 3D 表面放置第 {n_tot} 片 ({emp.name})")
        return {'FINISHED'}


class SLIME2D_OT_sync_empties(bpy.types.Operator):
    bl_idname = "slime2d.addon_sync_empties"
    bl_label = "空物体 → 圆片"
    bl_description = "在编辑模式移动/捏形圆片后，将所有控制空物体与 3D 标记对齐到对应圆片中心"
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
        self.report({'INFO'}, f"[{cfg.gid}] 已将 {cnt} 个控制空物体对齐到圆片中心")
        return {'FINISHED'}


class SLIME2D_OT_sync_pads_to_empties(bpy.types.Operator):
    bl_idname = "slime2d.addon_sync_pads_to_empties"
    bl_label = "圆片 → 空物体"
    bl_description = "在物体模式摆好控制空物体/3D标记后，将所有圆片的第 0 帧基准位置与旋转角度对齐到空物体"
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
        self.report({'INFO'}, f"[{cfg.gid}] 已将 {cnt} 个软体圆片（含旋转）对齐到控制空物体并重置第 0 帧")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Unified 3D <-> 2D Guide Curve Operators (Separate 3D/2D Entry, 1:1 Interoperable!)
# ---------------------------------------------------------------------------

class SLIME2D_OT_draw_3d_guide(bpy.types.Operator):
    bl_idname = "slime2d.draw_3d_guide"
    bl_label = "3D 表面画笔绘制引导线"
    bl_description = "在 3D 模型表面用画笔绘制贴面引导线或隔断线（自动配对 1:1 2D 控点与精确投影，3D/2D 均可自由编辑）"
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(
        name="3D 画笔模式",
        items=[
            ('FLOW', "3D 流向/趋势线", "在 3D 表面直接绘制引导纹路走向的贴面曲线"),
            ('BAFFLE', "3D 物理隔断板", "在 3D 表面直接绘制物理隔断线（挡扁圆片）"),
            ('NEW', "新建 3D 独立线", "新建一条 3D/2D 互通的独立引导线"),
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
            self.report({'WARNING'}, "请先创建 2D 挤压模拟器。")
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
            msg = f"[{cfg.gid}] 已进入 3D 贴面画笔（隔断板·橙红），画完自动同步 2D 控点与投影"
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
            msg = f"[{cfg.gid}] 已新建互通引导线 '{ob3d.name}'（3D 起笔）"
        else:
            ob3d, _, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, gn["flow3d_curve"],
                is_baffle=False, influence=cfg.guide_default_influence,
                falloff=cfg.guide_default_falloff, phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = f"[{cfg.gid}] 已进入 3D 贴面画笔（流向/趋势线），画完自动同步 2D 控点与投影"

        if ob3d is None:
            self.report({'WARNING'}, guide_ops.PAIR_WARNING)
            return {'CANCELLED'}
        surface_map.enter_3d_surface_draw_mode(context, ob3d)
        _CURVE_FP_CACHE[ob3d.name] = surface_map.curve_geometry_fingerprint(ob3d)
        self.report({'INFO'}, msg)
        return {'FINISHED'}


class SLIME2D_OT_sync_3d_guides(bpy.types.Operator):
    bl_idname = "slime2d.sync_3d_guides"
    bl_label = "完成 3D 画笔并同步到 2D"
    bl_description = "将当前分组所有 3D 曲线的顶点/曲柄与精确投影同步到 2D 模拟区，并更新物理隔断边"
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
            self.report({'WARNING'}, "请先创建 2D 挤压模拟器。")
            return {'CANCELLED'}
        active = context.active_object
        if (active and active.type == 'CURVE'
                and not guide_ops.resolve_trio(active, cfg.guide3d_col_ref, cfg.guide_col_ref, guid)):
            self.report({'WARNING'}, guide_ops.PAIR_WARNING)
            return {'CANCELLED'}
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'ERROR'}, f"[{cfg.gid}] 3D→2D 投影失败：{detail} {rec}")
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
            self.report({'WARNING'}, "没有有效的可见引导线或 UV 岛，已保留原投影。")
            return {'CANCELLED'}
        _, n_edges = _sync_baffle_to_solver(cfg)
        _clear_group_sync_error(cfg)
        _CURVE_FP_CACHE.clear()
        context.scene.frame_set(0)
        context.view_layer.update()
        self.report({'INFO'}, f"[{cfg.gid}] 已同步 {n_cu} 组 3D 线 → 2D 控点与 {n_seg} 段精确投影（隔断边 {n_edges} 段）")
        return {'FINISHED'}


class SLIME2D_OT_clear_3d_guides(bpy.types.Operator):
    bl_idname = "slime2d.clear_3d_guides"
    bl_label = "清空引导线"
    bl_description = "仅删除当前分组由插件创建的互通引导线（自动保留用户手动放入集合的非插件对象）"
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
            self.report({'WARNING'}, f"[{cfg.gid}] 已清空 {cnt} 个插件引导线；保留了 {len(protected)} 个非插件对象")
        else:
            self.report({'INFO'}, f"[{cfg.gid}] 已清空当前分组全部引导线 ({cnt} 个曲线数据)")
        return {'FINISHED'}


class SLIME2D_OT_draw_guide(bpy.types.Operator):
    bl_idname = "slime2d.draw_guide"
    bl_label = "2D 画笔绘制引导线"
    bl_description = "切正交顶视图在 2D 模拟区用画笔创建/编辑顶点与曲柄，实时 1:1 同步到 3D 模型表面并由 3D 投影显示"
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(
        name="画笔模式",
        items=[
            ('FLOW', "2D 流向/趋势线", "在 2D 模拟区绘制/编辑引导线控点，实时同步到 3D 模型"),
            ('BAFFLE', "2D 物理隔断板", "在 2D 模拟区绘制/编辑物理隔断线，实时同步到 3D 模型"),
            ('NEW', "新建 2D 独立线", "新建一条 2D/3D 互通的独立引导线"),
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
            self.report({'WARNING'}, "请先点击“一键创建 2D 挤压模拟器”。")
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
            msg = f"[{cfg.gid}] 已进入 2D 画笔（隔断板·控点代理），画完实时同步至 3D 表面"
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
            msg = f"[{cfg.gid}] 已新建互通引导线 '{ob3d.name}'（2D 起笔）"
        else:
            ob3d, ob2d_ctrl, _ = surface_map.ensure_unified_guide_pair(
                sim_col, cfg.target_obj, gn["flow3d_curve"],
                is_baffle=False, influence=cfg.guide_default_influence,
                falloff=cfg.guide_default_falloff, phase_lock=False, bbox_diag=bdiag,
                guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                group_uid=guid, existing_col_3d=col_3d, existing_guide_col=guide_col,
            )
            msg = f"[{cfg.gid}] 已进入 2D 画笔（流向/趋势线·控点代理），画完实时同步至 3D 表面"

        if ob3d is None or ob2d_ctrl is None:
            self.report({'WARNING'}, guide_ops.PAIR_WARNING)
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
    bl_label = "完成 2D 画笔并同步到 3D"
    bl_description = "拍平 2D 控点到 Z=0、退出画笔编辑，将 2D 顶点/曲柄同步至 3D 模型并刷新精确 2D 投影与隔断边"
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
            self.report({'WARNING'}, "请先创建并选中本组的 2D 控点线。")
            return {'CANCELLED'}
        if act and act.type == 'CURVE':
            targets = [act]
        else:
            targets = [ob for ob in guide_col.objects
                       if ownership.is_owned_by(ob, guid, guide_ops.CTRL)]
        for ob in targets:
            trio = guide_ops.resolve_trio(ob, col_3d, guide_col, guid)
            if not trio or ob != trio[1]:
                self.report({'WARNING'}, guide_ops.PAIR_WARNING)
                return {'CANCELLED'}
        if not targets:
            self.report({'WARNING'}, "当前组没有 2D 控点线。")
            return {'CANCELLED'}
        reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
        if reason is not None:
            _record_group_sync_error(cfg, reason, detail, rec)
            self.report({'ERROR'}, f"[{cfg.gid}] 2D→3D 投影失败：{detail} {rec}")
            return {'CANCELLED'}
        mapper = surface_map.get_cached_mapper(
            cfg.target_obj, uv_name=(cfg.active_uv_name or None),
            island_attr_name=isl_attr, group_uid=guid, force_rebuild=True,
        )
        if mapper is None:
            self.report({'WARNING'}, "无法建立当前组的 UV 映射。")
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
                self.report({'WARNING'}, "当前线没有生成有效投影，请检查控制点和 UV 岛。")
                return {'CANCELLED'}
            n_synced += 1

        _, n_edges = _sync_baffle_to_solver(cfg)
        _CURVE_FP_CACHE.clear()
        context.scene.frame_set(0)
        context.view_layer.update()
        self.report({'INFO'}, f"[{cfg.gid}] 已将 {n_synced} 组 2D 控点同步至 3D 并刷新投影（隔断边 {n_edges} 段）")
        return {'FINISHED'}


class SLIME2D_OT_guide_to_pad(bpy.types.Operator):
    bl_idname = "slime2d.guide_to_pad"
    bl_label = "闭合线 → 转软体片 (3D/2D通用)"
    bl_description = "从本组的一条闭合引导线生成软体片，保留原笔迹。多条样条时请在编辑模式只选中其中一条"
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
            self.report({'WARNING'}, "请先创建 2D 挤压模拟器。")
            return {'CANCELLED'}

        target_curve = context.active_object
        trio = guide_ops.resolve_trio(target_curve, col_3d, guide_col, guid)
        if not trio or target_curve == trio[2]:
            self.report({'WARNING'}, "请选择本组独立的 3D 引导线或 2D 控点线。")
            return {'CANCELLED'}
        sp_idx = guide_ops.selected_closed_spline(target_curve)
        if sp_idx is None:
            self.report({'WARNING'}, "请选择一条至少三点的闭合样条。多条样条时请在编辑模式只选其中一条。")
            return {'CANCELLED'}
        if (not cfg.target_obj or cfg.target_obj.type != 'MESH'
                or not cfg.target_obj.data.uv_layers.get(cfg.active_uv_name)
                or not cfg.target_obj.data.attributes.get(isl_attr)):
            self.report({'WARNING'}, "请先确认目标模型和 UV 并更新外扩墙。")
            return {'CANCELLED'}
        if (not ownership.is_owned_by(slime_ob, guid, "slime_obj") or slime_ob.data.users != 1
                or not ownership.is_owned_by(slime_ob.data, guid, "slime_obj_data")
                or not ownership.is_owned_by(ctrl_col, guid, "ctrl_col")):
            self.report({'WARNING'}, "软体数据被共享或归属不明，已取消转片。")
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
            self.report({'WARNING'}, f"无法转片：{e}")
            return {'CANCELLED'}
        except RuntimeError as e:
            self.report({'WARNING'}, f"转换失败：{e}")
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
        self.report({'INFO'}, f"[{cfg.gid}] 已将 {src_mode} 闭合轮廓转为第 {n_tot} 个软体片 ({emp.name})，已保留原笔迹。")
        return {'FINISHED'}


class SLIME2D_OT_clear_guides(bpy.types.Operator):
    bl_idname = "slime2d.clear_guides"
    bl_label = "清空全部引导线"
    bl_description = "删除当前分组全部 3D/2D 互通引导线与投影"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        return bpy.ops.slime2d.clear_3d_guides()

class SLIME2D_OT_edit_translate_2d(bpy.types.Operator):
    bl_idname = "slime2d.edit_translate_2d"
    bl_label = "2D 平面移动 (锁 Z=0)"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if not _is_editing_slime(context):
            return {'PASS_THROUGH'}
        bpy.ops.transform.translate('INVOKE_DEFAULT', constraint_axis=(True, True, False), orient_type='GLOBAL')
        return {'FINISHED'}


class SLIME2D_OT_edit_rotate_2d(bpy.types.Operator):
    bl_idname = "slime2d.edit_rotate_2d"
    bl_label = "2D 平面旋转 (仅绕 Z 轴)"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if not _is_editing_slime(context):
            return {'PASS_THROUGH'}
        bpy.ops.transform.rotate('INVOKE_DEFAULT', constraint_axis=(False, False, True), orient_type='GLOBAL')
        return {'FINISHED'}


class SLIME2D_OT_edit_scale_2d(bpy.types.Operator):
    bl_idname = "slime2d.edit_scale_2d"
    bl_label = "2D 平面缩放 (锁 Z=0)"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if not _is_editing_slime(context):
            return {'PASS_THROUGH'}
        bpy.ops.transform.resize('INVOKE_DEFAULT', constraint_axis=(True, True, False), orient_type='GLOBAL')
        return {'FINISHED'}


class SLIME2D_OT_toggle_2d_edit(bpy.types.Operator):
    bl_idname = "slime2d.toggle_2d_edit"
    bl_label = "进入 / 退出 2D 顶视编辑"
    bl_description = "一键切到正交顶视图编辑当前分组软体片形状；再次点击则拍平 Z=0、退出编辑并同步空物体"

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
            self.report({'WARNING'}, "请先创建 2D 挤压模拟器。")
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
            self.report({'INFO'}, f"[{cfg.gid}] 已退出编辑、拍平 Z=0 并同步控制空物体")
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

        self.report({'INFO'}, f"[{cfg.gid}] 已进入 2D 顶视编辑（按 L 选单片，G/R/S 全程锁 XY 平面；勿删点/面）")
        return {'FINISHED'}

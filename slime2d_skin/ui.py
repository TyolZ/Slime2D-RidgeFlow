# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Slime2D group list, sidebar and diagnostic summary dialog."""

import unicodedata
import bpy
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
            t_lbl = item.target_obj.name if item.target_obj else "未绑定"
            sub = row.row()
            sub.scale_x = 0.72
            sub.label(text=f"[{t_lbl}]")
            row.prop(item, "is_frozen", text="", emboss=False,
                     icon=('HIDE_ON' if item.is_frozen else 'HIDE_OFF'))
        elif self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            layout.label(text=item.gid, icon='OUTLINER_COLLECTION')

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

    lines = []
    for para in str(text).splitlines():
        if not para:
            lines.append("")
            continue
        cur = []
        cur_px = 0.0
        for ch in para:
            w = _char_display_px(ch, ui_scale)
            if cur and (cur_px + w > avail_px):
                lines.append("".join(cur))
                cur = [ch]
                cur_px = w
            else:
                cur.append(ch)
                cur_px += w
        if cur:
            lines.append("".join(cur))
    return lines


def _draw_wrapped_lines(layout, context, text, pad_px=52):
    col = layout.column(align=True)
    col.scale_y = 0.85
    for line in _wrap_text_for_region(text, context, pad_px=pad_px):
        col.label(text=line)


class SLIME2D_OT_show_status_detail(bpy.types.Operator):
    bl_idname = "slime2d.show_status_detail"
    bl_label = "完整状态详情"
    bl_description = "查看完整提示，点击确定可复制不含路径和对象名的状态摘要"

    kind: EnumProperty(
        name="消息类别",
        items=[
            ('SYNC', "同步/投影异常", ""),
            ('MAT', "材质接入提示", ""),
            ('L4', "L4 打包/导出状态", ""),
        ],
        default='SYNC',
    )

    def _get_message(self, context):
        cfg = get_active_group(context.scene, auto_create=False, allow_mutate=False)
        if cfg is None:
            return "无活动分组", ""
        if self.kind == 'MAT':
            return f"[{cfg.gid}] 材质接入提示", cfg.mat_status_msg or "无提示"
        if self.kind == 'L4':
            return f"[{cfg.gid}] L4 状态与导出提示", cfg.l4_status_msg or "正常"
        return f"[{cfg.gid}] 同步/投影异常 [{cfg.sync_error_key}] (×{max(1, cfg.sync_error_count)})", cfg.sync_error_msg or "无异常"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        layout = self.layout
        title, msg = self._get_message(context)
        layout.label(text=title, icon='INFO')
        box = layout.box()
        col = box.column(align=True)
        col.scale_y = 0.9
        # Dialog width is 520px -> wrap generously at ~36 CJK chars per line
        cur = []
        w_acc = 0.0
        for ch in msg:
            cw = 13.0 if unicodedata.east_asian_width(ch) in ('W', 'F') else 7.0
            if cur and (w_acc + cw > 470.0):
                col.label(text="".join(cur))
                cur = [ch]
                w_acc = cw
            else:
                cur.append(ch)
                w_acc += cw
        if cur:
            col.label(text="".join(cur))
        layout.label(text="确定后只复制状态摘要，不含名称、路径或异常原文。", icon='COPYDOWN')

    def execute(self, context):
        cfg = get_active_group(context.scene, auto_create=False, allow_mutate=False)
        if not cfg:
            return {'CANCELLED'}
        full = (f"RidgeFlow / {self.kind} / Blender {bpy.app.version_string} / "
                f"L4 {cfg.l4_pack_status} / sync errors {cfg.sync_error_count}")
        if context.window_manager is not None:
            context.window_manager.clipboard = full
        self.report({'INFO'}, "已复制状态摘要。")
        return {'FINISHED'}

class SLIME2D_PT_main(bpy.types.Panel):
    bl_label = "Slime2D · 实时预览优化"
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

        caption = layout.column(align=True)
        caption.active = False
        caption.scale_y = 0.82
        if context.region.width >= 255 * context.preferences.system.ui_scale:
            caption.label(text="Procedural Skin Ridge Generator", translate=False)
        else:
            caption.label(text="Procedural Skin", translate=False)
            caption.label(text="Ridge Generator", translate=False)

        # 0. Multi-Group Session Switcher
        box0 = layout.box()
        box0.label(text=f"⓪ 模拟分组管理 (共 {len(sc.slime2d_groups)} 组，互不覆盖)", icon='OUTLINER_COLLECTION')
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
            row_init.operator("slime2d.create_simulator", text="一键创建首个 2D 挤压模拟器", icon='PLAY')
            return

        gn = group_names(cfg.gid)
        l4_img = _get_l4_img(cfg)

        if cfg.is_frozen:
            warn = box0.row()
            warn.prop(cfg, "is_frozen", text=f"[{cfg.gid}] 已休眠（点此唤醒编辑）", icon='HIDE_ON', toggle=True)

        if cfg.sync_error_msg:
            err_box = box0.box()
            err_box.alert = True
            err_box.label(text=f"同步/投影异常 [{cfg.sync_error_key}] (×{max(1, cfg.sync_error_count)})", icon='ERROR')
            _draw_wrapped_lines(err_box, context, cfg.sync_error_msg)
            row_eb = err_box.row(align=True)
            row_eb.operator("slime2d.clear_group_errors", text="清除并重试", icon='FILE_REFRESH')
            op_ed = row_eb.operator("slime2d.show_status_detail", text="详情 / 复制摘要", icon='COPYDOWN')
            op_ed.kind = 'SYNC'

        # 1. Target Model & One-Click UV Island Simulator Creation
        box1 = layout.box()
        box1.label(text=f"① 目标模型与 UV 岛 [{cfg.gid}]", icon='UV')
        col1 = box1.column(align=True)
        target_row = col1.row()
        target_row.enabled = not cfg.sim_col_ref
        target_row.prop(cfg, "target_obj", text="目标模型")
        if cfg.sim_col_ref:
            col1.label(text="换模型请选中后新建组")
            col1.prop(cfg, "render_pads")
        row_i = col1.row(align=True)
        row_i.prop(cfg, "island_idx", text="UV 岛编号")
        if cfg.island_count > 0:
            row_i.label(text=f"/ 共 {cfg.island_count} 岛")
        if cfg.active_uv_name:
            img_lbl = l4_img.name if l4_img else gn["l4_img"]
            col1.label(text=f"绑定 UV: {cfg.active_uv_name} | 贴图: {img_lbl}", icon='GROUP_UVS')
        col1.prop(cfg, "wall_scale", text="UV 墙外扩缩放")
        col1.prop(cfg, "wall_inflate", text="UV 墙等距外扩")
        col1.prop(cfg, "preserve_material", text="保留原材质仅注入凹凸")
        if not cfg.preserve_material:
            col1.label(text="创建时用预览材质覆盖目标岛的材质槽", icon='INFO')
        if cfg.mat_status_msg:
            note = box1.box()
            note.label(text="材质/兼容提示（已保留原数据）:", icon='INFO')
            _draw_wrapped_lines(note, context, cfg.mat_status_msg)
            op_md = note.operator("slime2d.show_status_detail", text="查看详情 / 复制摘要", icon='COPYDOWN')
            op_md.kind = 'MAT'
        box1.separator()
        row_go = box1.row()
        row_go.scale_y = 1.3
        row_go.operator("slime2d.create_simulator", icon='PLAY')
        box1.operator("slime2d.update_uv_wall", icon='MOD_SOLIDIFY')

        # 2. Multi-Pad Management + 3D Surface Vortex Markers + Bidirectional Sync
        slime_ob = _get_slime_obj(cfg)
        n_pads = (len(slime_ob.data.vertices) // pad_ops.PER) if slime_ob else 0
        box2 = layout.box()
        box2.label(text=f"② 软体圆片/椭圆管理 (当前 {n_pads} 片)", icon='MESH_CIRCLE')
        col2 = box2.column(align=True)
        col2.prop(cfg, "new_pad_radius", text="新片基准半径")
        col2.prop(cfg, "new_pad_aspect", text="椭圆长宽比 (1=圆)")
        col2.prop(cfg, "new_pad_angle", text="初始角度°")
        row2 = box2.row(align=True)
        row2.operator("slime2d.addon_add_pad", icon='ADD')
        row2.operator("slime2d.addon_remove_pad", icon='REMOVE')
        row3d = box2.row(align=True)
        row3d.operator("slime2d.toggle_3d_markers", text="刷新 3D 球形标记", icon='SPHERE')
        row3d.operator("slime2d.add_pad_at_3d_cursor", text="+ 3D 游标放片", icon='CURSOR')
        box2.prop(cfg, "live_3d_sync", text="3D 球形标记 ↔ 2D 实时同步")

        is_ed = (context.active_object == slime_ob and slime_ob is not None and context.mode == 'EDIT_MESH')
        ed_label = "退出编辑并同步空物体" if is_ed else "进入 2D 顶视编辑捏形"
        box2.operator("slime2d.toggle_2d_edit", text=ed_label, icon='EDITMODE_HLT', depress=is_ed)
        row_sync = box2.row(align=True)
        row_sync.operator("slime2d.addon_sync_empties", icon='PIVOT_MEDIAN')
        row_sync.operator("slime2d.addon_sync_pads_to_empties", icon='OBJECT_ORIGIN')
        box2.prop(cfg, "lock_2d_edit", text="编辑模式硬锁 XY 平面 (Z=0)")
        box2.prop(cfg, "pad_visual", text="圆片显示")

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
        box_g.label(text=f"③ 3D/2D 互通引导线与隔断板 (曲线:{n_3d} / 投影段:{n_proj})", icon='GREASEPENCIL')

        act = context.active_object
        active_trio = guide_ops.resolve_trio(act, col_3d, guide_col, cfg.group_uid)
        is_draw_3d = context.mode == 'EDIT_CURVE' and active_trio and act == active_trio[0]
        is_draw_2d = context.mode == 'EDIT_CURVE' and active_trio and act == active_trio[1]

        sub3d = box_g.box()
        sub3d.label(text="3D 表面画线 / 编辑 (实时同步 2D 控点与投影)", icon='SURFACE_NCURVE')
        if is_draw_3d:
            row_f3 = sub3d.row()
            row_f3.scale_y = 1.3
            row_f3.operator("slime2d.sync_3d_guides", text="完成 3D 画笔并同步到 2D", icon='CHECKMARK', depress=True)
        else:
            row_3a = sub3d.row(align=True)
            op3f = row_3a.operator("slime2d.draw_3d_guide", text="3D 画流向线", icon='CURVE_PATH')
            op3f.mode = 'FLOW'
            op3b = row_3a.operator("slime2d.draw_3d_guide", text="3D 画隔断板", icon='MOD_BUILD')
            op3b.mode = 'BAFFLE'
        row_3b = sub3d.row(align=True)
        op3n = row_3b.operator("slime2d.draw_3d_guide", text="+ 3D 独立线", icon='ADD')
        op3n.mode = 'NEW'
        row_3b.operator("slime2d.guide_to_pad", text="闭合线转片", icon='MESH_CIRCLE')
        row_3b.operator("slime2d.sync_3d_guides", text="3D→2D", icon='FILE_REFRESH')

        sub2d = box_g.box()
        sub2d.label(text="2D 控点画线 / 捏曲柄 (实时同步 3D 与投影)", icon='CURVE_BEZCURVE')
        if is_draw_2d:
            row_fin = sub2d.row()
            row_fin.scale_y = 1.3
            row_fin.operator("slime2d.finish_guide_draw", text="完成 2D 画笔并同步到 3D", icon='CHECKMARK', depress=True)
        else:
            row_g1 = sub2d.row(align=True)
            op_f = row_g1.operator("slime2d.draw_guide", text="2D 画流向线", icon='CURVE_PATH')
            op_f.mode = 'FLOW'
            op_b = row_g1.operator("slime2d.draw_guide", text="2D 画隔断板", icon='MOD_BUILD')
            op_b.mode = 'BAFFLE'

        row_g2 = sub2d.row(align=True)
        op_n = row_g2.operator("slime2d.draw_guide", text="+ 2D 独立线", icon='ADD')
        op_n.mode = 'NEW'
        row_g2.operator("slime2d.guide_to_pad", text="闭合线转片", icon='MESH_CIRCLE')
        row_g2.operator("slime2d.finish_guide_draw", text="2D→3D", icon='FILE_REFRESH')
        row_g2.operator("slime2d.clear_guides", text="清空", icon='TRASH')

        if active_trio:
            gp = act.slime2d_guide
            sub = box_g.box()
            sub.label(text=f"当前线: {act.name}", icon='OUTLINER_OB_CURVE')
            sub.prop(gp, "is_baffle", text="作为物理隔断板 (挡扁圆片)")
            sub.prop(gp, "influence", text="流向影响力 (0=圆扩 1=强贴)", slider=True)
            sub.prop(gp, "falloff", text="影响宽度")
            sub.prop(gp, "phase_lock", text="贴线对齐相位 (单脊压线)")
        else:
            col_gd = box_g.column(align=True)
            col_gd.prop(cfg, "guide_default_influence", text="默认流向影响力", slider=True)
            col_gd.prop(cfg, "guide_default_falloff", text="默认影响宽度")

        # 4. Physics Feel
        box3 = layout.box()
        box3.label(text="④ 物理手感调节", icon='PHYSICS')
        col3 = box3.column(align=True)
        col3.prop(cfg, "hardness", text="软硬程度 (回弹)", slider=True)
        col3.prop(cfg, "deformability", text="形变程度 (压扁)", slider=True)
        col3.separator()
        col3.prop(cfg, "rot_stiffness", text="旋转跟随刚度")
        col3.prop(cfg, "iterations", text="物理迭代次数")
        col3.prop(cfg, "disk_gap", text="盘间预留间距")
        col3.prop(cfg, "enable_wall", text="启用外扩围墙碰撞")
        col3.prop(cfg, "enable_baffles", text="启用画笔隔断碰撞")
        if cfg.enable_baffles:
            col3.prop(cfg, "baffle_margin", text="隔断预留间距")

        # 5. Dual-Channel Preview & L4 Synthesis / Export
        box4 = layout.box()
        box4.label(text="⑤ 预览与 L4 高精皮纹", icon='IMAGE_DATA')
        col4 = box4.column(align=True)
        col4.prop(cfg, "display_mode", text="显示通道")
        row = col4.row(align=True)
        row.prop(cfg, "preview_auto", text="自动预览细分")
        if cfg.preview_auto:
            row.operator("slime2d.recalculate_preview", text="", icon='FILE_REFRESH')
        else:
            col4.prop(cfg, "preview_subdiv", text="手动预览细分")
        if cfg.uv_transfer_ng_ref:
            if cfg.uv_transfer_ng_ref.get(preview.GUARD):
                if cfg.display_mode == 'LIVE' or not cfg.preview_auto:
                    col4.label(text=f"模型预览细分上限  {cfg.preview_effective} 级")
            if cfg.preview_note:
                _draw_wrapped_lines(col4, context, cfg.preview_note)
        col4.separator()
        col4.prop(cfg, "fill_mode", text="铺满模式")
        if cfg.fill_mode in ('WALL', 'FULL'):
            col4.prop(cfg, "wall_align", text="围墙切向引导")
            col4.row(align=True).prop(cfg, "l4_flow", expand=True)
            if cfg.l4_flow == 'ELASTIC':
                col4.prop(cfg, "l4_pressure", slider=True)
                col4.prop(cfg, "hairpin_split", text="内部竖纹量", slider=True)
                col4.prop(cfg, "hairpin_outer", slider=True)
            else:
                col4.prop(cfg, "hairpin_split", slider=True)
            if cfg.display_mode == 'LIVE':
                _draw_wrapped_lines(col4, context, "衔接与竖纹量只影响 L4。刷新后切换至 L4 查看")
            elif cfg.hairpin_note:
                _draw_wrapped_lines(col4, context, cfg.hairpin_note)
        col4.prop(cfg, "ridge_density", text="脊线密度 (最高400)")
        col4.prop(cfg, "auto_res", text="自动高清防锯齿")
        if cfg.auto_res:
            col4.prop(cfg, "auto_res_cap", text="自动分辨率上限")
        else:
            col4.prop(cfg, "manual_res", text="手动贴图尺寸")
        width = _image_width(cfg)
        scale = max(1.e-6, cfg.sim_scale)
        pitch = (width - 1) / (scale * max(1, cfg.ridge_density))
        col4.label(text=f"{width} px · 每条纹间距 {pitch:.2f} px")
        if pitch < 3.5 and cfg.fill_mode in {'WALL', 'FULL'}:
            _draw_wrapped_lines(col4, context, f"间距不足 3.5 px，回弯与弹性将停用。提高分辨率或降低密度至 {int((width-1)/(3.5*scale))} 以下。")
        if width >= 2048:
            rgba_mib = width * width * 16 / 1048576
            _draw_wrapped_lines(col4, context, f"单张浮点图约 {rgba_mib:.0f} MiB，计算及打包还需额外内存。首次创建自动后台计算，可取消。")
        if cfg.fill_mode == 'FULL' and cfg.slime_obj_ref and not cfg.slime_obj_ref.data.vertices:
            _draw_wrapped_lines(col4, context, "零圆片全画布下，方向混合的影响力近似开关。可调整影响范围。相位和回弯另有判定。")
        col4.prop(cfg, "gabor_mode", expand=True)
        col4.prop(cfg, "gabor_iters", text="Gabor 最少次数" if cfg.gabor_mode == 'AUTO' else "Gabor 次数")
        col4.label(text=f"本次将迭代 {_passes(cfg)} 次")
        col4.separator()
        col4.prop(cfg, "bump_strength", text="凹凸强度")
        col4.prop(cfg, "bump_distance", text="凹凸深度")
        col4.prop(cfg, "auto_pack", text="自动打包贴图进工程")
        if cfg.auto_pack:
            col4.prop(cfg, "compact_pack")
        box4.separator()
        if l4_img is not None:
            prec_s = "32位浮点" if l4_img.is_float else "旧版8位(刷新可升级)"
            fresh = not l4_img.is_dirty and cfg.l4_pack_status not in {"UNPACKED", "PACK_FAILED"}
            pack_s = "已打包" if fresh and l4_img.packed_file is not None else "未打包"
            box4.label(text=f"L4 · {l4_img.size[0]}² · {prec_s} · {pack_s}", icon='INFO')
            if (l4_img.is_dirty or cfg.l4_pack_status == "UNPACKED") and ownership.is_owned_by(l4_img, cfg.group_uid, "l4_img"):
                pack_row = box4.row()
                pack_row.enabled = not l4_jobs.busy()
                pack_row.operator("slime2d.retry_pack_l4", text="打包当前 L4", icon='PACKAGE')
        if cfg.l4_status_msg:
            l4_box = box4.box()
            if cfg.l4_pack_status == "PACK_FAILED" or "失败" in cfg.l4_status_msg:
                l4_box.alert = True
            _draw_wrapped_lines(l4_box, context, cfg.l4_status_msg)
            row_lb = l4_box.row(align=True)
            if (ownership.is_owned_by(l4_img, cfg.group_uid, "l4_img") and not l4_jobs.busy()
                    and (cfg.l4_pack_status == "PACK_FAILED" or not l4_img.packed_file)):
                row_lb.operator("slime2d.retry_pack_l4", text="重新打包", icon='PACKAGE')
            op_ld = row_lb.operator("slime2d.show_status_detail", text="详情 / 复制摘要", icon='COPYDOWN')
            op_ld.kind = 'L4'
        if cfg.needs_replay:
            _draw_wrapped_lines(box4, context, "重开工程后请先重算模拟。将逐帧播放整个场景，保留当前帧。")
            box4.operator("slime2d.replay_simulation")
        can_refresh = not cfg.is_frozen and not l4_jobs.busy()
        row_l4 = box4.row()
        row_l4.scale_y = 1.25
        row_l4.enabled = can_refresh
        row_l4.operator("slime2d.addon_refresh_l4", icon='FILE_REFRESH').background = False
        row_bg = box4.row()
        row_bg.enabled = can_refresh
        row_bg.operator("slime2d.addon_refresh_l4", text="后台刷新 L4", icon='TIME').background = True
        l4_jobs.draw(box4, _draw_wrapped_lines, context)
        box4.operator("slime2d.export_l4", icon='EXPORT')

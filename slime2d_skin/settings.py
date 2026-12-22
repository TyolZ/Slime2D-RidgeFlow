# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Persistent Blender settings, guarded property callbacks and deferred updates."""

import bpy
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
    is_guide: BoolProperty(name="是 Slime2D 引导线", default=False)
    is_control_proxy: BoolProperty(
        name="是 2D 控点代理线",
        default=False,
        description="仅提供 2D 顶点与曲柄编辑接口，不直接渲染/烘焙（显示与烘焙来自精确 3D→2D 投影）",
    )
    source_3d_name: StringProperty(name="配对 3D 曲线名", default="")
    source_3d_ref: PointerProperty(type=bpy.types.Object)
    pair_id: StringProperty(default="")
    drawing_key: StringProperty(default="")
    is_baffle: BoolProperty(
        name="作为物理隔断板",
        default=False,
        description="开启后该曲线参与 2D 软体物理碰撞，可直接挡扁或切形附近圆片",
        update=_upd_guide_obj,
    )
    influence: FloatProperty(
        name="流向影响力",
        default=0.75, min=0.0, max=1.0, step=5, precision=2,
        description="0=纯圆片外扩，0~1=趋势柔和渐变偏移，1.0=强制贴合画线走向",
        update=_upd_guide_obj,
    )
    falloff: FloatProperty(
        name="影响宽度",
        default=0.08, min=0.015, max=0.50, step=1, precision=3,
        description="引导线在模拟空间中的高斯影响半径（越大过渡范围越宽）",
        update=_upd_guide_obj,
    )
    phase_lock: BoolProperty(
        name="贴线对齐相位",
        default=False,
        description="影响力>=0.5时，尝试让单条连续脊线严丝合缝压在画线上生长",
        update=_upd_guide_obj,
    )


# ---------------------------------------------------------------------------
# Per-Group Simulation Settings PropertyGroup
# ---------------------------------------------------------------------------
class Slime2DSettings(bpy.types.PropertyGroup):
    gid: StringProperty(name="分组 ID", default="G01")
    group_uid: StringProperty(name="内部唯一标识", default="")
    origin_scene_name: StringProperty(name="所属原场景名", default="")
    name: StringProperty(name="分组名称", default="模拟组 G01")
    island_attr_name: StringProperty(name="UV岛蒙版属性名", default="")
    phi_attr_name: StringProperty(name="实时相位属性名", default="")
    uv_transfer_mod_name: StringProperty(name="UV传递修改器名", default="")
    bump_inject_label: StringProperty(name="凹凸注入节点标签", default="")
    mat_status_msg: StringProperty(name="材质接入提示", default="")
    l4_pack_status: StringProperty(name="L4 打包状态", default="")
    needs_replay: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    l4_status_msg: StringProperty(name="L4 状态提示", default="", options={'SKIP_SAVE'})
    sync_error_key: StringProperty(name="同步异常类型", default="")
    sync_error_msg: StringProperty(name="同步异常详情", default="")
    sync_error_count: IntProperty(name="同类异常次数", default=0)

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
        name="休眠/隐藏模拟区",
        default=False,
        description="开启后隐藏该组 2D 模拟区与 3D 球形标记并暂停物理计算，但 3D 模型上的皮纹贴图保持完整渲染",
        update=_upd_frozen,
    )

    # Section 1: Target & UV Island
    bound_target: PointerProperty(type=bpy.types.Object, options={'HIDDEN'})
    render_pads: BoolProperty(name="渲染演示圆片", default=False, update=_upd_frozen,
                              description="在最终渲染中包含辅助圆片。休眠时始终隐藏")
    target_obj: PointerProperty(
        name="目标 3D 模型",
        description="需要生成皮纹的脚部/手部或其他带 UV 的 3D 网格模型",
        type=bpy.types.Object,
        poll=_poll_mesh, update=_keep_bound_target,
    )
    active_uv_name: StringProperty(name="模拟 UV 名", default="")
    island_idx: IntProperty(
        name="UV 岛编号",
        description="按 UV 面积从大到小排序的 UV 岛索引（在编辑模式选面可直接自动识别）",
        default=0, min=0,
    )
    island_count: IntProperty(name="已检测岛数", default=0)
    wall_scale: FloatProperty(
        name="UV 墙外扩缩放",
        description="绕 UV 岛质心缩放碰撞墙（>1.0 允许软体越过原 UV 边缘挤压，边缘纹路更自然）",
        default=1.28, min=0.80, max=2.50, step=2, precision=2,
    )
    wall_inflate: FloatProperty(
        name="UV 墙等距外扩",
        description="沿轮廓外法线等距外扩缓冲宽度（若高模锯齿发生自交将自动切安全距离场外扩）",
        default=0.05, min=-0.10, max=0.50, step=1, precision=3,
    )
    preserve_material: BoolProperty(
        name="保留原材质仅注入凹凸",
        description="勾选时保留目标模型原有材质与贴图，仅在 Principled BSDF 法线口前非破坏性注入皮纹凹凸",
        default=True,
    )
    sim_ox: FloatProperty(name="模拟区 X 偏移", default=-4.2, precision=2)
    sim_oy: FloatProperty(name="模拟区 Y 偏移", default=-1.5, precision=2)
    sim_scale: FloatProperty(name="模拟区 UV 缩放", default=3.0, min=0.5, max=20.0, precision=2)

    # Section 2: Multi-Pad Management
    new_pad_radius: FloatProperty(name="新片基准半径", default=0.28, min=0.08, max=0.90, step=2, precision=2)
    new_pad_aspect: FloatProperty(
        name="椭圆长宽比", default=1.00, min=0.35, max=3.50, step=5, precision=2,
        description="1.0 = 正圆，1.5 ~ 2.5 = 椭圆",
    )
    new_pad_angle: FloatProperty(name="初始角度°", default=0.0, min=-180.0, max=180.0, step=500, precision=1)
    pad_visual: EnumProperty(
        name="圆片视口显示",
        items=[
            ('CLEAN', "极简中心点 (推荐)", "半透明素底 + 细外框 + 醒目涡心点（不影响 3D 皮纹）"),
            ('RINGS', "调试黑白波纹", "显示内部同心环，便于观察内部网格挤压传导"),
        ],
        default='CLEAN',
        update=_upd_pad_visual,
    )
    lock_2d_edit: BoolProperty(
        name="锁定 2D 平面编辑 (Z=0)",
        description="编辑软体片时，G/R/S 快捷键强制锁定在 XY 平面（R 仅绕 Z 轴），并自动拍平 Z=0；不影响其他 3D 模型",
        default=True,
    )
    live_3d_sync: BoolProperty(
        name="3D 球形标记 ↔ 2D 空物体实时同步",
        description="拖动 3D 模型表面的球形标记时实时驱动对应 2D 控制空物体（自动防陷模回写表面）；拖动 2D 空物体时反向同步 3D 标记",
        default=True,
    )

    # Section 3: Guide Curves Defaults
    guide_default_influence: FloatProperty(
        name="默认流向影响力", default=0.75, min=0.0, max=1.0, step=5, precision=2,
        description="新建流向线的默认影响力（0=纯圆片外扩，0~1=柔和趋势渐变，1.0=强贴线走向）",
    )
    guide_default_falloff: FloatProperty(
        name="默认影响宽度", default=0.08, min=0.015, max=0.50, step=1, precision=3,
        description="新建引导线的默认高斯影响半径",
    )

    # Section 4: Physics Feel
    hardness: FloatProperty(
        name="软硬程度", default=0.35, min=0.0, max=1.0, step=2, precision=2,
        description="回弹与维持初始形状程度（0=纯橡皮泥留痕，0.35=Q弹史莱姆，1.0=硬质快速复位）",
        update=_upd_hardness,
    )
    deformability: FloatProperty(
        name="形变程度", default=0.75, min=0.0, max=1.0, step=2, precision=2,
        description="受碰撞时通过局部压扁变形吸收的程度（高=深度贴平压扁，低=整盘刚性让位仅微凹）",
        update=_upd_deform,
    )
    rot_stiffness: FloatProperty(
        name="旋转跟随刚度", default=4.0, min=0.0, max=20.0, step=50, precision=1,
        description="旋转空物体时带动椭圆跟随旋转的刚度（0=自由旋转）",
        update=_upd_rot_k,
    )
    iterations: IntProperty(
        name="物理迭代次数", default=12, min=4, max=36,
        description="拖动交互可用 8~12 流畅实时，精算定型可用 16~24",
        update=_upd_iters,
    )
    disk_gap: FloatProperty(
        name="盘间预留间距", default=0.035, min=0.0, max=0.25, step=1, precision=3,
        description="两个软体片挤压后的完整间距（每片自动预留一半）",
        update=_upd_gap,
    )
    enable_wall: BoolProperty(
        name="启用 UV 外扩围墙碰撞", default=True,
        update=_upd_en_wall,
    )
    enable_baffles: BoolProperty(
        name="启用画笔隔断碰撞", default=True,
        update=_upd_en_baffles,
    )
    baffle_margin: FloatProperty(
        name="隔断预留间距", default=0.035, min=0.005, max=0.20, step=1, precision=3,
        update=_upd_baf_margin,
    )

    # Section 5: Dual-Channel Preview & L4 Output
    display_mode: EnumProperty(
        name="3D 模型显示通道",
        items=[
            ('L4', "L4 高精无接缝皮纹", "使用最近生成的 L4 皮纹高度图。跨 UV 岛接缝时可能断纹"),
            ('LIVE', "实时 GN 预览", "拖动空物体或 3D 球标记时更新 3D 凹凸预览"),
        ],
        default='L4',
        update=_upd_display_mode,
    )
    # Existing files keep their saved inputs. Only new groups opt in by default.
    preview_auto: BoolProperty(
        name="自动预览细分", default=False,
        description="按绑定 UV 岛和最小圆片选择实时采样精度，同一模型共用一次细分",
        update=_upd_preview_subdiv,
    )
    preview_subdiv: IntProperty(
        name="手动预览细分", default=0, min=0, max=preview.MAX_LEVEL,
        description="手动指定预览级别。0 为不加细分，仍受共享模型和面数保护限制",
        update=_upd_preview_subdiv,
    )
    preview_effective: IntProperty(default=0)
    preview_note: StringProperty(default="")
    fill_mode: EnumProperty(
        name="L4 铺满模式",
        items=[
            ('WALL', "铺满外扩围墙内", "沿挤压方向场和引导线在外扩碰撞墙内生成纹路"),
            ('FULL', "全 UV 画布铺满", "平滑外推铺满整个 [0,1]x[0,1] UV 画布"),
            ('DISKS', "仅圆片与夹缝", "仅显示软体片覆盖区域与相邻片间三叉汇合"),
        ],
        default='WALL',
    )
    wall_align: FloatProperty(
        name="围墙切向引导", default=0.15, min=0.0, max=1.0, step=5, precision=2,
        description="外围纹路贴合外扩墙边缘弯曲的强度（0=完全自由流过边缘）",
    )
    ridge_density: FloatProperty(
        name="脊线密度", default=48.0, min=15.0, soft_max=200.0, max=400.0, step=100, precision=1,
        description="每模拟世界单位的脊线圈数（可突破 100 最高达 400，超密时建议提高自动分辨率上限）",
        update=_upd_bump_params,
    )
    auto_res: BoolProperty(
        name="自动高清防锯齿", default=True,
        description="按脊线密度自动匹配贴图分辨率，确保每条脊线 ~7.8 像素无锯齿",
    )
    auto_res_cap: EnumProperty(
        name="自动分辨率上限",
        items=[
            ('1600', "1600 px (快速)", "最高 1600x1600，生成快"),
            ('2048', "2048 px (推荐)", "最高 2048x2048，兼顾速度与细腻度"),
            ('3072', "3072 px (高精)", "最高 3072x3072，适合高密度掌纹/脚纹"),
            ('4096', "4096 px (超精)", "最高 4096x4096，适合极密局部 UV 岛（耗时稍长）"),
        ],
        default='2048',
    )
    manual_res: IntProperty(name="手动贴图尺寸", default=1024, min=256, max=4096, step=64)
    gabor_mode: EnumProperty(
        name="Gabor 迭代策略", default='AUTO',
        items=[('AUTO', "自动", "兼容旧版。按皮纹密度提高迭代次数，并保留你设置的下限"),
               ('MANUAL', "手动", "严格按设定次数执行。低次数更快，可能出现断纹")])
    gabor_iters: IntProperty(name="Gabor 迭代次数", default=22, min=8, max=50)
    l4_flow: EnumProperty(
        name="纹路衔接", default='CLASSIC',
        items=[('CLASSIC', "经典", "沿用 v1.4.3 的效果。修改后刷新 L4"),
               ('ELASTIC', "弹性", "协调弯头和相邻流线的方向、间距与接触变形。修改后刷新 L4")])
    l4_pressure: FloatProperty(
        name="挤压力", default=1.0, min=0.0, max=2.0, precision=2, step=5,
        description="影响范围相交时让两侧纹路退让。0 仍协调纹路衔接，1 为推荐值。修改后刷新 L4")
    hairpin_note: StringProperty(default="", options={'SKIP_SAVE'})
    hairpin_outer: FloatProperty(
        name="外部竖纹量", default=0.0, min=0.0, max=1.0, precision=3, step=1,
        description="从回弯外侧向内增加竖纹。内部竖纹量为 0 时保留弯心圆弧。两者同时增大时优先保留内部设置。调节后刷新 L4",
    )
    hairpin_split: FloatProperty(
        name="发卡弯竖纹量", default=0.0, min=0.0, max=1.0, precision=3, step=1,
        description="0 让弯内脊线逐层回转，向右拖动使中间的竖纹逐渐增多并向弯顶延伸。调节后刷新 L4",
    )
    bump_strength: FloatProperty(
        name="凹凸强度", default=0.90, min=0.0, max=2.0, step=5, precision=2,
        update=_upd_bump_params,
    )
    bump_distance: FloatProperty(
        name="凹凸深度", default=0.020, min=0.001, max=0.15, step=1, precision=3,
        update=_upd_bump_params,
    )
    compact_pack: BoolProperty(
        name="无损压缩内嵌贴图", default=True,
        description="对 1024 及以上的浮点 L4 尝试 EXR ZIP。使用临时文件，仅在更小时替换原生打包")
    auto_pack: BoolProperty(
        name="自动打包贴图进工程", default=True,
        description="刷新 L4 贴图后自动 pack 进 .blend，防止重启 Blender 贴图变黑",
    )

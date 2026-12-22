# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Height map file selector, format handling and overwrite confirmation."""

import os
import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper
from . import l4_synth
from .bindings import _get_l4_img, get_active_group


def _upd_export_format(self, context):
    cur_fp = getattr(self, "filepath", "")
    if cur_fp:
        new_fp = l4_synth.normalize_export_filepath(cur_fp, self.export_format)
        if new_fp and new_fp != cur_fp:
            self.filepath = new_fp
    # Immediately sync Blender's active File Browser filename textbox so overwrite check targets the exact same file!
    sp = getattr(context, "space_data", None) if context is not None else None
    if sp is not None and getattr(sp, "type", None) == 'FILE_BROWSER':
        params = getattr(sp, "params", None)
        if params is not None and getattr(params, "filename", ""):
            new_fn = os.path.basename(l4_synth.normalize_export_filepath(params.filename, self.export_format))
            if new_fn and new_fn != params.filename:
                params.filename = new_fn


class SLIME2D_OT_export_l4(bpy.types.Operator, ExportHelper):
    bl_idname = "slime2d.export_l4"
    allow_overwrite: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    bl_label = "导出当前组 L4 高度图 (PNG/EXR)"
    bl_description = "以 Non-Color 导出当前组 L4 高度图副本（支持 PNG 8/16位、EXR 32位浮点；使用临时图像与独立渲染设置）"
    filename_ext = ".png"
    check_extension = True
    filter_glob: StringProperty(default="*.png;*.exr", options={'HIDDEN'})

    export_format: EnumProperty(
        name="导出格式与位深",
        items=[
            ('PNG_16', "PNG 16位灰度 (推荐)", "16位无损 Non-Color 灰度 PNG，适合绝大多数贴图/雕刻/游戏引擎流程"),
            ('EXR_32', "OpenEXR 32位浮点", "32位 IEEE 浮点 Non-Color OpenEXR (ZIP 压缩)，保留完整高度精度"),
            ('PNG_8', "PNG 8位灰度 (轻量)", "8位 Non-Color 灰度 PNG，文件体积小"),
        ],
        default='PNG_16',
        update=_upd_export_format,
    )

    def _effective_format(self):
        fmt = self.export_format
        if not self.properties.is_property_set("export_format") and self.filepath.lower().endswith(".exr"):
            fmt = 'EXR_32'
        return fmt

    def _resolved_final_path(self, fmt=None):
        eff_fmt = fmt or self._effective_format()
        raw_abs = bpy.path.abspath(self.filepath) if self.filepath else ""
        return l4_synth.normalize_export_filepath(raw_abs, eff_fmt)

    def check(self, context):
        """
        Keep `filename_ext`, `self.filepath`, and Blender's File Browser filename textbox aligned
        to the single canonical export path so overwrite warnings always target the true output file!
        """
        fmt = self.export_format
        want_ext = ".exr" if fmt == 'EXR_32' else ".png"
        changed = False
        if self.filename_ext != want_ext:
            self.filename_ext = want_ext
            changed = True
        if self.filepath:
            new_fp = l4_synth.normalize_export_filepath(self.filepath, fmt)
            if new_fp and new_fp != self.filepath:
                self.filepath = new_fp
                changed = True
        sp = getattr(context, "space_data", None) if context is not None else None
        if sp is not None and getattr(sp, "type", None) == 'FILE_BROWSER':
            params = getattr(sp, "params", None)
            if params is not None and getattr(params, "filename", ""):
                new_fn = os.path.basename(l4_synth.normalize_export_filepath(params.filename, fmt))
                if new_fn and new_fn != params.filename:
                    params.filename = new_fn
                    changed = True
        return changed

    def invoke(self, context, event):
        self._invoked_gui = True
        cfg = get_active_group(context.scene)
        img = _get_l4_img(cfg) if cfg else None
        fmt = self._effective_format()
        ext = ".exr" if fmt == 'EXR_32' else ".png"
        self.filename_ext = ext
        if self.filepath:
            self.filepath = l4_synth.normalize_export_filepath(self.filepath, fmt)
        elif img is not None:
            self.filepath = f"{img.name}{ext}"
        return super().invoke(context, event)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "export_format", text="格式与精度")
        cfg = get_active_group(context.scene, auto_create=False, allow_mutate=False)
        img = _get_l4_img(cfg) if cfg else None
        final_path = self._resolved_final_path(self.export_format)
        if final_path:
            layout.label(text=f"输出文件: {os.path.basename(final_path)}", icon='FILE_IMAGE')
            if os.path.exists(final_path):
                wbox = layout.box()
                wbox.alert = True
                wbox.label(text="警告：同名文件已存在！", icon='ERROR')
                wbox.label(text="确认导出将会覆盖现有文件")
        if img is not None:
            if img.is_float:
                layout.label(text=f"源图精度: 32位浮点 ({img.size[0]}x{img.size[1]} Non-Color)", icon='CHECKMARK')
            else:
                box = layout.box()
                box.label(text="注意：当前为旧版 8 位缓存图像", icon='ERROR')
                box.label(text="需先刷新 L4 才能获得真实 16/32 位精度")

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        img = _get_l4_img(cfg)
        if img is None:
            self.report({'ERROR'}, "当前分组尚未生成 L4 贴图，请先点击“刷新 L4 高精无接缝皮纹”。")
            return {'CANCELLED'}

        fmt = self._effective_format()
        want_ext = ".exr" if fmt == 'EXR_32' else ".png"
        self.filename_ext = want_ext
        raw_abs = bpy.path.abspath(self.filepath) if self.filepath else ""
        final_path = l4_synth.normalize_export_filepath(raw_abs, fmt)

        # Hard overwrite safety guard in GUI mode: EVERY time the displayed/submitted filename differs
        # from the canonical target path (whether on the 1st or N-th attempt!) AND that canonical target
        # already exists on disk -> unconditionally bounce back to the File Browser so the user ONLY
        # overwrites when the UI filename and actual output target match.
        if getattr(self, "_invoked_gui", False) and final_path:
            raw_norm = os.path.normcase(os.path.normpath(raw_abs)) if raw_abs else ""
            fin_norm = os.path.normcase(os.path.normpath(final_path))
            ui_mismatch = (raw_norm != fin_norm)
            sp = getattr(context, "space_data", None) if context is not None else None
            params = getattr(sp, "params", None) if (sp is not None and getattr(sp, "type", None) == 'FILE_BROWSER') else None
            if params is not None and getattr(params, "filename", ""):
                if os.path.normcase(params.filename) != os.path.normcase(os.path.basename(final_path)):
                    ui_mismatch = True
            if ui_mismatch and os.path.exists(final_path):
                self.filepath = final_path
                if params is not None:
                    params.filename = os.path.basename(final_path)
                self.report(
                    {'WARNING'},
                    f"目标文件名已按所选格式规范为 '{os.path.basename(final_path)}'，且该文件已存在；"
                    f"原文件未被修改，请确认界面显示目标一致后再点击覆盖或更改文件名。",
                )
                context.window_manager.fileselect_add(self)
                return {'RUNNING_MODAL'}

        self.filepath = final_path
        res = l4_synth.export_heightmap_copy(
            img, final_path, export_format=fmt, scene=context.scene,
            already_normalized=True,
            allow_overwrite=self.allow_overwrite or (getattr(self, "_invoked_gui", False) and self.check_existing),
        )
        if not res["ok"]:
            cfg.l4_status_msg = f"导出失败：{res['error']}（工程内图像引用与打包状态未受影响）"
            self.report({'ERROR'}, f"[{cfg.gid}] 导出失败：{res['error']}")
            return {'CANCELLED'}

        if res["precision_warning"]:
            cfg.l4_status_msg = res["precision_warning"]
            self.report({'WARNING'}, f"[{cfg.gid}] 已导出副本。{res['precision_warning']}")
        else:
            if cfg.l4_pack_status != "PACK_FAILED":
                cfg.l4_status_msg = ""
            self.report(
                {'INFO'},
                f"[{cfg.gid}] 已导出 {res['format']} ({res['bit_depth']}位 Non-Color) 副本。",
            )
        return {'FINISHED'}

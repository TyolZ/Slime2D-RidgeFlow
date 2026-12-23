# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Height map file selector, format handling and overwrite confirmation."""

import os
import bpy
from .i18n import CTX, iface, report_detail, rpt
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
    bl_label = "Export L4 Map (PNG/EXR)"
    bl_translation_context = CTX
    bl_description = "Export a Non-Color copy of this group's height map as 8- or 16-bit PNG or 32-bit float EXR, using a temporary image and separate render settings"
    filename_ext = ".png"
    check_extension = True
    filter_glob: StringProperty(default="*.png;*.exr", options={'HIDDEN'})

    export_format: EnumProperty(
        name="Export Format and Bit Depth", translation_context=CTX,
        items=[
            ('PNG_16', "PNG 16-bit Grayscale (Recommended)", "Lossless 16-bit Non-Color grayscale PNG for texturing, sculpting and game engines"),
            ('EXR_32', "OpenEXR 32-bit Float", "ZIP-compressed 32-bit float Non-Color OpenEXR for full height precision"),
            ('PNG_8', "PNG 8-bit Grayscale (Small)", "Compact 8-bit Non-Color grayscale PNG for previews"),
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
        layout.prop(self, "export_format", text=iface("Format and Bit Depth"), translate=False)
        cfg = get_active_group(context.scene, auto_create=False, allow_mutate=False)
        img = _get_l4_img(cfg) if cfg else None
        final_path = self._resolved_final_path(self.export_format)
        if final_path:
            layout.label(text=iface("Output: {}", os.path.basename(final_path)), icon='FILE_IMAGE', translate=False)
            if os.path.exists(final_path):
                wbox = layout.box()
                wbox.alert = True
                wbox.label(text=iface("A file with this name already exists."), icon='ERROR', translate=False)
                wbox.label(text=iface("Confirming will overwrite the file."), translate=False)
        if img is not None:
            if img.is_float:
                layout.label(text=iface("Source: 32-bit float ({}×{} Non-Color)", img.size[0], img.size[1]), icon='CHECKMARK', translate=False)
            else:
                box = layout.box()
                box.label(text=iface("This is a legacy 8-bit image."), icon='ERROR', translate=False)
                box.label(text=iface("Refresh L4 first for true 16- or 32-bit precision."), translate=False)

    def execute(self, context):
        cfg = get_active_group(context.scene)
        if cfg is None:
            return {'CANCELLED'}
        img = _get_l4_img(cfg)
        if img is None:
            self.report({'ERROR'}, rpt("No L4 map in this group. Click Refresh L4 Height Map first."))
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
                    rpt("The selected format changes the name to '{}', which already exists. The file is unchanged. Check the displayed name before overwriting or choose another name.", os.path.basename(final_path)),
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
            self.report({'ERROR'}, rpt("[{}] Export failed. {}", cfg.gid, report_detail(res['error'])))
            return {'CANCELLED'}

        if res["precision_warning"]:
            cfg.l4_status_msg = res["precision_warning"]
            self.report({'WARNING'}, rpt("[{}] Copy exported. {}", cfg.gid, report_detail(res['precision_warning'])))
        else:
            if cfg.l4_pack_status != "PACK_FAILED":
                cfg.l4_status_msg = ""
            self.report(
                {'INFO'},
                rpt("[{}] Exported {} ({}-bit Non-Color).", cfg.gid, 'OpenEXR' if fmt == 'EXR_32' else 'PNG', res['bit_depth']),
            )
        return {'FINISHED'}

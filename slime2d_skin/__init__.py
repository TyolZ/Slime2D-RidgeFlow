# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Slime2D RidgeFlow. Blender registration and public entry points."""

import bpy
from bpy.props import CollectionProperty, IntProperty, PointerProperty
from . import (
    about, pad_ops, uv_wall, l4_synth, guide_ops, surface_map, ownership, l4_jobs, preview,
    live_sync, diagnostics,
)
from .bindings import _get_slime_obj, _sync_baffle_to_solver, get_active_group, group_names
from .settings import Slime2DGuideProps, Slime2DSettings, _upd_active_idx, _writes_paused
from .group_ops import (
    SLIME2D_OT_add_group, SLIME2D_OT_create_simulator, SLIME2D_OT_recalculate_preview,
    SLIME2D_OT_remove_group, SLIME2D_OT_update_uv_wall,
)
from .editing import (
    SLIME2D_OT_add_pad, SLIME2D_OT_add_pad_at_3d_cursor, SLIME2D_OT_clear_3d_guides,
    SLIME2D_OT_clear_guides, SLIME2D_OT_draw_3d_guide, SLIME2D_OT_draw_guide,
    SLIME2D_OT_edit_rotate_2d, SLIME2D_OT_edit_scale_2d, SLIME2D_OT_edit_translate_2d,
    SLIME2D_OT_finish_guide_draw, SLIME2D_OT_guide_to_pad, SLIME2D_OT_remove_pad,
    SLIME2D_OT_sync_3d_guides, SLIME2D_OT_sync_empties, SLIME2D_OT_sync_pads_to_empties,
    SLIME2D_OT_toggle_2d_edit, SLIME2D_OT_toggle_3d_markers,
)
from .live_sync import (
    _CURVE_FP_CACHE, _reset_sync_snap, _run_live_3d_2d_sync, _run_live_curve_sync,
    _slime2d_flatten_z_handler, _slime2d_frame_pre_sync, _slime2d_live_sync_handler,
    _slime2d_live_sync_timer, _slime2d_load_post_handler, _slime2d_mapper_dirty_handler,
    _slime2d_undo_redo_handler,
)
from .texture_ops import (
    SLIME2D_OT_cancel_l4, SLIME2D_OT_clear_group_errors, SLIME2D_OT_refresh_l4,
    SLIME2D_OT_replay_simulation, SLIME2D_OT_retry_pack_l4,
)
from .export_ops import SLIME2D_OT_export_l4
from .ui import SLIME2D_OT_show_status_detail, SLIME2D_PT_main, SLIME2D_UL_groups


_CLASSES = (
    Slime2DGuideProps,
    Slime2DSettings,
    SLIME2D_UL_groups,
    SLIME2D_OT_add_group,
    SLIME2D_OT_remove_group,
    SLIME2D_OT_create_simulator,
    SLIME2D_OT_update_uv_wall,
    SLIME2D_OT_recalculate_preview,
    SLIME2D_OT_add_pad,
    SLIME2D_OT_remove_pad,
    SLIME2D_OT_toggle_3d_markers,
    SLIME2D_OT_add_pad_at_3d_cursor,
    SLIME2D_OT_sync_empties,
    SLIME2D_OT_sync_pads_to_empties,
    SLIME2D_OT_draw_3d_guide,
    SLIME2D_OT_sync_3d_guides,
    SLIME2D_OT_clear_3d_guides,
    SLIME2D_OT_draw_guide,
    SLIME2D_OT_finish_guide_draw,
    SLIME2D_OT_guide_to_pad,
    SLIME2D_OT_clear_guides,
    SLIME2D_OT_edit_translate_2d,
    SLIME2D_OT_edit_rotate_2d,
    SLIME2D_OT_edit_scale_2d,
    SLIME2D_OT_toggle_2d_edit,
    SLIME2D_OT_show_status_detail,
    SLIME2D_OT_retry_pack_l4,
    SLIME2D_OT_clear_group_errors,
    SLIME2D_OT_replay_simulation,
    SLIME2D_OT_refresh_l4,
    SLIME2D_OT_cancel_l4,
    SLIME2D_OT_export_l4,
    SLIME2D_PT_main,
    about.SLIME2D_PT_about,
)


_cleanup = []


def _install_handler(handlers, callback):
    if callback not in handlers:
        handlers.append(callback)
        _cleanup.append((handlers.remove, (callback,)))


def _bind_property(owner, name, prop):
    if hasattr(owner, name):
        raise RuntimeError(f"Property already registered: {name}")
    setattr(owner, name, prop)
    _cleanup.append((delattr, (owner, name)))


def _install_keymaps():
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon if wm else None
    if kc:
        km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
        for key, op_id in (
            ('G', "slime2d.edit_translate_2d"),
            ('R', "slime2d.edit_rotate_2d"),
            ('S', "slime2d.edit_scale_2d"),
        ):
            item = km.keymap_items.new(op_id, key, 'PRESS')
            _cleanup.append((km.keymap_items.remove, (item,)))


def _unwind():
    # A missing Blender handle must not strand other handlers or properties.
    while _cleanup:
        undo, args = _cleanup.pop()
        try:
            undo(*args)
        except Exception as exc:
            diagnostics.report("unregister." + getattr(undo, "__name__", "step"), exc)
    live_sync.clear_state()
    diagnostics.clear()


def register():
    if _cleanup:
        return
    try:
        _cleanup.append((l4_jobs.unregister, ()))
        l4_jobs.register()
        for cls in _CLASSES:
            bpy.utils.register_class(cls)
            _cleanup.append((bpy.utils.unregister_class, (cls,)))
        _bind_property(bpy.types.Object, "slime2d_guide", PointerProperty(type=Slime2DGuideProps))
        _bind_property(bpy.types.Scene, "slime2d_groups", CollectionProperty(type=Slime2DSettings))
        _bind_property(bpy.types.Scene, "slime2d_active_idx",
                       IntProperty(name="激活分组", default=0, update=_upd_active_idx))
        h = bpy.app.handlers
        for handlers, callback in (
            (h.depsgraph_update_post, _slime2d_mapper_dirty_handler),
            (h.depsgraph_update_post, _slime2d_flatten_z_handler),
            (h.depsgraph_update_post, _slime2d_live_sync_handler),
            (h.frame_change_pre, _slime2d_frame_pre_sync),
            (h.undo_post, _slime2d_undo_redo_handler),
            (h.redo_post, _slime2d_undo_redo_handler),
            (h.load_post, _slime2d_load_post_handler),
        ):
            _install_handler(handlers, callback)
        if not bpy.app.timers.is_registered(_slime2d_live_sync_timer):
            bpy.app.timers.register(_slime2d_live_sync_timer, first_interval=0.05, persistent=True)
            _cleanup.append((bpy.app.timers.unregister, (_slime2d_live_sync_timer,)))
        _install_keymaps()
    except Exception:
        _unwind()
        raise


def unregister():
    _unwind()

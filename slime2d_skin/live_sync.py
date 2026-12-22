# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Per-group guide and marker synchronization, handlers and viewport timers."""

from contextlib import contextmanager

import bpy
import bmesh
from bpy.app.handlers import persistent
from mathutils import Vector
from . import diagnostics, pad_ops, guide_ops, surface_map, ownership
from .bindings import (
    _detach_pending_full_copy_scenes, _ensure_group_ready,
    _get_ctrl_col, _get_guide3d_col, _get_guide_col, _get_island_attr, _get_mark_col,
    _get_sim_col, _get_slime_obj, _is_unsplit_full_copy, _sync_baffle_to_solver, group_names,
)
from .settings import _deferred_updates, _flush_updates, _set_render_visibility, _writes_paused


_CURVE_FP_CACHE = {}
_SYNC_ERROR_DEDUP = {}


def _record_group_sync_error(cfg, reason_key, detail_msg, recovery_hint=""):
    """
    Record a sync/projection failure on `cfg` with per-(group, reason) deduplication so
    background timers never spam console/popups while keeping details inspectable in UI.
    """
    if cfg is None:
        return
    gkey = cfg.group_uid or cfg.gid
    rkey = str(reason_key or "UNKNOWN")
    full_msg = f"{detail_msg} {recovery_hint}".strip()
    prev_reason = _SYNC_ERROR_DEDUP.get(gkey)
    if prev_reason != rkey:
        _SYNC_ERROR_DEDUP[gkey] = rkey
        cfg.sync_error_key = rkey
        cfg.sync_error_msg = full_msg
        cfg.sync_error_count = 1
        diagnostics.report("projection." + rkey, cfg=cfg)
    else:
        cfg.sync_error_count = min(999999, int(cfg.sync_error_count) + 1)
        if cfg.sync_error_msg != full_msg:
            cfg.sync_error_msg = full_msg


def _clear_group_sync_error(cfg):
    if cfg is None:
        return
    gkey = cfg.group_uid or cfg.gid
    _SYNC_ERROR_DEDUP.pop(gkey, None)
    if cfg.sync_error_key or cfg.sync_error_msg or cfg.sync_error_count:
        cfg.sync_error_key = ""
        cfg.sync_error_msg = ""
        cfg.sync_error_count = 0

_SYNC_3D_BUSY = False
_LAST_SYNC_SNAP = {}
_PENDING_SURFACE_SNAP = {}


@contextmanager
def _group_guard(cfg, stage):
    """Keep a failing RNA group from stopping other groups in this callback."""
    try:
        yield
    except Exception as exc:
        diagnostics.report(stage, exc, cfg)
        try:
            _record_group_sync_error(cfg, "SYNC_FAILED", "本组同步异常，已跳过本次操作。",
                                     "请检查目标、UV 和控制器，修复后重试。")
        except (AttributeError, ReferenceError, RuntimeError, TypeError) as status_error:
            diagnostics.report("sync.status", status_error)


def _is_transform_modal_active():
    """Return True while the user is actively dragging with G/R/S or Move Gizmo."""
    try:
        wm = bpy.context.window_manager
        if wm is None:
            return False
        for win in wm.windows:
            for op in getattr(win, "modal_operators", ()):
                bid = getattr(op, "bl_idname", "")
                if ("TRANSFORM" in bid or "TRANSLATE" in bid
                        or "ROTATE" in bid or "RESIZE" in bid):
                    return True
    except (AttributeError, RuntimeError, ReferenceError) as exc:
        diagnostics.report("viewport.modal", exc)
        return True  # Defer surface writeback if the window was just closed.
    return False


def _tag_view3d_redraw():
    try:
        wm = bpy.context.window_manager
        if wm is None:
            return
        for win in wm.windows:
            scr = win.screen
            if scr is None:
                continue
            for area in scr.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
    except (AttributeError, RuntimeError, ReferenceError) as exc:
        diagnostics.report("viewport.redraw", exc)


def _reset_sync_snap(scene=None):
    _LAST_SYNC_SNAP.clear()
    _PENDING_SURFACE_SNAP.clear()
    sc = scene or getattr(bpy.context, "scene", None)
    if sc is None or not hasattr(sc, "slime2d_groups"):
        return
    for cfg in sc.slime2d_groups:
        with _group_guard(cfg, "sync.reset"):
            if cfg.is_frozen or not cfg.live_3d_sync:
                continue
            if not cfg.group_uid or _is_unsplit_full_copy(sc, cfg):
                continue
            guid = cfg.group_uid
            ctrl_col = _get_ctrl_col(cfg)
            mark_col = _get_mark_col(cfg)
            if ctrl_col is None or mark_col is None:
                continue
            empties = ownership.list_owned_objects(ctrl_col, guid, role="ctrl_empty")
            marks = ownership.list_owned_objects(mark_col, guid, role="mark_3d") if guid else sorted(list(mark_col.objects), key=lambda o: o.name)
            snap_gid = guid or cfg.gid
            for i in range(min(len(empties), len(marks))):
                emp2d = empties[i]
                mk3d = marks[i]
                p3_raw = mk3d.location.copy()
                p2 = Vector((emp2d.location.x, emp2d.location.y, 0.0))
                _LAST_SYNC_SNAP[(snap_gid, i)] = (p3_raw, p2)


def _run_live_3d_2d_sync(scene, from_timer=False, *, blocked=()):
    """
    Project moved markers with a cached BVH, preferring the selected control.
    Delay surface writeback while the user is transforming a marker.
    """
    global _SYNC_3D_BUSY
    if _SYNC_3D_BUSY or scene is None or not hasattr(scene, "slime2d_groups"):
        return False
    if len(scene.slime2d_groups) == 0:
        return False

    is_playing = bool(getattr(bpy.context.screen, "is_animation_playing", False))
    paused_at_start = (not is_playing) and (scene.frame_current <= 1)
    modal_busy = _is_transform_modal_active()
    did_change = False

    _SYNC_3D_BUSY = True
    try:
        for cfg in scene.slime2d_groups:
            with _group_guard(cfg, "sync.markers"):
                if blocked and cfg.as_pointer() in blocked:
                    continue
                if cfg.is_frozen or not cfg.live_3d_sync or (cfg.group_uid and not cfg.slime_obj_ref):
                    continue

                # Keep datablock rewiring out of depsgraph_update_post and frame_change_pre.
                # Only detach/claim from safe main-thread timer, operators, or property update callbacks.
                if from_timer:
                    if cfg.group_uid and not cfg.ctrl_col_ref:
                        continue
                    _ensure_group_ready(scene, cfg, already_detached=True)
                elif not cfg.group_uid or _is_unsplit_full_copy(scene, cfg):
                    continue

                guid = cfg.group_uid
                isl_attr = _get_island_attr(cfg)
                ctrl_col = _get_ctrl_col(cfg)
                mark_col = _get_mark_col(cfg)
                if ctrl_col is None or mark_col is None:
                    continue

                empties = ownership.list_owned_objects(ctrl_col, guid, role="ctrl_empty")
                marks = ownership.list_owned_objects(mark_col, guid, role="mark_3d") if guid else sorted(list(mark_col.objects), key=lambda o: o.name)
                n = len(empties)
                if (not n or len(marks) != n or len(ctrl_col.objects) != n or len(mark_col.objects) != n
                        or any(ownership.pad_slot(e) != i or ownership.pad_slot(m) != i
                               or m.get(ownership.PAD_CONTROL) != ownership.pad_key(e)
                               or not ownership.is_registered(ctrl_col, e) or not ownership.is_registered(mark_col, m)
                               for i, (e, m) in enumerate(zip(empties, marks)))):
                    continue

                # Check target/UV health BEFORE projecting so missing target or missing UV is visibly reported & deduplicated!
                reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
                if reason is not None:
                    _record_group_sync_error(cfg, reason, detail, rec)
                    continue

                slime_ob = _get_slime_obj(cfg)
                snap_gid = guid or cfg.gid
                mapper = None
                group_had_error = False
                for i in range(n):
                    emp2d = empties[i]
                    mk3d = marks[i]
                    p3_raw = mk3d.location.copy()
                    p2 = Vector((emp2d.location.x, emp2d.location.y, 0.0))

                    key = (snap_gid, i)
                    snap = _LAST_SYNC_SNAP.get(key)
                    if snap is None:
                        _LAST_SYNC_SNAP[key] = (p3_raw, p2)
                        continue

                    old_p3_raw, old_p2 = snap
                    d3 = (p3_raw - old_p3_raw).length
                    d2 = (p2 - old_p2).length

                    try:
                        mk_sel = mk3d.select_get()
                        em_sel = emp2d.select_get()
                    except (ReferenceError, RuntimeError) as exc:
                        diagnostics.report("sync.selection", exc, cfg)
                        continue

                    do_3d_to_2d = False
                    do_2d_to_3d = False
                    if mk_sel and not em_sel:
                        if d3 > 1e-5:
                            do_3d_to_2d = True
                    elif em_sel and not mk_sel:
                        if d2 > 1e-5:
                            do_2d_to_3d = True
                    else:
                        if d3 > 1e-4 and d3 >= d2:
                            do_3d_to_2d = True
                        elif d2 > 1e-4:
                            do_2d_to_3d = True

                    if do_3d_to_2d:
                        if mapper is None:
                            mapper = surface_map.get_cached_mapper(
                                cfg.target_obj, uv_name=(cfg.active_uv_name or None),
                                island_attr_name=isl_attr, group_uid=guid,
                            )
                        if mapper is None:
                            r2, d2_msg, rec2 = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
                            _record_group_sync_error(cfg, r2 or "MAPPER_BUILD_ERROR", d2_msg or "无法重建 3D↔2D 映射。", rec2)
                            group_had_error = True
                            # Do NOT advance _LAST_SYNC_SNAP so recovery retries automatically once fixed!
                            continue
                        res = mapper.world_3d_to_sim_2d(p3_raw, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale)
                        if res is None:
                            _record_group_sync_error(
                                cfg, "PROJECTION_FAILED",
                                f"3D 标记 '{mk3d.name}' 无法投影到目标表面。",
                                "请确认目标网格表面与 UV 岛有效。"
                            )
                            group_had_error = True
                            continue
                        sx, sy, loc3, nrm3, in_island = res
                        if not in_island:
                            mk3d.location = old_p3_raw
                            _PENDING_SURFACE_SNAP.pop(key, None)
                            _record_group_sync_error(cfg, "OUTSIDE_ISLAND", "标记已退回上一个位置。", "请在绑定岛内移动。")
                            group_had_error = True
                            continue
                        emp2d.location.x = sx
                        emp2d.location.y = sy
                        emp2d.location.z = 0.0
                        emp2d.update_tag()
                        p2 = Vector((sx, sy, 0.0))
                        did_change = True
                        if (p3_raw - loc3).length > 2e-3:
                            _PENDING_SURFACE_SNAP[key] = loc3.copy()
                        else:
                            _PENDING_SURFACE_SNAP.pop(key, None)
                        if paused_at_start and slime_ob is not None and slime_ob.mode == 'OBJECT':
                            pad_ops.validate_controls(slime_ob, ctrl_col, guid)
                            pad_ops.move_single_pad_base_to(slime_ob, i, sx, sy)
                        _LAST_SYNC_SNAP[key] = (p3_raw, p2)
                    elif do_2d_to_3d:
                        _PENDING_SURFACE_SNAP.pop(key, None)
                        if mapper is None:
                            mapper = surface_map.get_cached_mapper(
                                cfg.target_obj, uv_name=(cfg.active_uv_name or None),
                                island_attr_name=isl_attr, group_uid=guid,
                            )
                        if mapper is None:
                            r2, d2_msg, rec2 = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
                            _record_group_sync_error(cfg, r2 or "MAPPER_BUILD_ERROR", d2_msg or "无法重建 3D↔2D 映射。", rec2)
                            group_had_error = True
                            continue
                        res = mapper.sim_2d_to_world_3d(p2.x, p2.y, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale)
                        if res is None:
                            _record_group_sync_error(
                                cfg, "PROJECTION_FAILED",
                                f"2D 控制点 '{emp2d.name}' 无法反映射到 3D 表面。",
                                "请确认目标 UV 岛包含有效三角面。"
                            )
                            group_had_error = True
                            continue
                        pt3, nrm3, _ = res
                        mk3d.location = pt3
                        surface_map._orient_circle_empty_to_normal(mk3d, nrm3)
                        mk3d.update_tag()
                        p3_raw = pt3.copy()
                        did_change = True
                        if paused_at_start and slime_ob is not None and slime_ob.mode == 'OBJECT':
                            pad_ops.validate_controls(slime_ob, ctrl_col, guid)
                            pad_ops.move_single_pad_base_to(slime_ob, i, p2.x, p2.y)
                        _LAST_SYNC_SNAP[key] = (p3_raw, p2)
                    elif from_timer and not modal_busy and key in _PENDING_SURFACE_SNAP:
                        loc3 = _PENDING_SURFACE_SNAP.pop(key)
                        if (mk3d.location - loc3).length > 2e-3:
                            mk3d.location = loc3
                            mk3d.update_tag()
                            _LAST_SYNC_SNAP[key] = (loc3.copy(), p2)
                            did_change = True

                if not group_had_error and cfg.sync_error_key:
                    _clear_group_sync_error(cfg)
    finally:
        _SYNC_3D_BUSY = False

    if did_change and from_timer:
        _tag_view3d_redraw()
    return did_change


@persistent
def _slime2d_mapper_dirty_handler(scene, depsgraph=None):
    """Lazily mark affected projection mappers dirty on geometry/UV/modifier/shapekey edits."""
    if _writes_paused() or _SYNC_3D_BUSY or _FLATTEN_GUARD_BUSY:
        return
    if depsgraph is not None:
        surface_map.mark_mapper_dirty_from_depsgraph(depsgraph)


@persistent
def _slime2d_live_sync_handler(scene, depsgraph=None):
    if not _writes_paused():
        _run_live_3d_2d_sync(scene, from_timer=False)


@persistent
def _slime2d_frame_pre_sync(scene, depsgraph=None):
    if not _writes_paused():
        _run_live_3d_2d_sync(scene, from_timer=False)


@persistent
def _slime2d_undo_redo_handler(dummy=None):
    """Invalidate projection caches cleanly after Undo / Redo."""
    _deferred_updates.clear()
    surface_map.invalidate_mapper_cache()
    _CURVE_FP_CACHE.clear()
    _SYNC_ERROR_DEDUP.clear()
    diagnostics.clear()
    _reset_sync_snap()


@persistent
def _slime2d_load_post_handler(dummy=None):
    """Idempotently claim legacy v1.3.6 groups and clear stale caches when loading a .blend file."""
    _deferred_updates.clear()
    surface_map.invalidate_mapper_cache()
    _CURVE_FP_CACHE.clear()
    _SYNC_ERROR_DEDUP.clear()
    diagnostics.clear()
    for sc in bpy.data.scenes:
        for cfg in getattr(sc, "slime2d_groups", ()):
            with _group_guard(cfg, "load.group"):
                _ensure_group_ready(sc, cfg)
                ob = _get_slime_obj(cfg)
                if ob:
                    surface_map.remember_legacy_strokes(cfg)
                    try:
                        pad_ops.prepare_pads(cfg, group_names(cfg.gid), migrate=True)
                    except (ValueError, RuntimeError) as exc:
                        diagnostics.report("load.pads", exc, cfg)
                        cfg.mat_status_msg = "圆片只读。请检查控制器和圆片配对。"
                    _set_render_visibility(cfg)
                    cfg.needs_replay = bool(len(ob.data.vertices) and cfg.l4_img_ref and sc.frame_current != 0)
                cfg.l4_status_msg = ""
    _reset_sync_snap()


def _run_live_curve_sync(sc, *, already_detached=False, blocked=()):
    """
    Live 1:1 Bézier control-point & handle sync for the currently active guide curve (3D or 2D proxy).
    Write to the paired curve and cache its fingerprint after successful projection.
    """
    act = getattr(bpy.context, "active_object", None)
    if act is None or act.type != 'CURVE' or act.data is None:
        return False
    gp = getattr(act, "slime2d_guide", None)
    if gp is None or not gp.is_guide:
        return False

    for cfg in sc.slime2d_groups:
        with _group_guard(cfg, "sync.curves"):
            if blocked and cfg.as_pointer() in blocked:
                continue
            if cfg.is_frozen or (cfg.group_uid and not ownership.is_owned_by(act, cfg.group_uid)):
                continue
            _ensure_group_ready(sc, cfg, already_detached=already_detached)
            gn = group_names(cfg.gid)
            guid = cfg.group_uid
            isl_attr = _get_island_attr(cfg)
            col_3d = _get_guide3d_col(cfg)
            col_2d = _get_guide_col(cfg)
            sim_col = _get_sim_col(cfg)
            if sim_col is None:
                continue

            trio = guide_ops.resolve_trio(act, col_3d, col_2d, guid)
            if not trio or act == trio[2]:
                continue
            is_3d = act == trio[0]

            fp = surface_map.curve_geometry_fingerprint(act)
            if fp is None:
                return False
            prev = _CURVE_FP_CACHE.get(act.name)
            if prev is None:
                _CURVE_FP_CACHE[act.name] = fp
                return False
            if fp == prev:
                return False

            reason, detail, rec = surface_map.diagnose_mapper_issue(cfg.target_obj, cfg.active_uv_name or None)
            if reason is not None:
                _record_group_sync_error(cfg, reason, detail, rec)
                return False

            mapper = surface_map.get_cached_mapper(
                cfg.target_obj, uv_name=(cfg.active_uv_name or None),
                island_attr_name=isl_attr, group_uid=guid,
            )
            if mapper is None:
                _record_group_sync_error(cfg, "MAPPER_BUILD_ERROR", "无法为引导线建立 3D↔2D 映射。", "请检查目标网格与 UV 后重试。")
                return False

            if is_3d:
                surface_map.sync_single_3d_to_2d(
                    sim_col, cfg.target_obj, act, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                    uv_name=(cfg.active_uv_name or None),
                    guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                    ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                    mapper=mapper, island_attr_name=isl_attr, group_uid=guid,
                    existing_col_3d=col_3d, existing_guide_col=col_2d,
                )
                ctrl_ob = trio[1]
                if ctrl_ob is not None:
                    _CURVE_FP_CACHE[ctrl_ob.name] = surface_map.curve_geometry_fingerprint(ctrl_ob)
            else:
                surface_map.sync_single_2d_ctrl_to_3d(
                    sim_col, cfg.target_obj, act, cfg.sim_ox, cfg.sim_oy, cfg.sim_scale,
                    uv_name=(cfg.active_uv_name or None),
                    guide3d_col_name=gn["guide3d_col"], guide_col_name=gn["guide_col"],
                    ctrl_2d_prefix=gn["ctrl2d_prefix"], synced_2d_prefix=gn["synced2d_prefix"],
                    mapper=mapper, island_attr_name=isl_attr, group_uid=guid,
                    existing_col_3d=col_3d, existing_guide_col=col_2d,
                )
                ob3d = trio[0]
                if ob3d is not None:
                    _CURVE_FP_CACHE[ob3d.name] = surface_map.curve_geometry_fingerprint(ob3d)

            _CURVE_FP_CACHE[act.name] = fp
            _clear_group_sync_error(cfg)
            if gp.is_baffle and not _is_transform_modal_active():
                _sync_baffle_to_solver(cfg)
            _tag_view3d_redraw()
            return True
    return False


_TIMER_TICK = 0


def _slime2d_live_sync_timer():
    global _TIMER_TICK
    if _writes_paused():
        return 0.2
    try:
        _flush_updates()
        # Decoupled from `live_3d_sync` & `is_frozen`: safely isolate any newly created FULL_COPY scenes
        # on the main thread outside depsgraph evaluation!
        blocked = _detach_pending_full_copy_scenes()
        sc = getattr(bpy.context, "scene", None)
        if sc is not None and hasattr(sc, "slime2d_groups") and len(sc.slime2d_groups) > 0:
            for cfg in sc.slime2d_groups:
                with _group_guard(cfg, "sync.order"):
                    if blocked and cfg.as_pointer() in blocked:
                        continue
                    if cfg.ctrl_col_ref and cfg.slime_obj_ref and not cfg.is_frozen:
                        controls = ownership.list_owned_objects(cfg.ctrl_col_ref, cfg.group_uid, "ctrl_empty")
                        if (len(controls) == len(cfg.ctrl_col_ref.objects) and
                                all(ownership.pad_slot(e) == i and ownership.is_registered(cfg.ctrl_col_ref, e)
                                    for i, e in enumerate(controls))):
                            pad_ops.ensure_instance_order(controls, group_names(cfg.gid)["ctrl_prefix"])
            _run_live_3d_2d_sync(sc, from_timer=True, blocked=blocked)
            _TIMER_TICK += 1
            if (_TIMER_TICK % 3) == 0:
                _run_live_curve_sync(sc, already_detached=True, blocked=blocked)
    except Exception as exc:
        diagnostics.report("timer", exc)
    return 0.033


# ---------------------------------------------------------------------------
# 2D-Plane Edit Lock: Conditional G/R/S Keymaps + Auto Z=0 Flatten Guard
# ---------------------------------------------------------------------------
_FLATTEN_GUARD_BUSY = False


def _find_group_for_slime_obj(scene, ob):
    if scene is None or ob is None or not hasattr(scene, "slime2d_groups"):
        return None
    for cfg in scene.slime2d_groups:
        if ob == _get_slime_obj(cfg):
            return cfg
    return None


def _is_editing_slime(context):
    ob = getattr(context, "active_object", None)
    if ob is None or context.mode != 'EDIT_MESH':
        return False
    sc = getattr(context, "scene", None)
    cfg = _find_group_for_slime_obj(sc, ob)
    return bool(cfg and cfg.lock_2d_edit)


@persistent
def _slime2d_flatten_z_handler(scene, depsgraph):
    """Lightweight Z=0 safety guard for ANY group's Slime2D_*_软体 in Edit Mode."""
    global _FLATTEN_GUARD_BUSY
    if _writes_paused() or _FLATTEN_GUARD_BUSY or not hasattr(scene, "slime2d_groups"):
        return
    for cfg in scene.slime2d_groups:
        if not cfg.lock_2d_edit:
            continue
        ob = _get_slime_obj(cfg)
        if ob is None or ob.mode != 'EDIT':
            continue
        try:
            bm = bmesh.from_edit_mesh(ob.data)
            dirty = False
            for v in bm.verts:
                if abs(v.co.z) > 1e-6:
                    v.co.z = 0.0
                    dirty = True
            if dirty:
                _FLATTEN_GUARD_BUSY = True
                bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
        except (ReferenceError, RuntimeError, ValueError) as exc:
            diagnostics.report("edit.flatten", exc, cfg)
        finally:
            _FLATTEN_GUARD_BUSY = False


def clear_state():
    """Drop cached identities without reading or mutating the current scene."""
    global _TIMER_TICK
    _deferred_updates.clear()
    _CURVE_FP_CACHE.clear()
    _SYNC_ERROR_DEDUP.clear()
    diagnostics.clear()
    _LAST_SYNC_SNAP.clear()
    _PENDING_SURFACE_SNAP.clear()
    _TIMER_TICK = 0
    surface_map.invalidate_mapper_cache()

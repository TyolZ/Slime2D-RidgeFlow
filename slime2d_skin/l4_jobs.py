# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Single L4 worker. All RNA access and image commits stay on Blender's main thread."""
import atexit
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import bpy
from .i18n import iface
import numpy as np
import threading
from bpy.app.handlers import persistent

from . import diagnostics, l4_synth


_rendering = False


def writes_paused():
    return (threading.current_thread() is not threading.main_thread()
            or _rendering or bpy.app.is_job_running('RENDER'))


@persistent
def _render_start(*_):
    global _rendering
    _rendering = True


@persistent
def _render_end(*_):
    global _rendering
    _rendering = False


def _render_handlers():
    h = bpy.app.handlers
    hooks = [(h.render_init, _render_start), (h.render_cancel, _render_end),
             (h.render_complete, _render_end), (h.load_pre, _render_start),
             (h.load_post, _render_end)]
    if hasattr(h, "load_post_fail"):
        hooks.append((h.load_post_fail, _render_end))
    return hooks


_job = None
message = ""
_CLEANUP_PENDING = "后台任务清理未完成，请重试取消。"


def busy():
    return _job is not None


def _redraw():
    try:
        wm = bpy.context.window_manager
        for window in getattr(wm, "windows", ()):
            for area in getattr(window.screen, "areas", ()):
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
    except (ReferenceError, RuntimeError) as exc:
        diagnostics.report("worker.redraw", exc)


def _request(scene, cfg, slime, wall, strokes, img, bump, extra):
    pts, tris, boundary, guides = l4_synth.snapshot(slime, wall, strokes, cfg.fill_mode)
    arrays = dict(pts=pts, tris=tris)
    if boundary is not None:
        arrays['wall'] = boundary
    props = []
    for i, guide in enumerate(guides):
        arrays['guide%d' % i] = np.asarray(guide.pop('pts'))
        props.append(guide)
    params = {name: getattr(cfg, name) for name in (
        'sim_ox', 'sim_oy', 'sim_scale', 'ridge_density', 'auto_res', 'manual_res',
        'fill_mode', 'wall_align', 'gabor_iters', 'hairpin_split', 'gabor_mode')}
    params['auto_res_cap'] = int(cfg.auto_res_cap)
    params.update(l4_synth.flow_settings(cfg))
    meta = json.dumps(dict(guides=props, params=params), sort_keys=True)
    ids = tuple(ob.as_pointer() if ob is not None else 0 for ob in
                (scene, cfg, cfg.target_obj, slime, wall, img, bump))
    stamp = (ids, cfg.group_uid, cfg.gid, scene.frame_current_final, cfg.active_uv_name,
             cfg.auto_pack, cfg.compact_pack, extra,
             (img.size[:], img.is_dirty, img.is_float) if img else None)
    digest = hashlib.blake2b(meta.encode(), digest_size=24)
    digest.update(repr(stamp).encode())
    # A second brush stroke does not toggle an already dirty flag.
    if img and img.is_dirty:
        digest.update(memoryview(l4_synth.read_pixels(img)).cast('B'))
    for name, a in arrays.items():
        digest.update(repr((name, a.shape, a.dtype.str)).encode())
        digest.update(a.tobytes())
    return digest.digest(), meta, arrays


def start(inputs, read_current, apply):
    global _job, message
    if busy():
        raise RuntimeError("已有一个 L4 任务运行中")
    cfg = inputs[1]
    width = l4_synth.l4_kernel.resolution(cfg.ridge_density, cfg.sim_scale, cfg.auto_res,
                                          cfg.manual_res, cfg.auto_res_cap)
    spec, meta, arrays = _request(*inputs)
    folder = tempfile.TemporaryDirectory(prefix='slime2d_job_')
    _job = dict(proc=None, folder=folder, cancelled=False)
    path = Path(folder.name)
    try:
        (path / 'request.json').write_text(meta, encoding='utf8')
        np.savez(path / 'input.npz', **arrays)
        with (path / 'worker.log').open('wb') as log:
            _job['proc'] = subprocess.Popen(
                [sys.executable, '-I', '-B', str(Path(__file__).with_name('l4_worker.py').resolve()), str(path)],
                cwd=path, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        _job.update(path=path, spec=spec, read=read_current, apply=apply, width=width,
                    started=time.time(), percent=0, gid=cfg.gid, scene=inputs[0].as_pointer(),
                    uid=cfg.group_uid)
        message = ""
        bpy.app.timers.register(poll, first_interval=0.12)
    except Exception:
        cancel()
        raise


def _dispose():
    """Discard results immediately, retain process and folder until cleanup succeeds."""
    global _job
    job = _job
    if job is None:
        return True
    job["cancelled"] = True
    # Callbacks close over Blender data and must not survive an undo or file change.
    job.pop("read", None)
    job.pop("apply", None)
    proc = job["proc"]
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            diagnostics.report("worker.stop", exc)
            return False
    try:
        job["folder"].cleanup()
    except (OSError, RuntimeError) as exc:
        diagnostics.report("worker.folder", exc)
        return False
    _job = None
    return True


def cancel():
    global message
    try:
        if bpy.app.timers.is_registered(poll):
            bpy.app.timers.unregister(poll)
    except (ReferenceError, RuntimeError, ValueError) as exc:
        diagnostics.report("worker.timer", exc)
    if not busy():
        return True
    if not _dispose():
        message = _CLEANUP_PENDING
        return False
    message = "后台任务已清理"
    return True


@persistent
def reset(*_):
    global message
    if cancel():
        message = ""


def poll():
    if writes_paused():
        return 0.3
    global message
    job = _job
    if not job or job.get("cancelled"):
        return None
    try:
        path = job['path']
        scene = bpy.context.scene
        if (scene is None or scene.as_pointer() != job['scene'] or
                not any(g.group_uid == job['uid'] for g in scene.slime2d_groups)):
            message = "场景或分组已切换，后台结果已丢弃"
        elif job['proc'].poll() is None:
            try:
                job['percent'] = int((path / 'progress').read_text(encoding='ascii'))
            except (ValueError, OSError):
                pass
            _redraw()
            return 0.15
        elif job['proc'].returncode:
            raise RuntimeError("计算进程异常退出")
        elif bpy.app.is_job_running('RENDER'):
            return 0.3
        else:
            current = job['read']()
            if not current or _request(*current)[0] != job['spec']:
                message = "输入已变更，已丢弃后台结果，请重新刷新"
            else:
                result = np.load(path / 'height.npy', allow_pickle=False)
                if (result.dtype != np.float32 or result.ndim != 2 or result.shape[0] != result.shape[1]
                        or len(result) != job["width"] or not np.isfinite(result).all()):
                    raise ValueError("L4 输出格式无效")
                stats = json.loads((path / 'stats.json').read_text(encoding='utf8'))
                message = job['apply'](current, result, job['started'], stats)
    except Exception as exc:
        diagnostics.report("worker.refresh", exc)
        message = "后台刷新失败，已保留原图。请先降低分辨率，检查外扩墙与打包设置。"
    if not _dispose():
        message = _CLEANUP_PENDING
    _redraw()
    return None


def draw(layout, draw_lines, context):
    if _job and _job.get("cancelled"):
        draw_lines(layout, context, _CLEANUP_PENDING)
        layout.operator("slime2d.cancel_l4", text=iface("Retry Cleanup"), icon='CANCEL', translate=False)
    elif _job:
        pct = _job['percent']
        layout.progress(factor=pct / 100.0, text=iface("{}  Generating L4: {}%", _job['gid'], pct))
        layout.operator("slime2d.cancel_l4", icon='CANCEL')
    elif message:
        draw_lines(layout, context, message)


def _hooks():
    yield from _render_handlers()
    h = bpy.app.handlers
    for handlers in (h.load_pre, h.undo_pre, h.redo_pre):
        yield handlers, reset


def register():
    _render_end()
    if busy() and _job.get("cancelled"):
        reset()
    atexit.unregister(_dispose)
    atexit.register(_dispose)
    for handlers, callback in _hooks():
        if callback not in handlers:
            handlers.append(callback)


def unregister():
    try:
        reset()
    finally:
        _render_end()
        for handlers, callback in _hooks():
            try:
                if callback in handlers:
                    handlers.remove(callback)
            except (ValueError, ReferenceError, RuntimeError) as exc:
                diagnostics.report("worker.handler", exc)
        if not busy():
            atexit.unregister(_dispose)

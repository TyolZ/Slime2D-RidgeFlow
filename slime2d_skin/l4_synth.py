# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D In-Memory L4 Seamless Equal-Spacing Fingerprint / Palm / Sole Ridge Synthesizer.
In-memory synchronous kernel; supports optional auto-pack into .blend and PNG/EXR export.
"""
import os
import tempfile
import struct
import math
import time
import bpy
from . import diagnostics
import bmesh
import numpy as np

from . import pad_ops, uv_wall, hairpin, ownership

PER = pad_ops.PER
NSEG = pad_ops.NSEG
RINGS = pad_ops.RINGS


from . import l4_kernel
assert (PER, NSEG, RINGS) == (l4_kernel.PER, l4_kernel.NSEG, l4_kernel.RINGS)


def _extract_wall_boundary_poly(wall_ob):
    """Extract ordered 2D boundary loop from a 2D filled polygon wall (Face Count == 1 edges)."""
    if wall_ob is None or wall_ob.type != 'MESH':
        return None
    bm = bmesh.new()
    try:
        bm.from_mesh(wall_ob.data)
        bm.transform(wall_ob.matrix_world)
        b_edges = [e for e in bm.edges if len(e.link_faces) == 1]
        vcoords, adj = {}, {}
        for e in b_edges:
            v0, v1 = e.verts[0], e.verts[1]
            vcoords[v0] = (v0.co.x, v0.co.y)
            vcoords[v1] = (v1.co.x, v1.co.y)
            adj.setdefault(v0, []).append(v1)
            adj.setdefault(v1, []).append(v0)
        poly = None
        if adj:
            start = next(iter(adj))
            lp, vis, cur, prev = [], set(), start, None
            while cur not in vis:
                vis.add(cur)
                lp.append(vcoords[cur])
                nxt = next((nb for nb in adj[cur] if nb != prev and nb not in vis), None)
                if nxt is None:
                    break
                prev, cur = cur, nxt
            if len(lp) >= 3 and len(vis) == len(adj) and all(len(v) == 2 for v in adj.values()):
                poly = np.array(lp, dtype=np.float32)
    finally:
        bm.free()
    return poly


def snapshot(slime_ob, wall_ob, guide_strokes, fill_mode):
    ev = slime_ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    try:
        pts = np.empty((len(me.vertices), 3), dtype=np.float32)
        me.vertices.foreach_get("co", pts.ravel())
        me.calc_loop_triangles()
        tris = np.empty((len(me.loop_triangles), 3), dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", tris.ravel())
    finally:
        ev.to_mesh_clear()
    wall = _extract_wall_boundary_poly(wall_ob) if fill_mode in ('WALL', 'FULL') else None
    if fill_mode == 'WALL':
        if wall is None or not np.isfinite(wall).all() or uv_wall._has_self_intersection_2d(wall):
            raise ValueError("外扩墙缺失或边界无效，请先更新指定 UV 岛与外扩墙。")
        x, y = wall.astype(np.float64).T
        if abs(np.sum(x*np.roll(y, 1) - y*np.roll(x, 1))) < 1e-10:
            raise ValueError("外扩墙面积为零，请先更新外扩墙。")
    guides = [{key: value for key, value in st.items() if key in
               ('pts', 'cyclic', 'phase_lock', 'influence', 'falloff', 'is_baffle')}
              for st in (guide_strokes or [])]
    return pts, tris, wall, guides


def flow_settings(cfg):
    """Use identical options for creation, refresh and worker input fingerprints."""
    active = cfg.fill_mode in ('WALL', 'FULL') and cfg.l4_flow == 'ELASTIC'
    return dict(use_elastic=active, pressure=cfg.l4_pressure if active else 1.0,
                hairpin_outer=cfg.hairpin_outer if active else 0.0)


def synthesize_l4_texture(slime_ob, wall_ob, img_name,
                          sim_ox, sim_oy, sim_scale,
                          ridge_density=48.0, auto_res=True, manual_res=1024,
                          auto_res_cap=2048,
                          fill_mode='WALL', wall_align=0.15, gabor_iters=22,
                          auto_pack=True, guide_strokes=None, uv_map_name=None,
                          bump_sh_group_name=uv_wall.BUMP_SH_GROUP_NAME,
                          hairpin_split=0.0,
                          group_uid="", img_ref=None, bump_sh_ng=None,
                          float_buffer=True, status_out=None, compact_pack=True, gabor_mode='AUTO',
                          *, use_elastic=False, pressure=1.0, hairpin_outer=0.0):
    """
    Synthesize 1:1 [0,1]x[0,1] UV L4 equal-spacing seamless heightmap in RAM from `slime_ob`,
    supporting optional 2D guide curves (hard flow lock at 1.0, smooth soft trend in 0~1, optional phase lock).
    Uses a 32-bit float buffer by default so height precision is never prematurely quantized to 8-bit.
    Returns (img, elapsed_ms). If `status_out` dict is provided, populates separate synth & pack results.
    """
    t0 = time.time()
    height_map = l4_kernel.generate(
        *snapshot(slime_ob, wall_ob, guide_strokes, fill_mode), sim_ox, sim_oy, sim_scale,
        ridge_density, auto_res, manual_res, auto_res_cap, fill_mode, wall_align, gabor_iters, hairpin_split, gabor_mode=gabor_mode,
        diagnostics=status_out, use_elastic=use_elastic, pressure=pressure, hairpin_outer=hairpin_outer)
    return commit_height(height_map, img_name, ridge_density, auto_pack, uv_map_name,
                         bump_sh_group_name, group_uid, img_ref, bump_sh_ng, float_buffer,
                         status_out, t0, compact_pack)


def read_pixels(img):
    pixels = np.empty(len(img.pixels), dtype=np.float32)
    img.pixels.foreach_get(pixels)
    return pixels


def fork_image(source, uid, name):
    if source.packed_file and not source.is_dirty:
        new = source.copy()
        new.name = name
    else:
        values = read_pixels(source)
        w, h = source.size
        if len(values) != 4*w*h or not w or not h:
            raise ValueError("无法读取未保存图像，已中止场景分离。")
        new = bpy.data.images.new(name, w, h, alpha=source.depth in {32, 64, 128},
                                  float_buffer=source.is_float)
        try:
            new.colorspace_settings.name = source.colorspace_settings.name
            new.alpha_mode = source.alpha_mode
            new.pixels.foreach_set(values)
            new.update()
            if not np.array_equal(read_pixels(new), values):
                raise ValueError("图像像素校验失败，已中止场景分离。")
        except Exception:
            bpy.data.images.remove(new)
            raise
    ownership.tag_owned(new, uid, "l4_img")
    return new


def commit_height(height_map, img_name, ridge_density, auto_pack, uv_map_name,
                  bump_sh_group_name, group_uid, img_ref, bump_sh_ng, float_buffer,
                  status_out, t0, compact_pack):
    height, width = height_map.shape
    if not width or not height or not np.isfinite(height_map).all():
        raise ValueError("L4 输出包含无效像素。")
    upgraded_from_8bit = bool(img_ref and not img_ref.is_float and float_buffer)
    pack_attempted = bool(auto_pack)
    pack_ok, pack_error = False, ""
    # Stage the complete image before changing either the shader or group.
    rgba = np.empty((height, width, 4), dtype=np.float32)
    rgba[:, :, :3] = height_map[:, :, None]
    rgba[:, :, 3] = 1
    img = bpy.data.images.new(img_name, width, height, alpha=False,
                              float_buffer=bool(float_buffer), is_data=True)
    try:
        ownership.tag_owned(img, group_uid, "l4_img")
        img.colorspace_settings.name = 'Non-Color'
        img.pixels.foreach_set(rgba.ravel())
        del rgba
        img.update()
        if tuple(img.size) != (width, height) or img.is_float != bool(float_buffer):
            raise RuntimeError("L4 像素格式校验失败。")
        if auto_pack:
            pack_ok, pack_error = pack_l4_image(img, compact_pack)
            if not pack_ok or not img.packed_file or img.is_dirty:
                raise RuntimeError("新图打包失败，已保留旧图。")
        bump_updated = uv_wall.update_bump_shader_params(
            img=img, ridge_density=ridge_density, uv_map_name=uv_map_name,
            bump_sh_group_name=bump_sh_group_name, bump_sh_ng=bump_sh_ng, group_uid=group_uid)
    except Exception:
        bpy.data.images.remove(img)
        raise

    elapsed_ms = (time.time() - t0) * 1000.0
    if isinstance(status_out, dict):
        status_out.update({
            "synth_ok": True,
            "pack_attempted": pack_attempted,
            "pack_ok": pack_ok,
            "pack_error": pack_error,
            "is_float": bool(img.is_float),
            "upgraded_from_8bit": upgraded_from_8bit,
            "bump_updated": bool(bump_updated),
            "width": width,
            "height": height,
            "elapsed_ms": elapsed_ms,
        })
    return img, elapsed_ms


def pack_l4_image(img, compact=True):
    """
    Pack an in-memory L4 image into the .blend file and explicitly surface any failure.
    Returns (ok: bool, error_message: str).
    """
    if img is None or not ownership.is_datablock_valid(img, bpy.data.images):
        return False, "L4 图像数据块无效或已被移除"
    try:
        img.pack()
        if img.packed_file is None:
            return False, "调用 pack() 后未生成 packed_file（图像仍仅在内存中）"
        # A native pack first transitions GENERATED to a persistent file-backed image.
        if compact and img.is_float and min(img.size) >= 1024:
            import tempfile
            from pathlib import Path
            try:
                with tempfile.TemporaryDirectory(prefix="slime2d_exr_") as folder:
                    path = Path(folder) / "height.exr"
                    result = export_heightmap_copy(img, str(path), "EXR_32")
                    if not result["ok"]:
                        raise RuntimeError(result["error"])
                    if 0 < path.stat().st_size < img.packed_file.size:
                        payload = path.read_bytes()
                        img.pack(data=payload, data_len=len(payload))
                        if not img.packed_file or img.packed_file.size != len(payload):
                            raise RuntimeError("压缩包写入未完成")
            except (RuntimeError, ValueError, TypeError, OSError, MemoryError) as error:
                diagnostics.report("pack.fallback", error)
                img.pack()
                if not img.packed_file:
                    return False, "压缩与原生打包均未完成。"
        return True, ""
    except (RuntimeError, ValueError, TypeError, OSError, MemoryError) as exc:
        diagnostics.report("pack.image", exc)
        return False, "打包失败，请检查可用空间与贴图状态。"


def normalize_export_filepath(filepath, export_format):
    """Ensure exported filepath has the exact extension matching `export_format`."""
    if not filepath:
        return ""
    want_ext = ".exr" if export_format == 'EXR_32' else ".png"
    base, ext = os.path.splitext(filepath)
    if ext.lower() == want_ext:
        return filepath
    if ext.lower() in (".png", ".exr", ".tif", ".tiff", ".jpg", ".jpeg", ".bmp"):
        return base + want_ext
    return filepath + want_ext


def _check_export(path, fmt, width, height):
    """Inspect the encoded header before publishing a file."""
    with open(path, "rb") as fp:
        if fmt != 'EXR_32':
            data = fp.read(26)
            depth = 16 if fmt == 'PNG_16' else 8
            if (data[:8] != bytes.fromhex('89504e470d0a1a0a') or data[12:16] != b'IHDR'
                    or data[16:] != struct.pack('>IIBB', width, height, depth, 0)):
                raise ValueError("PNG 头部校验失败")
            return
        if fp.read(4) != bytes.fromhex("762f3101"):
            raise ValueError("EXR 头部校验失败")
        fp.read(4)
        def name():
            buf = bytearray()
            while len(buf) < 256:
                char = fp.read(1)
                if char == b'\0':
                    return bytes(buf)
                if not char:
                    break
                buf += char
            raise ValueError("EXR 属性无效")
        attrs = {}
        while key := name():
            name()
            size = int.from_bytes(fp.read(4), "little")
            if size > 1048576:
                raise ValueError("EXR 属性过长")
            attrs[key] = fp.read(size)
        if (attrs.get(b'dataWindow') != struct.pack('<iiii', 0, 0, width-1, height-1)
                or attrs.get(b'channels', b'').split(b'\0', 1)[-1][:4] != struct.pack('<i', 2)):
            raise ValueError("EXR 位深或尺寸错误")


def export_heightmap_copy(img, filepath, export_format='PNG_16', scene=None,
                          already_normalized=False, allow_overwrite=False):
    """
    Non-destructively export a heightmap copy to disk as Non-Color data:
      - `PNG_8`  : 8-bit grayscale PNG
      - `PNG_16` : 16-bit grayscale PNG
      - `EXR_32` : 32-bit float OpenEXR (ZIP)
    Encode a temporary image in a scratch scene to preserve the original state.
    Report the precision limit of a legacy 8-bit image in precision_warning.
    Returns dict: {ok, filepath, format, bit_depth, source_is_float, precision_warning, error}.
    """
    res = {
        "ok": False,
        "filepath": "",
        "format": export_format,
        "bit_depth": ("32" if export_format == 'EXR_32' else ("16" if export_format == 'PNG_16' else "8")),
        "source_is_float": False,
        "precision_warning": "",
        "error": "",
    }
    if img is None or not ownership.is_datablock_valid(img, bpy.data.images):
        res["error"] = "当前分组尚未生成有效的 L4 图像数据块。"
        return res

    res["source_is_float"] = bool(img.is_float)
    if export_format in ('PNG_16', 'EXR_32') and not img.is_float:
        res["precision_warning"] = (
            "当前图像仍为旧版 8 位缓存，直接导出不会凭空恢复高于 8 位的精度；"
            "请先点击“刷新 L4 高精无接缝皮纹”重新生成 32 位浮点图后再导出高精度文件。"
        )

    abs_fp = bpy.path.abspath(filepath) if filepath else ""
    out_path = abs_fp if already_normalized else normalize_export_filepath(abs_fp, export_format)
    if not out_path:
        res["error"] = "导出路径为空。"
        return res
    res["filepath"] = out_path

    parent_dir = os.path.dirname(out_path)
    if not parent_dir or not os.path.isdir(parent_dir):
        res["error"] = "导出目录不存在或不可访问。"
        return res
    if os.path.isdir(out_path):
        res["error"] = "导出路径指向目录。"
        return res
    if not allow_overwrite and os.path.exists(out_path):
        res["error"] = "目标文件已存在，请先确认覆盖。"
        return res

    # Blender can reload (and discard dirty pixels) on a colorspace change.
    # Also, switching an output override to FOLLOW_SCENE destroys sub-settings.
    # Never set either property on a user ID, even temporarily.
    scratch = sc = None
    try:
        width, height = img.size
        if width <= 0 or height <= 0 or len(img.pixels) != width * height * 4:
            raise ValueError("原图没有可读取的完整像素缓冲")
        pixels = np.empty(len(img.pixels), dtype=np.float32)
        img.pixels.foreach_get(pixels)
        scratch = bpy.data.images.new("Slime2D Export", width=width, height=height,
                                      alpha=False, float_buffer=True, is_data=True)
        scratch.colorspace_settings.name = 'Non-Color'
        scratch.pixels.foreach_set(pixels)
        del pixels
        scratch.update()
        sc = bpy.data.scenes.new("Slime2D Export")
        st = sc.render.image_settings
        vs = sc.view_settings
        sc.render.dither_intensity = 0.0
        if export_format == 'EXR_32':
            st.file_format = 'OPEN_EXR'
            st.color_mode = 'BW'
            st.color_depth = '32'
            st.exr_codec = 'ZIP'
        elif export_format == 'PNG_16':
            st.file_format = 'PNG'
            st.color_mode = 'BW'
            st.color_depth = '16'
            st.compression = 15
        else:
            st.file_format = 'PNG'
            st.color_mode = 'BW'
            st.color_depth = '8'
            st.compression = 15

        st.color_management = 'FOLLOW_SCENE'
        vs.view_transform = 'Raw'
        vs.look = 'None'
        vs.exposure = 0.0
        vs.gamma = 1.0

        ext = ".exr" if export_format == 'EXR_32' else ".png"
        with tempfile.TemporaryDirectory(prefix=".rf-", dir=parent_dir) as folder:
            stage = os.path.join(folder, "height" + ext)
            scratch.save_render(filepath=stage, scene=sc)
            _check_export(stage, export_format, width, height)
            if allow_overwrite:
                os.replace(stage, out_path)
            elif os.name == 'nt':
                # Win32 rename fails when the target already exists, including on exFAT.
                os.rename(stage, out_path)
            else:
                # Atomic no-replace, including a destination created during encoding.
                os.link(stage, out_path)
    except Exception as exc:
        diagnostics.report("export.write", exc)
        res["error"] = "写入高度图失败，请检查目录权限、文件名、格式和可用空间。"
        return res
    finally:
        try:
            if sc is not None:
                bpy.data.scenes.remove(sc)
        finally:
            if scratch is not None:
                bpy.data.images.remove(scratch)

    if not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
        res["error"] = "导出未生成有效文件。"
        return res

    res["ok"] = True
    return res

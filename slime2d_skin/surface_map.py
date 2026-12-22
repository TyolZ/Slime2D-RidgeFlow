# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D Unified 3D Surface <-> 2D Sim UV Coordinate Mapper (v1.2.0):
  - Cached BVHTree forward (3D surface -> 2D UV sim) and reverse (2D UV sim -> 3D surface) mapping
  - 3D Surface Guide Curves (multi-point sync to 2D guide curves with UV-seam auto-splitting)
  - 3D Surface Vortex Circle Markers (single-point live bidirectional sync with 2D control empties)
"""
import math
import hashlib
import zlib
import bpy
from . import diagnostics
import bmesh
import numpy as np
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree

from . import guide_ops, ownership

MARK_COL_NAME = "Slime2D_3D表面标记"
MARK_PREFIX = "Slime3D_Mark_"
GUIDE3D_COL_NAME = "Slime2D_3D引导线"
FLOW3D_CURVE_NAME = "Slime2D_3D流向线"
BAFFLE3D_CURVE_NAME = "Slime2D_3D隔断线"
SYNCED_2D_PREFIX = "Slime2D_由3D同步_"
CTRL_2D_PREFIX = "Slime2D_2D控点_"


def _barycentric_3d(p, a, b, c):
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = v0.dot(v0)
    d01 = v0.dot(v1)
    d11 = v1.dot(v1)
    d20 = v2.dot(v0)
    d21 = v2.dot(v1)
    denom = d00 * d11 - d01 * d01
    if denom <= 1e-10 * d00 * d11:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    u = max(0.0, min(1.0, u))
    v = max(0.0, min(1.0, v))
    w = max(0.0, min(1.0, w))
    s = u + v + w
    if s < 1e-8:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return (u / s, v / s, w / s)


def _barycentric_2d(px, py, ax, ay, bx, by, cx, cy):
    v0x, v0y = bx - ax, by - ay
    v1x, v1y = cx - ax, cy - ay
    v2x, v2y = px - ax, py - ay
    denom = v0x * v1y - v1x * v0y
    if abs(denom) <= 1e-10 * math.hypot(v0x, v0y) * math.hypot(v1x, v1y):
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    inv = 1.0 / denom
    v = (v2x * v1y - v1x * v2y) * inv
    w = (v0x * v2y - v2x * v0y) * inv
    u = 1.0 - v - w
    u = max(0.0, min(1.0, u))
    v = max(0.0, min(1.0, v))
    w = max(0.0, min(1.0, w))
    s = u + v + w
    if s < 1e-8:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return (u / s, v / s, w / s)


class SurfaceUVMapper:
    """Fast cached 3D-surface <-> 2D-UV bidirectional mapper using dual BVHTrees."""

    def __init__(self, target_obj, uv_name=None, island_attr_name="is_target_island"):
        self.obj_name = target_obj.name
        self.uv_name = uv_name or ""
        self.island_attr_name = island_attr_name or "is_target_island"
        self.valid = False
        self.bbox_diag = 1.0

        deps = bpy.context.evaluated_depsgraph_get()
        ev = target_obj.evaluated_get(deps)
        me = ev.to_mesh()
        try:
            uv_layer = me.uv_layers.get(uv_name) if uv_name else me.uv_layers.active
            if uv_layer is None or len(me.polygons) == 0:
                return
            self.uv_name = uv_layer.name

            me.calc_loop_triangles()
            ltris = me.loop_triangles
            n_tri = len(ltris)
            if n_tri == 0:
                return

            mw = target_obj.matrix_world.copy()
            self.mw_key = tuple(round(v, 5) for row in mw for v in row)
            self.n_verts = len(me.vertices)
            self.n_polys = len(me.polygons)

            # World vertex coordinates
            w_verts = [mw @ v.co for v in me.vertices]
            xs = [p.x for p in w_verts]
            ys = [p.y for p in w_verts]
            zs = [p.z for p in w_verts]
            self.bbox_diag = max(0.05, math.sqrt(
                (max(xs) - min(xs)) ** 2 + (max(ys) - min(ys)) ** 2 + (max(zs) - min(zs)) ** 2
            ))

            isl_attr = me.attributes.get(self.island_attr_name)
            if isl_attr is None and self.island_attr_name != "is_target_island":
                return
            isl_vals = None
            if isl_attr is not None:
                if isl_attr.domain != 'FACE' or isl_attr.data_type != 'FLOAT':
                    return
                isl_vals = np.empty(len(me.polygons), dtype=np.float32)
                isl_attr.data.foreach_get("value", isl_vals)

            tri_vidx = []
            tri_uvs = []
            tri_is_target = []

            uv_verts_for_bvh = []
            uv_polys_for_bvh = []
            uv_tri_to_orig = []

            uv_data = uv_layer.data
            for lt in ltris:
                v0, v1, v2 = lt.vertices[0], lt.vertices[1], lt.vertices[2]
                l0, l1, l2 = lt.loops[0], lt.loops[1], lt.loops[2]
                u0, u1, u2 = uv_data[l0].uv.copy(), uv_data[l1].uv.copy(), uv_data[l2].uv.copy()
                is_t = True if isl_vals is None else (float(isl_vals[lt.polygon_index]) > 0.5)

                if is_t:
                    a, b = u1 - u0, u2 - u0
                    e, f = w_verts[v1] - w_verts[v0], w_verts[v2] - w_verts[v0]
                    is_t = (abs(a.x*b.y - a.y*b.x) > 1.e-10 * a.length * b.length
                            and e.cross(f).length > 1.e-10 * e.length * f.length)
                t_idx = len(tri_vidx)
                tri_vidx.append((v0, v1, v2))
                tri_uvs.append((u0, u1, u2))
                tri_is_target.append(is_t)

                if is_t:
                    base = len(uv_verts_for_bvh)
                    uv_verts_for_bvh.append(Vector((u0.x, u0.y, 0.0)))
                    uv_verts_for_bvh.append(Vector((u1.x, u1.y, 0.0)))
                    uv_verts_for_bvh.append(Vector((u2.x, u2.y, 0.0)))
                    uv_polys_for_bvh.append((base, base + 1, base + 2))
                    uv_tri_to_orig.append(t_idx)

            self.w_verts = w_verts
            self.tri_vidx = tri_vidx
            self.tri_uvs = tri_uvs
            self.tri_is_target = tri_is_target
            self.uv_tri_to_orig = uv_tri_to_orig

            self.bvh_3d = BVHTree.FromPolygons(w_verts, tri_vidx)
            self.bvh_uv = BVHTree.FromPolygons(uv_verts_for_bvh, uv_polys_for_bvh) if uv_polys_for_bvh else None
            self.eval_sig = _hash_mesh_eval_data(me, self.uv_name, self.island_attr_name)
            self.valid = self.bvh_uv is not None
        finally:
            ev.to_mesh_clear()

    def world_3d_to_sim_2d(self, pt_world, sim_ox, sim_oy, sim_scale):
        """Map a 3D world point -> nearest surface point -> (sim_x, sim_y, loc_3d, nrm_3d, in_island)."""
        if not self.valid:
            return None
        loc, nrm, tri_idx, _ = self.bvh_3d.find_nearest(Vector(pt_world))
        if tri_idx is None:
            return None
        v0, v1, v2 = self.tri_vidx[tri_idx]
        p0, p1, p2 = self.w_verts[v0], self.w_verts[v1], self.w_verts[v2]
        w0, w1, w2 = _barycentric_3d(loc, p0, p1, p2)
        u0, u1, u2 = self.tri_uvs[tri_idx]
        u = w0 * u0.x + w1 * u1.x + w2 * u2.x
        v = w0 * u0.y + w1 * u1.y + w2 * u2.y
        sim_x = sim_ox + u * sim_scale
        sim_y = sim_oy + v * sim_scale
        return (sim_x, sim_y, loc, nrm, bool(self.tri_is_target[tri_idx]))

    def sim_2d_to_world_3d(self, sim_x, sim_y, sim_ox, sim_oy, sim_scale):
        """Reverse-map a 2D sim point -> (pt_3d, nrm_3d, uv_dist) on the target UV island."""
        if not self.valid or self.bvh_uv is None:
            return None
        u = (sim_x - sim_ox) / max(sim_scale, 1e-6)
        v = (sim_y - sim_oy) / max(sim_scale, 1e-6)
        loc_uv, _, uv_tri_idx, dist = self.bvh_uv.find_nearest(Vector((u, v, 0.0)))
        if uv_tri_idx is None:
            return None
        orig_tri = self.uv_tri_to_orig[uv_tri_idx]
        u0, u1, u2 = self.tri_uvs[orig_tri]
        w0, w1, w2 = _barycentric_2d(loc_uv.x, loc_uv.y, u0.x, u0.y, u1.x, u1.y, u2.x, u2.y)
        v0, v1, v2 = self.tri_vidx[orig_tri]
        p0, p1, p2 = self.w_verts[v0], self.w_verts[v1], self.w_verts[v2]
        pt_3d = p0 * w0 + p1 * w1 + p2 * w2
        nrm = (p1 - p0).cross(p2 - p0)
        if nrm.length > 1e-10 * (p1-p0).length * (p2-p0).length:
            nrm.normalize()
        else:
            nrm = Vector((0.0, 0.0, 1.0))
        return (pt_3d, nrm, float(dist))

    def _map_3d_vec_to_2d_on_tri(self, tri_idx, vec_3d, sim_scale):
        """Project a 3D handle offset vector onto triangle `tri_idx` tangent plane -> 2D sim offset via exact Jacobian."""
        v0, v1, v2 = self.tri_vidx[tri_idx]
        p0, p1, p2 = self.w_verts[v0], self.w_verts[v1], self.w_verts[v2]
        e1 = p1 - p0
        e2 = p2 - p0
        g11 = e1.dot(e1)
        g12 = e1.dot(e2)
        g22 = e2.dot(e2)
        det = g11 * g22 - g12 * g12
        if det <= 1e-10 * g11 * g22:
            return Vector((0.0, 0.0, 0.0))
        r1 = vec_3d.dot(e1)
        r2 = vec_3d.dot(e2)
        alpha = (g22 * r1 - g12 * r2) / det
        beta = (-g12 * r1 + g11 * r2) / det
        u0, u1, u2 = self.tri_uvs[tri_idx]
        du1 = u1 - u0
        du2 = u2 - u0
        h_uv_x = alpha * du1.x + beta * du2.x
        h_uv_y = alpha * du1.y + beta * du2.y
        return Vector((h_uv_x * sim_scale, h_uv_y * sim_scale, 0.0))

    def _map_2d_vec_to_3d_on_tri(self, tri_idx, vec_2d, sim_scale):
        """Inverse-map a 2D sim handle offset vector on triangle `tri_idx` -> 3D surface tangent vector via exact inverse Jacobian."""
        inv_s = 1.0 / max(sim_scale, 1e-6)
        h_uv_x = vec_2d.x * inv_s
        h_uv_y = vec_2d.y * inv_s
        u0, u1, u2 = self.tri_uvs[tri_idx]
        du1x, du1y = u1.x - u0.x, u1.y - u0.y
        du2x, du2y = u2.x - u0.x, u2.y - u0.y
        det = du1x * du2y - du1y * du2x
        if abs(det) <= 1e-10 * math.hypot(du1x, du1y) * math.hypot(du2x, du2y):
            return Vector((0.0, 0.0, 0.0))
        inv_det = 1.0 / det
        alpha = (h_uv_x * du2y - h_uv_y * du2x) * inv_det
        beta = (du1x * h_uv_y - du1y * h_uv_x) * inv_det
        v0, v1, v2 = self.tri_vidx[tri_idx]
        p0, p1, p2 = self.w_verts[v0], self.w_verts[v1], self.w_verts[v2]
        return (p1 - p0) * alpha + (p2 - p0) * beta

    def world_3d_point_and_handles_to_sim_2d(self, co_w, hl_w, hr_w, sim_ox, sim_oy, sim_scale):
        """Map a 3D Bézier vertex + left/right handles -> exact 2D sim vertex + handles via tangent-space Jacobian."""
        if not self.valid:
            return None
        co_v = Vector(co_w)
        loc, nrm, tri_idx, _ = self.bvh_3d.find_nearest(co_v)
        if tri_idx is None:
            return None
        v0, v1, v2 = self.tri_vidx[tri_idx]
        p0, p1, p2 = self.w_verts[v0], self.w_verts[v1], self.w_verts[v2]
        w0, w1, w2 = _barycentric_3d(loc, p0, p1, p2)
        u0, u1, u2 = self.tri_uvs[tri_idx]
        u = w0 * u0.x + w1 * u1.x + w2 * u2.x
        v = w0 * u0.y + w1 * u1.y + w2 * u2.y
        co_2d = Vector((sim_ox + u * sim_scale, sim_oy + v * sim_scale, 0.0))
        hl_off = self._map_3d_vec_to_2d_on_tri(tri_idx, Vector(hl_w) - co_v, sim_scale)
        hr_off = self._map_3d_vec_to_2d_on_tri(tri_idx, Vector(hr_w) - co_v, sim_scale)
        return (co_2d, co_2d + hl_off, co_2d + hr_off, loc, nrm, bool(self.tri_is_target[tri_idx]))

    def sim_2d_point_and_handles_to_world_3d(self, co_2d, hl_2d, hr_2d, sim_ox, sim_oy, sim_scale):
        """Reverse-map a 2D Bézier vertex + left/right handles -> exact 3D surface vertex + tangent handles."""
        if not self.valid or self.bvh_uv is None:
            return None
        c2 = Vector((co_2d.x, co_2d.y, 0.0))
        u = (c2.x - sim_ox) / max(sim_scale, 1e-6)
        v = (c2.y - sim_oy) / max(sim_scale, 1e-6)
        loc_uv, _, uv_tri_idx, dist = self.bvh_uv.find_nearest(Vector((u, v, 0.0)))
        if uv_tri_idx is None:
            return None
        orig_tri = self.uv_tri_to_orig[uv_tri_idx]
        u0, u1, u2 = self.tri_uvs[orig_tri]
        w0, w1, w2 = _barycentric_2d(loc_uv.x, loc_uv.y, u0.x, u0.y, u1.x, u1.y, u2.x, u2.y)
        v0, v1, v2 = self.tri_vidx[orig_tri]
        p0, p1, p2 = self.w_verts[v0], self.w_verts[v1], self.w_verts[v2]
        co_3d = p0 * w0 + p1 * w1 + p2 * w2
        nrm = (p1 - p0).cross(p2 - p0)
        if nrm.length > 1e-10 * (p1-p0).length * (p2-p0).length:
            nrm.normalize()
        else:
            nrm = Vector((0.0, 0.0, 1.0))
        hl_off = self._map_2d_vec_to_3d_on_tri(orig_tri, Vector((hl_2d.x - c2.x, hl_2d.y - c2.y, 0.0)), sim_scale)
        hr_off = self._map_2d_vec_to_3d_on_tri(orig_tri, Vector((hr_2d.x - c2.x, hr_2d.y - c2.y, 0.0)), sim_scale)
        return (co_3d, co_3d + hl_off, co_3d + hr_off, nrm, float(dist))


_MAPPER_CACHE = {}
_DIRTY_MAPPER_KEYS = set()
_MAPPER_REBUILD_COUNT = 0
_MAPPER_BUILD_COUNTS = {}


def get_mapper_stats():
    """Return diagnostic cache counters for verification & debugging."""
    return {
        "rebuilds": _MAPPER_REBUILD_COUNT,
        "cache_size": len(_MAPPER_CACHE),
        "dirty_count": len(_DIRTY_MAPPER_KEYS),
        "per_key": dict(_MAPPER_BUILD_COUNTS),
    }


def reset_mapper_stats():
    global _MAPPER_REBUILD_COUNT
    _MAPPER_REBUILD_COUNT = 0
    _MAPPER_BUILD_COUNTS.clear()


def _resolve_effective_uv_name(target_obj, uv_name):
    if target_obj is None or target_obj.type != 'MESH' or target_obj.data is None:
        return ""
    me = target_obj.data
    if uv_name:
        return uv_name if me.uv_layers.get(uv_name) is not None else f"__MISSING__:{uv_name}"
    act = me.uv_layers.active
    return act.name if act is not None else ""


def diagnose_mapper_issue(target_obj, uv_name=None):
    """
    Diagnose why 3D <-> 2D surface projection cannot be built for `target_obj`.
    Returns (reason_key, detail_msg, recovery_hint) or (None, "", "") if inputs look valid.
    """
    if target_obj is None or not ownership.is_datablock_valid(target_obj, bpy.data.objects):
        return (
            "MISSING_TARGET",
            "目标 3D 模型已丢失或被删除，无法执行 3D ↔ 2D 表面投影。",
            "请在面板 ① 区重新指定有效的目标 3D 模型（或撤销删除后重试）。",
        )
    if target_obj.type != 'MESH' or target_obj.data is None:
        return (
            "INVALID_TARGET_TYPE",
            f"目标对象 '{target_obj.name}' 不是有效的网格模型，无法投影。",
            "请选择带有效 UV 的 Mesh 网格模型。",
        )
    me = target_obj.data
    if len(me.polygons) == 0:
        return (
            "EMPTY_MESH",
            f"目标模型 '{target_obj.name}' 没有多边形面片，无法建立表面映射。",
            "请检查目标网格几何体是否为空。",
        )
    if uv_name:
        if me.uv_layers.get(uv_name) is None:
            avail = ", ".join(u.name for u in me.uv_layers) or "无"
            return (
                "MISSING_UV",
                f"目标模型 '{target_obj.name}' 缺少绑定的 UV 图层 '{uv_name}'（当前已有：{avail}）。",
                "请恢复对应 UV 图层名称，或在 ① 区点击“更新指定 UV 岛与外扩墙”重新绑定当前 UV。",
            )
    elif me.uv_layers.active is None:
        return (
            "MISSING_UV",
            f"目标模型 '{target_obj.name}' 没有任何 UV 图层，无法建立 3D ↔ 2D 映射。",
            "请先为模型展开并创建 UV 图层后重试。",
        )
    return None, "", ""


def _compute_mapper_source_sig(target_obj, eff_uv, eff_isl):
    """
    Content signature distinguishing vertex coords, UV coords, topology,
    shape keys, modifiers, island mask attribute, and world transform — even when object name,
    world matrix, vertex count, and UV name all remain unchanged!
    """
    me = target_obj.data
    mw_key = tuple(round(v, 5) for row in target_obj.matrix_world for v in row)
    mode = target_obj.mode

    if mode == 'EDIT' and me.is_editmode:
        try:
            bm = bmesh.from_edit_mesh(me)
            n_v = len(bm.verts)
            n_p = len(bm.faces)
            n_l = sum(len(f.loops) for f in bm.faces)
            v_arr = np.fromiter((c for v in bm.verts for c in v.co), dtype=np.float32, count=n_v * 3)
            v_hash = zlib.adler32(v_arr.tobytes())
            uv_lay = bm.loops.layers.uv.get(eff_uv) if eff_uv else bm.loops.layers.uv.active
            if uv_lay is not None and n_l > 0:
                uv_arr = np.fromiter((c for f in bm.faces for lp in f.loops for c in lp[uv_lay].uv), dtype=np.float32, count=n_l * 2)
                uv_hash = zlib.adler32(uv_arr.tobytes())
            else:
                uv_hash = 0
            if n_l > 0:
                lv_arr = np.fromiter((lp.vert.index for f in bm.faces for lp in f.loops), dtype=np.int32, count=n_l)
                pt_arr = np.fromiter((len(f.loops) for f in bm.faces), dtype=np.int32, count=n_p)
                topo_hash = (zlib.adler32(lv_arr.tobytes()), zlib.adler32(pt_arr.tobytes()))
            else:
                topo_hash = (0, 0)
            isl_hash = 0
        except (RuntimeError, ReferenceError, TypeError, ValueError, IndexError) as exc:
            diagnostics.report("mapper.edit", exc)
            n_v, n_p, n_l, v_hash, uv_hash, topo_hash, isl_hash = len(me.vertices), len(me.polygons), len(me.loops), 0, 0, (0, 0), 0
    else:
        n_v = len(me.vertices)
        n_l = len(me.loops)
        n_p = len(me.polygons)
        if n_v > 0:
            v_arr = np.empty(n_v * 3, dtype=np.float32)
            me.vertices.foreach_get("co", v_arr)
            v_hash = zlib.adler32(v_arr.tobytes())
        else:
            v_hash = 0
        uv_layer = me.uv_layers.get(eff_uv) if eff_uv else me.uv_layers.active
        if uv_layer is not None and n_l > 0:
            uv_arr = np.empty(n_l * 2, dtype=np.float32)
            uv_layer.data.foreach_get("uv", uv_arr)
            uv_hash = zlib.adler32(uv_arr.tobytes())
        else:
            uv_hash = 0
        if n_l > 0 and n_p > 0:
            lv_arr = np.empty(n_l, dtype=np.int32)
            me.loops.foreach_get("vertex_index", lv_arr)
            pt_arr = np.empty(n_p, dtype=np.int32)
            me.polygons.foreach_get("loop_total", pt_arr)
            topo_hash = (zlib.adler32(lv_arr.tobytes()), zlib.adler32(pt_arr.tobytes()))
        else:
            topo_hash = (0, 0)
        isl_attr = me.attributes.get(eff_isl)
        if isl_attr is None and eff_isl != "is_target_island":
            isl_attr = me.attributes.get("is_target_island")
        if isl_attr is not None and isl_attr.domain == 'FACE' and n_p > 0:
            i_arr = np.empty(n_p, dtype=np.float32)
            isl_attr.data.foreach_get("value", i_arr)
            isl_hash = zlib.adler32(i_arr.tobytes())
        else:
            isl_hash = 0

    sk_sig = ()
    if me.shape_keys is not None:
        sk = me.shape_keys
        kb_items = []
        kb_buf = np.empty(n_v * 3, dtype=np.float32) if n_v > 0 else None
        for idx_kb, kb in enumerate(sk.key_blocks):
            kh = 0
            # Hash vertex coordinates inside every active/basis shape key so point edits at constant value invalidate!
            if kb_buf is not None and len(kb.data) == n_v and (idx_kb == 0 or (not kb.mute and abs(float(kb.value)) > 1e-7)):
                try:
                    kb.data.foreach_get("co", kb_buf)
                    kh = zlib.adler32(kb_buf.tobytes())
                except (RuntimeError, ReferenceError, TypeError, ValueError) as exc:
                    diagnostics.report("mapper.shape", exc)
                    kh = 0
            kb_items.append((kb.name, round(float(kb.value), 5), bool(kb.mute), kh))
        sk_sig = (
            round(float(sk.eval_time), 5),
            bool(sk.use_relative),
            tuple(kb_items),
        )

    mod_sig = tuple(
        (m.name, m.type, bool(m.show_viewport))
        for m in target_obj.modifiers
    )
    return (mw_key, mode, n_v, n_l, n_p, v_hash, uv_hash, topo_hash, isl_hash, sk_sig, mod_sig)


def mark_mapper_dirty(obj_ptr=None, mesh_ptr=None, key_ptr=None, obj_name=None):
    """Lazily mark matching cached mappers dirty without rebuilding any BVH immediately."""
    if not _MAPPER_CACHE:
        return 0
    marked = 0
    for k, entry in list(_MAPPER_CACHE.items()):
        if (obj_ptr is not None and entry["obj_ptr"] == obj_ptr) or \
           (mesh_ptr is not None and entry["mesh_ptr"] == mesh_ptr) or \
           (key_ptr is not None and entry["key_ptr"] == key_ptr) or \
           (obj_name is not None and entry["obj_name"] == obj_name):
            _DIRTY_MAPPER_KEYS.add(k)
            marked += 1
    return marked


def mark_mapper_dirty_from_depsgraph(depsgraph):
    """
    Lightweight depsgraph listener: mark ONLY mappers whose tracked target Object / Mesh / ShapeKey
    actually received a geometry/transform update. Dragging guide curves or markers touches NONE of them!
    """
    if depsgraph is None or not _MAPPER_CACHE:
        return 0
    tracked_obj = {e["obj_ptr"] for e in _MAPPER_CACHE.values()}
    tracked_mesh = {e["mesh_ptr"] for e in _MAPPER_CACHE.values()}
    tracked_key = {e["key_ptr"] for e in _MAPPER_CACHE.values() if e["key_ptr"]}
    marked = 0
    for u in depsgraph.updates:
        if not (u.is_updated_geometry or u.is_updated_transform):
            continue
        uid = getattr(u, "id", None)
        if uid is None:
            continue
        orig = getattr(uid, "original", uid)
        ptr = orig.as_pointer()
        if isinstance(orig, bpy.types.Object) and ptr in tracked_obj:
            marked += mark_mapper_dirty(obj_ptr=ptr)
        elif isinstance(orig, bpy.types.Mesh) and ptr in tracked_mesh:
            marked += mark_mapper_dirty(mesh_ptr=ptr)
        elif isinstance(orig, bpy.types.Key) and ptr in tracked_key:
            marked += mark_mapper_dirty(key_ptr=ptr)
    return marked


def invalidate_mapper_cache(obj_name=None, island_attr_name=None, group_uid=None):
    if obj_name is None and island_attr_name is None and group_uid is None:
        _MAPPER_CACHE.clear()
        _MAPPER_BUILD_COUNTS.clear()
        _DIRTY_MAPPER_KEYS.clear()
    else:
        current = bpy.data.objects.get(obj_name) if obj_name else None
        for k in list(_MAPPER_CACHE.keys()):
            entry = _MAPPER_CACHE[k]
            if ((obj_name is None or group_uid or entry["obj_name"] == obj_name
                 or (current and current.as_pointer() == entry["obj_ptr"]))
                    and (island_attr_name is None or k[4] == island_attr_name)
                    and (group_uid is None or k[3] == group_uid)):
                del _MAPPER_CACHE[k]
                _MAPPER_BUILD_COUNTS.pop(k, None)
                _DIRTY_MAPPER_KEYS.discard(k)


def _hash_mesh_eval_data(me, eff_uv, eff_isl):
    """Fast adler32 fingerprint of a Mesh's vertex coords, UV coords, and island face mask."""
    n_v = len(me.vertices)
    n_l = len(me.loops)
    n_p = len(me.polygons)
    if n_v > 0:
        v_arr = np.empty(n_v * 3, dtype=np.float32)
        me.vertices.foreach_get("co", v_arr)
        v_hash = zlib.adler32(v_arr.tobytes())
    else:
        v_hash = 0
    uv_layer = me.uv_layers.get(eff_uv) if eff_uv else me.uv_layers.active
    if uv_layer is not None and n_l > 0:
        uv_arr = np.empty(n_l * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", uv_arr)
        uv_hash = zlib.adler32(uv_arr.tobytes())
    else:
        uv_hash = 0
    if n_l > 0 and n_p > 0:
        lv_arr = np.empty(n_l, dtype=np.int32)
        me.loops.foreach_get("vertex_index", lv_arr)
        pt_arr = np.empty(n_p, dtype=np.int32)
        me.polygons.foreach_get("loop_total", pt_arr)
        topo_hash = (zlib.adler32(lv_arr.tobytes()), zlib.adler32(pt_arr.tobytes()))
    else:
        topo_hash = (0, 0)
    isl_attr = me.attributes.get(eff_isl)
    if isl_attr is None and eff_isl != "is_target_island":
        isl_attr = me.attributes.get("is_target_island")
    if isl_attr is not None and isl_attr.domain == 'FACE' and n_p > 0:
        i_arr = np.empty(n_p, dtype=np.float32)
        isl_attr.data.foreach_get("value", i_arr)
        isl_hash = zlib.adler32(i_arr.tobytes())
    else:
        isl_hash = 0
    return (n_v, n_l, n_p, v_hash, uv_hash, topo_hash, isl_hash)


def _has_external_modifiers(target_obj):
    """Return True if `target_obj` has any active non-Slime2D modifier that could deform/generate geometry."""
    for m in target_obj.modifiers:
        if not m.show_viewport:
            continue
        if m.type == 'NODES' and m.node_group is not None:
            if ownership.is_owned(m.node_group) or m.name.startswith("Slime2D_"):
                continue
        return True
    return False


def _compute_eval_sig(target_obj, eff_uv, eff_isl):
    deps = bpy.context.evaluated_depsgraph_get()
    ev = target_obj.evaluated_get(deps)
    me = ev.to_mesh()
    try:
        return _hash_mesh_eval_data(me, eff_uv, eff_isl)
    finally:
        ev.to_mesh_clear()


def get_cached_mapper(target_obj, uv_name=None, force_rebuild=False,
                      island_attr_name="is_target_island", group_uid=""):
    global _MAPPER_REBUILD_COUNT
    if target_obj is None or not ownership.is_datablock_valid(target_obj, bpy.data.objects):
        return None
    if target_obj.type != 'MESH' or target_obj.data is None:
        return None

    eff_uv = _resolve_effective_uv_name(target_obj, uv_name)
    if not eff_uv or eff_uv.startswith("__MISSING__:"):
        return None

    eff_isl = island_attr_name or "is_target_island"
    if group_uid and not target_obj.data.attributes.get(eff_isl):
        return None
    obj_ptr = target_obj.as_pointer()
    mesh_ptr = target_obj.data.as_pointer()
    key_ptr = target_obj.data.shape_keys.as_pointer() if target_obj.data.shape_keys is not None else 0
    key = (obj_ptr, mesh_ptr, eff_uv, group_uid or "", eff_isl)

    entry = _MAPPER_CACHE.get(key)
    # Check identity and pose between depsgraph notifications. Explicit sync
    # requests a fresh evaluation even when mesh edits have not been flushed.
    me = target_obj.data
    fast = (target_obj.session_uid, me.session_uid, key_ptr, len(me.vertices), len(me.loops),
            len(me.polygons), tuple(tuple(row) for row in target_obj.matrix_world),
            bpy.context.scene.session_uid, bpy.context.view_layer.as_pointer())
    if (entry and not force_rebuild and entry["fast"] == fast and key not in _DIRTY_MAPPER_KEYS
            and target_obj.mode != 'EDIT'):
        entry["obj_name"] = target_obj.name
        return entry["mapper"]
    sig = _compute_mapper_source_sig(target_obj, eff_uv, eff_isl)
    is_dirty = (key in _DIRTY_MAPPER_KEYS)

    if not force_rebuild and entry is not None and entry["mapper"].valid and entry["fast"] == fast and entry["sig"] == sig:
        if not is_dirty:
            return entry["mapper"]
        # Depsgraph flagged this object (e.g. Slime2D's own UV_Transfer modifier re-evaluated):
        # verify whether evaluated vertex/UV geometry ACTUALLY changed before rebuilding BVHTrees!
        if not _has_external_modifiers(target_obj) and target_obj.data.shape_keys is None:
            _DIRTY_MAPPER_KEYS.discard(key)
            return entry["mapper"]
        cur_eval_sig = _compute_eval_sig(target_obj, eff_uv, eff_isl)
        if cur_eval_sig == entry["eval_sig"]:
            _DIRTY_MAPPER_KEYS.discard(key)
            return entry["mapper"]

    m = SurfaceUVMapper(target_obj, uv_name=eff_uv, island_attr_name=eff_isl)
    _DIRTY_MAPPER_KEYS.discard(key)
    if m.valid:
        _MAPPER_REBUILD_COUNT += 1
        _MAPPER_BUILD_COUNTS[key] = _MAPPER_BUILD_COUNTS.get(key, 0) + 1
        if len(_MAPPER_CACHE) >= 8 and key not in _MAPPER_CACHE:
            oldest = next(iter(_MAPPER_CACHE))
            del _MAPPER_CACHE[oldest]
            _DIRTY_MAPPER_KEYS.discard(oldest)
            _MAPPER_BUILD_COUNTS.pop(oldest, None)
        _MAPPER_CACHE[key] = {
            "fast": fast,
            "mapper": m,
            "sig": sig,
            "eval_sig": m.eval_sig,
            "obj_ptr": obj_ptr,
            "mesh_ptr": mesh_ptr,
            "key_ptr": key_ptr,
            "obj_name": target_obj.name,
        }
        return m
    _MAPPER_CACHE.pop(key, None)
    return None


# ---------------------------------------------------------------------------
# 3D Surface Sphere Markers (Single-Point Vortex Markers)
# ---------------------------------------------------------------------------
def get_or_create_mark_col(sim_col, col_name=MARK_COL_NAME, group_uid="", existing_col=None):
    col = existing_col if (existing_col is not None and ownership.is_datablock_valid(existing_col, bpy.data.collections)) else None
    if col is None:
        cand = bpy.data.collections.get(col_name)
        if cand is not None and (not group_uid or ownership.is_owned_by(cand, group_uid, role="mark_col")):
            col = cand
    if col is None:
        final_name = ownership.pick_unique_name(bpy.data.collections, col_name, group_uid) if group_uid else col_name
        col = bpy.data.collections.new(final_name)
        if group_uid:
            ownership.tag_owned(col, group_uid, "mark_col")
        if sim_col is not None:
            sim_col.children.link(col)
        else:
            bpy.context.scene.collection.children.link(col)
    elif group_uid and not ownership.is_owned(col):
        ownership.tag_owned(col, group_uid, "mark_col")
    col.hide_viewport = False
    col.hide_render = True
    return col


def _orient_circle_empty_to_normal(ob, nrm):
    """Orient empty normal (+Y) cleanly against `nrm`."""
    n = Vector(nrm)
    if n.length < 1e-6:
        return
    n.normalize()
    q = n.to_track_quat('Y', 'Z')
    ob.rotation_euler = q.to_euler()


def create_3d_marker(mark_col, target_obj, idx, pt_world, nrm_world, bbox_diag=2.0,
                     mark_prefix=MARK_PREFIX, group_uid=""):
    base_name = f"{mark_prefix}{idx:02d}"
    name = ownership.pick_unique_name(bpy.data.objects, base_name, group_uid) if group_uid else base_name
    ob = bpy.data.objects.new(name, None)
    ob[ownership.PAD_SLOT] = idx
    ob.empty_display_type = 'SPHERE'
    ob.empty_display_size = max(0.018, min(0.10, bbox_diag * 0.018))
    ob.location = Vector(pt_world)
    _orient_circle_empty_to_normal(ob, nrm_world)
    ob.hide_render = True
    ob.show_in_front = True
    if group_uid:
        ownership.tag_owned(ob, group_uid, "mark_3d")
    mark_col.objects.link(ob)
    ownership.register_instance(mark_col, ob)

    if target_obj is not None:
        c = ob.constraints.new('SHRINKWRAP')
        c.name = "Slime3D_StickSurface"
        c.target = target_obj
        c.shrinkwrap_type = 'NEAREST_SURFACE'
        c.distance = 0.0
        c.use_track_normal = True
        c.track_axis = 'TRACK_Y'
    return ob


def rebuild_all_3d_markers(sim_col, target_obj, ctrl_col, sim_ox, sim_oy, sim_scale, uv_name=None,
                           mark_col_name=MARK_COL_NAME, mark_prefix=MARK_PREFIX,
                           island_attr_name="is_target_island", group_uid="", existing_mark_col=None):
    """Ensure 1-to-1 3D surface sphere markers exist for every owned 2D control empty in this group."""
    mark_col = get_or_create_mark_col(sim_col, col_name=mark_col_name, group_uid=group_uid, existing_col=existing_mark_col)
    if target_obj is None or ctrl_col is None:
        return mark_col, 0

    mapper = get_cached_mapper(
        target_obj, uv_name=uv_name, force_rebuild=True,
        island_attr_name=island_attr_name, group_uid=group_uid,
    )
    if mapper is None:
        return mark_col, 0

    empties = (ownership.list_owned_objects(ctrl_col, group_uid, role="ctrl_empty")
               if group_uid else sorted([o for o in ctrl_col.objects if o.type == 'EMPTY'], key=lambda o: o.name))
    projected = [mapper.sim_2d_to_world_3d(e.location.x, e.location.y, sim_ox, sim_oy, sim_scale)
                 for e in empties]
    if any(hit is None for hit in projected):
        return mark_col, 0
    # Retain existing markers, even after renaming or deleting an earlier pad.
    # A newly created marker must never reclaim an unrelated namesake.
    old = {m.get(ownership.PAD_CONTROL): m for m in
           ownership.list_owned_objects(mark_col, group_uid, "mark_3d")
           if ownership.is_registered(mark_col, m)}
    for idx, (emp, hit) in enumerate(zip(empties, projected)):
        point, normal, _ = hit
        key = ownership.pad_key(emp)
        marker = old.pop(key, None)
        if marker is None:
            marker = create_3d_marker(mark_col, target_obj, idx, point, normal,
                                      bbox_diag=mapper.bbox_diag, mark_prefix=mark_prefix, group_uid=group_uid)
            marker[ownership.PAD_CONTROL] = key
        else:
            marker[ownership.PAD_SLOT] = idx
            marker.location = point
            _orient_circle_empty_to_normal(marker, normal)
    for marker in old.values():
        ownership.safe_remove_object(marker, group_uid, {mark_col}, "mark_3d")
    return mark_col, len(empties)


def sync_3d_marker_names(sim_col, target_obj, ctrl_col, sim_ox, sim_oy, sim_scale, uv_name=None,
                         mark_col_name=MARK_COL_NAME, mark_prefix=MARK_PREFIX,
                         island_attr_name="is_target_island", group_uid="", existing_mark_col=None):
    """Re-sync 3D markers count & naming after pad add/remove (only if 3D marker collection exists)."""
    mark_col = (existing_mark_col
                if (existing_mark_col is not None and ownership.is_datablock_valid(existing_mark_col, bpy.data.collections))
                else bpy.data.collections.get(mark_col_name))
    if mark_col is None:
        return None, 0
    mcol, cnt = rebuild_all_3d_markers(
        sim_col, target_obj, ctrl_col, sim_ox, sim_oy, sim_scale, uv_name=uv_name,
        mark_col_name=mark_col_name, mark_prefix=mark_prefix,
        island_attr_name=island_attr_name, group_uid=group_uid, existing_mark_col=mark_col,
    )
    return mcol, cnt


# ---------------------------------------------------------------------------
# 3D Surface Guide Curves (Multi-Point Sync to 2D Guide Curves)
# ---------------------------------------------------------------------------
def get_or_create_3d_guide_col(sim_col, col_name=GUIDE3D_COL_NAME, group_uid="", existing_col=None):
    col = existing_col if (existing_col is not None and ownership.is_datablock_valid(existing_col, bpy.data.collections)) else None
    if col is None:
        cand = bpy.data.collections.get(col_name)
        if cand is not None and (not group_uid or ownership.is_owned_by(cand, group_uid, role="guide3d_col")):
            col = cand
    if col is None:
        final_name = ownership.pick_unique_name(bpy.data.collections, col_name, group_uid) if group_uid else col_name
        col = bpy.data.collections.new(final_name)
        if group_uid:
            ownership.tag_owned(col, group_uid, "guide3d_col")
        if sim_col is not None:
            sim_col.children.link(col)
        else:
            bpy.context.scene.collection.children.link(col)
    elif group_uid and not ownership.is_owned(col):
        ownership.tag_owned(col, group_uid, "guide3d_col")
    col.hide_viewport = False
    col.hide_render = True
    return col


def get_or_create_3d_guide_curve(col_3d, target_obj, name, is_baffle=False,
                                 influence=0.75, falloff=0.08, phase_lock=False,
                                 bbox_diag=2.0, group_uid=""):
    # Existing sources are resolved as a whole trio, never by object name.
    final_name = ownership.pick_unique_name(bpy.data.objects, name, group_uid) if group_uid else name
    cu_name = ownership.pick_unique_name(bpy.data.curves, final_name, group_uid) if group_uid else final_name
    cu = bpy.data.curves.new(cu_name, type='CURVE')
    cu.dimensions = '3D'
    cu.bevel_depth = max(0.002, min(0.015, bbox_diag * 0.0028))
    cu.bevel_resolution = 1
    cu.resolution_u = 16

    ob = bpy.data.objects.new(final_name, cu)
    ob.location = (0.0, 0.0, 0.0)
    ob.hide_render = True
    if group_uid:
        ownership.tag_owned(cu, group_uid, "guide_3d_data")
        ownership.tag_owned(ob, group_uid, "guide_3d")
    col_3d.objects.link(ob)
    ownership.register_instance(col_3d, ob)

    if target_obj is not None:
        sw = ob.modifiers.new("Slime3D_StickSurface", 'SHRINKWRAP')
        sw.target = target_obj
        sw.wrap_method = 'NEAREST_SURFACEPOINT'
        sw.offset = max(0.001, bbox_diag * 0.0015)

    if hasattr(ob, "slime2d_guide"):
        gp = ob.slime2d_guide
        gp.is_guide = True
        gp.is_baffle = bool(is_baffle)
        gp.influence = float(influence)
        gp.falloff = float(falloff)
        gp.phase_lock = bool(phase_lock)
    guide_ops.update_guide_visual_style(ob)
    return ob


def enter_3d_surface_draw_mode(context, curve_ob):
    """Switch cleanly into 3D Surface Curve Draw mode on `curve_ob`."""
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    bpy.ops.object.select_all(action='DESELECT')
    curve_ob.select_set(True)
    context.view_layer.objects.active = curve_ob
    bpy.ops.object.mode_set(mode='EDIT')

    try:
        cps = context.tool_settings.curve_paint_settings
        cps.curve_type = 'BEZIER'
        cps.depth_mode = 'SURFACE'
        cps.surface_plane = 'NORMAL_SURFACE'
        # Offsetting each sample along its estimated normal causes jitter
        # at high zoom. Let Slime3D_StickSurface provide the clearance.
        cps.surface_offset = 0.0
        cps.use_offset_absolute = False
        cps.error_threshold = 4
        cps.use_corners_detect = False
        bpy.ops.wm.tool_set_by_id(name="builtin.draw")
    except (AttributeError, TypeError, ReferenceError, RuntimeError) as exc:
        diagnostics.report("surface_map.paint_tool", exc)


def curve_geometry_fingerprint(ob):
    """Ultra-fast geometry fingerprint of a curve object's splines/vertices/handles (works even in EDIT_CURVE!)."""
    if ob is None or ob.type != 'CURVE' or ob.data is None:
        return None
    mw = ob.matrix_world
    parts = [len(ob.data.splines)]
    for sp in ob.data.splines:
        if sp.type == 'BEZIER':
            bps = sp.bezier_points
            parts.append(('B', len(bps), int(sp.use_cyclic_u)))
            for bp in bps:
                co = mw @ bp.co
                hl = mw @ bp.handle_left
                hr = mw @ bp.handle_right
                parts.append((
                    round(co.x, 4), round(co.y, 4), round(co.z, 4),
                    round(hl.x, 4), round(hl.y, 4), round(hl.z, 4),
                    round(hr.x, 4), round(hr.y, 4), round(hr.z, 4),
                    bp.handle_left_type, bp.handle_right_type, round(bp.tilt, 3),
                ))
        else:
            pts = sp.points
            parts.append(('P', len(pts), int(sp.use_cyclic_u)))
            for pt in pts:
                co = mw @ Vector((pt.co.x, pt.co.y, pt.co.z))
                parts.append((round(co.x, 4), round(co.y, 4), round(co.z, 4)))
    return tuple(parts)


def _sample_3d_curve_splines_world(curve_ob, step_world=0.03, use_raw_data=True):
    """Sample a 3D curve's splines into world-space 3D point lists.
    Read raw curve data while editing when use_raw_data=True,
    since the mapper already projects the sampled points.
    """
    if use_raw_data:
        mw = curve_ob.matrix_world
        cu = curve_ob.data
    else:
        deps = bpy.context.evaluated_depsgraph_get()
        ev = curve_ob.evaluated_get(deps)
        mw = ev.matrix_world
        cu = ev.data

    polylines = []
    for sp in cu.splines:
        pts = []
        if sp.type == 'BEZIER':
            bps = sp.bezier_points
            n = len(bps)
            if n < 2:
                continue
            segs = n if sp.use_cyclic_u else (n - 1)
            for i in range(segs):
                b0, b1 = bps[i], bps[(i + 1) % n]
                p0 = mw @ b0.co
                h0 = mw @ b0.handle_right
                h1 = mw @ b1.handle_left
                p1 = mw @ b1.co
                chord = (p1 - p0).length + (h0 - p0).length + (p1 - h1).length
                sub = max(4, min(64, int(math.ceil(chord / max(step_world, 1e-4)))))
                for k in range(sub):
                    t = k / sub
                    mt = 1.0 - t
                    p = (mt ** 3) * p0 + 3.0 * (mt ** 2) * t * h0 + 3.0 * mt * (t ** 2) * h1 + (t ** 3) * p1
                    pts.append(p)
            if not sp.use_cyclic_u:
                pts.append(mw @ bps[-1].co)
        else:
            raw = [mw @ Vector((pt.co.x, pt.co.y, pt.co.z)) for pt in sp.points]
            n = len(raw)
            if n < 2:
                continue
            segs = n if sp.use_cyclic_u else (n - 1)
            for i in range(segs):
                p0, p1 = raw[i], raw[(i + 1) % n]
                ln = (p1 - p0).length
                sub = max(1, min(32, int(math.ceil(ln / max(step_world, 1e-4)))))
                for k in range(sub):
                    pts.append(p0.lerp(p1, k / sub))
            if not sp.use_cyclic_u:
                pts.append(raw[-1])
        if len(pts) >= 2:
            polylines.append((pts, bool(sp.use_cyclic_u)))
    return polylines


def _copy_guide_props(src_ob, dst_ob, is_control_proxy=False, source_3d_name=""):
    """Mirror guide parameters from `src_ob` to `dst_ob` without triggering recursive callbacks."""
    uid = ownership.get_owner_uid(src_ob)
    if (not guide_ops._editable_guide(src_ob) or not guide_ops._editable_guide(dst_ob)
            or not ownership.is_owned_by(dst_ob, uid)
            or not src_ob.slime2d_guide.pair_id
            or src_ob.slime2d_guide.pair_id != dst_ob.slime2d_guide.pair_id):
        return
    gp_s = getattr(src_ob, "slime2d_guide", None)
    gp_d = getattr(dst_ob, "slime2d_guide", None)
    if gp_s is not None and gp_d is not None:
        gp_d.is_guide = True
        gp_d.is_control_proxy = bool(is_control_proxy)
        if source_3d_name:
            gp_d.source_3d_name = source_3d_name
        # Only assign if actually different to avoid unnecessary property update noise
        if gp_d.is_baffle != bool(gp_s.is_baffle):
            gp_d.is_baffle = bool(gp_s.is_baffle)
        if abs(gp_d.influence - float(gp_s.influence)) > 1e-5:
            gp_d.influence = float(gp_s.influence)
        if abs(gp_d.falloff - float(gp_s.falloff)) > 1e-5:
            gp_d.falloff = float(gp_s.falloff)
        if gp_d.phase_lock != bool(gp_s.phase_lock):
            gp_d.phase_lock = bool(gp_s.phase_lock)
    guide_ops.update_guide_visual_style(dst_ob)


def sync_3d_curve_to_2d_ctrl(ob3d, ob2d_ctrl, mapper, sim_ox, sim_oy, sim_scale):
    """
    Mirror 3D curve's exact Bézier/Poly vertices + left/right handle endpoints & handle types
    1-to-1 onto the non-rendered 2D control proxy `ob2d_ctrl` via local tangent-space Jacobian!
    """
    if ob3d is None or ob2d_ctrl is None or mapper is None:
        return 0
    mw3 = ob3d.matrix_world
    cu2 = ob2d_ctrl.data
    batches = []
    for sp3 in ob3d.data.splines:
        if sp3.type == 'BEZIER':
            bps3 = sp3.bezier_points
            if len(bps3) == 0:
                continue
            mapped = []
            for bp in bps3:
                co_w = mw3 @ bp.co
                hl_w = mw3 @ bp.handle_left
                hr_w = mw3 @ bp.handle_right
                res = mapper.world_3d_point_and_handles_to_sim_2d(
                    co_w, hl_w, hr_w, sim_ox, sim_oy, sim_scale
                )
                if res is not None:
                    co2, hl2, hr2, _, _, _ = res
                    mapped.append((co2, hl2, hr2, bp.handle_left_type, bp.handle_right_type, float(bp.tilt)))
            if len(mapped) != len(bps3):
                return 0
        else:
            pts3 = sp3.points
            if len(pts3) == 0:
                continue
            mapped = []
            for pt in pts3:
                co_w = mw3 @ Vector((pt.co.x, pt.co.y, pt.co.z))
                res = mapper.world_3d_to_sim_2d(co_w, sim_ox, sim_oy, sim_scale)
                if res is not None:
                    sx, sy, _, _, _ = res
                    mapped.append((sx, sy))
            if len(mapped) != len(pts3):
                return 0
        batches.append((sp3, mapped))
    if not batches:
        return 0

    cu2.splines.clear()
    cu2.dimensions = '2D'
    cu2.bevel_depth = 0.0
    ob2d_ctrl.location = (0.0, 0.0, 0.0)
    ob2d_ctrl.rotation_euler = (0.0, 0.0, 0.0)
    ob2d_ctrl.scale = (1.0, 1.0, 1.0)
    ob2d_ctrl.hide_select = False
    ob2d_ctrl.hide_render = True

    n_sp = 0
    for sp3, mapped in batches:
        if sp3.type == 'BEZIER':
            sp2 = cu2.splines.new('BEZIER')
            if len(mapped) > 1:
                sp2.bezier_points.add(len(mapped) - 1)
            for k, (co2, hl2, hr2, hlt, hrt, tilt) in enumerate(mapped):
                bp2 = sp2.bezier_points[k]
                bp2.handle_left_type = 'FREE'
                bp2.handle_right_type = 'FREE'
                bp2.co = co2
                bp2.handle_left = hl2
                bp2.handle_right = hr2
                bp2.tilt = tilt
                # Preserve original handle types (ALIGNED/FREE keep exact projected handles; AUTO/VECTOR stay crisp)
                bp2.handle_left_type = hlt
                bp2.handle_right_type = hrt
            sp2.use_cyclic_u = bool(sp3.use_cyclic_u)
            n_sp += 1
        else:
            sp2 = cu2.splines.new('POLY')
            if len(mapped) > 1:
                sp2.points.add(len(mapped) - 1)
            for k, (sx, sy) in enumerate(mapped):
                sp2.points[k].co = (float(sx), float(sy), 0.0, 1.0)
            sp2.use_cyclic_u = bool(sp3.use_cyclic_u)
            n_sp += 1

    ob2d_ctrl.update_tag()
    return n_sp


def sync_2d_ctrl_to_3d_curve(ob2d_ctrl, ob3d, mapper, sim_ox, sim_oy, sim_scale):
    """
    Mirror 2D control proxy `ob2d_ctrl`'s exact Bézier/Poly vertices + left/right handles & handle types
    1-to-1 back onto the 3D surface curve `ob3d` via exact inverse tangent-space Jacobian!
    """
    if ob2d_ctrl is None or ob3d is None or mapper is None:
        return 0
    mw2 = ob2d_ctrl.matrix_world
    inv_mw3 = ob3d.matrix_world.inverted()
    cu3 = ob3d.data
    batches = []
    for sp2 in ob2d_ctrl.data.splines:
        if sp2.type == 'BEZIER':
            bps2 = sp2.bezier_points
            if len(bps2) == 0:
                continue
            mapped = []
            for bp in bps2:
                co2 = mw2 @ bp.co
                hl2 = mw2 @ bp.handle_left
                hr2 = mw2 @ bp.handle_right
                res = mapper.sim_2d_point_and_handles_to_world_3d(
                    co2, hl2, hr2, sim_ox, sim_oy, sim_scale
                )
                if res is not None:
                    co3, hl3, hr3, _, _ = res
                    mapped.append((
                        inv_mw3 @ co3, inv_mw3 @ hl3, inv_mw3 @ hr3,
                        bp.handle_left_type, bp.handle_right_type, float(bp.tilt),
                    ))
            if len(mapped) != len(bps2):
                return 0
        else:
            pts2 = sp2.points
            if len(pts2) == 0:
                continue
            mapped = []
            for pt in pts2:
                co2 = mw2 @ Vector((pt.co.x, pt.co.y, 0.0))
                res = mapper.sim_2d_to_world_3d(co2.x, co2.y, sim_ox, sim_oy, sim_scale)
                if res is not None:
                    pt3, _, _ = res
                    mapped.append(inv_mw3 @ pt3)
            if len(mapped) != len(pts2):
                return 0
        batches.append((sp2, mapped))
    if not batches:
        return 0

    cu3.splines.clear()
    cu3.dimensions = '3D'

    n_sp = 0
    for sp2, mapped in batches:
        if sp2.type == 'BEZIER':
            sp3 = cu3.splines.new('BEZIER')
            if len(mapped) > 1:
                sp3.bezier_points.add(len(mapped) - 1)
            for k, (co3, hl3, hr3, hlt, hrt, tilt) in enumerate(mapped):
                bp3 = sp3.bezier_points[k]
                bp3.handle_left_type = 'FREE'
                bp3.handle_right_type = 'FREE'
                bp3.co = co3
                bp3.handle_left = hl3
                bp3.handle_right = hr3
                bp3.tilt = tilt
                bp3.handle_left_type = hlt
                bp3.handle_right_type = hrt
            sp3.use_cyclic_u = bool(sp2.use_cyclic_u)
            n_sp += 1
        else:
            sp3 = cu3.splines.new('POLY')
            if len(mapped) > 1:
                sp3.points.add(len(mapped) - 1)
            for k, pt3 in enumerate(mapped):
                sp3.points[k].co = (float(pt3.x), float(pt3.y), float(pt3.z), 1.0)
            sp3.use_cyclic_u = bool(sp2.use_cyclic_u)
            n_sp += 1

    ob3d.update_tag()
    return n_sp


def sync_3d_curve_to_2d_proj(ob3d, ob2d_proj, mapper, sim_ox, sim_oy, sim_scale, ob2d_ctrl=None):
    """
    Generate the exact UV-seam-split 2D display/physics/L4 projection curve `ob2d_proj` from `ob3d`!
    `ob2d_proj` is marked `hide_select = True` so clicking in 2D viewport directly selects `ob2d_ctrl`.
    If `ob2d_ctrl` has segments extending into the Cyan outer buffer (outside the Gold UV island),
    those out-of-island segments are also preserved so outer-buffer 2D baffles still work cleanly!
    """
    if ob3d is None or ob2d_proj is None or mapper is None:
        return 0

    step_3d = max(0.005, mapper.bbox_diag * 0.008)
    max_uv_jump = 0.14 * sim_scale

    cu2d = ob2d_proj.data
    cu2d.splines.clear()
    cu2d.dimensions = '2D'
    cu2d.bevel_depth = 0.011
    ob2d_proj.location = (0.0, 0.0, 0.0)
    ob2d_proj.rotation_euler = (0.0, 0.0, 0.0)
    ob2d_proj.scale = (1.0, 1.0, 1.0)
    ob2d_proj.hide_select = True
    ob2d_proj.hide_render = True

    n_segs_total = 0
    polylines_3d = _sample_3d_curve_splines_world(ob3d, step_world=step_3d, use_raw_data=True)
    for pts3d, is_cyc in polylines_3d:
        chunks = []
        cur = []
        for p3 in pts3d:
            res = mapper.world_3d_to_sim_2d(p3, sim_ox, sim_oy, sim_scale)
            if res is None:
                if len(cur) >= 2:
                    chunks.append(cur)
                cur = []
                continue
            sx, sy, _, _, in_isl = res
            if not in_isl:
                if len(cur) >= 2:
                    chunks.append(cur)
                cur = []
                continue
            if cur:
                d2 = math.hypot(sx - cur[-1][0], sy - cur[-1][1])
                if d2 > max_uv_jump:
                    if len(cur) >= 2:
                        chunks.append(cur)
                    cur = [(sx, sy)]
                    continue
                if d2 < 1e-4:
                    continue
            cur.append((sx, sy))
        if len(cur) >= 2:
            chunks.append(cur)

        for ch in chunks:
            sp2 = cu2d.splines.new('POLY')
            sp2.points.add(len(ch) - 1)
            for k, (sx, sy) in enumerate(ch):
                sp2.points[k].co = (float(sx), float(sy), 0.0, 1.0)
            if is_cyc and len(chunks) == 1 and math.hypot(ch[0][0] - ch[-1][0], ch[0][1] - ch[-1][1]) < max_uv_jump:
                sp2.use_cyclic_u = True
            n_segs_total += 1

    # Preserve any segments of `ob2d_ctrl` deliberately drawn outside the Gold UV frame (Cyan outer buffer)
    if ob2d_ctrl is not None and mapper.bvh_uv is not None:
        inv_s = 1.0 / max(sim_scale, 1e-6)
        for sp_c in ob2d_ctrl.data.splines:
            pts2 = guide_ops._sample_spline_world_2d(ob2d_ctrl, sp_c, step_world=0.025)
            if pts2 is None or len(pts2) < 2:
                continue
            ext_chunks = []
            cur = []
            for px, py in pts2:
                u = (float(px) - sim_ox) * inv_s
                v = (float(py) - sim_oy) * inv_s
                _, _, _, uv_dist = mapper.bvh_uv.find_nearest(Vector((u, v, 0.0)))
                if uv_dist > 0.012:
                    cur.append((float(px), float(py)))
                else:
                    if len(cur) >= 2:
                        ext_chunks.append(cur)
                    cur = []
            if len(cur) >= 2:
                ext_chunks.append(cur)
            for ch in ext_chunks:
                sp2 = cu2d.splines.new('POLY')
                sp2.points.add(len(ch) - 1)
                for k, (sx, sy) in enumerate(ch):
                    sp2.points[k].co = (float(sx), float(sy), 0.0, 1.0)
                n_segs_total += 1

    ob2d_proj.update_tag()
    return n_segs_total


def ensure_unified_guide_pair(sim_col, target_obj, ob3d_name,
                              is_baffle=False, influence=0.75, falloff=0.08, phase_lock=False,
                              bbox_diag=2.0,
                              guide3d_col_name=GUIDE3D_COL_NAME,
                              guide_col_name=guide_ops.GUIDE_COL_NAME,
                              ctrl_2d_prefix=CTRL_2D_PREFIX,
                              synced_2d_prefix=SYNCED_2D_PREFIX,
                              group_uid="",
                              existing_col_3d=None,
                              existing_guide_col=None):
    """Ensure a unified (ob3d, ob2d_ctrl, ob2d_proj) trio exists and shares matching properties."""
    col_3d = get_or_create_3d_guide_col(sim_col, col_name=guide3d_col_name, group_uid=group_uid, existing_col=existing_col_3d)
    guide_col = guide_ops.get_or_create_guide_col(sim_col, col_name=guide_col_name, group_uid=group_uid, existing_col=existing_guide_col)

    if (not ownership.is_owned_by(col_3d, group_uid, "guide3d_col")
            or not ownership.is_owned_by(guide_col, group_uid, "guide_col")):
        return None, None, None
    sources = [o for o in col_3d.objects if ownership.is_owned_by(o, group_uid, "guide_3d")
               and (o.slime2d_guide.drawing_key or o.slime2d_guide.source_3d_name) == ob3d_name]
    if sources:
        trio = (guide_ops.resolve_trio(sources[0], col_3d, guide_col, group_uid)
                if len(sources) == 1 else None)
        return trio or (None, None, None)
    ob3d = get_or_create_3d_guide_curve(
        col_3d, target_obj, ob3d_name,
        is_baffle=is_baffle, influence=influence, falloff=falloff,
        phase_lock=phase_lock, bbox_diag=bbox_diag, group_uid=group_uid,
    )
    if hasattr(ob3d, "slime2d_guide"):
        ob3d.slime2d_guide.is_control_proxy = False
        ob3d.slime2d_guide.source_3d_name = ob3d.name

    ctrl_name = f"{ctrl_2d_prefix}{ob3d.name}"
    proj_name = f"{synced_2d_prefix}{ob3d.name}"

    ob2d_ctrl = guide_ops.get_or_create_guide_curve(
        guide_col, ctrl_name,
        is_baffle=is_baffle, influence=influence, falloff=falloff, phase_lock=phase_lock,
        is_control_proxy=True, source_3d_name=ob3d.name, group_uid=group_uid, role="guide_2d_ctrl",
    )
    ob2d_proj = guide_ops.get_or_create_guide_curve(
        guide_col, proj_name,
        is_baffle=is_baffle, influence=influence, falloff=falloff, phase_lock=phase_lock,
        is_control_proxy=False, source_3d_name=ob3d.name, group_uid=group_uid, role="guide_2d_proj",
    )
    ob2d_proj.hide_select = True
    guide_ops.bind_trio(ob3d, ob2d_ctrl, ob2d_proj, ob3d_name)
    _copy_guide_props(ob3d, ob2d_ctrl, is_control_proxy=True, source_3d_name=ob3d.name)
    _copy_guide_props(ob3d, ob2d_proj, is_control_proxy=False, source_3d_name=ob3d.name)
    return ob3d, ob2d_ctrl, ob2d_proj


def remember_legacy_strokes(cfg):
    """Before the first wall edit, retain pre-upgrade controls with unknown authorship."""
    col, other = cfg.guide3d_col_ref, cfg.guide_col_ref
    if not col or not other:
        return
    for source in col.objects:
        trio = guide_ops.resolve_trio(source, col, other, cfg.group_uid)
        if trio and trio[0] == source:
            ctrl = trio[1]
            if ("_rf_from_2d" not in ctrl and "_rf_from_3d" not in ctrl
                    and ctrl.data.splines and source.data.splines):
                ctrl["_rf_from_2d"] = _guide_stamp(source)


def _guide_stamp(ob):
    data = repr(curve_geometry_fingerprint(ob)).encode()
    return hashlib.blake2s(data, digest_size=16).hexdigest()


def sync_single_3d_to_2d(sim_col, target_obj, ob3d, sim_ox, sim_oy, sim_scale, uv_name=None,
                         guide3d_col_name=GUIDE3D_COL_NAME,
                         guide_col_name=guide_ops.GUIDE_COL_NAME,
                         ctrl_2d_prefix=CTRL_2D_PREFIX,
                         synced_2d_prefix=SYNCED_2D_PREFIX,
                         mapper=None,
                         island_attr_name="is_target_island",
                         group_uid="",
                         existing_col_3d=None,
                         existing_guide_col=None):
    """Sync one 3D curve `ob3d` -> 1:1 2D control proxy `ob2d_ctrl` + exact 2D projection `ob2d_proj`."""
    if target_obj is None or ob3d is None:
        return 0
    if mapper is None:
        mapper = get_cached_mapper(
            target_obj, uv_name=uv_name, island_attr_name=island_attr_name, group_uid=group_uid
        )
    if mapper is None:
        return 0
    trio = guide_ops.resolve_trio(ob3d, existing_col_3d, existing_guide_col, group_uid)
    if not trio or trio[0] != ob3d:
        return 0
    _, ob2d_ctrl, ob2d_proj = trio
    _copy_guide_props(ob3d, ob2d_ctrl, is_control_proxy=True, source_3d_name=ob3d.name)
    _copy_guide_props(ob3d, ob2d_proj, source_3d_name=ob3d.name)
    # Points beyond the island collapse to its boundary in 3D. Preserve
    # authored strokes until the user actually changes the 3D geometry.
    if not ob2d_ctrl.data.splines or ob2d_ctrl.get("_rf_from_2d") != _guide_stamp(ob3d):
        if not sync_3d_curve_to_2d_ctrl(ob3d, ob2d_ctrl, mapper, sim_ox, sim_oy, sim_scale):
            return 0
        ob2d_ctrl.pop("_rf_from_2d", None)
        ob2d_ctrl["_rf_from_3d"] = True
    return sync_3d_curve_to_2d_proj(ob3d, ob2d_proj, mapper, sim_ox, sim_oy, sim_scale, ob2d_ctrl=ob2d_ctrl)


def sync_single_2d_ctrl_to_3d(sim_col, target_obj, ob2d_ctrl, sim_ox, sim_oy, sim_scale, uv_name=None,
                              guide3d_col_name=GUIDE3D_COL_NAME,
                              guide_col_name=guide_ops.GUIDE_COL_NAME,
                              ctrl_2d_prefix=CTRL_2D_PREFIX,
                              synced_2d_prefix=SYNCED_2D_PREFIX,
                              mapper=None,
                              island_attr_name="is_target_island",
                              group_uid="",
                              existing_col_3d=None,
                              existing_guide_col=None):
    """Sync one 2D control proxy `ob2d_ctrl` -> 1:1 3D curve `ob3d` -> exact 2D projection `ob2d_proj`."""
    if target_obj is None or ob2d_ctrl is None:
        return 0
    if mapper is None:
        mapper = get_cached_mapper(
            target_obj, uv_name=uv_name, island_attr_name=island_attr_name, group_uid=group_uid
        )
    if mapper is None:
        return 0

    trio = guide_ops.resolve_trio(ob2d_ctrl, existing_col_3d, existing_guide_col, group_uid)
    if not trio or trio[1] != ob2d_ctrl:
        return 0
    ob3d, _, ob2d_proj = trio
    ob2d_ctrl.slime2d_guide.source_3d_name = ob3d.name
    _copy_guide_props(ob2d_ctrl, ob3d, is_control_proxy=False, source_3d_name=ob3d.name)
    _copy_guide_props(ob2d_ctrl, ob2d_proj, is_control_proxy=False, source_3d_name=ob3d.name)

    if not sync_2d_ctrl_to_3d_curve(ob2d_ctrl, ob3d, mapper, sim_ox, sim_oy, sim_scale):
        return 0
    ob2d_ctrl["_rf_from_2d"] = _guide_stamp(ob3d)
    return sync_3d_curve_to_2d_proj(ob3d, ob2d_proj, mapper, sim_ox, sim_oy, sim_scale, ob2d_ctrl=ob2d_ctrl)


def sync_all_3d_guides_to_2d(sim_col, target_obj, sim_ox, sim_oy, sim_scale, uv_name=None,
                             guide3d_col_name=GUIDE3D_COL_NAME,
                             guide_col_name=guide_ops.GUIDE_COL_NAME,
                             ctrl_2d_prefix=CTRL_2D_PREFIX,
                             synced_2d_prefix=SYNCED_2D_PREFIX,
                             force_rebuild_mapper=True,
                             island_attr_name="is_target_island",
                             group_uid="",
                             existing_col_3d=None,
                             existing_guide_col=None):
    """
    Sync all visible owned 3D surface curves in `guide3d_col_name` to BOTH:
      1) 1-to-1 editable 2D Bézier control proxies (`ctrl_2d_prefix + name`, bevel=0)
      2) Exact UV-seam-split 2D display/physics/L4 projections (`synced_2d_prefix + name`, hide_select=True)
    Returns (n_curves_synced, n_2d_segments_created).
    """
    col_3d, guide_col = existing_col_3d, existing_guide_col
    if target_obj is None or col_3d is None or guide_col is None:
        return 0, 0

    mapper = get_cached_mapper(
        target_obj, uv_name=uv_name, force_rebuild=force_rebuild_mapper,
        island_attr_name=island_attr_name, group_uid=group_uid,
    )
    if mapper is None:
        return -1, 0

    n_curves = 0
    n_segs_total = 0
    for ob3d in list(col_3d.objects):
        if not guide_ops.valid_guide(ob3d, col_3d, group_uid, guide_ops.GUIDE_3D):
            continue
        if ob3d.hide_viewport or ob3d.hide_get() or len(ob3d.data.splines) == 0:
            continue
        if not guide_ops.resolve_trio(ob3d, col_3d, guide_col, group_uid):
            continue
        n_segs_total += sync_single_3d_to_2d(
            sim_col, target_obj, ob3d, sim_ox, sim_oy, sim_scale, uv_name=uv_name,
            guide3d_col_name=guide3d_col_name, guide_col_name=guide_col_name,
            ctrl_2d_prefix=ctrl_2d_prefix, synced_2d_prefix=synced_2d_prefix,
            mapper=mapper, island_attr_name=island_attr_name, group_uid=group_uid,
            existing_col_3d=col_3d, existing_guide_col=guide_col,
        )
        n_curves += 1

    # Missing, hidden or renamed sources are not deletion instructions.
    return n_curves, n_segs_total


def project_3d_spline_to_2d_contour(target_obj, ob3d, spline_idx, sim_ox, sim_oy, sim_scale,
                                    uv_name=None, island_attr_name="is_target_island", group_uid=""):
    """
    Project a single 3D closed contour spline (e.g. drawn directly around a toe/palm pad on the 3D surface)
    into a clean 2D contour array (Mx2 float32) for `pad_ops.append_pad_from_contour`!
    """
    if target_obj is None or ob3d is None or ob3d.type != 'CURVE':
        return None
    if spline_idx < 0 or spline_idx >= len(ob3d.data.splines):
        return None
    mapper = get_cached_mapper(
        target_obj, uv_name=uv_name, island_attr_name=island_attr_name, group_uid=group_uid
    )
    if mapper is None:
        return None

    step_3d = max(0.005, mapper.bbox_diag * 0.008)
    mw = ob3d.matrix_world
    sp = ob3d.data.splines[spline_idx]
    if not sp.use_cyclic_u:
        return None
    pts3d = []
    if sp.type == 'BEZIER':
        bps = sp.bezier_points
        n = len(bps)
        if n < 3:
            return None
        segs = n if sp.use_cyclic_u else (n - 1)
        for i in range(segs):
            b0, b1 = bps[i], bps[(i + 1) % n]
            p0, h0 = mw @ b0.co, mw @ b0.handle_right
            h1, p1 = mw @ b1.handle_left, mw @ b1.co
            chord = (p1 - p0).length + (h0 - p0).length + (p1 - h1).length
            sub = max(4, min(48, int(math.ceil(chord / max(step_3d, 1e-4)))))
            for k in range(sub):
                t = k / sub
                mt = 1.0 - t
                pts3d.append((mt ** 3) * p0 + 3.0 * (mt ** 2) * t * h0 + 3.0 * mt * (t ** 2) * h1 + (t ** 3) * p1)
        if not sp.use_cyclic_u:
            pts3d.append(mw @ bps[-1].co)
    else:
        raw = [mw @ Vector((pt.co.x, pt.co.y, pt.co.z)) for pt in sp.points]
        if len(raw) < 3:
            return None
        for i, p0 in enumerate(raw):
            p1 = raw[(i + 1) % len(raw)]
            sub = max(1, min(24, int(math.ceil((p1 - p0).length / max(step_3d, 1e-4)))))
            for k in range(sub):
                pts3d.append(p0.lerp(p1, k / sub))

    pts2d = []
    max_jump = 0.25 * sim_scale
    for p3 in pts3d:
        res = mapper.world_3d_to_sim_2d(p3, sim_ox, sim_oy, sim_scale)
        if res is None or not res[4]:
            return None
        sx, sy = res[:2]
        if pts2d:
            d = math.hypot(sx - pts2d[-1][0], sy - pts2d[-1][1])
            if d > max_jump:
                return None
            if d < 1e-4:
                continue
        pts2d.append((float(sx), float(sy)))
    if pts2d and math.dist(pts2d[-1], pts2d[0]) > max_jump:
        return None
    if len(pts2d) < 4:
        return None
    return np.array(pts2d, dtype=np.float32)

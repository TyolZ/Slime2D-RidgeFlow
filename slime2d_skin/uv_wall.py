# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D UV Island Detection, Scaled/Inflated 2D Closed-Polygon Walls,
Live GN UV Transfer, and Non-Destructive Shader Bump Injection.
"""
import math
import hashlib
import bpy
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt

from . import ownership, solver_gn

UV_TRANSFER_NG_NAME = "Slime2D_UV_Transfer"
BUMP_SH_GROUP_NAME = "Slime2D_RidgeBump"
DEFAULT_SKIN_MAT_NAME = "Slime2D_Mat_Skin"


def _uv_key(uv, tol=1e-4):
    return (int(round(uv[0] / tol)), int(round(uv[1] / tol)))


def detect_uv_islands(obj, uv_name=None):
    """
    Detect all UV islands on `obj` via true UV-edge connectivity BFS.
    Returns list sorted by UV area descending:
      {index, face_indices, uv_area, uv_bbox, uv_loop (CCW Nx2 float32), has_selected, uv_layer_name}
    """
    if obj is None or obj.type != 'MESH':
        raise ValueError("请选择一个有效的网格对象 (Mesh)。")

    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        uv_layer = bm.loops.layers.uv.get(uv_name) if uv_name else bm.loops.layers.uv.active
        if uv_layer is None:
            raise ValueError(f"对象 '{obj.name}' 没有可用的 UV 贴图，请先展开 UV。")
        layer_name = uv_layer.name

        edge_uv_faces = {}
        for f in bm.faces:
            for loop in f.loops:
                l_next = loop.link_loop_next
                k0 = _uv_key(loop[uv_layer].uv)
                k1 = _uv_key(l_next[uv_layer].uv)
                ek = (loop.edge.index, min(k0, k1), max(k0, k1))
                edge_uv_faces.setdefault(ek, []).append(f.index)

        adj = {f.index: set() for f in bm.faces}
        for faces_list in edge_uv_faces.values():
            if len(faces_list) > 1:
                for a in faces_list:
                    for b in faces_list:
                        if a != b:
                            adj[a].add(b)

        visited = set()
        islands = []
        for f in bm.faces:
            if f.index in visited:
                continue
            stack = [f.index]
            visited.add(f.index)
            comp = []
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for nb in adj[cur]:
                    if nb not in visited:
                        visited.add(nb)
                        stack.append(nb)

            uv_area = 0.0
            has_sel = False
            half_edge_counts = {}
            uv_coords_map = {}

            for fi in comp:
                face = bm.faces[fi]
                if face.select:
                    has_sel = True
                uvs = [tuple(l[uv_layer].uv) for l in face.loops]
                n = len(uvs)
                for i in range(n):
                    u0, v0 = uvs[i]
                    u1, v1 = uvs[(i + 1) % n]
                    uv_area += 0.5 * (u0 * v1 - v0 * u1)
                    k0 = _uv_key((u0, v0))
                    k1 = _uv_key((u1, v1))
                    uv_coords_map[k0] = (u0, v0)
                    uv_coords_map[k1] = (u1, v1)
                    if k0 == k1:
                        continue
                    undir = (min(k0, k1), max(k0, k1))
                    half_edge_counts[undir] = half_edge_counts.get(undir, 0) + 1

            b_adj = {}
            for (k0, k1), cnt in half_edge_counts.items():
                if cnt == 1:
                    b_adj.setdefault(k0, []).append(k1)
                    b_adj.setdefault(k1, []).append(k0)

            b_vis = set()
            best_loop = None
            best_area = -1.0
            for start in b_adj:
                if start in b_vis:
                    continue
                lp = []
                cur = start
                prev = None
                while cur not in b_vis:
                    b_vis.add(cur)
                    lp.append(uv_coords_map[cur])
                    nxt = None
                    for nb in b_adj[cur]:
                        if nb != prev and nb not in b_vis:
                            nxt = nb
                            break
                    if nxt is None:
                        break
                    prev, cur = cur, nxt
                if len(lp) >= 3:
                    arr = np.array(lp, dtype=np.float32)
                    signed_a = 0.5 * float(np.sum(arr[:, 0] * np.roll(arr[:, 1], -1) - arr[:, 1] * np.roll(arr[:, 0], -1)))
                    if abs(signed_a) > best_area:
                        best_area = abs(signed_a)
                        best_loop = arr if signed_a > 0 else arr[::-1].copy()

            if best_loop is not None:
                islands.append({
                    "face_indices": comp,
                    "uv_area": abs(uv_area),
                    "uv_bbox": (
                        float(best_loop[:, 0].min()), float(best_loop[:, 0].max()),
                        float(best_loop[:, 1].min()), float(best_loop[:, 1].max()),
                    ),
                    "uv_loop": best_loop,
                    "has_selected": has_sel,
                    "uv_layer_name": layer_name,
                })

    finally:
        bm.free()
    islands.sort(key=lambda d: -d["uv_area"])
    for idx, isl in enumerate(islands):
        isl["index"] = idx
    return islands


def _simplify_collinear_2d(poly_xy, tol=1e-4):
    """Remove redundant collinear vertices along straight UV polygon edges while preserving all corners & curves."""
    pts = [tuple(p) for p in poly_xy]
    changed = True
    while changed and len(pts) > 3:
        changed = False
        nxt_pts = []
        n = len(pts)
        for i in range(n):
            p0 = pts[(i - 1) % n]
            p1 = pts[i]
            p2 = pts[(i + 1) % n]
            dx1, dy1 = p1[0] - p0[0], p1[1] - p0[1]
            dx2, dy2 = p2[0] - p1[0], p2[1] - p1[1]
            l1 = math.hypot(dx1, dy1)
            l2 = math.hypot(dx2, dy2)
            if l1 < 1e-6 or l2 < 1e-6:
                changed = True
                continue
            # Perpendicular height of p1 from segment p0->p2
            dx, dy = p2[0] - p0[0], p2[1] - p0[1]
            l = math.hypot(dx, dy)
            if l < 1e-6:
                changed = True
                continue
            perp = abs((p1[0] - p0[0]) * dy - (p1[1] - p0[1]) * dx) / l
            dot = (dx1 * dx2 + dy1 * dy2) / (l1 * l2)
            if perp < tol and dot > 0.999:
                changed = True
                continue
            nxt_pts.append(p1)
        if len(nxt_pts) >= 3:
            pts = nxt_pts
        else:
            break
    return np.array(pts, dtype=np.float32)


def _has_self_intersection_2d(poly_xy):
    """Fast check for any non-adjacent edge intersections in a closed 2D polygon."""
    n = len(poly_xy)
    if n < 4:
        return False
    # Sweep bounding boxes on the long axis. Only test edges whose ranges overlap.
    p = np.asarray(poly_xy, dtype=np.float64)
    if np.ptp(p[:, 1]) > np.ptp(p[:, 0]):
        p = p[:, ::-1]
    q = np.roll(p, -1, axis=0)
    low, high = np.minimum(p, q), np.maximum(p, q)
    order = np.argsort(low[:, 0])
    # In sorted order each edge can only intersect later edges before its
    # right endpoint. Compact these runs into bounded batches of candidate pairs.
    starts = np.arange(1, n+1)
    ends = np.searchsorted(low[order, 0], high[order, 0], side="right")
    offsets = np.cumsum(np.maximum(ends - starts, 0))

    def ccw(a, b, c):
        return (c[:, 1]-a[:, 1]) * (b[:, 0]-a[:, 0]) > (b[:, 1]-a[:, 1]) * (c[:, 0]-a[:, 0])

    total = int(offsets[-1])
    for lo in range(0, total, 65536):
        ids = np.arange(lo, min(total, lo+65536))
        row = np.searchsorted(offsets, ids, side="right")
        i, j = order[row], order[ends[row] + ids - offsets[row]]
        diff = np.abs(i-j)
        keep = ((diff > 1) & (diff < n-1) & (high[j, 1] >= low[i, 1])
                & (high[i, 1] >= low[j, 1]))
        if not np.any(keep):
            continue
        i, j = i[keep], j[keep]
        a, b, c, d = p[i], q[i], p[j], q[j]
        if np.any((ccw(a, c, d) != ccw(b, c, d)) & (ccw(a, b, c) != ccw(a, b, d))):
            return True
    return False


def _dilate_polygon_sdf_2d(poly_xy, inflate, grid_res=180):
    """
    Guaranteed non-self-intersecting 2D offset via signed distance field + marching squares.
    Used automatically whenever raw miter inflation would self-intersect on jagged high-poly UV islands.
    """
    xmin, xmax = float(poly_xy[:, 0].min()), float(poly_xy[:, 0].max())
    ymin, ymax = float(poly_xy[:, 1].min()), float(poly_xy[:, 1].max())
    pad = abs(inflate) * 2.2 + max(xmax - xmin, ymax - ymin) * 0.08
    x0, x1 = xmin - pad, xmax + pad
    y0, y1 = ymin - pad, ymax + pad
    xs = np.linspace(x0, x1, grid_res, dtype=np.float32)
    ys = np.linspace(y0, y1, grid_res, dtype=np.float32)
    gx, gy = np.meshgrid(xs, ys)

    ax = poly_xy[:, 0]; ay = poly_xy[:, 1]
    bx = np.roll(ax, -1); by = np.roll(ay, -1)
    dx = bx - ax; dy = by - ay
    len2 = np.maximum(dx * dx + dy * dy, 1e-12)

    min_d2 = np.full(gx.shape, 1e12, dtype=np.float32)
    inside = np.zeros(gx.shape, dtype=bool)
    for k in range(len(ax)):
        px = gx - ax[k]; py = gy - ay[k]
        t = np.clip((px * dx[k] + py * dy[k]) / len2[k], 0.0, 1.0)
        ex = px - t * dx[k]; ey = py - t * dy[k]
        np.minimum(min_d2, ex * ex + ey * ey, out=min_d2)
        y_a, y_b = ay[k], by[k]
        if y_a != y_b:
            cond = (y_a > gy) != (y_b > gy)
            x_int = (bx[k] - ax[k]) * (gy - y_a) / (y_b - y_a) + ax[k]
            inside ^= cond & (gx < x_int)

    dist = np.sqrt(min_d2)
    # Signed distance: negative inside, positive outside; zero-level at sdf = inflate
    sdf = np.where(inside, -dist, dist) - float(inflate)

    # Marching squares segment extraction on zero crossing (sdf < 0 is inside)
    H, W = sdf.shape
    dx_cell = (x1 - x0) / (W - 1)
    dy_cell = (y1 - y0) / (H - 1)

    def _interp(v0, v1, c0, c1):
        dv = v1 - v0
        t = 0.5 if abs(dv) < 1e-12 else max(0.0, min(1.0, -v0 / dv))
        return c0 + t * (c1 - c0)

    # Quantized edge midpoint keys to chain segments into closed loops
    adj = {}
    pts_map = {}

    def _edge_pt(r, c, edge_id):
        if edge_id == 0:  # bottom: (r, c) -> (r, c+1)
            key = (0, r, c)
            if key not in pts_map:
                pts_map[key] = (_interp(sdf[r, c], sdf[r, c + 1], x0 + c * dx_cell, x0 + (c + 1) * dx_cell),
                                y0 + r * dy_cell)
            return key
        elif edge_id == 1:  # right: (r, c+1) -> (r+1, c+1)
            key = (1, r, c + 1)
            if key not in pts_map:
                pts_map[key] = (x0 + (c + 1) * dx_cell,
                                _interp(sdf[r, c + 1], sdf[r + 1, c + 1], y0 + r * dy_cell, y0 + (r + 1) * dy_cell))
            return key
        elif edge_id == 2:  # top: (r+1, c) -> (r+1, c+1)
            key = (0, r + 1, c)
            if key not in pts_map:
                pts_map[key] = (_interp(sdf[r + 1, c], sdf[r + 1, c + 1], x0 + c * dx_cell, x0 + (c + 1) * dx_cell),
                                y0 + (r + 1) * dy_cell)
            return key
        else:  # left: (r, c) -> (r+1, c)
            key = (1, r, c)
            if key not in pts_map:
                pts_map[key] = (x0 + c * dx_cell,
                                _interp(sdf[r, c], sdf[r + 1, c], y0 + r * dy_cell, y0 + (r + 1) * dy_cell))
            return key

    # Standard marching squares lookup (bits: 0=BL, 1=BR, 2=TR, 3=TL where sdf < 0)
    MS_TABLE = {
        1: [(3, 0)], 2: [(0, 1)], 3: [(3, 1)], 4: [(1, 2)],
        5: [(3, 0), (1, 2)], 6: [(0, 2)], 7: [(3, 2)], 8: [(2, 3)],
        9: [(2, 0)], 10: [(0, 1), (2, 3)], 11: [(2, 1)], 12: [(1, 3)],
        13: [(1, 0)], 14: [(0, 3)],
    }

    inside_grid = sdf < 0.0
    code_grid = (inside_grid[:-1, :-1].astype(np.int32)
                 | (inside_grid[:-1, 1:].astype(np.int32) << 1)
                 | (inside_grid[1:, 1:].astype(np.int32) << 2)
                 | (inside_grid[1:, :-1].astype(np.int32) << 3))
    rs, cs = np.where((code_grid > 0) & (code_grid < 15))
    for r, c in zip(rs.tolist(), cs.tolist()):
        for e0, e1 in MS_TABLE[int(code_grid[r, c])]:
            k0 = _edge_pt(r, c, e0)
            k1 = _edge_pt(r, c, e1)
            adj.setdefault(k0, []).append(k1)
            adj.setdefault(k1, []).append(k0)

    vis = set()
    best_loop = None
    best_area = -1.0
    for start in adj:
        if start in vis:
            continue
        lp = []
        cur = start
        prev = None
        while cur not in vis:
            vis.add(cur)
            lp.append(pts_map[cur])
            nxt = next((nb for nb in adj[cur] if nb != prev and nb not in vis), None)
            if nxt is None:
                break
            prev, cur = cur, nxt
        if len(lp) >= 4:
            arr = np.array(lp, dtype=np.float32)
            sa = 0.5 * float(np.sum(arr[:, 0] * np.roll(arr[:, 1], -1) - arr[:, 1] * np.roll(arr[:, 0], -1)))
            if abs(sa) > best_area:
                best_area = abs(sa)
                best_loop = arr if sa > 0 else arr[::-1].copy()

    if best_loop is None:
        return poly_xy
    # Light collinear / micro-segment decimation for clean ribbon & fast CDT
    tol = max(1e-4, 0.0025 * max(xmax - xmin, ymax - ymin))
    return _simplify_collinear_2d(best_loop, tol=tol)


def expand_polygon_2d(poly_xy, scale=1.25, inflate=0.04):
    """
    Scale closed CCW 2D polygon around area centroid and offset outward.
    Automatically detects self-intersections on jagged high-poly UV contours and
    falls back to 2D SDF dilation to reduce self-intersection.
    """
    poly_xy = _simplify_collinear_2d(poly_xy, tol=1e-4)
    x = poly_xy[:, 0]
    y = poly_xy[:, 1]
    x_n = np.roll(x, -1)
    y_n = np.roll(y, -1)
    cross = x * y_n - y * x_n
    area = 0.5 * float(np.sum(cross))
    if abs(area) > 1e-8:
        cx = float(np.sum((x + x_n) * cross)) / (6.0 * area)
        cy = float(np.sum((y + y_n) * cross)) / (6.0 * area)
    else:
        cx, cy = float(x.mean()), float(y.mean())

    p = np.column_stack([cx + scale * (x - cx), cy + scale * (y - cy)]).astype(np.float32)

    if abs(inflate) > 1e-5:
        n = len(p)
        out = p.copy()
        for i in range(n):
            p_prev = p[(i - 1) % n]
            p_cur = p[i]
            p_next = p[(i + 1) % n]
            e1 = p_cur - p_prev
            e2 = p_next - p_cur
            l1 = math.hypot(e1[0], e1[1])
            l2 = math.hypot(e2[0], e2[1])
            if l1 < 1e-7 or l2 < 1e-7:
                continue
            n1 = np.array([e1[1] / l1, -e1[0] / l1], dtype=np.float32)
            n2 = np.array([e2[1] / l2, -e2[0] / l2], dtype=np.float32)
            bis = n1 + n2
            bl = math.hypot(bis[0], bis[1])
            if bl < 1e-5:
                bis = n1
            else:
                bis /= bl
                denom = max(float(np.dot(bis, n1)), 0.55)
                bis /= denom
            out[i] = p_cur + inflate * bis
        if _has_self_intersection_2d(out):
            p = _dilate_polygon_sdf_2d(p, inflate=inflate)
        else:
            p = out
    return p


def _build_filled_polygon_mesh(col, name, poly_xy, z=0.0, group_uid="", role="wall_exp", existing_ob=None):
    old = existing_ob if (existing_ob is not None and ownership.is_datablock_valid(existing_ob, bpy.data.objects)) else bpy.data.objects.get(name)
    if old is not None and (not group_uid or ownership.is_owned_by(old, group_uid, role=role)):
        ownership.safe_remove_object(old, group_uid, owned_cols={col}, allowed_roles=role)

    final_name = ownership.pick_unique_name(bpy.data.objects, name, group_uid) if group_uid else name
    me_name = ownership.pick_unique_name(bpy.data.meshes, final_name, group_uid) if group_uid else final_name
    me = bpy.data.meshes.new(me_name)
    ob = bpy.data.objects.new(final_name, me)
    if group_uid:
        ownership.tag_owned(me, group_uid, f"{role}_data")
        ownership.tag_owned(ob, group_uid, role)
    col.objects.link(ob)
    ownership.register_instance(col, ob)

    bm = bmesh.new()
    try:
        clean_xy = _simplify_collinear_2d(poly_xy, tol=1e-4)
        n = len(clean_xy)
        pts_2d = [Vector((float(px), float(py))) for px, py in clean_xy]
        edges_2d = [(i, (i + 1) % n) for i in range(n)]
        # Exact Constrained Delaunay Triangulation (output_type=3 = valid faces inside constraints):
        # Unlike a single high-vertex concave N-gon, CDT reduces sliver triangles and
        # interior gaps in proximity queries on concave UV islands.
        verts_out, _, faces_out, _, _, _ = delaunay_2d_cdt(pts_2d, edges_2d, [list(range(n))], 3, 1e-6)
        if faces_out:
            bvs = [bm.verts.new(Vector((float(v.x), float(v.y), z))) for v in verts_out]
            for f_idx in faces_out:
                try:
                    bm.faces.new([bvs[i] for i in f_idx])
                except ValueError:
                    pass
        else:
            verts = [bm.verts.new(Vector((float(px), float(py), z))) for px, py in clean_xy]
            bm.faces.new(verts)
        bm.normal_update()
        bm.to_mesh(me)
    finally:
        bm.free()
    me.update()

    # Keep collision mesh hidden in viewport so internal CDT diagonals never clutter the view
    # (cyan outline ribbon displays the exact border, while GeometryNodeObjectInfo still reads it!)
    ob.display_type = 'WIRE'
    ob.hide_set(True)
    ob.hide_render = True
    return ob


def _outline_rings_2d(poly_xy, width):
    """Keep both sides of a display stroke paired to one common path."""
    points = np.asarray(poly_xy, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or len(points) < 3:
        raise ValueError("UV 参考框需要至少三个二维点。")
    # Keep just one copy of repeated or explicitly closed endpoints.
    points = points[np.r_[True, np.linalg.norm(np.diff(points, axis=0), axis=1) > 1e-6]]
    if len(points) > 1 and math.dist(points[0], points[-1]) <= 1e-6:
        points = points[:-1]
    points = _simplify_collinear_2d(points, tol=1e-4).astype(np.float64)
    radius = 0.5 * float(width)
    if len(points) < 3 or not np.isfinite(points).all() or not (0.0 < radius < math.inf):
        raise ValueError("无效的 UV 参考框轮廓或宽度。")

    # Merge only sub-stroke fragments from marching squares, on the display copy.
    if len(points) > 3 and np.ptp(points, axis=0).max() > radius * 4:
        keep = [points[0]]
        for point in points[1:]:
            if math.dist(point, keep[-1]) >= radius * 0.45:
                keep.append(point)
        if len(keep) > 3 and math.dist(keep[-1], keep[0]) < radius * 0.45:
            keep.pop()
        if len(keep) >= 3:
            points = np.asarray(keep)

    edges = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(edges, axis=1)
    if np.any(lengths < 1e-10):
        raise ValueError("UV 参考框有重合的相邻点。")
    tangent = edges / lengths[:, None]
    normals = np.column_stack((tangent[:, 1], -tangent[:, 0]))
    join = np.roll(normals, 1, axis=0) + normals
    size = np.linalg.norm(join, axis=1)
    straight_back = size < 1e-8
    join[straight_back] = normals[straight_back]
    join[~straight_back] /= size[~straight_back, None]
    # Limit sharp miters and keep the two ends of a short edge from folding over.
    dot = np.sum(join * normals, axis=1)
    offset = join * (radius / np.maximum(dot, 0.55))[:, None]
    # The endpoint offsets span each quad. Cap their turn relative to its length
    # so all four corners face the same way even at a tight concave notch.
    def cross(a, b):
        return a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]

    end = np.roll(offset, -1, axis=0)
    turn = np.maximum(np.abs(cross(offset, end)), 1e-20)
    start_limit = np.abs(cross(end, edges)) / turn
    end_limit = np.abs(cross(offset, edges)) / turn
    limit = np.minimum(start_limit, np.roll(end_limit, 1))
    offset *= np.minimum(1.0, 0.90 * limit)[:, None]
    return (points - offset).astype(np.float32), (points + offset).astype(np.float32)


def _build_outline_ribbon(col, name, poly_xy, width=0.018, z=0.012, color=(1.0, 0.72, 0.12, 1.0),
                          group_uid="", role="wall_orig", existing_ob=None):
    # Do not offset these paths separately via the collision SDF. Resampling
    # either side can change both its first point and its vertex count.
    inner, outer = _outline_rings_2d(poly_xy, width)
    old = existing_ob if (existing_ob is not None and ownership.is_datablock_valid(existing_ob, bpy.data.objects)) else bpy.data.objects.get(name)
    if old is not None and (not group_uid or ownership.is_owned_by(old, group_uid, role=role)):
        ownership.safe_remove_object(old, group_uid, owned_cols={col}, allowed_roles=role)

    final_name = ownership.pick_unique_name(bpy.data.objects, name, group_uid) if group_uid else name
    me_name = ownership.pick_unique_name(bpy.data.meshes, final_name, group_uid) if group_uid else final_name
    me = bpy.data.meshes.new(me_name)
    ob = bpy.data.objects.new(final_name, me)
    if group_uid:
        ownership.tag_owned(me, group_uid, f"{role}_data")
        ownership.tag_owned(ob, group_uid, role)
    col.objects.link(ob)
    ownership.register_instance(col, ob)

    bm = bmesh.new()
    try:
        n = len(inner)
        vi = [bm.verts.new(Vector((float(px), float(py), z))) for px, py in inner]
        vo = [bm.verts.new(Vector((float(px), float(py), z))) for px, py in outer]
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((vi[i], vo[i], vo[j], vi[j]))
        bm.normal_update()
        bm.to_mesh(me)
    finally:
        bm.free()
    me.update()

    mat_name = f"Slime2D_Mat_{name}"
    mat = next((m for m in bpy.data.materials if not m.library
                and ownership.is_owned_by(m, group_uid, role + "_display")), None)
    if mat:
        ob.data.materials.append(mat)
        ob.hide_render = True
        return ob
    mat = ownership.new_node_material(mat_name)
    ownership.tag_owned(mat, group_uid, role + "_display")
    bsdf = next((n for n in mat.node_tree.nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled'), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = color
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = color
            bsdf.inputs["Emission Strength"].default_value = 0.85
    ob.data.materials.append(mat)
    ob.hide_render = True
    return ob


def build_uv_walls(col, target_obj, island_idx, wall_scale, wall_inflate,
                   sim_ox, sim_oy, sim_scale,
                   wall_exp_name="Slime2D_外扩碰撞墙",
                   wall_orig_name="Slime2D_原UV参考框",
                   wall_exp_rib_name="Slime2D_外扩参考框",
                   uv_frame_name="Slime2D_UV01画布框",
                   uv_name=None,
                   island_attr_name="is_target_island",
                   group_uid="",
                   existing_refs=None,
                   out_refs=None, islands=None):
    """
    Extract `island_idx` from `target_obj`, mark per-group isolated `island_attr_name` FACE attribute,
    and build the original UV reference + expanded 2D SDF collision wall.
    """
    if islands is None:
        islands = detect_uv_islands(target_obj, uv_name=uv_name)
    if not islands:
        raise RuntimeError(f"在 '{target_obj.name}' 上未检测到任何有效 UV 岛。")

    if not 0 <= island_idx < len(islands):
        raise ValueError("UV 岛编号超出当前网格范围。")
    isl = islands[island_idx]

    me = target_obj.data
    attr_name = island_attr_name or "is_target_island"
    attr = me.attributes.get(attr_name)
    if attr is not None and not ownership.owns_mask(me, attr_name, group_uid):
        raise ValueError("UV 遮罩名称冲突，已保留原有属性。")
    if attr is None:
        attr = me.attributes.new(attr_name, 'FLOAT', 'FACE')
        me[ownership.mask_key(attr_name)] = group_uid
    sel_set = set(isl["face_indices"])
    attr.data.foreach_set("value", [1.0 if i in sel_set else 0.0 for i in range(len(me.polygons))])
    me.update()

    uv_loop = isl["uv_loop"]
    orig_sim = np.column_stack([
        sim_ox + uv_loop[:, 0] * sim_scale,
        sim_oy + uv_loop[:, 1] * sim_scale,
    ]).astype(np.float32)

    exp_sim = expand_polygon_2d(orig_sim, scale=wall_scale, inflate=wall_inflate)
    ex = existing_refs or {}

    ob_orig = _build_outline_ribbon(
        col, wall_orig_name, orig_sim, width=0.018, z=0.014, color=(1.0, 0.72, 0.10, 1.0),
        group_uid=group_uid, role="wall_orig", existing_ob=ex.get("wall_orig"),
    )
    ob_wall = _build_filled_polygon_mesh(
        col, wall_exp_name, exp_sim, z=0.0,
        group_uid=group_uid, role="wall_exp", existing_ob=ex.get("wall_exp"),
    )
    ob_exp_rib = _build_outline_ribbon(
        col, wall_exp_rib_name, exp_sim, width=0.020, z=0.010, color=(0.15, 0.85, 1.0, 1.0),
        group_uid=group_uid, role="wall_exp_rib", existing_ob=ex.get("wall_exp_rib"),
    )

    uv_box = np.array([
        [sim_ox, sim_oy],
        [sim_ox + sim_scale, sim_oy],
        [sim_ox + sim_scale, sim_oy + sim_scale],
        [sim_ox, sim_oy + sim_scale],
    ], dtype=np.float32)
    ob_uv_frame = _build_outline_ribbon(
        col, uv_frame_name, uv_box, width=0.012, z=-0.005, color=(0.45, 0.45, 0.48, 1.0),
        group_uid=group_uid, role="uv_frame", existing_ob=ex.get("uv_frame"),
    )

    if out_refs is not None:
        out_refs["wall_orig"] = ob_orig
        out_refs["wall_exp"] = ob_wall
        out_refs["wall_exp_rib"] = ob_exp_rib
        out_refs["uv_frame"] = ob_uv_frame

    return isl, len(islands), orig_sim, exp_sim, ob_wall, ob_orig


NODE_ROLE_KEY = ownership.NODE_ROLE_KEY
L4_TEX_LABELS = ownership.L4_TEX_LABELS
find_bump_group_l4_tex_node = ownership.find_bump_group_l4_tex_node
is_verified_bump_sh_ng = ownership.is_verified_bump_sh_ng


def resolve_owned_uv_transfer_modifier(target_obj, group_uid="", uvt_ng=None, expected_mod_name="",
                                       allow_uid_fallback=False):
    """
    Strictly locate the Geometry Nodes UV_Transfer modifier owned by this group on `target_obj`.
    Returns `(modifier_or_None, status)` where `status` is one of:
      - `'EXACT'`                : unique match by direct `m.node_group == uvt_ng` reference
      - `'OWNED_FALLBACK'`       : unique match by `(group_uid, 'uv_transfer_ng')` ONLY if `allow_uid_fallback=True`
      - `'UNVERIFIED_CANDIDATE'` : `uvt_ng` direct ref is missing/deleted, and candidate(s) only match via
                                   inherited UID/role (e.g. user-copied node group!) -> REFUSE auto-deletion!
      - `'AMBIGUOUS'`            : multiple candidate modifiers exist and cannot be uniquely disambiguated
      - `'NOT_FOUND'`            : no owned UV_Transfer modifier on `target_obj`

    CRITICAL (Conservative Ownership Policy):
      - Check modifier references as well as names.
      - Preserve user copies that inherited UID and role properties.
        when the group's direct `uvt_ng` reference is missing/purged!
    """
    if target_obj is None or not ownership.is_datablock_valid(target_obj, bpy.data.objects):
        return None, 'NOT_FOUND'

    has_valid_ref = (uvt_ng is not None and ownership.is_datablock_valid(uvt_ng, bpy.data.node_groups))
    if has_valid_ref:
        exact = [m for m in target_obj.modifiers if m.type == 'NODES' and m.node_group == uvt_ng]
        if len(exact) == 1:
            return exact[0], 'EXACT'
        if len(exact) > 1:
            if expected_mod_name:
                by_name = [m for m in exact if m.name == expected_mod_name]
                if len(by_name) == 1:
                    return by_name[0], 'EXACT'
            return None, 'AMBIGUOUS'
        # Direct ref is valid and known, yet no modifier on target_obj uses it -> do NOT fall back
        # to UID-matching a user-duplicated node group copy!
        return None, 'NOT_FOUND'

    if group_uid:
        owned = [
            m for m in target_obj.modifiers
            if m.type == 'NODES' and m.node_group is not None
            and ownership.is_owned_by(m.node_group, group_uid, role="uv_transfer_ng")
        ]
        if owned:
            if not allow_uid_fallback:
                return None, 'UNVERIFIED_CANDIDATE'
            if len(owned) == 1:
                return owned[0], 'OWNED_FALLBACK'
            if expected_mod_name:
                by_name = [m for m in owned if m.name == expected_mod_name]
                if len(by_name) == 1:
                    return by_name[0], 'OWNED_FALLBACK'
            return None, 'AMBIGUOUS'

    return None, 'NOT_FOUND'


def find_owned_uv_transfer_modifier(target_obj, group_uid="", uvt_ng=None, expected_mod_name="",
                                    allow_uid_fallback=False):
    """Convenience wrapper returning the uniquely matched owned UV_Transfer modifier or None."""
    mod, _ = resolve_owned_uv_transfer_modifier(
        target_obj, group_uid=group_uid, uvt_ng=uvt_ng, expected_mod_name=expected_mod_name,
        allow_uid_fallback=allow_uid_fallback,
    )
    return mod


def _pick_unique_modifier_name(target_obj, base_name, group_uid=""):
    if target_obj.modifiers.get(base_name) is None:
        return base_name
    tag = (group_uid or "u")[:6]
    cand = f"{base_name}_{tag}"
    idx = 2
    while target_obj.modifiers.get(cand) is not None:
        cand = f"{base_name}_{tag}_{idx}"
        idx += 1
    return cand


def attach_uv_transfer_modifier(target_obj, slime_ob, sim_ox, sim_oy, sim_scale,
                                preview_subdiv=2, uv_map_name=None,
                                uv_transfer_ng_name=UV_TRANSFER_NG_NAME,
                                uv_transfer_mod_name=UV_TRANSFER_NG_NAME,
                                phi_attr_name="slime_phi",
                                group_uid="",
                                existing_ng=None):
    """Attach (or rebuild) non-destructive per-group UV transfer GN modifier on `target_obj`.
    NOTE: Always reads internal `"slime_phi"` from `slime_ob` (2D solver mesh), while writing
    per-group isolated `phi_attr_name` onto `target_obj` corners!
    """
    if not uv_map_name:
        uv_map_name = target_obj.data.uv_layers.active.name if target_obj.data.uv_layers.active else "UVMap"

    ng = bpy.data.node_groups.new(uv_transfer_ng_name, "GeometryNodeTree")
    ng.is_modifier = True
    if group_uid:
        ownership.tag_owned(ng, group_uid, "uv_transfer_ng")
    nodes, links = ng.nodes, ng.links
    iface = ng.interface
    iface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    iface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')

    def add_in(name, stype, default=None, min_v=None, max_v=None):
        s = iface.new_socket(name, in_out='INPUT', socket_type=stype)
        if default is not None:
            s.default_value = default
        if min_v is not None:
            s.min_value = min_v
        if max_v is not None:
            s.max_value = max_v
        return s

    add_in("Source Slime", 'NodeSocketObject', slime_ob)
    add_in("Sim Origin X", 'NodeSocketFloat', float(sim_ox))
    add_in("Sim Origin Y", 'NodeSocketFloat', float(sim_oy))
    add_in("Sim Scale", 'NodeSocketFloat', float(sim_scale))
    add_in("Preview Subdiv", 'NodeSocketInt', int(preview_subdiv), 0, 7)

    gin = nodes.new("NodeGroupInput"); gin.location = (-1100, 0)
    gout = nodes.new("NodeGroupOutput"); gout.location = (700, 0)

    subdiv = nodes.new("GeometryNodeSubdivideMesh"); subdiv.location = (-860, 0)
    links.new(gin.outputs["Geometry"], subdiv.inputs[0])
    links.new(gin.outputs["Preview Subdiv"], subdiv.inputs[1])

    uv_in = nodes.new("GeometryNodeInputNamedAttribute"); uv_in.location = (-700, -240)
    uv_in.data_type = 'FLOAT_VECTOR'
    uv_in.inputs[0].default_value = uv_map_name

    sep = nodes.new("ShaderNodeSeparateXYZ"); sep.location = (-500, -240)
    links.new(uv_in.outputs[0], sep.inputs[0])

    mx = nodes.new("ShaderNodeMath"); mx.operation = 'MULTIPLY_ADD'; mx.location = (-300, -180)
    links.new(sep.outputs[0], mx.inputs[0])
    links.new(gin.outputs["Sim Scale"], mx.inputs[1])
    links.new(gin.outputs["Sim Origin X"], mx.inputs[2])

    my = nodes.new("ShaderNodeMath"); my.operation = 'MULTIPLY_ADD'; my.location = (-300, -360)
    links.new(sep.outputs[1], my.inputs[0])
    links.new(gin.outputs["Sim Scale"], my.inputs[1])
    links.new(gin.outputs["Sim Origin Y"], my.inputs[2])

    comb = nodes.new("ShaderNodeCombineXYZ"); comb.location = (-100, -260)
    links.new(mx.outputs[0], comb.inputs[0])
    links.new(my.outputs[0], comb.inputs[1])
    comb.inputs[2].default_value = 0.0

    oi = nodes.new("GeometryNodeObjectInfo"); oi.location = (-400, 220)
    oi.transform_space = 'ORIGINAL'
    links.new(gin.outputs["Source Slime"], oi.inputs[0])

    phi_attr = nodes.new("GeometryNodeInputNamedAttribute"); phi_attr.location = (-200, 340)
    phi_attr.data_type = 'FLOAT'
    phi_attr.inputs[0].default_value = "slime_phi"

    sns = nodes.new("GeometryNodeSampleNearestSurface"); sns.location = (100, 180)
    sns.data_type = 'FLOAT'
    links.new(oi.outputs[4], sns.inputs[0])
    links.new(phi_attr.outputs[0], sns.inputs[1])
    links.new(comb.outputs[0], sns.inputs[3])

    prox = nodes.new("GeometryNodeProximity"); prox.location = (100, -120)
    prox.target_element = 'FACES'
    links.new(oi.outputs[4], prox.inputs[0])
    links.new(comb.outputs[0], prox.inputs[2])

    sub = nodes.new("ShaderNodeMath"); sub.operation = 'SUBTRACT'; sub.location = (300, 60)
    links.new(sns.outputs[0], sub.inputs[0])
    links.new(prox.outputs[1], sub.inputs[1])

    store = nodes.new("GeometryNodeStoreNamedAttribute"); store.location = (480, 0)
    store.data_type = 'FLOAT'
    store.domain = 'CORNER'
    store.inputs[2].default_value = phi_attr_name or "slime_phi"
    links.new(subdiv.outputs[0], store.inputs[0])
    links.new(sub.outputs[0], store.inputs[3])
    links.new(store.outputs[0], gout.inputs[0])

    # Strictly remove ONLY an existing modifier owned by this group (never a user modifier or copied tree!)
    if ownership.managed_geometry_tree(existing_ng, group_uid, "uv_transfer_ng"):
        old_mod, _ = resolve_owned_uv_transfer_modifier(
            target_obj, group_uid=group_uid, uvt_ng=existing_ng, expected_mod_name=uv_transfer_mod_name,
        )
        if old_mod is not None:
            target_obj.modifiers.remove(old_mod)
    safe_mod_name = _pick_unique_modifier_name(target_obj, uv_transfer_mod_name, group_uid=group_uid)
    mod = target_obj.modifiers.new(safe_mod_name, 'NODES')
    mod.node_group = ng
    # Explicitly write all modifier inputs via Blender 4.2 LTS ~ 5.2+ compatible helper!
    vals = {
        "Source Slime": slime_ob,
        "Sim Origin X": float(sim_ox),
        "Sim Origin Y": float(sim_oy),
        "Sim Scale": float(sim_scale),
        "Preview Subdiv": int(preview_subdiv),
    }
    for k, v in vals.items():
        solver_gn.set_gn_modifier_input_on_mod(mod, k, v)
    target_obj.update_tag()
    return mod, ng


# The LIVE edge fades inside the pad. Negative distance in a narrow gap
# changes nearest face abruptly, so do not mirror ridges into that region.
LIVE_FADE = (0.008, 0.040)


def get_or_build_bump_shader_group(img, use_l4=True, ridge_density=48.0,
                                   bump_strength=0.90, bump_distance=0.020, uv_map_name=None,
                                   bump_sh_group_name=BUMP_SH_GROUP_NAME,
                                   island_attr_name="is_target_island",
                                   phi_attr_name="slime_phi",
                                   group_uid="",
                                   existing_ng=None):
    """
    Reusable Shader Node Group `bump_sh_group_name`:
      Inputs : Base Normal (VECTOR)
      Outputs: Normal (VECTOR), Height (FLOAT), Island Mask (FLOAT)
    Cleanly isolates ridges to per-group `island_attr_name` & `phi_attr_name`,
    and masks Bump.Strength by Island Mask so chained multi-island groups on one shared material
    have ZERO cross-island bleed!
    """
    if (ownership.is_datablock_valid(existing_ng, bpy.data.node_groups)
            and ownership.is_owned_by(existing_ng, group_uid, "bump_sh_ng")
            and existing_ng.bl_idname == "ShaderNodeTree" and not existing_ng.library):
        # Keep custom nodes and links intact even on an explicit simulator reset.
        update_bump_shader_params(img, use_l4, ridge_density, bump_strength, bump_distance,
                                  uv_map_name, bump_sh_ng=existing_ng, group_uid=group_uid)
        return existing_ng
    ng = bpy.data.node_groups.new(bump_sh_group_name, "ShaderNodeTree")
    iface = ng.interface
    iface.new_socket("Base Normal", in_out='INPUT', socket_type='NodeSocketVector')
    iface.new_socket("Normal", in_out='OUTPUT', socket_type='NodeSocketVector')
    iface.new_socket("Height", in_out='OUTPUT', socket_type='NodeSocketFloat')
    iface.new_socket("Island Mask", in_out='OUTPUT', socket_type='NodeSocketFloat')
    if group_uid:
        ownership.tag_owned(ng, group_uid, "bump_sh_ng")

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput"); gin.location = (-850, -340)
    gout = nodes.new("NodeGroupOutput"); gout.location = (960, 0)

    attr_isl = nodes.new("ShaderNodeAttribute"); attr_isl.location = (-550, 340)
    attr_isl.attribute_name = island_attr_name or "is_target_island"
    links.new(attr_isl.outputs["Fac"], gout.inputs["Island Mask"])

    mode_val = nodes.new("ShaderNodeValue"); mode_val.location = (-80, 220)
    mode_val.label = "★使用L4贴图"
    mode_val[NODE_ROLE_KEY] = "use_l4"
    mode_val.outputs[0].default_value = 1.0 if use_l4 else 0.0

    # Branch A: Live GN per-group phi attribute
    attr_phi = nodes.new("ShaderNodeAttribute"); attr_phi.location = (-860, 60)
    attr_phi.attribute_name = phi_attr_name or "slime_phi"

    freq = nodes.new("ShaderNodeValue"); freq.location = (-860, -120)
    freq.label = "★脊线频率"
    freq[NODE_ROLE_KEY] = "ridge_density"
    freq.outputs[0].default_value = float(ridge_density)

    m2pi = nodes.new("ShaderNodeMath"); m2pi.operation = 'MULTIPLY'; m2pi.location = (-660, -120)
    links.new(freq.outputs[0], m2pi.inputs[0]); m2pi.inputs[1].default_value = 2.0 * math.pi
    phase = nodes.new("ShaderNodeMath"); phase.operation = 'MULTIPLY'; phase.location = (-480, -40)
    links.new(attr_phi.outputs["Fac"], phase.inputs[0]); links.new(m2pi.outputs[0], phase.inputs[1])
    cos_n = nodes.new("ShaderNodeMath"); cos_n.operation = 'COSINE'; cos_n.location = (-300, -40)
    links.new(phase.outputs[0], cos_n.inputs[0])
    wave = nodes.new("ShaderNodeMath"); wave.operation = 'MULTIPLY_ADD'; wave.location = (-120, -40)
    links.new(cos_n.outputs[0], wave.inputs[0]); wave.inputs[1].default_value = 0.5; wave.inputs[2].default_value = 0.5

    mr = nodes.new("ShaderNodeMapRange"); mr.location = (-480, 140)
    mr.interpolation_type = 'SMOOTHSTEP'; mr.clamp = True
    mr.inputs["From Min"].default_value = LIVE_FADE[0]
    mr.inputs["From Max"].default_value = LIVE_FADE[1]
    links.new(attr_phi.outputs["Fac"], mr.inputs["Value"])

    live_h = nodes.new("ShaderNodeMix"); live_h.data_type = 'FLOAT'; live_h.location = (60, 40)
    links.new(mr.outputs["Result"], live_h.inputs[0]); live_h.inputs[2].default_value = 0.5
    links.new(wave.outputs[0], live_h.inputs[3])

    # Branch B: L4 RAM Image Texture (explicitly bound to target UV map so multi-UV models never mismatch!)
    uv_node = nodes.new("ShaderNodeUVMap"); uv_node.location = (-560, -280)
    uv_node.label = "★皮纹UV通道"
    uv_node[NODE_ROLE_KEY] = "uv_map"
    uv_node.uv_map = uv_map_name or ""

    tex = nodes.new("ShaderNodeTexImage"); tex.location = (-300, -280)
    tex.label = "★L4皮纹贴图"
    tex[NODE_ROLE_KEY] = "l4_tex"
    tex.image = img
    tex.extension = 'CLIP'
    links.new(uv_node.outputs["UV"], tex.inputs["Vector"])

    chosen_h = nodes.new("ShaderNodeMix"); chosen_h.data_type = 'FLOAT'; chosen_h.location = (260, -40)
    links.new(mode_val.outputs[0], chosen_h.inputs[0])
    links.new(live_h.outputs[0], chosen_h.inputs[2])
    links.new(tex.outputs["Color"], chosen_h.inputs[3])

    masked_h = nodes.new("ShaderNodeMix"); masked_h.data_type = 'FLOAT'; masked_h.location = (460, -40)
    links.new(attr_isl.outputs["Fac"], masked_h.inputs[0])
    masked_h.inputs[2].default_value = 0.5
    links.new(chosen_h.outputs[0], masked_h.inputs[3])
    links.new(masked_h.outputs[0], gout.inputs["Height"])

    # Safe Base Normal fallback: when Group Input 'Base Normal' is unlinked it defaults to (0,0,0),
    # which would zero out Bump! Fall back to true surface Geometry.Normal whenever |Base Normal| == 0.
    geom_n = nodes.new("ShaderNodeNewGeometry"); geom_n.location = (220, -340)
    dot_bn = nodes.new("ShaderNodeVectorMath"); dot_bn.operation = 'DOT_PRODUCT'; dot_bn.location = (220, -480)
    links.new(gin.outputs["Base Normal"], dot_bn.inputs[0])
    links.new(gin.outputs["Base Normal"], dot_bn.inputs[1])
    has_bn = nodes.new("ShaderNodeMath"); has_bn.operation = 'GREATER_THAN'; has_bn.location = (380, -480)
    links.new(dot_bn.outputs[1], has_bn.inputs[0])
    has_bn.inputs[1].default_value = 0.001
    safe_n = nodes.new("ShaderNodeMix"); safe_n.data_type = 'VECTOR'; safe_n.location = (520, -360)
    links.new(has_bn.outputs[0], safe_n.inputs[0])
    links.new(geom_n.outputs["Normal"], safe_n.inputs[4])
    links.new(gin.outputs["Base Normal"], safe_n.inputs[5])

    # Mask Bump Strength by Island Mask so non-island faces pass Base Normal through bit-for-bit untouched!
    str_val = nodes.new("ShaderNodeValue"); str_val.location = (300, 180)
    str_val.label = "★凹凸强度"
    str_val[NODE_ROLE_KEY] = "bump_strength"
    str_val.outputs[0].default_value = float(bump_strength)
    masked_str = nodes.new("ShaderNodeMath"); masked_str.operation = 'MULTIPLY'; masked_str.location = (520, 160)
    links.new(str_val.outputs[0], masked_str.inputs[0])
    links.new(attr_isl.outputs["Fac"], masked_str.inputs[1])

    bump = nodes.new("ShaderNodeBump"); bump.location = (730, -100)
    bump.label = "★皮纹凹凸"
    bump[NODE_ROLE_KEY] = "bump"
    sock_str = bump.inputs.get("Strength") or bump.inputs[0]
    sock_dist = bump.inputs.get("Distance") or bump.inputs[1]
    sock_height = bump.inputs.get("Height") or bump.inputs[3]
    sock_norm = bump.inputs.get("Normal") or bump.inputs[4]
    sock_str.default_value = float(bump_strength)
    sock_dist.default_value = float(bump_distance)
    links.new(masked_str.outputs[0], sock_str)
    links.new(masked_h.outputs[0], sock_height)
    links.new(safe_n.outputs[1], sock_norm)
    links.new(bump.outputs[0], gout.inputs["Normal"])
    ng["_rf_wiring"] = _wiring_stamp(ng)
    return ng


def update_bump_shader_params(img=None, use_l4=None, ridge_density=None,
                              bump_strength=None, bump_distance=None, uv_map_name=None,
                              bump_sh_group_name=BUMP_SH_GROUP_NAME, bump_sh_ng=None,
                              group_uid=""):
    """
    Live-update parameters inside the group's verified/owned RidgeBump node group without rebuilding materials.
    Require a matching owner before updating the bump group.
    Returns True if an owned/verified node group was updated, False otherwise.
    """
    ng = None
    if bump_sh_ng is not None and ownership.is_datablock_valid(bump_sh_ng, bpy.data.node_groups):
        if not group_uid or ownership.is_owned_by(bump_sh_ng, group_uid, role="bump_sh_ng"):
            ng = bump_sh_ng
    if ng is None and group_uid:
        cand = bpy.data.node_groups.get(bump_sh_group_name)
        if cand is not None and ownership.is_owned_by(cand, group_uid, role="bump_sh_ng"):
            ng = cand
    elif ng is None and not group_uid:
        cand = bpy.data.node_groups.get(bump_sh_group_name)
        if cand is not None and is_verified_bump_sh_ng(cand):
            ng = cand
    if not ng:
        return False

    legacy = "_rf_wiring" not in ng
    tex_node = find_bump_group_l4_tex_node(ng) if img is not None else None
    if img is not None and tex_node is None:
        return False
    has_str_val = False
    for n in ng.nodes:
        nrole = n.get(NODE_ROLE_KEY, "")
        if uv_map_name is not None and n.bl_idname == 'ShaderNodeUVMap' and (nrole == "uv_map" or (legacy and not nrole)):
            n.uv_map = str(uv_map_name)
        elif use_l4 is not None and n.bl_idname == 'ShaderNodeValue' and (
            nrole == "use_l4" or (legacy and "使用L4贴图" in (n.label or ""))
        ):
            n.outputs[0].default_value = 1.0 if use_l4 else 0.0
        elif ridge_density is not None and n.bl_idname == 'ShaderNodeValue' and (
            nrole == "ridge_density" or (legacy and "脊线频率" in (n.label or ""))
        ):
            n.outputs[0].default_value = float(ridge_density)
        elif bump_strength is not None and n.bl_idname == 'ShaderNodeValue' and (
            nrole == "bump_strength" or (legacy and "凹凸强度" in (n.label or ""))
        ):
            n.outputs[0].default_value = float(bump_strength)
            has_str_val = True
        elif n.bl_idname == 'ShaderNodeBump' and (nrole == "bump" or (legacy and not nrole)):
            if bump_distance is not None:
                sock_dist = n.inputs.get("Distance") or n.inputs[1]
                sock_dist.default_value = float(bump_distance)
    # Fallback for legacy v1.3.6 node groups without `★凹凸强度` Value node
    if legacy and bump_strength is not None and not has_str_val:
        for n in ng.nodes:
            if n.bl_idname == 'ShaderNodeBump':
                sock_str = n.inputs.get("Strength") or n.inputs[0]
                if not sock_str.is_linked:
                    sock_str.default_value = float(bump_strength)
    if tex_node is not None:
        tex_node.image = img
    return True


def _collect_upstream_nodes(start_socket):
    """Return set of all shader nodes reachable upstream from `start_socket`."""
    visited = set()
    stack = []
    if start_socket is not None and start_socket.is_linked:
        for lk in start_socket.links:
            if lk.from_node is not None:
                stack.append(lk.from_node)
    while stack:
        nd = stack.pop()
        if nd in visited:
            continue
        visited.add(nd)
        for inp in nd.inputs:
            if inp.is_linked:
                for lk in inp.links:
                    if lk.from_node is not None and lk.from_node not in visited:
                        stack.append(lk.from_node)
    return visited


def _is_node_upstream_of(candidate_node, start_node):
    """Return True if `candidate_node` equals `start_node` or feeds into `start_node` (cycle guard!)."""
    if candidate_node is None or start_node is None:
        return False
    if candidate_node == start_node:
        return True
    visited = set()
    stack = [start_node]
    while stack:
        nd = stack.pop()
        if nd in visited:
            continue
        visited.add(nd)
        for inp in nd.inputs:
            if inp.is_linked:
                for lk in inp.links:
                    fn = lk.from_node
                    if fn == candidate_node:
                        return True
                    if fn is not None and fn not in visited:
                        stack.append(fn)
    return False


def _unwrap_reroutes(sock):
    """Follow upstream through NodeReroute nodes (with cycle safety) to the true source socket."""
    seen = set()
    cur = sock
    while cur is not None and cur.node is not None and cur.node.bl_idname == 'NodeReroute':
        if cur.node in seen:
            return None
        seen.add(cur.node)
        inp = cur.node.inputs[0]
        if not inp.is_linked:
            return None
        cur = inp.links[0].from_socket
    return cur


def _find_active_material_output(nt):
    """
    Find the unique active ShaderNodeOutputMaterial in `nt`.
    Returns (out_node, reason_if_ambiguous_or_none).
    """
    outs = [n for n in nt.nodes if n.bl_idname == 'ShaderNodeOutputMaterial']
    if not outs:
        return None, "缺少材质输出节点 (Material Output)"

    # Detect multi-engine outputs (e.g., Cycles + EEVEE) that point to different Surface shaders:
    # Blender only allows one `is_active_output` flag per target (or per tree), yet evaluates per-engine outputs!
    linked_outs = [n for n in outs if n.inputs.get("Surface") and n.inputs["Surface"].is_linked]
    if len(linked_outs) > 1:
        by_target = {}
        for n in linked_outs:
            tgt = getattr(n, "target", "ALL")
            # Prefer active output within each engine target
            if tgt not in by_target or n.is_active_output:
                by_target[tgt] = n
        if len(by_target) > 1:
            surf_nodes = set()
            for n in by_target.values():
                src = _unwrap_reroutes(n.inputs["Surface"].links[0].from_socket)
                surf_nodes.add(src.node if src else None)
            if len(surf_nodes) > 1:
                return None, "存在多个渲染引擎分支输出 (Cycles/EEVEE)，无法自动判断注入位置"

    active = [n for n in outs if n.is_active_output]
    if not active:
        if len(outs) == 1:
            return outs[0], ""
        return None, "存在多个材质输出节点且无明确生效输出"
    if len(active) == 1:
        return active[0], ""
    all_out = next((n for n in active if getattr(n, "target", "ALL") == 'ALL'), active[0])
    return all_out, ""


def _wiring_stamp(nt):
    nodes = sorted((n.name, n.bl_idname, n.mute, n.label, getattr(n, "operation", ""))
                   for n in nt.nodes)
    links = sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name,
                    l.to_socket.identifier, l.is_muted) for l in nt.links)
    return hashlib.blake2s(repr((nodes, links)).encode(), digest_size=16).hexdigest()


def _material_stamp(mat, *, preview=False):
    """Fingerprint wiring and input values, excluding selection and editor layout."""
    nt = mat.node_tree
    def socket(sock):
        value = getattr(sock, "default_value", None)
        if isinstance(value, bpy.types.ID):
            return value.name_full
        if hasattr(value, "__len__") and not isinstance(value, str):
            return tuple(value)
        return value
    nodes = [(n.name, n.bl_idname, n.mute, n.label, getattr(n, "operation", ""),
              getattr(n, "blend_type", ""), getattr(n, "data_type", ""),
              tuple(socket(i) for i in n.inputs)) for n in nt.nodes]
    links = sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name,
                    l.to_socket.identifier, l.is_muted) for l in nt.links)
    state = (sorted(nodes), links, tuple(mat.diffuse_color) if preview else ())
    return hashlib.blake2s(repr(state).encode(), digest_size=16).hexdigest()


def restore_materials(target, uid, group, preview):
    """Only verified local, exclusive, unchanged connections are reversible."""
    if (not target or target.type != 'MESH' or target.data.users != 1 or target.library
            or not ownership.is_owned_by(group, uid, "bump_sh_ng")
            or group.get("_rf_wiring") != _wiring_stamp(group)):
        return 0
    restored = 0
    for mat in {s.material for s in target.material_slots if s.material}:
        nt = mat.node_tree
        if not nt or mat.library or mat.override_library or mat.use_fake_user or nt.animation_data:
            continue
        clients = bpy.data.user_map(subset={mat})[mat]
        allowed = {target, target.data}
        if mat == preview:
            allowed.add(bpy.context.scene)  # Active group's preview pointer.
        if not clients <= allowed:
            continue
        nodes = [n for n in nt.nodes if n.type == 'GROUP' and n.node_tree == group]
        if len(nodes) != 1:
            continue
        node = nodes[0]
        if mat == preview and ownership.is_owned_by(mat, uid, "preview_mat"):
            if (mat.get("_rf_preview_stamp") != _material_stamp(mat, preview=True)
                    or mat.animation_data or mat.asset_data):
                continue
            slots = target.material_slots
            if mat.get("_rf_new_slot") and len(slots) == 1 and slots[0].link == 'DATA':
                # IDMaterials.pop can leave an empty object-level slot in Blender.
                with bpy.context.temp_override(object=target, active_object=target,
                                               selected_editable_objects=[target]):
                    remove = bpy.ops.object.material_slot_remove
                    if remove.poll() and remove() == {'FINISHED'}:
                        restored += 1
            elif mat.get("_rf_overrides"):
                for index in mat["_rf_overrides"]:
                    if index < len(slots) and slots[index].link == 'OBJECT' and slots[index].material == mat:
                        slots[index].material = None
                        slots[index].link = 'DATA'
                        restored += 1
            continue
        if (node.get("_slime2d_injected") != uid
                or node.get("_rf_links") != _material_stamp(mat)):
            continue
        base = node.inputs.get("Base Normal")
        normal = node.outputs.get("Normal")
        if not base or not normal or len(normal.links) != 1 or len(base.links) > 1:
            continue
        dst = normal.links[0].to_socket
        if dst.identifier != "Normal":
            continue
        if base.is_linked:
            nt.links.new(base.links[0].from_socket, dst)
        nt.nodes.remove(node)
        restored += 1
    return restored


def _inject_bump_into_single_material(mat, sh_grp, img, bump_inject_label, group_uid=""):
    """
    Safely inspect and inject `sh_grp` into `mat` along its active Surface output path.
    Check for cycles or duplicate inputs and skip unsupported graphs.
    Returns (status, message) where status in ('INJECTED', 'ALREADY_CONNECTED', 'MANUAL_REQUIRED').
    """
    if mat.node_tree is None:
        return (
            'MANUAL_REQUIRED',
            f"材质 '{mat.name}' 未启用节点树，已保留原材质；可启用节点后手动添加节点组 '{sh_grp.name}'。",
        )
    nt = mat.node_tree
    out_node, err_reason = _find_active_material_output(nt)
    if out_node is None:
        return (
            'MANUAL_REQUIRED',
            f"材质 '{mat.name}' {err_reason}，已保留原材质；请手动添加节点组 '{sh_grp.name}' 或贴图 '{img.name}'。",
        )

    surf_in = out_node.inputs.get("Surface")
    if surf_in is None or not surf_in.is_linked:
        return (
            'MANUAL_REQUIRED',
            f"材质 '{mat.name}' 的材质输出 Surface 未连接，已保留原材质；请手动接入节点组 '{sh_grp.name}'。",
        )

    # Check if this group's bump node already exists in the material (by node_tree OR owned label)
    gnode = None
    for n in nt.nodes:
        if n.bl_idname == 'ShaderNodeGroup':
            if n.node_tree == sh_grp:
                gnode = n
                break

    # Trace active Surface output through Reroutes to inspect shader structure
    surf_src = _unwrap_reroutes(surf_in.links[0].from_socket)
    if surf_src is None or surf_src.node is None:
        return (
            'MANUAL_REQUIRED',
            f"材质 '{mat.name}' 的 Surface 链路中断，已保留原材质；请手动添加节点组 '{sh_grp.name}'。",
        )
    surf_node = surf_src.node
    if surf_node.bl_idname != 'ShaderNodeBsdfPrincipled':
        # On custom/multi-shader graphs, only treat as already connected if gnode's Normal output actively feeds Surface!
        if gnode is not None and gnode.outputs.get("Normal") and gnode.outputs["Normal"].is_linked:
            if gnode in _collect_upstream_nodes(surf_in):
                gnode.node_tree = sh_grp
                return ('ALREADY_CONNECTED', f"材质 '{mat.name}' 已保留既有皮纹法线连线并更新节点组 '{sh_grp.name}'。")
        return (
            'MANUAL_REQUIRED',
            f"材质 '{mat.name}' 使用自定义着色器/节点组/多分支 ({surf_node.bl_idname}: '{surf_node.name}')，"
            f"已完整保留原材质；可手动添加着色器节点组 '{sh_grp.name}' 串接至法线，或用贴图 '{img.name}' 接凹凸节点。",
        )

    bsdf = surf_node
    norm_in = bsdf.inputs.get("Normal")
    if norm_in is None:
        return (
            'MANUAL_REQUIRED',
            f"材质 '{mat.name}' 的着色器缺少 Normal 接口，已保留原材质；请手动添加节点组 '{sh_grp.name}'。",
        )

    # Trace specifically upstream of `bsdf.inputs["Normal"]` (NOT Roughness/BaseColor!) so wiring
    # only `gnode.Height -> Roughness` is NOT misclassified as an already-connected Normal!
    if gnode is not None and norm_in.is_linked and gnode in _collect_upstream_nodes(norm_in):
        gnode.node_tree = sh_grp
        return ('ALREADY_CONNECTED', f"材质 '{mat.name}' 已保留既有皮纹法线连线并更新节点组 '{sh_grp.name}'。")

    if gnode is None:
        gnode = nt.nodes.new("ShaderNodeGroup")
        gnode.label = bump_inject_label
        gnode.node_tree = sh_grp
        gnode["_slime2d_injected"] = group_uid
        # Offset slightly per existing injected group so chained groups stay tidy in Shader Editor
        n_existing_slime = sum(1 for n in nt.nodes if n.bl_idname == 'ShaderNodeGroup' and "BumpInject" in (n.label or ""))
        gnode.location = (bsdf.location.x - 260 * max(1, n_existing_slime), bsdf.location.y - 260)
    else:
        gnode.node_tree = sh_grp

    if norm_in.is_linked:
        old_link = norm_in.links[0]
        old_from = old_link.from_socket
        # Hard cycle guard: never connect a downstream node back into gnode's input!
        if _is_node_upstream_of(gnode, old_from.node):
            return (
                'MANUAL_REQUIRED',
                f"材质 '{mat.name}' 的 Normal 上游已依赖 '{gnode.name}'，为防止节点成环已跳过自动改线，请手动调整。",
            )
        nt.links.remove(old_link)
        nt.links.new(old_from, gnode.inputs["Base Normal"])
    nt.links.new(gnode.outputs["Normal"], norm_in)
    if gnode.get("_slime2d_injected") == group_uid and "_rf_links" not in gnode:
        gnode["_rf_links"] = _material_stamp(mat)
    return ('INJECTED', f"材质 '{mat.name}' 已自动注入 '{sh_grp.name}'。")


def _localize_shared_material_for_target(target_obj, slot_idx, mat, gid):
    """ID users include curves, fonts, other meshes, nodes and libraries."""
    users = bpy.data.user_map(subset={mat})[mat]
    if (not mat.library and not mat.override_library and not mat.use_fake_user
            and target_obj.data.users == 1 and users <= {target_obj, target_obj.data}):
        return mat, False, ""

    mat_copy = mat.copy()
    base = f"{mat.name}_Slime2D_{gid or 'G01'}"
    cand = base
    k = 2
    while bpy.data.materials.get(cand) is not None and bpy.data.materials.get(cand) != mat_copy:
        cand = f"{base}_{k}"
        k += 1
    mat_copy.name = cand
    mat_copy["slime2d_localized_from"] = mat.name
    mat_copy["slime2d_localized_for"] = target_obj.name

    slot = target_obj.material_slots[slot_idx]
    if target_obj.data.users > 1:
        slot.link = 'OBJECT'
    slot.material = mat_copy
    return mat_copy, True, "已隔离共用或链接材质，当前槽使用独立副本。"


def inject_or_create_target_material(target_obj, img, preserve_existing=True,
                                     use_l4=True, ridge_density=48.0,
                                     bump_strength=0.90, bump_distance=0.020,
                                     uv_map_name=None,
                                     bump_sh_group_name=BUMP_SH_GROUP_NAME,
                                     bump_inject_label="Slime2D_BumpInject",
                                     default_skin_mat_name=DEFAULT_SKIN_MAT_NAME,
                                     island_attr_name="is_target_island",
                                     phi_attr_name="slime_phi",
                                     target_face_indices=None,
                                     group_uid="",
                                     gid="G01",
                                     existing_sh_ng=None,
                                     existing_preview_mat=None):
    """
    Connect per-group `bump_sh_group_name` cleanly onto `target_obj`:
      - Inspects the material slot(s) ACTUALLY used by `target_face_indices` (not blindly slot 0!).
      - Keep existing user material slots when preserve_existing=True.
      - Protects shared materials / shared meshes by localizing a copy onto `target_obj` only.
      - Protects custom shaders / node-group wrappers / multi-output / manual downstream links.
      - Creates a clean preview skin material only on completely blank meshes (or when `preserve_existing=False`).
    Returns structured report dict:
      {status, sh_grp, preview_mat, injected_mats, manual_mats, localized_mats, messages}
    """
    sh_grp = get_or_build_bump_shader_group(
        img, use_l4=use_l4, ridge_density=ridge_density,
        bump_strength=bump_strength, bump_distance=bump_distance,
        uv_map_name=uv_map_name, bump_sh_group_name=bump_sh_group_name,
        island_attr_name=island_attr_name, phi_attr_name=phi_attr_name,
        group_uid=group_uid, existing_ng=existing_sh_ng,
    )

    report = {
        "status": "PREVIEW_CREATED",
        "sh_grp": sh_grp,
        "preview_mat": None,
        "injected_mats": [],
        "manual_mats": [],
        "localized_mats": [],
        "messages": [],
    }

    has_any_material = any(s.material is not None for s in target_obj.material_slots)

    if preserve_existing and has_any_material:
        me = target_obj.data
        if target_face_indices:
            used_slots = sorted({me.polygons[fi].material_index for fi in target_face_indices if 0 <= fi < len(me.polygons)})
        else:
            used_slots = [0]
        if not used_slots:
            used_slots = [0]

        seen_mats = set()
        for slot_idx in used_slots:
            if slot_idx < 0 or slot_idx >= len(target_obj.material_slots):
                report["manual_mats"].append(f"<空槽 #{slot_idx}>")
                report["messages"].append(f"目标 UV 岛引用了不存在的材质槽 #{slot_idx}，已保留原材质槽。")
                continue
            mat = target_obj.material_slots[slot_idx].material
            if mat is None:
                report["manual_mats"].append(f"<空槽 #{slot_idx}>")
                report["messages"].append(f"目标 UV 岛使用的材质槽 #{slot_idx} 为空，已保留原材质槽未清空。")
                continue
            if mat.name in seen_mats:
                continue

            # Only localize a shared material if auto-injection will actually modify it!
            will_modify = False
            if mat.node_tree is not None:
                _out, _ = _find_active_material_output(mat.node_tree)
                if _out is not None:
                    _si = _out.inputs.get("Surface")
                    if _si is not None and _si.is_linked:
                        _src = _unwrap_reroutes(_si.links[0].from_socket)
                        if _src is not None and _src.node is not None and _src.node.bl_idname == 'ShaderNodeBsdfPrincipled':
                            will_modify = True
                        else:
                            # Also check if this group's node is already wired upstream
                            _up = _collect_upstream_nodes(_si)
                            if any(
                                n.bl_idname == 'ShaderNodeGroup' and (
                                    n.node_tree == sh_grp or (
                                        n.label == bump_inject_label and (
                                            not group_uid or n.node_tree is None or ownership.get_owner_uid(n.node_tree) in ("", group_uid)
                                        )
                                    )
                                )
                                for n in _up
                            ):
                                will_modify = True

            # Protect shared material / shared mesh before modifying nodes!
            if will_modify:
                mat_eff, was_loc, loc_msg = _localize_shared_material_for_target(target_obj, slot_idx, mat, gid)
                if was_loc:
                    report["localized_mats"].append(mat_eff.name)
                    report["messages"].append(loc_msg)
            else:
                mat_eff = mat
            seen_mats.add(mat_eff.name)

            st, msg = _inject_bump_into_single_material(
                mat_eff, sh_grp, img, bump_inject_label, group_uid=group_uid
            )
            report["messages"].append(msg)
            if st in ('INJECTED', 'ALREADY_CONNECTED'):
                report["injected_mats"].append(mat_eff.name)
            else:
                report["manual_mats"].append(mat_eff.name)

        if report["injected_mats"] and not report["manual_mats"]:
            report["status"] = "INJECTED"
        elif report["injected_mats"] and report["manual_mats"]:
            report["status"] = "PARTIAL"
        else:
            report["status"] = "MANUAL_REQUIRED"
        return report

    mat = ownership.new_node_material(default_skin_mat_name)
    if group_uid:
        ownership.tag_owned(mat, group_uid, "preview_mat")

    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial"); out.location = (700, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled"); bsdf.location = (400, 0)
    bsdf.inputs["Roughness"].default_value = 0.46
    nt.links.new(bsdf.outputs[0], out.inputs[0])

    gnode = nt.nodes.new("ShaderNodeGroup"); gnode.location = (-120, 0)
    gnode.label = bump_inject_label
    gnode.node_tree = sh_grp
    nt.links.new(gnode.outputs["Normal"], bsdf.inputs["Normal"])

    skin_col = nt.nodes.new("ShaderNodeMix"); skin_col.data_type = 'RGBA'; skin_col.location = (120, 200)
    nt.links.new(gnode.outputs["Height"], skin_col.inputs[0])
    skin_col.inputs[6].default_value = (0.65, 0.45, 0.37, 1.0)
    skin_col.inputs[7].default_value = (0.87, 0.67, 0.57, 1.0)

    final_col = nt.nodes.new("ShaderNodeMix"); final_col.data_type = 'RGBA'; final_col.location = (220, 240)
    nt.links.new(gnode.outputs["Island Mask"], final_col.inputs[0])
    final_col.inputs[6].default_value = (0.58, 0.56, 0.54, 1.0)
    nt.links.new(skin_col.outputs[2], final_col.inputs[7])
    nt.links.new(final_col.outputs[2], bsdf.inputs["Base Color"])

    if not target_obj.material_slots:
        mat["_rf_new_slot"] = True
        target_obj.data.materials.append(mat)
    else:
        # Override only the slots in use on the selected island. Keep the data
        # materials and all polygon indices intact, even for preview mode.
        slots = {target_obj.data.polygons[i].material_index for i in target_face_indices or ()}
        overrides = []
        for index in slots or {0}:
            slot = target_obj.material_slots[index]
            if slot.link == 'OBJECT' and slot.material is not None:
                report["messages"].append("已保留原物体级材质，需手动接线。")
                report["status"] = "MANUAL_REQUIRED"
                continue
            if slot.link == 'DATA':
                overrides.append(index)
            slot.link = 'OBJECT'
            slot.material = mat
        if overrides:
            mat["_rf_overrides"] = overrides
    mat["_rf_preview_stamp"] = _material_stamp(mat, preview=True)

    report["preview_mat"] = mat
    report["injected_mats"].append(mat.name)
    report["messages"].append(f"已创建预览皮肤材质 '{mat.name}'。")
    return report

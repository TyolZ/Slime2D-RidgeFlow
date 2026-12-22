# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Blender-free L4 kernel. All grids use global coordinates even across strip boundaries."""
import math
import numpy as np
if __package__:
    from . import hairpin, elastic
else:
    import hairpin, elastic

NSEG = 32
RINGS = 8
PER = 1 + NSEG * RINGS

def _gaussian_blur_1d(arr, sigma, axis):
    if sigma < 0.3:
        return arr
    rad = int(math.ceil(3.0 * sigma))
    x = np.arange(-rad, rad + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    pad_w = [(0, 0)] * arr.ndim
    pad_w[axis] = (rad, rad)
    padded = np.pad(arr, pad_w, mode='edge')
    out = np.zeros_like(arr, dtype=np.float32)
    n = arr.shape[axis]
    for i, w in enumerate(k):
        sl = [slice(None)] * arr.ndim
        sl[axis] = slice(i, i + n)
        out += w * padded[tuple(sl)]
    return out


def gaussian_blur_2d(arr, sigma):
    return _gaussian_blur_1d(_gaussian_blur_1d(arr, sigma, axis=1), sigma, axis=0)


def fast_gaussian_blur_2d(arr, sigma):
    """Exact-equivalent fast Gaussian blur for large sigmas on 2K/4K arrays via coarse-grid pyramid."""
    if sigma <= 4.5 or min(arr.shape) <= 512:
        return gaussian_blur_2d(arr, sigma)
    ds = max(2, min(8, int(sigma / 3.0)))
    H, W = arr.shape
    sH = max(32, H // ds)
    sW = max(32, W // ds)
    small = _resize_bilinear(arr, sH, sW)
    small_b = gaussian_blur_2d(small, sigma / ds)
    return _resize_bilinear(small_b, H, W)


def _resize_bilinear(img, out_h, out_w):
    in_h, in_w = img.shape
    y = np.linspace(0.0, float(in_h - 1), out_h, dtype=np.float32)
    x = np.linspace(0.0, float(in_w - 1), out_w, dtype=np.float32)
    x0 = np.clip(np.floor(x).astype(np.int32), 0, max(0, in_w - 2))
    y0 = np.clip(np.floor(y).astype(np.int32), 0, max(0, in_h - 2))
    x1 = np.minimum(x0 + 1, in_w - 1)
    y1 = np.minimum(y0 + 1, in_h - 1)
    fx = np.clip(x - x0.astype(np.float32), 0.0, 1.0)[None, :]
    fy = np.clip(y - y0.astype(np.float32), 0.0, 1.0)[:, None]
    out = np.empty((out_h, out_w), dtype=np.result_type(img.dtype, fy.dtype))
    rows = max(1, 131072 // out_w)
    for lo in range(0, out_h, rows):
        sl = slice(lo, lo + rows)
        a, b, t = y0[sl, None], y1[sl, None], fy[sl]
        out[sl] = ((img[a, x0] * (1.0 - fx) + img[a, x1] * fx) * (1.0 - t)
                   + (img[b, x0] * (1.0 - fx) + img[b, x1] * fx) * t)
    return out


def _compact_fraction(x):
    # Most float32 pixel coordinates >= 256 already lie on this grid.
    # Retain exact exceptions near the low edge, or the whole original
    # strip if exceptions would cost more than the saved memory.
    flat = x.ravel()
    fixed = (flat * 32768.).astype(np.uint16)
    diff = (fixed * np.float32(1./32768.)) != flat
    if np.count_nonzero(diff) > .10 * flat.size:
        return flat
    pos = np.flatnonzero(diff).astype(np.int32)
    return fixed, pos, flat[pos]


def _fraction(data):
    if isinstance(data, tuple):
        fixed, pos, original = data
        values = fixed * np.float32(1./32768.)
        values[pos] = original
        return values
    return data


def _precompute_bilinear_tap(x, y, H, W):
    xc = np.clip(x, 0.0, float(W - 1))
    yc = np.clip(y, 0.0, float(H - 1))
    x0 = np.clip(np.floor(xc).astype(np.int32), 0, max(0, W - 2))
    y0 = np.clip(np.floor(yc).astype(np.int32), 0, max(0, H - 2))
    fx = np.clip(xc - x0, 0.0, 1.0).astype(np.float32)
    fy = np.clip(yc - y0, 0.0, 1.0).astype(np.float32)
    i00 = (y0 * W + x0).ravel()
    if H * W > 2097152:
        return i00, _compact_fraction(fx), _compact_fraction(fy)
    if H * W > 1048576:
        return i00, fx.ravel(), fy.ravel()
    w00 = ((1.0 - fx) * (1.0 - fy)).ravel()
    w10 = (fx * (1.0 - fy)).ravel()
    w01 = ((1.0 - fx) * fy).ravel()
    w11 = (fx * fy).ravel()
    return (i00, w00, w10, w01, w11)


def _gather_tap(u_flat, tap, W):
    if len(tap) == 3:
        i00 = tap[0]
        fx, fy = _fraction(tap[1]), _fraction(tap[2])
        w00 = (1.0 - fx) * (1.0 - fy)
        w10 = fx * (1.0 - fy)
        w01 = (1.0 - fx) * fy
        w11 = fx * fy
    else:
        i00, w00, w10, w01, w11 = tap
    return (u_flat[i00] * w00
            + u_flat[i00 + 1] * w10
            + u_flat[i00 + W] * w01
            + u_flat[i00 + W + 1] * w11)


def _dist_to_polyline_world(wx, wy, poly_xy, return_tangent=False, open_curve=False):
    if open_curve:
        if len(poly_xy) < 2:
            d = np.full(wx.shape, 1e6, dtype=np.float32)
            return (d, np.ones_like(d), np.zeros_like(d)) if return_tangent else d
        ax = poly_xy[:-1, 0]
        ay = poly_xy[:-1, 1]
        bx = poly_xy[1:, 0]
        by = poly_xy[1:, 1]
    else:
        ax = poly_xy[:, 0]
        ay = poly_xy[:, 1]
        bx = np.roll(ax, -1)
        by = np.roll(ay, -1)
    dx = bx - ax
    dy = by - ay
    len2 = np.maximum(dx * dx + dy * dy, 1e-12)

    min_d2 = np.full(wx.shape, 1e12, dtype=np.float32)
    best_k = np.zeros(wx.shape, dtype=np.int32) if return_tangent else None

    # Distance to a segment is 1-Lipschitz. A segment more than two
    # tile radii behind the centre winner cannot overtake it in the tile.
    # Keep original sample arithmetic and index order (including ties).
    large = wx.size > 32768 and len(ax) > 8
    side = 128 if large else max(wx.shape)
    if large:
        ax64, ay64, dx64, dy64 = [a.astype('d') for a in (ax, ay, dx, dy)]
        denom = np.maximum(dx64*dx64+dy64*dy64, 1.e-30)
        margin = 64*np.finfo('f').eps*max(1., float(np.max(np.abs(poly_xy))),
                                            float(np.max(np.abs(wx))), float(np.max(np.abs(wy))))
    for row in range(0, wx.shape[0], side):
        for col in range(0, wx.shape[1], side):
            sl = np.s_[row:row+side, col:col+side]
            x, y, best = wx[sl], wy[sl], min_d2[sl]
            if return_tangent:
                index = best_k[sl]
            if large:
                x0,x1,y0,y1 = float(x.min()),float(x.max()),float(y.min()),float(y.max())
                hx,hy = .5*(x0+x1)-ax64, .5*(y0+y1)-ay64
                along = np.clip((hx*dx64+hy*dy64)/denom,0.,1.)
                dist = np.hypot(hx-along*dx64,hy-along*dy64)
                # Include roundoff and the original short-segment length clamp.
                guard = math.hypot(x1-x0,y1-y0) + margin + 1.e-6
                candidates = np.flatnonzero(dist <= dist.min()+guard)
            else:
                candidates = range(len(ax))
            for k in candidates:
                px, py = x - ax[k], y - ay[k]
                t = np.clip((px * dx[k] + py * dy[k]) / len2[k], 0.0, 1.0)
                ex, ey = px - t * dx[k], py - t * dy[k]
                d2 = ex * ex + ey * ey
                if return_tangent:
                    better = d2 < best
                    best[better] = d2[better]
                    index[better] = k
                else:
                    np.minimum(best, d2, out=best)

    dist = np.sqrt(min_d2)
    if not return_tangent:
        return dist

    seg_len = np.sqrt(len2)
    tx_seg = (dx / seg_len).astype(np.float32)
    ty_seg = (dy / seg_len).astype(np.float32)
    return dist, (tx_seg * tx_seg - ty_seg * ty_seg)[best_k], (2.0 * tx_seg * ty_seg)[best_k]


def _point_in_polygon_grid(wx, wy, poly_xy):
    ax = poly_xy[:, 0]
    ay = poly_xy[:, 1]
    bx = np.roll(ax, -1)
    by = np.roll(ay, -1)
    inside = np.zeros(wx.shape, dtype=bool)
    for k in range(len(ax)):
        y1, y2 = ay[k], by[k]
        if y1 == y2:
            continue
        cond = (y1 > wy) != (y2 > wy)
        x_int = (bx[k] - ax[k]) * (wy - y1) / (y2 - y1) + ax[k]
        inside ^= cond & (wx < x_int)
    return inside


def _harmonic_extrapolate_tensor(c2_src, s2_src, weight_src, ds=4, n_iters=90):
    H, W = c2_src.shape
    sH = max(32, H // ds)
    sW = max(32, W // ds)

    c2_s = _resize_bilinear(c2_src, sH, sW)
    s2_s = _resize_bilinear(s2_src, sH, sW)
    w_s = np.clip(_resize_bilinear(weight_src, sH, sW), 0.0, 1.0)

    c2 = c2_s.copy()
    s2 = s2_s.copy()
    for sig in (24.0, 12.0, 6.0):
        c2 = w_s * c2_s + (1.0 - w_s) * gaussian_blur_2d(c2, sig)
        s2 = w_s * s2_s + (1.0 - w_s) * gaussian_blur_2d(s2, sig)

    one_m_w = 1.0 - w_s
    for _ in range(n_iters):
        c2_avg = 0.25 * (
            np.roll(c2, 1, axis=0) + np.roll(c2, -1, axis=0)
            + np.roll(c2, 1, axis=1) + np.roll(c2, -1, axis=1)
        )
        s2_avg = 0.25 * (
            np.roll(s2, 1, axis=0) + np.roll(s2, -1, axis=0)
            + np.roll(s2, 1, axis=1) + np.roll(s2, -1, axis=1)
        )
        c2_avg[0, :] = c2_avg[1, :]; c2_avg[-1, :] = c2_avg[-2, :]
        c2_avg[:, 0] = c2_avg[:, 1]; c2_avg[:, -1] = c2_avg[:, -2]
        s2_avg[0, :] = s2_avg[1, :]; s2_avg[-1, :] = s2_avg[-2, :]
        s2_avg[:, 0] = s2_avg[:, 1]; s2_avg[:, -1] = s2_avg[:, -2]
        c2 = w_s * c2_s + one_m_w * c2_avg
        s2 = w_s * s2_s + one_m_w * s2_avg

    return _resize_bilinear(c2, H, W), _resize_bilinear(s2, H, W)


def _raster(pts, tris, sim_ox, sim_oy, sim_scale, width, height):
    n_verts = len(pts)
    n_blobs = n_verts // PER
    c2_v = np.zeros(n_verts, dtype=np.float32)
    s2_v = np.zeros(n_verts, dtype=np.float32)
    conf_v = np.ones(n_verts, dtype=np.float32)
    blob_v = np.zeros(n_verts, dtype=np.int32)
    outer_polys = []

    for b in range(n_blobs):
        base = b * PER
        blob_v[base:base + PER] = b
        conf_v[base] = 0.0
        for r in range(RINGS):
            for s in range(NSEG):
                i_cur = base + 1 + r * NSEG + s
                i_prv = base + 1 + r * NSEG + ((s - 1) % NSEG)
                i_nxt = base + 1 + r * NSEG + ((s + 1) % NSEG)
                tx = pts[i_nxt, 0] - pts[i_prv, 0]
                ty = pts[i_nxt, 1] - pts[i_prv, 1]
                ln = math.hypot(tx, ty)
                if ln > 1e-6:
                    tx /= ln
                    ty /= ln
                    c2_v[i_cur] = tx * tx - ty * ty
                    s2_v[i_cur] = 2.0 * tx * ty
                conf_v[i_cur] = min(1.0, (r + 1) / 2.0)
        outer_idx = np.arange(base + 1 + (RINGS - 1) * NSEG, base + 1 + RINGS * NSEG)
        outer_polys.append(pts[outer_idx, :2].copy())

    sx = (width - 1) / sim_scale
    sy = (height - 1) / sim_scale
    px = (pts[:, 0] - sim_ox) * sx
    py = (pts[:, 1] - sim_oy) * sy

    c2_img = np.zeros((height, width), dtype=np.float32)
    s2_img = np.zeros((height, width), dtype=np.float32)
    mask_img = np.zeros((height, width), dtype=np.float32)
    bid_img = np.full((height, width), -1, dtype=np.int32)

    for i0, i1, i2 in tris:
        x0, y0 = px[i0], py[i0]
        x1, y1 = px[i1], py[i1]
        x2, y2 = px[i2], py[i2]
        xmin = max(0, int(math.floor(min(x0, x1, x2))))
        xmax = min(width - 1, int(math.ceil(max(x0, x1, x2))))
        ymin = max(0, int(math.floor(min(y0, y1, y2))))
        ymax = min(height - 1, int(math.ceil(max(y0, y1, y2))))
        if xmin > xmax or ymin > ymax:
            continue
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-6:
            continue
        inv_d = 1.0 / denom
        xs = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :]
        ys = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None]
        w0 = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) * inv_d
        w1 = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) * inv_d
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue
        sub_c2 = c2_img[ymin:ymax + 1, xmin:xmax + 1]
        sub_s2 = s2_img[ymin:ymax + 1, xmin:xmax + 1]
        sub_m = mask_img[ymin:ymax + 1, xmin:xmax + 1]
        sub_b = bid_img[ymin:ymax + 1, xmin:xmax + 1]
        sub_c2[inside] = (w0 * (c2_v[i0] * conf_v[i0]) + w1 * (c2_v[i1] * conf_v[i1]) + w2 * (c2_v[i2] * conf_v[i2]))[inside]
        sub_s2[inside] = (w0 * (s2_v[i0] * conf_v[i0]) + w1 * (s2_v[i1] * conf_v[i1]) + w2 * (s2_v[i2] * conf_v[i2]))[inside]
        sub_m[inside] = 1.0
        sub_b[inside] = blob_v[i0]

    return c2_img, s2_img, mask_img, bid_img, outer_polys


def _dist_rows(x, y, labels, polys, guides, wall, tau):
    # Keep one strip of per-guide distances. Blur after all strips to avoid seams.
    if polys:
        fields = [_dist_to_polyline_world(x, y, p) for p in polys]
    elif guides:
        fields = [_dist_to_polyline_world(x, y, st["pts"], open_curve=not st.get("cyclic", False))
                  for st in guides]
    else:
        base = _dist_to_polyline_world(x, y, wall) if wall is not None else y
        return base, base, base
    closest = fields[0].copy()
    for f in fields[1:]:
        np.minimum(closest, f, out=closest)
    inside = -closest if polys else closest
    if polys:
        for b, f in enumerate(fields):
            sel = labels == b
            inside[sel] = f[sel]
    if len(fields) == 1:
        return inside, closest, closest
    acc = np.zeros_like(closest)
    for f in fields:
        acc += np.exp(-np.clip((f - closest) * (1.0 / tau), 0.0, 40.0))
    return inside, closest, closest - tau * np.log(np.maximum(acc, 1.0))


def _seed(wx_c, wy_c, bid_c, outer_polys, active_guides, wall_poly, sim_scale, px_per_world, wavelength_px):
    cH, cW = bid_c.shape
    n_blobs = len(outer_polys)
    tau_soft = max(0.14, 0.30 * (sim_scale / 3.0))
    d_eik = np.empty_like(wx_c, dtype=np.float32)
    min_out, soft_out = np.empty_like(d_eik), np.empty_like(d_eik)
    rows = max(1, min(262144, 4194304 // max(1, n_blobs or len(active_guides))) // cW)
    for lo in range(0, cH, rows):
        sl = slice(lo, lo + rows)
        d_eik[sl], min_out[sl], soft_out[sl] = _dist_rows(
            wx_c[sl], wy_c[sl], bid_c[sl], outer_polys, active_guides, wall_poly, tau_soft)
    blank_c = bid_c < 0
    if n_blobs == 0 and len(active_guides) > 1:
        d_eik = fast_gaussian_blur_2d(soft_out, max(2.0, 0.05 * px_per_world))
    elif n_blobs > 1 and np.any(blank_c):
        soft_far = fast_gaussian_blur_2d(soft_out, max(3.0, 0.085 * px_per_world))
        # Near pad rims (d < 0.05) stay tightly phase-locked to min_out; far from pads use smooth soft_far
        far_w = np.clip(min_out / 0.08, 0.0, 1.0)
        d_blank = -(min_out * (1.0 - far_w) + soft_far * far_w)
        d_eik[blank_c] = d_blank[blank_c]
        del soft_far, far_w, d_blank
    del min_out, soft_out
    phase_guides = [st for st in active_guides if st.get("phase_lock", False) and st.get("influence", 0.0) >= 0.5]
    if phase_guides:
        for st in phase_guides:
            d_st = _dist_to_polyline_world(wx_c, wy_c, st["pts"], open_curve=(not st.get("cyclic", False)))
            sig_p = max(0.02, float(st.get("falloff", 0.08)) * 1.1)
            blend_p = np.exp(-0.5 * (d_st / sig_p) ** 2) * blank_c
            d_eik = d_eik * (1.0 - blend_p) + d_st * blend_p

    d_seed = fast_gaussian_blur_2d(d_eik, max(1.0, 0.45 * wavelength_px))
    return d_seed, blank_c


def effective_iterations(ridge_density, gabor_iters, gabor_mode='AUTO'):
    if gabor_mode == 'MANUAL':
        return max(8, min(50, int(gabor_iters)))
    return max(int(gabor_iters), min(34, int(round(22 + 0.08 * max(0.0, ridge_density - 60.0)))))


def _taps(lo, hi, tx_c, ty_c, nx_c, ny_c, wavelength_px, direction=None):
    cH, cW = tx_c.shape
    gx = np.arange(cW, dtype=np.float32)[None, :]
    gy = np.arange(lo, hi, dtype=np.float32)[:, None]
    tx_c, ty_c = tx_c[lo:hi], ty_c[lo:hi]
    nx_c, ny_c = nx_c[lo:hi], ny_c[lo:hi]
    t_step = 0.48 * wavelength_px
    half_lam = 0.5 * wavelength_px
    full_lam = wavelength_px

    taps = []
    for axis, a, b, steps in (("t", tx_c, ty_c, (t_step, 2.0 * t_step)),
                              ("n", nx_c, ny_c, (half_lam, full_lam))):
        if direction is not None and direction != axis:
            continue
        for step in steps:
            for offset in (step, -step):
                taps.append(_precompute_bilinear_tap(gx + a * offset, gy + b * offset, cH, cW))
    return taps


def _polish(u, tx, ty, nx, ny, wavelength_px, patches, eff_iters, progress, pool=None):
    h, w = u.shape
    rows = max(1, 131072 // w)
    # Each of eight taps needs an index and two fractions per pixel. For
    # large crops regenerate one direction per active strip, never a 4K table.
    cache = h * w <= 2048 ** 2
    strips = [(lo, min(h, lo + rows)) for lo in range(0, h, rows)]
    tables = {lo: _taps(lo, hi, tx, ty, nx, ny, wavelength_px)
              for lo, hi in strips} if cache else {}
    src = u.ravel()
    tmp = np.empty_like(src)

    def tangent(strip):
        lo, hi = strip
        sl = slice(lo*w, hi*w)
        taps = tables[lo] if cache else _taps(lo, hi, tx, ty, nx, ny, wavelength_px, 't')
        tmp[sl] = (0.34 * src[sl]
                   + 0.23 * (_gather_tap(src, taps[0], w) + _gather_tap(src, taps[1], w))
                   + 0.10 * (_gather_tap(src, taps[2], w) + _gather_tap(src, taps[3], w)))

    def normal(strip):
        lo, hi = strip
        sl = slice(lo*w, hi*w)
        taps = tables[lo][4:] if cache else _taps(lo, hi, tx, ty, nx, ny, wavelength_px, 'n')
        src[sl] = (0.50 * tmp[sl]
                   - 0.375 * (_gather_tap(tmp, taps[0], w) + _gather_tap(tmp, taps[1], w))
                   + 0.125 * (_gather_tap(tmp, taps[2], w) + _gather_tap(tmp, taps[3], w)))

    def run_pass(task):
        # Disjoint writes. A full barrier separates the two sampling directions.
        if pool is None or len(strips) < 4:
            for strip in strips:
                task(strip)
        else:
            list(pool.map(task, strips))

    for n in range(eff_iters):
        run_pass(tangent)
        run_pass(normal)
        np.multiply(src, 2.15, out=src)
        np.tanh(src, out=src)
        if patches:
            field = src.reshape((h, w))
            for ix, weight, pattern in patches:
                field[ix] = field[ix] * (1.0 - weight) + pattern
        if progress:
            progress(40 + (n + 1) * 55 // eff_iters)
    return src.reshape((h, w))


def resolution(ridge_density, sim_scale, auto_res, manual_res, auto_res_cap):
    if not auto_res:
        return max(256, min(4096, int(manual_res)))
    cap = max(512, min(4096, int(auto_res_cap)))
    raw_w = int(round(ridge_density * sim_scale * 7.8))
    return max(512, min(cap, ((raw_w + 31) // 32) * 32))


def generate(pts, tris, wall_poly, guide_strokes, sim_ox, sim_oy, sim_scale, ridge_density,
             auto_res, manual_res, auto_res_cap, fill_mode, wall_align, gabor_iters, hairpin_split,
             progress=None, gabor_mode='AUTO', diagnostics=None, *, use_elastic=True, pressure=1.0,
             pool=None, hairpin_outer=0.0):
    """Set use_elastic=False for the classic path. Outer release is elastic-only."""
    if not math.isfinite(hairpin_outer) or not 0. <= hairpin_outer <= 1.:
        raise ValueError("hairpin_outer must be finite and in [0, 1]")
    if not math.isfinite(pressure) or not 0. <= pressure <= 2.:
        raise ValueError("pressure must be finite and in [0, 2]")
    protect_m = None
    if progress:
        progress(3)
    width = resolution(ridge_density, sim_scale, auto_res, manual_res, auto_res_cap)
    height = width
    harm_ds = max(4, width // 256)

    px_per_world = (width - 1) / sim_scale
    wavelength_px = max(4.5, px_per_world / max(ridge_density, 1.0))
    # Inside-pad blur stays crisp for small toe whorls; rim/blank transition blur stays physically wide
    # even at ultra-high ridge densities (150~400) so pad rims & guide curves never create razor cliffs!
    tensor_blur_px = max(1.5, min(0.042 * px_per_world, 2.0 * wavelength_px))
    rim_blend_px = max(tensor_blur_px, min(0.032 * px_per_world, 4.5 * wavelength_px))
    ext_blur_px = max(2.0 * wavelength_px, 0.026 * px_per_world)
    gap_bridge_px = max(1.5, 0.036 * px_per_world)

    sx = sy = px_per_world
    c2_img, s2_img, mask_img, bid_img, outer_polys = _raster(
        pts, tris, sim_ox, sim_oy, sim_scale, width, height)
    n_blobs = len(outer_polys)
    if progress:
        progress(10)
    c2_src = c2_img.copy()
    s2_src = s2_img.copy()
    w_src = mask_img.copy()

    mH, mW = max(64, min(512, height // 2)), max(64, min(512, width // 2))
    WXm = WYm = None

    if fill_mode == 'WALL' and wall_poly is not None:
        WXm, WYm = np.meshgrid(np.linspace(sim_ox, sim_ox + sim_scale, mW, dtype=np.float32),
                               np.linspace(sim_oy, sim_oy + sim_scale, mH, dtype=np.float32))
        sole_in_m = _point_in_polygon_grid(WXm, WYm, wall_poly).astype(np.float32)
        d_wall_m, wc2_m, ws2_m = _dist_to_polyline_world(WXm, WYm, wall_poly, return_tangent=True)
        skin_mask = np.clip(_resize_bilinear(sole_in_m * np.clip(d_wall_m / 0.02, 0.0, 1.0), height, width), 0.0, 1.0)
        if wall_align > 1e-3:
            ribbon = _resize_bilinear(np.exp(-0.5 * (d_wall_m / 0.045) ** 2) * float(wall_align), height, width) * (1.0 - mask_img)
            c2_src += ribbon * _resize_bilinear(wc2_m, height, width)
            s2_src += ribbon * _resize_bilinear(ws2_m, height, width)
            w_src = np.clip(w_src + ribbon, 0.0, 1.0)
            del ribbon
    elif fill_mode == 'FULL':
        skin_mask = np.ones((height, width), dtype=np.float32)
    else:
        env = gaussian_blur_2d(mask_img, gap_bridge_px)
        skin_mask = np.clip((env - 0.18) / 0.45, 0.0, 1.0)

    active_guides = [st for st in (guide_strokes or []) if st.get("influence", 0.0) > 1e-3 and len(st.get("pts", ())) >= 2]

    if fill_mode in ('WALL', 'FULL'):
        # Pass 1: pure physical pad (+ optional wall_align) harmonic field
        if float(w_src.max()) > 1e-4:
            c2_ext, s2_ext = _harmonic_extrapolate_tensor(c2_src, s2_src, w_src, ds=harm_ds, n_iters=180)
        else:
            # 0-pad pure guide / blank canvas fallback baseline (smooth horizontal tensor)
            c2_ext = np.ones((height, width), dtype=np.float32)
            s2_ext = np.zeros((height, width), dtype=np.float32)

        # Pass 2: linearly calibrated Soft (0~1) / Hard (1.0) guide-curve harmonic blending
        if active_guides:
            if WXm is None:
                WXm, WYm = np.meshgrid(np.linspace(sim_ox, sim_ox + sim_scale, mW, dtype=np.float32),
                                       np.linspace(sim_oy, sim_oy + sim_scale, mH, dtype=np.float32))
            p_mag = np.maximum(np.hypot(c2_ext, s2_ext), 1e-6)
            pc2 = _resize_bilinear(c2_ext / p_mag, mH, mW)
            ps2 = _resize_bilinear(s2_ext / p_mag, mH, mW)
            del p_mag, c2_ext, s2_ext

            g_c2_acc = np.zeros((mH, mW), dtype=np.float32)
            g_s2_acc = np.zeros((mH, mW), dtype=np.float32)
            g_w_acc = np.zeros((mH, mW), dtype=np.float32)
            g_w_max = np.zeros((mH, mW), dtype=np.float32)

            for idx, st in enumerate(active_guides):
                d_k, gc2_k, gs2_k = _dist_to_polyline_world(
                    WXm, WYm, st["pts"], return_tangent=True, open_curve=(not st.get("cyclic", False))
                )
                sig = max(0.015, float(st.get("falloff", 0.08)))
                env_k = np.exp(-0.5 * (d_k / sig) ** 2).astype(np.float32)
                if use_elastic and (st.get('phase_lock',False) or st.get('is_baffle',False)):
                    if protect_m is None:
                        protect_m = np.zeros_like(env_k)
                    np.maximum(protect_m, env_k**4, out=protect_m)
                # In 0-pad mode with no wall alignment, guide curves drive the field directly
                w_k = 1.0 if (n_blobs == 0 and float(w_src.max()) < 1e-4) else max(0.0, min(1.0, float(st.get("influence", 0.75))))
                if (w_k < .75 and not st.get('is_baffle', False)
                        and px_per_world / ridge_density >= 3.5):
                    # Cache geometry only on a private per-request copy. Never
                    # mutate the worker input or promote the whole guide.
                    turns = hairpin.returns_for(st, 1./ridge_density)
                    active_guides[idx] = dict(st, _turns=turns)
                    if turns:
                        w_k = hairpin.return_weight(WXm, WYm, turns, ridge_density, w_k)

                # Smooth double-angle blend WITHOUT singular 1/0 blow-up at perpendicular crossings:
                # letting orthogonal crossings naturally drop in magnitude produces organic Y-triradii
                # instead of sharp 90-degree orientation cliffs!
                tc2 = (1.0 - w_k) * pc2 + w_k * gc2_k
                ts2 = (1.0 - w_k) * ps2 + w_k * gs2_k
                tmag = np.hypot(tc2, ts2)
                norm_scale = 1.0 / np.maximum(tmag, 0.35)
                tc2 = tc2 * norm_scale
                ts2 = ts2 * norm_scale

                g_c2_acc += env_k * tc2
                g_s2_acc += env_k * ts2
                g_w_acc += env_k
                np.maximum(g_w_max, env_k, out=g_w_max)

            has_g = g_w_acc > 1e-4
            g_c2 = np.zeros_like(g_c2_acc)
            g_s2 = np.zeros_like(g_s2_acc)
            g_c2[has_g] = g_c2_acc[has_g] / g_w_acc[has_g]
            g_s2[has_g] = g_s2_acc[has_g] / g_w_acc[has_g]

            # Blend one channel at a time to bound peak memory at 4K.
            # Softly fade guide influence near pad rims so baffles never slice razor double-seams
            g_env_hi = _resize_bilinear(g_w_max, height, width)
            np.clip(g_env_hi, 0.0, 1.0, out=g_env_hi)
            if n_blobs:
                g_env_hi *= 1.0 - fast_gaussian_blur_2d(mask_img, rim_blend_px)

            def mix(source, guide):
                out = _resize_bilinear(guide, height, width)
                out *= g_env_hi
                for lo in range(0, height, 64):
                    sl = slice(lo, lo+64)
                    out[sl] += source[sl] * (1.0 - g_env_hi[sl])
                return out
            c2_src2 = mix(c2_src, g_c2)
            s2_src2 = mix(s2_src, g_s2)
            np.maximum(w_src, g_env_hi, out=g_env_hi)
            w_src2 = np.clip(g_env_hi, 0.0, 1.0, out=g_env_hi)
            del g_env_hi
            c2_ext, s2_ext = _harmonic_extrapolate_tensor(c2_src2, s2_src2, w_src2, ds=harm_ds, n_iters=180)
            del c2_src2, s2_src2, w_src2

        # C-infinity post-smooth on extrapolated blank field (fast coarse pyramid at 2K/4K!)
        c2_ext = fast_gaussian_blur_2d(c2_ext, ext_blur_px)
        s2_ext = fast_gaussian_blur_2d(s2_ext, ext_blur_px)

        if n_blobs:
            disk_soft = fast_gaussian_blur_2d(mask_img, rim_blend_px)
            rim_weight = np.clip(1.0 - 0.85 * mask_img, 0.0, 1.0)
            def blend_rim(inside, outside):
                pad = fast_gaussian_blur_2d(inside, tensor_blur_px)
                combined = pad * disk_soft + outside * (1.0 - disk_soft)
                return (combined * (1.0 - rim_weight)
                        + fast_gaussian_blur_2d(combined, 0.75 * rim_blend_px) * rim_weight)
            c2_sm = blend_rim(c2_img, c2_ext)
            s2_sm = blend_rim(s2_img, s2_ext)
            del disk_soft, rim_weight
        else:
            # Here disk_soft == 0 and rim_weight == 1 everywhere.
            c2_sm = fast_gaussian_blur_2d(c2_ext, 0.75 * rim_blend_px)
            s2_sm = fast_gaussian_blur_2d(s2_ext, 0.75 * rim_blend_px)
        del c2_ext, s2_ext
    else:
        c2_sm = fast_gaussian_blur_2d(c2_img, tensor_blur_px)
        s2_sm = fast_gaussian_blur_2d(s2_img, tensor_blur_px)

    ang = 0.5 * np.arctan2(s2_sm, c2_sm)
    del s2_sm, c2_sm, c2_img, s2_img, mask_img, c2_src, s2_src, w_src
    tx = np.cos(ang).astype(np.float32); ty = np.sin(ang).astype(np.float32)
    nx = -ty; ny = tx
    del ang

    active = skin_mask > 0.005
    if fill_mode == 'WALL' and (wall_poly is None or not active.any()):
        raise ValueError("外扩墙未覆盖画布，请更新 UV 岛和外扩墙。")
    ys_act, xs_act = np.flatnonzero(active.any(axis=1)), np.flatnonzero(active.any(axis=0))
    del active
    pad_crop = int(math.ceil(wavelength_px * 2.5)) + 4
    cy0 = max(0, int(ys_act.min()) - pad_crop) if len(ys_act) else 0
    cy1 = min(height, int(ys_act.max()) + pad_crop + 1) if len(ys_act) else height
    cx0 = max(0, int(xs_act.min()) - pad_crop) if len(xs_act) else 0
    cx1 = min(width, int(xs_act.max()) + pad_crop + 1) if len(xs_act) else width

    cH, cW = cy1 - cy0, cx1 - cx0
    tx_c, ty_c = tx[cy0:cy1, cx0:cx1], ty[cy0:cy1, cx0:cx1]
    nx_c, ny_c = nx[cy0:cy1, cx0:cx1], ny[cy0:cy1, cx0:cx1]
    bid_c = bid_img[cy0:cy1, cx0:cx1]

    wx_c, wy_c = np.meshgrid(sim_ox + np.arange(cx0, cx1, dtype=np.float32) / sx,
                             sim_oy + np.arange(cy0, cy1, dtype=np.float32) / sy)
    if progress:
        progress(23)
    d_seed, blank_c = _seed(wx_c, wy_c, bid_c, outer_polys, active_guides, wall_poly,
                            sim_scale, px_per_world, wavelength_px)
    del wx_c, wy_c, bid_c, bid_img
    u = np.cos(2.0 * math.pi * ridge_density * d_seed).astype(np.float32)

    applied = False
    solved = None
    patches = []
    if active_guides and fill_mode in ('WALL', 'FULL'):
        origin = np.array([sim_ox + cx0 / sx, sim_oy + cy0 / sy])
        protect = None
        if protect_m is not None:
            protect = _resize_bilinear(protect_m,height,width)[cy0:cy1,cx0:cx1].astype('f')
        stats = {}
        solved = None
        if use_elastic:
            solved = elastic.solve(tx_c, ty_c, d_seed, blank_c, skin_mask[cy0:cy1,cx0:cx1],
                                   active_guides, ridge_density, px_per_world, origin,
                                   hairpin_split, hairpin, pressure=pressure, protect=protect,
                                   stats=stats, progress=progress, outer=hairpin_outer)
        if solved is None:
            patches = hairpin.constraints(active_guides, ridge_density, px_per_world,
                                          origin, blank_c, hairpin_split, (tx_c, ty_c))
        else:
            u, tx_c, ty_c, patches = solved
            applied = True
        if isinstance(diagnostics,dict):
            diagnostics["elastic_stats"] = stats
        if applied or patches:
            # The joint solver also rotates ordinary guides with no U-turns.
            nx_c, ny_c = -ty_c, tx_c

    if isinstance(diagnostics, dict):
        diagnostics["elastic_applied"] = applied
        diagnostics["hairpin_count"] = len(patches)
        diagnostics["hairpin_undersampled"] = px_per_world / ridge_density < 3.5
        diagnostics["hairpin_guides"] = sum(not st.get("is_baffle", False) for st in active_guides)

    # Attenuate blank-area seed wherever seed wavefronts disagree with guide-curved orientation (nx_c, ny_c),
    # preventing Gabor from freezing conflicting-angle grain boundaries!
    if not applied and np.any(blank_c):
        gy_d, gx_d = np.gradient(d_seed)
        gmag = np.maximum(np.hypot(gx_d, gy_d), 1e-6)
        align = np.abs((gx_d * nx_c + gy_d * ny_c) / gmag)
        blank_atten = (0.18 + 0.82 * (align * align)).astype(np.float32)
        u[blank_c] *= blank_atten[blank_c]

        del gy_d, gx_d, gmag, align, blank_atten
    del d_seed, blank_c, solved, nx, ny, tx, ty
    if progress:
        progress(35)
    u_crop = _polish(u, tx_c, ty_c, nx_c, ny_c, wavelength_px, patches,
                     effective_iterations(ridge_density, gabor_iters, gabor_mode), progress, pool)
    rms = np.sqrt(gaussian_blur_2d(u_crop * u_crop, 1.2 * wavelength_px) + 0.06)
    u_crop = gaussian_blur_2d(np.tanh(1.55 * (u_crop / rms)), 0.50)

    height_map = np.full((height, width), 0.5, dtype=np.float32)
    height_map[cy0:cy1, cx0:cx1] = np.clip(0.5 + 0.48 * u_crop * skin_mask[cy0:cy1, cx0:cx1], 0.0, 1.0)

    return height_map

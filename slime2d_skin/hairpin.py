# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Fit connected ridges to the sampled return and its surrounding orientation field."""

import math
import numpy as np


def _length(x):
    return np.hypot(x[..., 0], x[..., 1])


def _smooth(x):
    a = np.clip(x, 0.0, 1.0)
    return a * a * (3.0 - 2.0 * a)


def find_returns(points, period, cyclic=False):
    """Find two parallel, opposed legs at several arc lengths, in simulation units."""
    p = np.asarray(points, dtype=np.float64)
    if len(p) < 4 or not np.isfinite(p).all():
        return []
    if cyclic:
        p = np.vstack((p, p[0]))
    p = p[np.r_[True, _length(np.diff(p, axis=0)) > 1e-7]]
    if len(p) < 4:
        return []
    s = np.r_[0., np.cumsum(_length(np.diff(p, axis=0)))]
    count = int(min(8192, math.ceil(s[-1] / (0.25 * period))))
    if count < 12:
        return []
    dist = np.linspace(0, s[-1], count + 1)
    q = np.column_stack([np.interp(dist, s, coord) for coord in p.T])
    ds = dist[1]
    # A sample on each side must continue in the same direction away from
    # the tip. This excludes ordinary corners, small kinks and closed circles.
    candidates = []
    # Keep the original narrow-fold fit first. Open, hand-drawn returns can
    # have splayed legs and a rounded crown without a long parallel run.
    allow_open = not cyclic and _length(q[-1] - q[0]) > 1.1 * period
    lo = max(5, int(1.8 * period / ds))
    hi = min((count - 1) // 2, max(lo, int(2.0 / ds)))
    if hi < lo:
        return []
    if cyclic:
        q = np.vstack((q[:-1], q, q[1:]))
    if allow_open and _length(q[-1] - q[0]) < .28 * s[-1]:
        radii = _length(q - q.mean(axis=0))
        if radii.std() < .16 * radii.mean():
            allow_open = False
    for h in np.unique(np.rint(np.geomspace(lo, hi, 15)).astype(int)):
        mid = np.arange(count, 2 * count) if cyclic else np.arange(h, count - h + 1)
        a, b = q[mid - h], q[mid + h]
        j = max(1, h // 3)
        ta, tb = a - q[mid - h + j], b - q[mid + h - j]
        ta /= np.maximum(_length(ta)[:, None], 1e-9)
        tb /= np.maximum(_length(tb)[:, None], 1e-9)
        axis = ta + tb
        axis /= np.maximum(_length(axis)[:, None], 1e-9)
        radius = 0.5 * _length(b - a)
        ratio = radius / (h * ds)
        depth = np.sum((0.5 * (a + b) - q[mid]) * axis, axis=1)
        skew = np.abs(np.sum((b - a) * axis, axis=1)) / (h * ds)
        parallel = np.sum(ta * tb, axis=1)
        # Both legs must be nearly straight over a meaningful interval.
        # Reject broad S-curves whose distant endpoints happen to align.
        left = a - q[mid - h // 2]
        right = b - q[mid + h // 2]
        aligned = np.minimum(np.sum(left * axis, axis=1), np.sum(right * axis, axis=1))
        good = ((parallel > .88) & (aligned > .43 * h * ds) & (ratio > .165) & (ratio < .42)
                & (skew < .24) & (depth > h * ds * .61) & (radius > .56 * period))
        score = parallel - 1.45 * np.abs(ratio - .28) - skew - .35 * np.abs(depth / (h * ds) - .84)
        compact = good & (radius <= 6.0 * period)
        broad = np.zeros_like(compact)
        if allow_open:
            broad = ((parallel > .60) & (aligned > .39 * h * ds)
                      & (ratio > .165) & (ratio < .615) & (skew < .25)
                      & (depth > .60 * h * ds) & (radius > .56 * period) & ~compact)
        # Peak finding on the two masks separately protects legacy fits.
        for priority, mask in enumerate((compact, broad)):
            if not np.any(mask):
                continue
            values = np.where(mask, score, -np.inf)
            peaks = np.flatnonzero(mask & (values >= np.r_[-np.inf, values[:-1]])
                                   & (values > np.r_[values[1:], -np.inf]))
            for k in peaks:
                i = mid[k]
                along = axis[k]
                center = (a[k] + b[k]) * .5
                path = q[i-h:i+h+1]
                tip = center + along * np.min((path - center) @ along)
                fit = radius[k]
                if priority:
                    fit = _fit_open_return(path, tip, along, fit, period)
                    if fit is None:
                        continue
                candidates.append((priority, -score[k], i, h, tip, along, fit))
    picked = []
    for _, _, i, h, tip, axis, radius in sorted(candidates, key=lambda e: e[:2]):
        if any(min(abs(i-m), count-abs(i-m) if cyclic else count) < .85 * max(h, span)
               for m, span, *_ in picked):
            continue
        picked.append((i, h, tip, axis, radius))
    return [(tip, axis, radius, q[i-h:i+h+1]) for i, h, tip, axis, radius in picked]


def _fit_open_return(path, tip, axis, radius, period):
    """Estimate local bend radius from chords near the tip, not the spread at the ends."""
    local = (path - tip) @ np.array([[-axis[1], axis[0]], axis]).T / period
    i = int(np.argmin(local[:, 1]))
    if min(i, len(local) - 1 - i) < 4:
        return None
    # Reject sharp V corners and double-backs across the crown.
    j = min(i, len(local)-1-i, max(2, round(.6 * period / _length(path[1]-path[0]))))
    u, v = local[i] - local[i-j], local[i+j] - local[i]
    if u @ v < -.15 * _length(u) * _length(v):
        return None
    extent = min(local[0, 1], local[-1, 1], 5., radius / period)
    if extent < .7:
        return None
    levels = extent * np.array([.5, .75, 1.])
    sides = []
    for arm in (local[i::-1], local[i:]):
        sides.append(np.interp(levels, np.maximum.accumulate(arm[:, 1]), arm[:, 0]))
    if (sides[0][-1] - local[i, 0]) * (sides[1][-1] - local[i, 0]) >= 0.:
        return None
    half = .5 * np.abs(sides[0] - sides[1])
    if half[-1] < .56 or half[-1] < .85 * half[0]:
        return None
    # Chord half-width w at depth d gives R = (d*d + w*w) / (2*d).
    fitted = float(np.median(.5 * (levels + half**2 / levels)))
    return min(radius, period * min(9., fitted))


def _section(path, tip, axis, period, size, x, depth):
    """Cross-sections of the drawn U, in ridge periods from the tip."""
    local = (path - tip) @ np.array([[-axis[1], axis[0]], axis]).T / period
    lo = np.argmin(local[:, 1])
    if not 0 < lo < len(local) - 1:
        return x, depth - size, 0.0
    z = np.linspace(0, 5 * size, 101)
    arms = []
    for side in (local[lo::-1], local[lo:]):
        d = np.maximum.accumulate(side[:, 1])
        arms.append(np.interp(z, d, side[:, 0]))
    left, right = sorted(arms, key=lambda a: a[-1])
    mid = (right + left) * .5
    half = np.maximum((right - left) * .5, 0.)

    def smooth(v):
        kernel = np.exp(-.5 * (np.arange(-12, 13) / 4.0) ** 2)
        return np.convolve(np.pad(v, 12, mode="edge"), kernel / kernel.sum(), "valid")

    m = smooth(mid)
    # Estimate the turning depth from the half width of each section.
    g = size * np.sqrt(np.maximum(0., 1. - np.minimum(1., np.maximum.accumulate(half) / size)**2))
    g = smooth(g)
    g *= size / max(g[0], .001)
    dx = np.interp(depth, z, m).astype(np.float32)
    edge = -np.interp(depth, z, g).astype(np.float32) + np.minimum(0., depth)
    end = z[np.searchsorted(-g, -.1 * size).clip(0, len(z)-1)]
    edge += np.maximum(depth-end, 0.)
    lean = float(np.clip((m[-1] - m[0]) / size, -.18, .18))
    return x - dx, edge, lean


def _relax(r, tx, ty, pixels, mix):
    """Fit one phase field to the guide and local flow by screened Poisson relaxation.

    Tangents represent axes rather than arrows. Choose the sign of the
    normal closest to the guide gradient before blending. Anchor the core
    more strongly to keep connected ridges from collapsing at the turn.
    """
    gy, gx = np.gradient(r)
    m = np.maximum(1.e-6, np.hypot(gx, gy))
    gx, gy = gx / m, gy / m
    dot = gx * ty - gy * tx
    w = mix * _smooth(np.abs(dot) / .65)
    dx = gx * (1 - w) + ty * w * np.sign(dot)
    dy = gy * (1 - w) - tx * w * np.sign(dot)
    norm = np.maximum(1.e-6, np.hypot(dx, dy)) * pixels
    dx, dy = dx / norm, dy / norm
    u = r.copy()
    for step in (1., .5, .25, .125):
        h = max(1, int(pixels * step))
        if 2 * h + 1 >= min(r.shape):
            continue
        core = np.s_[h:-h, h:-h]
        east, west = np.s_[h:-h, 2*h:], np.s_[h:-h, :-2*h]
        north, south = np.s_[2*h:, h:-h], np.s_[:-2*h, h:-h]
        divergence = .5 * h * (dx[east] - dx[west] + dy[north] - dy[south])
        anchor = (h / pixels)**2 * (.22 + 4. * _smooth(1.0 - r[core] / 1.45))
        rhs = anchor * r[core] - divergence
        for _ in range(8):
            u[core] = (u[east] + u[west] + u[north] + u[south] + rhs) / (4. + anchor)
    return u


def _confidence(s):
    """Local return constraint. The original s still drives contact and general flow."""
    return 1. - (1. - s)**5


def _opening_weight(s):
    # A weak hint must vanish at zero. Keep full-strength returns on the
    # legacy path, where the pin already owns the whole open crest.
    return float(.65 * _smooth(s/.35) * _smooth((1.-s)/.55))


def _opening_span(confidence):
    # Release successive ridges only as the bend gains support. Fading the
    # opacity of a full-width opening creates a second, perpendicular grating.
    return float(_smooth((confidence-.63)/.15))


def _agreement(s, dot, ends):
    # A weak guide may not have turned the local director at all. Fade out
    # its conflicting height constraint instead of printing a second grating.
    confidence = _confidence(s)
    guard = float(_smooth((.90-confidence)/.10))
    loss = guard * (1. - confidence*_smooth((np.abs(dot)-.82)/.16))
    # The open part already tapers geometrically through _opening_span.
    if ends is not None:
        loss *= 1. - ends
    return 1. - loss


def returns_for(st, period):
    if '_turns' in st:
        return st['_turns']
    return find_returns(st['pts'], period, st.get('cyclic', False))


def return_weight(x, y, turns, density, influence):
    """Taper the bend's directional support into the soft guide on both arms.

    Work in pitch units on the existing (at most 512-square) guide grid.
    Nearby turns share the strongest envelope instead of adding their gains.
    """
    support = np.zeros_like(x)
    for tip, axis, radius, _ in turns:
        size = radius*density
        length = 1.35 * max(4., min(2.6*size, 11.))
        dx = (x-float(tip[0]))*density
        dy = (y-float(tip[1]))*density
        ax, ay = map(float, axis)
        depth = ax*dx + ay*dy - size
        dist = np.hypot(ay*dx-ax*dy, depth-np.clip(depth, 0., length))
        fade = _smooth(1. - (dist-.85*(size+2.))/(4.65+size))
        np.maximum(support, fade, out=support)
    return influence + (.75*_confidence(influence/.75) - influence)*support


def _profile(x, y, split):
    """Open pairs from the centre out; finish them on a common round edge."""
    r = np.hypot(x, np.minimum(y, 0.))
    arches = -np.cos(2.0 * math.pi * r)
    if split <= 0:
        return arches, None
    n = int(split)
    frac = split - n
    # Between adjacent troughs, remove the next bridge from its centre
    # outwards. Advance the open ends gradually, without ghosting two arcs.
    limit = (n + 1.) * _smooth(frac / .72)
    cut = _smooth((limit * 1.35 - np.abs(x)) / .32)
    keep = (r >= n) * (1. - cut * (r < n + 1.))
    # Follow the gap as soon as the next bridge opens. In particular the
    # outer pair must reach past |x| = n + 0.5 before the bridge disappears.
    # Keep a linear tail so the last part of the slider still moves the tips.
    advance = .85 * (1. - (1. - frac)**6) + .15 * frac
    edge = n + advance
    # The lower legs remain unbroken even as a bridge opens.
    reach = np.sqrt(np.maximum(0., edge * edge - x * x))
    ends = _smooth((y + reach + .08) / .43)
    ends = ends * np.where(r < n, 1., cut * (r < n + 1.))
    line = 1.0 - np.cos(2.0 * math.pi * x)
    profile = np.maximum((arches + 1.) * keep, line * ends) - 1.
    # Past the crown the closed and open phases already share their legs.
    # Do not carry the aperture override down a weak, off-axis guide.
    return profile, ends * _smooth((3.2-y)/2.9)


def _orient(tx, ty, ix, w, gx, gy):
    dot = gx * tx[ix] + gy * ty[ix]
    blend = w * np.where(dot < 0, -1., 1.)
    a = (1 - w) * tx[ix] + blend * gx
    b = (1 - w) * ty[ix] + blend * gy
    norm = np.maximum(np.hypot(a, b), 1.e-6)
    tx[ix] = a / norm
    ty[ix] = b / norm


def constraints(strokes, density, px_per_world, origin, blank, amount, tangents=None):
    """Build sparse crops. Nothing outside these windows changes the solver input."""
    period = 1.0 / density
    pixels = period * px_per_world
    if pixels < 3.5:
        return []
    rows, cols = blank.shape
    out = []
    for st in strokes:
        influence = float(st.get('influence', 0.0))
        if influence <= .001 or st.get('is_baffle', False):
            continue
        turns = returns_for(st, period)
        for tip, axis, radius, path in turns:
            # Follow the tip and keep an unbroken outer arch.
            size = radius / period
            cycles = max(1, int(round(size)))
            pitch = float(np.clip(size / (cycles + .5), .82, 1.12))
            if not st.get('phase_lock', False):
                pitch = .5 + .5 * pitch
            center = (tip - origin) * px_per_world + axis * (cycles + .5) * pitch * pixels
            length = max(4., min(2.6 * size, 11.))
            width = max(cycles + 1.8, 3.)
            reach = (max(width, length) + 4.) * pixels
            x0, y0 = np.maximum(0, np.floor(center - reach)).astype(int)
            x1, y1 = np.minimum([cols, rows], np.ceil(center + reach + 1)).astype(int)
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            ix = np.s_[y0:y1, x0:x1]
            if not blank[ix].any():
                continue
            dx = (np.arange(x0, x1, dtype=np.float32) - float(center[0]))[None, :] / pixels
            dy = (np.arange(y0, y1, dtype=np.float32) - float(center[1]))[:, None] / pixels
            ax, ay = map(float, axis)
            x, y = ax * dy - ay * dx, ax * dx + ay * dy
            x, sy, lean = _section(path, tip, axis, period, size, x, y + (cycles + .5) * pitch)
            y = .45 * sy + .55 * y
            x -= lean * width * np.tanh(y / width)
            radial = np.hypot(x, np.minimum(y, 0.))
            phase = radial / pitch
            if tangents is not None:
                phase = _relax(phase, tangents[0][ix], tangents[1][ix], pixels, .50)
            weight = (_smooth((width + 1.65 - radial) / 1.65)
                      * _smooth((length + 1.4 - y) / 3.) * blank[ix])
            s = min(1., influence / .75)
            strength = _confidence(s)
            # Preserve the fold in the centre but let the existing Gabor
            # solution determine the spacing and curvature on the flanks.
            weight *= strength * (.18 + .80 * _smooth((cycles + 1.0 - phase) / 1.1))
            if weight.max() < .001:
                continue
            if tangents is not None:
                # Steering the sampling directions across a wider collar lets
                # the solver join existing ridges to the returning arcs.
                gy, gx = np.gradient(phase)
                safe_r = np.maximum(np.hypot(gx, gy), 1.e-6)
                turn = (_smooth((width + 3.6 - radial) / 3.)
                        * _smooth((length + 2. - y) / 3.) * blank[ix] * strength)
                _orient(*tangents, ix, .63 * turn, -gy / safe_r, gx / safe_r)
            # Leave the outer ridges intact on broad arches.
            opening = cycles if cycles <= 6 else 6. + .5 * (cycles - 6)
            split = float(np.clip(amount, 0., 1.)) * opening
            if s < 1.:
                split *= _opening_span(strength)
            fac = np.maximum(phase, 0.) / np.maximum(radial, 1.e-5)
            transverse = x * fac
            u, ends = _profile(transverse, np.where(y < 0., y * fac, y / pitch), split)
            if s < 1. and tangents is not None:
                tx, ty = tangents[0][ix], tangents[1][ix]
                dot = (gy*tx - gx*ty)/safe_r
                if ends is not None:
                    vy, vx = np.gradient(transverse)
                    mag = np.maximum(np.hypot(vx, vy), 1.e-6)
                    _orient(*tangents, ix, _opening_weight(s)*ends*turn, -vy/mag, vx/mag)
                    dot = (1.-ends)*np.abs(dot) + ends*np.abs((vy*tx-vx*ty)/mag)
                weight *= _agreement(s, dot, ends)
            out.append((ix, weight, np.tanh(2.15 * u) * weight))
    return out

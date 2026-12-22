# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Elastic stripe solver on a non-oriented line field, distances measured in ridge periods."""
import math
import numpy as np
if __package__:
    from . import contact
else:
    import contact

TAU = 2.0 * math.pi
EPS = 1.e-7


def _unit(a):
    return a / np.maximum(np.abs(a), EPS)


def _director_mix(n, goal, w):
    q = 1 + np.where((np.conj(n)*goal).real < 0., -w, w) * (goal * np.conj(n)) - w
    return n * _unit(q)


def _cis(x):
    return np.cos(x) + 1j*np.sin(x)


def _mirror(z, sign):
    return z.real + 1j * (sign*z.imag)


def _outer_limit(count, split, amount):
    """In pitch units, reserve the user's inner opening plus a closed band."""
    rim = count + 1.
    protected = max(min(1.75, .50 + .135*count), split + min(1.46, 1.04+.21*split))
    # First release the loosely attached shoulder. Then move the core boundary
    # inward more slowly, keeping fractional values between whole ridges.
    travel = amount + .47*(1.-amount)*(1.-(1.-amount)**9)
    return max(0., rim - protected) * travel


def _outside(x, y, phase, normal, count, exposed, amount, lean, hp, extent, core, pin, profile):
    """Deflect the free layers around the remaining core, in deformed coordinates.

    Inputs already include contact displacement, guide curvature and pitch.
    Inside the core we keep the radial phase. Beyond it, project the remaining
    distance on the direction across the two legs. This keeps the legs at
    their original phase and turns the released layers along the bend axis.
    """
    smooth = hp._smooth
    rim = count + 1.
    radius = rim - exposed
    u = np.abs(x)
    v = np.maximum(-y, 0.)
    outside = np.maximum(phase - radius, 0.)
    transverse = outside * v / np.maximum(phase, .001)
    flow = radius + outside*u / np.maximum(np.hypot(u, transverse), 1.e-6)
    flow = np.where(phase <= radius, phase, flow)
    # Gently bias the centreline toward a trough at fractional radii.
    flow -= .115 * math.sin(TAU*radius) * smooth(outside/1.1) * np.exp(-.18*x*x)

    # Taper toward the arms. Let a tilted hand-drawn section release one
    # side earlier, rather than stopping every line on the same arc.
    fade = smooth(exposed/1.4) * smooth((3.2-y)/2.9)
    release = smooth((phase-radius+.28)/.79)
    axis = x / np.maximum(phase, 1.)
    edge = rim - phase + .72*math.tanh(11.*lean)*axis + .19*axis*axis
    weight = release * fade * smooth((edge+2.4)/2.45)
    fy, fx = np.gradient(flow)
    normal = _director_mix(normal, _unit(fx+1j*fy), weight)
    target = phase + weight*(flow-phase)
    # Avoid re-closing free ridges as soon as the slider leaves zero.
    reinforce = .77 * smooth(amount/.23) * extent * fade * smooth((edge+1.1)/2.)
    core = np.maximum(core*(1.-weight), reinforce)

    # A soft cap lets the joint phase solve connect to neighbouring flows.
    # Inner opening constraints remain authoritative inside the return.
    taper = smooth((edge+.57)/.71)
    ends = (1. - np.cos(TAU*flow)) * taper - 1.
    hold = .64*smooth((edge+1.4)/2.65)*smooth((v/np.maximum(1.,phase)-.22)/.4)
    pin = np.maximum(pin, extent*fade*(.82*smooth(amount/.26)*(1.-release) + release*hold))
    profile = profile + release*smooth((v-.4)/1.6)*fade*(ends-profile)
    return target, normal, core, pin, profile


def _folds(blank, strokes, density, scale, origin, amount, hp, pressure, area, mask, stride, stats, outer=0.):
    """Return sparse phase anchors and opening constraints."""
    pitch_px = scale / density
    windows = []
    geom = []
    prepared = []
    for st in strokes:
        strength = min(1., float(st.get('influence', 0.))/.75)
        if strength <= .001 or st.get('is_baffle', False):
            continue
        turns = hp.returns_for(st, 1./density)
        soft = float(np.clip(float(st.get('falloff',.08))*density,4.,12.)+2.)
        if not turns:
            points = ((np.asarray(st['pts'])-origin)*density).astype('f')
            geom.append((points,st.get('cyclic',False),soft,strength))
        for tip, axis, radius, path in turns:
            size = float(radius*density)
            count = max(1, round(size))
            gap = float(np.clip(size/(count+.5), .82, 1.12))
            if not st.get('phase_lock', False):
                gap = .5 + .5*gap
            shift = (count+.5)*gap
            center = (tip-origin)*scale + axis*shift*pitch_px
            length = max(4., min(2.6*size, 11.))
            width = max(count+1.8, 3.)
            reach = (max(length,width)+7)*pitch_px
            geom.append((*map(float,center/pitch_px),*map(float,axis),size,soft,strength))
            prepared.append((center,reach,axis,size,count,tip,path,gap,shift,width,length,strength))
    released = 0
    displacement = None
    if pressure and len(geom)>=2:
        free=(blank*mask)[::stride,::stride]
        displacement=contact.displacement(free.shape,geom,stride/pitch_px,free,pressure,area,stats)
    for center,reach,axis,size,count,tip,path,gap,shift,width,length,strength in prepared:
        l,b = np.maximum(0, np.floor(center-reach)).astype(int)
        r,t = np.minimum(blank.shape[::-1], np.ceil(center+reach+1)).astype(int)
        if min(t-b,r-l) < 3:
            continue
        ix = np.s_[b:t,l:r]
        if not blank[ix].any():
            continue
        dx = (np.arange(l,r,dtype='f')-float(center[0]))[None,:]/pitch_px
        dy = (np.arange(b,t,dtype='f')-float(center[1]))[:,None]/pitch_px
        if displacement is not None:
            delta=contact.sample(displacement,ix,stride)
            dx=dx+delta.real
            dy=dy+delta.imag
        ax,ay = map(float,axis)
        x,y = ax*dy-ay*dx,ax*dx+ay*dy
        x, sy, lean = hp._section(path, tip, axis, 1./density, size, x, y+shift)
        y = .38*sy+.62*y
        x -= lean*width*np.tanh(y/width)
        rho = np.hypot(x, np.minimum(y,0.))
        phase = rho / gap
        gy,gx = np.gradient(phase)
        normal = _unit(gx+1j*gy)
        opening = count if count <= 6 else 6. + .5*(count-6)
        split = float(np.clip(amount,0.,1.))*opening
        confidence = hp._confidence(strength)
        if strength < 1.:
            split *= hp._opening_span(confidence)
        extent = hp._smooth((length+3-y)/5) * blank[ix] * confidence
        steer = hp._smooth((width+3-rho)/5) * extent
        core = hp._smooth((count+1.25-phase)/max(2.,.55*count)) * extent
        if core.max()<.001:
            continue
        profile, ends = hp._profile(x/gap, y/gap, split)
        # A split should release a bridge at the crown. Locking the legs as
        # well makes the tail pop to the template when the slider moves.
        crown = hp._smooth((3.2-y)/2.9)
        pin = np.maximum(hp._smooth((1.65-phase)/1.2),
                         hp._smooth((split+1.15-phase)/1.2)*crown)*extent
        exposed = _outer_limit(count, split, outer)
        if exposed > 0.:
            phase, normal, core, pin, profile = _outside(
                x/gap, y/gap, phase, normal, count, exposed, outer, lean, hp, extent, core, pin, profile)
            released += 1
        if strength < 1. and ends is not None:
            # Use the very same progressive opening as the height profile.
            # Interpolate normals as axes and move phase by the shortest
            # periodic offset. Differentiating a blend of two distances
            # would inject large spurious gradients at the ends.
            transverse = x/gap
            gy, gx = np.gradient(transverse)
            leg = _unit(gx+1j*gy)
            turn = hp._opening_weight(strength)*ends
            signed = np.where((normal.conj()*leg).real < 0., -transverse, transverse)
            phase = phase + turn*((signed - phase + .5) % 1. - .5)
            normal = _director_mix(normal, leg, turn)
        guard = (strength, ends) if confidence < .90 else None
        windows.append((ix, normal, steer, core, phase, pin, profile, guard))
    if stats is not None and outer > 0.:
        stats['outer_folds'] = released
    return windows, displacement, len(geom), any(len(g)==4 for g in geom)


def _carry(n, z, u, h, keep):
    """Pull back a free director through the inverse deformation map.

    Use squared normals to interpolate the sign-free line field. Transform
    phase gradients as covectors; keep pressure away from hard phase anchors.
    """
    rows,cols=n.shape
    u=u*(1.-keep)
    x=np.clip(np.arange(cols,dtype='f')[None,:]+u.real/h,0,cols-1)
    y=np.clip(np.arange(rows,dtype='f')[:,None]+u.imag/h,0,rows-1)
    i=np.minimum(x.astype('i'),cols-2)
    j=np.minimum(y.astype('i'),rows-2)
    fx=(x-i).astype('f')
    fy=(y-j).astype('f')
    nn=n*n
    goal=(nn[j,i]*(1-fx)+nn[j,i+1]*fx)*(1-fy)+(nn[j+1,i]*(1-fx)+nn[j+1,i+1]*fx)*fy
    q=n*_cis(.5*np.angle(goal*np.conj(nn)))
    uy,ux=np.gradient(u,h)
    pull=q+(ux*np.conj(q)).real+1j*(uy*np.conj(q)).real
    return _unit(pull),z*_cis(TAU*(u*np.conj(n+q)).real*.5)


EDGES = ((np.s_[:,:-1],np.s_[:,1:]), (np.s_[:-1,:],np.s_[1:,:]))


def _directions(ref, fix, mask, rounds, hardness):
    # Smooth angles modulo pi so that reversing a guide has no effect.
    z0 = ref*ref
    z = z0.copy()
    tether = hardness + 2*fix
    w = [mask[i]*mask[j] for i,j in EDGES]
    for _ in range(rounds):
        v = z0*tether + .5*z
        for (i,j),m in zip(EDGES,w):
            v[i] += z[j]*m
            v[j] += z[i]*m
        z = v/np.maximum(np.abs(v), .6)
    rot = np.angle(z*np.conj(z0))
    return ref*_cis(.5*rot)


def _compress(n, mask, fixed, rounds, k, kb):
    """Relax signed layer circulation and bend; each plaquette compares two paths."""
    if not rounds:
        return n
    ref = n.copy()
    # Corner order in the local, y-up grid. Orient corners along edges.
    corners = (np.s_[:-1,:-1],np.s_[:-1,1:],np.s_[1:,1:],np.s_[1:,:-1])
    a,b,c,d = corners
    def sign(i,j):
        return np.where((np.conj(n[i])*n[j]).real < 0., np.float32(-1),np.float32(1))
    s1, s3 = sign(a,b),sign(a,d)
    s2 = s1*sign(b,c)
    use = mask[a]*mask[b]*mask[c]*mask[d]*(s2==s3*sign(d,c))
    k1 = .5*(1-1j)*use
    k2 = .5*(1+1j)*use*s1
    k3 = -.5*(1-1j)*use*s2
    k4 = -.5*(1+1j)*use*s3
    stiffness = k + .12*fixed**2
    edges = [mask[i]*mask[j]*sign(i,j)*kb for i,j in EDGES]
    velocity = 0.
    for _ in range(rounds):
        curl = (n[a]*k1.conj()+n[b]*k2.conj()+n[c]*k3.conj()+n[d]*k4.conj()).real
        g = -ref*stiffness
        for ix, adj in zip(corners,(k1,k2,k3,k4)):
            g[ix] += adj*curl
        for (i,j),w in zip(EDGES,edges):
            g[i] -= w*n[j]
            g[j] -= w*n[i]
        torque = (np.conj(n)*g).imag
        velocity = .83*velocity - .32*torque
        n = _unit(n*(1+1j*velocity))
    return n


def _transport(n, weights, h):
    links = []
    for (i,j),w,v in zip(EDGES, weights, (n.real,n.imag)):
        dot = (np.conj(n[i])*n[j]).real
        sg = np.where(dot >= 0, np.float32(1), np.float32(-1))
        rate = .5*TAU*h*(v[i]+sg*v[j])
        links.append((sg, _cis(-rate)*w))
    return links


def _equilibrate(n, z, target, strength, mask, fixed, step, cycles, torque):
    ref = n.copy()
    weights = [mask[i]*mask[j] for i,j in EDGES]
    deg = np.zeros_like(mask)
    for (i,j),w in zip(EDGES,weights):
        deg[i] += w
        deg[j] += w
    denom = 1./(.55 + deg + strength)
    forcing = strength*target
    for epoch in range(cycles):
        links = _transport(n, weights, step)
        for _ in range(10):
            acc = .55*z + forcing
            for (i,j),(sg,a) in zip(EDGES,links):
                acc[i] += a*_mirror(z[j],sg)
                acc[j] += _mirror(np.conj(a)*z[i],sg)
            z = acc * denom
            z /= np.maximum(np.abs(z), .94 if epoch < 3 else .8)
        if not torque or epoch+1 == cycles:
            continue
        # The signed phase mismatch exerts a torque on the layer normal.
        grad = np.zeros_like(n)
        for (i,j),(sg,a),g in zip(EDGES,links,(grad.real,grad.imag)):
            err = (np.conj(z[i])*a*_mirror(z[j],sg)).imag
            g[i] += err
            g[j] += sg*err
        desired = _unit(n+torque*grad/(2.*TAU*step))
        n = _director_mix(desired,ref,.18+.65*fixed)
    return n,z


def _expand(z, n, normal, stride, pitch):
    """Transport and combine four neighbours. Never interpolate phase angles directly."""
    rows,cols=normal.shape
    grid=np.arange(cols,dtype='i')
    x0=grid//stride
    fx=(grid%stride).astype('f')[None,:]/stride
    result=np.empty_like(normal.real)
    for lo in range(0,rows,128):
        sl=slice(lo,lo+128)
        y=np.arange(lo,min(rows,lo+128),dtype='i')[:,None]
        y0=y//stride
        fy=(y%stride).astype('f')/stride
        acc=np.zeros_like(normal[sl])
        rot=np.zeros_like(acc)
        for b in (0,1):
            for a in (0,1):
                ij=(np.minimum(y0+b,z.shape[0]-1),np.minimum(x0+a,z.shape[1]-1))
                w=(fx if a else 1-fx)*(fy if b else 1-fy)
                p=n[ij]
                theta=(TAU*stride/pitch)*(p.real*(fx-np.minimum(a,z.shape[1]-1-x0).astype('f'))
                                           +p.imag*(fy-np.minimum(b,z.shape[0]-1-y0).astype('f')))
                r=_cis(theta)*z[ij]
                aligned=(np.conj(p)*normal[sl]).real>=0
                acc+=w*np.where(aligned,r,np.conj(r))
                rot+=w*np.where(aligned,p,-p)
        result[sl]=acc.real/np.maximum(np.abs(acc),.25)
        normal[sl]=_unit(rot)
    return result


def solve(tx,ty,seed,blank,mask,strokes,density,scale,origin,amount,hp,
          cycles=18,torque=1.,bend=.023,steering=.7,anchor=.48,stride=None,relax=175,stiff=.001,
          kb=.25, seed_weight=.002, pressure=1., area=4., protect=None, stats=None, progress=None,
          outer=0.):
    """Return a coordinated carrier, tangent field and sparse opening constraints.

    Return None for an unsupported or empty domain. The caller then runs the
    original v1.4.3 synthesis path unchanged. No Blender state or worker threads.
    """
    pitch=scale/density
    if pitch<3.5 or min(tx.shape)<3 or not strokes or not np.any(blank):
        return None
    stride = min(stride or max(1,round(pitch*.79)), max(1,(min(tx.shape)-1)//3))
    windows,displacement,fronts,ordinary=_folds(
        blank,strokes,density,scale,origin,amount,hp,pressure,area,mask,stride,stats,outer)
    if not windows and fronts<2:
        return None
    samp=np.s_[::stride,::stride]
    normal=-ty+1j*tx
    lock=np.zeros_like(tx)
    patches=[]
    weak=[]
    # Use a stable spatial order on overlapping windows.
    windows.sort(key=lambda w:(w[0][0].start,w[0][1].start,w[0][0].stop,w[0][1].stop))
    for ix,goal,w,core,r,pin,profile,guard in windows:
        normal[ix]=_director_mix(normal[ix],goal,steering*w)
        np.maximum(lock[ix],core,out=lock[ix])
        patches.append((ix,pin,np.tanh(2.15*profile)*pin))
        if guard is not None:
            weak.append((len(patches)-1,goal,*guard))

    # Estimate the sign of the original distance phase in each local frame.
    # Reduced reliability at soft-min boundaries lets phase grow from both sides.
    # Only coarse nodes need the seed. Compute the same centred pixel
    # differences there, keeping the original one-sided image boundaries.
    def derivative(a):
        col = np.arange(0, a.shape[1], stride)
        high = np.minimum(col+1, a.shape[1]-1)
        low = np.maximum(col-1, 0)
        out = a[::stride,high]*density - a[::stride,low]*density
        out[:,high-low == 2] *= .5
        return out
    gx,gy = derivative(seed),derivative(seed.T).T
    node = normal[samp]
    projection = gx*node.real + gy*node.imag
    sign = np.where(projection<0,np.float32(-1),np.float32(1))
    seed_phase = _cis(TAU*seed[samp]*density*sign)
    trust = np.exp(-10*(np.hypot(gx,gy)*pitch-1)**2)
    trust *= np.minimum(1.,np.abs(projection)*pitch)**4
    del gx,gy,projection,sign
    for ix,goal,w,core,r,pin,profile,guard in windows:
        # Align local window samples to the common coarse grid, even when
        # the window is cropped against the left or bottom of the domain.
        dst=tuple(slice((s.start+stride-1)//stride,(s.stop+stride-1)//stride) for s in ix)
        local=tuple(slice((-s.start)%stride,None,stride) for s in ix)
        rev=(np.conj(goal[local])*node[dst]).real < 0
        folded=-_cis(TAU*r[local]*np.where(rev,np.float32(-1),np.float32(1)))
        seed_phase[dst]=_unit((1-w[local])*seed_phase[dst]+w[local]*folded)
    del windows
    keep=(~blank[samp]).astype('f')
    if protect is not None:
        keep=np.maximum(keep,protect[samp])
    fixed=np.maximum(lock[samp],keep)
    del lock
    coarse=mask[samp].astype('f',copy=True)
    reference=normal[samp]
    if ordinary and displacement is not None:
        reference,seed_phase=_carry(reference,seed_phase,displacement,stride/pitch,fixed)
    n=_directions(reference,fixed,coarse,48,bend)
    n=_compress(n,coarse,fixed,relax,stiff,kb)
    n=_director_mix(n,normal[samp],keep)
    if progress:
        progress(29)
    z=seed_phase*np.maximum(fixed**4, seed_weight*np.maximum(.01,trust))
    strengths=anchor*fixed**3+keep*3.
    n,z=_equilibrate(n,z,seed_phase,strengths,coarse,fixed,stride/pitch,cycles,torque)
    if progress:
        progress(33)
    if stats is not None:
        stats.update(stride=int(stride),grid=list(n.shape),folds=len(patches),fronts=fronts)
    u=_expand(z,n,normal,stride,pitch)
    for index,goal,strength,ends in weak:
        ix,pin,pattern=patches[index]
        agreement=hp._agreement(strength,(goal.conj()*normal[ix]).real,ends)
        patches[index]=(ix,pin*agreement,pattern*agreement)
    # Preserve the XPBD input on the actual pads. Only Gabor may sample across the rim.
    if not np.all(blank):
        pad=~blank
        u[pad]=np.cos(TAU*density*seed[pad])
        normal[pad]=-ty[pad]+1j*tx[pad]
    return u,normal.imag.copy(),-normal.real,patches

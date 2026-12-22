# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Quasi-static displacement in a shared 2D elastic sheet, in units of one pitch."""
import numpy as np


def _loads(shape, geom, h):
    # Store nearest two expanding fronts. Distances are negative inside a front.
    yy,xx=shape
    d1=np.full(shape,1000.,'f')
    d2=d1.copy()
    n1=np.zeros(shape,'F')
    n2=n1.copy()
    pin=np.zeros(shape,'f')
    def insert(s,sd,vector):
        closer=sd<d1[s]
        second=(sd<d2[s])&~closer
        d2[s]=np.where(closer,d1[s],np.where(second,sd,d2[s]))
        n2[s]=np.where(closer,n1[s],np.where(second,vector,n2[s]))
        d1[s]=np.minimum(d1[s],sd)
        n1[s]=np.where(closer,vector,n1[s])
    for front in geom:
        if len(front)==4:
            # Ordinary flow lines use a strip of the requested falloff width.
            poly,cyclic,soft,strength=front
            ext=soft+14.
            l,b=np.maximum(np.floor((np.min(poly,axis=0)-ext)/h).astype(int),0)
            r,t=np.minimum(np.ceil((np.max(poly,axis=0)+ext)/h).astype(int)+1,[xx,yy])
            if min(r-l,t-b)<3:
                continue
            s=np.s_[b:t,l:r]
            x=np.arange(l,r,dtype='f')[None,:]*h
            y=np.arange(b,t,dtype='f')[:,None]*h
            d2min=np.full((t-b,r-l),np.inf,'f')
            if cyclic:
                poly=np.vstack([poly,poly[0]])
            for start,end in zip(poly,poly[1:]):
                dx,dy=end-start
                u=np.clip(((x-start[0])*dx+(y-start[1])*dy)/max(dx*dx+dy*dy,1.e-10),0.,1.)
                np.minimum(d2min,(x-start[0]-u*dx)**2+(y-start[1]-u*dy)**2,out=d2min)
            d=np.sqrt(d2min)
            gy,gx=np.gradient(d,h)
            pin[s]+=np.exp(-.5*d*d)
            insert(s,d-soft,strength*(gx+1j*gy)/np.maximum(.2,np.hypot(gx,gy)))
            continue
        cx,cy,ax,ay,radius,soft,strength=front
        radius = max(1., radius)
        length = min(10.,1.5*radius)
        influence = radius + soft
        reach = influence+length+12
        l,b=np.maximum(np.floor((np.array([cx,cy])-reach)/h).astype(int),0)
        r,t=np.minimum(np.ceil((np.array([cx,cy])+reach)/h).astype(int)+1,[xx,yy])
        if r<=l or t<=b:
            continue
        s=np.s_[b:t,l:r]
        x=np.arange(l,r,dtype='f')[None,:]*h-cx
        y=np.arange(b,t,dtype='f')[:,None]*h-cy
        proj=np.clip(ax*x+ay*y,0.,length)
        nx=x-ax*proj
        ny=y-ay*proj
        d=np.hypot(nx,ny)
        pin[s]+=np.exp(-.5*(x*x+y*y)/(1.25+.12*radius)**2)
        normal=(nx+1j*ny)/np.maximum(d,.2)
        insert(s,d-influence,normal*strength)
    # Press on the two sides of the contact. The middle is free to slide.
    overlap=np.maximum(-(d1+d2),0)
    side=(d2-d1)*.13
    pressure=np.tanh(.16*overlap)*side*np.exp(.5*(1-side*side))
    return .5*pressure*(n1-n2),pin


def _diff(x,y):
    return x[1:,1:]-x[1:,:-1]+x[:-1,1:]-x[:-1,:-1]+y[1:,1:]-y[:-1,1:]+y[1:,:-1]-y[:-1,:-1]


def _bulk(u):
    div=.25*_diff(u.real,u.imag)
    grad=np.zeros_like(u)
    grad[1:,1:]+=div*(1+1j)
    grad[:-1,:-1]-=div*(1+1j)
    grad[1:,:-1]+=div*(-1+1j)
    grad[:-1,1:]+=div*(1-1j)
    return grad


def displacement(shape, geom, h, free, strength=1.0, area=4.0, stats=None):
    # Inverse displacement for pulling the rest pattern into compressed space.
    force,pin=_loads(shape,geom,h)
    if not np.any(force):
        return np.zeros(shape, dtype=np.complex64)
    u=np.zeros(shape,'F')
    h2=h*h
    drag=.08+pin*.65
    dt=1.0/(5.+2*area+max(float(drag.max()),1.1)*h2)
    velocity=u.copy()
    for _ in range(78):
        grad=area*_bulk(u)
        for s,t in [(np.s_[1:,:],np.s_[:-1,:]),(np.s_[:,1:],np.s_[:,:-1])]:
            d=u[s]-u[t]
            grad[s]+=d
            grad[t]-=d
        grad+=h2*(drag*u-.36*strength*force)
        velocity=free*(.8*velocity-dt*grad)
        u=free*(u+velocity)
    # Bound the Lipschitz constant of a bilinear reconstruction by its
    # maximum column lengths. Keep the inverse map one-to-one.
    bound=np.hypot(np.max(np.abs(np.diff(u,axis=0))),np.max(np.abs(np.diff(u,axis=1))))/h
    u*=min(1.,.42/max(1e-6,bound),2.5/max(1e-6,float(np.abs(u).max())))
    if stats is not None:
        stats.update(contact_peak_pitch=float(np.max(np.abs(u))),
                     contact_slope_bound=float(min(bound,.42)))
    return u


def sample(u,ix,stride):
    x=np.minimum(np.arange(ix[1].start,ix[1].stop,dtype='f')/stride,u.shape[1]-1)
    y=np.minimum(np.arange(ix[0].start,ix[0].stop,dtype='f')/stride,u.shape[0]-1)[:,None]
    x0=np.minimum(x.astype('i'),u.shape[1]-2)
    y0=np.minimum(y.astype('i'),u.shape[0]-2)
    fx=(x-x0).astype('f')
    fy=(y-y0).astype('f')
    return ((1-fx)*u[y0,x0]+fx*u[y0,x0+1])*(1-fy)+((1-fx)*u[y0+1,x0]+fx*u[y0+1,x0+1])*fy

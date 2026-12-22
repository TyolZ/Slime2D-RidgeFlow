# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Live UV transfer. Choose a sampling grid on edit, never in the frame handler."""
import math

import bpy
import numpy as np

from . import ownership, pad_ops, solver_gn, surface_map, uv_wall

MAX_LEVEL = 7
# After one subdivision each face corner produces one quad, then four per level.
MAX_QUADS = 32768
SOCKET = "Preview Subdiv"
GUARD = "slime2d_live_budget_v1"


def budget(corners):
    if corners <= 0 or corners > MAX_QUADS:
        return 0
    return min(MAX_LEVEL, 1 + ((MAX_QUADS // corners).bit_length() - 1) // 2)


def island_spacing(mesh, uv_name, mask_name):
    """Large edges on the bound island only. Never take a step across a seam."""
    mask = mesh.attributes.get(mask_name)
    uv = mesh.uv_layers.get(uv_name)
    if not uv or not mask or mask.domain != 'FACE' or mask.data_type != 'FLOAT':
        return None
    selected = np.empty(len(mesh.polygons), 'f')
    mask.data.foreach_get('value', selected)
    selected = selected > .5
    if not selected.any():
        return None
    first = np.empty(len(selected), np.int32)
    mesh.polygons.foreach_get('loop_start', first)
    end = np.r_[first[1:], np.int32(len(mesh.loops))]
    first, end = first[selected], end[selected]
    xy = np.empty(len(mesh.loops)*2, 'f')
    uv.data.foreach_get('uv', xy)
    xy = xy.reshape(-1, 2)
    nxt = np.arange(1, len(xy)+1, dtype=np.int32)
    nxt[end-1] = first
    nxt[-1] = min(nxt[-1], len(xy)-1)
    delta = xy[nxt] - xy
    length = np.hypot(delta[:, 0], delta[:, 1])
    # Alternating start/end indices exclude every gap, including other islands.
    longest = np.maximum.reduceat(np.r_[length, 0.], np.column_stack((first,end)).ravel())[::2]
    good = longest[np.isfinite(longest) & (longest > 1e-8)]
    if not good.size:
        return None
    # A lone stretched outlier must not force the whole object up several levels.
    return float(min(np.percentile(good, 95)*2., good.max()))


def pad_radius(obj):
    """Minor radius from the actual outer rings, independent of translation and rotation."""
    if obj is None or obj.type != 'MESH' or obj.data.is_editmode:
        return None
    count = len(obj.data.vertices)
    if not count or count % pad_ops.PER:
        return None
    xy = np.empty(count*3, 'f')
    obj.data.vertices.foreach_get('co', xy)
    outer = xy.reshape(-1, pad_ops.PER, 3)[:, -pad_ops.NSEG:, :2]
    d = outer - outer.mean(axis=1, keepdims=True)
    r = np.linalg.norm(d, axis=2).min(axis=1)
    valid = r[np.isfinite(r) & (r > 1e-6)]
    return float(valid.min()) if valid.size else None


def request(cfg, target):
    if cfg.is_frozen or cfg.display_mode != 'LIVE':
        return 0, '休眠或 L4 模式，已暂停预览细分'
    if not cfg.preview_auto:
        return int(cfg.preview_subdiv), ''
    if target.data.is_editmode:
        return 0, '请退出目标编辑模式后重算'
    if not budget(len(target.data.loops)):
        return 0, '面数保护，沿用现有网格'
    radius = pad_radius(cfg.slime_obj_ref)
    if radius is None:
        return 0, '无有效圆片，暂停细分'
    edge = island_spacing(target.data, cfg.active_uv_name, cfg.island_attr_name)
    if not edge:
        return 0, '请更新指定 UV 岛后重算'
    # Roughly 18 samples per short radius. The field (distance, not the cosine
    # itself) is interpolated on triangles. It does not need texture resolution.
    level = max(0, math.ceil(math.log2(edge * cfg.sim_scale * 18. / radius)))
    return level, ''


def _transfer_input(ng):
    candidates = [n for n in ng.nodes if n.bl_idname == 'GeometryNodeInputNamedAttribute'
                  and n.data_type == 'FLOAT_VECTOR' and not n.inputs[0].is_linked]
    return candidates[0] if len(candidates) == 1 else None


def bind_uv(cfg):
    """Updating the wall can also change the group's chosen UV layer."""
    ng = cfg.uv_transfer_ng_ref
    if ng and ng.get(GUARD) and ownership.is_owned_by(ng, cfg.group_uid, role='uv_transfer_ng'):
        uv = _transfer_input(ng)
        if uv and uv.inputs[0].default_value != cfg.active_uv_name:
            uv.inputs[0].default_value = cfg.active_uv_name


def _share_samples(ng, sub):
    """Only reuse a vertex sample when all its face corners agree in UV space.

    Detect seams on the evaluated geometry. Always store the result on CORNER.
    """
    uv = _transfer_input(ng)
    stores = [n for n in ng.nodes if n.bl_idname == 'GeometryNodeStoreNamedAttribute'
              and n.domain == 'CORNER' and n.data_type == 'FLOAT']
    if not uv or len(stores) != 1 or not stores[0].inputs[3].is_linked:
        return
    slot = stores[0].inputs[3]
    original = slot.links[0].from_socket
    if original.node.type != 'MATH' or original.node.operation != 'SUBTRACT':
        return
    b = solver_gn.GNBuilder(ng)

    def point(value, kind, xy):
        node = b.add('GeometryNodeFieldOnDomain', xy, data_type=kind, domain='POINT')
        b.link(value, node.inputs[0])
        return node.outputs[0]

    vec = uv.outputs[0]
    averaged = point(vec, 'FLOAT_VECTOR', (-640,-740))
    delta = b.vmath('DISTANCE', averaged, vec, loc=(-430,-740))
    stat = b.add('GeometryNodeAttributeStatistic', (-220,-740), data_type='FLOAT', domain='CORNER')
    b.link(sub.outputs[0], stat.inputs['Geometry'])
    b.link(delta, stat.inputs['Attribute'])
    split = b.cmp('FLOAT','GREATER_THAN',stat.outputs['Max'],1e-7,loc=(0,-740))
    shared = point(original, 'FLOAT', (500,-340))
    switch = b.sw('FLOAT',split,shared,original,loc=(720,-310))
    switch.node.label = 'UV 接缝保留逐角采样'
    stores[0].location.x = 950
    for n in ng.nodes:
        if n.type == 'GROUP_OUTPUT':
            n.location.x = 1190
    b.link(switch, slot)


def _edge_fade(cfg):
    """Migrate only the original LIVE alpha ramp, leave custom groups alone."""
    ng = cfg.bump_sh_ng_ref
    if not ng or ng.library or not ownership.is_owned_by(ng, cfg.group_uid, role='bump_sh_ng'):
        return
    ramps = [n for n in ng.nodes if n.type == 'MAP_RANGE' and n.interpolation_type == 'SMOOTHSTEP']
    if len(ramps) != 1 or not ramps[0].inputs['Value'].is_linked:
        return
    ramp = ramps[0]
    attr = ramp.inputs['Value'].links[0].from_node
    if attr.type != 'ATTRIBUTE' or attr.attribute_name != cfg.phi_attr_name:
        return
    lo, hi = ramp.inputs['From Min'], ramp.inputs['From Max']
    if not lo.is_linked and not hi.is_linked and abs(lo.default_value+.015)<1e-6 and abs(hi.default_value-.025)<1e-6:
        lo.default_value, hi.default_value = uv_wall.LIVE_FADE


def protect(ng):
    """Cap even if an earlier modifier or a subsequent edit changes topology."""
    # The builder may reuse an owned group, clearing nodes but retaining ID props.
    if ng.get(GUARD) and any(n.get(GUARD) for n in ng.nodes):
        return True
    sub = [n for n in ng.nodes if n.bl_idname == 'GeometryNodeSubdivideMesh']
    if len(sub) != 1:
        return False
    sub = sub[0]
    pins = sub.inputs[1].links
    if (len(pins) != 1 or pins[0].from_node.type != 'GROUP_INPUT'
            or pins[0].from_socket.name != SOCKET or not sub.inputs[0].links):
        return False  # don't overwrite a custom graph
    geo = sub.inputs[0].links[0].from_socket
    level = pins[0].from_socket
    socket = ng.interface.items_tree.get(SOCKET)
    if socket is None:
        return False
    socket.max_value = MAX_LEVEL
    # max(0, floor(log_4(4 * MAX_QUADS / max(1, N_corners)))).
    size = ng.nodes.new("GeometryNodeAttributeDomainSize")
    size.component = 'MESH'
    size.location = (-1360, 700)
    size.label = '实时细分 · 输入网格'
    ng.links.new(geo, size.inputs[0])

    def op(x, operation, left, right=None):
        n = ng.nodes.new("ShaderNodeMath")
        n.operation = operation
        n.location = (x, 700)
        for i, v in enumerate((left, right)):
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = v
            elif v is not None:
                ng.links.new(v, n.inputs[i])
        return n.outputs[0]

    corners = op(-1180, 'MAXIMUM', size.outputs[3], 1)
    ratio = op(-1000, 'DIVIDE', 4 * MAX_QUADS, corners)
    power = op(-820, 'LOGARITHM', ratio, 4)
    cap = op(-460, 'FLOOR', op(-640, 'MAXIMUM', power, 0))
    bounded = op(-280, 'MINIMUM', level, cap)
    bounded.node[GUARD] = True
    bounded.node.label = '实时细分 · 面数保护'
    ng.links.new(bounded, sub.inputs[1])
    _share_samples(ng, sub)
    ng[GUARD] = True
    return True


def update(scene, target, *, activate=None):
    """Allocate a single subdivision step before the first managed UV transfer.

    Old groups keep their original, independent modifier values until opted in.
    An existing legacy level counts against the new groups' available budget.
    """
    if not target or target.type != 'MESH' or not scene:
        return
    active = []
    reserved = 0
    changed = False
    for cfg in scene.slime2d_groups:
        if cfg.target_obj != target:
            continue
        ng = cfg.uv_transfer_ng_ref
        if not ng or not ownership.is_owned_by(ng, cfg.group_uid, role="uv_transfer_ng"):
            continue
        mod, status = uv_wall.resolve_owned_uv_transfer_modifier(
            target, cfg.group_uid, ng, cfg.uv_transfer_mod_name)
        if status != 'EXACT' or not mod:
            continue
        current = int(solver_gn.get_gn_modifier_input_on_mod(mod, SOCKET, 0))
        if not ng.get(GUARD) and cfg == activate and cfg.preview_auto:
            # Refuse to edit a node tree also used by another modifier.
            users = sum(1 for ob in bpy.data.objects for m in ob.modifiers
                        if m.type == 'NODES' and m.node_group == ng)
            if users == 1 and not ng.library and protect(ng):
                _edge_fade(cfg)
                bind_uv(cfg)
                changed = True
            else:
                cfg.preview_note = '旧节点共享或已修改，保留原细分'
        if not ng.get(GUARD):
            if cfg == activate and not cfg.preview_auto:
                value = min(4, budget(len(target.data.loops)), int(cfg.preview_subdiv))
                if current != value:
                    solver_gn.set_gn_modifier_input_on_mod(mod, SOCKET, value)
                    current = value
                    changed = True
                cfg.preview_note = ('旧组细分受限，可勾选自动预览细分'
                                    if value != cfg.preview_subdiv else '')
            if mod.show_viewport or mod.show_render:
                reserved += current
            continue
        if not mod.show_viewport:
            cfg.preview_note = '修改器已隐藏'
            if current:
                solver_gn.set_gn_modifier_input_on_mod(mod, SOCKET, 0)
                changed = True
            continue
        wanted, note = request(cfg, target)
        active.append((target.modifiers.find(mod.name),cfg,mod,current,wanted,note))

    if active:
        active.sort(key=lambda row: row[0])
        wanted = max(x[4] for x in active)
        cap = budget(len(target.data.loops))
        level = max(0, min(wanted, cap) - reserved)
        # Lower downstream inputs before raising the first. No compounding.
        for index, cfg, mod, current, desired, note in reversed(active):
            value = level if index == active[0][0] else 0
            if current != value:
                solver_gn.set_gn_modifier_input_on_mod(mod, SOCKET, value)
                changed = True
            cfg.preview_effective = level + reserved
            if not note and desired > cap:
                note = '已限制细分，保护交互速度'
            if not note and (len(active) > 1 or reserved):
                note = '同一模型共用细分'
            cfg.preview_note = note
    if changed:
        target.update_tag()
        surface_map.invalidate_mapper_cache(target.name)

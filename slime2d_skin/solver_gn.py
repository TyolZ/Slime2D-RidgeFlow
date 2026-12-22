# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D Pure Geometry Nodes 2D Incompressible XPBD Solver Builder (Blender 4.2+ / 5.2+)
"""
import math
import bpy
from . import diagnostics
from . import pad_ops, ownership

NSEG = pad_ops.NSEG


class GNBuilder:
    def __init__(self, ng):
        self.ng = ng
        self.nodes = ng.nodes
        self.links = ng.links

    def add(self, bl_idname, loc=(0, 0), label="", **kwargs):
        n = self.nodes.new(bl_idname)
        n.location = loc
        if label:
            n.label = label
        for k, v in kwargs.items():
            setattr(n, k, v)
        return n

    def link(self, out_sock, in_sock):
        return self.links.new(out_sock, in_sock)

    def attr(self, name, dtype='FLOAT', loc=(0, 0)):
        n = self.add("GeometryNodeInputNamedAttribute", loc, data_type=dtype)
        n.inputs[0].default_value = name
        return n.outputs[0]

    def pos(self, loc=(0, 0)):
        return self.add("GeometryNodeInputPosition", loc).outputs[0]

    def field_at(self, val_sock, idx_sock, dtype='FLOAT_VECTOR', loc=(0, 0)):
        n = self.add("GeometryNodeFieldAtIndex", loc, data_type=dtype, domain='POINT')
        self.link(val_sock, n.inputs[0])
        self.link(idx_sock, n.inputs[1])
        return n.outputs[0]

    def vmath(self, op, a=None, b=None, scale=None, loc=(0, 0)):
        n = self.add("ShaderNodeVectorMath", loc, operation=op)
        if a is not None:
            if isinstance(a, (tuple, list)):
                n.inputs[0].default_value = a
            else:
                self.link(a, n.inputs[0])
        if b is not None:
            if isinstance(b, (tuple, list)):
                n.inputs[1].default_value = b
            else:
                self.link(b, n.inputs[1])
        if scale is not None:
            if isinstance(scale, (int, float)):
                n.inputs[3].default_value = scale
            else:
                self.link(scale, n.inputs[3])
        if op in ('DOT_PRODUCT', 'LENGTH', 'DISTANCE'):
            return n.outputs[1]
        return n.outputs[0]

    def math(self, op, a=None, b=None, loc=(0, 0)):
        n = self.add("ShaderNodeMath", loc, operation=op)
        if a is not None:
            if isinstance(a, (int, float)):
                n.inputs[0].default_value = a
            else:
                self.link(a, n.inputs[0])
        if b is not None:
            if isinstance(b, (int, float)):
                n.inputs[1].default_value = b
            else:
                self.link(b, n.inputs[1])
        return n.outputs[0]

    def cmp(self, dtype, op, a, b, loc=(0, 0)):
        n = self.add("FunctionNodeCompare", loc, data_type=dtype, operation=op)
        if isinstance(a, (int, float)):
            n.inputs[0].default_value = a
        else:
            self.link(a, n.inputs[0])
        if isinstance(b, (int, float)):
            n.inputs[1].default_value = b
        else:
            self.link(b, n.inputs[1])
        return n.outputs[0]

    def bmath(self, op, a, b=None, loc=(0, 0)):
        n = self.add("FunctionNodeBooleanMath", loc, operation=op)
        self.link(a, n.inputs[0])
        if b is not None:
            self.link(b, n.inputs[1])
        return n.outputs[0]

    def sw(self, itype, cond, false_val, true_val, loc=(0, 0)):
        n = self.add("GeometryNodeSwitch", loc, input_type=itype)
        self.link(cond, n.inputs[0])
        if isinstance(false_val, (int, float, tuple)):
            n.inputs[1].default_value = false_val
        else:
            self.link(false_val, n.inputs[1])
        if isinstance(true_val, (int, float, tuple)):
            n.inputs[2].default_value = true_val
        else:
            self.link(true_val, n.inputs[2])
        return n.outputs[0]

    def sep_xyz(self, vec, loc=(0, 0)):
        n = self.add("ShaderNodeSeparateXYZ", loc)
        self.link(vec, n.inputs[0])
        return n.outputs[0], n.outputs[1], n.outputs[2]

    def comb_xyz(self, x=0.0, y=0.0, z=0.0, loc=(0, 0)):
        n = self.add("ShaderNodeCombineXYZ", loc)
        for i, val in enumerate((x, y, z)):
            if isinstance(val, (int, float)):
                n.inputs[i].default_value = val
            else:
                self.link(val, n.inputs[i])
        return n.outputs[0]

    def zero_z(self, vec, loc=(0, 0)):
        return self.vmath('MULTIPLY', vec, (1.0, 1.0, 0.0), loc=loc)

    def acc_total(self, val, group_id, dtype='FLOAT', loc=(0, 0)):
        n = self.add("GeometryNodeAccumulateField", loc, data_type=dtype, domain='POINT')
        self.link(val, n.inputs[0])
        self.link(group_id, n.inputs[1])
        return n.outputs[2]

    def mix_vec(self, fac, a, b, loc=(0, 0)):
        n = self.add("ShaderNodeMix", loc, data_type='VECTOR')
        if isinstance(fac, (int, float)):
            n.inputs[0].default_value = fac
        else:
            self.link(fac, n.inputs[0])
        self.link(a, n.inputs[4])
        self.link(b, n.inputs[5])
        return n.outputs[1]

    def set_pos(self, geo, sel=None, pos=None, offset=None, loc=(0, 0), label=""):
        n = self.add("GeometryNodeSetPosition", loc, label=label)
        self.link(geo, n.inputs[0])
        if sel is not None:
            self.link(sel, n.inputs[1])
        if pos is not None:
            self.link(pos, n.inputs[2])
        if offset is not None:
            self.link(offset, n.inputs[3])
        return n.outputs[0]

    def store_attr(self, geo, name, val, dtype='FLOAT_VECTOR', sel=None, loc=(0, 0), label=""):
        n = self.add("GeometryNodeStoreNamedAttribute", loc, label=label, data_type=dtype, domain='POINT')
        self.link(geo, n.inputs[0])
        if sel is not None:
            self.link(sel, n.inputs[1])
        n.inputs[2].default_value = name
        self.link(val, n.inputs[3])
        return n.outputs[0]


def set_gn_modifier_input_on_mod(mod, sock_name, value):
    """Blender 4.2 LTS ~ 5.2+ compatible Geometry Nodes modifier input setter on a Modifier instance."""
    if mod is None or mod.type != 'NODES' or mod.node_group is None:
        return False
    for s in mod.node_group.interface.items_tree:
        if getattr(s, "item_type", None) == 'SOCKET' and getattr(s, "in_out", None) == 'INPUT' and s.name == sock_name:
            if hasattr(mod, "properties") and hasattr(mod.properties, "inputs") and hasattr(mod.properties.inputs, s.identifier):
                getattr(mod.properties.inputs, s.identifier).value = value
            else:
                mod[s.identifier] = value
            return True
    return False


def get_gn_modifier_input_on_mod(mod, sock_name, default=None):
    """Blender 4.2 LTS ~ 5.2+ compatible Geometry Nodes modifier input reader on a Modifier instance."""
    if mod is None or mod.type != 'NODES' or mod.node_group is None:
        return default
    for s in mod.node_group.interface.items_tree:
        if getattr(s, "item_type", None) == 'SOCKET' and getattr(s, "in_out", None) == 'INPUT' and s.name == sock_name:
            try:
                if hasattr(mod, "properties") and hasattr(mod.properties, "inputs") and hasattr(mod.properties.inputs, s.identifier):
                    return getattr(mod.properties.inputs, s.identifier).value
                if s.identifier in mod:
                    return mod[s.identifier]
            except (AttributeError, TypeError, KeyError, ReferenceError, RuntimeError) as exc:
                diagnostics.report("solver_gn.input", exc)
            return getattr(s, "default_value", default)
    return default


def set_gn_modifier_input(ob, mod_name, sock_name, value):
    """Blender 4.2 LTS ~ 5.2+ safe modifier input setter by modifier name."""
    if ob is None:
        return False
    mod = ob.modifiers.get(mod_name)
    if set_gn_modifier_input_on_mod(mod, sock_name, value):
        ob.update_tag()
        return True
    return False


def build_xpbd_node_group(ng_name, ctrl_col, wall_obj, pad_mat=None, baffle_obj=None,
                          group_uid=""):
    """
    Build the complete Arbitrary-N, Edit-Mode-Aware, Rotation & Shape-Matching 2D XPBD Solver,
    with 2D UV Wall SDF + 1D Guide Baffle Edge Collision.
    """
    # Let Blender allocate a unique ID. Never edit a previous or shared tree in place.
    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    ng.is_modifier = True
    if group_uid:
        ownership.tag_owned(ng, group_uid, "xpbd_ng")
    B = GNBuilder(ng)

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

    add_in("Control Collection", 'NodeSocketCollection', ctrl_col)
    add_in("Iterations", 'NodeSocketInt', 12, 1, 60)
    add_in("Interior Polish", 'NodeSocketInt', 4, 0, 20)
    add_in("Traction", 'NodeSocketFloat', 25.0, 0.0, 200.0)
    add_in("Rotation Stiffness", 'NodeSocketFloat', 4.0, 0.0, 20.0)
    add_in("Hardness", 'NodeSocketFloat', 0.35, 0.0, 1.0)
    add_in("Deformability", 'NodeSocketFloat', 0.75, 0.0, 1.0)
    add_in("Damping", 'NodeSocketFloat', 0.24, 0.0, 0.98)
    add_in("Max Speed", 'NodeSocketFloat', 3.5, 0.1, 20.0)
    add_in("Perimeter Stiffness", 'NodeSocketFloat', 0.45, 0.0, 0.5)
    add_in("Area Stiffness", 'NodeSocketFloat', 0.85, 0.0, 1.0)
    add_in("Disk Gap", 'NodeSocketFloat', 0.035, 0.0, 0.4)
    add_in("Enable Wall", 'NodeSocketBool', True)
    add_in("Wall Object", 'NodeSocketObject', wall_obj)
    add_in("Wall Margin", 'NodeSocketFloat', 0.025, 0.0, 0.3)
    add_in("Interior Relax", 'NodeSocketFloat', 0.90, 0.0, 1.0)
    add_in("Enable Baffles", 'NodeSocketBool', True)
    add_in("Baffle Object", 'NodeSocketObject', baffle_obj)
    add_in("Baffle Margin", 'NodeSocketFloat', 0.035, 0.005, 0.25)

    gin = B.add("NodeGroupInput", (-4200, 0))
    gout = B.add("NodeGroupOutput", (4900, 0))

    s_geo_in = gin.outputs["Geometry"]
    s_ctrl_col = gin.outputs["Control Collection"]
    s_iters = gin.outputs["Iterations"]
    s_polish = gin.outputs["Interior Polish"]
    s_tract = gin.outputs["Traction"]
    s_rot_k = gin.outputs["Rotation Stiffness"]
    s_hard = gin.outputs["Hardness"]
    s_deform = gin.outputs["Deformability"]
    s_damp = gin.outputs["Damping"]
    s_maxspd = gin.outputs["Max Speed"]
    s_k_perim = gin.outputs["Perimeter Stiffness"]
    s_k_area = gin.outputs["Area Stiffness"]
    s_gap = gin.outputs["Disk Gap"]
    s_en_wall = gin.outputs["Enable Wall"]
    s_wall_obj = gin.outputs["Wall Object"]
    s_wall_m = gin.outputs["Wall Margin"]
    s_relax = gin.outputs["Interior Relax"]
    s_en_baf = gin.outputs["Enable Baffles"]
    s_baf_obj = gin.outputs["Baffle Object"]
    s_baf_m = gin.outputs["Baffle Margin"]

    # ---- Collection Info for arbitrary N empties ----
    ci = B.add("GeometryNodeCollectionInfo", (-3700, -1100), transform_space='RELATIVE')
    B.link(s_ctrl_col, ci.inputs[0])
    ci.inputs[1].default_value = True
    ci.inputs[2].default_value = False
    ctrl_insts = ci.outputs[0]

    ds = B.add("GeometryNodeAttributeDomainSize", (-3450, -1000), component='INSTANCES')
    B.link(ctrl_insts, ds.inputs[0])
    s_ndisks = ds.outputs[5]

    def sample_ctrl_pos(bid_sock, x, y):
        si = B.add("GeometryNodeSampleIndex", (x, y), data_type='FLOAT_VECTOR', domain='INSTANCE')
        B.link(ctrl_insts, si.inputs[0])
        B.link(B.pos((x - 160, y - 60)), si.inputs[1])
        B.link(bid_sock, si.inputs[2])
        return B.zero_z(si.outputs[0], loc=(x + 180, y))

    def sample_ctrl_rotz(bid_sock, x, y):
        rot = B.add("GeometryNodeInputInstanceRotation", (x - 380, y - 60))
        r2e = B.add("FunctionNodeRotationToEuler", (x - 220, y - 60))
        B.link(rot.outputs[0], r2e.inputs[0])
        _, _, rz = B.sep_xyz(r2e.outputs[0], (x - 80, y - 60))
        si = B.add("GeometryNodeSampleIndex", (x + 80, y), data_type='FLOAT', domain='INSTANCE')
        B.link(ctrl_insts, si.inputs[0])
        B.link(rz, si.inputs[1])
        B.link(bid_sock, si.inputs[2])
        return si.outputs[0]

    # Pre-extract 2D closed-polygon wall boundary edges ONCE outside loops
    oi_wall = B.add("GeometryNodeObjectInfo", (-3700, -1550), transform_space='RELATIVE')
    B.link(s_wall_obj, oi_wall.inputs[0])
    wall_faces_geo = oi_wall.outputs[4]
    edge_nb = B.add("GeometryNodeInputMeshEdgeNeighbors", (-3500, -1700))
    sep_wall_edges = B.add("GeometryNodeSeparateGeometry", (-3250, -1600), domain='EDGE')
    B.link(wall_faces_geo, sep_wall_edges.inputs[0])
    B.link(B.cmp('INT', 'EQUAL', edge_nb.outputs[0], 1, loc=(-3360, -1700)), sep_wall_edges.inputs[1])
    wall_edges_geo = sep_wall_edges.outputs[0]

    # Pre-read 1D Guide Baffle edge mesh ONCE outside loops
    oi_baf = B.add("GeometryNodeObjectInfo", (-3700, -1850), transform_space='RELATIVE')
    B.link(s_baf_obj, oi_baf.inputs[0])
    baffle_edges_geo = oi_baf.outputs[4]

    # =======================================================================
    # [PRE-SIM] Edit-Mode-Aware Dynamic Rest State (runs on Frame 0!)
    # =======================================================================
    g0 = B.set_pos(s_geo_in, pos=B.zero_z(B.pos((-3900, 150)), loc=(-3750, 150)), loc=(-3600, 0), label="0A. Lock Z=0")

    bid0 = B.attr("blob_id", 'INT', (-3550, -300))
    out0 = B.attr("is_outer", 'BOOLEAN', (-3550, -400))
    inxt0 = B.attr("idx_next", 'INT', (-3550, -500))
    iprv0 = B.attr("idx_prev", 'INT', (-3550, -600))
    p_init = B.pos((-3550, -200))

    g0 = B.store_attr(g0, "rest_pos", p_init, 'FLOAT_VECTOR', loc=(-3300, 0), label="0B. Dynamic rest_pos")

    c0_sum = B.acc_total(B.sw('VECTOR', out0, (0.0, 0.0, 0.0), p_init, loc=(-3300, -320)), bid0, 'FLOAT_VECTOR', loc=(-3120, -320))
    c0 = B.zero_z(B.vmath('SCALE', c0_sum, scale=1.0 / NSEG, loc=(-2940, -320)), loc=(-2780, -320))
    g0 = B.store_attr(g0, "blob_c", c0, 'FLOAT_VECTOR', loc=(-3000, 0), label="0C. Dynamic blob_c")
    g0 = B.store_attr(g0, "rest_rel", B.vmath('SUBTRACT', p_init, c0, loc=(-2780, -460)), 'FLOAT_VECTOR', loc=(-2750, 0), label="0D. Dynamic rest_rel")

    p_n0 = B.field_at(p_init, inxt0, 'FLOAT_VECTOR', (-3300, -520))
    p_p0 = B.field_at(p_init, iprv0, 'FLOAT_VECTOR', (-3300, -640))
    p_n20 = B.field_at(p_init, B.attr("idx_next2", 'INT', (-3550, -700)), 'FLOAT_VECTOR', (-3300, -720))
    p_p20 = B.field_at(p_init, B.attr("idx_prev2", 'INT', (-3550, -800)), 'FLOAT_VECTOR', (-3300, -820))
    g0 = B.store_attr(g0, "rest_L_next", B.vmath('DISTANCE', p_init, p_n0, loc=(-3100, -520)), 'FLOAT', loc=(-2500, 0), label="0E. rest_L_next")
    g0 = B.store_attr(g0, "rest_L_prev", B.vmath('DISTANCE', p_init, p_p0, loc=(-3100, -640)), 'FLOAT', loc=(-2300, 0), label="0F. rest_L_prev")
    g0 = B.store_attr(g0, "rest_L_nxt2", B.vmath('DISTANCE', p_init, p_n20, loc=(-3100, -720)), 'FLOAT', loc=(-2180, 0), label="0E2. rest_L_nxt2")
    g0 = B.store_attr(g0, "rest_L_prv2", B.vmath('DISTANCE', p_init, p_p20, loc=(-3100, -820)), 'FLOAT', loc=(-2060, 0), label="0F2. rest_L_prv2")

    x0, y0, _ = B.sep_xyz(p_init, (-3100, -920))
    xn0, yn0, _ = B.sep_xyz(p_n0, (-3100, -1040))
    a_term0 = B.math('MULTIPLY', 0.5, B.math('SUBTRACT',
                     B.math('MULTIPLY', x0, yn0, loc=(-2920, -920)),
                     B.math('MULTIPLY', y0, xn0, loc=(-2920, -1020)), loc=(-2760, -960)), loc=(-2600, -960))
    A0_dyn = B.math('MAXIMUM', B.math('ABSOLUTE', B.acc_total(B.sw('FLOAT', out0, 0.0, a_term0, loc=(-2440, -960)), bid0, 'FLOAT', loc=(-2280, -960)), loc=(-2120, -960)), 1e-4, loc=(-1960, -960))
    g0 = B.store_attr(g0, "rest_A0", A0_dyn, 'FLOAT', loc=(-1920, 0), label="0G. Dynamic rest_A0")

    R_eff = B.math('SQRT', B.math('DIVIDE', A0_dyn, math.pi, loc=(-1960, -680)), loc=(-1800, -680))
    phi_dyn = B.math('MULTIPLY', B.attr("ring_frac", 'FLOAT', (-1960, -560)), R_eff, loc=(-1640, -620))
    g0 = B.store_attr(g0, "slime_phi", phi_dyn, 'FLOAT', loc=(-1720, 0), label="0H. Dynamic slime_phi")

    init_rz = sample_ctrl_rotz(bid0, -2400, -1180)
    g0 = B.store_attr(g0, "init_rot_z", init_rz, 'FLOAT', loc=(-1500, 0), label="0I. Capture init_rot_z")

    # =======================================================================
    # [SIMULATION ZONE]
    # =======================================================================
    sim_in = B.add("GeometryNodeSimulationInput", (-1250, 0))
    sim_out = B.add("GeometryNodeSimulationOutput", (4400, 0))
    sim_in.pair_with_output(sim_out)

    B.link(g0, sim_in.inputs[0])
    set_mat = B.add("GeometryNodeSetMaterial", (4620, 0), label="Viewport Pad Material")
    set_mat.inputs[2].default_value = pad_mat or pad_ops.get_or_build_clean_pad_material()
    B.link(sim_out.outputs[0], set_mat.inputs[0])
    B.link(set_mat.outputs[0], gout.inputs[0])

    dt = B.math('MAXIMUM', sim_in.outputs[0], 1e-4, loc=(-1050, -260))
    geo = sim_in.outputs[1]

    geo = B.store_attr(geo, "prev_pos", B.pos((-1050, 180)), 'FLOAT_VECTOR', loc=(-950, 0), label="Store prev_pos")

    # ---- Step 1: Global COM Traction + Unitary Procrustes Rotation ----
    tx0 = -900
    blob_id = B.attr("blob_id", 'INT', (tx0, -420))
    is_outer = B.attr("is_outer", 'BOOLEAN', (tx0, -520))
    p_sim = B.pos((tx0, -320))

    c_cur = B.zero_z(B.vmath('SCALE', B.acc_total(B.sw('VECTOR', is_outer, (0.0, 0.0, 0.0), p_sim, loc=(tx0 + 180, -360)), blob_id, 'FLOAT_VECTOR', loc=(tx0 + 360, -360)), scale=1.0 / NSEG, loc=(tx0 + 540, -360)), loc=(tx0 + 700, -360))
    t_pos = sample_ctrl_pos(blob_id, tx0 + 200, -680)
    t_rz_now = sample_ctrl_rotz(blob_id, tx0 + 320, -900)
    dtheta_target = B.math('SUBTRACT', t_rz_now, B.attr("init_rot_z", 'FLOAT', (tx0 + 320, -1040)), loc=(tx0 + 560, -940))

    q_rel = B.zero_z(B.vmath('SUBTRACT', p_sim, c_cur, loc=(tx0 + 720, -520)), loc=(tx0 + 880, -520))
    rx_i, ry_i, _ = B.sep_xyz(B.attr("rest_rel", 'FLOAT_VECTOR', (tx0 + 720, -640)), (tx0 + 900, -660))
    qx_i, qy_i, _ = B.sep_xyz(q_rel, (tx0 + 900, -520))

    sin_sum = B.acc_total(B.sw('FLOAT', is_outer, 0.0, B.math('SUBTRACT',
                          B.math('MULTIPLY', rx_i, qy_i, loc=(tx0 + 1080, -500)),
                          B.math('MULTIPLY', ry_i, qx_i, loc=(tx0 + 1080, -600)), loc=(tx0 + 1240, -540)), loc=(tx0 + 1400, -540)), blob_id, 'FLOAT', loc=(tx0 + 1560, -540))
    cos_sum = B.acc_total(B.sw('FLOAT', is_outer, 0.0, B.math('ADD',
                          B.math('MULTIPLY', rx_i, qx_i, loc=(tx0 + 1080, -720)),
                          B.math('MULTIPLY', ry_i, qy_i, loc=(tx0 + 1080, -820)), loc=(tx0 + 1240, -760)), loc=(tx0 + 1400, -760)), blob_id, 'FLOAT', loc=(tx0 + 1560, -760))
    dtheta_cur = B.math('ARCTAN2', sin_sum, cos_sum, loc=(tx0 + 1740, -640))

    raw_err = B.math('SUBTRACT', dtheta_target, dtheta_cur, loc=(tx0 + 1900, -760))
    ang_err = B.math('ARCTAN2', B.math('SINE', raw_err, loc=(tx0 + 2060, -700)),
                     B.math('COSINE', raw_err, loc=(tx0 + 2060, -820)), loc=(tx0 + 2220, -760))

    d_ang_raw = B.math('MULTIPLY', B.math('MULTIPLY', s_rot_k, ang_err, loc=(tx0 + 2380, -760)), dt, loc=(tx0 + 2540, -760))
    d_ang = B.math('MAXIMUM', B.math('MINIMUM', d_ang_raw, 0.08, loc=(tx0 + 2700, -760)), -0.08, loc=(tx0 + 2860, -760))
    c_da = B.math('COSINE', d_ang, loc=(tx0 + 3020, -700))
    s_da = B.math('SINE', d_ang, loc=(tx0 + 3020, -820))
    cm1 = B.math('SUBTRACT', c_da, 1.0, loc=(tx0 + 3180, -700))
    dp_rot = B.comb_xyz(
        B.math('SUBTRACT', B.math('MULTIPLY', cm1, qx_i, loc=(tx0 + 3340, -640)), B.math('MULTIPLY', s_da, qy_i, loc=(tx0 + 3340, -740)), loc=(tx0 + 3500, -680)),
        B.math('ADD', B.math('MULTIPLY', s_da, qx_i, loc=(tx0 + 3340, -840)), B.math('MULTIPLY', cm1, qy_i, loc=(tx0 + 3340, -940)), loc=(tx0 + 3500, -880)),
        0.0, loc=(tx0 + 3680, -780),
    )

    tract_scale = B.math('MULTIPLY', s_tract,
                         B.math('ADD', B.math('MULTIPLY', s_deform, 0.65, loc=(tx0 + 620, -240)), 0.35, loc=(tx0 + 740, -240)),
                         loc=(tx0 + 880, -240))
    a_lin = B.vmath('SCALE', B.vmath('SUBTRACT', t_pos, c_cur, loc=(tx0 + 720, -360)), scale=tract_scale, loc=(tx0 + 960, -360))
    vel_d = B.vmath('SCALE', B.attr("vel", 'FLOAT_VECTOR', (tx0 + 2380, -340)), scale=B.math('SUBTRACT', 1.0, s_damp, loc=(tx0 + 2380, -240)), loc=(tx0 + 2560, -340))
    v_pred = B.zero_z(B.vmath('ADD', vel_d, B.vmath('SCALE', a_lin, scale=dt, loc=(tx0 + 2880, -460)), loc=(tx0 + 3040, -400)), loc=(tx0 + 3200, -400))
    ratio = B.math('MINIMUM', 1.0, B.math('DIVIDE', s_maxspd, B.math('MAXIMUM', B.vmath('LENGTH', v_pred, loc=(tx0 + 3200, -540)), 1e-6, loc=(tx0 + 3360, -540)), loc=(tx0 + 3520, -540)), loc=(tx0 + 3680, -540))
    dp_pred = B.vmath('ADD', B.vmath('SCALE', B.vmath('SCALE', v_pred, scale=ratio, loc=(tx0 + 3840, -440)), scale=dt, loc=(tx0 + 4000, -440)), dp_rot, loc=(tx0 + 4160, -520))

    geo = B.set_pos(geo, offset=dp_pred, loc=(-650, 0), label="1. Predict (COM + Unitary Rot)")

    # ---- Step 2: XPBD Physics Repeat Zone ----
    rep_in = B.add("GeometryNodeRepeatInput", (-400, 0))
    rep_out = B.add("GeometryNodeRepeatOutput", (2900, 0))
    rep_in.pair_with_output(rep_out)
    B.link(s_iters, rep_in.inputs[0])
    B.link(geo, rep_in.inputs[1])
    g = rep_in.outputs[1]

    def mk_idx_prev(x, y): return B.attr("idx_prev", 'INT', (x, y))
    def mk_idx_next(x, y): return B.attr("idx_next", 'INT', (x, y))
    def mk_is_outer(x, y): return B.attr("is_outer", 'BOOLEAN', (x, y))
    def mk_blob_id(x, y):  return B.attr("blob_id", 'INT', (x, y))

    # [2A] Outer Perimeter
    px = -200
    p_cur = B.pos((px, -300))
    p_nxt = B.field_at(p_cur, mk_idx_next(px - 150, -400), 'FLOAT_VECTOR', (px + 50, -400))
    p_prv = B.field_at(p_cur, mk_idx_prev(px - 150, -520), 'FLOAT_VECTOR', (px + 50, -520))

    def edge_corr(p_ref, p_other, L_attr, x0, y0):
        diff = B.vmath('SUBTRACT', p_other, p_ref, loc=(x0, y0))
        d = B.math('MAXIMUM', B.vmath('LENGTH', diff, loc=(x0 + 140, y0 - 60)), 1e-6, loc=(x0 + 280, y0 - 60))
        L0 = B.attr(L_attr, 'FLOAT', (x0 + 140, y0 - 140))
        fac = B.math('MULTIPLY', 0.5, B.math('SUBTRACT', 1.0, B.math('DIVIDE', L0, d, loc=(x0 + 420, y0 - 100)), loc=(x0 + 560, y0 - 100)), loc=(x0 + 700, y0 - 100))
        return B.vmath('SCALE', diff, scale=fac, loc=(x0 + 840, y0))

    dp_perim = B.zero_z(B.vmath('SCALE', B.vmath('ADD', edge_corr(p_cur, p_nxt, "rest_L_next", px + 220, -340),
                                                 edge_corr(p_cur, p_prv, "rest_L_prev", px + 220, -600),
                                                 loc=(px + 1200, -460)), scale=s_k_perim, loc=(px + 1350, -460)), loc=(px + 1500, -460))
    g = B.set_pos(g, sel=mk_is_outer(px + 1350, -250), offset=dp_perim, loc=(0, 0), label="2A. Outer Perimeter")

    # [2B] Shape-Preserving 2-Hop XPBD Chord Bending (floor 0.18 prevents folding!)
    bx = 200
    pb = B.pos((bx, -900))
    pb_n2 = B.field_at(pb, B.attr("idx_next2", 'INT', (bx - 120, -1000)), 'FLOAT_VECTOR', (bx + 60, -1000))
    pb_p2 = B.field_at(pb, B.attr("idx_prev2", 'INT', (bx - 120, -1120)), 'FLOAT_VECTOR', (bx + 60, -1120))
    k_bend_eff = B.math('ADD', B.math('MULTIPLY', s_deform, -0.28, loc=(bx + 960, -900)), 0.46, loc=(bx + 1120, -900))
    dp_bend = B.zero_z(B.vmath('SCALE', B.vmath('ADD', edge_corr(pb, pb_n2, "rest_L_nxt2", bx + 220, -960),
                                                edge_corr(pb, pb_p2, "rest_L_prv2", bx + 220, -1180),
                                                loc=(bx + 1120, -1060)), scale=k_bend_eff, loc=(bx + 1280, -1060)), loc=(bx + 1440, -1060))
    g = B.set_pos(g, sel=mk_is_outer(bx + 1280, -880), offset=dp_bend, loc=(350, 0), label="2B. 2-Hop Bending")

    # [2C] Global 2D Area Pressure
    ax = 550
    pa = B.pos((ax, -1400))
    pa_nxt = B.field_at(pa, mk_idx_next(ax - 120, -1500), 'FLOAT_VECTOR', (ax + 60, -1500))
    pa_prv = B.field_at(pa, mk_idx_prev(ax - 120, -1620), 'FLOAT_VECTOR', (ax + 60, -1620))
    xi, yi, _ = B.sep_xyz(pa, (ax + 240, -1380))
    xn, yn, _ = B.sep_xyz(pa_nxt, (ax + 240, -1520))
    xp, yp, _ = B.sep_xyz(pa_prv, (ax + 240, -1660))
    outer_a = mk_is_outer(ax + 600, -1300)
    bid_a = mk_blob_id(ax + 760, -1300)
    cross_term = B.math('MULTIPLY', 0.5, B.math('SUBTRACT',
                        B.math('MULTIPLY', xi, yn, loc=(ax + 440, -1380)),
                        B.math('MULTIPLY', yi, xn, loc=(ax + 440, -1480)), loc=(ax + 600, -1420)), loc=(ax + 760, -1420))
    A_cur = B.acc_total(B.sw('FLOAT', outer_a, 0.0, cross_term, loc=(ax + 920, -1420)), bid_a, 'FLOAT', loc=(ax + 1100, -1420))
    grad_A = B.comb_xyz(B.math('MULTIPLY', 0.5, B.math('SUBTRACT', yn, yp, loc=(ax + 440, -1620)), loc=(ax + 600, -1620)),
                        B.math('MULTIPLY', 0.5, B.math('SUBTRACT', xp, xn, loc=(ax + 440, -1740)), loc=(ax + 600, -1740)), 0.0, loc=(ax + 760, -1680))
    sum_g2 = B.math('MAXIMUM', B.acc_total(B.sw('FLOAT', outer_a, 0.0, B.vmath('DOT_PRODUCT', grad_A, grad_A, loc=(ax + 920, -1680)), loc=(ax + 1080, -1680)), bid_a, 'FLOAT', loc=(ax + 1240, -1680)), 1e-6, loc=(ax + 1420, -1680))
    lam_A = B.math('DIVIDE', B.math('MULTIPLY', B.math('MULTIPLY', -1.0, s_k_area, loc=(ax + 1280, -1340)),
                   B.math('SUBTRACT', A_cur, B.attr("rest_A0", 'FLOAT', (ax + 1100, -1540)), loc=(ax + 1280, -1460)), loc=(ax + 1460, -1460)), sum_g2, loc=(ax + 1620, -1520))
    g = B.set_pos(g, sel=outer_a, offset=B.vmath('SCALE', grad_A, scale=lam_A, loc=(ax + 1780, -1580)), loc=(650, 0), label="2C. Global 2D Area")

    # [2C2] Shape Matching Elastic Rebound (Hardness)
    sx0 = 780
    ps = B.pos((sx0, -2100))
    os_m = mk_is_outer(sx0, -2200)
    bs_m = mk_blob_id(sx0, -2300)
    c_sm = B.zero_z(B.vmath('SCALE', B.acc_total(B.sw('VECTOR', os_m, (0.0, 0.0, 0.0), ps, loc=(sx0 + 180, -2140)), bs_m, 'FLOAT_VECTOR', loc=(sx0 + 360, -2140)), scale=1.0 / NSEG, loc=(sx0 + 540, -2140)), loc=(sx0 + 700, -2140))
    qs = B.zero_z(B.vmath('SUBTRACT', ps, c_sm, loc=(sx0 + 860, -2140)), loc=(sx0 + 1020, -2140))
    rsx, rsy, _ = B.sep_xyz(B.attr("rest_rel", 'FLOAT_VECTOR', (sx0 + 860, -2280)), (sx0 + 1040, -2280))
    qsx, qsy, _ = B.sep_xyz(qs, (sx0 + 1040, -2140))

    sm_sin = B.acc_total(B.sw('FLOAT', os_m, 0.0, B.math('SUBTRACT',
                         B.math('MULTIPLY', rsx, qsy, loc=(sx0 + 1220, -2100)),
                         B.math('MULTIPLY', rsy, qsx, loc=(sx0 + 1220, -2200)), loc=(sx0 + 1380, -2140)), loc=(sx0 + 1540, -2140)), bs_m, 'FLOAT', loc=(sx0 + 1700, -2140))
    sm_cos = B.acc_total(B.sw('FLOAT', os_m, 0.0, B.math('ADD',
                         B.math('MULTIPLY', rsx, qsx, loc=(sx0 + 1220, -2320)),
                         B.math('MULTIPLY', rsy, qsy, loc=(sx0 + 1220, -2420)), loc=(sx0 + 1380, -2360)), loc=(sx0 + 1540, -2360)), bs_m, 'FLOAT', loc=(sx0 + 1700, -2360))
    th_sm = B.math('ARCTAN2', sm_sin, sm_cos, loc=(sx0 + 1860, -2240))
    ct_sm = B.math('COSINE', th_sm, loc=(sx0 + 2020, -2180))
    st_sm = B.math('SINE', th_sm, loc=(sx0 + 2020, -2300))

    g_star = B.vmath('ADD', c_sm, B.comb_xyz(
        B.math('SUBTRACT', B.math('MULTIPLY', ct_sm, rsx, loc=(sx0 + 2180, -2120)), B.math('MULTIPLY', st_sm, rsy, loc=(sx0 + 2180, -2220)), loc=(sx0 + 2340, -2160)),
        B.math('ADD', B.math('MULTIPLY', st_sm, rsx, loc=(sx0 + 2180, -2320)), B.math('MULTIPLY', ct_sm, rsy, loc=(sx0 + 2180, -2420)), loc=(sx0 + 2340, -2360)),
        0.0, loc=(sx0 + 2500, -2240)), loc=(sx0 + 2660, -2240))
    k_sm = B.math('MULTIPLY', B.math('MULTIPLY', s_hard, s_hard, loc=(sx0 + 2500, -2060)), 0.25, loc=(sx0 + 2660, -2060))
    dp_sm = B.zero_z(B.vmath('SCALE', B.vmath('SUBTRACT', g_star, ps, loc=(sx0 + 2820, -2240)), scale=k_sm, loc=(sx0 + 2980, -2200)), loc=(sx0 + 3140, -2200))
    g = B.set_pos(g, sel=os_m, offset=dp_sm, loc=(850, 0), label="2C2. Shape Matching Rebound")

    # [2D] Arbitrary-N Disk 2D SDF Collision + Rigid Dodge Coupling
    col_in = B.add("GeometryNodeRepeatInput", (1050, 0), label="N-Disk Collision In")
    col_out = B.add("GeometryNodeRepeatOutput", (1800, 0), label="N-Disk Collision Out")
    col_in.pair_with_output(col_out)
    B.link(s_ndisks, col_in.inputs[0])
    B.link(g, col_in.inputs[1])
    k_iter = col_in.outputs[0]
    gc = col_in.outputs[1]

    cx = 1150
    bid_c = mk_blob_id(cx, -320)
    outer_c = mk_is_outer(cx, -420)
    is_this = B.cmp('INT', 'EQUAL', bid_c, k_iter, loc=(cx + 160, -320))
    is_other = B.cmp('INT', 'NOT_EQUAL', bid_c, k_iter, loc=(cx + 160, -440))

    sep_other = B.add("GeometryNodeSeparateGeometry", (cx + 340, -440), domain='FACE')
    B.link(gc, sep_other.inputs[0]); B.link(is_other, sep_other.inputs[1])
    sep_edges = B.add("GeometryNodeSeparateGeometry", (cx + 540, -540), domain='POINT')
    B.link(sep_other.outputs[0], sep_edges.inputs[0]); B.link(mk_is_outer(cx + 340, -640), sep_edges.inputs[1])

    prox_f = B.add("GeometryNodeProximity", (cx + 740, -400), target_element='FACES')
    B.link(sep_other.outputs[0], prox_f.inputs[0])
    is_inside = B.cmp('FLOAT', 'LESS_THAN', prox_f.outputs[1], 1e-4, loc=(cx + 940, -400))

    prox_e = B.add("GeometryNodeProximity", (cx + 740, -600), target_element='EDGES')
    B.link(sep_edges.outputs[0], prox_e.inputs[0])
    q_edge, d_edge, e_valid = prox_e.outputs[0], prox_e.outputs[1], prox_e.outputs[2]

    sdf = B.sw('FLOAT', is_inside, d_edge, B.math('MULTIPLY', -1.0, d_edge, loc=(cx + 940, -660)), loc=(cx + 1120, -600))
    pen = B.math('SUBTRACT', B.math('MULTIPLY', 0.5, s_gap, loc=(cx + 1120, -760)), sdf, loc=(cx + 1300, -660))
    has_pen = B.cmp('FLOAT', 'GREATER_THAN', pen, 0.0, loc=(cx + 1460, -660))

    pc = B.pos((cx + 940, -860))
    raw_dir = B.zero_z(B.sw('VECTOR', is_inside,
                            B.vmath('SUBTRACT', pc, q_edge, loc=(cx + 1120, -880)),
                            B.vmath('SUBTRACT', q_edge, pc, loc=(cx + 1120, -1000)), loc=(cx + 1300, -920)), loc=(cx + 1460, -920))
    raw_len = B.vmath('LENGTH', raw_dir, loc=(cx + 1620, -1040))
    norm_dir = B.vmath('NORMALIZE', raw_dir, loc=(cx + 1620, -920))

    pc_nxt = B.field_at(pc, mk_idx_next(cx + 940, -1180), 'FLOAT_VECTOR', (cx + 1120, -1180))
    pc_prv = B.field_at(pc, mk_idx_prev(cx + 940, -1300), 'FLOAT_VECTOR', (cx + 1120, -1300))
    xn_c, yn_c, _ = B.sep_xyz(pc_nxt, (cx + 1280, -1180))
    xp_c, yp_c, _ = B.sep_xyz(pc_prv, (cx + 1280, -1300))
    inward_dir = B.vmath('NORMALIZE', B.comb_xyz(B.math('SUBTRACT', yp_c, yn_c, loc=(cx + 1440, -1180)),
                                                 B.math('SUBTRACT', xn_c, xp_c, loc=(cx + 1440, -1300)), 0.0, loc=(cx + 1600, -1240)), loc=(cx + 1760, -1240))
    push_dir = B.sw('VECTOR', B.cmp('FLOAT', 'LESS_THAN', raw_len, 1e-5, loc=(cx + 1780, -1040)), norm_dir, inward_dir, loc=(cx + 1940, -980))

    dp_col = B.vmath('SCALE', push_dir, scale=B.math('MULTIPLY', 0.55, pen, loc=(cx + 1940, -760)), loc=(cx + 2120, -860))
    sel_col = B.bmath('AND', B.bmath('AND', outer_c, is_this, loc=(cx + 1620, -360)),
                      B.bmath('AND', has_pen, e_valid, loc=(cx + 1620, -520)), loc=(cx + 1800, -440))

    col_push_masked = B.sw('VECTOR', sel_col, (0.0, 0.0, 0.0), dp_col, loc=(cx + 2280, -680))
    mean_col_push = B.vmath('SCALE', B.acc_total(col_push_masked, bid_c, 'FLOAT_VECTOR', loc=(cx + 2440, -680)),
                            scale=B.math('MULTIPLY', B.math('SUBTRACT', 1.0, s_deform, loc=(cx + 2440, -820)), 2.2 / NSEG, loc=(cx + 2600, -820)),
                            loc=(cx + 2760, -680))
    non_hit_this = B.bmath('AND', B.bmath('AND', outer_c, is_this, loc=(cx + 2280, -440)),
                           B.bmath('NOT', sel_col, loc=(cx + 2280, -540)), loc=(cx + 2460, -490))
    dp_col_final = B.sw('VECTOR', sel_col, mean_col_push, dp_col, loc=(cx + 2920, -600))
    sel_col_any = B.bmath('OR', sel_col, non_hit_this, loc=(cx + 2640, -440))
    gc = B.set_pos(gc, sel=sel_col_any, offset=dp_col_final, loc=(1500, 0), label="Push Pad k Out")
    B.link(gc, col_out.inputs[0])
    g = col_out.outputs[0]

    # [2E] Unbreakable 2D Closed-Polygon UV Wall SDF Collision
    wx = 1950
    prox_wf = B.add("GeometryNodeProximity", (wx, -360), target_element='FACES')
    B.link(wall_faces_geo, prox_wf.inputs[0])
    in_wall = B.cmp('FLOAT', 'LESS_THAN', prox_wf.outputs[1], 1e-4, loc=(wx + 200, -360))

    prox_we = B.add("GeometryNodeProximity", (wx, -560), target_element='EDGES')
    B.link(wall_edges_geo, prox_we.inputs[0])
    wq_edge, wd_edge, w_valid = prox_we.outputs[0], prox_we.outputs[1], prox_we.outputs[2]

    clearance = B.sw('FLOAT', in_wall, B.math('MULTIPLY', -1.0, wd_edge, loc=(wx + 200, -640)), wd_edge, loc=(wx + 380, -560))
    w_pen = B.math('SUBTRACT', s_wall_m, clearance, loc=(wx + 560, -560))
    w_hit = B.cmp('FLOAT', 'GREATER_THAN', w_pen, 0.0, loc=(wx + 740, -560))

    pw = B.pos((wx + 200, -820))
    w_dir = B.vmath('NORMALIZE', B.zero_z(B.sw('VECTOR', in_wall,
                    B.vmath('SUBTRACT', wq_edge, pw, loc=(wx + 380, -800)),
                    B.vmath('SUBTRACT', pw, wq_edge, loc=(wx + 380, -920)), loc=(wx + 560, -840)), loc=(wx + 740, -840)), loc=(wx + 920, -840))
    # Clamp ALL vertices (outer rim + interior rings + hub) inside the 2D closed-polygon wall
    sel_wall = B.bmath('AND', s_en_wall, B.bmath('AND', w_hit, w_valid, loc=(wx + 920, -520)), loc=(wx + 1100, -450))
    g = B.set_pos(g, sel=sel_wall, offset=B.vmath('SCALE', w_dir, scale=B.math('MULTIPLY', 0.95, w_pen, loc=(wx + 1100, -680)), loc=(wx + 1280, -680)), loc=(2150, 0), label="2E. Unbreakable 2D Wall SDF")

    # [2E2] Unbreakable 1D Guide Baffle Edge Collision (with CCD anti-tunneling!)
    bx = 2180
    prox_bf = B.add("GeometryNodeProximity", (bx, -1100), target_element='EDGES')
    B.link(baffle_edges_geo, prox_bf.inputs[0])
    bq, bd, b_valid = prox_bf.outputs[0], prox_bf.outputs[1], prox_bf.outputs[2]

    pb_now = B.pos((bx, -1300))
    pb_prv = B.attr("prev_pos", 'FLOAT_VECTOR', (bx, -1420))
    v_now = B.zero_z(B.vmath('SUBTRACT', pb_now, bq, loc=(bx + 180, -1260)), loc=(bx + 340, -1260))
    v_prv = B.zero_z(B.vmath('SUBTRACT', pb_prv, bq, loc=(bx + 180, -1400)), loc=(bx + 340, -1400))

    b_dot = B.vmath('DOT_PRODUCT', v_now, v_prv, loc=(bx + 520, -1340))
    b_step = B.vmath('DISTANCE', pb_now, pb_prv, loc=(bx + 520, -1480))
    b_crossed = B.bmath(
        'AND',
        B.cmp('FLOAT', 'LESS_THAN', b_dot, 0.0, loc=(bx + 700, -1340)),
        B.bmath(
            'AND',
            B.cmp('FLOAT', 'LESS_THAN', bd, 0.14, loc=(bx + 700, -1460)),
            B.cmp('FLOAT', 'GREATER_THAN', b_step, 1e-4, loc=(bx + 700, -1560)),
            loc=(bx + 860, -1500),
        ),
        loc=(bx + 1020, -1400),
    )

    b_raw = B.sw('VECTOR', b_crossed, v_now, v_prv, loc=(bx + 1180, -1320))
    b_len = B.vmath('LENGTH', b_raw, loc=(bx + 1340, -1420))
    b_norm = B.vmath('NORMALIZE', b_raw, loc=(bx + 1340, -1300))
    # Fallback push direction if vertex sits directly on top of the baffle edge
    b_fb = B.vmath('NORMALIZE', B.zero_z(B.vmath('SUBTRACT', B.attr("blob_c", 'FLOAT_VECTOR', (bx + 1020, -1620)), pb_now, loc=(bx + 1180, -1600)), loc=(bx + 1340, -1600)), loc=(bx + 1500, -1600))
    b_dir = B.sw('VECTOR', B.cmp('FLOAT', 'LESS_THAN', b_len, 1e-5, loc=(bx + 1500, -1420)), b_norm, b_fb, loc=(bx + 1680, -1360))

    b_pen = B.sw(
        'FLOAT',
        b_crossed,
        B.math('SUBTRACT', s_baf_m, bd, loc=(bx + 1180, -1120)),
        B.math('ADD', s_baf_m, bd, loc=(bx + 1180, -1220)),
        loc=(bx + 1360, -1160),
    )
    b_hit = B.bmath(
        'AND',
        B.bmath('AND', s_en_baf, b_valid, loc=(bx + 1520, -1080)),
        B.cmp('FLOAT', 'GREATER_THAN', b_pen, 0.0, loc=(bx + 1520, -1180)),
        loc=(bx + 1700, -1120),
    )
    g = B.set_pos(
        g,
        sel=b_hit,
        offset=B.vmath('SCALE', b_dir, scale=B.math('MULTIPLY', 0.90, b_pen, loc=(bx + 1860, -1240)), loc=(bx + 2020, -1240)),
        loc=(2310, 0),
        label="2E2. 1D Baffle Collision",
    )

    # Helper: Harmonic Interior + Hub pass
    def add_harmonic_pass(geo_in, base_x, base_y, tag):
        pi = B.pos((base_x, base_y - 1100))
        t_in = B.vmath('SCALE', B.field_at(pi, B.attr("idx_in", 'INT', (base_x - 150, base_y - 1200)), 'FLOAT_VECTOR', (base_x + 50, base_y - 1200)), scale=B.attr("w_in", 'FLOAT', (base_x + 50, base_y - 1680)), loc=(base_x + 260, base_y - 1200))
        t_out = B.vmath('SCALE', B.field_at(pi, B.attr("idx_out", 'INT', (base_x - 150, base_y - 1320)), 'FLOAT_VECTOR', (base_x + 50, base_y - 1320)), scale=B.attr("w_out", 'FLOAT', (base_x + 50, base_y - 1780)), loc=(base_x + 260, base_y - 1340))
        t_side = B.vmath('SCALE', B.vmath('ADD',
                                          B.field_at(pi, mk_idx_prev(base_x - 150, base_y - 1440), 'FLOAT_VECTOR', (base_x + 50, base_y - 1440)),
                                          B.field_at(pi, mk_idx_next(base_x - 150, base_y - 1560), 'FLOAT_VECTOR', (base_x + 50, base_y - 1560)),
                                          loc=(base_x + 260, base_y - 1500)), scale=B.attr("w_side", 'FLOAT', (base_x + 50, base_y - 1880)), loc=(base_x + 440, base_y - 1500))
        p_harm = B.zero_z(B.vmath('ADD', B.vmath('ADD', t_in, t_out, loc=(base_x + 440, base_y - 1280)), t_side, loc=(base_x + 620, base_y - 1380)), loc=(base_x + 780, base_y - 1380))
        is_int = B.bmath('AND', B.bmath('NOT', mk_is_outer(base_x + 620, base_y - 1100), loc=(base_x + 780, base_y - 1100)),
                         B.bmath('NOT', B.attr("is_hub", 'BOOLEAN', (base_x + 620, base_y - 1200)), loc=(base_x + 780, base_y - 1200)), loc=(base_x + 960, base_y - 1150))
        g1 = B.set_pos(geo_in, sel=is_int, pos=B.mix_vec(s_relax, pi, p_harm, loc=(base_x + 960, base_y - 1380)), loc=(base_x, base_y), label=f"{tag} Interior")

        ph = B.pos((base_x + 220, base_y - 300))
        r0_sum = B.acc_total(B.sw('VECTOR', B.attr("is_ring0", 'BOOLEAN', (base_x + 80, base_y - 400)), (0.0, 0.0, 0.0), ph, loc=(base_x + 240, base_y - 350)),
                             mk_blob_id(base_x + 240, base_y - 480), 'FLOAT_VECTOR', loc=(base_x + 420, base_y - 350))
        hub_t = B.zero_z(B.vmath('SCALE', r0_sum, scale=1.0 / NSEG, loc=(base_x + 600, base_y - 350)), loc=(base_x + 760, base_y - 350))
        return B.set_pos(g1, sel=B.attr("is_hub", 'BOOLEAN', (base_x + 760, base_y - 220)), pos=B.mix_vec(s_relax, ph, hub_t, loc=(base_x + 920, base_y - 350)), loc=(base_x + 220, base_y), label=f"{tag} Hub")

    g = add_harmonic_pass(g, 2400, 0, "2F.")
    B.link(g, rep_out.inputs[0])
    geo = rep_out.outputs[0]

    pol_in = B.add("GeometryNodeRepeatInput", (3150, 0), label="Interior Polish In")
    pol_out = B.add("GeometryNodeRepeatOutput", (3750, 0), label="Interior Polish Out")
    pol_in.pair_with_output(pol_out)
    B.link(s_polish, pol_in.inputs[0])
    B.link(geo, pol_in.inputs[1])
    gp = add_harmonic_pass(pol_in.outputs[1], 3350, 0, "2H.")
    B.link(gp, pol_out.inputs[0])
    geo = pol_out.outputs[0]

    # Step 3: Exact XPBD Velocity Derivation
    vx = 3950
    p_final = B.zero_z(B.pos((vx, -300)), loc=(vx + 160, -300))
    v_raw = B.vmath('SCALE', B.vmath('SUBTRACT', p_final, B.attr("prev_pos", 'FLOAT_VECTOR', (vx, -420)), loc=(vx + 320, -360)),
                    scale=B.math('DIVIDE', 1.0, dt, loc=(vx + 160, -520)), loc=(vx + 480, -360))
    v_cap = B.math('MINIMUM', 1.0, B.math('DIVIDE', s_maxspd, B.math('MAXIMUM', B.vmath('LENGTH', v_raw, loc=(vx + 480, -520)), 1e-6, loc=(vx + 640, -520)), loc=(vx + 800, -520)), loc=(vx + 960, -520))
    v_final = B.zero_z(B.vmath('SCALE', v_raw, scale=v_cap, loc=(vx + 1120, -400)), loc=(vx + 1280, -400))

    geo = B.set_pos(geo, pos=p_final, loc=(3980, 0), label="3A. Enforce Z=0")
    geo = B.store_attr(geo, "vel", v_final, 'FLOAT_VECTOR', loc=(4200, 0), label="3B. Store Velocity")
    B.link(geo, sim_out.inputs[1])
    return ng

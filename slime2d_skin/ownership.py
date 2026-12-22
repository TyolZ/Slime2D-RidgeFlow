# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""
Slime2D Resource Ownership, Persistent Group Identity & Safe Cleanup (v1.3.7)

Guarantees:
  - Every plugin-created datablock carries explicit IDProperty ownership metadata
    (`slime2d_owned`, `slime2d_uid`, `slime2d_role`) rather than relying solely on names.
  - Every simulation group has an immutable internal `group_uid` decoupled from its
    UI display label (`G01`, `G02`, ...), preventing deleted/recreated groups from
    overwriting preserved user-referenced images, shader groups, or attributes.
  - Deleting or rebuilding a group never deletes user objects, user sub-collections,
    multi-collection-linked objects, or shared/in-use datablocks.
  - Unambiguous, idempotent claiming of legacy v1.3.6 scenes on load.
"""
import uuid
import bpy
from . import diagnostics

OWNED_KEY = "slime2d_owned"
UID_KEY = "slime2d_uid"
ROLE_KEY = "slime2d_role"
NODE_ROLE_KEY = "slime2d_node_role"
L4_TEX_LABELS = ("★L4皮纹贴图", "Slime2D_L4_Tex")


def new_node_material(name):
    """Only configure a newly allocated material with a usable shader tree."""
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        bpy.data.materials.remove(mat)
        raise RuntimeError("当前 Blender 无法创建材质节点树。")
    return mat


def tag_owned(id_block, group_uid, role):
    """Mark a Blender ID datablock as created and owned by Slime2D group `group_uid`."""
    if id_block is None or not group_uid:
        return id_block
    # A failed write must not let a caller treat this ID as newly owned.
    try:
        id_block[UID_KEY] = str(group_uid)
        id_block[ROLE_KEY] = str(role)
        id_block[OWNED_KEY] = True
    except (AttributeError, TypeError, RuntimeError, ReferenceError) as exc:
        raise RuntimeError("无法写入分组归属信息，请检查资源是否可编辑。") from exc
    return id_block


def is_owned(id_block):
    if id_block is None:
        return False
    try:
        return bool(id_block.get(OWNED_KEY, False)) and bool(id_block.get(UID_KEY, ""))
    except (AttributeError, TypeError, ReferenceError, RuntimeError):
        return False


def get_owner_uid(id_block):
    if id_block is None:
        return ""
    try:
        if id_block.get(OWNED_KEY, False):
            return str(id_block.get(UID_KEY, ""))
    except (AttributeError, TypeError, ReferenceError, RuntimeError):
        return ""
    return ""


def get_role(id_block):
    if id_block is None:
        return ""
    try:
        if id_block.get(OWNED_KEY, False):
            return str(id_block.get(ROLE_KEY, ""))
    except (AttributeError, TypeError, ReferenceError, RuntimeError):
        return ""
    return ""


def is_owned_by(id_block, group_uid, role=None):
    if id_block is None or not group_uid:
        return False
    if get_owner_uid(id_block) != str(group_uid):
        return False
    if role is not None:
        if isinstance(role, (tuple, list, set)):
            return get_role(id_block) in role
        return get_role(id_block) == str(role)
    return True


def _collect_all_used_uids():
    used = set()
    for sc in bpy.data.scenes:
        if hasattr(sc, "slime2d_groups"):
            for g in sc.slime2d_groups:
                if getattr(g, "group_uid", ""):
                    used.add(g.group_uid)
    for pool in (bpy.data.collections, bpy.data.objects, bpy.data.images,
                 bpy.data.node_groups, bpy.data.materials):
        for db in pool:
            u = get_owner_uid(db)
            if u:
                used.add(u)
    return used


def generate_unique_uid():
    """Return a persistent group UID after checking IDs in this .blend."""
    used = _collect_all_used_uids()
    for _ in range(64):
        cand = uuid.uuid4().hex[:8]
        if cand not in used:
            return cand
    return uuid.uuid4().hex[:12]


def is_datablock_valid(db, pool):
    """Safely check whether a PointerProperty reference still exists in `pool`."""
    if db is None:
        return False
    try:
        name = db.name
        return pool.get(name) == db
    except ReferenceError:
        return False


def pick_unique_name(pool, base_name, group_uid, current_ref=None):
    """
    Choose a collision-free datablock name in `pool`:
      - If `current_ref` is valid and owned by `group_uid`, keep its current name.
      - Else if `base_name` is unused in `pool`, use clean `base_name`.
      - Else if the existing datablock at `base_name` is already owned by `group_uid`, reuse it.
      - Otherwise (existing datablock belongs to another/deleted group or user!), allocate
        a fresh name to avoid overwriting preserved resources.
    """
    if current_ref is not None and is_datablock_valid(current_ref, pool):
        if is_owned_by(current_ref, group_uid):
            return current_ref.name
    existing = pool.get(base_name)
    if existing is None or is_owned_by(existing, group_uid):
        return base_name
    tag = (group_uid or "u")[:6]
    cand = f"{base_name}_{tag}"
    idx = 2
    while pool.get(cand) is not None and not is_owned_by(pool.get(cand), group_uid):
        cand = f"{base_name}_{tag}_{idx}"
        idx += 1
    return cand


def managed_geometry_tree(tree, uid, role):
    """A name or copied tag alone never authorizes editing an existing tree."""
    return (is_datablock_valid(tree, bpy.data.node_groups)
            and tree.bl_idname == 'GeometryNodeTree' and tree.library is None
            and is_owned_by(tree, uid, role))


def release_unused_tree(tree, uid, role):
    if managed_geometry_tree(tree, uid, role) and tree.users == 0:
        bpy.data.node_groups.remove(tree)


def make_group_attr_names(group_uid):
    """Return per-group isolated target mesh attribute names (never colliding with user attrs or other groups)."""
    tag = group_uid or "g"
    return f"slime2d_isl_{tag}", f"slime2d_phi_{tag}"


def free_attribute(mesh, name):
    base = name
    index = 1
    while mesh.attributes.get(name) is not None:
        name = f"{base}_{index}"
        index += 1
    return name


def mask_key(name):
    return "_slime2d_mask_" + name


def owns_mask(mesh, name, uid):
    attr = mesh.attributes.get(name)
    return (bool(uid) and mesh.get(mask_key(name)) == uid and attr is not None
            and attr.domain == 'FACE' and attr.data_type == 'FLOAT')


def _is_collection_in_scene_tree(col, root_col):
    if col == root_col:
        return True
    for ch in root_col.children:
        if _is_collection_in_scene_tree(col, ch):
            return True
    return False


def _ensure_linked_to_fallback(item, is_collection, fallback_col):
    """Ensure a protected user object or collection remains accessible in the scene tree."""
    if fallback_col is None:
        return
    if is_collection:
        if not _is_collection_in_scene_tree(item, fallback_col):
            try:
                fallback_col.children.link(item)
            except RuntimeError:
                pass
    else:
        if item.name not in fallback_col.objects:
            try:
                fallback_col.objects.link(item)
            except RuntimeError:
                pass


# An object copy inherits all ID properties. The creating collection holds
# the independent pointer, which Blender can remap on a full scene copy.
PAD_SLOT = "_rf_pad_index"
PAD_CONTROL = "_rf_pad_control"


def pad_slot(ob):
    index = ob.get(PAD_SLOT)
    return index if type(index) is int else -1


def pad_key(ob):
    return ob.get(_INSTANCE, "")


_INSTANCE = "_slime2d_instance"
_REGISTRY = "_slime2d_instances"
_SINGLE_ROLES = ("slime_obj", "wall_exp", "wall_orig", "wall_exp_rib", "uv_frame", "baffle_mesh")
_MULTI_ROLES = {
    "ctrl_col": {"ctrl_empty"}, "mark_col": {"mark_3d"},
    "guide3d_col": {"guide_3d"},
    "guide_col": {"guide_2d_ctrl", "guide_2d_proj", "guide_2d_legacy", "guide_2d"},
}


def register_instance(col, ob):
    role = get_role(col)
    roles = _SINGLE_ROLES if role == "sim_col" else _MULTI_ROLES.get(role, ())
    if not is_owned_by(ob, get_owner_uid(col), roles):
        return
    if _REGISTRY not in col:
        col[_REGISTRY] = {}
    key = uuid.uuid4().hex
    ob[_INSTANCE] = key
    col[_REGISTRY][key] = ob


def has_instance_key(ob):
    return _INSTANCE in ob


def is_registered(col, ob):
    if col is None or ob is None:
        return False
    key = ob.get(_INSTANCE)
    registry = col.get(_REGISTRY)
    return (isinstance(key, str) and hasattr(registry, "get")
            and registry.get(key) == ob)


def _forget_instance(col, ob):
    if is_registered(col, ob):
        del col[_REGISTRY][ob[_INSTANCE]]


def safe_remove_object(ob, group_uid, owned_cols=None, allowed_roles=None,
                       fallback_col=None, protected_log=None):
    """
    Safely remove an object ONLY if it is unambiguously owned by `group_uid`
    (and matches `allowed_roles` if specified) AND is not linked to any external user collection.
    Returns True if the object was removed from bpy.data.objects, False if protected/unlinked-only.
    """
    if ob is None or not is_datablock_valid(ob, bpy.data.objects):
        return False

    owned_cols = set(owned_cols or ())
    if _INSTANCE in ob and not any(is_registered(col, ob) for col in owned_cols):
        if protected_log is not None:
            protected_log.append(f"未登记的物体副本 '{ob.name}'")
        return False
    if not is_owned_by(ob, group_uid, role=allowed_roles):
        # Protect unknown / user object! Move to fallback collection if only inside Slime2D collections.
        ext_cols = [c for c in ob.users_collection if c not in owned_cols]
        if not ext_cols and fallback_col is not None:
            _ensure_linked_to_fallback(ob, False, fallback_col)
        for c in list(owned_cols):
            if ob.name in c.objects:
                c.objects.unlink(ob)
        if protected_log is not None:
            protected_log.append(f"物体 '{ob.name}'")
        return False

    # Owned by this group: check if user ALSO linked it into an external collection!
    ext_cols = [c for c in ob.users_collection if c not in owned_cols]
    if ext_cols:
        for c in list(owned_cols):
            if ob.name in c.objects:
                c.objects.unlink(ob)
        if protected_log is not None:
            protected_log.append(f"跨集合链接物体 '{ob.name}'")
        return False

    for col in owned_cols:
        _forget_instance(col, ob)
    data = ob.data
    otype = ob.type
    data_owned = is_owned_by(data, group_uid) if data is not None else False
    bpy.data.objects.remove(ob, do_unlink=True)
    if data is not None and data_owned and data.users == 0:
        if otype == 'MESH' and is_datablock_valid(data, bpy.data.meshes):
            bpy.data.meshes.remove(data)
        elif otype == 'CURVE' and is_datablock_valid(data, bpy.data.curves):
            bpy.data.curves.remove(data)
    return True


def safe_clear_owned_objects(col, group_uid, allowed_roles, fallback_col=None, protected_log=None):
    """
    Remove ONLY objects inside `col` that are owned by `group_uid` with role in `allowed_roles`,
    leaving any user-placed objects in `col` completely untouched!
    """
    if col is None or not is_datablock_valid(col, bpy.data.collections):
        return 0
    removed = 0
    for ob in list(col.objects):
        if is_owned_by(ob, group_uid, role=allowed_roles):
            if safe_remove_object(
                ob, group_uid, owned_cols={col}, allowed_roles=allowed_roles,
                fallback_col=fallback_col, protected_log=protected_log,
            ):
                removed += 1
        else:
            if protected_log is not None:
                protected_log.append(f"集合 '{col.name}' 中非插件物体 '{ob.name}'")
    return removed


def safe_remove_collection_tree(scene, cfg, other_refs):
    """Plan the entire removal before unlinking anything.

    Only actual group pointers and recorded instances are candidates. Protect
    IDs used outside the plan, then all of their dependencies. A preserved
    collection keeps its contents and a copied modifier keeps its inputs.
    """
    uid, root, fallback = cfg.group_uid, cfg.sim_col_ref, scene.collection
    if root is None:
        return 0, []
    if not is_owned_by(root, uid, "sim_col") or root.library:
        return 0, [f"归属不明集合 '{root.name}'"]

    cols = {root}
    for role in _MULTI_ROLES:
        col = getattr(cfg, role + "_ref")
        if (is_owned_by(col, uid, role) and not col.library
                and root.children.get(col.name) == col):
            cols.add(col)

    singles = set()
    for role in _SINGLE_ROLES:
        ob = getattr(cfg, "baffle_obj_ref" if role == "baffle_mesh" else role + "_ref")
        if (is_owned_by(ob, uid, role) and not ob.library and root.objects.get(ob.name) == ob
                and is_owned_by(ob.data, uid, role + "_data")
                and (not has_instance_key(ob) or is_registered(root, ob))):
            singles.add(ob)
    objects = singles.copy()
    for col in cols:
        roles = _MULTI_ROLES.get(get_role(col), ())
        for ob in col.objects:
            if is_owned_by(ob, uid, roles) and not ob.library and is_registered(col, ob):
                objects.add(ob)

    trees = {tree for tree, role in ((cfg.xpbd_ng_ref, "xpbd_ng"),
                                     (cfg.uv_transfer_ng_ref, "uv_transfer_ng"))
             if managed_geometry_tree(tree, uid, role)}
    candidates = cols | objects | trees
    users = bpy.data.user_map(subset=candidates)
    keep = set().union(other_refs["collections"], other_refs["objects"], other_refs["node_groups"])
    # Scene also appears for view-layer bases, which do not increment ID.users.
    # Count only our known scene pointers and the expected scene-root link.
    for item in candidates:
        refs = users[item]
        if refs - candidates - {scene} or item.use_fake_user:
            keep.add(item)
            continue
        expected = int(item in cols or item in singles or item in trees)
        expected += int(item == root and fallback.children.get(root.name) == root)
        expected += sum(user.user_of_id(item) for user in refs if user in candidates)
        if item.users > expected or item == scene.camera or item == cfg.target_obj:
            keep.add(item)
    # Fixed point over the small group graph, without repeated scans of bpy.data.
    while True:
        more = {item for item in candidates - keep if users[item] & keep}
        if not more:
            break
        keep.update(more)

    def reachable_without_group():
        reachable, queue = set(), [fallback]
        while queue:
            col = queue.pop()
            if col not in reachable and col != root:
                reachable.add(col)
                queue.extend(col.children)
        return reachable

    outside = reachable_without_group()
    if root in keep:
        # The same root may also be linked below a user's collection.
        if (fallback.children.get(root.name) == root
                and any(c != fallback and c.children.get(root.name) == root for c in outside)):
            fallback.children.unlink(root)
        return 0, [f"外部引用的模拟集合 '{root.name}'（整体保留）"]

    removing_cols, removing_objs = cols - keep, objects - keep
    protected = []
    for col in removing_cols:
        for child in col.children:
            if child not in removing_cols:
                if child not in outside:
                    fallback.children.link(child)
                    outside.add(child)
                protected.append(f"子集合 '{child.name}'")
    for col in removing_cols:
        for ob in col.objects:
            if ob not in removing_objs:
                if not any(parent in outside for parent in ob.users_collection):
                    fallback.objects.link(ob)
                protected.append(f"物体 '{ob.name}'")

    # All cross-boundary links have been accounted for. Do not authorize the
    # whole tree from a copied tag, nor traverse into arbitrary user children.
    count = 0
    for ob in list(removing_objs):
        if safe_remove_object(ob, uid, owned_cols=removing_cols, allowed_roles=get_role(ob),
                              fallback_col=fallback, protected_log=protected):
            count += 1
    for col in [c for c in removing_cols if c != root] + [root]:
        bpy.data.collections.remove(col)
    return count, protected


def list_owned_objects(col, group_uid, role=None):
    """Return sorted list of objects inside `col` that belong to `group_uid` (and optional `role`)."""
    if col is None or not is_datablock_valid(col, bpy.data.collections):
        return []
    out = [ob for ob in col.objects if is_owned_by(ob, group_uid, role=role)]
    if role in ("ctrl_empty", "mark_3d"):
        out.sort(key=pad_slot)
    else:
        out.sort(key=lambda o: o.name)
    return out


def collect_other_group_refs(exclude_scene=None, exclude_cfg=None, exclude_pairs=None):
    """
    Scan ALL scenes and ALL groups across `bpy.data.scenes`, excluding `(exclude_scene, exclude_cfg)`
    (and any `(sc, g)` listed in `exclude_pairs`), and collect every datablock / UID still referenced
    by another group (critical for LINK_COPY & mixed-copy cluster safety!).
    """
    excl = set()
    if exclude_scene is not None and exclude_cfg is not None:
        excl.add((exclude_scene, exclude_cfg))
    if exclude_pairs:
        for pair in exclude_pairs:
            excl.add(pair)

    refs = {
        "uids": set(),
        "collections": set(),
        "objects": set(),
        "node_groups": set(),
        "images": set(),
        "materials": set(),
        "targets_with_mod": set(),  # (target_obj, uvt_ng)
    }
    col_attrs = ("sim_col_ref", "ctrl_col_ref", "guide_col_ref", "guide3d_col_ref", "mark_col_ref")
    obj_attrs = ("slime_obj_ref", "wall_exp_ref", "wall_orig_ref", "wall_exp_rib_ref", "uv_frame_ref", "baffle_obj_ref")
    ng_attrs = ("xpbd_ng_ref", "uv_transfer_ng_ref", "bump_sh_ng_ref")

    for sc in bpy.data.scenes:
        if not hasattr(sc, "slime2d_groups"):
            continue
        for g in sc.slime2d_groups:
            if (sc, g) in excl:
                continue
            if getattr(g, "group_uid", ""):
                refs["uids"].add(g.group_uid)
            for a in col_attrs:
                c = getattr(g, a, None)
                if c is not None and is_datablock_valid(c, bpy.data.collections):
                    refs["collections"].add(c)
            for a in obj_attrs:
                o = getattr(g, a, None)
                if o is not None and is_datablock_valid(o, bpy.data.objects):
                    refs["objects"].add(o)
            for a in ng_attrs:
                ng = getattr(g, a, None)
                if ng is not None and is_datablock_valid(ng, bpy.data.node_groups):
                    refs["node_groups"].add(ng)
            im = getattr(g, "l4_img_ref", None)
            if im is not None and is_datablock_valid(im, bpy.data.images):
                refs["images"].add(im)
            pm = getattr(g, "preview_mat_ref", None)
            if pm is not None and is_datablock_valid(pm, bpy.data.materials):
                refs["materials"].add(pm)
            t = getattr(g, "target_obj", None)
            uvt = getattr(g, "uv_transfer_ng_ref", None)
            if t is not None and is_datablock_valid(t, bpy.data.objects) and uvt is not None:
                refs["targets_with_mod"].add((t, uvt))
    return refs


def find_same_uid_other_groups(scene, cfg):
    """Return list of `(other_scene, other_cfg)` across all scenes that share `cfg.group_uid`."""
    uid = getattr(cfg, "group_uid", "")
    if not uid:
        return []
    out = []
    for sc in bpy.data.scenes:
        if not hasattr(sc, "slime2d_groups"):
            continue
        for g in sc.slime2d_groups:
            if sc == scene and g == cfg:
                continue
            if getattr(g, "group_uid", "") == uid:
                out.append((sc, g))
    return out


def _is_verified_uv_transfer_ng(ng):
    if ng is None or getattr(ng, "type", "") != 'GEOMETRY':
        return False
    in_names = {s.name for s in ng.interface.items_tree if getattr(s, "in_out", None) == 'INPUT'}
    if not {"Source Slime", "Sim Origin X", "Sim Origin Y", "Sim Scale"}.issubset(in_names):
        return False
    return any(n.bl_idname == 'GeometryNodeSampleNearestSurface' for n in ng.nodes)


def _is_verified_xpbd_ng(ng):
    if ng is None or getattr(ng, "type", "") != 'GEOMETRY':
        return False
    in_names = {s.name for s in ng.interface.items_tree if getattr(s, "in_out", None) == 'INPUT'}
    return {"Wall Object", "Hardness", "Deformability"}.issubset(in_names)


def _node_reaches_downstream(start_node, predicate):
    """Return True if `start_node` connects downstream (via any link chain) to a node matching `predicate`."""
    if start_node is None:
        return False
    visited = set()
    stack = [start_node]
    while stack:
        nd = stack.pop()
        if nd in visited:
            continue
        visited.add(nd)
        for out in getattr(nd, "outputs", ()):
            if not out.is_linked:
                continue
            for lk in out.links:
                tn = lk.to_node
                if tn is None:
                    continue
                if predicate(tn):
                    return True
                if tn not in visited:
                    stack.append(tn)
    return False


def find_bump_group_l4_tex_node(ng):
    """
    Locate the verified L4 Image Texture node inside a Slime2D RidgeBump shader node group.
    Priority:
      1. Explicit persistent node role marker (`slime2d_node_role == 'l4_tex'`).
      2. Legacy v1.3.6~v1.3.9 label/name (`★L4皮纹贴图` / `Slime2D_L4_Tex`) that actually feeds
         downstream into `ShaderNodeBump` or `NodeGroupOutput`.
    """
    if ng is None or getattr(ng, "type", "") != 'SHADER':
        return None
    for n in ng.nodes:
        if n.bl_idname == 'ShaderNodeTexImage' and n.get(NODE_ROLE_KEY) == "l4_tex":
            return n
    for n in ng.nodes:
        if n.bl_idname != 'ShaderNodeTexImage':
            continue
        if (n.label in L4_TEX_LABELS) or (n.name == "Slime2D_L4_Tex"):
            if _node_reaches_downstream(
                n, lambda tn: tn.bl_idname in ('ShaderNodeBump', 'NodeGroupOutput')
            ):
                return n
    return None


def is_verified_bump_sh_ng(ng):
    """
    Verify that `ng` is a genuine Slime2D RidgeBump ShaderNodeTree (v1.3.6 ~ v1.3.10+).
    Checks interface sockets, active Bump -> Group Output path, verified L4 texture node,
    and attribute/mode control nodes to distinguish identically named artist groups.
    """
    if ng is None or getattr(ng, "type", "") != 'SHADER':
        return False
    out_names = {
        s.name for s in ng.interface.items_tree
        if getattr(s, "item_type", None) == 'SOCKET' and getattr(s, "in_out", None) == 'OUTPUT'
    }
    if not {"Normal", "Height"}.issubset(out_names):
        return False
    bumps = [n for n in ng.nodes if n.bl_idname == 'ShaderNodeBump']
    if not bumps:
        return False
    if not any(_node_reaches_downstream(b, lambda tn: tn.bl_idname == 'NodeGroupOutput') for b in bumps):
        return False
    if find_bump_group_l4_tex_node(ng) is None:
        return False
    return any(
        n.bl_idname == 'ShaderNodeAttribute'
        or (n.bl_idname == 'ShaderNodeValue' and (
            n.get(NODE_ROLE_KEY) in ("use_l4", "ridge_density", "bump_strength")
            or "使用L4贴图" in (n.label or "")
            or "脊线频率" in (n.label or "")
        ))
        for n in ng.nodes
    )


def _is_verified_bump_sh_ng(ng):
    return is_verified_bump_sh_ng(ng)


def is_image_referenced_externally(img, exclude_node_groups=None):
    """
    Return True if `img` is referenced by any material or shader node group OTHER than `exclude_node_groups`.
    Used to protect artist-owned / externally shared images from being claimed or overwritten in place.
    """
    if img is None:
        return False
    excl = {ng for ng in (exclude_node_groups or ()) if ng is not None}
    for m in bpy.data.materials:
        if m is None or m.node_tree is None:
            continue
        for n in m.node_tree.nodes:
            if n.bl_idname in ('ShaderNodeTexImage', 'ShaderNodeTexEnvironment') and getattr(n, "image", None) == img:
                return True
    for ng in bpy.data.node_groups:
        if ng is None or ng in excl or getattr(ng, "type", "") != 'SHADER':
            continue
        for n in ng.nodes:
            if n.bl_idname in ('ShaderNodeTexImage', 'ShaderNodeTexEnvironment') and getattr(n, "image", None) == img:
                return True
    return False


def is_plugin_ctrl_empty_signature(ob):
    """
    Strict hardware signature check for a Slime2D-created 2D pad control empty (`pad_ops.create_ctrl_empty`).
    """
    if ob is None or ob.type != 'EMPTY':
        return False
    if ob.empty_display_type != 'ARROWS':
        return False
    if abs(float(ob.empty_display_size) - 0.20) > 1e-3:
        return False
    if not (bool(ob.lock_location[2]) and bool(ob.lock_rotation[0]) and bool(ob.lock_rotation[1])):
        return False
    if abs(float(ob.location.z)) > 1e-4:
        return False
    return True


def _collect_normal_chain_groups_from_material(mat):
    """
    Trace upstream from the active Material Output -> Surface -> Normal sockets in `mat`
    and return verified Slime2D RidgeBump `ShaderNodeGroup` nodes along the live normal chain.
    """
    if mat is None or mat.node_tree is None:
        return []
    nt = mat.node_tree
    outs = [n for n in nt.nodes if n.bl_idname == 'ShaderNodeOutputMaterial' and n.target in ('ALL', 'CYCLES', 'EEVEE')]
    if not outs:
        outs = [n for n in nt.nodes if n.bl_idname == 'ShaderNodeOutputMaterial']
    if not outs:
        return []
    active_out = next((n for n in outs if n.is_active_output), outs[0])
    surf_in = active_out.inputs.get("Surface")
    if surf_in is None or not surf_in.is_linked:
        return []

    # BFS upstream from Surface to find shader nodes with a Normal input, then trace their Normal upstream
    surf_nodes = []
    seen_s = set()
    stack_s = [lk.from_node for lk in surf_in.links if lk.from_node is not None]
    while stack_s:
        nd = stack_s.pop()
        if nd in seen_s:
            continue
        seen_s.add(nd)
        surf_nodes.append(nd)
        for inp in nd.inputs:
            if inp.is_linked:
                for lk in inp.links:
                    if lk.from_node is not None and lk.from_node not in seen_s:
                        stack_s.append(lk.from_node)

    # First collect ShaderNodeGroups specifically upstream of any `Normal` socket on active shaders
    norm_groups = []
    seen_n = set()
    stack_n = []
    for nd in surf_nodes:
        ni = nd.inputs.get("Normal")
        if ni is not None and ni.is_linked:
            for lk in ni.links:
                if lk.from_node is not None:
                    stack_n.append(lk.from_node)
    while stack_n:
        nd = stack_n.pop()
        if nd in seen_n:
            continue
        seen_n.add(nd)
        if nd.bl_idname == 'ShaderNodeGroup' and nd.node_tree is not None:
            norm_groups.append(nd)
        for inp in nd.inputs:
            if inp.is_linked:
                for lk in inp.links:
                    if lk.from_node is not None and lk.from_node not in seen_n:
                        stack_n.append(lk.from_node)
    return norm_groups


def _read_gn_mod_input(mod, sock_name):
    if mod is None or mod.type != 'NODES' or mod.node_group is None:
        return None
    for s in mod.node_group.interface.items_tree:
        if getattr(s, "item_type", None) == 'SOCKET' and getattr(s, "in_out", None) == 'INPUT' and s.name == sock_name:
            try:
                if hasattr(mod, "properties") and hasattr(mod.properties, "inputs") and hasattr(mod.properties.inputs, s.identifier):
                    val = getattr(mod.properties.inputs, s.identifier).value
                    if val is not None:
                        return val
                elif s.identifier in mod and mod[s.identifier] is not None:
                    return mod[s.identifier]
            except (AttributeError, TypeError, KeyError, ReferenceError, RuntimeError) as exc:
                diagnostics.report("ownership.input", exc)
            return getattr(s, "default_value", None)
    return None


def _has_mat_name(ob, mat_name):
    if ob is None or ob.type != 'MESH' or ob.data is None:
        return False
    return any(m is not None and m.name == mat_name for m in ob.data.materials)


def claim_legacy_v136_group(scene, cfg, legacy_names):
    """
    Strictly dependency-verified claiming of a legacy v1.3.6 group (where `cfg.group_uid == ""`).
    Check resource dependencies before claiming objects or node groups.
      - If the legacy group has NOT built a verified simulator (no real UV_Transfer / XPBD / slime_ob),
        assigns a fresh UID and skips claiming resources with matching names.
      - Follows actual modifier & node-tree references (`Source Slime`, `Wall Object`, `Baffle Object`,
        `Collection Info`, `Slime2D_L4_Tex`) instead of names, so renamed real plugin objects are found
        while skipping artist objects that share a legacy name.
    Idempotent once `cfg.group_uid` is set. Returns list of warning strings for skipped ambiguous items.
    """
    if cfg is None or getattr(cfg, "group_uid", ""):
        return []

    warnings = []
    uid = generate_unique_uid()
    cfg.group_uid = uid

    def _can_claim(db):
        if db is None:
            return False
        existing_uid = get_owner_uid(db)
        return (not existing_uid) or (existing_uid == uid)

    target = cfg.target_obj if (cfg.target_obj is not None and is_datablock_valid(cfg.target_obj, bpy.data.objects)) else None

    # Step 1: Locate verified UV_Transfer modifier on target_obj (by actual GeometryNodeTree structure, NOT name alone!)
    uvt_mod = None
    uvt_ng = None
    slime_ob = None
    if target is not None:
        for m in target.modifiers:
            if m.type == 'NODES' and _is_verified_uv_transfer_ng(m.node_group) and _can_claim(m.node_group):
                if m.name == legacy_names["uv_transfer_mod"] or m.node_group.name == legacy_names["uv_transfer_ng"]:
                    uvt_mod = m
                    uvt_ng = m.node_group
                    break
        if uvt_mod is not None:
            src_slime = _read_gn_mod_input(uvt_mod, "Source Slime")
            if isinstance(src_slime, bpy.types.Object) and src_slime.type == 'MESH' and is_datablock_valid(src_slime, bpy.data.objects):
                slime_ob = src_slime

    # Fallback for slime_ob ONLY if object has verified XPBD GeometryNodeTree modifier AND valid polar-pad mesh
    if slime_ob is None:
        cand_slime = bpy.data.objects.get(legacy_names["slime_obj"])
        if cand_slime is not None and cand_slime.type == 'MESH' and _can_claim(cand_slime):
            has_xpbd = any(m.type == 'NODES' and _is_verified_xpbd_ng(m.node_group) for m in cand_slime.modifiers)
            if has_xpbd and (len(cand_slime.data.vertices) % 257 == 0):
                slime_ob = cand_slime

    # Find verified XPBD modifier on slime_ob
    xpbd_mod = None
    xpbd_ng = None
    if slime_ob is not None:
        for m in slime_ob.modifiers:
            if m.type == 'NODES' and _is_verified_xpbd_ng(m.node_group) and _can_claim(m.node_group):
                xpbd_mod = m
                xpbd_ng = m.node_group
                break

    # If NO verified simulator exists (e.g. unbuilt legacy group), do NOT claim ANY object/collection/image/node_group!
    if slime_ob is None and uvt_mod is None:
        isl_new, phi_new = make_group_attr_names(uid)
        cfg.island_attr_name = isl_new
        cfg.phi_attr_name = phi_new
        cfg.uv_transfer_mod_name = f"Slime2D_{cfg.gid}_UV_Transfer_{uid[:6]}"
        cfg.bump_inject_label = f"Slime2D_{cfg.gid}_BumpInject_{uid[:6]}"
        return warnings

    # Step 2: Claim verified core simulator datablocks strictly via dependency graph!
    if uvt_ng is not None and _can_claim(uvt_ng):
        tag_owned(uvt_ng, uid, "uv_transfer_ng")
        cfg.uv_transfer_ng_ref = uvt_ng
        cfg.uv_transfer_mod_name = uvt_mod.name
    else:
        cfg.uv_transfer_mod_name = f"Slime2D_{cfg.gid}_UV_Transfer_{uid[:6]}"

    if slime_ob is not None and _can_claim(slime_ob):
        tag_owned(slime_ob, uid, "slime_obj")
        if slime_ob.data is not None and _can_claim(slime_ob.data):
            tag_owned(slime_ob.data, uid, "slime_obj_data")
        cfg.slime_obj_ref = slime_ob

    wall_exp_ob = None
    baffle_ob = None
    ctrl_col = None
    if xpbd_ng is not None and _can_claim(xpbd_ng):
        tag_owned(xpbd_ng, uid, "xpbd_ng")
        cfg.xpbd_ng_ref = xpbd_ng
        # Read REAL Wall Object & Baffle Object directly from XPBD modifier (immune to renames & name collisions!)
        w_cand = _read_gn_mod_input(xpbd_mod, "Wall Object")
        if isinstance(w_cand, bpy.types.Object) and w_cand.type == 'MESH' and is_datablock_valid(w_cand, bpy.data.objects) and _can_claim(w_cand):
            wall_exp_ob = w_cand
            tag_owned(wall_exp_ob, uid, "wall_exp")
            if wall_exp_ob.data is not None and _can_claim(wall_exp_ob.data):
                tag_owned(wall_exp_ob.data, uid, "wall_exp_data")
            cfg.wall_exp_ref = wall_exp_ob

        b_cand = _read_gn_mod_input(xpbd_mod, "Baffle Object")
        if isinstance(b_cand, bpy.types.Object) and b_cand.type == 'MESH' and is_datablock_valid(b_cand, bpy.data.objects) and _can_claim(b_cand):
            baffle_ob = b_cand
            tag_owned(baffle_ob, uid, "baffle_mesh")
            if baffle_ob.data is not None and _can_claim(baffle_ob.data):
                tag_owned(baffle_ob.data, uid, "baffle_mesh_data")
            cfg.baffle_obj_ref = baffle_ob

        # Read REAL ctrl_col from XPBD modifier's "Control Collection" input (fallback: Collection Info node)
        c_cand = _read_gn_mod_input(xpbd_mod, "Control Collection")
        if not isinstance(c_cand, bpy.types.Collection):
            for n in xpbd_ng.nodes:
                if n.bl_idname == 'GeometryNodeCollectionInfo':
                    c_cand = n.inputs[0].default_value
                    if isinstance(c_cand, bpy.types.Collection):
                        break
        if isinstance(c_cand, bpy.types.Collection) and is_datablock_valid(c_cand, bpy.data.collections) and _can_claim(c_cand):
            ctrl_col = c_cand
            tag_owned(ctrl_col, uid, "ctrl_col")
            cfg.ctrl_col_ref = ctrl_col

    # Resolve sim_col strictly as the collection actually containing verified `slime_ob`!
    sim_col = None
    if slime_ob is not None:
        for c in slime_ob.users_collection:
            if c.name == legacy_names["sim_col"] and _can_claim(c):
                sim_col = c
                break
        if sim_col is None:
            for c in slime_ob.users_collection:
                if c != scene.collection and _can_claim(c):
                    sim_col = c
                    break
    if sim_col is not None:
        tag_owned(sim_col, uid, "sim_col")
        cfg.sim_col_ref = sim_col

    # Check if an unrelated manual object collided with the default wall_exp name in sim_col -> warn & leave untouched!
    if sim_col is not None:
        colliding_wall = bpy.data.objects.get(legacy_names["wall_exp"])
        if colliding_wall is not None and colliding_wall != wall_exp_ob and colliding_wall.name in sim_col.objects:
            warnings.append(f"[{cfg.gid}] 发现同名手工物体 '{colliding_wall.name}'（非当前 XPBD 引用墙体），已保留未认领。")

    # Reference visual frames inside verified sim_col ONLY if generated material signature matches!
    if sim_col is not None:
        frame_specs = [
            ("wall_orig", "wall_orig_ref"),
            ("wall_exp_rib", "wall_exp_rib_ref"),
            ("uv_frame", "uv_frame_ref"),
        ]
        for key, ref_attr in frame_specs:
            ob = sim_col.objects.get(legacy_names[key])
            mat_sig = f"Slime2D_Mat_{legacy_names[key]}"
            if ob is not None and ob.type == 'MESH' and _has_mat_name(ob, mat_sig) and _can_claim(ob):
                tag_owned(ob, uid, key)
                if ob.data is not None and _can_claim(ob.data):
                    tag_owned(ob.data, uid, f"{key}_data")
                setattr(cfg, ref_attr, ob)
            elif ob is not None and not is_owned(ob):
                warnings.append(f"[{cfg.gid}] 集合中同名物体 '{ob.name}' 特征与插件参考框不符，已保留未认领。")

    # Step 3: Conservative ownership for legacy control empties & 3D markers!
    # Legacy v1.3.6 empties lack creation metadata. Avoid inferring exclusive deletion
    # ownership from appearance/naming alone (prevents deleting artist-replaced empties when originals
    # were moved out). Legacy empties remain readable in compatibility mode and are safely preserved
    # (unlinked to scene root) if the group is removed. Newly created v1.3.7+ controls carry explicit
    # creation ownership tags and continue to clean up normally!
    if ctrl_col is not None and len(ctrl_col.objects) > 0:
        warnings.append(
            f"[{cfg.gid}] 旧版控制点集合 '{ctrl_col.name}' 缺少插件创建归属记录，已按保守兼容模式读取（删组时保留并移出，不自动删除）。"
        )

    if sim_col is not None:
        # Sub-collections strictly as children of verified sim_col
        mark_col = sim_col.children.get(legacy_names["mark_col"])
        if mark_col is not None and _can_claim(mark_col):
            tag_owned(mark_col, uid, "mark_col")
            cfg.mark_col_ref = mark_col
            if len(mark_col.objects) > 0:
                warnings.append(
                    f"[{cfg.gid}] 旧版 3D 标记集合 '{mark_col.name}' 缺少创建归属记录，已按保守兼容模式保留。"
                )

        guide3d_col = sim_col.children.get(legacy_names["guide3d_col"])
        if guide3d_col is not None and _can_claim(guide3d_col):
            tag_owned(guide3d_col, uid, "guide3d_col")
            cfg.guide3d_col_ref = guide3d_col
            for ob in guide3d_col.objects:
                gp = getattr(ob, "slime2d_guide", None)
                if ob.type == 'CURVE' and gp is not None and gp.is_guide and _can_claim(ob):
                    tag_owned(ob, uid, "guide_3d")
                    if ob.data is not None and _can_claim(ob.data):
                        tag_owned(ob.data, uid, "guide_3d_data")

        guide_col = sim_col.children.get(legacy_names["guide_col"])
        if guide_col is not None and _can_claim(guide_col):
            tag_owned(guide_col, uid, "guide_col")
            cfg.guide_col_ref = guide_col
            cpfx = legacy_names["ctrl2d_prefix"]
            spfx = legacy_names["synced2d_prefix"]
            for ob in guide_col.objects:
                gp = getattr(ob, "slime2d_guide", None)
                if ob.type == 'CURVE' and gp is not None and gp.is_guide and _can_claim(ob):
                    if ob.name.startswith(cpfx) or getattr(gp, "is_control_proxy", False):
                        role = "guide_2d_ctrl"
                    elif ob.name.startswith(spfx):
                        role = "guide_2d_proj"
                    else:
                        role = "guide_2d_legacy"
                    tag_owned(ob, uid, role)
                    if ob.data is not None and _can_claim(ob.data):
                        tag_owned(ob.data, uid, f"{role}_data")

    # Step 4: Claim Bump Shader Node Group & L4 Image STRICTLY via target material's live normal chain & verified structure!
    ng_bump = None
    # 4a. First priority: trace active Material Output -> Surface -> Normal chain on `target`'s materials.
    # This accurately finds the real legacy RidgeBump node group EVEN IF the artist renamed it (e.g. `ArtistRenamedOriginal`)!
    if target is not None:
        normal_cands = []
        for slot in target.material_slots:
            m = slot.material
            for gn_node in _collect_normal_chain_groups_from_material(m):
                nt_cand = gn_node.node_tree
                if is_verified_bump_sh_ng(nt_cand) and _can_claim(nt_cand):
                    normal_cands.append((gn_node, nt_cand))
        if normal_cands:
            preferred = [
                nt_c for gn_n, nt_c in normal_cands
                if nt_c.name == legacy_names["bump_sh_ng"] or gn_n.label == legacy_names["bump_inject_label"]
            ]
            if preferred:
                ng_bump = preferred[0]
            else:
                uniq_nts = list(dict.fromkeys(nt_c for _, nt_c in normal_cands))
                if len(uniq_nts) == 1:
                    ng_bump = uniq_nts[0]
                else:
                    warnings.append(
                        f"[{cfg.gid}] 目标材质法线链上检测到多个候选凹凸节点组，已保守保留未自动认领。"
                    )

    # 4b. Second priority: any verified ShaderNodeGroup in `target`'s materials with matching legacy name/label
    if ng_bump is None and target is not None:
        for slot in target.material_slots:
            m = slot.material
            if m is None or m.node_tree is None:
                continue
            for n in m.node_tree.nodes:
                if n.bl_idname == 'ShaderNodeGroup' and is_verified_bump_sh_ng(n.node_tree) and _can_claim(n.node_tree):
                    if n.node_tree.name == legacy_names["bump_sh_ng"] or n.label == legacy_names["bump_inject_label"]:
                        ng_bump = n.node_tree
                        break
            if ng_bump is not None:
                break

    # 4c. Last fallback: legacy default name ONLY if it passes full RidgeBump structural verification!
    if ng_bump is None:
        cand_bump = bpy.data.node_groups.get(legacy_names["bump_sh_ng"])
        if cand_bump is not None and is_verified_bump_sh_ng(cand_bump) and _can_claim(cand_bump):
            ng_bump = cand_bump

    # Warn if an unrelated manual node group occupies the legacy default name
    same_name_ng = bpy.data.node_groups.get(legacy_names["bump_sh_ng"])
    if same_name_ng is not None and same_name_ng != ng_bump and not is_owned(same_name_ng):
        warnings.append(
            f"[{cfg.gid}] 发现同名非插件着色器节点组 '{same_name_ng.name}'，已保留且禁止写入。"
        )

    if ng_bump is not None:
        tag_owned(ng_bump, uid, "bump_sh_ng")
        cfg.bump_sh_ng_ref = ng_bump
        # Read legacy L4 image STRICTLY from verified bump_sh_ng's L4 texture node (supports `★L4皮纹贴图` & persistent role).
        # Keep unowned legacy images outside plugin ownership.
        # Non-shared legacy images are kept as read-only refs so viewing & direct export work immediately,
        # while the first L4 refresh will ALWAYS create a fresh owned 32-bit float image and preserve
        # the original image pixels unchanged.
        tex_node = find_bump_group_l4_tex_node(ng_bump)
        if tex_node is not None:
            tex_node[NODE_ROLE_KEY] = "l4_tex"
            im_cand = tex_node.image
            if im_cand is not None and is_datablock_valid(im_cand, bpy.data.images) and _can_claim(im_cand):
                if is_image_referenced_externally(im_cand, exclude_node_groups={ng_bump}):
                    warnings.append(
                        f"[{cfg.gid}] 凹凸节点组当前绑定了外部共用图像 '{im_cand.name}'，已保护未认领；刷新 L4 时将创建独立图像而不改动原图。"
                    )
                else:
                    cfg.l4_img_ref = im_cand
                    warnings.append(
                        f"[{cfg.gid}] 旧工程图像 '{im_cand.name}' 已以只读模式关联（可直接查看与导出；首次刷新 L4 将新建独立贴图，保留原图像素）。"
                    )

    if target is not None and cfg.bump_sh_ng_ref is not None:
        pmat = bpy.data.materials.get(legacy_names["default_skin_mat"])
        if pmat is not None and _can_claim(pmat) and any(s.material == pmat for s in target.material_slots):
            if pmat.node_tree is not None and any(
                n.bl_idname == 'ShaderNodeGroup' and n.node_tree == cfg.bump_sh_ng_ref for n in pmat.node_tree.nodes
            ):
                tag_owned(pmat, uid, "preview_mat")
                cfg.preview_mat_ref = pmat

    cfg.bump_inject_label = legacy_names["bump_inject_label"]

    # Preserve attribute names referenced by the legacy shader.
    reads_legacy_isl = False
    reads_legacy_phi = False
    if cfg.bump_sh_ng_ref is not None:
        for n in cfg.bump_sh_ng_ref.nodes:
            if n.bl_idname == 'ShaderNodeAttribute':
                if n.attribute_name == "is_target_island":
                    reads_legacy_isl = True
                elif n.attribute_name == "slime_phi":
                    reads_legacy_phi = True
    isl_new, phi_new = make_group_attr_names(uid)
    cfg.island_attr_name = "is_target_island" if reads_legacy_isl else isl_new
    cfg.phi_attr_name = "slime_phi" if reads_legacy_phi else phi_new
    return warnings

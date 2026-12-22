# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Scene ownership, group bindings and verified data-block lookup."""

import bpy
from . import diagnostics, pad_ops, solver_gn, uv_wall, l4_synth, guide_ops, surface_map, ownership


def group_names(gid):
    """Return default per-group Blender datablock names for UI label `gid` (e.g. 'G01')."""
    g = gid or "G01"
    return {
        "gid": g,
        "sim_col": f"Slime2D_{g}",
        "ctrl_col": f"Slime2D_{g}_控制点",
        "guide_col": f"Slime2D_{g}_引导线",
        "guide3d_col": f"Slime2D_{g}_3D引导线",
        "mark_col": f"Slime2D_{g}_3D标记",
        "slime_obj": f"Slime2D_{g}_软体",
        "xpbd_ng": f"Slime2D_{g}_XPBD",
        "xpbd_mod": f"Slime2D_{g}_XPBD",
        "wall_exp": f"Slime2D_{g}_外扩碰撞墙",
        "wall_orig": f"Slime2D_{g}_原UV参考框",
        "wall_exp_rib": f"Slime2D_{g}_外扩参考框",
        "uv_frame": f"Slime2D_{g}_UV01画布框",
        "baffle_mesh": f"Slime2D_{g}_隔断碰撞边",
        "ctrl_prefix": f"Slime_{g}_Ctrl_",
        "mark_prefix": f"Slime_{g}_Mark_",
        "flow_curve": f"Slime2D_{g}_流向线",
        "baffle_curve": f"Slime2D_{g}_隔断线",
        "flow3d_curve": f"Slime2D_{g}_流向线",
        "baffle3d_curve": f"Slime2D_{g}_隔断线",
        "ctrl2d_prefix": f"Slime2D_{g}_2D控点_",
        "synced2d_prefix": f"Slime2D_{g}_由3D同步_",
        "uv_transfer_ng": f"Slime2D_{g}_UV_Transfer",
        "uv_transfer_mod": f"Slime2D_{g}_UV_Transfer",
        "bump_sh_ng": f"Slime2D_{g}_RidgeBump",
        "bump_inject_label": f"Slime2D_{g}_BumpInject",
        "l4_img": f"Slime2D_{g}_L4_Mask",
        "default_skin_mat": f"Slime2D_{g}_Mat_Skin",
    }


def _next_unique_gid(scene):
    """Allocate the next free UI label G01/G02/... in `scene`."""
    used = {g.gid for g in scene.slime2d_groups}
    idx = 1
    while f"G{idx:02d}" in used:
        idx += 1
    return f"G{idx:02d}"


def _init_new_group_identity(g, gid, scene=None):
    """Initialize a brand-new group's persistent internal identity & isolated attribute names."""
    uid = ownership.generate_unique_uid()
    g.gid = gid
    g.group_uid = uid
    g.preview_auto = True
    sc_owner = scene if isinstance(scene, bpy.types.Scene) else getattr(g, "id_data", None)
    if isinstance(sc_owner, bpy.types.Scene):
        g.origin_scene_name = sc_owner.name
    isl_attr, phi_attr = ownership.make_group_attr_names(uid)
    g.island_attr_name = isl_attr
    g.phi_attr_name = phi_attr
    tag = uid[:6]
    g.uv_transfer_mod_name = f"Slime2D_{gid}_UV_Transfer_{tag}"
    g.bump_inject_label = f"Slime2D_{gid}_BumpInject_{tag}"
    return uid


_DETACH_BUSY = False


def _group_cluster_key(cfg):
    """
    Identify the true physical resource cluster a group belongs to (using live datablock pointers).
    True `LINK_COPY` sibling scenes share the exact same `(sim_col, target_obj, slime_obj)` pointers,
    whereas `FULL_COPY` scenes receive duplicated collections/objects with distinct pointers!
    """
    sim_c = cfg.sim_col_ref if ownership.is_datablock_valid(cfg.sim_col_ref, bpy.data.collections) else None
    tgt_o = cfg.target_obj if ownership.is_datablock_valid(cfg.target_obj, bpy.data.objects) else None
    sl_o = cfg.slime_obj_ref if ownership.is_datablock_valid(cfg.slime_obj_ref, bpy.data.objects) else None
    return (
        sim_c.as_pointer() if sim_c is not None else 0,
        tgt_o.as_pointer() if tgt_o is not None else 0,
        sl_o.as_pointer() if sl_o is not None else 0,
    )


def _partition_same_uid_clusters(uid):
    """
    Partition every `(sc_idx, scene, cfg)` across all scenes sharing `uid` into clusters that
    genuinely share physical collections/objects (`LINK_COPY` siblings stay together in one cluster;
    `FULL_COPY` branches form distinct clusters).
    """
    if not uid:
        return []
    buckets = {}
    order = []
    for sc_idx, sc in enumerate(bpy.data.scenes):
        if not hasattr(sc, "slime2d_groups"):
            continue
        for g in sc.slime2d_groups:
            if getattr(g, "group_uid", "") != uid:
                continue
            key = _group_cluster_key(g)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append((sc_idx, sc, g))
    return [buckets[k] for k in order]


def _is_unsplit_full_copy(scene, cfg):
    """
    Pure read-only check: return True if `cfg.group_uid` spans TWO OR MORE distinct physical
    resource clusters across scenes (handles arbitrary `LINK_COPY` + `FULL_COPY` combinations!).
    Safe to call inside `depsgraph_update_post`, `frame_change_pre`, and `Panel.draw()`.
    """
    if len(bpy.data.scenes) <= 1 or scene is None or cfg is None or not cfg.group_uid:
        return False
    return len(_partition_same_uid_clusters(cfg.group_uid)) > 1


def _fork_single_cluster(cluster, old_uid):
    """
    Fork ONE physical resource cluster `[(sc_idx, sc, cfg), ...]` (a `FULL_COPY` group and all of
    its own `LINK_COPY` siblings) together into a single fresh UID and isolated datablocks so:
      - siblings inside `cluster` KEEP their intended linked sharing with each other, AND
      - each cluster gets separate writable resources.
    """
    rep_idx, rep_sc, rep_cfg = cluster[0]
    new_uid = ownership.generate_unique_uid()
    cluster_pairs = {(sc, g) for _, sc, g in cluster}
    ext_refs = ownership.collect_other_group_refs(exclude_pairs=cluster_pairs)
    gn = group_names(rep_cfg.gid)

    cur_sim = rep_cfg.sim_col_ref if ownership.is_datablock_valid(rep_cfg.sim_col_ref, bpy.data.collections) else None
    cur_tgt = rep_cfg.target_obj if ownership.is_datablock_valid(rep_cfg.target_obj, bpy.data.objects) else None

    # Pixel reads can fail. Do them before changing any ID or ownership tag.
    old_img = rep_cfg.l4_img_ref
    new_img = old_img
    if old_img and old_img in ext_refs["images"]:
        new_img = l4_synth.fork_image(old_img, new_uid, gn["l4_img"])
        rep_cfg.l4_img_ref = new_img
        rep_cfg.l4_pack_status = "PACKED" if new_img.packed_file and not new_img.is_dirty else "UNPACKED"
    elif old_img and ownership.is_owned_by(old_img, old_uid, "l4_img"):
        ownership.tag_owned(old_img, new_uid, "l4_img")
    rep_cfg.group_uid = new_uid
    rep_cfg.origin_scene_name = rep_sc.name

    # 1. Re-tag duplicated collections/objects/data inside `cur_sim` (strictly skipping anything still in `ext_refs`!)
    def _retag_col_tree(col):
        if col is None or not ownership.is_datablock_valid(col, bpy.data.collections):
            return
        if col in ext_refs["collections"]:
            return
        if ownership.is_owned_by(col, old_uid):
            ownership.tag_owned(col, new_uid, ownership.get_role(col) or "sim_col")
        for ob in col.objects:
            if ob in ext_refs["objects"]:
                continue
            if ownership.is_owned_by(ob, old_uid):
                ownership.tag_owned(ob, new_uid, ownership.get_role(ob) or "obj")
                if ob.data is not None and ownership.is_owned_by(ob.data, old_uid):
                    shared_data = any(
                        getattr(o2, "data", None) == ob.data and o2 in ext_refs["objects"]
                        for o2 in bpy.data.objects
                    )
                    if not shared_data:
                        ownership.tag_owned(ob.data, new_uid, ownership.get_role(ob.data) or "data")
        for ch in col.children:
            _retag_col_tree(ch)

    if cur_tgt and cur_tgt.type == 'MESH' and cur_tgt.data.users == 1:
        if ownership.owns_mask(cur_tgt.data, rep_cfg.island_attr_name, old_uid):
            cur_tgt.data[ownership.mask_key(rep_cfg.island_attr_name)] = new_uid
    _retag_col_tree(cur_sim)
    guide_ops.restore_trios(rep_cfg, copied=True)

    # 3. Fork shared Bump Shader Node Group & rewire its real L4 texture node (supports `★L4皮纹贴图` & persistent role!)
    old_sh = rep_cfg.bump_sh_ng_ref if ownership.is_datablock_valid(rep_cfg.bump_sh_ng_ref, bpy.data.node_groups) else None
    new_sh = old_sh
    if old_sh is not None and (old_sh in ext_refs["node_groups"] or ownership.is_owned_by(old_sh, old_uid)):
        if old_sh in ext_refs["node_groups"]:
            sh_cp = old_sh.copy()
            sh_cp.name = ownership.pick_unique_name(bpy.data.node_groups, gn["bump_sh_ng"], new_uid)
            ownership.tag_owned(sh_cp, new_uid, "bump_sh_ng")
            rep_cfg.bump_sh_ng_ref = sh_cp
            new_sh = sh_cp
        else:
            ownership.tag_owned(old_sh, new_uid, "bump_sh_ng")
    if new_sh is not None and new_img is not None:
        tex_node = ownership.find_bump_group_l4_tex_node(new_sh)
        if tex_node is not None:
            tex_node[ownership.NODE_ROLE_KEY] = "l4_tex"
            tex_node.image = new_img

    # Re-point shader group node inside `cur_tgt`'s material(s), localizing any material shared with external objects/scenes!
    if cur_tgt is not None and cur_tgt.type == 'MESH' and old_sh is not None and new_sh is not None and new_sh != old_sh:
        for slot_idx, slot in enumerate(cur_tgt.material_slots):
            m = slot.material
            if m is None or m.node_tree is None:
                continue
            uses_old = any(n.bl_idname == 'ShaderNodeGroup' and n.node_tree == old_sh for n in m.node_tree.nodes)
            if not uses_old:
                continue
            if m in ext_refs["materials"]:
                m_eff = m.copy()
                m_eff.name = ownership.pick_unique_name(bpy.data.materials, f"{m.name}_Slime2D_{rep_cfg.gid}", new_uid)
                if cur_tgt.data.users > 1:
                    slot.link = 'OBJECT'
                slot.material = m_eff
            else:
                m_eff, _, _ = uv_wall._localize_shared_material_for_target(cur_tgt, slot_idx, m, rep_cfg.gid)
            for n in m_eff.node_tree.nodes:
                if n.bl_idname == 'ShaderNodeGroup' and n.node_tree == old_sh:
                    n.node_tree = new_sh
            if rep_cfg.preview_mat_ref == m:
                rep_cfg.preview_mat_ref = m_eff
                ownership.tag_owned(m_eff, new_uid, "preview_mat")

    if rep_cfg.preview_mat_ref is not None and ownership.is_datablock_valid(rep_cfg.preview_mat_ref, bpy.data.materials):
        if rep_cfg.preview_mat_ref in ext_refs["materials"]:
            rep_cfg.preview_mat_ref = None
        elif ownership.is_owned_by(rep_cfg.preview_mat_ref, old_uid):
            ownership.tag_owned(rep_cfg.preview_mat_ref, new_uid, "preview_mat")

    # 4. Fork shared XPBD Geometry Node Group & rebind duplicated ctrl_col / wall / baffle (including modifier sockets!)
    old_xpbd = rep_cfg.xpbd_ng_ref if ownership.is_datablock_valid(rep_cfg.xpbd_ng_ref, bpy.data.node_groups) else None
    slime_ob = rep_cfg.slime_obj_ref if ownership.is_datablock_valid(rep_cfg.slime_obj_ref, bpy.data.objects) else None
    if old_xpbd is not None and old_xpbd in ext_refs["node_groups"]:
        xpbd_cp = old_xpbd.copy()
        xpbd_cp.name = ownership.pick_unique_name(bpy.data.node_groups, gn["xpbd_ng"], new_uid)
        ownership.tag_owned(xpbd_cp, new_uid, "xpbd_ng")
        ctrl_col = rep_cfg.ctrl_col_ref if ownership.is_datablock_valid(rep_cfg.ctrl_col_ref, bpy.data.collections) else None
        wall_ob = rep_cfg.wall_exp_ref if ownership.is_datablock_valid(rep_cfg.wall_exp_ref, bpy.data.objects) else None
        baf_ob = rep_cfg.baffle_obj_ref if ownership.is_datablock_valid(rep_cfg.baffle_obj_ref, bpy.data.objects) else None
        if ctrl_col is not None:
            for n in xpbd_cp.nodes:
                if n.bl_idname == 'GeometryNodeCollectionInfo':
                    n.inputs[0].default_value = ctrl_col
        for s in xpbd_cp.interface.items_tree:
            if getattr(s, "in_out", None) == 'INPUT':
                if s.name == "Wall Object" and wall_ob is not None:
                    s.default_value = wall_ob
                elif s.name == "Baffle Object" and baf_ob is not None:
                    s.default_value = baf_ob
                elif s.name == "Control Collection" and ctrl_col is not None:
                    s.default_value = ctrl_col
        if slime_ob is not None:
            for m in slime_ob.modifiers:
                if m.type == 'NODES' and m.node_group == old_xpbd:
                    m.node_group = xpbd_cp
                    if ctrl_col is not None:
                        solver_gn.set_gn_modifier_input_on_mod(m, "Control Collection", ctrl_col)
                    if wall_ob is not None:
                        solver_gn.set_gn_modifier_input_on_mod(m, "Wall Object", wall_ob)
                    if baf_ob is not None:
                        solver_gn.set_gn_modifier_input_on_mod(m, "Baffle Object", baf_ob)
                    break
        rep_cfg.xpbd_ng_ref = xpbd_cp
    elif old_xpbd is not None and ownership.is_owned_by(old_xpbd, old_uid):
        ownership.tag_owned(old_xpbd, new_uid, "xpbd_ng")

    # 5. Fork shared UV_Transfer Geometry Node Group & rebind duplicated slime_ob
    old_uvt = rep_cfg.uv_transfer_ng_ref if ownership.is_datablock_valid(rep_cfg.uv_transfer_ng_ref, bpy.data.node_groups) else None
    if old_uvt is not None and old_uvt in ext_refs["node_groups"]:
        uvt_cp = old_uvt.copy()
        uvt_cp.name = ownership.pick_unique_name(bpy.data.node_groups, gn["uv_transfer_ng"], new_uid)
        ownership.tag_owned(uvt_cp, new_uid, "uv_transfer_ng")
        if cur_tgt is not None:
            mod_u, _ = uv_wall.resolve_owned_uv_transfer_modifier(
                cur_tgt, group_uid=old_uid, uvt_ng=old_uvt, expected_mod_name=rep_cfg.uv_transfer_mod_name,
            )
            if mod_u is not None:
                mod_u.node_group = uvt_cp
                if slime_ob is not None:
                    solver_gn.set_gn_modifier_input_on_mod(mod_u, "Source Slime", slime_ob)
                rep_cfg.uv_transfer_mod_name = mod_u.name
        rep_cfg.uv_transfer_ng_ref = uvt_cp
    elif old_uvt is not None and ownership.is_owned_by(old_uvt, old_uid):
        ownership.tag_owned(old_uvt, new_uid, "uv_transfer_ng")

    # 6. Keep every `LINK_COPY` sibling inside this same cluster linked to the exact same forked identity & refs!
    for _, _, mate in cluster[1:]:
        mate.group_uid = new_uid
        mate.origin_scene_name = rep_sc.name
        mate.l4_img_ref = rep_cfg.l4_img_ref
        mate.l4_pack_status = rep_cfg.l4_pack_status
        mate.bump_sh_ng_ref = rep_cfg.bump_sh_ng_ref
        mate.xpbd_ng_ref = rep_cfg.xpbd_ng_ref
        mate.uv_transfer_ng_ref = rep_cfg.uv_transfer_ng_ref
        mate.uv_transfer_mod_name = rep_cfg.uv_transfer_mod_name
        mate.preview_mat_ref = rep_cfg.preview_mat_ref


def _detach_same_uid_clusters(uid, clusters=None):
    """
    Separate all distinct `FULL_COPY` physical clusters currently sharing `uid`:
      - The original cluster (matching `origin_scene_name`, or earliest scene index in `bpy.data.scenes`)
        ALWAYS keeps the original `uid` and datablocks untouched, regardless of which scene is active!
      - Every other independent cluster (together with all of its own `LINK_COPY` siblings) is forked
        as one cohesive unit into a fresh UID and isolated datablocks.
    """
    global _DETACH_BUSY
    if _DETACH_BUSY or not uid:
        return False
    if clusters is None:
        clusters = _partition_same_uid_clusters(uid)
    if len(clusters) <= 1:
        return False

    _DETACH_BUSY = True
    try:
        # Determine the canonical original cluster: prefer explicit `origin_scene_name`, else earliest scene index.
        keep_idx = None
        for idx, cl in enumerate(clusters):
            if any(getattr(g, "origin_scene_name", "") and sc.name == g.origin_scene_name for _, sc, g in cl):
                keep_idx = idx
                break
        if keep_idx is None:
            keep_idx = min(range(len(clusters)), key=lambda idx: min(sc_idx for sc_idx, _, _ in clusters[idx]))

        # Record explicit origin_scene_name on the preserved original cluster so future switches stay unambiguous
        orig_sc_name = clusters[keep_idx][0][1].name
        for _, _, og in clusters[keep_idx]:
            if not getattr(og, "origin_scene_name", ""):
                og.origin_scene_name = orig_sc_name

        did_any = False
        for idx, cl in enumerate(clusters):
            if idx == keep_idx:
                continue
            _fork_single_cluster(cl, uid)
            did_any = True
        return did_any
    finally:
        _DETACH_BUSY = False


def _detach_full_copy_group_if_needed(scene, cfg):
    """
    Ensure `cfg` (and any mixed `LINK_COPY`/`FULL_COPY` siblings sharing its UID) is cleanly separated
    into per-cluster isolated resources BEFORE first edit.
    Runs independently of live sync and freeze settings.
    """
    if scene is None or cfg is None or not getattr(cfg, "group_uid", ""):
        return False
    return _detach_same_uid_clusters(cfg.group_uid)


def _detach_pending_full_copy_scenes():
    """
    Main-thread safe sweep across all scenes to isolate any newly created `FULL_COPY` (or mixed
    `LINK_COPY` + `FULL_COPY`) scene clusters, completely independent of `live_3d_sync` or `is_frozen`
    outside depsgraph callbacks.
    Always preserves the original scene cluster's UID & datablocks regardless of which scene is active.
    """
    if _DETACH_BUSY:
        raise RuntimeError("Scene isolation is already running")
    if len(bpy.data.scenes) <= 1:
        return set()
    # Build one scene index per tick. Linked scenes remain one cluster.
    by_uid = {}
    for sc_idx, sc in enumerate(bpy.data.scenes):
        for cfg in getattr(sc, "slime2d_groups", ()):
            if cfg.group_uid:
                by_uid.setdefault(cfg.group_uid, []).append((sc_idx, sc, cfg))
    # A partially detached cluster must not receive writes on this tick.
    blocked = set()
    for uid, entries in by_uid.items():
        if len(entries) < 2:
            continue
        try:
            clusters = {}
            for entry in entries:
                clusters.setdefault(_group_cluster_key(entry[-1]), []).append(entry)
            if len(clusters) > 1:
                _detach_same_uid_clusters(uid, list(clusters.values()))
        except Exception as exc:
            diagnostics.report("scene.detach", exc, entries[0][-1])
            blocked.update(cfg.as_pointer() for _, _, cfg in entries)
    return blocked


def _ensure_group_ready(scene, cfg, allow_mutate=True, *, already_detached=False):
    """
    Guarantee `cfg` has a valid persistent `group_uid` and isolated attribute/modifier names.
    When `allow_mutate=True`:
      - Claims legacy v1.3.6 datablocks strictly via dependency graph if `cfg.group_uid == ""`.
      - Automatically forks shared mutable resources on `FULL_COPY` / mixed duplicated scenes before first edit.
    """
    if cfg is None:
        return None
    if not allow_mutate:
        return cfg
    if not cfg.group_uid:
        warns = ownership.claim_legacy_v136_group(scene, cfg, group_names(cfg.gid))
        if scene is not None and not cfg.origin_scene_name:
            cfg.origin_scene_name = scene.name
        if warns and not cfg.mat_status_msg:
            cfg.mat_status_msg = " ".join(warns)
    else:
        if not already_detached and len(bpy.data.scenes) > 1:
            _detach_full_copy_group_if_needed(scene, cfg)
        if scene is not None and not cfg.origin_scene_name:
            if not ownership.find_same_uid_other_groups(scene, cfg):
                cfg.origin_scene_name = scene.name
    if cfg.sim_col_ref and cfg.target_obj and not cfg.bound_target:
        if cfg.uv_transfer_ng_ref and any(m.type == 'NODES' and m.node_group == cfg.uv_transfer_ng_ref
                                           for m in cfg.target_obj.modifiers):
            cfg.bound_target = cfg.target_obj
    if cfg.guide3d_col_ref and cfg.guide_col_ref and not cfg.guide_bindings_checked:
        guide_ops.restore_trios(cfg)
        cfg.guide_bindings_checked = True
    if not cfg.island_attr_name or not cfg.phi_attr_name:
        isl_attr, phi_attr = ownership.make_group_attr_names(cfg.group_uid)
        if not cfg.island_attr_name:
            cfg.island_attr_name = isl_attr
        if not cfg.phi_attr_name:
            cfg.phi_attr_name = phi_attr
    if not cfg.uv_transfer_mod_name:
        cfg.uv_transfer_mod_name = f"Slime2D_{cfg.gid}_UV_Transfer_{cfg.group_uid[:6]}"
    if not cfg.bump_inject_label:
        cfg.bump_inject_label = f"Slime2D_{cfg.gid}_BumpInject_{cfg.group_uid[:6]}"
    return cfg


def _ensure_all_scene_groups_claimed(scene):
    if scene is None or not hasattr(scene, "slime2d_groups"):
        return
    for cfg in scene.slime2d_groups:
        _ensure_group_ready(scene, cfg, allow_mutate=True)


def get_active_group(scene, auto_create=False, allow_mutate=True):
    if scene is None or not hasattr(scene, "slime2d_groups"):
        return None
    groups = scene.slime2d_groups
    if len(groups) == 0:
        if not auto_create:
            return None
        gid = _next_unique_gid(scene)
        g = groups.add()
        _init_new_group_identity(g, gid)
        g.name = f"模拟组 {gid}"
        scene.slime2d_active_idx = 0
        return g
    idx = max(0, min(len(groups) - 1, int(scene.slime2d_active_idx)))
    g = groups[idx]
    if allow_mutate:
        _ensure_group_ready(scene, g, allow_mutate=True)
    return g


# ---- Direct-reference group datablock getters (resilient to renames & deleted/recreated GIDs!) ----
def _resolve_col(cfg, ref_attr, fallback_key, role):
    ref = getattr(cfg, ref_attr, None)
    if ref is not None and ownership.is_datablock_valid(ref, bpy.data.collections):
        return ref
    gn = group_names(cfg.gid)
    cand = bpy.data.collections.get(gn[fallback_key])
    if cand is not None and cfg.group_uid and ownership.is_owned_by(cand, cfg.group_uid, role=role):
        setattr(cfg, ref_attr, cand)
        return cand
    return None


def _resolve_obj(cfg, ref_attr, role):
    # Legacy discovery belongs to claim_legacy_v136_group. A name or even
    # matching tags on an object copy cannot restore a lost direct binding.
    ref = getattr(cfg, ref_attr, None)
    if (ownership.is_datablock_valid(ref, bpy.data.objects)
            and ownership.is_owned_by(ref, cfg.group_uid, role)
            and (not ownership.has_instance_key(ref)
                 or (cfg.sim_col_ref and ownership.is_registered(cfg.sim_col_ref, ref)))):
        return ref
    return None


def _resolve_ng(cfg, ref_attr, fallback_key, role):
    ref = getattr(cfg, ref_attr, None)
    if ref is not None and ownership.is_datablock_valid(ref, bpy.data.node_groups):
        return ref
    gn = group_names(cfg.gid)
    cand = bpy.data.node_groups.get(gn[fallback_key])
    if cand is not None and cfg.group_uid and ownership.is_owned_by(cand, cfg.group_uid, role=role):
        setattr(cfg, ref_attr, cand)
        return cand
    return None


def _get_sim_col(cfg):
    return _resolve_col(cfg, "sim_col_ref", "sim_col", "sim_col")


def _get_ctrl_col(cfg):
    return _resolve_col(cfg, "ctrl_col_ref", "ctrl_col", "ctrl_col")


def _get_guide_col(cfg):
    return _resolve_col(cfg, "guide_col_ref", "guide_col", "guide_col")


def _get_guide3d_col(cfg):
    return _resolve_col(cfg, "guide3d_col_ref", "guide3d_col", "guide3d_col")


def _get_mark_col(cfg):
    return _resolve_col(cfg, "mark_col_ref", "mark_col", "mark_col")


def _get_slime_obj(cfg):
    return _resolve_obj(cfg, "slime_obj_ref", "slime_obj")


def _get_wall_exp(cfg):
    return _resolve_obj(cfg, "wall_exp_ref", "wall_exp")


def _get_wall_orig(cfg):
    return _resolve_obj(cfg, "wall_orig_ref", "wall_orig")


def _get_wall_exp_rib(cfg):
    return _resolve_obj(cfg, "wall_exp_rib_ref", "wall_exp_rib")


def _get_baffle_obj(cfg):
    return _resolve_obj(cfg, "baffle_obj_ref", "baffle_mesh")


def _get_xpbd_ng(cfg):
    return _resolve_ng(cfg, "xpbd_ng_ref", "xpbd_ng", "xpbd_ng")


def _get_uv_transfer_ng(cfg):
    return _resolve_ng(cfg, "uv_transfer_ng_ref", "uv_transfer_ng", "uv_transfer_ng")


def _get_bump_sh_ng(cfg):
    return _resolve_ng(cfg, "bump_sh_ng_ref", "bump_sh_ng", "bump_sh_ng")


def _get_l4_img(cfg):
    ref = getattr(cfg, "l4_img_ref", None)
    if ref is not None and ownership.is_datablock_valid(ref, bpy.data.images):
        return ref
    gn = group_names(cfg.gid)
    cand = bpy.data.images.get(gn["l4_img"])
    if cand is not None and cfg.group_uid and ownership.is_owned_by(cand, cfg.group_uid, role="l4_img"):
        cfg.l4_img_ref = cand
        return cand
    return None


def _get_island_attr(cfg):
    return cfg.island_attr_name or "is_target_island"


def _get_phi_attr(cfg):
    return cfg.phi_attr_name or "slime_phi"


def _get_uv_mod_name(cfg):
    return cfg.uv_transfer_mod_name or group_names(cfg.gid)["uv_transfer_mod"]


def _get_bump_label(cfg):
    return cfg.bump_inject_label or group_names(cfg.gid)["bump_inject_label"]


def _get_xpbd_mod_name(cfg):
    slime_ob = _get_slime_obj(cfg)
    xpbd_ng = _get_xpbd_ng(cfg)
    if slime_ob is not None and xpbd_ng is not None:
        for m in slime_ob.modifiers:
            if m.type == 'NODES' and m.node_group == xpbd_ng:
                return m.name
    return group_names(cfg.gid)["xpbd_mod"]


def _get_or_create_owned_col(base_name, group_uid, role, parent=None, existing_col=None):
    col = existing_col if (existing_col is not None and ownership.is_datablock_valid(existing_col, bpy.data.collections)) else None
    if col is None:
        cand = bpy.data.collections.get(base_name)
        if cand is not None and ownership.is_owned_by(cand, group_uid, role=role):
            col = cand
    if col is None:
        final_name = ownership.pick_unique_name(bpy.data.collections, base_name, group_uid)
        col = bpy.data.collections.new(final_name)
        ownership.tag_owned(col, group_uid, role)
        (parent or bpy.context.scene.collection).children.link(col)
    else:
        ownership.tag_owned(col, group_uid, role)
        p = parent or bpy.context.scene.collection
        if col.name not in p.children:
            p.children.link(col)
    col.hide_viewport = False
    col.hide_render = False
    return col


def _set_collection_tree_hide(col, hide, group_uid=""):
    """Toggle viewport visibility ONLY on owned collections in `col` tree."""
    if col is None:
        return
    col.hide_viewport = bool(hide)
    for ch in col.children:
        if not group_uid or ownership.is_owned_by(ch, group_uid):
            ch.hide_viewport = bool(hide)


def _is_internal_slime_name(name):
    return name.startswith("Slime2D_") or name.startswith("Slime_") or name.startswith("SlimePad_") or name.startswith("Slime3D_")


def _poll_mesh(self, obj):
    return (obj.type == 'MESH' and len(obj.users_collection) > 0
            and not ownership.is_owned(obj) and not _is_internal_slime_name(obj.name))


def _sync_baffle_to_solver(cfg):
    """Rebuild hidden 2D baffle edge mesh for group `cfg` and bind it to its XPBD modifier."""
    gn = group_names(cfg.gid)
    sim_col = _get_sim_col(cfg)
    guide_col = _get_guide_col(cfg)
    baffle_ob, n_edges = guide_ops.rebuild_baffle_collision_mesh(
        sim_col, guide_col, baffle_mesh_name=gn["baffle_mesh"],
        group_uid=cfg.group_uid, existing_ob=_get_baffle_obj(cfg),
    )
    cfg.baffle_obj_ref = baffle_ob
    slime_ob = _get_slime_obj(cfg)
    if slime_ob:
        xpbd_mod_name = _get_xpbd_mod_name(cfg)
        solver_gn.set_gn_modifier_input(slime_ob, xpbd_mod_name, "Baffle Object", baffle_ob)
        ng = _get_xpbd_ng(cfg)
        if ng:
            for s in ng.interface.items_tree:
                if getattr(s, "in_out", None) == 'INPUT' and s.name == "Baffle Object":
                    s.default_value = baffle_ob
        slime_ob.update_tag()
    return baffle_ob, n_edges

def _pads_ready(operator, cfg, *, check_mapping=False):
    try:
        pad_ops.prepare_pads(cfg, group_names(cfg.gid), migrate=True)
        if check_mapping and surface_map.get_cached_mapper(
                cfg.target_obj, cfg.active_uv_name, force_rebuild=True,
                island_attr_name=_get_island_attr(cfg), group_uid=cfg.group_uid) is None:
            raise ValueError("当前 UV 岛映射无效，请先更新围墙。")
    except (ValueError, RuntimeError) as exc:
        operator.report({'WARNING'}, str(exc))
        return False
    return True

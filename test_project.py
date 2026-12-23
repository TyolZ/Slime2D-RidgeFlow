# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run via verify_zip.py with a new offline profile, then restart that profile."""
import os
from pathlib import Path
import sys

import bpy

if not __debug__:
    raise SystemExit("Run the regression tests with assertions enabled")

root = Path(__file__).resolve().parent
home = Path(os.environ["RF_TEST_HOME"]).resolve()
assert home.parent == root / "logs" and home.name.startswith("rf_")
assert bpy.app.background and not bpy.app.online_access and not bpy.data.filepath
prefs = bpy.context.preferences
prefs.use_preferences_save = False
repo_index, repo = next((i, r) for i, r in enumerate(prefs.extensions.repos) if r.module == "user_default")
assert home in Path(bpy.utils.user_resource('CONFIG')).resolve().parents
assert home in Path(repo.directory).resolve().parents
package_dir = Path(repo.directory) / "slime2d_skin"
module = "bl_ext.user_default.slime2d_skin"


def check_removed():
    assert module not in prefs.addons and not package_dir.exists()
    assert not hasattr(bpy.types.Scene, "slime2d_groups")
    assert not hasattr(bpy.types.Scene, "slime2d_active_idx")
    assert not hasattr(bpy.types.Object, "slime2d_guide")
    assert not any(name.startswith("SLIME2D_") for name in dir(bpy.types))
    for name in dir(bpy.app.handlers):
        callbacks = getattr(bpy.app.handlers, name)
        if isinstance(callbacks, list):
            for callback in callbacks:
                assert not getattr(callback, "__module__", "").startswith(module), name
    keys = bpy.context.window_manager.keyconfigs.addon
    if keys:
        assert not any(k.idname.startswith("slime2d.") for km in keys.keymaps for k in km.keymap_items)


def test_project(rf):
    op = bpy.ops.slime2d
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=2, calc_uvs=True)
    obj = bpy.context.object
    obj.name = "Target"
    sibling = obj.copy()
    sibling.name = "Sibling"
    scene.collection.objects.link(sibling)
    mat = bpy.data.materials.new("Artist")
    obj.data.materials.append(mat)
    mat.node_tree.nodes.new('ShaderNodeValue').label = "Artist value"
    nodes = sorted((n.name, n.label) for n in mat.node_tree.nodes)
    assert op.add_group() == {'FINISHED'}
    cfg = rf.get_active_group(scene)
    cfg.auto_res = False
    cfg.manual_res = 256
    cfg.gabor_mode = 'MANUAL'
    cfg.gabor_iters = 8
    uid, name = cfg.group_uid, cfg.island_attr_name
    obj.data.attributes.new(name, 'INT', 'POINT').data[0].value = 71
    assert op.create_simulator() == {'FINISHED'}
    assert obj.data != sibling.data and name != cfg.island_attr_name
    assert cfg.l4_img_ref.packed_file
    copy = cfg.slime_obj_ref.copy()
    copy.data = copy.data.copy()
    copy.name = "Artist copy"
    cfg.sim_col_ref.objects.link(copy)
    scene.view_settings.exposure = 1.25
    output = home / "keep.png"
    output.write_bytes(b"keep")
    try:
        assert op.export_l4(filepath=str(output.with_suffix(".jpg")), export_format='PNG_16') == {'CANCELLED'}
    except RuntimeError as exc:
        assert "file already exists" in str(exc), exc
    assert output.read_bytes() == b"keep"
    assert op.export_l4(filepath=str(home / "test.exr"), export_format='EXR_32') == {'FINISHED'}
    assert (home / "test.exr").stat().st_size > 0 and scene.view_settings.exposure == 1.25

    path = str(home / "roundtrip.blend")
    assert bpy.ops.wm.save_as_mainfile(filepath=path) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False) == {'FINISHED'}
    # Reacquire all RNA pointers after reading a different Main.
    scene = bpy.context.scene
    cfg = rf.get_active_group(scene)
    assert cfg.group_uid == uid and cfg.l4_img_ref.packed_file
    assert tuple(cfg.l4_img_ref.size) == (256, 256)
    assert op.remove_group(restore_material=True) == {'FINISHED'}
    assert len(scene.slime2d_groups) == 0 and len(scene.objects["Artist copy"].data.vertices) > 0
    for key in ("Target", "Sibling"):
        assert scene.objects[key].data.attributes[name].data[0].value == 71
    tree = scene.objects["Sibling"].data.materials[0].node_tree
    assert sorted((n.name, n.label) for n in tree.nodes) == nodes
    print("Verified shared mesh, material, attribute, export, save, reopen and removal")


check_removed()
if os.environ["RF_TEST_CASE"] == "restart":
    assert module not in sys.modules
    assert (home / "roundtrip.blend").is_file()
    assert Path(bpy.utils.user_resource('CONFIG'), "userpref.blend").is_file()
    print("Verified clean restart with saved preferences")
else:
    archive = Path(sys.argv[sys.argv.index("--") + 1]).resolve(strict=True)
    status = bpy.ops.extensions.package_install_files(
        filepath=str(archive), repo=repo.module, enable_on_install=True)
    assert status == {'FINISHED'} and module in prefs.addons and package_dir.is_dir()
    package = sys.modules[module]
    assert Path(package.__file__).resolve().parent == package_dir.resolve()
    test_project(package)
    timers = (package._slime2d_live_sync_timer, package.l4_jobs.poll)
    assert bpy.app.timers.is_registered(timers[0])
    status = bpy.ops.extensions.package_uninstall(repo_index=repo_index, pkg_id="slime2d_skin")
    assert status == {'FINISHED'}, status
    check_removed()
    assert not any(bpy.app.timers.is_registered(t) for t in timers)
    assert bpy.ops.wm.save_userpref() == {'FINISHED'}
    print("Verified actual uninstall, callbacks, timers, classes and key bindings")
print("RIDGEFLOW_TEST_OK", flush=True)

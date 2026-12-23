# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
"""Called by verify_zip.py only. Test the installed extension, not a source checkout."""
import os
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace
import zipfile

import bpy

if not __debug__:
    raise SystemExit("Run the regression tests with assertions enabled")

root = Path(__file__).resolve().parent
home = Path(os.environ["RF_TEST_HOME"]).resolve()
archives = [Path(arg) for arg in sys.argv[sys.argv.index("--") + 1:]]
archive = archives[0]
prefs = bpy.context.preferences
module = "bl_ext.user_default.slime2d_skin"
expected_url = "https://github.com/TyolZ/Slime2D-RidgeFlow"
expected_credits = (
    ("OpenAI", "GPT-6.3 Astra"),
    ("Google", "Gemini Neon"),
    ("DeepSeek", "DeepSeek V4.1 Flash"),
)


def install():
    assert home.parent == root / "logs" and home.name.startswith("rf_")
    assert not bpy.data.filepath and not bpy.app.online_access
    repo = next(r for r in prefs.extensions.repos if r.module == "user_default")
    assert home in Path(bpy.utils.user_resource('CONFIG')).resolve().parents
    assert home in Path(repo.directory).resolve().parents
    assert not (Path(repo.directory) / "slime2d_skin").exists()
    prefs.use_preferences_save = False
    if len(archives) > 1:
        status = bpy.ops.extensions.package_install_files(
            filepath=str(archives[1]), repo=repo.module, enable_on_install=True)
        assert status == {'FINISHED'} and module in prefs.addons, status
        print("Updating from", sys.modules[module].about.VERSION, flush=True)
    status = bpy.ops.extensions.package_install_files(
        filepath=str(archive), repo=repo.module, enable_on_install=True)
    assert status == {'FINISHED'}, status
    package = sys.modules[module]
    about = package.about
    assert home in about.ROOT.parents
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            content = z.read(name)
            assert (Path(repo.directory) / name).read_bytes() == content, name
            assert not any(v in content for v in (
                b"preferences.addon_show", b"AddonPreferences", b"bilibili.com",
                b"x.com/", b"twitter.com/")), name
    print("Verified installed files", about.ROOT, flush=True)
    assert prefs.addons[module].preferences is None
    assert bpy.types.SLIME2D_PT_about is about.SLIME2D_PT_about
    assert about.SLIME2D_PT_about.bl_label == "License and Credits"
    assert about.SLIME2D_PT_about.bl_category == package.SLIME2D_PT_main.bl_category == "Slime2D"
    assert about.SLIME2D_PT_about.bl_order > getattr(package.SLIME2D_PT_main, "bl_order", 0)
    assert 'DEFAULT_CLOSED' in about.SLIME2D_PT_about.bl_options
    assert about.AI_CREDITS == expected_credits
    assert about.AUTHOR == "TyolZ" and about.COPYRIGHT == "2026 TyolZ"
    assert about.LICENSE_ID == "GPL-3.0-or-later"
    assert about.GITHUB_URL == expected_url
    assert archive.name == f"Slime2D_RidgeFlow_v{about.VERSION}-EN-ZH.zip"
    for doc in ("README.md", "PROJECT.txt"):
        text = (about.ROOT / doc).read_text("utf8")
        assert "待建" not in text
        for value in (about.VERSION, about.COPYRIGHT, about.LICENSE_ID, expected_url,
                      about.SLIME2D_PT_about.bl_label, *(model for _, model in expected_credits)):
            assert value in text, (doc, value)
    assert (about.ROOT / "LICENSE.txt").read_bytes() == (root / "LICENSE").read_bytes()
    return about


class ButtonCapture:
    """Collect native operator arguments without opening a browser or a local file."""

    def __init__(self):
        self.buttons = []
        self.labels = []

    def group(self, **kwargs):
        return self

    box = column = row = split = separator = group

    def label(self, *, text, **kwargs):
        self.labels.append(text)

    def operator(self, action, **kwargs):
        props = SimpleNamespace(action=action, label=kwargs["text"])
        self.buttons.append(props)
        return props


def background_test():
    about = install()
    prefs.view.language = 'zh_HANS'
    prefs.view.use_translate_interface = True
    for width in (195, 210, 225, 274, 275, 300, 480):
        layout = ButtonCapture()
        region = SimpleNamespace(width=width * (prefs.system.ui_scale or 1.0))
        context = SimpleNamespace(region=region, preferences=prefs)
        panel = SimpleNamespace(layout=layout)
        about.SLIME2D_PT_about.draw_header(panel, context)
        assert panel.bl_label == ("开源许可与作者信息" if width < 215 else "关于开源许可与作者信息")
        about.SLIME2D_PT_about.draw(panel, context)
        project, github = layout.buttons
        assert project.action == "wm.path_open" and project.label == "项目说明"
        assert Path(project.filepath) == about.ROOT / "PROJECT.txt"
        assert github.action == "wm.url_open" and github.url == expected_url
        assert "GitHub" in github.label
        assert ("TyolZ/Slime2D-RidgeFlow" in github.label) == (width >= 275)
        labels = layout.labels
        assert not any("GPL 全文" in label or "LICENSE.txt" in label for label in labels)
        start = labels.index("AI 协作开发")
        assert any("TyolZ" in s for s in labels[:start])
        assert labels[start+1:start+7] == [s for pair in expected_credits for s in pair]
        for text in (about.NAME, about.VERSION, about.COPYRIGHT, about.LICENSE_ID, "不附带担保", "再分发"):
            assert any(text in s for s in labels), text
        print("Sidebar credits, project notes and GitHub only, verified at width", width)
    for idx in range(2):
        assert bpy.ops.preferences.addon_disable(module=module) == {'FINISHED'}
        assert module not in prefs.addons and not hasattr(bpy.types, "SLIME2D_PT_about")
        assert bpy.ops.preferences.addon_enable(module=module) == {'FINISHED'}
        assert prefs.addons[module].preferences is None
        assert bpy.types.SLIME2D_PT_about is about.SLIME2D_PT_about
        print("Disable and re-enable", idx + 1)
    print("RIDGEFLOW_TEST_OK")


def screenshot(win, about, variant):
    language = "ZH" if prefs.view.language == "zh_HANS" else "EN"
    folder = root / "screenshots"
    folder.mkdir(exist_ok=True)
    path = folder / f"RidgeFlow_{variant}_v{about.VERSION.replace('.', '')}_{language}.png"
    with bpy.context.temp_override(window=win):
        assert bpy.ops.screen.screenshot(filepath=str(path)) == {'FINISHED'}
    print("Screenshot", path, flush=True)


def ui_steps():
    import addon_utils
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    with bpy.context.temp_override(window=win, area=area):
        bpy.ops.screen.screen_full_area(use_hide_panels=True)
    yield 0.4
    area = max(win.screen.areas, key=lambda a: a.width * a.height)
    if os.environ["RF_TEST_CASE"] == "sidebar":
        drawn = []

        def record_draw(self, context):
            drawn.append(context.region.width)

        with bpy.context.temp_override(window=win, area=area):
            about = install()
            about.SLIME2D_PT_about.append(record_draw)
            area.spaces.active.show_region_ui = True
            area.tag_redraw()
        yield 0.7
        ui = next(r for r in area.regions if r.type == 'UI')
        with bpy.context.temp_override(window=win, area=area, region=ui):
            ui.active_panel_category = "Slime2D"
            area.tag_redraw()
        yield 0.8
        assert ui.active_panel_category == "Slime2D"
        print("Sidebar", ui.x, ui.y, ui.width, ui.height, "scale", prefs.system.ui_scale)
        assert not drawn, "About should start collapsed"
        screenshot(win, about, "Collapsed")
        # Only simulate events in this factory Blender window, with its empty group list.
        scale = prefs.system.ui_scale
        x = ui.x + round(21 * scale)
        y = ui.y + ui.height - round(231 * scale)
        for event, value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
            win.event_simulate(type=event, value=value, x=x, y=y)
        yield 0.65
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=80, y=80)
        yield 0.3
        assert drawn, "Failed to expand the about panel"
        screenshot(win, about, "Sidebar")
        for width, variant in ((275, "Columns"), (225, "Compact"), (195, "Narrow")):
            edge = ui.x
            y = ui.y + ui.height // 2
            target = edge + ui.width - round(width * scale)
            for event, value, pos in (
                ('MOUSEMOVE', 'NOTHING', edge), ('LEFTMOUSE', 'PRESS', edge),
                ('MOUSEMOVE', 'NOTHING', target), ('LEFTMOUSE', 'RELEASE', target),
                ('MOUSEMOVE', 'NOTHING', 80)
            ):
                win.event_simulate(type=event, value=value, x=pos, y=y)
                yield 0.12
            yield 0.45
            print("Sidebar width", ui.width / scale, flush=True)
            assert abs(ui.width / scale - width) < 2
            screenshot(win, about, variant)
        about.SLIME2D_PT_about.remove(record_draw)
        # Exercise a populated sidebar and change languages while the same
        # synthetic project remains open. Use only this isolated test window.
        with bpy.context.temp_override(window=win, area=area, region=next(r for r in area.regions if r.type == 'WINDOW')):
            bpy.ops.mesh.primitive_plane_add(size=2, calc_uvs=True)
            assert bpy.ops.slime2d.add_group() == {'FINISHED'}
            group = bpy.context.scene.slime2d_groups[0]
            group.auto_res = False
            group.manual_res = 256
            group.gabor_mode = "MANUAL"
            group.gabor_iters = 8
            assert bpy.ops.slime2d.create_simulator() == {'FINISHED'}
            group.l4_flow = "ELASTIC"
            assert group.l4_img_ref
            area.tag_redraw()
        yield 0.6
        screenshot(win, about, "TargetNarrow")
        edge = ui.x
        y = ui.y + ui.height // 2
        target = edge + ui.width - round(320 * scale)
        for event, value, pos in (
            ('MOUSEMOVE', 'NOTHING', edge), ('LEFTMOUSE', 'PRESS', edge),
            ('MOUSEMOVE', 'NOTHING', target), ('LEFTMOUSE', 'RELEASE', target),
            ('MOUSEMOVE', 'NOTHING', 80)
        ):
            win.event_simulate(type=event, value=value, x=pos, y=y)
            yield 0.12
        yield 0.4
        assert abs(ui.width / scale - 320) < 2
        x = ui.x + round(20 * scale)
        for step in range(6):
            screenshot(win, about, "Panel" + str(step))
            if step == 5:
                break
            win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
            yield 0.1
            for _ in range(10):
                win.event_simulate(type='WHEELDOWNMOUSE', value='PRESS', x=x, y=y)
            yield 0.45
        old = prefs.view.language
        prefs.view.language = "en_US" if old == "zh_HANS" else "zh_HANS"
        area.tag_redraw()
        yield 0.6
        screenshot(win, about, "LiveSwitch")
        assert group.l4_img_ref and group.l4_flow == "ELASTIC"
        return
    area.type = 'PREFERENCES'
    yield 0.4
    with bpy.context.temp_override(window=win, area=area):
        about = install()
        addon_utils.modules(refresh=True)
        assert bpy.ops.preferences.addon_show(module=module) == {'FINISHED'}
        assert prefs.active_section == 'ADDONS'
        info = addon_utils.module_bl_info(addon_utils.addons_fake_modules[module])
        assert info["show_expanded"]
    area.tag_redraw()
    yield 1.2
    screenshot(win, about, "Preferences")
    # Blender reads an extension's Website field from its installed manifest.
    from bl_pkg import repo_cache_store_ensure
    manifests = repo_cache_store_ensure().pkg_manifest_from_local_ensure(error_fn=print)
    package, = [items["slime2d_skin"] for items in manifests if items and "slime2d_skin" in items]
    assert package.website == expected_url
    print("Native website", package.website)


if bpy.app.background:
    background_test()
else:
    prefs.view.show_splash = False
    prefs.view.use_save_prompt = False
    prefs.view.language = os.environ.get('RF_UI_LANGUAGE', 'zh_HANS')
    prefs.view.use_translate_interface = True
    steps = ui_steps()

    def advance():
        try:
            return next(steps)
        except StopIteration:
            print("RIDGEFLOW_TEST_OK", flush=True)
        except Exception:
            traceback.print_exc()
        bpy.ops.wm.quit_blender()
        return None

    bpy.app.timers.register(advance, first_interval=1.0)

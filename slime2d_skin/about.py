# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
# See PROJECT.txt for credits and LICENSE.txt for the full license.
"""Author, AI credits and license information at the end of the Slime2D sidebar."""
from pathlib import Path
import tomllib

import bpy

ROOT = Path(__file__).resolve().parent
with (ROOT / "blender_manifest.toml").open("rb") as manifest_file:
    _manifest = tomllib.load(manifest_file)

NAME = _manifest["name"]
VERSION = _manifest["version"]
AUTHOR = _manifest["maintainer"]
COPYRIGHT = _manifest["copyright"][0]
LICENSE_ID = _manifest["license"][0].removeprefix("SPDX:")
GITHUB_URL = _manifest["website"]
PANEL_TITLE = "关于开源许可与作者信息"
AI_CREDITS = (
    ("OpenAI", "GPT-6.3 Astra"),
    ("Google", "Gemini Neon"),
    ("DeepSeek", "DeepSeek V4.1 Flash"),
)


def _sidebar_width(context):
    return context.region.width / (context.preferences.system.ui_scale or 1.0)


class SLIME2D_PT_about(bpy.types.Panel):
    bl_label = PANEL_TITLE
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Slime2D"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 100

    def draw_header(self, context):
        self.bl_label = "开源许可与作者信息" if _sidebar_width(context) < 215 else PANEL_TITLE

    def draw(self, context):
        layout = self.layout
        width = _sidebar_width(context)
        compact = width < 275
        narrow = width < 210
        title = layout.column(align=True)
        if narrow:
            title.label(text=NAME, translate=False)
            title.label(text=f"v{VERSION}", translate=False)
        else:
            title.label(text=f"{NAME}    v{VERSION}", translate=False)
        title.label(text=f"项目作者    {AUTHOR}", icon='USER', translate=False)

        credits = layout.box()
        credits.label(text="AI 协作开发", icon='FILE_SCRIPT', translate=False)
        models = credits.column(align=True)
        for company, model in AI_CREDITS:
            pair = models.column(align=True) if compact else models.split(factor=0.34)
            provider = pair.row()
            provider.active = False
            provider.label(text=company, translate=False)
            pair.label(text=model, translate=False)

        legal = layout.column(align=True)
        legal.label(text=LICENSE_ID, icon='TEXT', translate=False)
        if narrow:
            legal.label(text=f"© {COPYRIGHT}", translate=False)
            legal.label(text="不附带担保", translate=False)
        else:
            legal.label(text=f"© {COPYRIGHT} · 不附带担保", translate=False)
        legal.label(text="可按 GPL 修改和再分发。", translate=False)
        layout.operator("wm.path_open", text="项目说明", icon='FILE_TEXT').filepath = str(ROOT / "PROJECT.txt")
        repo = GITHUB_URL.removeprefix("https://github.com/")
        label = "GitHub 项目主页" if compact else f"GitHub · {repo}"
        layout.operator("wm.url_open", text=label, icon='URL', translate=False).url = GITHUB_URL

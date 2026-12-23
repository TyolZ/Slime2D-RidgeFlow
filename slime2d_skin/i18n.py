# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
"""Translate only at the UI boundary. Data names and saved status values never change."""
import re

import bpy

from .messages import INTERFACE, REPORTS, STATUS, TOOLTIPS

CTX = "Slime2D RidgeFlow"


def register():
    # RNA descriptions use the default context. Keep short names private to RidgeFlow.
    catalog = {(CTX, key): value for group in (INTERFACE, TOOLTIPS, REPORTS)
               for key, value in group.items()}
    catalog.update({(bpy.app.translations.contexts.default, key): value
                    for key, value in TOOLTIPS.items()})
    bpy.app.translations.register(__name__, {"zh_HANS": catalog})


def unregister():
    bpy.app.translations.unregister(__name__)


def iface(message, *values):
    """Use the current Interface preference even after a live language switch."""
    template = bpy.app.translations.pgettext_iface(message, CTX)
    return template.format(*values) if values else template


def rpt(message, *values):
    """Reports have a separate translation preference in Blender."""
    template = bpy.app.translations.pgettext_rpt(message, CTX)
    return template.format(*values) if values else template


# Pre-1.6 files contain already formatted status messages. Current callbacks still
# share these values with the simulation and diagnostic checks. Match complete
# phrases at the current position, never search-and-replace words inside names.
# Numeric fields here are already formatted, including their original precision.
_FIELD = re.compile(r"\{(?::\.\df)?\}")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_PHRASES = {}
for _source in sorted(STATUS, key=len, reverse=True):
    _parts = _FIELD.split(_source)
    _PHRASES.setdefault(_source[0], []).append((_parts, _FIELD.sub("{}", STATUS[_source])))


def _read_fields(text, start, parts):
    """Scan fixed delimiters without interpolating arbitrary .blend contents as code."""
    at = start + len(parts[0])
    fields = []
    for delimiter in parts[1:]:
        if delimiter:
            end = text.find(delimiter, at)
            if end == -1:
                return None
        else:
            # Hairpin notes end in a decimal followed by another line. A final
            # warning, on the other hand, can consume the rest of a job message.
            match = _NUMBER.match(text, at)
            end = match.end() if match else len(text)
        fields.append(text[at:end])
        at = end + len(delimiter)
    return fields, at


def _english(text, *, nested=False):
    if not text:
        return text
    if text in STATUS and "{" not in text:
        return STATUS[text]
    pieces = []
    pos = 0
    while pos < len(text):
        for parts, template in _PHRASES.get(text[pos], ()):
            if not text.startswith(parts[0], pos):
                continue
            result = _read_fields(text, pos, parts)
            if result is None:
                continue
            fields, pos = result
            # Only these slots contain another diagnostic. Names are opaque,
            # including names with braces, apostrophes, or Chinese words.
            if fields:
                if parts[0].startswith(("导出失败", "自动打包失败", "L4 贴图已在内存")):
                    fields[0] = STATUS.get(fields[0], fields[0])
                elif parts[0] == "[" and "后台已完成" in parts[1] and not nested:
                    fields[-1] = _english(fields[-1], nested=True)
                elif parts[0] == "材质 '" and parts[1] == "' ":
                    fields[1] = STATUS.get(fields[1], fields[1])
                elif "当前已有" in parts[-2] and fields[-1] == "无":
                    fields[-1] = "None"
            pieces.append(template.format(*fields))
            break
        else:
            if text[pos].isspace():
                pieces.append(text[pos])
                pos += 1
                continue
            # Future versions and external exceptions may have other messages.
            # A partial match must never suppress or rewrite an unknown warning.
            return text
    return "".join(pieces)


def status(value):
    """Localize an existing diagnostic for a panel or a dialog, without saving it."""
    text = str(value)
    if bpy.app.translations.locale == "zh_HANS" and bpy.context.preferences.view.use_translate_interface:
        return text
    return _english(text)


def report_detail(value):
    """Localize a stored error or exception before formatting an operator report."""
    text = str(value)
    if bpy.app.translations.locale == "zh_HANS" and bpy.context.preferences.view.use_translate_reports:
        return text
    return _english(text)


# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build and verify the offline extension with a fixed file list."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "slime2d_skin"
FILES = ["blender_manifest.toml", "LICENSE.txt", "PROJECT.txt", "README.md"]
FILES += [module + ".py" for module in (
    "__init__ about bindings contact diagnostics editing elastic export_ops group_ops "
    "guide_ops hairpin i18n l4_jobs l4_kernel l4_synth l4_worker live_sync messages ownership pad_ops "
    "preview settings solver_gn surface_map texture_ops ui uv_wall"
).split()]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def source_contents():
    actual = {p.name for p in PACKAGE.iterdir() if p.name != "__pycache__" or not p.is_dir()}
    require(actual == set(FILES), f"Unexpected or missing entries: {sorted(actual ^ set(FILES))}")
    meta = tomllib.loads((PACKAGE / "blender_manifest.toml").read_text("utf8"))
    require(meta["id"] == PACKAGE.name and meta["blender_version_min"] == "5.2.0", "Wrong ID or minimum version")
    require(meta["license"] == ["SPDX:GPL-3.0-or-later"], "Wrong license")
    permissions = meta.get("permissions", {})
    require(set(permissions) == {"files", "clipboard"} and all(v.strip() for v in permissions.values()),
            "Missing or unexpected permissions")
    require((PACKAGE / "LICENSE.txt").read_bytes() == (ROOT / "LICENSE").read_bytes(), "License mismatch")
    dest = ROOT / f"Slime2D_RidgeFlow_v{meta['version']}-EN-ZH.zip"
    for name in ("PROJECT.txt", "README.md"):
        text = (PACKAGE / name).read_text("utf8")
        require(meta["website"] in text and f"v{meta['version']}" in text, f"Stale {name}")
        if name == "README.md":
            require(dest.name in text, "Wrong ZIP name in README")
    contents = {}
    for name in sorted(FILES):
        path = PACKAGE / name
        require(path.is_file() and not path.is_symlink(), f"Expected a regular file: {name}")
        data = path.read_bytes()
        if name.endswith(".py"):
            compile(data, name, "exec")
            require(b"# SPDX-License-Identifier: GPL-3.0-or-later" in data[:220], f"License header: {name}")
            require(f"# SPDX-FileCopyrightText: {meta['copyright'][0]}".encode() in data[:220],
                    f"Copyright header: {name}")
        contents[f"{PACKAGE.name}/{name}"] = data
    return dest, contents


def checksum_line(path):
    return f"{sha256(path.read_bytes()).hexdigest()}  {path.name}"


def verify_archive(path, contents):
    with ZipFile(path) as archive:
        require(archive.namelist() == list(contents), "Missing, duplicate, reordered or unexpected ZIP entries")
        require(archive.testzip() is None, "ZIP integrity check failed")
        for name, data in contents.items():
            require(archive.read(name) == data, f"Source mismatch: {name}")
    lines = path.with_name("SHA256SUMS.txt").read_text("ascii").splitlines()
    require(lines == [checksum_line(path)], "SHA256SUMS.txt does not match ZIP")


def verified_release():
    path, contents = source_contents()
    verify_archive(path, contents)
    return path


def build():
    dest, contents = source_contents()
    with TemporaryDirectory(prefix="rf_build_", dir=ROOT) as folder:
        package = Path(folder) / dest.name
        with ZipFile(package, "w") as archive:
            for name, data in contents.items():
                item = ZipInfo(name, (2026, 12, 23, 0, 0, 0))
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                archive.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=9)
        sums = package.with_name("SHA256SUMS.txt")
        sums.write_text(checksum_line(package) + "\n", encoding="ascii", newline="\n")
        verify_archive(package, contents)
        package.replace(dest)
        sums.replace(ROOT / sums.name)
    print(dest.name, len(contents), "files", dest.stat().st_size, "bytes", checksum_line(dest).split()[0])
    return dest


if __name__ == "__main__":
    build()

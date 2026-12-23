# Slime2D RidgeFlow · Build and test

[English](#english) · [简体中文](#简体中文)

## English

[Project home](../README.md) · [User guide](../slime2d_skin/README.md#english-guide) · [Changelog](../CHANGELOG.md#english)

To install, use the ZIP from [Releases](https://github.com/TyolZ/Slime2D-RidgeFlow/releases). The commands below build and verify the extension from source.

### Build

Use Python 3.11 or later from the repository root. The builder uses only the standard library. The builder performs explicit checks even under Python optimization.

```sh
python -B build_zip.py
```

The builder reads [blender_manifest.toml](../slime2d_skin/blender_manifest.toml) and checks the module list, credits, license and documentation. It writes `Slime2D_RidgeFlow_v1.6.0-EN-ZH.zip` and `SHA256SUMS.txt` next to the script. The ZIP includes 27 Python modules, the manifest, the bilingual user guide, project notes and the license under `slime2d_skin/`. Artwork, tests, scripts and logs stay outside the ZIP.

Check a downloaded ZIP against the checksum supplied with that release. Compression libraries can produce different ZIP bytes from the same files. Compare extracted files when checking a build from a different environment.

### Verify

Replace the example path below with the full path to the Blender executable. Blender 5.2.5 LTS is the reference build. Test only trusted ZIPs since installation runs add-on code.

```sh
python -B verify_zip.py "/path/to/blender"
```

Run the verifier with assertions enabled. It refuses optimized mode. To check a downloaded release, put its ZIP and matching `SHA256SUMS.txt` in the corresponding source checkout and run verification before building. A build will replace those files.

1. Before launching Blender, the script checks the source file list, ZIP entries and contents, then the filename and SHA-256 in the checksum file. The default run validates the manifest, installs the ZIP offline, compares installed files and checks the sidebar, links and two disable/enable cycles.
2. The [project regression](../test_project.py) creates a small scene with a shared mesh, material and conflicting attribute. It checks export protection, saving, reopening, group removal and preservation of a user copy. It then uninstalls the extension, checks properties, callbacks and timers and restarts Blender with the same temporary profile. Test projects and preferences are temporary. Logs remain in `logs/`.
3. Use `--upgrade-from` with a trusted previous ZIP to test upgrades. Check previous releases separately before installing them. Run `--ui` separately on a graphical desktop for UI captures. Screenshots may contain local paths.

For English or Simplified Chinese screenshots, set the environment variable `RF_UI_LANGUAGE` to `en_US` or `zh_HANS` before running `--ui`.

For a visual check of ridge detail, run the [hairpin test](../slime2d_skin/README.md#hairpin-test) and inspect the exported map.

## 简体中文

[项目首页](../README.zh-CN.md) · [使用指南](../slime2d_skin/README.md#中文指南) · [版本记录](../CHANGELOG.md#简体中文)

安装插件只需 [Releases](https://github.com/TyolZ/Slime2D-RidgeFlow/releases) 中的安装包。以下操作用于从源码构建，或核对安装包内容。

### 构建

使用 Python 3.11 或更高版本。在仓库根目录运行以下命令，使用 Python 标准库即可。构建器使用显式检查，Python 优化模式下仍会执行校验。

```sh
python -B build_zip.py
```

构建器读取 [blender_manifest.toml](../slime2d_skin/blender_manifest.toml)，检查模块、署名、许可和文档，按固定文件清单生成 `Slime2D_RidgeFlow_v1.6.0-EN-ZH.zip` 和 `SHA256SUMS.txt`。安装包包含 `slime2d_skin/` 下的 27 个 Python 模块、扩展清单、使用指南、项目说明和许可。首页图片、测试、脚本及日志都在安装包之外。

校验下载文件时，请使用同一发行版附带的 `SHA256SUMS.txt`。自行构建时，不同版本的压缩库可能产生不同的 ZIP 校验值。跨环境复核可以逐个比较解压后的文件。

### 验证

将示例路径替换为本机 Blender 可执行文件的完整路径。建议使用 Blender 5.2.5 LTS。仅测试可信的安装包，安装时会执行插件代码。

```sh
python -B verify_zip.py "/path/to/blender"
```

1. 请在普通模式运行验证脚本。它会拒绝关闭断言的环境，包括 `python -O`。验证下载的安装包时，把相同版本的 ZIP 和 `SHA256SUMS.txt` 放在对应源码的根目录，直接运行验证，避免先构建覆盖下载件。
2. 启动 Blender 前，脚本先核对源码清单、ZIP 条目和文件内容，再检查校验文件中的文件名与 SHA-256。默认流程随后验证清单、离线安装、安装后文件、侧栏和链接，并做两轮停用与启用。
3. [工程回归](../test_project.py)创建带共享网格、材质和同名属性的平面，检查导出防覆盖、保存重开、删除分组和用户副本。随后实际卸载扩展，检查属性、回调和计时器，用同一临时配置重启一次。测试工程和配置随临时目录清理，日志保存在 `logs/`。
4. 可选参数 `--upgrade-from` 后接可信旧版 ZIP 路径，验证覆盖安装。旧包需要自行核对来源和校验值。单独运行 `--ui` 检查图形界面，截图可能含本地路径。

运行 `--ui` 前，可将环境变量 `RF_UI_LANGUAGE` 设为 `en_US` 或 `zh_HANS`，分别截取英文或简体中文界面。

要检查脊线细节，可另做[回弯测试](../slime2d_skin/README.md#回弯测试)并查看导出的贴图。

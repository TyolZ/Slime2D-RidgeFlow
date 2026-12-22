# 版本记录 · Changelog

[English](README.md) · [简体中文](README.zh-CN.md) · [Releases](https://github.com/TyolZ/Slime2D-RidgeFlow/releases)

## 1.5.13

**首次公开版本**　清单最低要求为 Blender 5.2.0，本版在 Windows 的 Blender 5.2.5 LTS 上测试。扩展 ID 为 `slime2d_skin`。安装文件为 `Slime2D_RidgeFlow_v1.5.13.zip`。

- 在模型表面或 UV 平面布置软体圆片、椭圆和隔断板。每组分别管理目标、引导线和高度图。
- 在 3D 和 2D 之间同步流向线。支持只用引导线制作纹路，也可用圆片调整涡心。
- 通过实时几何节点预览观察圆片变化，按需使用自动或手动预览细分。
- 用 L4 的经典或弹性模式生成高度图。弹性模式支持调节回弯内外的竖纹量。
- 支持后台刷新、将结果打包进工程，以及导出 8/16 位灰度 PNG 或 32 位浮点 OpenEXR。
- 在 Slime2D 侧栏底部查看作者、AI 协作署名、开源许可摘要和 GitHub 入口。
- 创建模拟器时为求解和 UV 传递分配独立节点组。删除分组时会保留用户副本和外部引用。
- 引导线按组内配对同步，支持改名和完整复制场景。闭合线转片保留源笔迹。
- 导出高度图副本时读取当前像素，并在独立场景中设置输出格式和色彩管理。
- 锁定已建组的目标。重置前要求确认，多个场景共用的模拟器不能单独重置。更新 UV 墙保留材质槽和接线。删组默认保留成品，可选择还原可验证的原接线。
- 对圆片拓扑、控制点、标记配对和 UV 岛进行校验。默认隐藏渲染中的辅助圆片，渲染期间暂停交互同步。
- 重开工程后提供逐帧重算。首次生成达到 2048 像素时自动后台计算。休眠时可导出已有贴图，唤醒后才能刷新。后台计算期间请勿绘制、替换或重新打包当前组的 L4 贴图，否则计算结果可能覆盖改动。
- 脚本导出默认拒绝覆盖现有文件。仅在确认最终文件名及覆盖意图后传入 `allow_overwrite=True`。

**已知限制**　界面为中文。实时预览和最终 L4 的精度有差异。跨 UV 接缝可能断纹，多条线交汇处可能出现短分叉。复杂材质有时需要手动连接凹凸节点。详见[排查指南](slime2d_skin/README.md#常见问题)。

### English

**First public release** with a declared minimum of Blender 5.2.0. Tested on Windows with Blender 5.2.5 LTS. Extension ID `slime2d_skin`. Install `Slime2D_RidgeFlow_v1.5.13.zip`.

- Place soft discs, ellipses and barriers on a mesh or its UV layout. Each simulation group has its own target, guides and height map.
- Sync guides between 3D and 2D. Use guides alone or combine them with discs to position whorls.
- Preview disc motion with Geometry Nodes and choose automatic or manual preview subdivision.
- Generate L4 maps in Classic or Elastic mode. In Elastic mode, control the inner and outer ridges at a hairpin separately.
- Refresh in the background, pack the result into a project and export 8/16-bit grayscale PNG or 32-bit floating-point OpenEXR.
- Find credits, license information and GitHub at the bottom of the Slime2D sidebar.
- Each simulator builds its own solver and UV transfer node groups. Group removal preserves user copies and external references.
- Guides stay paired after renaming and full scene copies. Converting a closed guide to a disc keeps the original stroke.
- Height map export reads the current pixels and uses a separate scene for output and color settings.
- Each built group locks its target. Resets require confirmation. A simulator shared by multiple scenes cannot be reset in just one scene. Wall updates preserve material slots and wiring. Group removal keeps the finished material by default and can reverse verified connections.
- The add-on checks disc topology, control and marker pairs, and UV islands. Helper discs are hidden from renders by default. Interactive sync pauses during rendering.
- Replay is available after reopening a file. Initial maps at 2048 pixels and above run in the background. You can export an existing map while the group is asleep. Wake the group before refreshing. While a background job is running, avoid painting on, replacing, or repacking the current group’s L4 image. The result may overwrite your edits.
- Scripted exports refuse to overwrite existing files by default. Pass `allow_overwrite=True` only after confirming the final name and intent to overwrite.

**Known limits**　The UI is in Chinese. Live preview and final L4 detail can differ. UV seams may interrupt ridges and junctions can produce short branches. Complex materials may need manual Bump wiring. See [Troubleshooting](slime2d_skin/README.md#troubleshooting).

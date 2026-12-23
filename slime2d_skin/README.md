# Slime2D RidgeFlow v1.6.0 · EN / ZH

[English guide](#english-guide) · [简体中文](#中文指南) · [GitHub](https://github.com/TyolZ/Slime2D-RidgeFlow) · [Project notes](PROJECT.txt) · [GPL](LICENSE.txt)

## English guide

> [!WARNING]
> **Work in a separate copy.** Blender may crash while RidgeFlow is running. Save the original, then use **File → Save As** and check that you have the copy open before generating materials.

[Install](#install-and-upgrade) · [First map](#make-a-first-map) · [Export](#export-and-save) · [Hairpin test](#hairpin-test) · [Panel reference](#panel-reference) · [Troubleshooting](#troubleshooting)

RidgeFlow uses the mesh UVs to generate skin ridges. Discs position the whorls and guides steer the ridges. Use **Live GN** (Geometry Nodes) to preview the layout and **L4** to generate the final grayscale height map. Numbers ⓪ through ⑤ refer to sections of the Slime2D sidebar. Open **License and Credits** at the bottom of the sidebar for project notes and the repository.

For a character mesh, see [Tips and troubleshooting for hands and feet](https://github.com/TyolZ/Slime2D-RidgeFlow/blob/v1.6.0/docs/TIPS.en.md) for a seam diagram, whorl placement and shader connections.

### Install and upgrade

One ZIP supports English and Simplified Chinese. Use **Edit → Preferences → Interface → Translation** in Blender. Choose **Simplified Chinese** and enable **Interface** for Chinese controls. Other languages use the English text. **Tooltips** and **Reports** follow their own translation settings. Switching languages does not rename data. Existing group, object and node names can contain Chinese characters.

The manifest requires **Blender 5.2.0** or later. This release was tested on Windows with **Blender 5.2.5 LTS**. Other versions and platforms remain untested.

The extension uses local temporary files to compute and pack maps. Exports go to the location you select. It writes to the clipboard only when you confirm copying a status summary.

Use **`Slime2D_RidgeFlow_v1.6.0-EN-ZH.zip`** as supplied. Keep the file zipped. In Blender, open **Edit → Preferences → Add-ons**. Choose **Install from Disk** from the top-right menu. Select the ZIP and enable **Slime2D RidgeFlow**. In the 3D Viewport, press **N** and select **Slime2D**.

The extension ID is `slime2d_skin`. Installing a new build replaces the existing add-on.

### Make a first map

Complete steps 1 and 2 to [export your first map](#export-and-save). Steps 3–5 let you adjust the pattern.

1. **Select a mesh with UVs.** In an empty scene, press **Shift + A → Mesh → Plane** and keep the default UVs. To pick a specific island on a model, enter Edit Mode, deselect everything and select one face on that island. Start the next step while still in Edit Mode. To select by number in Object Mode, use **UV Island** in **① Target and UVs**. The largest island by UV area is **0**. If section ① is missing, click **+** in **⓪ Simulation Groups** to add an empty group.
2. **Create a simulation.** If you have no groups yet, click **Create First Simulator**. For an existing empty group, use **Create 2D Simulator** in ①. In a narrow sidebar these buttons read **New Simulator** and **Create Simulator**, respectively. Creating the simulation advances the timeline to frame 40. Once the first map is ready, switch to Material Preview. Three whorls should appear on the plane. Gold outlines the original UV island and cyan marks the outer collision wall.
3. **Place the whorls.** In ⑤, select **Live GN**. Play the timeline from the start. In Object Mode, select a disc's control empty and press **G** to move it or **R** to rotate it. To work on the mesh, enable **Live 3D ↔ 2D Sync** in ② and move a surface marker. Pause playback when ready.
4. **Steer the flow.** In ③, click **3D Flow**, draw on the surface and click **Finish 3D and Sync to 2D**. To draw on the UV plane instead, use **2D Flow** and finish with **Finish 2D and Sync to 3D**. Select a guide to adjust its influence (**Influence**) and width (**Influence Radius**).
5. **Generate the final map.** In ⑤, choose **L4 Map**. Click **Refresh L4 Height Map** or run a background refresh with **Refresh L4 in Background**. Refresh after changing guides, discs, density or turns. The previous map stays visible until the job finishes.

**Convert a closed guide to a disc.** In ③, select a closed 3D guide or 2D control curve in this group. Use at least three points and keep the contour inside the active UV island. For an object with several splines, select just one spline in Edit Mode. Click **To Disc** to add a disc. The original stroke stays in place and still guides the ridges.

### Protect your project and maps

- Creating a simulation locks its target. Select another mesh and create a separate group to switch models. Confirming a reset replaces the discs with three defaults and advances to frame 40. Updating the wall preserves material slots, face assignments and existing nodes.
- Removing a group keeps its material, bump connections, height map and mask by default. Creating another group may stack the effects. Use the restore option in the removal dialog to reverse verified wiring or preview slots. Shared or modified connections are preserved.
- Disc controls use registered IDs. Move existing vertices only. Undo topology edits or restore a backup if pairing fails. When a complete set of untagged legacy controls and markers can be migrated, the originals remain in a hidden **RidgeFlow Legacy** collection.
- Discs are hidden in renders by default. Enable **Render Discs** in ① to show them in a demo. Frozen groups always hide discs. Interactive sync pauses during rendering.
- After reopening a file, you can still use or export the saved map. If prompted, save your project, unfreeze the group and click **Replay from Frame 0** before refreshing. This evaluates the whole scene, including other animations and simulations, from frame 0 through the current frame.
- The initial map runs in the background at 2048 pixels and above. Wait for completion before exporting. If you cancel, lower the resolution and refresh. While a background job is running, avoid painting on, replacing, or repacking the current group’s L4 image. The result may overwrite your edits. A successful refresh updates the group's image reference. Check any manually connected copies separately.
- Section ⑤ shows ridge spacing. Below 3.5 pixels, turn and elastic constraints switch off. At simulation scale 3 and density 200–230, try a resolution cap of 3072 and allow for additional memory. With no discs on the full canvas, guide influence acts like an on/off switch for direction blending. Phase locking and bends use separate criteria.

### Export and save

In ⓪, check the active simulation group. In ⑤, wait for L4 to finish. Click **Export L4 Map (PNG/EXR)**. Choose a format in **Format and Bit Depth**. Choose **PNG 16-bit Grayscale (Recommended)** for general use, **OpenEXR 32-bit Float** for floating-point data or **PNG 8-bit Grayscale (Small)** for previews. Set the image to **Non-Color** and connect it to the **Height** input of a Bump node.

To keep the map in your `.blend`, enable **Auto Pack L4** and check the packing status before saving. If needed, choose **Pack Current L4** or **Repack**. Export a separate copy before refreshing a result you want to keep.

### Hairpin test

In a separate test scene, follow steps 1 and 2 of [Make a first map](#make-a-first-map). This test removes the active group’s initial discs. Check the active group in ⓪ before continuing.

1. In ②, use **Remove Disc** three times to remove the initial discs. The guides will determine the pattern.
2. In ③, draw a single arch with a rounded tip and two long sides. Finish the stroke and start with an influence (**Influence**) of **0.75**.
3. In ⑤, choose **Full UV Canvas** and **Elastic**. Set both **Outer Ridges** and **Inner Ridges** to **0**. Refresh L4 and export a copy for comparison.
4. Increase **Inner Ridges** to **1** and refresh L4 again. Compare the nested curves with the ridges extending toward the tip. If no turn is detected, try longer sides or a rounder tip.

### Panel reference

| Section | Purpose |
| --- | --- |
| ⓪ Simulation Groups | Check which group owns the mesh, discs, guides and L4 map before switching models or exporting. |
| ① Target and UVs | Check the bound UV layer. After moving or unwrapping UVs, use **Update UV Island and Wall** and check the projection. |
| ② Discs | Use **Edit Discs in Top View** to reshape a disc and **Finish and Sync Empties** to finish. If you already left Edit Mode, **Align Empties** moves the controls to the discs. **Align Discs** moves the discs to their controls. |
| ③ Guides | Steer the ridges or block disc motion with a barrier. **Align Ridge Crest to Guide** helps a ridge crest follow a stroke. |
| ④ Disc Physics | Play the timeline to check compression and rebound. Change one setting at a time. |
| ⑤ Preview and L4 | Arrange discs in Live GN. Check turns, Elastic transitions and final detail in L4. |

### Troubleshooting

- **Blocky Live preview.** A coarse mesh may undersample tight curves. Enable **Auto Subdivision** in ⑤. If performance drops, disable it and try manual level 6 or 5.
- **Ridges barely follow a guide.** The selected guide’s influence may be too low or the map may be out of date. Finish syncing, gradually raise **Influence** under **Guide** in ③, choose **Inside Wall** (inside the expanded wall) or **Full UV Canvas** and refresh L4.
- **Sparse ridges in a bend.** With few ridges inside the guide’s width, there is less room to adjust the flow. Keep the stroke and width unchanged. Set **Density (max 400)** to about **100** and refresh L4 to compare the bend.
- **Broken ridges at seams.** Adjacent faces can land on different UV islands, splitting the projected guide. Keep important turns on one island. After editing UVs, run **Update UV Island and Wall** in ① and check the projection.
- **Missing bump on a complex shader.** A branching shader may have no clear connection point. Read the material notice in ①. On the matching group’s `RidgeBump` node, feed the previous normal connection into `Base Normal` and connect `Normal` to the shader’s Normal input.
- **Stray paint on the model.** A stroke over the visible 2D simulation area can affect pixels the model also uses. Before painting, click the group’s eye icon (**Freeze and Hide Simulation**) in ⓪ and check the paint target. To resume editing, click **Frozen · Click to Unfreeze** next to the group ID.

### Credits and license

© 2026 TyolZ · **GPL-3.0-or-later** · [LICENSE.txt](LICENSE.txt)

**TyolZ** created and maintains the project, designed the tools, directed the visuals and tested the results. Most code was generated with assistance from the following models.

- OpenAI · GPT-6.3 Astra
- Google · Gemini Neon
- DeepSeek · DeepSeek V4.1 Flash

Commercial artwork is welcome. Ordinary texture output requires no add-on credit. When distributing the add-on, preserve the applicable notices, include the license and provide the corresponding source under the GPL. Mark changes and their dates on modified versions. The software comes without warranty.

[Report a problem](https://github.com/TyolZ/Slime2D-RidgeFlow/issues)

## 中文指南

> [!WARNING]
> **请在工程副本里生成材质。** 插件运行时可能导致 Blender 崩溃。先保存原工程，再用 **文件 → 另存为** 建立专用副本，确认已打开副本后再操作。

[安装与升级](#安装与升级) · [第一次生成](#第一次生成) · [保存与导出](#保存与导出) · [回弯测试](#回弯测试) · [面板速查](#面板速查) · [常见问题](#常见问题)

RidgeFlow 根据模型的 UV 生成皮纹。圆片定位涡心，引导线控制纹路走向。**实时 GN** 通过几何节点预览圆片布局，**L4** 用于生成最终的灰度高度图。下文的 ⓪ 至 ⑤ 对应 Slime2D 侧栏中的分区编号。

手脚模型的 UV 画缝、涡心微调和材质接线见[实操技巧与常见问题](https://github.com/TyolZ/Slime2D-RidgeFlow/blob/v1.6.0/docs/TIPS.md)。

### 安装与升级

同一个安装包支持简体中文和英文。在 Blender 的 **编辑 → 偏好设置 → 界面 → 翻译** 中选择简体中文并启用界面翻译。切换到其他语言时，插件使用英文。工具提示、报告各自由 Blender 的对应翻译选项控制。切换语言不会重命名工程数据，分组名、对象名和节点标签可能保留中文。

扩展清单声明的最低版本是 **Blender 5.2.0**。本版在 Windows 上使用 Blender **5.2.5 LTS** 测试，其他系统和版本尚未验证。

扩展使用本地临时文件计算和打包贴图，并按你选择的位置导出。确认复制状态摘要后，扩展才会写入剪贴板。

1. 使用安装包 **`Slime2D_RidgeFlow_v1.6.0-EN-ZH.zip`**，无需解压。
2. 打开 **编辑 → 偏好设置 → 插件**，点右上角下拉菜单中的 **从磁盘安装**，选择刚下载的 ZIP。搜索 **Slime2D RidgeFlow** 并启用。
3. 鼠标移入 3D 视图，按 **N**，打开 **Slime2D**。底部的 **关于开源许可与作者信息** 提供项目说明和 GitHub 入口。

如果已经安装旧版，安装新 ZIP 会更新同名扩展（`slime2d_skin`）。

### 第一次生成

首次试用只需完成前两步，即可[导出第一张高度图](#保存与导出)。第 3～5 步用于调整纹路。

1. **选择目标网格**　在空场景中按 **Shift + A → 网格 → 平面**，保留默认 UV。使用已有模型时，如果有多个 UV 岛，在编辑模式下只选目标岛上的一个面，保持选中并执行下一步。也可在物体模式通过第 ① 区的 **UV 岛编号** 指定目标，编号 0 对应 UV 面积最大的岛。若还没有第 ① 区，先在第 ⓪ 区点 **+** 添加空组。
2. **创建模拟器**　在 Slime2D 面板点 **一键创建首个 2D 挤压模拟器**。侧栏较窄时显示 **创建模拟器**。已有空组时，使用第 ① 区的 **一键创建 2D 挤压模拟器 (默认3圆片)**。创建后时间轴会推进到第 40 帧。计算完成后切换至材质预览。默认平面上应显示三个涡心。模拟区内的金框表示原 UV 岛，青框表示外扩碰撞墙。
3. **摆放涡心**　第 ⑤ 区把 **显示通道** 切到 **实时 GN 预览**。从时间轴开头播放，在物体模式选中圆片的控制空物体，按 **G** 移动或按 **R** 旋转。也可在第 ② 区开启 **3D 球形标记 ↔ 2D 实时同步**，在模型表面移动标记。调整好后停止播放。
4. **画流向线**　第 ③ 区选 **3D 画流向线**，在目标表面画线，点击 **完成 3D 画笔并同步到 2D**。从 UV 平面起笔则选 **2D 画流向线**，画完点 **完成 2D 画笔并同步到 3D**。选中一条线，可在「当前线」里调节流向影响力与影响宽度。
5. **刷新成品**　第 ⑤ 区切回 **L4 高精无接缝皮纹**，点击 **刷新 L4 高精无接缝皮纹** 或 **后台刷新 L4**。修改圆片、引导线、脊线密度或回弯参数后都要重新刷新。

**闭合线转片**　在第 ③ 区选择本组的一条闭合 3D 引导线或 2D 控点线。轮廓至少需要三个点，且应完整落在当前 UV 岛内。同一对象含多条样条时，请进入编辑模式，只选中其中一条。点击 **闭合线转片** 会生成新的软体片，原笔迹会保留并继续参与引导。

### 保护工程和已生成的贴图

- 建组后目标锁定。选中另一个模型再创建，会另建一组。同一模型重置需要确认，重置会换成三个圆片并推进到第 40 帧。更新外扩墙会保留现有材质槽、面分配与节点。
- 删除组默认保留成品材质、凹凸接线、贴图与遮罩。重复创建可能叠加效果。若要恢复原接线，在删除对话框中勾选恢复选项。插件只处理能验证的本组接线或预览材质槽。共享或修改过的接线会保留。
- 控制点改名后仍按登记编号配对。请只移动圆片顶点，避免增删顶点、边、面或复制控制点。配对或拓扑异常时请撤销编辑或恢复备份。旧版工程若保留了完整的无标签控制点和标记，迁移后原件可在隐藏的 **RidgeFlow Legacy** 集合找到。
- 默认渲染目标模型，隐藏辅助圆片。需要演示圆片时在第 ① 区开启 **渲染演示圆片**。休眠时圆片仍会隐藏。渲染期间暂停交互同步，先在时间轴上确认效果。
- 重开工程后，如第 ⑤ 区提示重算，请先保存并解除本组休眠。**从第 0 帧重算至当前帧** 会逐帧求值整个场景，包括其他动画和模拟。重算后再刷新 L4。已保存的图仍可直接使用或导出。
- 首次生成达到 2048 像素时自动转后台。任务结束前请勿把空白占位图当作成品。取消后可调低分辨率再刷新。后台计算期间请勿绘制、替换或重新打包当前组的 L4 贴图，否则计算结果可能覆盖改动。刷新成功后插件更新本组图像引用，手工另接的旧图请自行核对。
- 第 ⑤ 区显示预计纹距。低于 3.5 像素时，回弯和弹性约束会停用。模拟缩放为 3、密度 200～230 时建议将分辨率上限提高到 3072，并留出足够内存。零圆片全画布下，方向混合的影响力近似开关。相位锁定和回弯有各自的判定。

### 保存与导出

- 后台一次计算一项，完成前仍显示上一张图。等状态提示完成后再导出。刷新会替换当前组的成品。
- 在第 ⑤ 区点 **导出当前组 L4 高度图 (PNG/EXR)**。在导出窗口的 **格式与精度** 中，通常选择 **PNG 16位灰度 (推荐)**，需要浮点数据时用 **OpenEXR 32位浮点**，快速预览可用 **PNG 8位灰度 (轻量)**。
- 在材质中将图像色彩空间设为 **Non-Color**，接到凹凸节点的 **高度** 输入。调 **脊线密度** 改变间距，调 **凹凸强度** 或 **凹凸深度** 改变起伏。
- 保存工程前确认 **自动打包贴图进工程** 已勾选，并核对打包状态。如有提示，点 **打包当前 L4** 或 **重新打包**。重要结果建议另存外部文件。

### 回弯测试

用单独的测试场景，按[第一次生成](#第一次生成)的前两步创建平面和模拟器。测试时会移除当前组的初始圆片。操作前请在第 ⓪ 区确认当前组。

1. 在第 ② 区用 **- 删除选中/最后片** 移除三个初始圆片，只保留引导线参与生成。
2. 在第 ③ 区画一条连续的拱形流向线，留出圆滑的弯顶和两条较长的直边，完成同步。可先试 **流向影响力 0.75**。
3. 在第 ⑤ 区选择 **全 UV 画布铺满 → 弹性**，把 **外部竖纹量** 设为 0。先用 **内部竖纹量 0** 刷新，观察弯心的层层圆弧。需要保留对照图时先导出。
4. 把 **内部竖纹量** 调到 **1** 再刷新，比较内侧脊线向弯顶延伸的变化。若未检测到回弯，可拉长两侧直边，或加大弯顶半径再试。

### 面板速查

| 区域 | 用途 |
| --- | --- |
| ⓪ 模拟分组管理 | 每组有自己的目标、圆片、引导线和 L4 图。切换模型或导出前先核对当前组。 |
| ① 目标模型与 UV 岛 | 确认目标和绑定的 UV 层。移动或重展 UV 后，在物体模式使用 **更新指定 UV 岛与外扩墙**，再检查投影。 |
| ② 软体圆片/椭圆管理 | 用半径、长宽比和角度放置圆片或椭圆。用 **进入 2D 顶视编辑捏形** 调轮廓，结束时点击 **退出编辑并同步空物体**。已退出编辑模式时，**空物体 → 圆片** 让控制点对齐圆片，**圆片 → 空物体** 让圆片对齐控制点。 |
| ③ 引导线与隔断 | 流向线引导纹路。隔断板阻挡圆片运动。**贴线对齐相位** 可以让一条脊线沿着笔迹走。 |
| ④ 物理手感调节 | 播放时观察回弹和受压变形。一次只改一项，便于比较。 |
| ⑤ 预览与 L4 高精皮纹 | 实时 GN 便于快速摆放圆片。回弯、弹性衔接和最终细节在 L4 中检查。 |

### 常见问题

| 现象 | 常见原因 | 先试这一步 |
| --- | --- | --- |
| 实时 GN 出现方格或折线 | 局部网格太稀，预览难以表现弯曲的细纹。 | 在第 ⑤ 区启用 **自动预览细分**。若卡顿，试手动 6 级或 5 级。 |
| 纹路不够贴线 | 当前线的流向影响力偏低，或笔迹尚未同步到最新的 L4 图。 | 完成画笔同步，逐步调高第 ③ 区「当前线」的 **流向影响力**，选 **铺满外扩围墙内** 或 **全 UV 画布铺满**，刷新 L4。 |
| 弯头处纹路太稀 | 同一影响宽度内可受引导的脊线少，调整走向的余量有限。 | 保留笔迹和影响宽度，将 **脊线密度** 试调到 100 左右，刷新 L4 对照弯头。 |
| 跨缝断纹 | 相邻的面展开后可能分属不同的 UV 岛，引导线投影会分段。 | 把重要弯头留在同一座岛内。修改 UV 后在第 ① 区更新外扩墙，复查投影。 |
| 复杂材质里没有皮纹 | 多分支着色器可能没有明确的自动接入位置。 | 看第 ① 区的材质提示。把原法线接到对应 `RidgeBump` 的 `Base Normal`，再将 `Normal` 接回着色器。 |
| 上色时模型别处多了一笔 | 画笔扫到可见的 2D 模拟区时，可能写入模型也在用的贴图像素。 | 上色前点第 ⓪ 区对应组的眼睛图标，选择 **休眠/隐藏模拟区**，再检查绘制目标。 |

### 署名与许可

© 2026 TyolZ · **GPL-3.0-or-later** · [LICENSE.txt](LICENSE.txt)

**TyolZ** 负责项目发起、功能设计、美术指导和测试。主要代码由以下 AI 协助生成。

- OpenAI · GPT-6.3 Astra
- Google · Gemini Neon
- DeepSeek · DeepSeek V4.1 Flash

可以用插件制作商业作品。普通输出贴图无需为插件署名。分发插件时须保留适用的声明、附上许可并提供对应源码。修改版需标明修改及日期，按 GPL 分发。插件按现状提供，不附带担保。

[反馈问题](https://github.com/TyolZ/Slime2D-RidgeFlow/issues)

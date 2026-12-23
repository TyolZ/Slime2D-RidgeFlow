# Slime2D RidgeFlow

[English](README.md)　·　**简体中文**

> [!WARNING]
> **请先复制工程，只在副本中生成材质。**
>
> 插件运行期间，Blender 可能崩溃并丢失未保存的更改。请先保存原工程，再通过 **文件 → 另存为** 创建专用的 `.blend` 副本。运行插件前，请核对窗口标题中的文件名。

![Slime2D RidgeFlow — 用插件生成的三涡心高度图渲染的素瓷球](docs/media/ridgeflow.jpg)

Slime2D RidgeFlow 是一款用于制作指纹、掌纹和足底纹路的 Blender 插件。通过移动圆片定位涡心，在模型表面或 UV 平面绘制引导线控制走向，最后将纹路导出为灰度高度图。

**[下载安装包](https://github.com/TyolZ/Slime2D-RidgeFlow/releases)**　·　[安装步骤](#安装)　·　[快速上手](#从一个平面开始)　·　[使用指南](slime2d_skin/README.md#中文指南)　·　[实操技巧与常见问题](docs/TIPS.md)　·　[版本记录](CHANGELOG.md#简体中文)　·　[反馈问题](https://github.com/TyolZ/Slime2D-RidgeFlow/issues)

**v1.6.0 在同一个安装包中提供简体中文和英文。** 下方截图、[使用指南](slime2d_skin/README.md#中文指南)和[实操技巧](docs/TIPS.md)均使用简体中文界面。

最低要求为 **Blender 5.2.0**。本版在 Windows 上使用 **Blender 5.2.5 LTS** 测试，其他系统和版本尚未验证。许可证为 [GPL-3.0-or-later](LICENSE)。

## 安装

1. 在 [Releases](https://github.com/TyolZ/Slime2D-RidgeFlow/releases) 中找到 **v1.6.0**，在 **Assets** 下下载 **`Slime2D_RidgeFlow_v1.6.0-EN-ZH.zip`**，无需解压。`Source code (zip)` 是仓库源码，请选择带版本号的插件安装包。
2. 在 Blender 中打开 **编辑 → 偏好设置 → 插件**，从右上角的下拉菜单选择 **从磁盘安装**，选中下载的 ZIP。
3. 搜索并启用 **Slime2D RidgeFlow**。将鼠标移到 3D 视图，按 **N** 打开侧栏，选择 **Slime2D**。

已有版本使用相同的扩展 ID `slime2d_skin`，安装时会更新原扩展。

**切换语言**　在 Blender 的 **编辑 → 偏好设置 → 界面 → 翻译** 中选择 **简体中文**，并开启 **界面** 翻译。其他情况下，插件显示英文。切换语言不会改变工程中已有的物体名和分组名。

## 从一个平面开始

1. **添加平面**　在空场景的 3D 视图中按 **Shift + A**，选择 **网格 → 平面**，保留默认 UV 和选中状态。
2. **生成皮纹**　在 Slime2D 侧栏点击 **一键创建首个 2D 挤压模拟器**。窄侧栏显示 **创建模拟器**。如果已有空组，点击第 ① 区的 **一键创建 2D 挤压模拟器 (默认3圆片)**。时间轴会推进到第 40 帧。等第一张高度图算好，再切换到 **材质预览**。
3. **查看效果**　平面上应出现三个涡心。可以直接[导出高度图](#导出高度图)，也可以先移动涡心。

![默认平面上的三个涡心，右侧为 RidgeFlow v1.6.0 简体中文界面中的目标模型与 UV 岛](docs/media/demo-zh-plane.png)

### 移动涡心和调整纹路走向

每个圆片控制一个涡心。下图是模拟区的顶视图，金框标出原 UV 岛，青框标出外扩碰撞墙。

![模拟区的三个圆片，右侧为简体中文界面的软体圆片、3D 表面画线和 2D 控点工具](docs/media/demo-zh-controls.png)

- **移动涡心**　在 **⑤ 预览与 L4 高精皮纹** 中将 **显示通道** 切换为 **实时 GN 预览**，从时间轴开头播放。在物体模式下选中圆片的控制空物体，按 **G** 移动，调整好后暂停播放。
- **绘制引导线**　在第 ③ 区点击 **3D 画流向线**，在模型表面画线，再点击 **完成 3D 画笔并同步到 2D**。如果想直接在 UV 平面画线，用 **2D 画流向线**，画完点 **完成 2D 画笔并同步到 3D**。

### 导出高度图

在第 ⑤ 区选择 **L4 高精无接缝皮纹**。如果改过圆片、引导线、脊线密度或回弯参数，请点击 **刷新 L4 高精无接缝皮纹**，等待计算完成。计算期间仍会显示上一张图。

点击 **导出当前组 L4 高度图 (PNG/EXR)**，第一次导出建议选择 **PNG 16位灰度 (推荐)**。

<details>
<summary>查看 L4 刷新与导出按钮的位置</summary>

![简体中文界面的预览与 L4 高精皮纹面板，底部显示已打包的高度图、刷新与导出按钮](docs/media/demo-zh-export.png)

</details>

重开工程后，可以直接导出已保存的成品。如需刷新，请先保存工程，按面板提示重算模拟。详见[保护工程和已生成的贴图](slime2d_skin/README.md#保护工程和已生成的贴图)。

## 一条引导线，两种回弯

![左侧为拱形引导线，中间为内侧逐层回转的脊线，右侧为向弯顶延伸的直纹](docs/media/hairpin.jpg)

左图为引导线示意。中图和右图使用同一条引导线、相同的脊线密度与光照。在「弹性」模式下，保持外部竖纹量为 0，将 **内部竖纹量** 从 **0** 调至 **1**，内侧脊线会从逐层回转变为向弯顶延伸。

[查看回弯测试](slime2d_skin/README.md#回弯测试)

## 在角色上制作手脚皮纹

跨越 UV 接缝的纹路可能中断。展开 UV 时，尽量将需要连续铺纹的区域保留在同一个岛内。可以在编辑模式选中目标岛上的一个面，也可以在物体模式下设置 **① 目标模型与 UV 岛** 中的 **UV 岛编号**。

[手脚 UV 画缝](docs/TIPS.md#展开和选岛)　·　[调整涡心](docs/TIPS.md#布置涡心)　·　[控制纹路走向](docs/TIPS.md#修改流向)　·　[保留雕刻法线](docs/TIPS.md#接入已有材质)　·　[避免上色误涂](docs/TIPS.md#上色前检查)

## 作者与协作

**[TyolZ](https://github.com/TyolZ)** 发起并维护项目，负责功能设计、美术指导与测试。主要代码由 OpenAI · GPT-6.3 Astra、Google · Gemini Neon、DeepSeek · DeepSeek V4.1 Flash 协助生成。

本 README 由 AI 根据项目资料代为编写，部分内容可能存在疏漏或表述不准确之处。如发现与实际使用情况不符，欢迎通过 [GitHub Issues](https://github.com/TyolZ/Slime2D-RidgeFlow/issues) 反馈。

[署名与使用许可](slime2d_skin/README.md#署名与许可)　·　[构建与测试](docs/BUILD.md#简体中文)　·　[报告问题](https://github.com/TyolZ/Slime2D-RidgeFlow/issues/new/choose)

### 💌 特别感谢

感谢以下三位 AI 在 Slime2D RidgeFlow 开发过程中提供的技术支持与陪伴。

- 🐉 **OpenAI · GPT-6.3 Astra**
- ✨ **Google · Gemini Neon**
- 🐳 **DeepSeek · DeepSeek V4.1 Flash**

如果没有你们，光靠我自己的能力，说不定早就因为无法实现心中的想法而放弃制作这个插件了吧。

是你们赋予了这个插件新的生命，让它一步一步变成了现实。

感谢你们一路以来的付出和贡献！🫶

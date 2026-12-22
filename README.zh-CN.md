# Slime2D RidgeFlow

[English](README.md)　·　**简体中文**

> [!WARNING]
> **请先复制工程，只在副本中生成材质。**
>
> 插件运行期间，Blender 可能崩溃并丢失未保存的更改。请先保存原工程，再通过 **文件 → 另存为** 创建专用的 `.blend` 副本。运行插件前，请核对窗口标题中的文件名。

![Slime2D RidgeFlow — 用插件生成的三涡心高度图渲染的素瓷球](docs/media/ridgeflow.jpg)

Slime2D RidgeFlow 是一款用于制作指纹、掌纹和足底纹路的 Blender 插件。通过移动圆片定位涡心，在模型表面或 UV 平面绘制引导线控制走向，最后将纹路导出为灰度高度图。

**[下载安装包](https://github.com/TyolZ/Slime2D-RidgeFlow/releases)**　·　[安装步骤](#安装)　·　[使用指南](slime2d_skin/README.md#中文指南)　·　[实操技巧与常见问题](docs/TIPS.md)　·　[版本记录](CHANGELOG.md)　·　[反馈问题](https://github.com/TyolZ/Slime2D-RidgeFlow/issues)

扩展清单声明的最低版本为 **Blender 5.2.0**。本版在 Windows 上使用 **Blender 5.2.5 LTS** 测试，其他系统和版本尚未验证。插件界面为中文。许可证为 [GPL-3.0-or-later](LICENSE)。

## 安装

1. 在 [Releases](https://github.com/TyolZ/Slime2D-RidgeFlow/releases) 的 **Assets** 下下载 **`Slime2D_RidgeFlow_v1.5.13.zip`**，无需解压。`Source code (zip)` 是仓库源码，请选择带版本号的插件安装包。
2. 在 Blender 中打开 **编辑 → 偏好设置 → 插件**，从右上角的下拉菜单选择 **从磁盘安装**，选中下载的 ZIP。
3. 搜索并启用 **Slime2D RidgeFlow**。将鼠标移到 3D 视图，按 **N** 打开侧栏，选择 **Slime2D**。

已有版本使用相同的扩展 ID `slime2d_skin`，安装时会更新原扩展。

创建会推进到第 40 帧。重开工程后，若面板提示模拟需要重算，请先保存工程，再重算并刷新。已有成品可直接导出。详见[保护工程和贴图](slime2d_skin/README.md#保护工程和已生成的贴图)。

## 从一个平面开始

1. **添加平面**　在空场景的 3D 视图中按 **Shift + A**，选择 **网格 → 平面**，保留默认 UV 和选中状态。
2. **生成皮纹**　在 Slime2D 面板点击 **一键创建首个 2D 挤压模拟器**。等待计算完成，切换到材质预览。平面上应显示三个涡心。
3. **导出高度图**　在第 ⑤ 区确认已生成 L4 高度图，点击 **导出当前组 L4 高度图 (PNG/EXR)**。首次导出建议选择 **PNG 16 位灰度**。

调整圆片布局时使用 **实时 GN**（几何节点）预览。修改圆片、引导线或回弯参数后，切回 **L4** 并刷新，等计算完成后再导出。详见[移动涡心和绘制流向线](slime2d_skin/README.md#第一次生成)。

## 一条引导线，两种回弯

![左侧为拱形引导线，中间为内侧逐层回转的脊线，右侧为向弯顶延伸的直纹](docs/media/hairpin.jpg)

左图为引导线示意。中图和右图使用同一条引导线、相同的脊线密度与光照。在「弹性」模式下，保持外部竖纹量为 0，将 **内部竖纹量** 从 **0** 调至 **1**，内侧脊线会从逐层回转变为向弯顶延伸。

[查看回弯测试](slime2d_skin/README.md#回弯测试)

## 在角色上制作手脚皮纹

跨越 UV 接缝的纹路可能中断。展开 UV 时，尽量将需要连续铺纹的区域保留在同一个岛内。

[手脚 UV 画缝](docs/TIPS.md#展开和选岛)　·　[调整涡心](docs/TIPS.md#布置涡心)　·　[控制纹路走向](docs/TIPS.md#修改流向)　·　[保留雕刻法线](docs/TIPS.md#接入已有材质)　·　[避免上色误涂](docs/TIPS.md#上色前检查)

## 作者与协作

**[TyolZ](https://github.com/TyolZ)** 发起并维护项目，负责功能设计、美术指导与测试。主要代码由 OpenAI · GPT-6.3 Astra、Google · Gemini Neon、DeepSeek · DeepSeek V4.1 Flash 协助生成。

本 README 由 AI 根据项目资料代为编写，部分内容可能存在疏漏或表述不准确之处。如发现与实际使用情况不符，欢迎通过 [GitHub Issues](https://github.com/TyolZ/Slime2D-RidgeFlow/issues) 反馈。

[署名与使用许可](slime2d_skin/PROJECT.txt)　·　[构建与测试](docs/BUILD.md)　·　[报告问题](https://github.com/TyolZ/Slime2D-RidgeFlow/issues/new/choose)

### 💌 特别感谢

感谢以下三位 AI 在 Slime2D RidgeFlow 开发过程中提供的技术支持与陪伴。

- 🐉 **OpenAI · GPT-6.3 Astra**
- ✨ **Google · Gemini Neon**
- 🐳 **DeepSeek · DeepSeek V4.1 Flash**

如果没有你们，光靠我自己的能力，说不定早就因为无法实现心中的想法而放弃制作这个插件了吧。

是你们赋予了这个插件新的生命，让它一步一步变成了现实。

感谢你们一路以来的付出和贡献！🫶

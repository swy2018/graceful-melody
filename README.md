<p align="center">
  <img src="assets/brand/app_logo.png" width="112" alt="丝竹雅韵 · Graceful Melody Logo" />
</p>

<h1 align="center">丝竹雅韵 · Graceful Melody</h1>

<p align="center">
  <strong>面向交响乐团与音乐出版的一体化谱务工作站与光学乐谱识别引擎</strong><br/>
  <em>Orchestral Score Preparation Workstation &amp; Optical Music Recognition Engine</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GNU%20GPL%20v3.0-1F5B37.svg" alt="License: GPL v3.0" /></a>
  <img src="https://img.shields.io/badge/Release-v1.0.0--beta2-8B1E24.svg" alt="Version 1.0.0-beta2" />
  <img src="https://img.shields.io/badge/Platform-Windows%20x64%20%7C%20macOS%20Apple%20Silicon-1C1917.svg" alt="Windows x64 & macOS arm64" />
  <img src="https://img.shields.io/badge/Locales-10%20Conservatory%20Languages-8F6227.svg" alt="10 Languages" />
  <img src="https://img.shields.io/badge/Core-C%2B%2B20%2FQt6%20%2B%20MuseScore%204.7.8%20%2B%20VST3%20%2B%20Rust-5C544B.svg" alt="Tech Stack" />
</p>

<p align="center">
  <strong>中文</strong> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="https://swy2018.github.io/graceful-melody-site/">官方网站 · Official Website</a> ·
  <a href="https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta2">下载 v1.0.0-beta2 · Releases</a> ·
  <a href="https://afdian.com/a/swy2026">GracefulOMR Pro 授权 · Afdian</a>
</p>

<p align="center">
  <img src="assets/showcase/mozart_k155_live_omr_compare.webp" width="100%" alt="四声部馆藏扫谱光学识别对照实测：莫扎特《第二弦乐四重奏》K.155 — 倾斜咖啡渍原图 vs 内置离线 HOMR（红框标出 5 类错识，0.00%） vs GracefulOMR Pro（256/256 音符 100.0% 精确还原）" />
</p>

> **苏晚颜软件工作室出品** · Author: **Wanyan Su** · 名称源自《燕云十六声》（*Where Winds Meet*）中的乐谱演奏与曲谱雅集玩法「**丝竹雅韵 / Graceful Melody**」。

---

## 一、光学乐谱识别（OMR）多场景基准实测

以下成绩均在严格划分的未见测试集上由统一音符级评测器测得；GracefulOMR Pro 第 2–5 项成绩直接采自阿里云新加坡生产网关单次实时 FP8 推理（零人工修正），与内置离线 **HOMR**、**Audiveris**、**SMT**、**OEMER** 同台对照：

| # | 测试基准与谱面类型 | GracefulOMR Pro (8B) | 内置离线 HOMR | Audiveris | SMT / OEMER | 评测表现 |
| :---: | :--- | :--- | :---: | :---: | :---: | :--- |
| 1 | **`D3 disjoint_val`**<br/>60 页 · 20 部未见古典乐谱 | **`97.41%`**<br/>MusicXML 编译 100%（BF16） | `91.92%` | `78.14%` | `15.81%` / — | **领先基线 `+5.49%`** |
| 2 | **`stage4_5_modern_hw_val`**<br/>120 条未见现代手写与 2–4 行多声部谱 | **`44.81%`**<br/>语法 100% · Onset `55.84%` · 4 行 `67.54%` | `9.80%` | — | — | **基线 `4.57×`** |
| 3 | **莫扎特《第二弦乐四重奏》K.155**<br/>四声部馆藏劣化扫谱（倾斜 + 咖啡渍 + 反光 · 两引擎均完整出谱） | **`100.0%（256/256 音符）`**<br/>13 小节四声部、中音谱号、3# 调号与三连音全对 · 零语法错误 | `0.00%`<br/>能出谱但四声部错压为单行 Voice，并出现漏 3#、幻觉 6/8 与 6#、谱号乱切 | — | — | **256 音符逐字全对** |
| 4 | **`OLiMPiC dev`**<br/>30 页 1890s 历史钢琴印谱整页扫描 | **`82.52%`**<br/>语法 100% · Onset `87.58%` · 音高集 `93.94%` | `79.45%` | `33.88%` | `11.12%` / `0.33%` | **领先基线 `+3.07%`** |
| 5 | **`OMR-NorthStar v0.1`**<br/>125 整页（含 600 DPI 档案扫描）+ 4 负样本 | **`47.46%`**<br/>历史印谱 ALS `42.11%` · 手稿 HWM `4.87%` · 负样本 `4/4` 零误识 | `46.19%`<br/>ALS `27.22%` · HWM `1.40%` | `19.74%`<br/>ALS `0.09%` | — | **综合领先 · ALS `+14.89%` · HWM `3.48×`** |

> **编辑与能力边界说明**：当前 `v1.0.0-beta2` 在古典印刷谱、1890s 百年扫谱与倾斜污渍多声部总谱上已达高实用音符准确度；对于非受限自由手写手稿（HWM），虽在节奏、连线与声部结构上达到离线基线的 `3.48–4.57×`，但单音音高仍存在误差，须通过工作站内置的「原稿高清对照 + `GSCORE_UNCERTAIN` 像素定位校对台」逐小节人工校订，手写音高精度将作为后续迭代重点持续攻关。

---

## 二、核心业务场景实景（v1.0.0-beta2 原生运行实拍）

### 1. 双引擎光学识谱与原稿像素级对照校对

![双引擎识谱与原稿高清对照](assets/showcase/wf-01-omr-intake.webp)

- **按谱面灵活选引擎**：清晰现代印谱可直接使用内置免费离线 **HOMR**；手写手稿、历史印谱及复杂多行总谱可按页段调用 **GracefulOMR Pro**（最高支持 45MP / 600 DPI 档案扫描）。
- **像素级定位复核**：每条 `GSCORE_UNCERTAIN` 疑点自动绑定原稿像素框，点击即可联动跳转中央乐谱小节，配合缩放、90° 旋转纠偏、小节置信度热力图与全局 LIFO 撤销栈完成快速终审。

---

### 2. 排练现场实时修订与 Rust 毫秒级乐理校验

![排练精修与 Rust 2ms 校验](assets/showcase/wf-02-rehearsal-rust.webp)

- **三重精准作用域**：支持乐谱画布直接框选或指定小节/排练号区间（如 `11-14`、`B-D`），亚 40ms 内存直改高音/中音/次中音/低音/8va/8vb 谱号、同步调号移调与常用弦乐弓法/力度记号。
- **Rust 原生校验（`symscore_rs`）**：约 2ms 完成全谱时值溢缺、调号一致性与结构检查，支持畸形 `.mxl` / MusicXML 自动容错修复。

---

### 3. 职业交响乐团谱务台与声部分谱出版

![总分谱拆合与交响乐团谱务台](assets/showcase/wf-03-librarian-split.webp)

- **翻谱与双面装订**：速度感知 Verso 偶页翻谱算法优先定位长休止翻页窗口，支持 **A4 / B4 / 9×12"（交响乐团标准）/ Letter** 开本及双面镜像骑马钉装订留白。
- **大型编制出版工具链**：历史移调管（Crooks）、无调号铜管（Keyless Brass）、≥8 小节长休止 70% 移调提示音与跨音区提示谱号（Pitched Cue Clefs）、`div. / a 2` 拆合往返、首席弓法传递、Vi-de 删节与总分谱实音勘误对比，支持一键批量导出全套 PDF 与 `.mscz`。

---

### 4. 多声部五线谱 ↔ 简谱双向转换与 A4 矢量导出

![五线谱与简谱双向转换](assets/showcase/wf-04-jianpu-vector.webp)

- 支持 **首调 / 固定调** 双模式实时渲染复调双声部简谱、和弦与连线；支持修订简谱草稿反向生成标准五线谱载入画布；导出纯矢量 A4 出版级简谱 PDF。

---

### 5. 乐池暗夜主题与 10 语种免重启切换

| 乐池低眩光暗夜主题 | 标题栏免重启热切语言（同步原生菜单） |
| :---: | :---: |
| ![乐池暗夜工作台](assets/showcase/wf-05-dark-pit.webp) | ![多语言热切换实拍](assets/showcase/wf-06-multilang-en.webp) |

---

## 三、双平台同源架构与 10 语种音乐学院术语库

- **Windows x64 与 macOS Apple Silicon 同源一致**：除操作系统快捷键（`Ctrl` / `Cmd`）与 macOS 原生顶部菜单栏适配外，功能模块、界面布局、谱务算法与输入输出规范严格一致；自包含安装包（Windows `.exe` / macOS `.dmg`）开箱即用，无需另行配置 Python、Rust、Java 或 MuseScore。
- **10 语种音乐学院术语库（`1,079` 词条 × `10` 语种 = `10,790` 条人工审校）**：

| 语种 | 代码 | 规范音乐术语示例（总谱 · 分谱 · 移调 · 提示音 · 弓法） |
| :--- | :---: | :--- |
| 简体中文 | `zh_CN` | 总谱 · 分谱 · 移调 · 提示音 · 弓法 · 翻谱点 |
| 繁體中文 | `zh_TW` | 總譜 · 分譜 · 移調 · 提示音 · 弓法 · 翻頁點 |
| English | `en` | Full Score · Parts · Transpose · Cue Notes · Bowing · Page Turn |
| 日本語 | `ja` | 総譜 · パート譜 · 移調 · キュー音符 · ボーイング · 譜めくり |
| 한국어 | `ko` | 총보 · 파트보 · 이조 · 큐 노트 · 보잉 · 악보 넘김 |
| Français | `fr` | Partition · Parties séparées · Transposition · Petites notes · Coups d’archet |
| Deutsch | `de` | Partitur · Stimmen · Transposition · Stichnoten · Strichbezeichnung |
| Italiano | `it` | Partitura · Parti staccate · Trasposizione · Note guida · Arcate |
| Español | `es` | Partitura · Particellas · Transporte · Notas guía · Arcos |
| Русский | `ru` | Партитура · Партии · Транспонирование · Реплики · Штрихи |

---

## 四、开源与云端服务边界 / Open-Source & Cloud Boundary

| 维度 | 丝竹雅韵桌面工作站（本仓库） | GracefulOMR Pro 云端识别服务 |
| :--- | :--- | :--- |
| **许可与费用** | **[GNU GPL v3.0](LICENSE) · 免费开源** | 独立闭源云端引擎 · **每台设备附赠 3 次免费试识** |
| **运行模式** | 100% 本地离线可运行（含离线 HOMR 基线） | 阿里云新加坡弹性 GPU 节点（中国大陆及海外直连） |
| **授权方案** | 无水印、无广告、无功能限制 | 官方爱发电 [afdian.com/a/swy2026](https://afdian.com/a/swy2026)：天卡 ¥28 / 月卡 ¥58 / 年卡 ¥598 |
| **数据安全** | 所有制谱、谱务与离线识谱均留在本地 | 仅传输勾选页码，返回 MusicXML 后立即销毁，绝不留存或用于训练 |

---

## 五、从源码构建 / Build From Source

### Windows x64（Visual Studio 2022/2026 + Qt 6.10.2 + Rust + uv）

```powershell
# 1. Python 后端依赖与测试
uv sync --group dev
uv run pytest tests -q

# 2. 编译并验证 Rust 原生乐理/图像校验库
cd rust_core && cargo test --release && cargo build --release && cd ..

# 3. 对 MuseScore 4.7.8 应用一体化融合补丁并增量编译
uv run python native_studio/apply_fusion_patches.py
# 在 VS DevShell + Qt 6.10.2 环境下使用 ninja 编译安装，生成 GracefulMelody.exe

# 4. 生成 Windows x64 自包含安装器（Inno Setup 6）
uv run python installer/build_installer_v2.py
```

### macOS Apple Silicon（Xcode CLT + Qt 6.10.2 + Rust + uv）

```bash
(cd rust_core && cargo test --release && cargo build --release)
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e . --group dev
.venv/bin/pytest -q -k "not musescore_cli"
# 完整自动构建、macdeployqt 打包与校验流程见 .github/workflows/build-macos-release.yml 与 installer/macos/build_macos_dmg.sh
```

---

## 开源协议 / License

本项目桌面谱务工作站由 **Wanyan Su**（苏晚颜软件工作室）出品，依据 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 开源发布，与内置的 **MuseScore Studio 4** 保持一致。

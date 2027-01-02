<p align="center">
  <img src="assets/brand/app_logo.png" width="104" alt="丝竹雅韵 · Graceful Melody" />
</p>

<h1 align="center">丝竹雅韵 · Graceful Melody</h1>

<p align="center">
  <strong>交响乐团谱务工作站与光学乐谱识别</strong><br/>
  <em>Orchestral Score Preparation &amp; Optical Music Recognition</em>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL%20v3.0-1F5B37.svg" alt="License: GPL v3.0" /></a>
  <a href="https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta2"><img src="https://img.shields.io/badge/Release-v1.0.0--beta2-8B1E24.svg" alt="Release v1.0.0-beta2" /></a>
  <img src="https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS-1C1917.svg" alt="Windows and macOS" />
  <img src="https://img.shields.io/badge/Languages-10%20Locales-8F6227.svg" alt="10 Languages" />
</p>

<p align="center">
  <strong>中文</strong> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="https://swy2018.github.io/graceful-melody-site/">官方网站</a> ·
  <a href="https://github.com/swy2018/graceful-melody/releases/tag/v1.0.0-beta2">下载 v1.0.0-beta2</a> ·
  <a href="https://afdian.com/a/swy2026">GracefulOMR Pro 授权</a>
</p>

<p align="center">
  <img src="assets/showcase/mozart_k155_live_omr_compare.webp" width="100%" alt="莫扎特《第二弦乐四重奏》K.155 馆藏扫谱识别对照：原稿 vs 离线 HOMR vs GracefulOMR Pro（256/256 音符全对）" />
</p>

> **苏晚颜软件工作室出品**（Wanyan Su）· 名称源自《燕云十六声》（*Where Winds Meet*）中的乐谱演奏与曲谱雅集玩法「丝竹雅韵」。

---

## 为什么选择丝竹雅韵

管弦乐团谱务、指挥、音乐学院与专业制谱师每天面对的不是空白画布，而是馆藏扫描件、历史印本、手写总谱与紧迫的排练日程。**丝竹雅韵**将完整制谱能力、职业交响乐团谱务工作流与高精度光学乐谱识别整合于同一桌面工作站，实现从纸质原稿到演出分谱的一站式交付。

---

## 光学乐谱识别实测

以下成绩均在严格隔离的未见测试集上由同一音符级评测器测得；GracefulOMR Pro 为线上单次推理零人工修正结果，与内置离线 **HOMR** 及开源工具 **Audiveris**、**SMT**、**OEMER** 同台对照：

| 评测集与谱面类型 | GracefulOMR Pro | 内置离线 HOMR | Audiveris | SMT / OEMER | 结果对比 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **古典印刷谱（D3 · 60 页 / 20 部未见作品）** | **`97.41%`**（MusicXML 编译 100%） | `91.92%` | `78.14%` | `15.81%` / — | **领先 `+5.49%`** |
| **现代手写与 2–4 行多声部谱（120 条未见样本）** | **`44.81%`**（4 行总谱 `67.54%`） | `9.80%` | — | — | **基线 `4.57×`** |
| **莫扎特《第二弦乐四重奏》K.155（馆藏劣化全页）** | **`100.0%`**（256/256 音符 · 零语法错误） | `0.00%`（单行错压 · 漏调错拍） | — | — | **四声部逐音还原** |
| **1890s 历史钢琴印谱（OLiMPiC · 30 整页）** | **`82.52%`**（Onset `87.58%`） | `79.45%` | `33.88%` | `11.12%` / `0.33%` | **领先 `+3.07%`** |
| **综合档案基准（NorthStar · 125 整页 + 4 负样本）** | **`47.46%`**（老印谱 `42.11%` · 负样本 `4/4` 零误识） | `46.19%`（老印谱 `27.22%`） | `19.74%` | — | **老印谱 `+14.89%`** |

> **能力边界说明**：当前版本在古典印刷谱、历史扫描印本及倾斜污渍多声部总谱上已具备高实用准确度；对于自由笔迹手写手稿，虽然节奏与声部结构大幅领先离线基线，单音音高仍可能存在误差，建议结合内置「原稿高清对照」逐小节人工校对后再排练。

---

## 核心工作流

### 1. 双引擎识谱与原稿对照校对

![双引擎识谱与原稿高清对照](assets/showcase/wf-01-omr-intake.webp)

- **按谱面选择引擎**：清晰现代印谱可直接使用内置离线 **HOMR**；历史印本、倾斜污渍扫谱、多声部总谱与手写稿可按页码范围调用 **GracefulOMR Pro**（最高支持 600 DPI 档案扫描）。
- **原稿像素级定位**：存疑位置自动锚定至原稿扫描画面，点击即可联动跳转对应小节，配合缩放、90° 旋转、小节置信度视图与完整撤销记录高效完成校对。

### 2. 排练现场修订与实时乐理校验

![排练精修与实时乐理校验](assets/showcase/wf-02-rehearsal-rust.webp)

- **精准作用域**：支持画布选区、小节区间或排练号范围（如 `11-14`、`B-D`），快速完成高音/中音/次中音/低音/八度谱号转换、移调与常用弦乐弓法、力度记号写入。
- **即时乐理检查**：毫秒级扫描整部乐谱的时值溢缺、调号一致性与结构异常，并支持畸形 `.mxl` / MusicXML 自动容错修复。

### 3. 职业交响乐团谱务台与分谱出版

![总分谱拆合与交响乐团谱务台](assets/showcase/wf-03-librarian-split.webp)

- **翻页与双面装订**：速度感知奇数页翻页优化优先在长休止处换页（无空拍自动标注 *V.S.*），支持 **A4 / B4 / 9×12″ / 10×13″** 音乐厅开本及双面骑马钉分谱册。
- **大型编制出版工具**：古典移调管（Crooks）、无调号铜管（Keyless Brass）、长休止 70% 移调提示音与提示谱号、`div. / a 2` 拆合往返、首席弓法同步、*Vi–de* 删节、总分谱实音勘误对比及整套分谱 PDF / `.mscz` 批量导出。

### 4. 五线谱 ↔ 简谱双向转换与矢量 PDF

![五线谱与简谱双向转换](assets/showcase/wf-04-jianpu-vector.webp)

- 支持 **首调 / 固定调** 复调多声部简谱实时渲染，支持在右侧编辑简谱草稿反向生成标准五线谱，并导出纯矢量 A4 简谱 PDF。

### 5. 乐池暗夜主题与 10 语种即时切换

| 乐池低眩光暗夜主题 | 10 语种免重启切换（同步原生菜单） |
| :---: | :---: |
| ![乐池暗夜工作台](assets/showcase/wf-05-dark-pit.webp) | ![多语言切换界面](assets/showcase/wf-06-multilang-en.webp) |

---

## 跨平台支持与 10 语种音乐学院术语

- **Windows x64 与 macOS Apple Silicon 同源一致**：功能、界面布局、谱务逻辑与输入输出严格一致，顺应系统原生菜单与快捷键习惯；独立安装包开箱即用，无需另装 Python、Rust 或 MuseScore。
- **10 语种专业音乐术语校对**：覆盖简体中文、繁體中文、English、日本語、한국어、Français、Deutsch、Italiano、Español、Русский，总谱、分谱、移调、提示音、弓法与翻页术语均遵循各国音乐学院规范。

### 首次安装与运行提示

当前独立开源安装包暂未购买商业代码签名证书，首次启动如遇系统安全拦截属正常现象：

- **macOS**：提示「无法验证开发者」时，打开 **系统设置 → 隐私与安全性 → 仍要打开**。
- **Windows**：弹出 Windows Defender SmartScreen 时，点击 **更多信息 → 仍要运行**。

---

## 开源与云端服务边界

| 项目 | 丝竹雅韵桌面工作站（本仓库） | GracefulOMR Pro 云端识谱 |
| :--- | :--- | :--- |
| **协议与费用** | **[GNU GPL v3.0](LICENSE) · 永久免费开源** | 独立闭源云端引擎 · **每台设备含 3 次免费试用（每次上限 10 页）** |
| **运行方式** | 纯本机离线可用（含离线 HOMR 基础识谱） | 弹性云端节点（中国大陆及海外直连） |
| **授权方案** | 无水印、无广告、无功能限制 | [爱发电授权](https://afdian.com/a/swy2026)：天卡 ¥28 / 月卡 ¥58 / 年卡 ¥598（每码支持 2 台设备） |
| **数据隐私** | 制谱、分谱排版与离线识谱均留在本地 | 仅上传所选页码，返回乐谱后立即销毁，绝不留存或用于训练 |

---

## 从源码构建（开发者）

### Windows x64（VS 2022/2026 + Qt 6.10.2 + Rust + uv）

```powershell
uv sync --group dev
uv run pytest tests -q

cd rust_core && cargo test --release && cargo build --release && cd ..

uv run python native_studio/apply_fusion_patches.py
# 在 VS DevShell + Qt 6.10.2 环境下使用 ninja 编译安装，生成 GracefulMelody.exe

uv run python installer/build_installer_v2.py
```

### macOS Apple Silicon（Xcode CLT + Qt 6.10.2 + Rust + uv）

```bash
(cd rust_core && cargo test --release && cargo build --release)
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e . --group dev
.venv/bin/pytest -q -k "not musescore_cli"
# 完整原生构建与 DMG 打包脚本见 .github/workflows/build-macos-release.yml 与 installer/macos/build_macos_dmg.sh
```

---

## 开源协议

由 **Wanyan Su**（苏晚颜软件工作室）出品。桌面工作站依据 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 开源发布，内置 **MuseScore Studio 4.7.8** 制谱核心。

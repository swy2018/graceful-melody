import 'dart:io';

import 'package:flutter/material.dart';

import '../../../core/theme/urtext_theme.dart';
import '../view_models/workbench_view_model.dart';

class _ReleaseEntry {
  const _ReleaseEntry(this.version, this.zhDesc, this.enDesc);
  final String version;
  final String zhDesc;
  final String enDesc;
}

const _releaseHistory = <_ReleaseEntry>[
  _ReleaseEntry(
    'V0.1.3',
    '修复 4 项桌面与更新关键问题并完成全功能装机实测：'
        '① 修复内置更新通道启动新安装程序时误用 taskkill /T 导致安装程序关闭旧版瞬间连带自杀的问题，改用 explorer.exe 脱离进程树启动 + 安装目录精确进程清理；'
        '② 修复最小化启动内置 MuseScore 4.7.8 时窗口矩形为 158×26 导致的「MuseScore 4 main window timeout」，并新增 WinEvent 钩子毫秒级隐藏 MS4 原生启动闪屏；'
        '③ 修复精简多国语言包时误删 locale/languages.json 导致内置 MuseScore 4 退回英文界面的问题，完整恢复简体中文；'
        '④ 彻底消除退出软件时 MS4 闪现英文保存弹窗并瞬间消失的问题：未修改时瞬时静默退出，有未保存改动时弹出丝竹雅韵原生双语「保存并退出 / 不保存退出 / 取消」对话框。',
    'Fixed 4 critical desktop & self-update bugs with full end-to-end verification: '
        '(1) Fixed self-updater suicide when closing old app (removed taskkill /T in favor of install-dir-scoped termination + detached explorer.exe launch); '
        '(2) Fixed "MuseScore 4 main window timeout" for minimized startup via GetWindowPlacement normal rect + instant WinEvent splash-screen suppression; '
        '(3) Restored MS4 locale/languages.json so built-in MuseScore 4 renders in Simplified Chinese again; '
        '(4) Eliminated phantom MS4 exit save dialog flash: clean scores exit silently, unsaved edits show Graceful Melody native bilingual Save/Discard/Cancel dialog.',
  ),
  _ReleaseEntry(
    'V0.1.2',
    '启动与安装全面提速 + 更新进度条：'
        '① 后端核心依赖延迟加载、启动包预编译 .pyc、Rust 与后端并行初始化、预打包示例谱 .mscz 与 SHA-256 缓存，后端冷启动提速 3 倍（4.7s→1.5s），内嵌 MS4 启动提前 5 秒以上；'
        '② 裁剪 14,062 个冗余文件（文件总数 -59.5%，安装包瘦身至 569 MB），取消固实流压缩并增加覆盖安装自动清旧规则，升级无残留；'
        '③ 关于页仓库更新新增实时流式进度条（百分比、已下载/总大小、MB/s 网速、剩余时间、SHA-256 校验与一键取消下载），并修复底栏右侧 0 Warnings 裁切。',
    'Major startup & installer speedup + live update progress bar: '
        '(1) Lazy backend imports, precompiled fast-boot .pyc, parallel Rust/backend init, pre-bundled demo .mscz & SHA-256 cache (3x faster cold backend boot, 5s+ faster MS4 load); '
        '(2) Pruned 14,062 redundant files (-59.5% file count, 569 MB setup), non-solid lzma2/fast unpack, and automatic [InstallDelete] orphan cleanup on in-place upgrades; '
        '(3) Streaming GitHub update progress bar (percent, MB/s, ETA, SHA-256 status, Cancel) and bottom status bar overflow fix.',
  ),
  _ReleaseEntry(
    'V0.1.1',
    '彻底根治 Windows 下按钮汉字一粗一细问题：显式锁死 Material 3 全套按钮与文本主题的 NotoSansSC 字体族及 Microsoft YaHei UI 回退，修正静态 NotoSansSC-Regular/Medium/Bold.ttf 内部字重元数据，补齐 zh_CN 完整本地化（右键菜单及提示全中文）与防回归测试；优化首次启动窗口自适应屏幕工作区及内嵌 MuseScore 4 默认按页宽自动缩放。',
    'Fixed mixed CJK stroke weights on Windows Material 3 buttons by pinning NotoSansSC + Microsoft YaHei UI fallback across all button/text themes, repairing static NotoSansSC TTF weight metadata, enabling full zh_CN Flutter localizations, and adding regression tests; refined work-area initial sizing and embedded MuseScore 4 page-width auto-zoom.',
  ),
  _ReleaseEntry(
    'V0.1.0',
    '丝竹雅韵（Graceful Melody）首个公开开源版本（GNU GPL v3.0）：'
        '支持印刷/扫描/手写/简谱离线 OMR 电子化（HOMR ONNX + Audiveris 5.11 + Rust 图像预检）、'
        '交响总谱拆分谱与分谱合总谱、无损高低音/中音谱号互转与局部小节移调、五线谱↔简谱双向引擎与多国乐理记号词典；'
        '通过 Windows 原生 Win32 宿主无边框内嵌便携版 MuseScore 4.7.8（含管弦乐音源），支持暖象牙纸面主题改造、顶部冗余栏裁切与保存自动双向热同步至 Rust 乐理校验；'
        '内置全字重 NotoSansSC 字体、中英双语切换、GitHub Releases 正式版/测试版仓库更新通道及商业级双语安装/卸载向导。',
    'Initial public open-source release (GNU GPL v3.0) of Graceful Melody (丝竹雅韵): '
        'offline print/scan/handwritten/Jianpu OMR (HOMR ONNX + Audiveris 5.11 + Rust image pre-check), '
        'orchestral full-score splitting & part merging, lossless clef conversion & range transposition, '
        'Staff ↔ Jianpu engine, and multilingual orchestral markings dictionary; '
        'single-window borderless Win32-embedded MuseScore 4.7.8 with Urtext paper theme, toggleable menu cropping, '
        'and bidirectional live hot-sync with Rust theory validation; '
        'bundled NotoSansSC multi-weight fonts, ZH/EN UI, GitHub Releases stable/beta updater, and bilingual Windows installer.',
  ),
];

/// About & GitHub Releases Update workspace modeled after 点睛梦笔's clean two-column architectural layout.
class AboutWorkspace extends StatelessWidget {
  const AboutWorkspace({super.key, required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final upd = vm.updateInfo;

    return Container(
      color: UrtextColors.shellBg,
      padding: const EdgeInsets.all(18),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Left Column (flex 6): Brand Hero + Release History & GitHub Updater + GPLv3 License
          Expanded(
            flex: 6,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // 1. Hero Identity Card
                _AboutCard(
                  child: Stack(
                    children: [
                      Positioned(
                        right: -18,
                        top: -28,
                        child: Icon(
                          Icons.history_edu_outlined,
                          size: 168,
                          color: UrtextColors.accent.withValues(alpha: 0.06),
                        ),
                      ),
                      Row(
                        children: [
                          ClipRRect(
                            borderRadius: BorderRadius.circular(24),
                            child: Image.asset(
                              'assets/brand/app_logo.png',
                              width: 118,
                              height: 118,
                              fit: BoxFit.cover,
                              errorBuilder: (_, _, _) => Container(
                                width: 118,
                                height: 118,
                                color: UrtextColors.accentSoft,
                                child: const Icon(Icons.music_note, size: 52, color: UrtextColors.accent),
                              ),
                            ),
                          ),
                          const SizedBox(width: 24),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Text(
                                  s.t('丝竹雅韵 · Graceful Melody', 'Graceful Melody · 丝竹雅韵'),
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 24,
                                    fontWeight: FontWeight.w700,
                                    letterSpacing: -0.3,
                                    color: UrtextColors.ink,
                                  ),
                                ),
                                const SizedBox(height: 6),
                                Text(
                                  s.t('by 苏晚颜  ·  灵感源自《燕云十六声》丝竹雅韵', 'by Su Wanyan  ·  Inspired by Where Winds Meet'),
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 13.5,
                                    color: UrtextColors.ink,
                                  ),
                                ),
                                const SizedBox(height: 12),
                                const SizedBox(
                                  width: 72,
                                  child: Divider(height: 1, thickness: 1.5, color: UrtextColors.accent),
                                ),
                                const SizedBox(height: 11),
                                Wrap(
                                  spacing: 14,
                                  runSpacing: 4,
                                  crossAxisAlignment: WrapCrossAlignment.center,
                                  children: [
                                    Text(
                                      s.t('工作台 V0.1.3 · 引擎 ${vm.engineVersion ?? '—'}',
                                          'Workbench V0.1.3 · Engine ${vm.engineVersion ?? '—'}'),
                                      style: const TextStyle(fontSize: 12.5, color: UrtextColors.inkMuted),
                                    ),
                                    InkWell(
                                      onTap: () => _openUrl('https://github.com/swy2018/graceful-melody'),
                                      child: const Text(
                                        'GitHub · swy2018/graceful-melody',
                                        style: TextStyle(
                                          fontSize: 12.5,
                                          color: UrtextColors.accent,
                                          decoration: TextDecoration.underline,
                                          fontWeight: FontWeight.w500,
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  s.t(
                                    '面向交响乐团与演奏者的离线 OMR、总分谱拆合与单窗内嵌 MuseScore 4 桌面工作台',
                                    'Offline Orchestral OMR, Part Split/Merge & Single-Window Embedded MuseScore 4 Workstation',
                                  ),
                                  maxLines: 2,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 12.5,
                                    color: UrtextColors.accent,
                                    fontWeight: FontWeight.w500,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),

                const SizedBox(height: 12),

                // 2. Release History & GitHub Repository Auto-Updater Card
                Expanded(
                  flex: upd == null ? 6 : 7,
                  child: _AboutCard(
                    child: SingleChildScrollView(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Wrap(
                            spacing: 8,
                            runSpacing: 6,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            children: [
                              Text(
                                s.t('更新日志与仓库更新', 'Release History & Updates'),
                                style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700),
                              ),
                              PopupMenuButton<String>(
                                tooltip: s.t('更新通道：测试版可能包含尚未发现的问题', 'Update channel: Beta includes prereleases'),
                                enabled: !vm.checkingUpdate && !vm.downloadingUpdate,
                                initialValue: vm.updateChannel,
                                onSelected: vm.setUpdateChannel,
                                itemBuilder: (_) => [
                                  PopupMenuItem(
                                    value: 'stable',
                                    child: Text(s.t('正式版', 'Stable')),
                                  ),
                                  PopupMenuItem(
                                    value: 'beta',
                                    child: Text(s.t('测试版（含正式版）', 'Beta (incl. Stable)')),
                                  ),
                                ],
                                child: Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                                  decoration: BoxDecoration(
                                    color: UrtextColors.paperBg,
                                    borderRadius: BorderRadius.circular(5),
                                    border: Border.all(color: UrtextColors.borderStrong),
                                  ),
                                  child: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      Text(
                                        vm.updateChannel == 'beta'
                                            ? s.t('测试版', 'Beta')
                                            : s.t('正式版', 'Stable'),
                                        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
                                      ),
                                      const SizedBox(width: 3),
                                      const Icon(Icons.arrow_drop_down, size: 16),
                                    ],
                                  ),
                                ),
                              ),
                              OutlinedButton.icon(
                                onPressed: (vm.checkingUpdate || vm.downloadingUpdate)
                                    ? null
                                    : vm.checkForUpdates,
                                icon: vm.checkingUpdate
                                    ? const SizedBox(
                                        width: 14,
                                        height: 14,
                                        child: CircularProgressIndicator(strokeWidth: 2),
                                      )
                                    : const Icon(Icons.refresh_outlined, size: 15),
                                label: Text(
                                  vm.checkingUpdate
                                      ? s.t('正在检查', 'Checking...')
                                      : s.t('检查更新', 'Check Updates'),
                                ),
                              ),
                              OutlinedButton.icon(
                                onPressed: () => _openUrl('https://github.com/swy2018/graceful-melody/releases'),
                                icon: const Icon(Icons.open_in_new_rounded, size: 14),
                                label: Text(s.t('发布页', 'Releases')),
                              ),
                            ],
                          ),

                          // Inline GitHub Update Check Result Strip
                          if (upd != null) ...[
                            const SizedBox(height: 10),
                            _UpdateStatusBanner(vm: vm, info: upd),
                          ],

                          const SizedBox(height: 12),
                          const Divider(height: 1),
                          const SizedBox(height: 10),
                          ListView.separated(
                            shrinkWrap: true,
                            physics: const NeverScrollableScrollPhysics(),
                            itemCount: _releaseHistory.length,
                            separatorBuilder: (_, _) => const SizedBox(height: 10),
                            itemBuilder: (_, idx) {
                              final item = _releaseHistory[idx];
                              return Row(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  SizedBox(
                                    width: 72,
                                    child: Text(
                                      item.version,
                                      style: const TextStyle(
                                        fontSize: 13,
                                        fontFamily: 'Consolas',
                                        fontWeight: FontWeight.w700,
                                        color: UrtextColors.accent,
                                      ),
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: Text(
                                      s.isZh ? item.zhDesc : item.enDesc,
                                      style: const TextStyle(
                                        fontSize: 12.5,
                                        color: UrtextColors.ink,
                                        height: 1.55,
                                      ),
                                    ),
                                  ),
                                ],
                              );
                            },
                          ),
                        ],
                      ),
                    ),
                  ),
                ),

                const SizedBox(height: 12),

                // 3. Open-Source License & Usage Notice Card
                Expanded(
                  flex: 4,
                  child: _AboutCard(
                    child: SingleChildScrollView(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            s.t('开源协议与使用说明', 'Open-Source License & Notice'),
                            style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700),
                          ),
                          const SizedBox(height: 10),
                          const Divider(height: 1),
                          const SizedBox(height: 10),
                          const Text(
                            'GNU General Public License v3.0',
                            style: TextStyle(
                              fontSize: 13,
                              color: UrtextColors.accent,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 6),
                          Text(
                            s.t(
                              '本软件以 GNU GPL v3.0 开源发布（与内置 MuseScore Studio 4 保持相同开源协议），允许在遵守协议的前提下自由使用、研究、修改与再分发；衍生版本须保留相同的开源权利与协议说明。',
                              'Released under GNU GPL v3.0 (matching the bundled MuseScore Studio 4 license). You may use, study, modify, and redistribute this software under GPL v3.0 terms.',
                            ),
                            style: const TextStyle(fontSize: 12.5, color: UrtextColors.inkMuted, height: 1.55),
                          ),
                          const SizedBox(height: 6),
                          Text(
                            s.t(
                              '本地识谱、拆合谱、移调换谱号及内嵌精修在本机完成。使用云端识谱会将所选谱面发送至指定服务。检查更新会连接 GitHub。',
                              'Local recognition, part editing and transposition run on your computer. Cloud recognition sends selected pages to the configured service. Update checks connect to GitHub.',
                            ),
                            style: const TextStyle(fontSize: 12.5, color: UrtextColors.inkMuted, height: 1.55),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),

          const SizedBox(width: 14),

          // Right Column (flex 4): Feature Overview Card (mirroring 点睛梦笔 right column)
          Expanded(
            flex: 4,
            child: _AboutCard(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.t('功能概览', 'Feature Overview'),
                    style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 10),
                  const Divider(height: 1),
                  const SizedBox(height: 6),
                  Expanded(
                    child: ListView(
                      children: [
                        _AboutFeatureRow(
                          icon: Icons.queue_music_outlined,
                          title: s.t('单窗一体精修（内置 MuseScore 4）', 'Single-Window Embedded MuseScore 4'),
                          desc: s.t(
                            '无需单独启动外部 MS4。中央画布直接无边框内嵌 MuseScore 4.7.8 与管弦乐音源，支持点谱改音、拖拽弓法连线与空格键跟谱试听，Ctrl+S 保存自动热同步至 Rust 校验。',
                            'Borderless MuseScore 4.7.8 embedded directly in the center stage with SoundFont playback, WYSIWYG engraving, and automatic Ctrl+S hot-sync to the Rust validator.',
                          ),
                        ),
                        _AboutFeatureRow(
                          icon: Icons.document_scanner_outlined,
                          title: s.t('离线 OMR 电子化识谱', 'Offline OMR Digitization'),
                          desc: s.t(
                            '内置 HOMR ONNX、Audiveris 5.11、双引擎交叉校对与简谱拍照识别；Rust 原生图像预检自动评估倾斜与谱行，OCR 补回方框排练号与德法意术语。',
                            'Combines HOMR ONNX, Audiveris 5.11, dual-engine cross-check, and Jianpu photo OMR with Rust skew/staff analysis and multilingual marking OCR.',
                          ),
                        ),
                        _AboutFeatureRow(
                          icon: Icons.call_split_outlined,
                          title: s.t('总谱拆分谱 / 分谱合总谱', 'Orchestral Part Split & Merge'),
                          desc: s.t(
                            '拆谱自动同步全局排练号、速度与变拍，支持智能多小节休止合并与 div. / a 2 分声部；合谱严格校验小节对齐并按标准交响乐团声部顺序排列分组。',
                            'Propagates rehearsal marks, tempo, and meter changes with smart multi-measure rests and divisi splitting; merges parts in standard orchestral score order.',
                          ),
                        ),
                        _AboutFeatureRow(
                          icon: Icons.swap_vert_rounded,
                          title: s.t('谱号转换与区间移调', 'Clef Changes & Range Transposition'),
                          desc: s.t(
                            '支持高音 G2 / 中音 C3 / 低音 F4 / 次中音 C4 / 8va / 8vb 互转及小节区间移调。移调后请核对人工泛音与等音拼写。',
                            'Convert between Treble, Alto, Bass, Tenor, and 8va/8vb clefs or transpose specific measure ranges and review harmonics and enharmonic spelling.',
                          ),
                        ),
                        _AboutFeatureRow(
                          icon: Icons.menu_book_outlined,
                          title: s.t('简谱互转与个人手写符号库', 'Jianpu Engine & Custom Symbols'),
                          desc: s.t(
                            '支持五线谱与首调/固定调简谱矢量双向转换，内置德/法/意/俄多国交响记号对照库，可录入乐团手写专有缩写自动归一。',
                            'Bidirectional Staff ↔ Jianpu (Movable/Fixed Do) conversion plus a multilingual DE/FR/IT/RU marking reference and custom handwritten symbol mapper.',
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _UpdateStatusBanner extends StatelessWidget {
  const _UpdateStatusBanner({required this.vm, required this.info});
  final WorkbenchViewModel vm;
  final Map<String, dynamic> info;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final hasNew = info['update_available'] == true;
    final current = vm.engineVersion ?? '—';
    final latest = (info['latest_version'] ?? '—').toString();
    final assetUrl = info['asset_url']?.toString();
    final assetName = info['asset_name']?.toString();
    final shaUrl = info['sha256_url']?.toString();
    final releaseUrl = (info['release_url'] ?? 'https://github.com/swy2018/graceful-melody/releases').toString();
    final assetSize = (info['asset_size'] as num?)?.toInt() ?? 0;
    final sizeMb = assetSize / (1024 * 1024);
    final prog = vm.updateDownloadProgress;
    final progState = (prog?['state'] ?? '').toString();
    final isActiveDl = vm.downloadingUpdate || progState == 'downloading' || progState == 'verifying';
    final dlBytes = (prog?['downloaded_bytes'] as num?)?.toDouble() ?? 0;
    final totBytes = (prog?['total_bytes'] as num?)?.toDouble() ?? assetSize.toDouble();
    final pct = ((prog?['percent'] as num?)?.toDouble() ?? 0).clamp(0.0, 100.0);
    final speedMbps = ((prog?['speed_bps'] as num?)?.toDouble() ?? 0) / (1024 * 1024);
    final etaSec = (prog?['eta_seconds'] as num?)?.toInt();

    String fmtEta(int? sec) {
      if (sec == null || sec <= 0) return '';
      if (sec >= 60) {
        final m = sec ~/ 60;
        final rem = sec % 60;
        return s.t(' · 剩余 $m分${rem.toString().padLeft(2, '0')}秒', ' · ETA ${m}m ${rem}s');
      }
      return s.t(' · 剩余 $sec秒', ' · ETA ${sec}s');
    }

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      decoration: BoxDecoration(
        color: hasNew ? UrtextColors.accentSoft : UrtextColors.okSoft,
        borderRadius: BorderRadius.circular(5),
        border: Border.all(
          color: hasNew ? UrtextColors.accentBorder : const Color(0xFFC2DEC9),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                hasNew ? Icons.system_update_alt_rounded : Icons.check_circle_outline,
                size: 16,
                color: hasNew ? UrtextColors.accent : UrtextColors.ok,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  hasNew
                      ? s.t(
                          '发现新版本 V$latest${sizeMb > 1 ? '（${sizeMb.toStringAsFixed(1)} MB）' : ''}',
                          'New release V$latest available${sizeMb > 1 ? ' (${sizeMb.toStringAsFixed(1)} MB)' : ''} from GitHub Releases',
                        )
                      : s.t(
                          '当前 V$current · 通道最新 V$latest',
                          'Current V$current · Latest V$latest',
                        ),
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                    color: hasNew ? UrtextColors.accent : UrtextColors.ok,
                  ),
                ),
              ),
              if (hasNew && assetUrl != null && assetName != null && shaUrl == '$assetUrl.sha256') ...[
                const SizedBox(width: 8),
                if (isActiveDl)
                  OutlinedButton(
                    onPressed: vm.startingUpdate ? null : vm.cancelUpdateDownload,
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                      minimumSize: const Size(0, 28),
                    ),
                    child: Text(s.t('取消下载', 'Cancel'), style: const TextStyle(fontSize: 11.5)),
                  )
                else
                  ElevatedButton.icon(
                    onPressed: () => vm.downloadAndLaunchUpdate(
                      assetUrl: assetUrl,
                      assetName: assetName,
                      sha256Url: shaUrl,
                      expectedSize: assetSize,
                    ),
                    style: ElevatedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                      minimumSize: const Size(0, 30),
                    ),
                    icon: const Icon(Icons.download_rounded, size: 14),
                    label: Text(
                      s.t('下载并安装', 'Download & Install'),
                      style: const TextStyle(fontSize: 11.5),
                    ),
                  ),
              ] else if (hasNew) ...[
                const SizedBox(width: 8),
                OutlinedButton(
                  onPressed: () => _openUrl(releaseUrl),
                  child: Text(s.t('去下载页', 'Open Release')),
                ),
              ],
            ],
          ),
          if (isActiveDl) ...[
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: progState == 'verifying' ? null : (totBytes > 0 ? pct / 100.0 : null),
                minHeight: 6,
                backgroundColor: UrtextColors.accentBorder,
                valueColor: const AlwaysStoppedAnimation<Color>(UrtextColors.accent),
              ),
            ),
            const SizedBox(height: 5),
            Text(
              progState == 'verifying'
                  ? s.t('下载完成，正在校验 SHA-256 并启动安装程序…', 'Verifying SHA-256 checksum & launching installer...')
                  : '${pct.toStringAsFixed(1)}%  ·  ${(dlBytes / (1024 * 1024)).toStringAsFixed(1)} / ${(totBytes / (1024 * 1024)).toStringAsFixed(1)} MB'
                      '${speedMbps > 0.01 ? '  ·  ${speedMbps.toStringAsFixed(1)} MB/s' : ''}${fmtEta(etaSec)}',
              style: const TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w500,
                color: UrtextColors.accent,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _AboutCard extends StatelessWidget {
  const _AboutCard({required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: UrtextColors.panelBg,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: UrtextColors.borderStrong),
      ),
      child: child,
    );
  }
}

class _AboutFeatureRow extends StatelessWidget {
  const _AboutFeatureRow({
    required this.icon,
    required this.title,
    required this.desc,
  });
  final IconData icon;
  final String title;
  final String desc;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 9),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Icon(icon, size: 20, color: UrtextColors.accent),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 4),
                Text(
                  desc,
                  style: const TextStyle(
                    fontSize: 12,
                    color: UrtextColors.inkMuted,
                    height: 1.5,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

void _openUrl(String url) {
  if (Platform.isWindows) {
    Process.start('cmd', ['/c', 'start', '', url], runInShell: false);
  }
}

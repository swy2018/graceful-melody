import 'package:flutter/material.dart';

import '../../../core/l10n/app_strings.dart';
import '../../../core/theme/urtext_theme.dart';
import '../view_models/workbench_view_model.dart';
import 'score_file_dialogs.dart';
import 'about_workspace.dart';
import 'editor_workspace.dart';
import 'jianpu_symbols_workspaces.dart';
import 'omr_workspace.dart';
import 'split_merge_workspace.dart';

/// Main desktop chrome implementing Scheme A (Henle Urtext Archival Paper & Violin Burgundy).
class WorkbenchShell extends StatefulWidget {
  const WorkbenchShell({super.key, required this.vm});

  final WorkbenchViewModel vm;

  @override
  State<WorkbenchShell> createState() => _WorkbenchShellState();
}

class _WorkbenchShellState extends State<WorkbenchShell> {
  bool _closeDialogOpen = false;

  WorkbenchViewModel get vm => widget.vm;

  @override
  void initState() {
    super.initState();
    vm.onClosePromptRequested = _handleClosePromptRequested;
  }

  @override
  void didUpdateWidget(covariant WorkbenchShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.vm != widget.vm) {
      oldWidget.vm.onClosePromptRequested = null;
      widget.vm.onClosePromptRequested = _handleClosePromptRequested;
    }
  }

  @override
  void dispose() {
    if (vm.onClosePromptRequested == _handleClosePromptRequested) {
      vm.onClosePromptRequested = null;
    }
    super.dispose();
  }

  Future<void> _handleClosePromptRequested() async {
    if (!mounted || _closeDialogOpen) return;
    _closeDialogOpen = true;
    vm.setEmbeddedMs4TemporarilyHidden(true);
    final s = vm.s;
    final choice = await showDialog<String>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        backgroundColor: UrtextColors.paperBg,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: const BorderSide(color: UrtextColors.border),
        ),
        title: Text(
          s.t('保存乐谱修改？', 'Save Score Changes?'),
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: UrtextColors.ink),
        ),
        content: Text(
          s.t(
            '内置 MuseScore 4 中存在尚未保存的乐谱修改，退出前是否先保存并同步到当前工程？',
            'You have unsaved edits in built-in MuseScore 4. Save and sync before exiting?',
          ),
          style: const TextStyle(fontSize: 13, height: 1.5, color: UrtextColors.inkMuted),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop('cancel'),
            child: Text(s.t('取消', 'Cancel')),
          ),
          OutlinedButton(
            onPressed: () => Navigator.of(ctx).pop('discard'),
            child: Text(s.t('不保存退出', 'Discard & Exit')),
          ),
          ElevatedButton(
            onPressed: () => Navigator.of(ctx).pop('save'),
            child: Text(s.t('保存并退出', 'Save & Exit')),
          ),
        ],
      ),
    );
    if (!mounted) return;
    vm.setEmbeddedMs4TemporarilyHidden(false);
    try {
      if (choice == 'save') {
        await vm.saveAndConfirmExit();
      } else if (choice == 'discard') {
        await vm.confirmExitWithoutSaving();
      } else {
        vm.restoreMs4OverlayAfterDialog();
      }
    } finally {
      _closeDialogOpen = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: vm,
      builder: (context, _) {
        final s = vm.s;
        return Scaffold(
          backgroundColor: UrtextColors.shellBg,
          body: Column(
            children: [
              _TopHeaderBar(vm: vm),
              if (vm.errorMessage != null || vm.statusToast != null)
                _NotificationStrip(vm: vm),
              Expanded(
                child: Row(
                  children: [
                    _LeftSlimRail(vm: vm),
                    Expanded(
                      child: Stack(
                        children: [
                          _buildActiveWorkspace(),
                          if (vm.initializing || vm.busy)
                            _BusyBanner(
                              message: vm.initializing ? s.bootingMsg : vm.busyMessage,
                            ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              _BottomStatusBar(vm: vm),
            ],
          ),
        );
      },
    );
  }

  Widget _buildActiveWorkspace() {
    switch (vm.tab) {
      case WorkspaceTab.omr:
        return OmrWorkspace(vm: vm);
      case WorkspaceTab.splitMerge:
        return SplitMergeWorkspace(vm: vm);
      case WorkspaceTab.editor:
        return EditorWorkspace(vm: vm);
      case WorkspaceTab.jianpu:
        return JianpuWorkspace(vm: vm);
      case WorkspaceTab.symbols:
        return SymbolsWorkspace(vm: vm);
      case WorkspaceTab.about:
        return AboutWorkspace(vm: vm);
    }
  }
}

class _TopHeaderBar extends StatelessWidget {
  const _TopHeaderBar({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final doc = vm.doc;
    final firstPart = (doc != null && doc.parts.isNotEmpty) ? doc.parts.first : null;
    final compact = MediaQuery.sizeOf(context).width < 1440;
    return Container(
      height: 44,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      decoration: const BoxDecoration(
        color: UrtextColors.titleBar,
        border: Border(bottom: BorderSide(color: UrtextColors.titleBorder)),
      ),
      child: Row(
        children: [
          ClipRRect(
            borderRadius: BorderRadius.circular(5),
            child: Image.asset(
              'assets/brand/app_logo.png',
              width: 24,
              height: 24,
              fit: BoxFit.cover,
              errorBuilder: (_, _, _) =>
                  const Icon(Icons.music_note_rounded, color: Color(0xFFD49A6A), size: 19),
            ),
          ),
          const SizedBox(width: 8),
          Text(
            s.appTitle,
            style: const TextStyle(
              color: Color(0xFFF5F2EB),
              fontSize: 13.5,
              fontWeight: FontWeight.w500,
              letterSpacing: 0.4,
            ),
          ),
          const SizedBox(width: 12),
          Container(width: 1, height: 18, color: const Color(0xFF2F343D)),
          const SizedBox(width: 12),
          Flexible(
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Flexible(
                  child: Text(
                    doc?.filename ?? s.noScoreLoaded,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(color: Color(0xFFECE8DE), fontSize: 12),
                  ),
                ),
                if (!compact && firstPart != null) ...[
                  const SizedBox(width: 8),
                  _DarkTag('${firstPart.keyName.split(' / ').first} · ${firstPart.timeSig}'),
                ],
                if (!compact && doc != null) ...[
                  const SizedBox(width: 6),
                  _DarkTag('${doc.measureCount} ${s.barsUnit}'),
                ],
              ],
            ),
          ),
          const Spacer(),
          if (compact)
            PopupMenuButton<WorkspaceTab>(
              key: const Key('workspace_menu'),
              tooltip: s.t('切换工作区', 'Switch workspace'),
              icon: const Icon(Icons.view_quilt_outlined, color: Color(0xFFE8E4DA)),
              onSelected: vm.selectTab,
              itemBuilder: (_) => [
                PopupMenuItem(value: WorkspaceTab.omr, child: Text(s.tabOmr)),
                PopupMenuItem(value: WorkspaceTab.splitMerge, child: Text(s.tabSplitMerge)),
                PopupMenuItem(value: WorkspaceTab.editor, child: Text(s.tabEditor)),
                PopupMenuItem(value: WorkspaceTab.jianpu, child: Text(s.tabJianpu)),
              ],
            )
          else
            Container(
            padding: const EdgeInsets.all(3),
            decoration: BoxDecoration(
              color: const Color(0xFF21252B),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: const Color(0xFF2E333B)),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                _HeaderTab(s.tabOmr, WorkspaceTab.omr, vm),
                _HeaderTab(s.tabSplitMerge, WorkspaceTab.splitMerge, vm),
                _HeaderTab(s.tabEditor, WorkspaceTab.editor, vm),
                _HeaderTab(s.tabJianpu, WorkspaceTab.jianpu, vm),
              ],
            ),
          ),
          const Spacer(),
          // Bilingual toggle pill (ZH default / EN)
          _LangSwitchPill(vm: vm),
          const SizedBox(width: 8),
          OutlinedButton.icon(
            onPressed: vm.busy ? null : () async {
              final res = await vm.pickInputs(
                allowedExtensions: ['mscz', 'musicxml', 'xml', 'mxl'],
              );
              final path = res?.files.single.path;
              if (path != null) {
                await vm.openMusicXmlFile(path);
              }
            },
            style: OutlinedButton.styleFrom(
              foregroundColor: const Color(0xFFE8E4DA),
              backgroundColor: const Color(0xFF232830),
              side: const BorderSide(color: Color(0xFF353B45)),
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              minimumSize: const Size(0, 30),
            ),
            icon: const Icon(Icons.folder_open_outlined, size: 14),
            label: Text(
              s.openScore,
              style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w500),
            ),
          ),
          const SizedBox(width: 8),
          ElevatedButton.icon(
            onPressed: doc == null || vm.busy
                ? null
                : () async {
                    final save = await vm.pickOutput(
                      dialogTitle: s.t('导出 MuseScore 4 工程 (.mscz)', 'Export MuseScore 4 Score (.mscz)'),
                      fileName: '${doc.title}.mscz',
                      allowedExtensions: ['mscz'],
                    );
                    if (save != null) {
                      await vm.exportCurrentToMscz(save);
                    }
                  },
            style: ElevatedButton.styleFrom(
              backgroundColor: UrtextColors.accent,
              foregroundColor: UrtextColors.paperBg,
              disabledBackgroundColor: const Color(0xFF2B2F37),
              disabledForegroundColor: const Color(0xFF8C9099),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              minimumSize: const Size(0, 30),
            ),
            icon: const Icon(Icons.download_outlined, size: 14),
            label: Text(
              s.exportMscz,
              style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w500),
            ),
          ),
        ],
      ),
    );
  }
}

class _LangSwitchPill extends StatelessWidget {
  const _LangSwitchPill({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final isZh = vm.lang == AppLang.zh;
    return Tooltip(
      message: isZh ? 'Switch to English' : '切换为简体中文',
      child: InkWell(
        key: const Key('lang_switch_pill'),
        onTap: vm.toggleLanguage,
        borderRadius: BorderRadius.circular(5),
        child: Container(
          height: 30,
          padding: const EdgeInsets.symmetric(horizontal: 9),
          decoration: BoxDecoration(
            color: const Color(0xFF232830),
            borderRadius: BorderRadius.circular(5),
            border: Border.all(color: const Color(0xFF353B45)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                '中',
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: isZh ? FontWeight.w700 : FontWeight.w400,
                  color: isZh ? const Color(0xFFF5F2EB) : const Color(0xFF7D828C),
                ),
              ),
              const Text(
                ' / ',
                style: TextStyle(fontSize: 10.5, color: Color(0xFF555B66)),
              ),
              Text(
                'EN',
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: !isZh ? FontWeight.w700 : FontWeight.w400,
                  color: !isZh ? const Color(0xFFF5F2EB) : const Color(0xFF7D828C),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _DarkTag extends StatelessWidget {
  const _DarkTag(this.text);
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(
        color: const Color(0xFF262B32),
        borderRadius: BorderRadius.circular(3),
        border: Border.all(color: const Color(0xFF353B45)),
      ),
      child: Text(
        text,
        style: const TextStyle(color: Color(0xFFC6C0B4), fontSize: 11),
      ),
    );
  }
}

class _HeaderTab extends StatelessWidget {
  const _HeaderTab(this.label, this.target, this.vm);
  final String label;
  final WorkspaceTab target;
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final active = vm.tab == target;
    return InkWell(
      onTap: () => vm.selectTab(target),
      borderRadius: BorderRadius.circular(4),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        decoration: BoxDecoration(
          color: active ? UrtextColors.panelBg : Colors.transparent,
          borderRadius: BorderRadius.circular(4),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: active ? FontWeight.w500 : FontWeight.w400,
            color: active ? UrtextColors.ink : const Color(0xFFA8A399),
          ),
        ),
      ),
    );
  }
}

class _LeftSlimRail extends StatelessWidget {
  const _LeftSlimRail({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    return Container(
      width: 58,
      decoration: const BoxDecoration(
        color: UrtextColors.railBg,
        border: Border(right: BorderSide(color: UrtextColors.titleBorder)),
      ),
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: Column(
        children: [
          _RailBtn(icon: Icons.document_scanner_outlined, label: s.railOmr, tab: WorkspaceTab.omr, vm: vm),
          const SizedBox(height: 6),
          _RailBtn(icon: Icons.call_split_outlined, label: s.railSplit, tab: WorkspaceTab.splitMerge, vm: vm),
          const SizedBox(height: 6),
          _RailBtn(icon: Icons.queue_music_outlined, label: s.railEdit, tab: WorkspaceTab.editor, vm: vm),
          const SizedBox(height: 6),
          _RailBtn(icon: Icons.looks_one_outlined, label: s.railJianpu, tab: WorkspaceTab.jianpu, vm: vm),
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 10),
            child: SizedBox(width: 24, child: Divider(color: Color(0xFF2E333B))),
          ),
          _RailBtn(icon: Icons.menu_book_outlined, label: s.railSymbols, tab: WorkspaceTab.symbols, vm: vm),
          const Spacer(),
          _RailBtn(icon: Icons.info_outline, label: s.railAbout, tab: WorkspaceTab.about, vm: vm),
        ],
      ),
    );
  }
}

class _RailBtn extends StatelessWidget {
  const _RailBtn({
    required this.icon,
    required this.label,
    required this.tab,
    required this.vm,
  });

  final IconData icon;
  final String label;
  final WorkspaceTab tab;
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final active = vm.tab == tab;
    return SizedBox(
      width: 58,
      height: 44,
      child: Stack(
        alignment: Alignment.center,
        children: [
          if (active)
            Positioned(
              left: 0,
              top: 9,
              bottom: 9,
              child: Container(
                width: 3,
                decoration: const BoxDecoration(
                  color: UrtextColors.railAccentBar,
                  borderRadius: BorderRadius.horizontal(right: Radius.circular(2)),
                ),
              ),
            ),
          InkWell(
            onTap: () => vm.selectTab(tab),
            borderRadius: BorderRadius.circular(6),
            child: Container(
              width: 44,
              height: 42,
              decoration: BoxDecoration(
                color: active ? UrtextColors.railActiveBg : Colors.transparent,
                borderRadius: BorderRadius.circular(6),
              ),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(
                    icon,
                    size: 17,
                    color: active ? const Color(0xFFF5F2EB) : UrtextColors.railMuted,
                  ),
                  const SizedBox(height: 2),
                  Text(
                    label,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 9.5,
                      color: active ? const Color(0xFFF5F2EB) : UrtextColors.railMuted,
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

class _NotificationStrip extends StatelessWidget {
  const _NotificationStrip({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final isErr = vm.errorMessage != null;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
      decoration: BoxDecoration(
        color: isErr ? UrtextColors.dangerSoft : UrtextColors.okSoft,
        border: Border(
          bottom: BorderSide(color: isErr ? const Color(0xFFE7B6B2) : const Color(0xFFC2DEC9)),
        ),
      ),
      child: Row(
        children: [
          Icon(
            isErr ? Icons.error_outline : Icons.check_circle_outline,
            size: 15,
            color: isErr ? UrtextColors.danger : UrtextColors.ok,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              isErr ? vm.errorMessage! : vm.statusToast!,
              style: TextStyle(
                fontSize: 12,
                color: isErr ? UrtextColors.danger : UrtextColors.ok,
                fontWeight: FontWeight.w500,
              ),
            ),
          ),
          if (isErr && !vm.health.backendReady && !vm.initializing && vm.doc == null)
            TextButton(
              onPressed: vm.busy ? null : () => vm.initialize(),
              child: Text(vm.s.t('重试启动', 'Retry startup')),
            ),
          InkWell(
            onTap: vm.clearMessages,
            child: const Icon(Icons.close, size: 14, color: UrtextColors.inkMuted),
          ),
        ],
      ),
    );
  }
}

class _BusyBanner extends StatelessWidget {
  const _BusyBanner({required this.message});
  final String message;

  @override
  Widget build(BuildContext context) {
    return Positioned(
      top: 12,
      right: 16,
      child: Material(
        elevation: 3,
        borderRadius: BorderRadius.circular(6),
        color: UrtextColors.titleBar,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: Color(0xFFD49A6A),
                ),
              ),
              const SizedBox(width: 10),
              Text(
                message,
                style: const TextStyle(color: Color(0xFFF5F2EB), fontSize: 12),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _BottomStatusBar extends StatelessWidget {
  const _BottomStatusBar({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final h = vm.health;
    final val = vm.doc?.validation;
    final rustMs = val != null && val.source == 'rust' ? ' (${val.elapsedMs.toStringAsFixed(1)}ms)' : '';
    final ms4Ok = h.musescorePath != null && h.musescorePath!.isNotEmpty;
    return Container(
      height: 28,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      decoration: const BoxDecoration(
        color: UrtextColors.statusBarBg,
        border: Border(top: BorderSide(color: UrtextColors.border)),
      ),
      child: Row(
        children: [
          _StatusDot(ok: h.rustReady),
          const SizedBox(width: 6),
          Flexible(child: Text(
            h.rustReady ? '${s.rustReady}$rustMs' : s.rustMissing,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted),
          )),
          const SizedBox(width: 14),
          _StatusDot(ok: h.backendReady),
          const SizedBox(width: 6),
          Flexible(child: Text(
            h.backendReady
                ? '${s.engineOnline}${h.homrReady ? ' · HOMR' : ''}${h.audiverisReady ? ' · Audiveris' : ''}'
                : s.engineOffline,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted),
          )),
          const SizedBox(width: 12),
          _StatusDot(ok: ms4Ok),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              ms4Ok ? s.ms4BuiltIn : s.ms4Missing,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted),
            ),
          ),
          const SizedBox(width: 12),
          Flexible(child: Text(
            h.handwrittenTier3Ready ? s.tier3Ready : s.editionBadge,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 11,
              color: UrtextColors.accent,
              fontWeight: FontWeight.w500,
            ),
          )),
          if (vm.doc != null) ...[
            const SizedBox(width: 10),
            Text(
              val == null ? s.t('待校验', 'Not checked')
                  : s.t('${val.errorCount} 错误 · ${val.warningCount} 提示',
                      '${val.errorCount} errors · ${val.warningCount} warnings'),
              style: const TextStyle(
                fontSize: 11,
                fontFamily: 'Consolas',
                color: UrtextColors.inkMuted,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _StatusDot extends StatelessWidget {
  const _StatusDot({required this.ok});
  final bool ok;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 7,
      height: 7,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: ok ? UrtextColors.ok : UrtextColors.warn,
      ),
    );
  }
}

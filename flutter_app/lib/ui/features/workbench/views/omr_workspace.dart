import 'dart:io';

import 'package:flutter/material.dart';
import 'package:path/path.dart' as p;

import '../../../core/theme/urtext_theme.dart';
import '../view_models/workbench_view_model.dart';
import 'score_file_dialogs.dart';
import 'jianpu_symbols_workspaces.dart' show confirmJianpuReplacement;

/// OMR digitization workspace supporting printed scores, handwritten orchestral parts, and Jianpu photos.
class OmrWorkspace extends StatefulWidget {
  const OmrWorkspace({super.key, required this.vm});
  final WorkbenchViewModel vm;

  @override
  State<OmrWorkspace> createState() => _OmrWorkspaceState();
}

class _OmrWorkspaceState extends State<OmrWorkspace> {
  String _engine = 'homr';
  final _pagesCtrl = TextEditingController(text: '1');
  final _partCtrl = TextEditingController(text: 'Violin I');
  bool _cleanPencil = false;
  bool _forceSinglePart = false;
  String? _lastFile;

  @override
  void initState() {
    super.initState();
    _lastFile = widget.vm.omrSelectedFile;
  }

  @override
  void didUpdateWidget(covariant OmrWorkspace oldWidget) {
    super.didUpdateWidget(oldWidget);
    final current = widget.vm.omrSelectedFile;
    if (current != _lastFile) {
      _lastFile = current;
      _pagesCtrl.text = '1';
    }
  }
  bool _enrichText = true;

  @override
  void dispose() {
    _pagesCtrl.dispose();
    _partCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final vm = widget.vm;
    final s = vm.s;
    final prep = vm.rustImagePrep;
    final file = vm.omrSelectedFile;
    Widget unavailable() => Text(
          s.t('无法预览，请检查文件是否完整或已被移动。', 'Preview unavailable. Check whether the file is intact or has moved.'),
          style: const TextStyle(color: UrtextColors.inkMuted),
        );

    return Row(
      children: [
        // Left OMR Configuration Panel (320px)
        Material(
          color: UrtextColors.panelBg,
          child: Container(
            width: 320,
            decoration: const BoxDecoration(
              border: Border(right: BorderSide(color: UrtextColors.border)),
            ),
            padding: const EdgeInsets.all(16),
            child: SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    s.omrHeading,
                    style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    s.omrDesc,
                    style: const TextStyle(fontSize: 11.5, color: UrtextColors.inkMuted),
                  ),
                  const SizedBox(height: 14),
                  OutlinedButton.icon(
                    onPressed: vm.busy ? null : () async {
                      final res = await vm.pickInputs(
                        allowedExtensions: ['pdf', 'png', 'jpg', 'jpeg', 'tif', 'tiff', 'webp', 'bmp'],
                      );
                      final path = res?.files.single.path;
                      if (mounted && path != null) {
                        await vm.selectOmrFile(path);
                      }
                    },
                    icon: const Icon(Icons.upload_file_outlined, size: 16),
                    label: Text(
                      file == null ? s.pickScanBtn : p.basename(file),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  if (prep != null) ...[
                    const SizedBox(height: 10),
                    Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: UrtextColors.paperBg,
                        borderRadius: BorderRadius.circular(5),
                        border: Border.all(color: UrtextColors.border),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              Expanded(
                                child: Text(
                                  s.rustImgPrepTitle,
                                  style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w500),
                                ),
                              ),
                              const SizedBox(width: 6),
                              Text(
                                '${prep.elapsedMs.toStringAsFixed(1)} ms',
                                style: const TextStyle(
                                  fontSize: 11,
                                  fontFamily: 'Consolas',
                                  color: UrtextColors.accent,
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 5),
                          Text(
                            s.t(
                              '分辨率 ${prep.width}×${prep.height} · 检出 ${prep.staffBandCount} 个谱行区 · 倾斜角 ${prep.estimatedSkewDeg.toStringAsFixed(1)}°${prep.appliedUnsharp ? ' · 自动锐化增强' : ''}',
                              '${prep.width}×${prep.height} · ${prep.staffBandCount} staff bands · Skew ${prep.estimatedSkewDeg.toStringAsFixed(1)}°${prep.appliedUnsharp ? ' · Unsharp' : ''}',
                            ),
                            style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted),
                          ),
                          if (prep.isBlankOrCover && _engine != 'jianpu') ...[
                            const SizedBox(height: 5),
                            Text(
                              s.t('疑似空白页或封面，请核对原图。', 'Possible blank page or cover. Check the source.'),
                              style: const TextStyle(fontSize: 11.5, color: UrtextColors.ink),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ],
                  const SizedBox(height: 16),
                  Text(
                    s.omrStrategy,
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w500,
                      color: UrtextColors.inkMuted,
                    ),
                  ),
                  const SizedBox(height: 6),
                  DropdownButtonFormField<String>(
                    initialValue: _engine,
                    isExpanded: true,
                    items: [
                      DropdownMenuItem(
                        value: 'homr',
                        child: Text(
                          s.t('HOMR 1.0 ONNX（推荐 · 复杂扫描/多声部）', 'HOMR 1.0 ONNX (Recommended · Complex Scans)'),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      DropdownMenuItem(
                        value: 'audiveris',
                        child: Text(
                          s.t('Audiveris 5.11（清晰单行古典印本）', 'Audiveris 5.11 (Clean Classical Prints)'),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      DropdownMenuItem(
                        value: 'dual',
                        child: Text(
                          s.t('双引擎交叉校对（HOMR + Audiveris）', 'Dual-Engine Cross Check (HOMR + Audiveris)'),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      DropdownMenuItem(
                        value: 'handwritten_tier3',
                        child: Text(
                          vm.health.handwrittenTier3Ready
                              ? s.t('手写分谱（本地模型就绪）', 'Handwritten parts (local model ready)')
                              : s.t('手写分谱（选择同一声部的连续页）', 'Handwritten parts (consecutive pages of one part)'),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      DropdownMenuItem(
                        value: 'jianpu',
                        child: Text(
                          s.t('简谱拍照/PDF OMR 引擎', 'Jianpu Photo / PDF OMR Engine'),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ],
                    onChanged: vm.busy ? null : (v) => setState(() => _engine = v ?? 'homr'),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    enabled: !vm.busy,
                    controller: _pagesCtrl,
                    decoration: InputDecoration(labelText: s.omrPagesLabel),
                    style: const TextStyle(fontSize: 12, fontFamily: 'Consolas'),
                  ),
                  const SizedBox(height: 10),
                  if (_engine == 'jianpu') ...[
                    TextField(
                      key: const ValueKey('scan_part_name'),
                      enabled: !vm.busy,
                      controller: _partCtrl,
                      onChanged: (_) => setState(() {}),
                      decoration: InputDecoration(labelText: s.t('声部名称', 'Part name')),
                      style: const TextStyle(fontSize: 12),
                    ),
                  ],
                  if (_engine != 'jianpu' && _engine != 'handwritten_tier3') ...[
                    CheckboxListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(s.omrCleanPencil, style: const TextStyle(fontSize: 12)),
                      value: _cleanPencil,
                      onChanged: vm.busy ? null : (v) => setState(() => _cleanPencil = v ?? false),
                    ),
                    CheckboxListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(s.omrSinglePart, style: const TextStyle(fontSize: 12)),
                      value: _forceSinglePart,
                      onChanged: vm.busy ? null : (v) => setState(() => _forceSinglePart = v ?? false),
                    ),
                    CheckboxListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(s.omrEnrichText, style: const TextStyle(fontSize: 12)),
                      value: _enrichText,
                      onChanged: vm.busy ? null : (v) => setState(() => _enrichText = v ?? false),
                    ),
                  ],
                  const SizedBox(height: 14),
                  ElevatedButton.icon(
                    onPressed: vm.busy || file == null || (_engine == 'jianpu' && _partCtrl.text.trim().isEmpty)
                        ? null
                        : () async {
                            if (_engine == 'jianpu') {
                              if (!await confirmJianpuReplacement(context, vm) || !mounted) return;
                              await vm.runJianpuPhotoOmr(
                                filePath: file,
                                pages: _pagesCtrl.text.trim(),
                                partName: _partCtrl.text.trim(),
                              );
                            } else {
                              await vm.runStaffOmr(
                                engine: _engine,
                                pages: _pagesCtrl.text.trim(),
                                cleanPencil: _cleanPencil,
                                forceSinglePart: _forceSinglePart,
                                enrichText: _enrichText,
                              );
                            }
                          },
                    icon: const Icon(Icons.play_arrow_rounded, size: 17),
                    label: Text(s.startOmr),
                  ),
                  if (vm.omrSummary.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Container(
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: UrtextColors.okSoft,
                        borderRadius: BorderRadius.circular(5),
                        border: Border.all(color: const Color(0xFFC2DEC9)),
                      ),
                      child: Text(
                        vm.omrSummary,
                        style: const TextStyle(fontSize: 11.5, color: UrtextColors.ok),
                      ),
                    ),
                  ],
                  if (vm.hasCurrentScanResult) ...[
                    const SizedBox(height: 10),
                    OutlinedButton.icon(
                      onPressed: () => vm.selectTab(WorkspaceTab.editor),
                      icon: const Icon(Icons.edit_note_outlined, size: 16),
                      label: Text(s.goEditorProof),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),

        // Right Dual Preview Stage (Original Scan vs Engraved Electronic Result)
        Expanded(
          child: Container(
            color: UrtextColors.matBg,
            padding: const EdgeInsets.all(18),
            child: Row(
              children: [
                Expanded(
                  child: _PreviewBox(
                    title: s.scanPreviewTitle,
                    subtitle: file == null ? s.t('未选择文件', 'No file selected') : p.basename(file),
                    child: file != null &&
                            (file.toLowerCase().endsWith('.png') ||
                                file.toLowerCase().endsWith('.jpg') ||
                                file.toLowerCase().endsWith('.jpeg'))
                        ? (File(file).existsSync()
                            ? Image.file(File(file), fit: BoxFit.contain, errorBuilder: (_, _, _) => unavailable())
                            : unavailable())
                        : (vm.hasCurrentScanResult && vm.fullOriginalScanUrl != null
                            ? Image.network(vm.fullOriginalScanUrl!, fit: BoxFit.contain, errorBuilder: (_, _, _) => unavailable())
                            : Center(
                                child: Text(
                                  s.t('选择 PDF 或乐谱扫描图片后在此显示原稿', 'Select a PDF or scan image to preview here'),
                                  style: const TextStyle(color: UrtextColors.inkFaint),
                                ),
                              )),
                  ),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: _PreviewBox(
                    title: s.engravedPreviewTitle,
                    subtitle: vm.hasCurrentScanResult ? vm.doc!.filename : s.t('等待识别完成', 'Waiting for OMR'),
                    child: vm.hasCurrentScanResult && vm.currentPreviewPngUrl != null
                        ? Image.network(vm.currentPreviewPngUrl!, fit: BoxFit.contain, errorBuilder: (_, _, _) => unavailable())
                        : Center(
                            child: Text(
                              s.t('点击「开始离线 OMR 电子化」后在此对照检验', 'Run Offline OMR to compare the engraved output here'),
                              style: const TextStyle(color: UrtextColors.inkFaint),
                            ),
                          ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _PreviewBox extends StatelessWidget {
  const _PreviewBox({required this.title, required this.subtitle, required this.child});
  final String title;
  final String subtitle;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: UrtextColors.paperBg,
        borderRadius: BorderRadius.circular(5),
        border: Border.all(color: UrtextColors.borderStrong),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: const BoxDecoration(
              color: UrtextColors.panelBg,
              border: Border(bottom: BorderSide(color: UrtextColors.border)),
            ),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Expanded(
                  flex: 3,
                  child: Text(title, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500)),
                ),
                const SizedBox(width: 6),
                Flexible(
                  flex: 2,
                  child: Tooltip(
                    message: subtitle,
                    child: Text(
                      subtitle,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11, color: UrtextColors.inkFaint),
                    ),
                  ),
                ),
              ],
            ),
          ),
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(14),
              child: child,
            ),
          ),
        ],
      ),
    );
  }
}

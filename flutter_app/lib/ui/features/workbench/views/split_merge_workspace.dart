import 'package:flutter/material.dart';
import 'package:path/path.dart' as p;

import '../../../core/theme/urtext_theme.dart';
import '../view_models/workbench_view_model.dart';
import 'score_file_dialogs.dart';

/// Full-score split into orchestral parts & Multi-part merge into orchestral full score.
class SplitMergeWorkspace extends StatefulWidget {
  const SplitMergeWorkspace({super.key, required this.vm});
  final WorkbenchViewModel vm;

  @override
  State<SplitMergeWorkspace> createState() => _SplitMergeWorkspaceState();
}

class _SplitMergeWorkspaceState extends State<SplitMergeWorkspace> {
  SplitMergeDraft get _draft => widget.vm.splitDraft;

  void _changeSplit(VoidCallback change) {
    widget.vm.clearSplitResults();
    setState(change);
  }

  late final _mergeTitleCtrl = TextEditingController(text: _draft.title);

  @override
  void dispose() {
    _mergeTitleCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final vm = widget.vm;
    final s = vm.s;

    return Container(
      color: UrtextColors.shellBg,
      padding: const EdgeInsets.all(20),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Left card: Full Score -> Parts Split
          Expanded(
            child: _PanelCard(
              title: s.splitHeading,
              subtitle: s.splitDesc,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: () async {
                            final res = await vm.pickInputs(
                              allowedExtensions: ['musicxml', 'xml', 'mxl'],
                            );
                            if (mounted && res?.files.single.path != null) {
                              _changeSplit(() => _draft.splitFilePath = res!.files.single.path);
                            }
                          },
                          icon: const Icon(Icons.folder_open_outlined, size: 15),
                          label: Text(
                            _draft.splitFilePath != null
                                ? p.basename(_draft.splitFilePath!)
                                : (vm.doc != null
                                    ? s.t('使用当前打开乐谱：${vm.doc!.filename}', 'Use open score: ${vm.doc!.filename}')
                                    : s.t('选择总谱文件 (.musicxml / .mxl)', 'Select Full Score (.musicxml / .mxl)')),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                      ),
                      if (_draft.splitFilePath != null) ...[
                        const SizedBox(width: 6),
                        IconButton(
                          tooltip: s.t('清除，改用当前乐谱', 'Clear and use open score'),
                          icon: const Icon(Icons.close, size: 16),
                          onPressed: () => _changeSplit(() => _draft.splitFilePath = null),
                        ),
                      ],
                    ],
                  ),
                  const SizedBox(height: 10),
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(s.optMultirest, style: const TextStyle(fontSize: 12.5)),
                    value: _draft.addMultirest,
                    onChanged: (v) => _changeSplit(() => _draft.addMultirest = v ?? true),
                  ),
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(s.optDivisi, style: const TextStyle(fontSize: 12.5)),
                    value: _draft.splitDivisi,
                    onChanged: (v) => _changeSplit(() => _draft.splitDivisi = v ?? false),
                  ),
                  CheckboxListTile(
                    key: const Key('optimize_page_turns'),
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(s.t('重新分页，优先在休止处翻谱', 'Reflow parts and favor rests for page turns'),
                        style: const TextStyle(fontSize: 12.5)),
                    value: _draft.optimizeTurns,
                    onChanged: (v) => _changeSplit(() => _draft.optimizeTurns = v ?? true),
                  ),
                  const SizedBox(height: 10),
                  ElevatedButton.icon(
                    onPressed: vm.busy || (_draft.splitFilePath == null && vm.doc == null)
                        ? null
                        : () => vm.runSplitCurrentScore(
                              customFilePath: _draft.splitFilePath,
                              splitDivisi: _draft.splitDivisi,
                              addMultirest: _draft.addMultirest,
                              optimizePageTurns: _draft.optimizeTurns,
                            ),
                    icon: const Icon(Icons.call_split, size: 16),
                    label: Text(s.runSplitBtn),
                  ),
                  const SizedBox(height: 14),
                  if (vm.splitResults.isNotEmpty) ...[
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(child: Text(
                          s.t('已拆分 ${vm.splitResults.length} 份分谱', 'Generated ${vm.splitResults.length} parts'),
                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
                        )),
                        if (vm.splitZipUrl != null)
                          OutlinedButton.icon(
                            onPressed: () async {
                              final zip = vm.splitZipUrl;
                              final save = await vm.pickOutput(
                                bindScore: false,
                                dialogTitle: s.t('保存全部分谱 ZIP 打包', 'Save All Parts ZIP'),
                                fileName: 'split_parts.zip',
                                allowedExtensions: ['zip'],
                              );
                              if (mounted && save != null && zip != null && zip == vm.splitZipUrl) {
                                await vm.saveFileFromUrl(zip, save);
                              }
                            },
                            icon: const Icon(Icons.archive_outlined, size: 14),
                            label: Text(s.saveZip),
                          ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    Expanded(
                      child: ListView.separated(
                        itemCount: vm.splitResults.length,
                        separatorBuilder: (_, _) => const SizedBox(height: 5),
                        itemBuilder: (_, i) {
                          final item = vm.splitResults[i];
                          return Container(
                            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                            decoration: BoxDecoration(
                              color: UrtextColors.paperBg,
                              borderRadius: BorderRadius.circular(4),
                              border: Border.all(color: UrtextColors.border),
                            ),
                            child: Row(
                              children: [
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        item.partName,
                                        style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500),
                                      ),
                                      Text(
                                        s.t(
                                          '${item.measureCount} 小节 · ${item.multirestGroups} 组多小节休止',
                                          '${item.measureCount} bars · ${item.multirestGroups} multi-rest groups',
                                        ),
                                        style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted),
                                      ),
                                    ],
                                  ),
                                ),
                                OutlinedButton(
                                  onPressed: () async {
                                    final save = await vm.pickOutput(
                                      bindScore: false,
                                      dialogTitle: s.t('保存分谱 ${item.partName}', 'Save Part ${item.partName}'),
                                      fileName: item.filename,
                                      allowedExtensions: ['musicxml'],
                                    );
                                    if (mounted && save != null && vm.splitResults.contains(item)) {
                                      await vm.saveFileFromUrl(item.downloadUrl, save);
                                    }
                                  },
                                  child: Text(s.saveBtn),
                                ),
                              ],
                            ),
                          );
                        },
                      ),
                    ),
                  ] else
                    Expanded(
                      child: Center(
                        child: Text(
                          s.t(
                            '拆分结果将显示在此处，可单独保存或一键打包 ZIP。',
                            'Extracted parts will appear here for individual download or ZIP export.',
                          ),
                          style: const TextStyle(fontSize: 12, color: UrtextColors.inkFaint),
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),

          const SizedBox(width: 18),

          // Right card: Multi-Parts -> Full Score Merge
          Expanded(
            child: _PanelCard(
              title: s.mergeHeading,
              subtitle: s.mergeDesc,
              child: SingleChildScrollView(
                child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Expanded(child: OutlinedButton.icon(
                        onPressed: () async {
                          final res = await vm.pickInputs(
                            allowMultiple: true,
                            allowedExtensions: ['musicxml', 'xml', 'mxl'],
                          );
                          if (mounted && res != null) {
                            setState(() {
                              for (final f in res.files) {
                                if (f.path != null && !_draft.mergeFiles.any((other) => p.equals(other, f.path!))) {
                                  _draft.mergeFiles.add(f.path!);
                                }
                              }
                            });
                          }
                        },
                        icon: const Icon(Icons.playlist_add, size: 16),
                        label: Text(s.addPartsBtn, maxLines: 2, overflow: TextOverflow.ellipsis),
                      )),
                      if (_draft.mergeFiles.isNotEmpty)
                        TextButton(
                          onPressed: () => setState(() => _draft.mergeFiles.clear()),
                          child: Text(s.clearList),
                        ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Container(
                    height: 155,
                    decoration: BoxDecoration(
                      color: UrtextColors.paperBg,
                      borderRadius: BorderRadius.circular(5),
                      border: Border.all(color: UrtextColors.border),
                    ),
                    child: _draft.mergeFiles.isEmpty
                        ? Center(
                            child: Text(
                              s.t(
                                '请至少添加 2 份分谱（如 Violin I + Violin II + Viola）',
                                'Add at least 2 parts (e.g. Violin I + Violin II + Viola)',
                              ),
                              style: const TextStyle(fontSize: 12, color: UrtextColors.inkFaint),
                            ),
                          )
                        : ListView.separated(
                            padding: const EdgeInsets.all(6),
                            itemCount: _draft.mergeFiles.length,
                            separatorBuilder: (_, _) => const Divider(),
                            itemBuilder: (_, i) => ListTile(
                              dense: true,
                              contentPadding: const EdgeInsets.symmetric(horizontal: 6),
                              title: Text(p.basename(_draft.mergeFiles[i]), style: const TextStyle(fontSize: 12)),
                              trailing: IconButton(
                                icon: const Icon(Icons.delete_outline, size: 16),
                                onPressed: () => setState(() => _draft.mergeFiles.removeAt(i)),
                              ),
                            ),
                          ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _mergeTitleCtrl,
                    onChanged: (text) => _draft.title = text,
                    decoration: InputDecoration(labelText: s.mergedTitleLabel),
                    style: const TextStyle(fontSize: 12.5),
                  ),
                  const SizedBox(height: 10),
                  DropdownButtonFormField<String>(
                    initialValue: _draft.scoreMode,
                    isExpanded: true,
                    decoration: InputDecoration(labelText: s.scorePitchMode),
                    items: [
                      DropdownMenuItem(
                        value: 'written',
                        child: Text(s.writtenMode, overflow: TextOverflow.ellipsis),
                      ),
                      DropdownMenuItem(
                        value: 'concert',
                        child: Text(s.concertMode, overflow: TextOverflow.ellipsis),
                      ),
                    ],
                    onChanged: (v) => setState(() => _draft.scoreMode = v ?? 'written'),
                  ),
                  const SizedBox(height: 6),
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(s.optStripCues, style: const TextStyle(fontSize: 12.5)),
                    value: _draft.stripCues,
                    onChanged: (v) => setState(() => _draft.stripCues = v ?? true),
                  ),
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(s.optOrchSort, style: const TextStyle(fontSize: 12.5)),
                    value: _draft.orchestralSort,
                    onChanged: (v) => setState(() => _draft.orchestralSort = v ?? true),
                  ),
                  const SizedBox(height: 12),
                  ElevatedButton.icon(
                    onPressed: vm.busy || _draft.mergeFiles.length < 2
                        ? null
                        : () => vm.runMergeParts(
                              filePaths: List.of(_draft.mergeFiles),
                              title: _mergeTitleCtrl.text.trim(),
                              stripCues: _draft.stripCues,
                              orchestralSort: _draft.orchestralSort,
                              scoreMode: _draft.scoreMode,
                            ),
                    icon: const Icon(Icons.merge_type, size: 17),
                    label: Text(
                      s.t(
                        '校验对齐并合并总谱（已选 ${_draft.mergeFiles.length} 份）',
                        'Validate & Merge Full Score (${_draft.mergeFiles.length} parts)',
                      ),
                    ),
                  ),
                ],
              )),
            ),
          ),
        ],
      ),
    );
  }
}

class _PanelCard extends StatelessWidget {
  const _PanelCard({required this.title, required this.subtitle, required this.child});
  final String title;
  final String subtitle;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: UrtextColors.panelBg,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(6),
        side: const BorderSide(color: UrtextColors.borderStrong),
      ),
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(title, style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700)),
            const SizedBox(height: 5),
            Text(subtitle, style: const TextStyle(fontSize: 11.5, color: UrtextColors.inkMuted)),
            const Padding(padding: EdgeInsets.symmetric(vertical: 12), child: Divider()),
            Expanded(child: child),
          ],
        ),
      ),
    );
  }
}

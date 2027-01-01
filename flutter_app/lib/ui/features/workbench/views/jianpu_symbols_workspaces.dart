import 'package:flutter/material.dart';

import '../../../core/theme/urtext_theme.dart';
import '../view_models/workbench_view_model.dart';
import 'score_file_dialogs.dart';

Future<bool> confirmJianpuReplacement(BuildContext context, WorkbenchViewModel vm) async {
  if (!vm.hasEditedJianpuDraft) return true;
  final s = vm.s;
  final replace = await showDialog<bool>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: Text(s.t('替换当前简谱草稿？', 'Replace the current Jianpu draft?')),
      content: Text(s.t('新结果将替换你改过的简谱、作品名和声部。', 'The new result will replace your edited music, title and part.')),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(dialog, false),
          child: Text(s.t('保留草稿', 'Keep draft')),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(dialog, true),
          child: Text(s.t('替换草稿', 'Replace draft')),
        ),
      ],
    ),
  );
  return replace == true;
}

/// Staff <-> Jianpu bidirectional conversion + Jianpu photo/PDF OMR workspace.
class JianpuWorkspace extends StatefulWidget {
  const JianpuWorkspace({super.key, required this.vm});
  final WorkbenchViewModel vm;

  @override
  State<JianpuWorkspace> createState() => _JianpuWorkspaceState();
}

class _JianpuWorkspaceState extends State<JianpuWorkspace> {
  late final _jpTextCtrl = TextEditingController(text: widget.vm.jianpuText);
  late final _titleCtrl = TextEditingController(text: widget.vm.jianpuTitle);
  late final _partCtrl = TextEditingController(text: widget.vm.jianpuPart);

  void _draftChanged(String _) {
    widget.vm.editJianpuDraft(_jpTextCtrl.text, _titleCtrl.text, _partCtrl.text);
  }

  void _showDraft() {
    if (!mounted || widget.vm.errorMessage != null) return;
    _jpTextCtrl.text = widget.vm.jianpuText;
    _partCtrl.text = widget.vm.jianpuPart;
    _titleCtrl.text = widget.vm.jianpuTitle;
  }

  @override
  void dispose() {
    _jpTextCtrl.dispose();
    _titleCtrl.dispose();
    _partCtrl.dispose();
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
          // Left: Controls & Jianpu Editor
          Container(
            width: 390,
            decoration: BoxDecoration(
              color: UrtextColors.panelBg,
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: UrtextColors.borderStrong),
            ),
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(s.jianpuHeading, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
                const SizedBox(height: 6),
                if ((vm.doc?.parts.length ?? 0) > 1)
                  DropdownButton<String>(
                    key: const Key('jianpu_source_part'),
                    isExpanded: true,
                    value: vm.selectedPartId,
                    items: [
                      for (final part in vm.doc!.parts)
                        DropdownMenuItem(
                          value: part.id,
                          child: Text(part.name, overflow: TextOverflow.ellipsis),
                        ),
                    ],
                    onChanged: vm.busy ? null : (id) {
                      if (id != null) vm.selectPart(id);
                    },
                  )
                else
                  Text(s.jianpuDesc, style: const TextStyle(fontSize: 11.5, color: UrtextColors.inkMuted)),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: ElevatedButton(
                        onPressed: vm.busy || vm.doc == null
                            ? null
                            : () async {
                                if (!await confirmJianpuReplacement(context, vm) || !mounted) return;
                                await vm.convertCurrentToJianpu('movable');
                                _showDraft();
                              },
                        child: Text(s.toMovable),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: vm.busy || vm.doc == null
                            ? null
                            : () async {
                                if (!await confirmJianpuReplacement(context, vm) || !mounted) return;
                                await vm.convertCurrentToJianpu('fixed');
                                _showDraft();
                              },
                        child: Text(s.toFixed),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: vm.busy || _partCtrl.text.trim().isEmpty ? null : () async {
                    final res = await vm.pickInputs(
                      allowedExtensions: ['png', 'jpg', 'jpeg', 'pdf'],
                    );
                    final fp = res?.files.single.path;
                    if (context.mounted && fp != null) {
                      if (!await confirmJianpuReplacement(context, vm) || !mounted) return;
                      await vm.runJianpuPhotoOmr(
                        filePath: fp,
                        pages: '1',
                        partName: _partCtrl.text.trim(),
                      );
                      _showDraft();
                    }
                  },
                  icon: const Icon(Icons.photo_camera_outlined, size: 15),
                  label: Text(s.jianpuPhotoOmr),
                ),
                const Padding(padding: EdgeInsets.symmetric(vertical: 12), child: Divider()),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _titleCtrl,
                        onChanged: _draftChanged,
                        decoration: InputDecoration(labelText: s.t('作品名', 'Work Title')),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: TextField(
                        controller: _partCtrl,
                        onChanged: _draftChanged,
                        decoration: InputDecoration(labelText: s.t('乐器声部', 'Instrument Part')),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Text(
                  s.t('简谱文本（可手动微调后一键生成标准五线谱）', 'Jianpu Text (editable, click below to convert to staff)'),
                  style: const TextStyle(fontSize: 11.5, color: UrtextColors.inkMuted),
                ),
                const SizedBox(height: 6),
                Expanded(
                  child: TextField(
                    controller: _jpTextCtrl,
                        onChanged: _draftChanged,
                    maxLines: null,
                    expands: true,
                    textAlignVertical: TextAlignVertical.top,
                    style: const TextStyle(fontFamily: 'Consolas', fontSize: 12.5, height: 1.5),
                    decoration: const InputDecoration(hintText: '1=D 4/4\n| 5 3 4 5 | ...'),
                  ),
                ),
                const SizedBox(height: 10),
                ElevatedButton.icon(
                  onPressed: vm.busy || _jpTextCtrl.text.trim().isEmpty || _partCtrl.text.trim().isEmpty ? null : () => vm.convertJianpuTextToStaff(
                    text: _jpTextCtrl.text,
                    title: _titleCtrl.text.trim(),
                    partName: _partCtrl.text.trim(),
                  ),
                  icon: const Icon(Icons.music_note, size: 16),
                  label: Text(s.jianpuToStaff),
                ),
              ],
            ),
          ),

          const SizedBox(width: 18),

          // Right: Rendered Jianpu Sheet Preview
          Expanded(
            child: Container(
              decoration: BoxDecoration(
                color: UrtextColors.paperBg,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: UrtextColors.borderStrong),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                    decoration: const BoxDecoration(
                      color: UrtextColors.panelBg,
                      border: Border(bottom: BorderSide(color: UrtextColors.border)),
                    ),
                    child: Text(
                      s.t(
                        '简谱矢量排版预览（${vm.jianpuMode == 'movable' ? '首调 Movable Do' : '固定调 Fixed Do'}）',
                        'Engraved Jianpu Preview (${vm.jianpuMode == 'movable' ? 'Movable Do' : 'Fixed Do'})',
                      ),
                      style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500),
                    ),
                  ),
                  Expanded(
                    child: vm.fullJianpuPngUrl != null
                        ? SingleChildScrollView(
                            padding: const EdgeInsets.all(20),
                            child: Image.network(vm.fullJianpuPngUrl!, fit: BoxFit.contain),
                          )
                        : Center(
                            child: Text(
                              s.t(
                                '点击左侧「当前乐谱 → 首调简谱」即可生成高清排版简谱',
                                'Click "Score → Movable Do" on the left to engrave Jianpu preview',
                              ),
                              style: const TextStyle(color: UrtextColors.inkFaint),
                            ),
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

/// Custom handwritten symbol dictionary & multilingual orchestral marking reference.
class SymbolsWorkspace extends StatefulWidget {
  const SymbolsWorkspace({super.key, required this.vm});
  final WorkbenchViewModel vm;

  @override
  State<SymbolsWorkspace> createState() => _SymbolsWorkspaceState();
}

class _SymbolsWorkspaceState extends State<SymbolsWorkspace> {
  late final _rawCtrl = TextEditingController(text: widget.vm.symbolDraft.raw);
  late final _canonCtrl = TextEditingController(text: widget.vm.symbolDraft.canonical);
  late final _zhCtrl = TextEditingController(text: widget.vm.symbolDraft.meaning);
  late final _originCtrl = TextEditingController(text: widget.vm.symbolDraft.origin);

  void _rememberDraft(String _) {
    widget.vm.symbolDraft = (raw: _rawCtrl.text, canonical: _canonCtrl.text,
        meaning: _zhCtrl.text, origin: _originCtrl.text);
  }

  @override
  void didUpdateWidget(covariant SymbolsWorkspace oldWidget) {
    super.didUpdateWidget(oldWidget);
    final draft = widget.vm.symbolDraft;
    if (_rawCtrl.text != draft.raw) _rawCtrl.text = draft.raw;
    if (_canonCtrl.text != draft.canonical) _canonCtrl.text = draft.canonical;
    if (_zhCtrl.text != draft.meaning) _zhCtrl.text = draft.meaning;
    if (_originCtrl.text != draft.origin) _originCtrl.text = draft.origin;
  }

  @override
  void dispose() {
    _rawCtrl.dispose();
    _canonCtrl.dispose();
    _zhCtrl.dispose();
    _originCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final vm = widget.vm;
    final s = vm.s;
    final multiEntries = vm.multilingualMarkings.entries.toList();

    return Container(
      color: UrtextColors.shellBg,
      padding: const EdgeInsets.all(20),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Left: Add custom symbol + user symbol list
          Container(
            width: 380,
            decoration: BoxDecoration(
              color: UrtextColors.panelBg,
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: UrtextColors.borderStrong),
            ),
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(s.symbolsHeading, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
                const SizedBox(height: 5),
                Text(s.symbolsDesc, style: const TextStyle(fontSize: 11.5, color: UrtextColors.inkMuted)),
                const SizedBox(height: 12),
                TextField(
                  controller: _rawCtrl,
                  onChanged: _rememberDraft,
                  decoration: InputDecoration(
                    labelText: s.t('原稿手写/外语记号（如 get. / с сурдиной）', 'Raw handwritten / regional mark (e.g. get.)'),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _canonCtrl,
                  onChanged: _rememberDraft,
                  decoration: InputDecoration(
                    labelText: s.t('标准 SMuFL / 国际术语（如 div. / con sord.）', 'Canonical SMuFL / term (e.g. div.)'),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _zhCtrl,
                  onChanged: _rememberDraft,
                  decoration: InputDecoration(
                    labelText: s.t('中文演奏释义（如 分奏 / 加弱音器）', 'Performance meaning (e.g. divided / muted)'),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: _originCtrl,
                  onChanged: _rememberDraft,
                  decoration: InputDecoration(
                    labelText: s.t('来源体系（德/法/意/俄/个人习惯）', 'Origin style (DE/FR/IT/RU/Personal)'),
                  ),
                ),
                const SizedBox(height: 10),
                ElevatedButton(
                  onPressed: vm.busy ? null : () async {
                    final raw = _rawCtrl.text;
                    final canonical = _canonCtrl.text;
                    final meaning = _zhCtrl.text;
                    final style = _originCtrl.text;
                    if (raw.trim().isEmpty || canonical.trim().isEmpty) {
                      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
                        content: Text(s.t('请填写原稿记号和标准术语', 'Enter the original and canonical markings')),
                      ));
                      return;
                    }
                    await vm.addCustomSymbol(
                      rawLabel: raw.trim(),
                      canonical: canonical.trim(),
                      zhMeaning: meaning.trim(),
                      originStyle: style.trim(),
                    );
                  },
                  child: Text(s.addSymbolBtn),
                ),
                const Padding(padding: EdgeInsets.symmetric(vertical: 12), child: Divider()),
                Text(
                  s.t('已录入自定义符号 (${vm.customSymbols.length})', 'Saved Custom Symbols (${vm.customSymbols.length})'),
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
                ),
                const SizedBox(height: 6),
                Expanded(
                  child: vm.customSymbols.isEmpty
                      ? Center(
                          child: Text(
                            s.t('暂无自定义条目', 'No custom entries yet'),
                            style: const TextStyle(fontSize: 12, color: UrtextColors.inkFaint),
                          ),
                        )
                      : ListView.separated(
                          itemCount: vm.customSymbols.length,
                          separatorBuilder: (_, _) => const SizedBox(height: 5),
                          itemBuilder: (_, i) {
                            final item = vm.customSymbols[i];
                            return Container(
                              padding: const EdgeInsets.all(8),
                              decoration: BoxDecoration(
                                color: UrtextColors.paperBg,
                                borderRadius: BorderRadius.circular(4),
                                border: Border.all(color: UrtextColors.border),
                              ),
                              child: Text(
                                '${item['raw_label']}  →  ${item['canonical']}（${item['zh_meaning'] ?? ''}）',
                                style: const TextStyle(fontSize: 12),
                              ),
                            );
                          },
                        ),
                ),
              ],
            ),
          ),

          const SizedBox(width: 18),

          // Right: Built-in multilingual orchestral dictionary
          Expanded(
            child: Container(
              decoration: BoxDecoration(
                color: UrtextColors.paperBg,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: UrtextColors.borderStrong),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                    decoration: const BoxDecoration(
                      color: UrtextColors.panelBg,
                      border: Border(bottom: BorderSide(color: UrtextColors.border)),
                    ),
                    child: Text(
                      '${s.builtinDictTitle} (${multiEntries.length})',
                      style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500),
                    ),
                  ),
                  Expanded(
                    child: ListView.separated(
                      padding: const EdgeInsets.all(12),
                      itemCount: multiEntries.length,
                      separatorBuilder: (_, _) => const Divider(),
                      itemBuilder: (_, i) {
                        final entry = multiEntries[i];
                        final info = Map<String, dynamic>.from(entry.value as Map);
                        return Padding(
                          padding: const EdgeInsets.symmetric(vertical: 4),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Wrap(
                                spacing: 12,
                                children: [
                                  Text(
                                    (info['canonical'] ?? entry.key).toString(),
                                    style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13, color: UrtextColors.accent),
                                  ),
                                  Text(
                                    (info['zh'] ?? info['meaning'] ?? '').toString(),
                                    style: const TextStyle(fontSize: 12),
                                  ),
                                ],
                              ),
                              if (info['variants'] is List)
                                Text(
                                  (info['variants'] as List).join(' · '),
                                  style: const TextStyle(fontSize: 12, color: UrtextColors.inkMuted),
                                ),
                            ],
                          ),
                        );
                      },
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

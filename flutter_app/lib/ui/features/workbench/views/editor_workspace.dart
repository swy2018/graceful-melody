import 'package:flutter/material.dart';

import '../../../../domain/models/score_models.dart';
import '../../../core/theme/urtext_theme.dart';
import '../view_models/workbench_view_model.dart';
import 'score_file_dialogs.dart';

/// Scheme A primary 3-pane workbench:
/// Left Outline & Rust Validation | Center Urtext Paper Canvas | Right Clef/Transpose/Measure Inspector.
class EditorWorkspace extends StatefulWidget {
  const EditorWorkspace({super.key, required this.vm});
  final WorkbenchViewModel vm;

  @override
  State<EditorWorkspace> createState() => _EditorWorkspaceState();
}

class _EditorWorkspaceState extends State<EditorWorkspace> {
  late TransformDraft _draft;
  late String _lastMeasure;
  late final TextEditingController _rangeCtrl;
  late final TextEditingController _intervalCtrl;
  late final TextEditingController _measureJumpCtrl;

  @override
  void initState() {
    super.initState();
    _draft = widget.vm.transformDraft;
    _lastMeasure = widget.vm.selectedMeasure;
    _rangeCtrl = TextEditingController(text: _draft.bars);
    _intervalCtrl = TextEditingController(text: _draft.interval);
    _measureJumpCtrl = TextEditingController(text: _lastMeasure);
  }

  @override
  void didUpdateWidget(covariant EditorWorkspace oldWidget) {
    super.didUpdateWidget(oldWidget);
    final vm = widget.vm;
    final newScore = _draft != vm.transformDraft;
    if (newScore) {
      _draft = vm.transformDraft;
      _rangeCtrl.text = _draft.bars;
      _intervalCtrl.text = _draft.interval;
    }
    if (newScore || _lastMeasure != vm.selectedMeasure) {
      _lastMeasure = vm.selectedMeasure;
      _measureJumpCtrl.text = _lastMeasure;
    }
  }

  @override
  void dispose() {
    _rangeCtrl.dispose();
    _intervalCtrl.dispose();
    _measureJumpCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final vm = widget.vm;
    final s = vm.s;
    final doc = vm.doc;

    return Row(
      children: [
        // Left Score Outline Sidebar (252px)
        Container(
          width: 252,
          decoration: const BoxDecoration(
            color: UrtextColors.panelBg,
            border: Border(right: BorderSide(color: UrtextColors.border)),
          ),
          padding: const EdgeInsets.all(13),
          child: SingleChildScrollView(child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _SectionTitle(s.partStructure, doc != null ? '${doc.parts.length} PARTS' : '0'),
              const SizedBox(height: 6),
              if (doc == null || doc.parts.isEmpty)
                Text(
                  s.noScoreHint,
                  style: const TextStyle(fontSize: 12, color: UrtextColors.inkMuted),
                )
              else
                ConstrainedBox(
                  constraints: const BoxConstraints(maxHeight: 165),
                  child: ListView.separated(
                    shrinkWrap: true,
                    itemCount: doc.parts.length,
                    separatorBuilder: (_, _) => const SizedBox(height: 3),
                    itemBuilder: (_, i) {
                      final p = doc.parts[i];
                      final active = p.id == vm.selectedPartId;
                      return InkWell(
                        onTap: () => vm.selectPart(p.id),
                        borderRadius: BorderRadius.circular(5),
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 7),
                          decoration: BoxDecoration(
                            color: active ? UrtextColors.accentSoft : Colors.transparent,
                            borderRadius: BorderRadius.circular(5),
                            border: active ? Border.all(color: UrtextColors.accentBorder) : null,
                          ),
                          child: Row(
                            children: [
                              Expanded(
                                child: Text(
                                  p.name,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 12.5,
                                    fontWeight: active ? FontWeight.w500 : FontWeight.w400,
                                    color: active ? UrtextColors.accent : UrtextColors.inkMuted,
                                  ),
                                ),
                              ),
                              Text(
                                p.clef,
                                style: TextStyle(
                                  fontSize: 11,
                                  fontFamily: 'Consolas',
                                  color: active ? UrtextColors.accent : UrtextColors.inkFaint,
                                ),
                              ),
                            ],
                          ),
                        ),
                      );
                    },
                  ),
                ),
              const SizedBox(height: 14),
              _SectionTitle(
                s.rehearsalJump,
                doc != null && doc.rehearsalMarks.isNotEmpty
                    ? '${doc.rehearsalMarks.first.label} – ${doc.rehearsalMarks.last.label}'
                    : s.measureJump,
              ),
              const SizedBox(height: 6),
              if (doc != null && doc.rehearsalMarks.isNotEmpty)
                Wrap(
                  spacing: 5,
                  runSpacing: 5,
                  children: [
                    for (final rm in doc.rehearsalMarks)
                      _RehearsalChip(
                        label: rm.label,
                        active: vm.selectedMeasure == rm.measure,
                        onTap: () {
                          _measureJumpCtrl.text = rm.measure;
                          vm.loadMeasure(vm.selectedPartId, rm.measure);
                        },
                      ),
                  ],
                ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _measureJumpCtrl,
                      decoration: InputDecoration(hintText: s.enterMeasureHint),
                      style: const TextStyle(fontSize: 12, fontFamily: 'Consolas'),
                      onSubmitted: (v) {
                        if (v.trim().isNotEmpty) {
                          vm.loadMeasure(vm.selectedPartId, v.trim());
                        }
                      },
                    ),
                  ),
                  const SizedBox(width: 6),
                  OutlinedButton(
                    onPressed: () {
                      final m = _measureJumpCtrl.text.trim();
                      if (m.isNotEmpty) vm.loadMeasure(vm.selectedPartId, m);
                    },
                    child: Text(s.jumpBtn),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              if (vm.editLog.isNotEmpty) ...[
                _SectionTitle(s.recentEdits, ''),
                const SizedBox(height: 6),
                for (final rec in vm.editLog.take(3))
                  Container(
                    margin: const EdgeInsets.only(bottom: 4),
                    padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 6),
                    decoration: BoxDecoration(
                      color: UrtextColors.paperBg,
                      borderRadius: BorderRadius.circular(4),
                      border: Border.all(color: UrtextColors.border),
                    ),
                    child: Row(
                      children: [
                        Expanded(
                          child: Text(
                            rec.label,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 11.5),
                          ),
                        ),
                        Text(
                          rec.badge,
                          style: const TextStyle(
                            fontSize: 11,
                            fontFamily: 'Consolas',
                            fontWeight: FontWeight.w500,
                            color: UrtextColors.accent,
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
              const SizedBox(height: 12),
              _RustValidationCard(vm: vm, doc: doc),
            ],
          )),
        ),

        // Center Score Sheet Canvas (Unified Embedded MS4 + Verovio Preview)
        Expanded(
          child: Container(
            color: UrtextColors.matBg,
            child: Column(
              children: [
                _CanvasToolbar(vm: vm),
                Expanded(
                  child: doc == null
                      ? _EmptyScoreState(vm: vm)
                      : _UnifiedScoreStage(vm: vm),
                ),
              ],
            ),
          ),
        ),

        // Right Precision Inspector (326px)
        Container(
          width: 326,
          decoration: const BoxDecoration(
            color: UrtextColors.panelBg,
            border: Border(left: BorderSide(color: UrtextColors.border)),
          ),
          child: Column(
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 12),
                decoration: const BoxDecoration(
                  border: Border(bottom: BorderSide(color: UrtextColors.border)),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        s.inspectorTitle,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      'm.${vm.selectedMeasure} · ${vm.measureDetail?.timeSig ?? '4/4'}',
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontFamily: 'Consolas',
                        fontWeight: FontWeight.w500,
                        color: UrtextColors.accent,
                      ),
                    ),
                  ],
                ),
              ),
              Expanded(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.all(14),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (doc != null && doc.parts.length > 1)
                        Material(
                          type: MaterialType.transparency,
                          child: CheckboxListTile(
                            key: const Key('transform_selected_part'),
                            dense: true,
                            contentPadding: EdgeInsets.zero,
                            value: _draft.selectionOnly,
                            onChanged: vm.busy ? null : (v) => setState(() => _draft.selectionOnly = v ?? false),
                            title: Text(s.t('换谱号和移调仅作用于所选声部', 'Change clef and transpose selected part only')),
                            subtitle: Text(
                              _draft.selectionOnly
                                  ? vm.selectedPartId + ' · ' + doc.parts.where((p) => p.id == vm.selectedPartId)
                                      .map((p) => p.name).join()
                                  : s.t('当前范围为全部声部', 'Current scope is all parts'),
                            ),
                          ),
                        ),
                      // 1. Clef selector grid
                      _FieldLabel(s.targetClefTitle, s.targetClefSub),
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 5,
                        runSpacing: 5,
                        children: [
                          for (final item in [
                            ('treble', s.clefTreble),
                            ('alto', s.clefAlto),
                            ('bass', s.clefBass),
                            ('tenor', s.clefTenor),
                            ('treble_8va', s.clef8va),
                            ('treble_8vb', s.clef8vb),
                          ])
                            _SegChip(
                              label: item.$2,
                              width: 94,
                              active: _draft.clef == item.$1,
                              onTap: () => setState(() => _draft.clef = item.$1),
                            ),
                        ],
                      ),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          for (final shift in [(0, s.origPitch), (1, s.up8va), (-1, s.down8vb)])
                            Expanded(
                              child: Padding(
                                padding: const EdgeInsets.symmetric(horizontal: 2),
                                child: _SegChip(
                                  label: shift.$2,
                                  active: _draft.octave == shift.$1,
                                  onTap: () => setState(() => _draft.octave = shift.$1),
                                ),
                              ),
                            ),
                        ],
                      ),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          Expanded(
                            child: TextField(
                              key: const Key('transform_range'),
                              controller: _rangeCtrl,
                              onChanged: (v) => _draft.bars = v,
                              decoration: InputDecoration(hintText: s.barRangeHint),
                              style: const TextStyle(fontSize: 12, fontFamily: 'Consolas'),
                            ),
                          ),
                          const SizedBox(width: 8),
                          ElevatedButton(
                            onPressed: doc == null || vm.busy
                                ? null
                                : () => vm.applyClefConversion(
                                      targetClef: _draft.clef,
                                      octaveShift: _draft.octave,
                                      measureRange: _rangeCtrl.text.trim(),
                                      onlySelectedPart: doc.parts.length > 1 && _draft.selectionOnly,
                                    ),
                            child: Text(s.applyClef),
                          ),
                        ],
                      ),

                      const Padding(
                        padding: EdgeInsets.symmetric(vertical: 12),
                        child: Divider(),
                      ),

                      // 2. Range / whole-score transposition
                      _FieldLabel(s.transposeTitle, s.transposeSub),
                      const SizedBox(height: 6),
                      Row(
                        children: [
                          Expanded(
                            child: TextField(
                              controller: _intervalCtrl,
                              onChanged: (v) => _draft.interval = v,
                              decoration: InputDecoration(hintText: s.intervalHint),
                              style: const TextStyle(fontSize: 12, fontFamily: 'Consolas'),
                            ),
                          ),
                          const SizedBox(width: 8),
                          ElevatedButton(
                            onPressed: doc == null || vm.busy
                                ? null
                                : () => vm.applyTransposition(
                                      interval: _intervalCtrl.text.trim(),
                                      measureRange: _rangeCtrl.text.trim(),
                                      onlySelectedPart: doc.parts.length > 1 && _draft.selectionOnly,
                                    ),
                            child: Text(s.applyTranspose),
                          ),
                        ],
                      ),
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 5,
                        runSpacing: 5,
                        children: [
                          for (final preset in [
                            ('P8', s.t('+8度', '+8va')),
                            ('-P8', s.t('-8度', '-8vb')),
                            ('M2', s.t('+大二度(Bb)', '+M2 (Bb)')),
                            ('P5', s.t('+纯五度(F)', '+P5 (F)')),
                            ('-m3', s.t('-小三度', '-m3')),
                          ])
                            InkWell(
                              onTap: () => setState(() => _intervalCtrl.text = _draft.interval = preset.$1),
                              child: Container(
                                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                                decoration: BoxDecoration(
                                  color: UrtextColors.paperBg,
                                  borderRadius: BorderRadius.circular(3),
                                  border: Border.all(color: UrtextColors.border),
                                ),
                                child: Text(preset.$2, style: const TextStyle(fontSize: 11)),
                              ),
                            ),
                        ],
                      ),

                      const Padding(
                        padding: EdgeInsets.symmetric(vertical: 12),
                        child: Divider(),
                      ),

                      // 3. Bowing & expression quick insert
                      _FieldLabel(s.quickMarkingsTitle, s.quickMarkingsSub(vm.selectedMeasure)),
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 5,
                        runSpacing: 5,
                        children: [
                          for (final expr in const ['pizz.', 'arco', 'div.', 'unis.', 'rit.', 'a tempo'])
                            OutlinedButton(
                              onPressed: doc == null
                                  ? null
                                  : () => vm.addMarkingToCurrentMeasure(expressionText: expr),
                              style: OutlinedButton.styleFrom(
                                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
                                minimumSize: const Size(0, 28),
                              ),
                              child: Text(expr, style: const TextStyle(fontSize: 11.5)),
                            ),
                          for (final dyn in const ['pp', 'p', 'mp', 'mf', 'f', 'ff'])
                            OutlinedButton(
                              onPressed: doc == null
                                  ? null
                                  : () => vm.addMarkingToCurrentMeasure(dynamicMark: dyn),
                              style: OutlinedButton.styleFrom(
                                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
                                minimumSize: const Size(0, 28),
                              ),
                              child: Text(
                                dyn,
                                style: const TextStyle(fontSize: 11.5, fontStyle: FontStyle.italic),
                              ),
                            ),
                        ],
                      ),

                      const Padding(
                        padding: EdgeInsets.symmetric(vertical: 12),
                        child: Divider(),
                      ),

                      // 4. Measure note sequence table
                      _MeasureNoteTable(vm: vm),

                      const SizedBox(height: 12),
                      Row(
                        children: [
                          Expanded(
                            child: OutlinedButton(
                              onPressed: doc == null || vm.measureDetail?.expectedQuarters == null ? null : vm.autoPadCurrentMeasure,
                              child: Text(s.autoPad),
                            ),
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: OutlinedButton(
                              onPressed: doc == null || vm.measureDetail?.expectedQuarters == null ? null : vm.insertMeasureAfter,
                              child: Text(s.insertBar),
                            ),
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: OutlinedButton(
                              onPressed: doc == null ? null : vm.undoLastEdit,
                              child: Text(s.undo),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 10),
                      OutlinedButton.icon(
                        onPressed: doc == null
                            ? null
                            : () async {
                                final save = await vm.pickOutput(
                                  dialogTitle: s.exportPdf,
                                  fileName: '${doc.title}.pdf',
                                  allowedExtensions: ['pdf'],
                                );
                                if (save != null) {
                                  await vm.exportCurrentToPdf(save, useMs4: false);
                                }
                              },
                        icon: const Icon(Icons.picture_as_pdf_outlined, size: 15),
                        label: Text(s.exportPdf),
                      ),
                      const SizedBox(height: 6),
                      OutlinedButton.icon(
                        onPressed: doc == null
                            ? null
                            : () async {
                                final save = await vm.pickOutput(
                                  dialogTitle: s.exportMs4Pdf,
                                  fileName: '${doc.title}_MS4.pdf',
                                  allowedExtensions: ['pdf'],
                                );
                                if (save != null) {
                                  await vm.exportCurrentToPdf(save, useMs4: true);
                                }
                              },
                        icon: const Icon(Icons.auto_awesome_mosaic_outlined, size: 15),
                        label: Text(s.exportMs4Pdf),
                      ),
                      const SizedBox(height: 6),
                      OutlinedButton.icon(
                        onPressed: doc == null
                            ? null
                            : () async {
                                final save = await vm.pickOutput(
                                  dialogTitle: s.saveMusicXml,
                                  fileName: doc.filename,
                                  allowedExtensions: ['musicxml'],
                                );
                                if (save != null) {
                                  await vm.saveCurrentMusicXml(save);
                                }
                              },
                        icon: const Icon(Icons.save_alt_outlined, size: 15),
                        label: Text(s.saveMusicXml),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _CanvasToolbar extends StatelessWidget {
  const _CanvasToolbar({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final doc = vm.doc;
    final hasScan = vm.fullOriginalScanUrl != null;
    final playing = vm.isPlayingAudio;
    final inMs4 = vm.canvasMode == CanvasViewMode.ms4Interactive;

    return Container(
      constraints: const BoxConstraints(minHeight: 40),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: const BoxDecoration(
        color: UrtextColors.panelBg,
        border: Border(bottom: BorderSide(color: UrtextColors.border)),
      ),
      child: Wrap(
        spacing: 5,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          _ToolToggle(
            label: s.canvasMs4Live,
            active: inMs4,
            onTap: vm.hasBuiltInMs4 ? () => vm.setCanvasMode(CanvasViewMode.ms4Interactive) : null,
          ),
          _ToolToggle(
            label: s.canvasVerovio,
            active: vm.canvasMode == CanvasViewMode.verovioPreview,
            onTap: () => vm.setCanvasMode(CanvasViewMode.verovioPreview),
          ),
          _ToolToggle(
            label: hasScan ? s.compareScan : s.compareScanNeedOmr,
            active: vm.canvasMode == CanvasViewMode.splitCompare,
            onTap: hasScan ? () => vm.setCanvasMode(CanvasViewMode.splitCompare) : null,
          ),
          if (inMs4 && doc != null) ...[
            _ToolToggle(
              label: s.ms4ShowMenu,
              active: vm.showMs4MenuBar,
              onTap: vm.toggleMs4MenuBar,
            ),
            InkWell(
              onTap: vm.ms4Embedded ? vm.saveAndSyncEmbeddedMs4 : null,
              borderRadius: BorderRadius.circular(4),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
                decoration: BoxDecoration(
                  color: UrtextColors.paperBg,
                  borderRadius: BorderRadius.circular(4),
                  border: Border.all(color: UrtextColors.borderStrong),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.sync_rounded,
                      size: 13.5,
                      color: vm.ms4Embedded ? UrtextColors.accent : UrtextColors.inkFaint,
                    ),
                    const SizedBox(width: 4),
                    Text(
                      s.ms4SyncBtn,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w500,
                        color: vm.ms4Embedded ? UrtextColors.ink : UrtextColors.inkFaint,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ] else ...[
            InkWell(
              onTap: doc == null ? null : vm.toggleAudioPlayback,
              borderRadius: BorderRadius.circular(4),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                decoration: BoxDecoration(
                  color: playing ? UrtextColors.accent : UrtextColors.paperBg,
                  borderRadius: BorderRadius.circular(4),
                  border: Border.all(
                    color: playing ? UrtextColors.accent : UrtextColors.borderStrong,
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      playing ? Icons.stop_circle_outlined : Icons.volume_up_outlined,
                      size: 14,
                      color: doc == null
                          ? UrtextColors.inkFaint
                          : (playing ? UrtextColors.paperBg : UrtextColors.accent),
                    ),
                    const SizedBox(width: 5),
                    Text(
                      playing ? s.stopAudio : s.playAudio,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                        color: doc == null
                            ? UrtextColors.inkFaint
                            : (playing ? UrtextColors.paperBg : UrtextColors.ink),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
          if (doc != null && !inMs4) ...[
            Row(mainAxisSize: MainAxisSize.min, children: [
            IconButton(
              icon: const Icon(Icons.chevron_left, size: 18),
              onPressed: vm.currentPage > 1 ? () => vm.setPage(vm.currentPage - 1) : null,
              tooltip: s.t('上一页', 'Previous Page'),
            ),
            Text(
              s.pageCounter(vm.currentPage, doc.totalPages),
              style: const TextStyle(fontSize: 12, fontFamily: 'Consolas', color: UrtextColors.inkMuted),
            ),
            IconButton(
              icon: const Icon(Icons.chevron_right, size: 18),
              onPressed: vm.currentPage < doc.totalPages ? () => vm.setPage(vm.currentPage + 1) : null,
              tooltip: s.t('下一页', 'Next Page'),
            ),
            ]),
            Row(mainAxisSize: MainAxisSize.min, children: [
            IconButton(
              icon: const Icon(Icons.zoom_out, size: 17),
              onPressed: () => vm.setZoom(vm.zoom - 0.15),
              tooltip: s.t('缩小', 'Zoom Out'),
            ),
            SizedBox(
              width: 44,
              child: Text(
                '${(vm.zoom * 100).round()}%',
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 12, fontFamily: 'Consolas'),
              ),
            ),
            IconButton(
              icon: const Icon(Icons.zoom_in, size: 17),
              onPressed: () => vm.setZoom(vm.zoom + 0.15),
              tooltip: s.t('放大', 'Zoom In'),
            ),
            ]),
          ],
        ],
      ),
    );
  }
}

/// Hosts the native Win32 borderless MuseScore 4 viewport in Interactive mode while
/// seamlessly showing Verovio Urtext preview during warmup or in Preview/Compare modes.
class _UnifiedScoreStage extends StatefulWidget {
  const _UnifiedScoreStage({required this.vm});
  final WorkbenchViewModel vm;

  @override
  State<_UnifiedScoreStage> createState() => _UnifiedScoreStageState();
}

class _UnifiedScoreStageState extends State<_UnifiedScoreStage> with WidgetsBindingObserver {
  final _slotKey = GlobalKey();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _scheduleRectReport();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didUpdateWidget(covariant _UnifiedScoreStage oldWidget) {
    super.didUpdateWidget(oldWidget);
    _scheduleRectReport();
  }

  @override
  void didChangeMetrics() {
    super.didChangeMetrics();
    _scheduleRectReport();
  }

  void _scheduleRectReport() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final ro = _slotKey.currentContext?.findRenderObject();
      if (ro is! RenderBox || !ro.hasSize) return;
      final dpr = MediaQuery.devicePixelRatioOf(context);
      final topLeft = ro.localToGlobal(Offset.zero);
      final size = ro.size;
      widget.vm.updateMs4ViewportRect(
        x: (topLeft.dx * dpr).round(),
        y: (topLeft.dy * dpr).round(),
        width: (size.width * dpr).round(),
        height: (size.height * dpr).round(),
        dpr: dpr,
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    final vm = widget.vm;
    final s = vm.s;
    final inMs4 = vm.canvasMode == CanvasViewMode.ms4Interactive;

    return LayoutBuilder(
      builder: (context, _) {
        _scheduleRectReport();
        return Stack(
          key: _slotKey,
          fit: StackFit.expand,
          children: [
            if (inMs4 && vm.ms4Embedded)
              Container(color: UrtextColors.matBg)
            else
              _ScoreSheetViewer(vm: vm),
            if (inMs4 && vm.ms4Booting)
              Positioned(
                top: 14,
                left: 0,
                right: 0,
                child: Center(
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                    decoration: BoxDecoration(
                      color: UrtextColors.titleBar.withValues(alpha: 0.94),
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: const Color(0xFF3A3F49)),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const SizedBox(
                          width: 13,
                          height: 13,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Color(0xFFD4AF6A),
                          ),
                        ),
                        const SizedBox(width: 9),
                        Text(
                          s.ms4Booting,
                          style: const TextStyle(color: Color(0xFFF5EFE2), fontSize: 12),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
          ],
        );
      },
    );
  }
}

class _ScoreSheetViewer extends StatelessWidget {
  const _ScoreSheetViewer({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final pngUrl = vm.currentPreviewPngUrl;
    final scanUrl = vm.fullOriginalScanUrl;
    if (pngUrl == null) return const SizedBox.shrink();

    final engravedSheet = LayoutBuilder(
      builder: (context, viewport) {
        const margin = 22.0;
        const paperPadding = 22.0;
        const frame = 2 * (paperPadding + 1);
        final paperWidth = (viewport.maxWidth - 2 * margin).clamp(120.0, double.infinity);
        final engravingWidth = (paperWidth - frame).clamp(80.0, 880.0 - frame) * vm.zoom;
        return SingleChildScrollView(
          key: ValueKey(pngUrl),
          padding: const EdgeInsets.all(margin),
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: ConstrainedBox(
              constraints: BoxConstraints(minWidth: paperWidth),
              child: Center(
                child: Container(
                  width: engravingWidth + frame,
                  decoration: BoxDecoration(
                    color: UrtextColors.paperBg,
                    border: Border.all(color: const Color(0xFFD3CCB9)),
                    boxShadow: const [
                      BoxShadow(
                        color: Color(0x1A1C1912),
                        blurRadius: 24,
                        offset: Offset(0, 8),
                      ),
                    ],
                  ),
                  padding: const EdgeInsets.fromLTRB(paperPadding, 16, paperPadding, 24),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Container(
                        padding: const EdgeInsets.only(bottom: 8),
                        margin: const EdgeInsets.only(bottom: 10),
                        decoration: const BoxDecoration(
                          border: Border(bottom: BorderSide(color: Color(0xFFECE7DA))),
                        ),
                        child: Wrap(
                          alignment: WrapAlignment.spaceBetween,
                          runSpacing: 5,
                          children: [
                            Text(
                              s.urtextHeader,
                              style: const TextStyle(fontSize: 11.5, color: Color(0xFF6E675A)),
                            ),
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                              decoration: BoxDecoration(
                                color: UrtextColors.accentSoft,
                                borderRadius: BorderRadius.circular(3),
                              ),
                              child: Text(
                                s.currentBarBadge(vm.doc!.title, vm.selectedMeasure),
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 11,
                                  color: UrtextColors.accent,
                                  fontWeight: FontWeight.w500,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                      Image.network(
                        pngUrl,
                        fit: BoxFit.contain,
                        gaplessPlayback: true,
                        loadingBuilder: (ctx, child, progress) {
                          if (progress == null) return child;
                          return const SizedBox(
                            height: 360,
                            child: Center(
                              child: CircularProgressIndicator(color: UrtextColors.accent, strokeWidth: 2),
                            ),
                          );
                        },
                        errorBuilder: (_, err, _) => Padding(
                          padding: const EdgeInsets.all(24),
                          child: Text(
                            s.t('乐谱渲染加载失败：$err', 'Score render error: $err'),
                            style: const TextStyle(color: UrtextColors.danger),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );

    if (vm.compareOriginal && scanUrl != null) {
      return Row(
        children: [
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(18),
              child: Container(
                decoration: BoxDecoration(
                  color: UrtextColors.paperBg,
                  border: Border.all(color: UrtextColors.borderStrong),
                ),
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Text(
                        s.t('原始扫描件对照', 'Original Scan Reference'),
                        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                      ),
                    ),
                    Image.network(scanUrl, fit: BoxFit.contain),
                  ],
                ),
              ),
            ),
          ),
          const VerticalDivider(width: 1),
          Expanded(child: engravedSheet),
        ],
      );
    }

    return engravedSheet;
  }
}

class _MeasureNoteTable extends StatelessWidget {
  const _MeasureNoteTable({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final detail = vm.measureDetail;
    String beats(double? value) {
      if (value == null || !value.isFinite) return '—';
      return value.toStringAsFixed(6).replaceFirst(RegExp(r'\.?0+$'), '');
    }
    final count = detail == null
        ? '—'
        : detail.freeTime
            ? '${s.t('自由节拍', 'Free time')} · ${beats(detail.actualQuarters)}'
            : '${beats(detail.actualQuarters)} / ${beats(detail.expectedQuarters)} ${s.t('拍', 'beats')}';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _FieldLabel(
          s.noteSeqTitle(vm.selectedMeasure),
          count,
        ),
        const SizedBox(height: 6),
        Container(
          decoration: BoxDecoration(
            color: UrtextColors.paperBg,
            borderRadius: BorderRadius.circular(5),
            border: Border.all(color: UrtextColors.border),
          ),
          child: detail == null || detail.notes.isEmpty
              ? Padding(
                  padding: const EdgeInsets.all(12),
                  child: Text(
                    s.noNotes,
                    style: const TextStyle(fontSize: 11.5, color: UrtextColors.inkFaint),
                  ),
                )
              : Column(
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                      decoration: const BoxDecoration(
                        color: UrtextColors.shellBg,
                        border: Border(bottom: BorderSide(color: UrtextColors.border)),
                      ),
                      child: Row(
                        children: [
                          const SizedBox(
                            width: 22,
                            child: Text('#', style: TextStyle(fontSize: 11, fontWeight: FontWeight.w500)),
                          ),
                          SizedBox(
                            width: 58,
                            child: Text(s.colPitch, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w500)),
                          ),
                          SizedBox(
                            width: 54,
                            child: Text(s.colDur, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w500)),
                          ),
                          Expanded(
                            child: Text(s.colBowing, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w500)),
                          ),
                        ],
                      ),
                    ),
                    for (int i = 0; i < detail.notes.length; i++)
                      _NoteRow(
                        key: ValueKey('measure_note_$i'),
                        vm: vm,
                        note: detail.notes[i],
                        selected: vm.selectedNoteIndex == i,
                        onTap: () => vm.selectNoteRow(i),
                        onEdit: () => _showNoteEditDialog(context, vm, i, detail.notes[i]),
                      ),
                  ],
                ),
        ),
      ],
    );
  }

  Future<void> _showNoteEditDialog(
      BuildContext context, WorkbenchViewModel vm, int idx, MeasureNote note) async {
    final s = vm.s;
    String step = note.step;
    num alter = note.alter;
    int octave = note.octave;
    bool isRest = note.isRest;
    String bowing = note.bowing;
    String articulation = (note.source['articulation'] ?? '').toString();
    final fingCtrl = TextEditingController(text: note.fingering);

    vm.setEmbeddedMs4TemporarilyHidden(true);
    try {
      await showDialog<void>(
        context: context,
        builder: (ctx) => StatefulBuilder(
        builder: (ctx, setS) => AlertDialog(
          backgroundColor: UrtextColors.panelBg,
          title: Text(
            s.t('精修第 ${vm.selectedMeasure} 小节 · 第 ${idx + 1} 音', 'Edit Bar ${vm.selectedMeasure} · Note #${idx + 1}'),
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
          ),
          content: SizedBox(
            width: 320,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (note.isUnpitched)
                  DropdownButtonFormField<String>(
                    key: const ValueKey('percussion_articulation'),
                    initialValue: articulation,
                    decoration: InputDecoration(labelText: s.t('演奏记号', 'Articulation')),
                    items: [
                      DropdownMenuItem(value: '', child: Text(s.t('无', 'None'))),
                      DropdownMenuItem(value: 'staccato', child: Text(s.t('跳音', 'Staccato'))),
                      DropdownMenuItem(value: 'accent', child: Text(s.t('重音', 'Accent'))),
                      DropdownMenuItem(value: 'strong-accent', child: Text(s.t('强重音', 'Marcato'))),
                      DropdownMenuItem(value: 'tenuto', child: Text(s.t('保持音', 'Tenuto'))),
                    ],
                    onChanged: (v) => setS(() => articulation = v ?? ''),
                  )
                else
                  SwitchListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(s.t('设为休止符', 'Set as Rest'), style: const TextStyle(fontSize: 12.5)),
                  value: isRest,
                  onChanged: (v) => setS(() => isRest = v),
                ),
                if (!isRest && !note.isUnpitched) ...[
                  const SizedBox(height: 6),
                  Row(
                    children: [
                      Expanded(
                        child: DropdownButtonFormField<String>(
                          initialValue: step,
                          decoration: InputDecoration(labelText: s.t('音名', 'Step')),
                          items: ['C', 'D', 'E', 'F', 'G', 'A', 'B']
                              .map((st) => DropdownMenuItem(value: st, child: Text(st)))
                              .toList(),
                          onChanged: (v) => setS(() => step = v ?? step),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: DropdownButtonFormField<num>(
                          isExpanded: true,
                          initialValue: alter,
                          decoration: InputDecoration(labelText: s.t('升降号', 'Accidental')),
                          items: [
                            if (!const <num>[-2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2].contains(note.alter))
                              DropdownMenuItem(value: note.alter, child: Text(note.alter.toString())),
                            for (final v in const <num>[-2, -1.5, -0.5, 0.5, 1.5, 2])
                              DropdownMenuItem(value: v, child: Text(v > 0 ? '+$v' : '$v')),
                            DropdownMenuItem(value: -1, child: Text(s.t('b 降', 'b Flat'))),
                            DropdownMenuItem(value: 0, child: Text(s.t('♮ 还原', '♮ Natural'))),
                            DropdownMenuItem(value: 1, child: Text(s.t('# 升', '# Sharp'))),
                          ],
                          onChanged: (v) => setS(() => alter = v ?? 0),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: DropdownButtonFormField<int>(
                          initialValue: octave.clamp(0, 9),
                          decoration: InputDecoration(labelText: s.t('八度', 'Octave')),
                          items: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
                              .map((o) => DropdownMenuItem(value: o, child: Text('$o')))
                              .toList(),
                          onChanged: (v) => setS(() => octave = v ?? octave),
                        ),
                      ),
                    ],
                  ),
                ],
                if (!isRest && !note.isUnpitched) ...[
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: DropdownButtonFormField<String>(
                        initialValue: bowing,
                        decoration: InputDecoration(labelText: s.t('弓法', 'Bowing')),
                        items: [
                          DropdownMenuItem(value: '', child: Text(s.t('无', 'None'))),
                          DropdownMenuItem(value: 'down-bow', child: Text(s.t('∏ 下弓', '∏ Down'))),
                          DropdownMenuItem(value: 'up-bow', child: Text(s.t('V 上弓', 'V Up'))),
                        ],
                        onChanged: (v) => setS(() => bowing = v ?? ''),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: TextField(
                        controller: fingCtrl,
                        decoration: InputDecoration(labelText: s.t('指法 (0–4)', 'Fingering (0–4)')),
                      ),
                    ),
                  ],
                ),
                ],
              ],
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: Text(s.t('取消', 'Cancel'))),
            ElevatedButton(
              onPressed: () async {
                Navigator.pop(ctx);
                await vm.updateSingleNote(
                  note,
                  note.copyWith(
                    isRest: isRest,
                    step: step,
                    alter: alter,
                    octave: octave,
                    bowing: bowing,
                    fingering: fingCtrl.text.trim(),
                    articulation: note.isUnpitched ? articulation : null,
                  ),
                );
              },
              child: Text(s.t('保存并重绘', 'Save & Re-engrave')),
            ),
          ],
        ),
      ),
      );
    } finally {
      vm.setEmbeddedMs4TemporarilyHidden(false);
    }
  }
}

class _NoteRow extends StatelessWidget {
  const _NoteRow({
    super.key,
    required this.vm,
    required this.note,
    required this.selected,
    required this.onTap,
    required this.onEdit,
  });

  final WorkbenchViewModel vm;
  final MeasureNote note;
  final bool selected;
  final VoidCallback onTap;
  final VoidCallback onEdit;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final typeLabel = switch (note.noteType) {
      'whole' => s.t('全音', 'Whole'),
      'half' => s.t('二分', 'Half'),
      'quarter' => s.t('四分', 'Quarter'),
      'eighth' => s.t('八分', '8th'),
      '16th' => s.t('十六', '16th'),
      _ => note.noteType,
    };
    final mark = [
      if (note.isChord) s.t('双音', 'Chord'),
      if (note.bowing.isNotEmpty) note.bowing,
      if (note.isUnpitched && note.source['articulation'] != null) note.source['articulation'].toString(),
      if (note.fingering.isNotEmpty) s.t('${note.fingering}指', 'f.${note.fingering}'),
      if (note.tie.isNotEmpty) s.t('延音', 'Tie'),
    ].join(' · ');

    return InkWell(
      onTap: onTap,
      onDoubleTap: onEdit,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
        decoration: BoxDecoration(
          color: selected ? UrtextColors.accentSoft : Colors.transparent,
          border: const Border(bottom: BorderSide(color: Color(0xFFEEEAE0))),
        ),
        child: Row(
          children: [
            SizedBox(
              width: 22,
              child: Text(
                '${note.index}',
                style: TextStyle(
                  fontSize: 11,
                  color: selected ? UrtextColors.accent : UrtextColors.inkFaint,
                ),
              ),
            ),
            SizedBox(
              width: 58,
              child: Text(
                note.isRest ? s.t('休止', 'Rest') : note.isUnpitched ? s.t('无固定音高', 'Unpitched') : note.pitch,
                style: TextStyle(
                  fontSize: 11.5,
                  fontFamily: note.isRest ? null : 'Consolas',
                  fontWeight: FontWeight.w500,
                  color: selected ? UrtextColors.accent : UrtextColors.ink,
                ),
              ),
            ),
            SizedBox(width: 54, child: Text(typeLabel, style: const TextStyle(fontSize: 11.5))),
            Expanded(
              child: Text(
                mark.isEmpty ? '—' : mark,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted),
              ),
            ),
            InkWell(
              onTap: onEdit,
              child: const Padding(
                padding: EdgeInsets.all(2),
                child: Icon(Icons.edit_outlined, size: 13, color: UrtextColors.accent),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _RustValidationCard extends StatelessWidget {
  const _RustValidationCard({required this.vm, required this.doc});
  final WorkbenchViewModel vm;
  final ScoreDocument? doc;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    final val = doc?.validation;
    final ok = val?.ok == true;
    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: UrtextColors.paperBg,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: UrtextColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 18,
                height: 18,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: ok ? UrtextColors.okSoft : UrtextColors.warnSoft,
                ),
                child: Icon(
                  val == null ? Icons.info_outline : (ok ? Icons.check : Icons.warning_amber_rounded),
                  size: 12,
                  color: ok ? UrtextColors.ok : UrtextColors.warn,
                ),
              ),
              const SizedBox(width: 7),
              Expanded(
                child: Text(
                  val == null
                      ? s.waitValidation
                      : (ok ? s.validationPassed : s.validationErrors(val.errorCount)),
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            val == null
                ? s.waitValidationDesc
                : val.source == 'rust'
                    ? s.validationSummary(val.elapsedMs, val.measureCount, val.errorCount, val.warningCount)
                    : s.t('本地校验 · ${val.measureCount} 小节 · ${val.errorCount} 错误 · ${val.warningCount} 提示',
                        'Local check · ${val.measureCount} bars · ${val.errorCount} errors · ${val.warningCount} warnings'),
            style: const TextStyle(fontSize: 11, color: UrtextColors.inkMuted, height: 1.4),
          ),
          if (val != null && val.issues.isNotEmpty) ...[
            const SizedBox(height: 6),
            for (final (index, issue) in val.issues.indexed)
              InkWell(
                key: ValueKey('validation_${issue.partId}_${issue.measure}_$index'),
                onTap: issue.measure.isNotEmpty && doc!.parts.any((p) => p.id == issue.partId)
                    ? () => vm.loadMeasure(issue.partId, issue.measure)
                    : null,
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 5),
                  child: Text(
                    '${issue.partId} · m.${issue.measure}  ${issue.message}',
                    style: TextStyle(
                      fontSize: 11,
                      color: issue.severity == 'error' ? UrtextColors.danger : UrtextColors.warn,
                    ),
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }
}

class _EmptyScoreState extends StatelessWidget {
  const _EmptyScoreState({required this.vm});
  final WorkbenchViewModel vm;

  @override
  Widget build(BuildContext context) {
    final s = vm.s;
    return Center(
      child: Container(
        width: 440,
        padding: const EdgeInsets.all(24),
        decoration: BoxDecoration(
          color: UrtextColors.paperBg,
          borderRadius: BorderRadius.circular(6),
          border: Border.all(color: UrtextColors.borderStrong),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.library_music_outlined, size: 36, color: UrtextColors.accent),
            const SizedBox(height: 12),
            Text(s.emptyTitle, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
            const SizedBox(height: 6),
            Text(
              s.emptyDesc,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12, color: UrtextColors.inkMuted),
            ),
            const SizedBox(height: 16),
            Wrap(
              alignment: WrapAlignment.center,
              spacing: 10,
              runSpacing: 8,
              children: [
                ElevatedButton(
                  onPressed: () async {
                    final res = await vm.pickInputs(
                      allowedExtensions: ['mscz', 'musicxml', 'xml', 'mxl'],
                    );
                    if (res?.files.single.path != null) {
                      await vm.openMusicXmlFile(res!.files.single.path!);
                    }
                  },
                  child: Text(s.openLocalScore),
                ),
                OutlinedButton(
                  onPressed: () => vm.selectTab(WorkspaceTab.omr),
                  child: Text(s.goOmr),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.left, this.right);
  final String left;
  final String right;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Expanded(
          child: Text(
            left,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 11,
              fontWeight: FontWeight.w500,
              color: UrtextColors.inkFaint,
              letterSpacing: 0.4,
            ),
          ),
        ),
        if (right.isNotEmpty) ...[
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              right,
              overflow: TextOverflow.ellipsis,
              textAlign: TextAlign.right,
              style: const TextStyle(
                fontSize: 10.5,
                fontFamily: 'Consolas',
                color: UrtextColors.inkFaint,
              ),
            ),
          ),
        ],
      ],
    );
  }
}

class _FieldLabel extends StatelessWidget {
  const _FieldLabel(this.left, this.right);
  final String left;
  final String right;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Flexible(
          child: Text(
            left,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w500, color: UrtextColors.inkMuted),
          ),
        ),
        const SizedBox(width: 6),
        Expanded(
          child: Text(
            right,
            overflow: TextOverflow.ellipsis,
            textAlign: TextAlign.right,
            style: const TextStyle(fontSize: 10.5, color: UrtextColors.inkFaint),
          ),
        ),
      ],
    );
  }
}

class _RehearsalChip extends StatelessWidget {
  const _RehearsalChip({required this.label, required this.active, required this.onTap});
  final String label;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(4),
      child: Container(
        constraints: const BoxConstraints(minWidth: 39, minHeight: 28),
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
        decoration: BoxDecoration(
          color: active ? UrtextColors.accent : UrtextColors.paperBg,
          borderRadius: BorderRadius.circular(4),
          border: Border.all(
            color: active ? UrtextColors.accent : UrtextColors.borderStrong,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w500,
            color: active ? UrtextColors.paperBg : UrtextColors.ink,
          ),
        ),
      ),
    );
  }
}

class _SegChip extends StatelessWidget {
  const _SegChip({
    required this.label,
    required this.active,
    required this.onTap,
    this.width,
  });

  final String label;
  final bool active;
  final VoidCallback onTap;
  final double? width;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(4),
      child: Container(
        width: width,
        padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 6),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: active ? UrtextColors.accent : UrtextColors.paperBg,
          borderRadius: BorderRadius.circular(4),
          border: Border.all(
            color: active ? UrtextColors.accent : UrtextColors.borderStrong,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: active ? FontWeight.w500 : FontWeight.w400,
            color: active ? UrtextColors.paperBg : UrtextColors.ink,
          ),
        ),
      ),
    );
  }
}

class _ToolToggle extends StatelessWidget {
  const _ToolToggle({required this.label, required this.active, this.onTap});
  final String label;
  final bool active;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(4),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: active ? UrtextColors.accentSoft : UrtextColors.paperBg,
          borderRadius: BorderRadius.circular(4),
          border: Border.all(
            color: active ? UrtextColors.accent : UrtextColors.border,
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 12,
            fontWeight: active ? FontWeight.w500 : FontWeight.w400,
            color: onTap == null
                ? UrtextColors.inkFaint
                : (active ? UrtextColors.accent : UrtextColors.ink),
          ),
        ),
      ),
    );
  }
}

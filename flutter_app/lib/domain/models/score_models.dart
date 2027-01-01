// Immutable domain models for Symphony Score Studio.

class PartInfo {
  const PartInfo({
    required this.id,
    required this.name,
    required this.clef,
    required this.keyFifths,
    required this.keyName,
    required this.timeSig,
    required this.measureCount,
  });

  final String id;
  final String name;
  final String clef;
  final int keyFifths;
  final String keyName;
  final String timeSig;
  final int measureCount;

  factory PartInfo.fromRustJson(Map<String, dynamic> j) => PartInfo(
        id: (j['id'] ?? 'P1').toString(),
        name: (j['name'] ?? 'Part').toString(),
        clef: (j['clef'] ?? 'G2').toString(),
        keyFifths: (j['key_fifths'] as num?)?.toInt() ?? 0,
        keyName: (j['key_name'] ?? 'C 大调').toString(),
        timeSig: (j['time_sig'] ?? '4/4').toString(),
        measureCount: (j['measure_count'] as num?)?.toInt() ?? 0,
      );

  factory PartInfo.fromBackendJson(Map<String, dynamic> j) => PartInfo(
        id: (j['part_id'] ?? j['id'] ?? 'P1').toString(),
        name: (j['part_name'] ?? j['name'] ?? 'Part').toString(),
        clef: (j['clef'] ?? 'G2').toString(),
        keyFifths: (j['key_fifths'] as num?)?.toInt() ?? 0,
        keyName: (j['key_name'] ?? '').toString(),
        timeSig: (j['time_sig'] ?? '4/4').toString(),
        measureCount: (j['measure_count'] as num?)?.toInt() ?? 0,
      );
}

class RehearsalMark {
  const RehearsalMark({required this.label, required this.measure});
  final String label;
  final String measure;

  factory RehearsalMark.fromJson(Map<String, dynamic> j) => RehearsalMark(
        label: (j['label'] ?? '').toString(),
        measure: (j['measure'] ?? '1').toString(),
      );
}

class ValidationIssue {
  const ValidationIssue({
    required this.severity,
    required this.partId,
    required this.measure,
    required this.code,
    required this.message,
  });

  final String severity;
  final String partId;
  final String measure;
  final String code;
  final String message;

  factory ValidationIssue.fromJson(Map<String, dynamic> j) => ValidationIssue(
        severity: (j['severity'] ?? 'warning').toString(),
        partId: (j['part_id'] ?? '').toString(),
        measure: (j['measure'] ?? '').toString(),
        code: (j['code'] ?? '').toString(),
        message: (j['message'] ?? '').toString(),
      );
}

class ValidationSummary {
  const ValidationSummary({
    required this.ok,
    required this.partCount,
    required this.measureCount,
    required this.errorCount,
    required this.warningCount,
    required this.issues,
    required this.elapsedMs,
    this.source = 'rust',
  });

  final bool ok;
  final int partCount;
  final int measureCount;
  final int errorCount;
  final int warningCount;
  final List<ValidationIssue> issues;
  final double elapsedMs;
  final String source;

  factory ValidationSummary.fromRustJson(Map<String, dynamic> j) =>
      ValidationSummary(
        ok: j['ok'] == true,
        partCount: (j['part_count'] as num?)?.toInt() ?? 0,
        measureCount: (j['measure_count'] as num?)?.toInt() ?? 0,
        errorCount: (j['error_count'] as num?)?.toInt() ?? 0,
        warningCount: (j['warning_count'] as num?)?.toInt() ?? 0,
        issues: ((j['issues'] as List?) ?? const [])
            .map((e) => ValidationIssue.fromJson(Map<String, dynamic>.from(e)))
            .toList(),
        elapsedMs: (j['elapsed_ms'] as num?)?.toDouble() ?? 0.0,
        source: 'rust',
      );
}

class MeasureNote {
  const MeasureNote({
    required this.index,
    required this.isRest,
    required this.isChord,
    required this.pitch,
    required this.durationBeats,
    required this.noteType,
    required this.voice,
    required this.tie,
    required this.slur,
    required this.bowing,
    required this.fingering,
    this.step = 'C',
    this.alter = 0,
    this.octave = 4,
    this.durationDivs = 4,
    this.source = const {},
  });

  final int index;
  final bool isRest;
  final bool isChord;
  final String pitch;
  final double durationBeats;
  final String noteType;
  final String voice;
  final String tie;
  final String slur;
  final String bowing;
  final String fingering;
  final String step;
  final num alter;
  final Map<String, dynamic> source;
  bool get isUnpitched => source['is_unpitched'] == true;
  final int octave;
  final int durationDivs;

  static String _accidental(num value) => switch (value) {
    2 => '##',
    1 => '#',
    0 => '',
    -1 => 'b',
    -2 => 'bb',
    _ => '(${value > 0 ? '+' : ''}$value)',
  };

  factory MeasureNote.fromBackendJson(Map<String, dynamic> j, int idx) {
    final isRest = j['is_rest'] == true;
    final step = (j['step'] ?? 'C').toString();
    final alter = (j['alter'] as num?) ?? 0;
    final octave = (j['octave'] as num?)?.toInt() ?? 4;
    final acc = _accidental(alter);
    return MeasureNote(
      source: Map.unmodifiable(j),
      index: idx + 1,
      isRest: isRest,
      isChord: j['is_chord'] == true,
      pitch: isRest ? '休止' : j['is_unpitched'] == true ? '—' : '$step$acc$octave',
      durationBeats: (j['duration_quarters'] as num?)?.toDouble() ?? 1.0,
      noteType: (j['type'] ?? 'quarter').toString(),
      voice: (j['voice'] ?? '1').toString(),
      tie: (j['tie'] ?? '').toString(),
      slur: (j['slur'] ?? '').toString(),
      bowing: (j['bow'] ?? j['bowing'] ?? '').toString(),
      fingering: (j['fingering'] ?? '').toString(),
      step: step,
      alter: alter,
      octave: octave,
      durationDivs: (j['duration'] as num?)?.toInt() ?? 4,
    );
  }

  Map<String, dynamic> toBackendJson() => {
        ...source,
        'is_rest': isRest,
        'is_chord': isChord,
        'step': isRest || isUnpitched ? null : step,
        'alter': alter,
        'octave': octave,
        if (source.containsKey('duration')) 'duration': durationDivs,
        'type': noteType,
        'voice': voice,
        'tie': tie.isEmpty ? null : tie,
        'slur': slur.isEmpty ? null : slur,
        'bow': bowing.isEmpty ? null : bowing,
        'fingering': fingering,
      };

  MeasureNote copyWith({
    bool? isRest,
    bool? isChord,
    String? pitch,
    String? step,
    num? alter,
    int? octave,
    String? noteType,
    int? durationDivs,
    double? durationBeats,
    String? bowing,
    String? fingering,
    String? tie,
    String? slur,
    String? articulation,
  }) {
    final ns = step ?? this.step;
    final na = alter ?? this.alter;
    final no = octave ?? this.octave;
    final nr = isRest ?? this.isRest;
    final acc = _accidental(na);
    return MeasureNote(
      source: articulation == null ? source : Map.unmodifiable({
        ...source, 'articulation': articulation.isEmpty ? null : articulation,
      }),
      index: index,
      isRest: nr,
      isChord: isChord ?? this.isChord,
      pitch: pitch ?? (nr ? '休止' : isUnpitched ? '—' : '$ns$acc$no'),
      durationBeats: durationBeats ?? this.durationBeats,
      noteType: noteType ?? this.noteType,
      voice: voice,
      tie: tie ?? this.tie,
      slur: slur ?? this.slur,
      bowing: bowing ?? this.bowing,
      fingering: fingering ?? this.fingering,
      step: ns,
      alter: na,
      octave: no,
      durationDivs: durationDivs ?? this.durationDivs,
    );
  }
}

class MeasureDetail {
  const MeasureDetail({
    required this.partId,
    required this.measure,
    required this.timeSig,
    required this.divisions,
    required this.expectedQuarters,
    required this.actualQuarters,
    required this.notes,
  });

  final String partId;
  final String measure;
  final String timeSig;
  final int divisions;
  final double? expectedQuarters;
  final double? actualQuarters;
  bool get freeTime => timeSig == 'senza misura';
  final List<MeasureNote> notes;

  factory MeasureDetail.fromBackendJson(Map<String, dynamic> j) {
    final rawNotes = (j['notes'] as List?) ?? const [];
    return MeasureDetail(
      partId: (j['part_id'] ?? 'P1').toString(),
      measure: (j['measure_number'] ?? j['measure'] ?? '1').toString(),
      timeSig: (j['time_sig'] ?? '4/4').toString(),
      divisions: (j['divisions'] as num?)?.toInt() ?? 1,
      expectedQuarters: ((j['expected_quarters'] ?? j['expected_beats']) as num?)?.toDouble(),
      actualQuarters: ((j['actual_quarters'] ?? j['actual_beats']) as num?)?.toDouble(),
      notes: [
        for (int i = 0; i < rawNotes.length; i++)
          MeasureNote.fromBackendJson(Map<String, dynamic>.from(rawNotes[i]), i),
      ],
    );
  }
}

class ScoreDocument {
  const ScoreDocument({
    required this.jobId,
    required this.filename,
    required this.title,
    required this.composer,
    required this.parts,
    required this.rehearsalMarks,
    required this.measureCount,
    required this.totalPages,
    required this.downloadUrl,
    this.localPath,
    this.originalScanUrl,
    this.msczUrl,
    this.validation,
    this.revision = 0,
  });

  final String jobId;
  final String filename;
  final String title;
  final String composer;
  final List<PartInfo> parts;
  final List<RehearsalMark> rehearsalMarks;
  final int measureCount;
  final int totalPages;
  final String downloadUrl;
  final String? localPath;
  final String? originalScanUrl;
  final String? msczUrl;
  final ValidationSummary? validation;
  final int revision;

  ScoreDocument copyWith({
    String? jobId,
    String? filename,
    String? title,
    String? composer,
    List<PartInfo>? parts,
    List<RehearsalMark>? rehearsalMarks,
    int? measureCount,
    int? totalPages,
    String? downloadUrl,
    String? localPath,
    String? originalScanUrl,
    String? msczUrl,
    ValidationSummary? validation,
    int? revision,
  }) =>
      ScoreDocument(
        jobId: jobId ?? this.jobId,
        filename: filename ?? this.filename,
        title: title ?? this.title,
        composer: composer ?? this.composer,
        parts: parts ?? this.parts,
        rehearsalMarks: rehearsalMarks ?? this.rehearsalMarks,
        measureCount: measureCount ?? this.measureCount,
        totalPages: totalPages ?? this.totalPages,
        downloadUrl: downloadUrl ?? this.downloadUrl,
        localPath: localPath ?? this.localPath,
        originalScanUrl: originalScanUrl ?? this.originalScanUrl,
        msczUrl: msczUrl ?? this.msczUrl,
        validation: validation ?? this.validation,
        revision: revision ?? this.revision,
      );
}

class SplitPartItem {
  const SplitPartItem({
    required this.partId,
    required this.partName,
    required this.filename,
    required this.measureCount,
    required this.multirestGroups,
    required this.downloadUrl,
  });

  final String partId;
  final String partName;
  final String filename;
  final int measureCount;
  final int multirestGroups;
  final String downloadUrl;

  factory SplitPartItem.fromJson(Map<String, dynamic> j) => SplitPartItem(
        partId: (j['part_id'] ?? '').toString(),
        partName: (j['part_name'] ?? '').toString(),
        filename: (j['filename'] ?? '').toString(),
        measureCount: (j['measure_count'] as num?)?.toInt() ?? 0,
        multirestGroups: (j['multimeasure_rest_groups'] as num?)?.toInt() ?? 0,
        downloadUrl: (j['download_url'] ?? '').toString(),
      );
}

class RustImagePrep {
  const RustImagePrep({
    required this.width,
    required this.height,
    required this.inkRatio,
    required this.isBlankOrCover,
    required this.estimatedSkewDeg,
    required this.appliedUnsharp,
    required this.staffBandCount,
    required this.elapsedMs,
  });

  final int width;
  final int height;
  final double inkRatio;
  final bool isBlankOrCover;
  final double estimatedSkewDeg;
  final bool appliedUnsharp;
  final int staffBandCount;
  final double elapsedMs;

  factory RustImagePrep.fromJson(Map<String, dynamic> j) => RustImagePrep(
        width: (j['width'] as num?)?.toInt() ?? 0,
        height: (j['height'] as num?)?.toInt() ?? 0,
        inkRatio: (j['ink_ratio'] as num?)?.toDouble() ?? 0.0,
        isBlankOrCover: j['is_blank_or_cover'] == true,
        estimatedSkewDeg: (j['estimated_skew_deg'] as num?)?.toDouble() ?? 0.0,
        appliedUnsharp: j['applied_unsharp'] == true,
        staffBandCount: (j['staff_band_count'] as num?)?.toInt() ?? 0,
        elapsedMs: (j['elapsed_ms'] as num?)?.toDouble() ?? 0.0,
      );
}

class EngineHealth {
  const EngineHealth({
    required this.rustReady,
    required this.rustVersion,
    required this.backendReady,
    required this.homrReady,
    required this.audiverisReady,
    required this.musescorePath,
    required this.handwrittenTier3Ready,
  });

  final bool rustReady;
  final String rustVersion;
  final bool backendReady;
  final bool homrReady;
  final bool audiverisReady;
  final String? musescorePath;
  final bool handwrittenTier3Ready;
}

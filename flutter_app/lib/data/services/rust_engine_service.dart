import 'dart:convert';
import 'dart:io';

import 'package:path/path.dart' as p;

import '../../domain/models/score_models.dart';

/// Invokes the compiled native Rust core binary (`symscore_rs.exe`) for
/// millisecond-latency lossless MusicXML inspection, validation, and image prep.
class RustEngineService {
  RustEngineService({String? binaryPath}) : _overridePath = binaryPath;

  final String? _overridePath;
  String? _resolvedPath;

  String? resolveBinary() {
    if (_overridePath != null && File(_overridePath).existsSync()) {
      return _overridePath;
    }
    if (_resolvedPath != null && File(_resolvedPath!).existsSync()) {
      return _resolvedPath;
    }

    final exeDir = File(Platform.resolvedExecutable).parent.path;
    final cwd = Directory.current.path;
    final candidates = <String>[
      // Bundled installer layout
      p.join(exeDir, 'runtime', 'rust', 'symscore_rs.exe'),
      p.join(exeDir, 'symscore_rs.exe'),
      // Development workspace layouts
      p.join(cwd, 'rust_core', 'target', 'release', 'symscore_rs.exe'),
      p.join(cwd, '..', 'rust_core', 'target', 'release', 'symscore_rs.exe'),
      p.join(
        exeDir,
        '..',
        '..',
        '..',
        '..',
        '..',
        '..',
        'rust_core',
        'target',
        'release',
        'symscore_rs.exe',
      ),
    ];
    for (final c in candidates) {
      final norm = p.normalize(c);
      if (File(norm).existsSync()) {
        _resolvedPath = norm;
        return norm;
      }
    }
    return null;
  }

  Future<Map<String, dynamic>?> _runJson(List<String> args) async {
    final bin = resolveBinary();
    if (bin == null) return null;
    try {
      final res = await Process.run(bin, args, stdoutEncoding: utf8, stderrEncoding: utf8);
      if (res.exitCode != 0) return null;
      final payload = jsonDecode((res.stdout as String).trim());
      return payload is Map<String, dynamic> ? payload : null;
    } on ProcessException {
      return null;
    } on FormatException {
      return null;
    }
  }

  Future<({bool ready, String version})> checkHealth() async {
    final data = await _runJson(['health']);
    if (data == null) return (ready: false, version: 'unavailable');
    return (
      ready: data['status'] == 'ready',
      version: (data['version'] ?? 'unknown').toString(),
    );
  }

  Future<({
    String title,
    String composer,
    List<PartInfo> parts,
    List<RehearsalMark> rehearsalMarks,
    int measureCount,
    double elapsedMs,
  })?> inspectScore(String scorePath) async {
    final data = await _runJson(['inspect', scorePath]);
    if (data == null) return null;
    return (
      title: (data['title'] ?? 'Untitled').toString(),
      composer: (data['composer'] ?? '').toString(),
      parts: ((data['parts'] as List?) ?? const [])
          .map((e) => PartInfo.fromRustJson(Map<String, dynamic>.from(e)))
          .toList(),
      rehearsalMarks: ((data['rehearsal_marks'] as List?) ?? const [])
          .map((e) => RehearsalMark.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      measureCount: (data['measure_count'] as num?)?.toInt() ?? 0,
      elapsedMs: (data['elapsed_ms'] as num?)?.toDouble() ?? 0.0,
    );
  }

  Future<ValidationSummary?> validateScore(String scorePath) async {
    final data = await _runJson(['validate', scorePath]);
    if (data == null) return null;
    return ValidationSummary.fromRustJson(data);
  }

  Future<RustImagePrep?> prepImage(String imagePath) async {
    final data = await _runJson(['prep-image', imagePath]);
    if (data == null) return null;
    return RustImagePrep.fromJson(data);
  }
}

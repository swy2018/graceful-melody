import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:path/path.dart' as p;

/// Manages lifecycle of the bundled self-contained Python OMR/Verovio/MuseScore4 sidecar
/// and communicates with its local loopback HTTP API.
class BackendService {
  BackendService({int? port}) : _preferredPort = port ?? 18765, _activePort = port ?? 18765;

  final int _preferredPort;
  int _activePort;
  Process? _serverProcess;
  Future<bool>? _starting;
  bool _disposed = false;
  String? _session;
  Process? _audioProcess;
  int _audioGeneration = 0;
  String? _appRoot;
  String? _dataRoot;

  String get baseUrl => 'http://127.0.0.1:$_activePort';
  String? get appRoot => _appRoot;

  /// Writable per-user data directory (keeps Program Files strictly read-only).
  String get userDataDir {
    if (_dataRoot != null) return _dataRoot!;
    final localApp = Platform.environment['LOCALAPPDATA'];
    if (localApp != null && localApp.isNotEmpty) {
      return p.join(localApp, 'GracefulMelody', 'UserData');
    }
    return p.join(Directory.systemTemp.path, 'GracefulMelody', 'UserData');
  }

  /// Locate bundled self-contained runtime OR dev venv, pick a free port, and boot Uvicorn.
  Future<bool> ensureStarted() {
    if (_disposed) return Future.value(false);
    return _starting ??= _startServer().whenComplete(() => _starting = null);
  }

  Future<bool> _startServer() async {
    if (_serverProcess != null) return _ping(_activePort);

    final port = await _findFreePort(_preferredPort);
    _activePort = port;

    final exeDir = File(Platform.resolvedExecutable).parent.path;
    final cwd = Directory.current.path;

    // 1. Self-contained commercial installer layout: <exeDir>/runtime/...
    final bundledPython = p.join(exeDir, 'runtime', 'python', 'python.exe');
    final bundledApp = p.join(exeDir, 'runtime', 'app');

    // 2. Development workspace layout
    final devRoots = <String>[
      cwd,
      p.normalize(p.join(cwd, '..')),
      p.normalize(p.join(exeDir, '..', '..', '..', '..', '..', '..')),
    ];

    String? pythonExe;
    String? workDir;
    final env = Map<String, String>.from(Platform.environment);

    if (File(bundledPython).existsSync() && Directory(bundledApp).existsSync()) {
      pythonExe = bundledPython;
      workDir = bundledApp;
      _appRoot = bundledApp;
      _dataRoot = userDataDir;
      await Directory(_dataRoot!).create(recursive: true);

      final pyHome = p.join(exeDir, 'runtime', 'python');
      env['PYTHONHOME'] = pyHome;
      env['PYTHONNOUSERSITE'] = '1';
      env['PYTHONPATH'] = p.join(bundledApp, 'src');
      env['PYTHONUTF8'] = '1';
      env['SYMSCORE_DATA_DIR'] = _dataRoot!;
      env['PATH'] = '$pyHome;${p.join(pyHome, 'DLLs')};${env['PATH'] ?? ''}';

      final audiverisBin = p.join(exeDir, 'runtime', 'audiveris', 'Audiveris', 'Audiveris.exe');
      if (File(audiverisBin).existsSync()) {
        env['AUDIVERIS_EXE'] = audiverisBin;
      }
      final ms4Bin = p.join(exeDir, 'runtime', 'musescore4', 'bin', 'MuseScore4.exe');
      if (File(ms4Bin).existsSync()) {
        env['MUSESCORE_EXE'] = ms4Bin;
      }
      final homrCache = p.join(exeDir, 'runtime', 'models', 'homr');
      if (Directory(homrCache).existsSync()) {
        env['HOMR_CACHE_DIR'] = homrCache;
      }
    } else {
      for (final r in devRoots) {
        final venvPy = p.join(r, '.venv', 'Scripts', 'python.exe');
        if (File(venvPy).existsSync() && File(p.join(r, 'pyproject.toml')).existsSync()) {
          pythonExe = venvPy;
          workDir = r;
          _appRoot = r;
          _dataRoot = userDataDir;
          await Directory(_dataRoot!).create(recursive: true);
          env['SYMSCORE_DATA_DIR'] = _dataRoot!;
          env['PYTHONPATH'] = p.join(r, 'src');
          env['PYTHONUTF8'] = '1';
          break;
        }
      }
    }

    if (pythonExe == null || workDir == null || _disposed) return false;
    _session = '$pid-${DateTime.now().microsecondsSinceEpoch}-$_activePort';
    env['GM_DESKTOP_SESSION'] = _session!;
    final process = await Process.start(
      pythonExe,
      [
        '-O',
        '-m',
        'symscore.web.desktop',
        '--port',
        '$_activePort',
      ],
      workingDirectory: workDir,
      environment: env,
      mode: ProcessStartMode.normal,
    );

    _serverProcess = process;
    process.stdout.drain<void>();
    process.stderr.drain<void>();
    process.exitCode.then((_) {
      if (identical(_serverProcess, process)) _serverProcess = null;
    });

    final clock = Stopwatch()..start();
    while (!_disposed && identical(_serverProcess, process) && clock.elapsed < const Duration(seconds: 25)) {
      await Future<void>.delayed(const Duration(milliseconds: 75));
      if (await _ping(_activePort)) return !_disposed && identical(_serverProcess, process);
    }
    if (identical(_serverProcess, process)) await _stopServer();
    return false;
  }

  Future<void> playWavFile(String wavPath, {required VoidCallback onFinished}) async {
    final ticket = ++_audioGeneration;
    final previous = _audioProcess;
    _audioProcess = null;
    previous?.kill();
    final player = await Process.start(
      'powershell.exe',
      [
        '-NoProfile',
        '-NonInteractive',
        '-WindowStyle',
        'Hidden',
        '-Command',
        r'$player = [System.Media.SoundPlayer]::new($env:GRACEFUL_MELODY_WAV); $player.PlaySync()',
      ],
      environment: {'GRACEFUL_MELODY_WAV': wavPath},
      mode: ProcessStartMode.normal,
    );
    player.stdout.drain<void>();
    player.stderr.drain<void>();
    if (ticket != _audioGeneration) {
      player.kill();
      return;
    }
    _audioProcess = player;
    player.exitCode.then((_) {
      if (ticket != _audioGeneration || !identical(player, _audioProcess)) return;
      _audioProcess = null;
      onFinished();
    });
  }

  Future<void> stopAudio() async {
    _audioGeneration++;
    final previous = _audioProcess;
    _audioProcess = null;
    previous?.kill();
  }

  Future<void> _stopServer() async {
    final process = _serverProcess;
    _serverProcess = null;
    _session = null;
    if (process == null) return;
    try {
      await process.stdin.close();
      await process.exitCode.timeout(const Duration(seconds: 4));
    } on TimeoutException {
      process.kill();
    } on IOException {
      // The child may have already closed its input pipe.
      if (await process.exitCode.timeout(const Duration(seconds: 1), onTimeout: () => -1) == -1) {
        process.kill();
      }
    }
  }

  Future<void> dispose() async {
    _disposed = true;
    await stopAudio();
    await _stopServer();
    // The caller of ensureStarted reports startup errors. A concurrent
    // teardown must still finish after a failed Process.start.
    await _starting?.onError((_, _) => false);
  }

  Future<int> _findFreePort(int start) async {
    for (int port = start; port < start + 40; port++) {
      try {
        final s = await ServerSocket.bind(InternetAddress.loopbackIPv4, port);
        final bound = s.port;
        await s.close();
        return bound;
      } catch (_) {}
    }
    final spare = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
    final port = spare.port;
    await spare.close();
    return port;
  }

  Future<bool> _ping(int port) async {
    try {
      final resp = await http
          .get(Uri.parse('http://127.0.0.1:$port/api/health'))
          .timeout(const Duration(milliseconds: 800));
      if (resp.statusCode != HttpStatus.ok || _session == null) return false;
      final health = jsonDecode(utf8.decode(resp.bodyBytes));
      return health is Map && health['ok'] == true && health['desktop_session'] == _session;
    } catch (_) {
      return false;
    }
  }

  Map<String, dynamic> _decodeResponse(http.Response resp) {
    final text = utf8.decode(resp.bodyBytes);
    final decoded = jsonDecode(text);
    if (resp.statusCode >= 400) {
      final detail = decoded is Map ? (decoded['detail'] ?? text) : text;
      throw Exception('HTTP ${resp.statusCode}: $detail');
    }
    return Map<String, dynamic>.from(decoded as Map);
  }

  Future<Map<String, dynamic>> getStatus() async {
    final resp = await http.get(Uri.parse('$baseUrl/api/status'));
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> loadDemoScore({bool renderSvg = true}) async {
    final resp = await http.post(Uri.parse('$baseUrl/api/demo/load?render_svg=$renderSvg'));
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> inspectMusicXmlFile(String filePath) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/inspect'));
    req.files.add(await http.MultipartFile.fromPath('file', filePath));
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> runOmr({
    required String filePath,
    required String engine,
    required String pages,
    required bool cleanPencil,
    required bool forceSinglePart,
    required bool enrichText,
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/omr'));
    req.files.add(await http.MultipartFile.fromPath('file', filePath));
    req.fields['engine'] = engine;
    req.fields['pages'] = pages;
    req.fields['clean_pencil'] = cleanPencil.toString();
    req.fields['force_single_part'] = forceSinglePart.toString();
    req.fields['enrich_text'] = enrichText.toString();
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> runJianpuOmr({
    required String filePath,
    required String pages,
    required String partName,
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/omr-jianpu'));
    req.files.add(await http.MultipartFile.fromPath('file', filePath));
    req.fields['pages'] = pages;
    req.fields['part_name'] = partName;
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> splitScore({
    String? filePath,
    String? jobId,
    String? sourceFilename,
    String? revision,
    required bool splitDivisi,
    required bool addMultirest,
    bool optimizePageTurns = true,
    String parts = '',
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/split'));
    if (revision != null) req.fields['revision'] = revision;
    if (filePath != null) {
      req.files.add(await http.MultipartFile.fromPath('file', filePath));
    } else if (jobId != null && sourceFilename != null) {
      req.fields['job_id'] = jobId;
      req.fields['source_filename'] = sourceFilename;
    }
    req.fields['split_divisi'] = splitDivisi.toString();
    req.fields['add_multirest'] = addMultirest.toString();
    req.fields['optimize_page_turns'] = optimizePageTurns.toString();
    req.fields['parts'] = parts;
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> mergeParts({
    required List<String> filePaths,
    required String title,
    required bool stripCues,
    required bool orchestralSort,
    required String scoreMode,
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/merge'));
    for (final fp in filePaths) {
      req.files.add(await http.MultipartFile.fromPath('files', fp));
    }
    req.fields['title'] = title;
    req.fields['strip_cues'] = stripCues.toString();
    req.fields['orchestral_sort'] = orchestralSort.toString();
    req.fields['score_mode'] = scoreMode;
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> convertClef({
    required String jobId,
    required String sourceFilename,
    String? revision,
    required String targetClef,
    required int octaveShift,
    required String measureRange,
    String parts = '',
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/clef'));
    if (revision != null) req.fields['revision'] = revision;
    req.fields['job_id'] = jobId;
    req.fields['source_filename'] = sourceFilename;
    req.fields['target_clef'] = targetClef;
    req.fields['octave_shift'] = octaveShift.toString();
    req.fields['measure_range'] = measureRange;
    req.fields['parts'] = parts;
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> transposeScore({
    required String jobId,
    required String sourceFilename,
    String? revision,
    required String interval,
    required String measureRange,
    String parts = '',
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/transpose'));
    if (revision != null) req.fields['revision'] = revision;
    req.fields['job_id'] = jobId;
    req.fields['source_filename'] = sourceFilename;
    req.fields['interval'] = interval;
    req.fields['measure_range'] = measureRange;
    req.fields['parts'] = parts;
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> getMeasureDetail({
    required String jobId,
    required String filename,
    required String partId,
    required String measure,
  }) async {
    final uri = Uri.parse('$baseUrl/api/editor/measure').replace(queryParameters: {
      'job_id': jobId,
      'filename': filename,
      'part_id': partId,
      'measure': measure,
    });
    final resp = await http.get(uri);
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> postJson(String path, Map<String, dynamic> body) async {
    final resp = await http.post(
      Uri.parse('$baseUrl$path'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode(body),
    );
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> toJianpu({
    required String jobId,
    required String sourceFilename,
    String? revision,
    required String mode,
    int partIndex = 0,
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/jianpu/from-musicxml'));
    if (revision != null) req.fields['revision'] = revision;
    req.fields['job_id'] = jobId;
    req.fields['source_filename'] = sourceFilename;
    req.fields['mode'] = mode;
    req.fields['part_index'] = partIndex.toString();
    final resp = await http.Response.fromStream(await req.send());
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> prepareLiveMs4({
    required String jobId,
    required String filename,
    required String lang,
    String? revision,
  }) async {
    return postJson('/api/ms4/prepare-live', {
      'revision': ?revision,
      'job_id': jobId,
      'filename': filename,
      'lang': lang,
    });
  }

  Future<Map<String, dynamic>> syncFromLiveMs4({
    required String jobId,
    required String filename,
    required String msczFilename,
    String? revision,
  }) async {
    return postJson('/api/ms4/sync-from-live', {
      'job_id': jobId,
      'filename': filename,
      'mscz_filename': msczFilename,
      'revision': ?revision,
    });
  }

  Future<Map<String, dynamic>> checkUpdates({String channel = 'stable'}) async {
    final uri = Uri.parse('$baseUrl/api/update/check').replace(
      queryParameters: {'channel': channel},
    );
    final resp = await http.get(uri).timeout(const Duration(seconds: 25));
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> downloadUpdate({
    required String assetUrl,
    required String assetName,
    String? sha256Url,
    int expectedSize = 0,
    bool launch = true,
  }) async {
    return postJson('/api/update/download', {
      'asset_url': assetUrl,
      'asset_name': assetName,
      'sha256_url': sha256Url,
      'expected_size': expectedSize,
      'launch': launch,
    });
  }

  Future<Map<String, dynamic>> startUpdateDownload({
    required String assetUrl,
    required String assetName,
    String? sha256Url,
    int expectedSize = 0,
    bool launch = true,
  }) async {
    return postJson('/api/update/download/start', {
      'asset_url': assetUrl,
      'asset_name': assetName,
      'sha256_url': sha256Url,
      'expected_size': expectedSize,
      'launch': launch,
    });
  }

  Future<Map<String, dynamic>> getUpdateDownloadStatus() async {
    final resp = await http.get(Uri.parse('$baseUrl/api/update/download/status'));
    return _decodeResponse(resp);
  }

  Future<Map<String, dynamic>> cancelUpdateDownload() async {
    return postJson('/api/update/download/cancel', {});
  }

  Future<Map<String, dynamic>> getTheoryAndSymbols() async {
    final resp = await http.get(Uri.parse('$baseUrl/api/theory'));
    return _decodeResponse(resp);
  }

  String previewPngUrl(String jobId, String filename, int page, int revision) {
    final encoded = Uri.encodeComponent(filename);
    return '$baseUrl/api/jobs/$jobId/preview-png/$encoded?page=$page&dpi=185&r=$revision';
  }

  String fullUrl(String relPath) => relPath.startsWith('http') ? relPath : '$baseUrl$relPath';

  // Reject missing or incomplete containers before touching the selected file.
  // MusicXML may be UTF-16. Tags and file markers use ASCII in either encoding.
  static void _checkExport(Uri uri, File destination, List<int> bytes) {
    if (bytes.isEmpty) throw const FormatException('Empty score export');
    final name = uri.pathSegments.isEmpty ? '' : uri.pathSegments.last;
    final suffix = p.extension(name).isNotEmpty ? p.extension(name) : p.extension(destination.path);
    final head = latin1.decode(bytes.take(65536).toList());
    final offset = bytes.length > 65557 ? bytes.length - 65557 : 0;
    final tail = latin1.decode(bytes.sublist(offset));
    switch (suffix.toLowerCase()) {
      case '.pdf':
        if (!head.startsWith('%PDF-') || !tail.trimRight().endsWith('%%EOF')) {
          throw const FormatException('Incomplete PDF export');
        }
        break;
      case '.mscz':
      case '.mxl':
      case '.zip':
        final footer = tail.lastIndexOf('PK\x05\x06');
        if (!head.startsWith('PK\x03\x04') || footer < 0 || footer + 22 > tail.length ||
            footer + 22 + tail.codeUnitAt(footer + 20) + 256 * tail.codeUnitAt(footer + 21) != tail.length) {
          throw const FormatException('Incomplete score archive');
        }
        if (suffix.toLowerCase() == '.mscz' && !head.contains('.mscx') && !tail.contains('.mscx')) {
          throw const FormatException('Missing MuseScore document');
        }
        break;
      case '.xml':
      case '.musicxml':
        if (!head.replaceAll('\x00', '').contains('<score-partwise') ||
            !tail.replaceAll('\x00', '').contains('</score-partwise>')) {
          throw const FormatException('Incomplete MusicXML export');
        }
        break;
    }
  }

  Future<File> downloadToPath(String relUrl, String savePath) async {
    final uri = Uri.parse(fullUrl(relUrl));
    final file = File(savePath);
    final before = await file.stat();
    final resp = await http.get(uri);
    if (resp.statusCode == HttpStatus.conflict) {
      throw Exception('谱面已更新，请重新载入后导出。Score changed. Reload before exporting.');
    }
    if (resp.statusCode != HttpStatus.ok) {
      throw Exception('HTTP ${resp.statusCode}');
    }
    _checkExport(uri, file, resp.bodyBytes);
    await file.parent.create(recursive: true);
    final pending = File(p.join(file.parent.path, '.gm-$pid-${DateTime.now().microsecondsSinceEpoch}.part'));
    await pending.create(exclusive: true);
    try {
      await pending.writeAsBytes(resp.bodyBytes, flush: true);
      if (await pending.length() != resp.bodyBytes.length) throw const FileSystemException('Incomplete export');
      final now = await file.stat();
      if (now.type != before.type || now.modified != before.modified || now.size != before.size) {
        throw FileSystemException('Destination changed during export', savePath);
      }
      return await pending.rename(file.path);
    } finally {
      if (await pending.exists()) await pending.delete();
    }
  }

  String? resolveJobFilePath(String jobId, String filename) {
    final base = _dataRoot ?? _appRoot;
    if (base == null) return null;
    final candidate = p.join(base, 'workspace_runs', jobId, filename);
    return File(candidate).existsSync() ? candidate : null;
  }
}

typedef VoidCallback = void Function();

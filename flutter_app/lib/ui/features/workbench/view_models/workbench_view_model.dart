import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path/path.dart' as p;

import '../../../../data/services/backend_service.dart';
import '../../../../data/services/ms4_embed_service.dart';
import '../../../../data/services/rust_engine_service.dart';
import '../../../../domain/models/score_models.dart';
import '../../../core/l10n/app_strings.dart';

enum WorkspaceTab { omr, splitMerge, editor, jianpu, symbols, about }

enum CanvasViewMode { ms4Interactive, verovioPreview, splitCompare }

class EditHistoryRecord {
  const EditHistoryRecord({required this.label, required this.badge});
  final String label;
  final String badge;
}

// The split/merge panel is removed from the widget tree on each tab
// change. Keep its inputs for exactly as long as the associated results.
class SplitMergeDraft {
  String? splitFilePath;
  bool splitDivisi = false;
  bool addMultirest = true;
  bool optimizeTurns = true;
  final mergeFiles = <String>[];
  String title = 'Merged Orchestral Full Score';
  bool stripCues = true;
  bool orchestralSort = true;
  String scoreMode = 'written';
}

class TransformDraft {
  String clef = 'treble';
  int octave = 0;
  String bars = '';
  String interval = 'P8';
  bool selectionOnly = false;
}

class WorkbenchViewModel extends ChangeNotifier {
  WorkbenchViewModel({
    required RustEngineService rustEngine,
    required this._backend,
    Ms4EmbedService? ms4Embed,
  })  : _rust = rustEngine,
        _ms4Embed = ms4Embed ?? Ms4EmbedService() {
    _ms4Embed.onEmbedded = () {
      _ms4Embedded = true;
      _ms4Booting = false;
      _pushMs4Bounds();
      notifyListeners();
    };
    _ms4Embed.onClosed = () {
      _ms4Embedded = false;
      _ms4Booting = false;
      notifyListeners();
    };
    _ms4Embed.onRequestClose = () {
      final cb = onClosePromptRequested;
      if (cb != null) {
        cb();
      } else {
        restoreMs4OverlayAfterDialog();
        _liveFailure(s.t('请先保存乐谱，再尝试退出', 'Save your score and try closing again.'));
      }
    };
    _ms4Embed.onError = (err) {
      _ms4Embedded = false;
      _ms4Booting = false;
      _canvasMode = CanvasViewMode.verovioPreview;
      _errorMessage = err;
      notifyListeners();
    };
  }

  final RustEngineService _rust;
  final BackendService _backend;
  final Ms4EmbedService _ms4Embed;

  VoidCallback? onClosePromptRequested;

  AppLang _lang = AppLang.zh;
  AppLang get lang => _lang;
  S get s => S(_lang);

  int _audioGeneration = 0;
  String? _audioNotice;
  bool _isPlayingAudio = false;
  bool get isPlayingAudio => _isPlayingAudio;

  WorkspaceTab _tab = WorkspaceTab.editor;
  WorkspaceTab get tab => _tab;

  // Single-window embedded MuseScore 4 state
  CanvasViewMode _canvasMode = CanvasViewMode.ms4Interactive;
  CanvasViewMode get canvasMode => _canvasMode;
  bool get compareOriginal => _canvasMode == CanvasViewMode.splitCompare;

  bool _showMs4MenuBar = false;
  bool get showMs4MenuBar => _showMs4MenuBar;

  bool _ms4Booting = false;
  bool get ms4Booting => _ms4Booting;

  bool _ms4Embedded = false;
  bool get ms4Embedded => _ms4Embedded;

  bool _ms4TempHidden = false;

  int _ms4X = 0;
  int _ms4Y = 0;
  int _ms4W = 0;
  int _ms4H = 0;
  double _dpr = 1.0;

  String? _liveMsczPath;
  String? _liveMsczFilename;
  DateTime? _lastLiveMtime;
  String? _liveLoadedKey;
  Timer? _liveWatchTimer;
  bool _syncingLive = false;
  bool _savingLive = false;

  bool _initializing = true;
  Future<void>? _starting;
  Future<void>? _shutdown;
  bool _closing = false;
  String? _initialScorePath;
  int _workGeneration = 0;

  @override
  void notifyListeners() {
    if (!_closing) super.notifyListeners();
  }

  @override
  void dispose() {
    unawaited(shutdown());
    super.dispose();
  }
  bool get initializing => _initializing;

  bool _busy = false;
  bool get busy => _busy;

  String _busyMessage = '';
  String get busyMessage => _busyMessage;

  String? _statusToast;
  String? get statusToast => _statusToast;

  String? _errorMessage;
  String? get errorMessage => _errorMessage;

  EngineHealth _health = const EngineHealth(
    rustReady: false,
    rustVersion: '...',
    backendReady: false,
    homrReady: false,
    audiverisReady: false,
    musescorePath: null,
    handwrittenTier3Ready: false,
  );
  EngineHealth get health => _health;

  ScoreDocument? _doc;
  String? _backendRevision;
  ScoreDocument? get doc => _doc;

  int _currentPage = 1;
  int get currentPage => _currentPage;

  double _zoom = 1.0;
  double get zoom => _zoom;

  String _selectedPartId = 'P1';
  String get selectedPartId => _selectedPartId;

  String _selectedMeasure = '1';
  String get selectedMeasure => _selectedMeasure;

  int _measureRequest = 0;
  MeasureDetail? _measureDetail;
  MeasureDetail? get measureDetail => _measureDetail;

  int? _selectedNoteIndex;
  int? get selectedNoteIndex => _selectedNoteIndex;

  final List<EditHistoryRecord> _editLog = [];
  List<EditHistoryRecord> get editLog => List.unmodifiable(_editLog);

  // OMR state
  String? _omrSelectedFile;
  String? get omrSelectedFile => _omrSelectedFile;
  RustImagePrep? _rustImagePrep;
  RustImagePrep? get rustImagePrep => _rustImagePrep;
  String _omrSummary = '';
  String get omrSummary => _omrSummary;
  int _inputRevision = 0;
  String? _scanResultJob;
  bool get hasCurrentScanResult => _scanResultJob != null && _scanResultJob == _doc?.jobId;

  // Split & Merge state
  List<SplitPartItem> _splitResults = [];
  final splitDraft = SplitMergeDraft();
  TransformDraft _transformDraft = TransformDraft();
  TransformDraft get transformDraft => _transformDraft;
  List<SplitPartItem> get splitResults => _splitResults;
  String? _splitZipUrl;
  String? get splitZipUrl => _splitZipUrl;
  int _splitRequest = 0;
  bool _splitFromDoc = false;

  void clearSplitResults() {
    _splitRequest++;
    _splitResults = [];
    _splitZipUrl = null;
    _splitFromDoc = false;
    notifyListeners();
  }

  // Jianpu state
  String _jianpuMode = 'movable';
  String get jianpuMode => _jianpuMode;
  String _jianpuText = "1=D 4/4\n| 5 3 4 5 | 6 5 4 3 | 2 - 1 - |";
  String get jianpuText => _jianpuText;
  String _jianpuPart = 'Violin I';
  String get jianpuPart => _jianpuPart;
  String _jianpuTitle = 'Jianpu Score';
  String get jianpuTitle => _jianpuTitle;
  int _draftRevision = 0;
  bool _draftEdited = false;
  bool get hasEditedJianpuDraft => _draftEdited && _jianpuText.trim().isNotEmpty;

  void editJianpuDraft(String text, String title, String part, {bool fromUser = true}) {
    _draftRevision++;
    _draftEdited = fromUser;
    _jianpuText = text;
    _jianpuTitle = title;
    _jianpuPart = part;
    _jianpuPngUrl = null;
    notifyListeners();
  }
  String? _jianpuPngUrl;
  String? get jianpuPngUrl => _jianpuPngUrl;

  // Keep unsubmitted text for this session when the symbols tab is removed.
  var symbolDraft = (raw: '', canonical: '', meaning: '', origin: 'DE/RU/Personal');
  int _symbolRead = 0;

  // Custom symbols & multilingual reference
  List<Map<String, dynamic>> _customSymbols = [];
  List<Map<String, dynamic>> get customSymbols => _customSymbols;
  Map<String, dynamic> _multilingualMarkings = {};
  Map<String, dynamic> get multilingualMarkings => _multilingualMarkings;

  // GitHub Releases updater state
  String _updateChannel = 'stable';
  String get updateChannel => _updateChannel;
  bool _checkingUpdate = false;
  bool get checkingUpdate => _checkingUpdate;
  bool _downloadingUpdate = false;
  bool get downloadingUpdate => _downloadingUpdate;
  Map<String, dynamic>? _updateInfo;
  Map<String, dynamic>? get updateInfo => _updateInfo;
  Map<String, dynamic>? _updateDownloadProgress;
  Map<String, dynamic>? get updateDownloadProgress => _updateDownloadProgress;
  Timer? _updatePollTimer;
  int _updateEpoch = 0;
  bool _startingUpdate = false;
  bool get startingUpdate => _startingUpdate;
  String? _engineVersion;
  String? get engineVersion => _engineVersion;

  bool get hasBuiltInMs4 =>
      _health.musescorePath != null && _health.musescorePath!.isNotEmpty;

  String? get currentPreviewPngUrl {
    final d = _doc;
    if (d == null) return null;
    return _versionedUrl(_backend.previewPngUrl(d.jobId, d.filename, _currentPage, d.revision));
  }

  String _versionedUrl(String url) {
    final revision = _backendRevision;
    if (revision == null) return url;
    final uri = Uri.parse(url);
    return uri.replace(queryParameters: {...uri.queryParameters, 'revision': revision}).toString();
  }

  String? get fullOriginalScanUrl {
    final u = _doc?.originalScanUrl;
    if (u == null || u.isEmpty) return null;
    return _backend.fullUrl(u);
  }

  String? get fullJianpuPngUrl {
    if (_jianpuPngUrl == null || _jianpuPngUrl!.isEmpty) return null;
    return _backend.fullUrl(_jianpuPngUrl!);
  }

  bool get _shouldShowEmbeddedMs4 =>
      _tab == WorkspaceTab.editor &&
      _canvasMode == CanvasViewMode.ms4Interactive &&
      !_ms4TempHidden &&
      _doc != null &&
      hasBuiltInMs4 &&
      _ms4W > 24 &&
      _ms4H > 24;

  int get _cropTopPx => _showMs4MenuBar ? 0 : (72 * _dpr).round();

  void _pushMs4Bounds() {
    _ms4Embed.setBounds(
      x: _ms4X,
      y: _ms4Y,
      width: _ms4W,
      height: _ms4H,
      cropTop: _cropTopPx,
      visible: _shouldShowEmbeddedMs4,
    );
  }

  void updateMs4ViewportRect({
    required int x,
    required int y,
    required int width,
    required int height,
    required double dpr,
  }) {
    if (_ms4X == x && _ms4Y == y && _ms4W == width && _ms4H == height && _dpr == dpr) {
      return;
    }
    _ms4X = x;
    _ms4Y = y;
    _ms4W = width;
    _ms4H = height;
    _dpr = dpr;
    _pushMs4Bounds();
    if (_shouldShowEmbeddedMs4 && !_ms4Embedded && !_ms4Booting && _doc != null) {
      _openCurrentInEmbeddedMs4();
    }
  }

  void setEmbeddedMs4TemporarilyHidden(bool hidden) {
    if (_ms4TempHidden == hidden) return;
    _ms4TempHidden = hidden;
    _pushMs4Bounds();
  }

  void toggleMs4MenuBar() {
    _showMs4MenuBar = !_showMs4MenuBar;
    _pushMs4Bounds();
    notifyListeners();
  }

  Future<void> setCanvasMode(CanvasViewMode mode) async {
    if (mode == CanvasViewMode.ms4Interactive && !hasBuiltInMs4) {
      _canvasMode = CanvasViewMode.verovioPreview;
      notifyListeners();
      return;
    }
    if (_canvasMode == CanvasViewMode.ms4Interactive && mode != CanvasViewMode.ms4Interactive) {
      if (!await _syncIfLiveModified()) return;
    }
    _canvasMode = mode;
    _pushMs4Bounds();
    notifyListeners();
    if (mode == CanvasViewMode.ms4Interactive && _doc != null) {
      final key = '${_doc!.jobId}|${_doc!.filename}|${_doc!.revision}|${_lang.name}';
      if (!_ms4Embedded || _liveLoadedKey != key) {
        await _openCurrentInEmbeddedMs4();
      }
    }
  }

  void selectTab(WorkspaceTab next) {
    final leavingEditor = _tab == WorkspaceTab.editor && next != WorkspaceTab.editor;
    _tab = next;
    _pushMs4Bounds();
    if (leavingEditor) {
      unawaited(_syncIfLiveModified());
    }
    if (next == WorkspaceTab.symbols && _multilingualMarkings.isEmpty) {
      refreshTheoryAndSymbols();
    }
    notifyListeners();
  }

  bool _choosingFile = false;

  Future<T?> chooseFile<T>(Future<T?> Function() prompt, {bool bindScore = false}) async {
    if (_choosingFile || _busy || _closing) return null;
    final score = _doc;
    final workspace = _tab;
    _choosingFile = true;
    try {
      final selected = await prompt();
      if (selected == null || _closing) return null;
      if (_busy || _tab != workspace || (bindScore && !identical(score, _doc))) {
        _liveFailure(s.t('乐谱或工作区已变化，请重新选择文件',
            'The score or workspace changed. Choose the file again.'));
        return null;
      }
      return selected;
    } catch (error) {
      _liveFailure(error.toString().replaceFirst('Exception: ', ''));
      return null;
    } finally {
      _choosingFile = false;
    }
  }

  void clearMessages() {
    _errorMessage = null;
    _statusToast = null;
    notifyListeners();
  }

  void setZoom(double next) {
    _zoom = next.clamp(0.6, 2.2);
    notifyListeners();
  }

  void setPage(int p) {
    final maxP = _doc?.totalPages ?? 1;
    _currentPage = p.clamp(1, maxP < 1 ? 1 : maxP);
    notifyListeners();
  }

  void toggleCompareOriginal(bool value) {
    setCanvasMode(value ? CanvasViewMode.splitCompare : CanvasViewMode.verovioPreview);
  }

  void selectNoteRow(int? idx) {
    _selectedNoteIndex = idx;
    notifyListeners();
  }

  void toggleLanguage() {
    _lang = _lang == AppLang.zh ? AppLang.en : AppLang.zh;
    _saveLanguagePref();
    notifyListeners();
    // The embedded score may be dirty. A shell language change never replaces it.
  }

  void _loadLanguagePref() {
    try {
      final f = File(p.join(_backend.userDataDir, 'settings.json'));
      if (f.existsSync()) {
        final j = jsonDecode(f.readAsStringSync()) as Map;
        if (j['lang'] == 'en') {
          _lang = AppLang.en;
        }
      }
    } catch (_) {}
    try {
      final cf = File(p.join(_backend.userDataDir, 'update-channel.txt'));
      if (cf.existsSync() && cf.readAsStringSync().trim() == 'beta') {
        _updateChannel = 'beta';
      }
    } catch (_) {}
  }

  void setUpdateChannel(String channel) {
    if (_downloadingUpdate || _checkingUpdate) return;
    final next = channel == 'beta' ? 'beta' : 'stable';
    if (next == _updateChannel) return;
    _updateChannel = next;
    _updateInfo = null;
    _updateDownloadProgress = null;
    _statusToast = null;
    _errorMessage = null;
    try {
      final cf = File(p.join(_backend.userDataDir, 'update-channel.txt'));
      cf.parent.createSync(recursive: true);
      cf.writeAsStringSync(_updateChannel, flush: true);
    } catch (_) {}
    notifyListeners();
  }

  Future<void> checkForUpdates() async {
    if (_checkingUpdate || _downloadingUpdate) return;
    _checkingUpdate = true;
    _updateInfo = null;
    _updateDownloadProgress = null;
    _statusToast = null;
    _errorMessage = null;
    notifyListeners();
    try {
      final res = await _backend.checkUpdates(channel: _updateChannel);
      if (res['channel'] != null && res['channel'] != _updateChannel) {
        throw Exception(s.t('更新通道已变化，请重新检查', 'Update channel changed. Check again.'));
      }
      _engineVersion = res['current_version']?.toString() ?? _engineVersion;
      final current = _engineVersion ?? '—';
      final latest = res['latest_version'];
      if (latest == null || latest.toString().trim().isEmpty) {
        throw Exception(s.t('此通道暂无可识别的版本', 'No matching release in this channel.'));
      }
      _updateInfo = res;
      if (res['update_available'] == true) {
        _statusToast = s.t(
          '发现新版本 V${res['latest_version']}（来自 GitHub 仓库）',
          'Update V${res['latest_version']} available on GitHub Releases',
        );
      } else {
        _statusToast = s.t('当前 V$current · 通道最新 V$latest', 'Current V$current · Latest V$latest');
      }
    } catch (e) {
      _errorMessage = e.toString().replaceFirst('Exception: ', '');
    } finally {
      _checkingUpdate = false;
      notifyListeners();
    }
  }

  Future<void> downloadAndLaunchUpdate({
    required String assetUrl,
    required String assetName,
    String? sha256Url,
    int expectedSize = 0,
  }) async {
    if (_downloadingUpdate || _checkingUpdate || _busy) return;
    final info = _updateInfo;
    if (info == null || info['update_available'] != true || info['asset_url'] != assetUrl ||
        info['asset_name'] != assetName || info['sha256_url'] != sha256Url ||
        sha256Url != '$assetUrl.sha256') {
      _liveFailure(s.t('请重新检查更新和校验文件', 'Check for updates and checksum again.'));
      return;
    }
    if (!await _syncIfLiveModified() || _downloadingUpdate || info != _updateInfo) return;
    final epoch = ++_updateEpoch;
    _downloadingUpdate = true;
    _startingUpdate = true;
    _statusToast = null;
    _errorMessage = null;
    _updateDownloadProgress = {
      'state': 'downloading',
      'asset_name': assetName,
      'downloaded_bytes': 0,
      'total_bytes': expectedSize,
      'percent': 0.0,
      'speed_bps': 0.0,
      'eta_seconds': null,
    };
    notifyListeners();
    try {
      final init = await _backend.startUpdateDownload(
        assetUrl: assetUrl,
        assetName: assetName,
        sha256Url: sha256Url,
        expectedSize: expectedSize,
        launch: true,
      );
      if (epoch != _updateEpoch) return;
      _startingUpdate = false;
      _applyUpdateProgress(init);
    } catch (e) {
      if (epoch != _updateEpoch) return;
      _startingUpdate = false;
      _downloadingUpdate = false;
      _updateDownloadProgress = null;
      _errorMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  void _applyUpdateProgress(Map<String, dynamic> progress) {
    _updateDownloadProgress = progress;
    final phase = progress['state'];
    _downloadingUpdate = phase == 'downloading' || phase == 'verifying';
    _errorMessage = null;
    _statusToast = null;
    if (_downloadingUpdate) {
      _scheduleUpdatePoll();
    } else if (phase == 'completed' && progress['sha256_verified'] == true) {
      _statusToast = progress['launched'] == true
          ? s.t('新版安装程序已校验并启动', 'Verified update installer launched')
          : s.t('安装包已校验，尚未启动', 'Installer verified. Launch pending.');
    } else if (phase == 'cancelled') {
      _statusToast = s.t('已取消下载更新', 'Update download cancelled');
    } else {
      _errorMessage = progress['error']?.toString() ?? s.t('无法确认更新结果', 'Update status unknown');
    }
    notifyListeners();
  }

  void _scheduleUpdatePoll({bool retry = false}) {
    if (_closing) return;
    _updatePollTimer?.cancel();
    final epoch = _updateEpoch;
    _updatePollTimer = Timer(Duration(milliseconds: retry ? 1500 : 350), () async {
      try {
        final result = await _backend.getUpdateDownloadStatus();
        if (epoch == _updateEpoch) _applyUpdateProgress(result);
      } catch (e) {
        if (epoch != _updateEpoch) return;
        _errorMessage = e.toString().replaceFirst('Exception: ', '');
        _scheduleUpdatePoll(retry: true);
        notifyListeners();
      }
    });
  }

  Future<void> cancelUpdateDownload() async {
    if (!_downloadingUpdate || _startingUpdate) return;
    final epoch = ++_updateEpoch;
    _updatePollTimer?.cancel();
    try {
      final result = await _backend.cancelUpdateDownload();
      if (epoch == _updateEpoch) _applyUpdateProgress(result);
    } catch (e) {
      if (epoch != _updateEpoch) return;
      _errorMessage = e.toString().replaceFirst('Exception: ', '');
      _scheduleUpdatePoll(retry: true);
      notifyListeners();
    }
  }

  void _saveLanguagePref() {
    try {
      final f = File(p.join(_backend.userDataDir, 'settings.json'));
      f.parent.createSync(recursive: true);
      final settings = f.existsSync()
          ? Map<String, dynamic>.from(jsonDecode(f.readAsStringSync()) as Map)
          : <String, dynamic>{};
      settings['lang'] = _lang == AppLang.en ? 'en' : 'zh';
      f.writeAsStringSync(jsonEncode(settings), flush: true);
    } catch (_) {}
  }

  Future<void> initialize({String? initialScorePath}) {
    if (_closing || _busy) return Future.value();
    _initialScorePath ??= initialScorePath;
    return _starting ??= _initialize().whenComplete(() => _starting = null);
  }

  Future<void> _initialize() async {
    final generation = _workGeneration;
    _errorMessage = null;
    _loadLanguagePref();
    _initializing = true;
    notifyListeners();

    final (rustInfo, started) = await (
      _rust.checkHealth().onError((_, _) => (ready: false, version: 'unavailable')),
      _backend.ensureStarted().onError((Object error, _) {
        _errorMessage = error.toString();
        return false;
      }),
    ).wait;
    if (_closing) return;
    var backendOk = started;

    bool homr = false;
    bool audiveris = false;
    String? ms4;
    bool tier3 = false;

    if (backendOk) {
      try {
        final st = await _backend.getStatus();
        _engineVersion = st['version']?.toString();
        final eng = Map<String, dynamic>.from((st['engines'] as Map?) ?? {});
        homr = eng['homr_available'] == true;
        audiveris = eng['audiveris_available'] == true;
        ms4 = (eng['musescore_exe'] ?? eng['musescore_path'])?.toString();
        tier3 = st['handwritten_tier3_available'] == true;
      } catch (error) {
        backendOk = false;
        _errorMessage = error.toString();
      }
    }
    if (_closing) return;
    if (!backendOk) {
      _errorMessage ??= s.t('乐谱服务未能启动', 'Score service did not start');
    }

    _health = EngineHealth(
      rustReady: rustInfo.ready,
      rustVersion: rustInfo.version,
      backendReady: backendOk,
      homrReady: homr,
      audiverisReady: audiveris,
      musescorePath: ms4,
      handwrittenTier3Ready: tier3,
    );
    if (!hasBuiltInMs4) {
      _canvasMode = CanvasViewMode.verovioPreview;
    }
    _initializing = false;
    notifyListeners();

    if (backendOk && !_closing) {
      _startLiveFileWatcher();
      final initialScorePath = _initialScorePath;
      _initialScorePath = null;
      if (_doc != null || _busy || generation != _workGeneration) {
        unawaited(refreshTheoryAndSymbols());
        return;
      }
      if (initialScorePath != null && File(initialScorePath).existsSync()) {
        await openMusicXmlFile(initialScorePath);
      } else {
        try {
          // Skip invisible Verovio SVG pre-render when opening straight into embedded MS4!
          final demo = await _backend.loadDemoScore(renderSvg: !hasBuiltInMs4);
          if (!_closing && !_busy && generation == _workGeneration && _doc == null) {
            await _applyScoreResponse(demo, reloadEmbeddedMs4: true, demoGeneration: generation);
          }
        } catch (error) {
          if (!_closing && generation == _workGeneration) _liveFailure(error.toString());
        }
      }
      if (!_closing) unawaited(refreshTheoryAndSymbols());
    }
  }

  void _startLiveFileWatcher() {
    _liveWatchTimer?.cancel();
    _liveWatchTimer = Timer.periodic(const Duration(milliseconds: 1400), (_) {
      if (_syncingLive || _savingLive || _busy || !_ms4Embedded) return;
      final path = _liveMsczPath;
      final prev = _lastLiveMtime;
      if (path == null || prev == null) return;
      try {
        final f = File(path);
        if (!f.existsSync()) return;
        final mtime = f.lastModifiedSync();
        if (mtime != prev) {
          unawaited(syncFromEmbeddedMs4(silent: false));
        }
      } catch (_) {}
    });
  }

  Future<void> _openCurrentInEmbeddedMs4() async {
    final d = _doc;
    if (_closing || d == null || !hasBuiltInMs4 || _ms4W <= 24 || _ms4H <= 24) return;
    final key = '${d.jobId}|${d.filename}|${d.revision}|${_lang.name}';
    if (_ms4Booting && _liveLoadedKey == key) return;

    _ms4Booting = true;
    _ms4Embedded = false;
    _liveLoadedKey = key;
    notifyListeners();

    try {
      final prep = await _backend.prepareLiveMs4(
        jobId: d.jobId,
        revision: _backendRevision,
        filename: d.filename,
        lang: _lang == AppLang.zh ? 'zh' : 'en',
      );
      if (_liveLoadedKey != key || _doc != d) return;
      final msczPath = prep['mscz_path']?.toString();
      final msczFilename = prep['mscz_filename']?.toString();
      final exePath = prep['musescore_exe']?.toString() ?? _health.musescorePath;
      if (msczPath == null || exePath == null) {
        _ms4Booting = false;
        notifyListeners();
        return;
      }
      _liveMsczPath = msczPath;
      _liveMsczFilename = msczFilename;
      _lastLiveMtime = File(msczPath).lastModifiedSync();

      final ok = await _ms4Embed.openScore(
        exePath: exePath,
        filePath: msczPath,
        x: _ms4X,
        y: _ms4Y,
        width: _ms4W,
        height: _ms4H,
        cropTop: _cropTopPx,
        visible: _shouldShowEmbeddedMs4,
      );
      if (!ok && _liveLoadedKey == key) {
        _ms4Booting = false;
        _liveMsczPath = null;
        _liveMsczFilename = null;
        _lastLiveMtime = null;
        _liveFailure(s.t('未能打开内置编辑器，请检查是否有修改尚未保存',
            'Could not open the embedded editor. Check for unsaved changes.'));
      }
    } catch (e) {
      if (_closing || _liveLoadedKey != key || _doc != d) return;
      _ms4Booting = false;
      _errorMessage = e.toString().replaceFirst('Exception: ', '');
      notifyListeners();
    }
  }

  bool _liveFailure(String message) {
    _errorMessage = message;
    _statusToast = null;
    notifyListeners();
    return false;
  }

  Future<bool> saveAndSyncEmbeddedMs4() async {
    final path = _liveMsczPath;
    final score = _doc;
    if (!_ms4Embedded || path == null || score == null || _savingLive || _syncingLive) {
      return _liveFailure(s.t('编辑器未就绪，请稍后再保存', 'Editor not ready. Please retry saving.'));
    }
    _savingLive = true;
    try {
      final file = File(path);
      final before = file.lastModifiedSync();
      final dirty = await _ms4Embed.hasUnsavedChanges();
      if (dirty == null || !await _ms4Embed.sendSave()) {
        return _liveFailure(s.t('保存指令未送达，乐谱仍保持打开', 'Save could not be sent. Score kept open.'));
      }
      // The shortcut only starts a save. Wait for both the editor and the file.
      for (int i = 0; i < 80; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 100));
        if (!_ms4Embedded || _liveMsczPath != path || _doc != score) break;
        if (!file.existsSync() || file.lengthSync() == 0) continue;
        if (dirty && file.lastModifiedSync() == before) continue;
        if (await _ms4Embed.hasUnsavedChanges() == false) {
          return await syncFromEmbeddedMs4();
        }
      }
      return _liveFailure(s.t('未确认写入乐谱，请检查保存状态后重试', 'Save not confirmed. Check the score and retry.'));
    } catch (e) {
      return _liveFailure(e.toString());
    } finally {
      _savingLive = false;
    }
  }

  void restoreMs4OverlayAfterDialog() {
    _pushMs4Bounds();
  }

  Future<void> confirmExitWithoutSaving() async {
    await _ms4Embed.confirmClose();
  }

  Future<void> saveAndConfirmExit() async {
    _pushMs4Bounds();
    await Future<void>.delayed(const Duration(milliseconds: 120));
    if (!await saveAndSyncEmbeddedMs4()) return;
    if (!await _ms4Embed.confirmSavedClose()) {
      _liveFailure(s.t('存在未确认的修改，已取消退出', 'Unconfirmed edits. Close cancelled.'));
    }
  }

  Future<bool> _syncIfLiveModified() async {
    if (_closing || _busy) return false;
    if (_savingLive || _syncingLive) {
      return _liveFailure(s.t('正在保存乐谱，请稍后重试', 'Score is being saved. Please retry.'));
    }
    final path = _liveMsczPath;
    final prev = _lastLiveMtime;
    if (path == null || prev == null) return true;
    try {
      if (_ms4Embedded && await _ms4Embed.hasUnsavedChanges() != false) {
        return _liveFailure(s.t('请先在内置编辑器保存修改', 'Save changes in the embedded editor first.'));
      }
      if (File(path).lastModifiedSync() != prev) {
        return await syncFromEmbeddedMs4(silent: true);
      }
      return true;
    } catch (e) {
      return _liveFailure(e.toString());
    }
  }

  Future<bool> syncFromEmbeddedMs4({bool silent = false}) async {
    final d = _doc;
    final msczName = _liveMsczFilename;
    final path = _liveMsczPath;
    if (d == null || path == null || msczName == null || _syncingLive) return false;
    _syncingLive = true;
    try {
      final observed = File(path).lastModifiedSync();
      final resp = await _backend.syncFromLiveMs4(
        jobId: d.jobId,
        filename: d.filename,
        msczFilename: msczName,
        revision: _backendRevision,
      );
      if (_doc != d || path != _liveMsczPath || resp['job_id'] != d.jobId ||
          resp['filename'] != d.filename || File(path).lastModifiedSync() != observed) {
        return _liveFailure(s.t('同步期间乐谱已改变，请重试', 'Score changed during sync. Retry.'));
      }
      await _applyScoreResponse(resp, reloadEmbeddedMs4: false);
      if (path != _liveMsczPath || File(path).lastModifiedSync() != observed) {
        return _liveFailure(s.t('文件仍在更新，请重新同步', 'File still changing. Please sync again.'));
      }
      _lastLiveMtime = observed;
      _errorMessage = null;
      if (!silent) {
        _statusToast = s.t('已同步内置编辑器的修改', 'Embedded score changes synced.');
      }
      notifyListeners();
      return true;
    } catch (e) {
      return _liveFailure(e.toString().replaceFirst('Exception: ', ''));
    } finally {
      _syncingLive = false;
    }
  }

  Future<bool>? _exitRequest;

  Future<bool> requestAppExit() =>
      _exitRequest ??= _requestAppExit().whenComplete(() => _exitRequest = null);

  Future<bool> _requestAppExit() async {
    if (_closing) {
      await _shutdown;
      return true;
    }
    if (_savingLive || _syncingLive || _busy) {
      return _liveFailure(s.t('当前操作尚未完成，请稍后退出', 'Wait for the current operation before exiting.'));
    }
    if (!await _ms4Embed.close() && (hasBuiltInMs4 || _ms4Embedded || _ms4Booting)) {
      if (await _ms4Embed.hasUnsavedChanges() == true) {
        _ms4Embed.onRequestClose?.call();
      } else {
        _liveFailure(s.t('无法确认内置编辑器已关闭，已取消退出', 'Editor close was not confirmed. Exit cancelled.'));
      }
      return false;
    }
    await (_shutdown ??= _finishShutdown(editorClosed: true));
    return true;
  }

  Future<void> shutdown() => _shutdown ??= _finishShutdown();

  Future<void> _finishShutdown({bool editorClosed = false}) async {
    _closing = true;
    _ms4Embed.onEmbedded = null;
    _ms4Embed.onClosed = null;
    _ms4Embed.onError = null;
    _ms4Embed.onRequestClose = null;
    onClosePromptRequested = null;
    _liveLoadedKey = null;
    _measureRequest++;
    _workGeneration++;
    ++_inputRevision;
    ++_updateEpoch;
    ++_audioGeneration;
    _updatePollTimer?.cancel();
    _liveWatchTimer?.cancel();
    try {
      if (!editorClosed) await _ms4Embed.close();
    } finally {
      await _backend.dispose();
    }
  }

  Future<void> _runBusy(String msg, Future<void> Function() task) async {
    if (_busy || _closing) return;
    _workGeneration++;
    _busy = true;
    _busyMessage = msg;
    _errorMessage = null;
    notifyListeners();
    try {
      await task();
    } catch (e) {
      _errorMessage = e.toString().replaceFirst('Exception: ', '');
    } finally {
      _busy = false;
      _busyMessage = '';
      notifyListeners();
    }
  }

  Future<void> _applyScoreResponse(
    Map<String, dynamic> resp, {
    String? originalScanUrl,
    bool bumpRevision = true,
    bool continueScore = false,
    bool reloadEmbeddedMs4 = true,
    int? demoGeneration,
  }) async {
    if (_closing) return;
    final jobId = resp['job_id'].toString();
    final filename = resp['filename'].toString();
    final render = Map<String, dynamic>.from((resp['render'] as Map?) ?? {});
    final totalPages = (render['total_pages'] as num?)?.toInt() ?? 1;
    final downloadUrl = (resp['download_url'] ?? '/api/jobs/$jobId/file/$filename').toString();
    final msczUrl = resp['mscz_url']?.toString();
    final localPath = resp['local_path']?.toString() ?? _backend.resolveJobFilePath(jobId, filename);

    String title = filename.replaceAll('.musicxml', '');
    String composer = '';
    List<PartInfo> parts = [];
    List<RehearsalMark> marks = [];
    int measureCount = 0;
    ValidationSummary? rustVal;

    if (localPath != null && File(localPath).existsSync()) {
      final insp = await _rust.inspectScore(localPath);
      if (insp != null) {
        title = insp.title;
        composer = insp.composer;
        parts = insp.parts;
        marks = insp.rehearsalMarks;
        measureCount = insp.measureCount;
      }
      rustVal = await _rust.validateScore(localPath);
    }

    if (parts.isEmpty && resp['validation'] is Map) {
      final val = Map<String, dynamic>.from(resp['validation'] as Map);
      final rawParts = (val['parts'] as List?) ?? const [];
      parts = rawParts
          .map((e) => PartInfo.fromBackendJson(Map<String, dynamic>.from(e)))
          .toList();
      measureCount = (val['measure_count'] as num?)?.toInt() ??
          (parts.isNotEmpty ? parts.first.measureCount : 0);
    }

    if (resp['validation'] is Map) {
      final report = Map<String, dynamic>.from(resp['validation'] as Map);
      if (report['error_count'] is num && report['warning_count'] is num) {
        final errors = (report['error_count'] as num).toInt();
        final warnings = (report['warning_count'] as num).toInt();
        if (rustVal == null || errors > rustVal.errorCount ||
            (errors == rustVal.errorCount && warnings > rustVal.warningCount)) {
          rustVal = ValidationSummary(
            ok: errors == 0 && report['valid'] != false,
            partCount: parts.length,
            measureCount: measureCount,
            errorCount: errors,
            warningCount: warnings,
            issues: ((report['issues'] as List?) ?? const [])
                .map((e) => ValidationIssue.fromJson(Map<String, dynamic>.from(e)))
                .toList(),
            elapsedMs: 0,
            source: 'backend',
          );
        }
      }
    }
    if (_closing || (demoGeneration != null && demoGeneration != _workGeneration)) return;
    final sameFile = _doc?.jobId == jobId && _doc?.filename == filename;
    if (_isPlayingAudio && (!sameFile || resp['changed'] != false)) {
      await _stopPreview();
    }
    if (!sameFile) {
      _scanResultJob = null;
      _omrSummary = '';
      _liveMsczPath = null;
      _liveMsczFilename = null;
      _lastLiveMtime = null;
      _liveLoadedKey = null;
      _ms4Booting = false;
      if (!continueScore) {
        _transformDraft = TransformDraft();
        _selectedMeasure = '1';
        _selectedPartId = parts.isEmpty ? 'P1' : parts.first.id;
      }
      _measureDetail = null;
      _selectedNoteIndex = null;
      _measureRequest++;
      if (originalScanUrl == null && _canvasMode == CanvasViewMode.splitCompare) {
        _canvasMode = hasBuiltInMs4 ? CanvasViewMode.ms4Interactive : CanvasViewMode.verovioPreview;
      }
    }
    if (_splitFromDoc) clearSplitResults();
    final prevRev = sameFile ? _doc!.revision : 0;
    _backendRevision = resp['revision'] as String?;
    _doc = ScoreDocument(
      jobId: jobId,
      filename: filename,
      title: title,
      composer: composer,
      parts: parts,
      rehearsalMarks: marks,
      measureCount: measureCount,
      totalPages: totalPages < 1 ? 1 : totalPages,
      downloadUrl: downloadUrl,
      localPath: localPath,
      originalScanUrl: originalScanUrl ?? (sameFile ? _doc?.originalScanUrl : null),
      msczUrl: msczUrl,
      validation: rustVal,
      revision: bumpRevision ? prevRev + 1 : prevRev,
    );

    if (parts.isNotEmpty && !parts.any((p) => p.id == _selectedPartId)) {
      _selectedPartId = parts.first.id;
    }
    _currentPage = (sameFile || continueScore) ? _currentPage.clamp(1, _doc!.totalPages) : 1;
    if (_selectedMeasure.isEmpty || (int.tryParse(_selectedMeasure) ?? 1) > measureCount) {
      _selectedMeasure = marks.isNotEmpty ? marks.first.measure : '1';
    }
    notifyListeners();
    await loadMeasure(_selectedPartId, _selectedMeasure);

    if (!_closing && reloadEmbeddedMs4 && _canvasMode == CanvasViewMode.ms4Interactive && hasBuiltInMs4) {
      unawaited(_openCurrentInEmbeddedMs4());
    }
  }

  Future<void> openMusicXmlFile(String filePath) async {
    if (!await _syncIfLiveModified()) return;
    await _runBusy(
      s.t('正在载入乐谱并运行 Rust 乐理校验...', 'Loading score & running Rust theory check...'),
      () async {
        await _stopPreview();
        if (_closing) return;
        final resp = await _backend.inspectMusicXmlFile(filePath);
        _editLog.clear();
        _tab = WorkspaceTab.editor;
        await _applyScoreResponse(resp, originalScanUrl: null, reloadEmbeddedMs4: true);
        _statusToast = s.t('已载入 ${resp['filename']}', 'Loaded ${resp['filename']}');
      },
    );
  }

  Future<void> selectOmrFile(String filePath) async {
    if (_busy || filePath.trim().isEmpty) return;
    final revision = ++_inputRevision;
    _omrSelectedFile = filePath;
    _rustImagePrep = null;
    _scanResultJob = null;
    _omrSummary = '';
    _statusToast = null;
    _errorMessage = null;
    notifyListeners();
    final lower = filePath.toLowerCase();
    if (lower.endsWith('.png') || lower.endsWith('.jpg') || lower.endsWith('.jpeg')) {
      final result = await _rust.prepImage(filePath);
      if (revision != _inputRevision) return;
      _rustImagePrep = result;
      notifyListeners();
    }
  }

  Future<void> runStaffOmr({
    required String engine,
    required String pages,
    required bool cleanPencil,
    required bool forceSinglePart,
    required bool enrichText,
  }) async {
    if (!await _syncIfLiveModified()) return;
    if (_busy) return;
    final fp = _omrSelectedFile;
    if (fp == null) {
      _errorMessage = s.t('请先选择 PDF 或乐谱扫描图片', 'Please select a PDF or score image first');
      notifyListeners();
      return;
    }
    await _runBusy(
      s.t('正在运行 $engine 乐谱识别引擎（第 $pages 页）...', 'Running $engine OMR engine (pages: $pages)...'),
      () async {
        final resp = await _backend.runOmr(
          filePath: fp,
          engine: engine,
          pages: pages,
          cleanPencil: cleanPencil,
          forceSinglePart: forceSinglePart,
          enrichText: enrichText,
        );
        final pagesList = (resp['pages'] as List?) ?? const [];
        final scanUrl = pagesList.isNotEmpty
            ? (Map<String, dynamic>.from(pagesList.first)['url']?.toString())
            : null;
        _editLog.clear();
        _editLog.add(EditHistoryRecord(
          label: 'OMR (${resp['engine']})',
          badge: '${resp['elapsed_seconds']}s',
        ));
        await _applyScoreResponse(resp, originalScanUrl: scanUrl, reloadEmbeddedMs4: true);
        _scanResultJob = _doc?.jobId;
        _omrSummary = s.t(
          '引擎: ${resp['engine']} · 耗时 ${resp['elapsed_seconds']}s · 跳过空白页: ${(resp['skipped_pages'] as List?)?.length ?? 0}',
          'Engine: ${resp['engine']} · ${resp['elapsed_seconds']}s · Skipped blank: ${(resp['skipped_pages'] as List?)?.length ?? 0}',
        );
        if (scanUrl != null) {
          _canvasMode = CanvasViewMode.splitCompare;
          _pushMs4Bounds();
        }
        _statusToast = s.t(
          '识谱完成：${resp['filename']}（已自动校验并重绘）',
          'OMR complete: ${resp['filename']} (validated & re-engraved)',
        );
      },
    );
  }

  Future<void> runJianpuPhotoOmr({
    required String filePath,
    required String pages,
    required String partName,
  }) async {
    final revision = _draftRevision;
    if (_busy || !await _syncIfLiveModified() || _busy || revision != _draftRevision) return;
    await _runBusy(
      s.t('正在识别简谱照片/PDF...', 'Running offline Jianpu OMR...'),
      () async {
        final resp = await _backend.runJianpuOmr(
          filePath: filePath,
          pages: pages,
          partName: partName,
        );
        if (revision != _draftRevision) return;
        await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
        if (revision == _draftRevision) {
          editJianpuDraft((resp['jianpu_text'] ?? '').toString(), p.basenameWithoutExtension(filePath), partName,
              fromUser: false);
        }
        if (_omrSelectedFile == filePath) _scanResultJob = _doc?.jobId;
        _statusToast = s.t(
          '简谱 OMR 完成：识别 ${resp['measure_count']} 小节 (${resp['key_label']} · ${resp['time_sig']})',
          'Jianpu OMR done: ${resp['measure_count']} bars (${resp['key_label']} · ${resp['time_sig']})',
        );
      },
    );
  }

  Future<void> selectPart(String partId) async {
    _selectedPartId = partId;
    notifyListeners();
    await loadMeasure(partId, _selectedMeasure);
  }

  Future<void> loadMeasure(String partId, String measure) async {
    final d = _doc;
    if (d == null) return;
    _selectedPartId = partId;
    final request = ++_measureRequest;
    _selectedMeasure = measure;
    _measureDetail = null;
    _selectedNoteIndex = null;
    notifyListeners();
    try {
      final raw = await _backend.getMeasureDetail(
        jobId: d.jobId,
        filename: d.filename,
        partId: partId,
        measure: measure,
      );
      if (request != _measureRequest || !identical(d, _doc)) return;
      final incomingVersion = raw['revision'] as String?;
      if (_backendRevision != null && incomingVersion != null && _backendRevision != incomingVersion) {
        throw StateError(s.t('谱面已被其他窗口修改，请核对最新乐谱', 'Another window has changed this score. Check the latest copy.'));
      }
      _backendRevision ??= incomingVersion;
      final loaded = MeasureDetail.fromBackendJson(raw);
      if (loaded.measure != measure || loaded.partId != partId) {
        throw StateError('Measure response does not match the selection');
      }
      _measureDetail = loaded;
    } catch (error) {
      if (request != _measureRequest || !identical(d, _doc)) return;
      _errorMessage = error.toString();
      _measureDetail = null;
    }
    notifyListeners();
  }

  Future<void> applyClefConversion({
    required String targetClef,
    required int octaveShift,
    required String measureRange,
    bool onlySelectedPart = false,
  }) async {
    final draft = _transformDraft;
    final part = _selectedPartId;
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null || draft != _transformDraft || _busy) return;
    if (onlySelectedPart && (part.trim().isEmpty || part.contains(',') ||
        part != _selectedPartId || d.parts.where((p) => p.id == part).length != 1)) {
      _liveFailure(s.t('无法确定目标声部，请重新选择', 'Select a unique target part again.'));
      return;
    }
    await _runBusy(
      s.t('正在转换谱号…', 'Changing clef…'),
      () async {
        final resp = await _backend.convertClef(
          jobId: d.jobId,
          sourceFilename: d.filename,
          revision: _backendRevision,
          targetClef: targetClef,
          octaveShift: octaveShift,
          measureRange: measureRange,
          parts: onlySelectedPart ? part : '',
        );
        final octLabel = octaveShift == 0
            ? s.t('原音高', 'orig')
            : (octaveShift > 0 ? '+${octaveShift}oct' : '${octaveShift}oct');
        _editLog.insert(
          0,
          EditHistoryRecord(
            label: measureRange.isEmpty
                ? s.t('谱号转换', 'Clef conversion')
                : s.t('局部谱号 (m.$measureRange)', 'Clef (m.$measureRange)'),
            badge: onlySelectedPart ? '$part · $targetClef' : '$targetClef · $octLabel',
          ),
        );
        await _applyScoreResponse(resp, reloadEmbeddedMs4: true, continueScore: true);
        _statusToast = s.t('谱号转换完成：$targetClef（$octLabel）', 'Clef converted: $targetClef ($octLabel)');
      },
    );
  }

  Future<void> applyTransposition({
    required String interval,
    required String measureRange,
    bool onlySelectedPart = false,
  }) async {
    final draft = _transformDraft;
    final part = _selectedPartId;
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null || draft != _transformDraft || _busy) return;
    if (onlySelectedPart && (part.trim().isEmpty || part.contains(',') ||
        part != _selectedPartId || d.parts.where((p) => p.id == part).length != 1)) {
      _liveFailure(s.t('无法确定目标声部，请重新选择', 'Select a unique target part again.'));
      return;
    }
    await _runBusy(
      s.t('正在移调…', 'Transposing…'),
      () async {
        final resp = await _backend.transposeScore(
          jobId: d.jobId,
          sourceFilename: d.filename,
          revision: _backendRevision,
          interval: interval,
          measureRange: measureRange,
          parts: onlySelectedPart ? part : '',
        );
        _editLog.insert(
          0,
          EditHistoryRecord(
            label: measureRange.isEmpty
                ? s.t('移调', 'Transpose')
                : s.t('区间移调 (m.$measureRange)', 'Transpose (m.$measureRange)'),
            badge: onlySelectedPart ? '$part · $interval' : interval,
          ),
        );
        await _applyScoreResponse(resp, reloadEmbeddedMs4: true, continueScore: true);
        _statusToast = s.t(
          '移调完成：$interval${measureRange.isNotEmpty ? ' (第 $measureRange 小节)' : ''}',
          'Transposed: $interval${measureRange.isNotEmpty ? ' (bars $measureRange)' : ''}',
        );
      },
    );
  }

  Future<void> addMarkingToCurrentMeasure({
    String? rehearsal,
    String? expressionText,
    String? dynamicMark,
  }) async {
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null) return;
    await _runBusy(s.t('正在写入演奏记号...', 'Inserting performance marking...'), () async {
      final resp = await _backend.postJson('/api/editor/add-marking', {
        'job_id': d.jobId,
        'filename': d.filename,
        if (_backendRevision != null) 'revision': _backendRevision,
        'part_id': _selectedPartId,
        'measure': _selectedMeasure,
        'rehearsal': rehearsal,
        'expression_text': expressionText,
        'dynamic': dynamicMark,
      });
      await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
      _statusToast = s.t('已在第 $_selectedMeasure 小节写入记号', 'Added marking to Bar $_selectedMeasure');
    });
  }

  Future<void> updateSingleNote(MeasureNote original, MeasureNote updated) async {
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    final detail = _measureDetail;
    final noteIdx = original.index - 1;
    if (d == null || detail == null || _syncingLive || noteIdx < 0 ||
        noteIdx >= detail.notes.length || !identical(detail.notes[noteIdx], original) ||
        detail.measure != _selectedMeasure || detail.partId != _selectedPartId) {
      _errorMessage = s.t('谱面或所选小节已变化，请重新选择音符', 'The selection changed. Select the note again.');
      notifyListeners();
      return;
    }
    final nextNotes = [
      for (int i = 0; i < detail.notes.length; i++)
        i == noteIdx ? updated.toBackendJson() : detail.notes[i].toBackendJson(),
    ];
    await _runBusy(
      s.t('正在更新第 $_selectedMeasure 小节音符...', 'Updating note in Bar $_selectedMeasure...'),
      () async {
        final resp = await _backend.postJson('/api/editor/update-measure', {
          'job_id': d.jobId,
          'filename': d.filename,
          if (_backendRevision != null) 'revision': _backendRevision,
          'part_id': _selectedPartId,
          'measure': _selectedMeasure,
          'notes': nextNotes,
        });
        await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
        _statusToast = s.t(
          '第 $_selectedMeasure 小节音符已更新并重绘',
          'Updated Bar $_selectedMeasure and re-engraved',
        );
      },
    );
  }

  Future<void> autoPadCurrentMeasure() async {
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null) return;
    await _runBusy(s.t('正在自动补齐休止符...', 'Padding missing beats with rests...'), () async {
      final resp = await _backend.postJson('/api/editor/auto-pad', {
        'job_id': d.jobId,
        'filename': d.filename,
        if (_backendRevision != null) 'revision': _backendRevision,
        'part_id': _selectedPartId,
        'measure': _selectedMeasure,
      });
      await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
      _statusToast = s.t('已补齐第 $_selectedMeasure 小节拍值', 'Auto-padded Bar $_selectedMeasure');
    });
  }

  Future<void> insertMeasureAfter() async {
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null) return;
    await _runBusy(s.t('正在插入新小节...', 'Inserting empty measure...'), () async {
      final resp = await _backend.postJson('/api/editor/insert-measure', {
        'job_id': d.jobId,
        'filename': d.filename,
        if (_backendRevision != null) 'revision': _backendRevision,
        'part_id': _selectedPartId,
        'measure': _selectedMeasure,
        'position': 'after',
      });
      await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
      _statusToast = s.t(
        '已在第 $_selectedMeasure 小节后插入空白小节',
        'Inserted empty measure after Bar $_selectedMeasure',
      );
    });
  }

  Future<void> deleteCurrentMeasure() async {
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null) return;
    await _runBusy(s.t('正在删除小节...', 'Deleting measure...'), () async {
      final resp = await _backend.postJson('/api/editor/delete-measure', {
        'job_id': d.jobId,
        'filename': d.filename,
        if (_backendRevision != null) 'revision': _backendRevision,
        'part_id': _selectedPartId,
        'measure': _selectedMeasure,
      });
      await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
      _statusToast = s.t('已删除第 $_selectedMeasure 小节', 'Deleted Bar $_selectedMeasure');
    });
  }

  Future<void> undoLastEdit() async {
    if (!await _syncIfLiveModified()) return;
    final d = _doc;
    if (d == null) return;
    await _runBusy(s.t('正在撤销上一步编辑...', 'Undoing last edit...'), () async {
      final resp = await _backend.postJson('/api/editor/undo', {
        'job_id': d.jobId,
        'filename': d.filename,
        if (_backendRevision != null) 'revision': _backendRevision,
      });
      await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
      _statusToast = s.t('已撤销至上一版本', 'Reverted to previous revision');
    });
  }

  Future<void> runSplitCurrentScore({
    String? customFilePath,
    required bool splitDivisi,
    required bool addMultirest,
    bool optimizePageTurns = true,
    String selectedPartsCsv = '',
  }) async {
    if (_busy) return;
    if (customFilePath == null && !await _syncIfLiveModified()) return;
    clearSplitResults();
    final request = _splitRequest;
    _splitFromDoc = customFilePath == null;
    final d = _doc;
    if (customFilePath == null && d == null) {
      _errorMessage = s.t(
        '请先载入总谱或选择一个 .musicxml/.mxl 文件',
        'Load a score or select a .musicxml/.mxl file first',
      );
      notifyListeners();
      return;
    }
    await _runBusy(
      s.t('正在拆分交响分谱（同步排练号与多小节休止）...', 'Splitting orchestral parts & syncing rehearsal marks...'),
      () async {
        final resp = await _backend.splitScore(
          filePath: customFilePath,
          jobId: customFilePath == null ? d?.jobId : null,
          sourceFilename: customFilePath == null ? d?.filename : null,
          revision: customFilePath == null ? _backendRevision : null,
          splitDivisi: splitDivisi,
          addMultirest: addMultirest,
          optimizePageTurns: optimizePageTurns,
          parts: selectedPartsCsv,
        );
        if (request != _splitRequest || (_splitFromDoc && d != _doc)) return;
        _splitResults = ((resp['parts'] as List?) ?? const [])
            .map((e) => SplitPartItem.fromJson(Map<String, dynamic>.from(e)))
            .toList();
        _splitZipUrl = resp['zip_url']?.toString();
        _statusToast = s.t(
          '拆分完成：共生成 ${_splitResults.length} 份分谱',
          'Split complete: ${_splitResults.length} parts generated',
        );
      },
    );
  }

  Future<void> runMergeParts({
    required List<String> filePaths,
    required String title,
    required bool stripCues,
    required bool orchestralSort,
    required String scoreMode,
  }) async {
    if (!await _syncIfLiveModified()) return;
    if (filePaths.length < 2) {
      _errorMessage = s.t('请至少选择 2 份分谱文件进行合并', 'Select at least 2 part files to merge');
      notifyListeners();
      return;
    }
    await _runBusy(
      s.t('正在校验小节对齐并合并交响总谱...', 'Checking bar alignment & merging orchestral score...'),
      () async {
        final resp = await _backend.mergeParts(
          filePaths: filePaths,
          title: title,
          stripCues: stripCues,
          orchestralSort: orchestralSort,
          scoreMode: scoreMode,
        );
        _tab = WorkspaceTab.editor;
        await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
        _statusToast = orchestralSort
            ? s.t('已按标准声部顺序合并总谱', 'Merged in standard orchestral order.')
            : s.t('已按文件顺序合并总谱', 'Merged in file order.');
      },
    );
  }

  Future<void> convertCurrentToJianpu(String mode) async {
    final request = _draftRevision;
    if (_busy || !await _syncIfLiveModified() || _busy || request != _draftRevision) return;
    final d = _doc;
    if (d == null) return;
    final index = d.parts.indexWhere((part) => part.id == _selectedPartId);
    if (index < 0 && d.parts.isNotEmpty) {
      _liveFailure(s.t('请重新选择声部', 'Please select the part again.'));
      return;
    }
    final selectedPart = _selectedPartId;
    await _runBusy(s.t('正在转换五线谱 → 简谱 ($mode)...', 'Converting Staff → Jianpu ($mode)...'), () async {
      final resp = await _backend.toJianpu(
        jobId: d.jobId,
        sourceFilename: d.filename,
        revision: _backendRevision,
        mode: mode,
        partIndex: index < 0 ? 0 : index,
      );
      if (request != _draftRevision || _doc != d || selectedPart != _selectedPartId) return;
      _draftRevision++;
      _draftEdited = false;
      _jianpuMode = mode;
      _jianpuTitle = (resp['title'] ?? d.title).toString();
      _jianpuPart = (resp['part_name'] ?? (index >= 0 ? d.parts[index].name : _jianpuPart)).toString();
      _jianpuText = (resp['text'] ?? '').toString();
      _jianpuPngUrl = resp['png_url']?.toString();
      _statusToast = s.t(
        '简谱生成完成 (${resp['key_label']} · ${resp['time_sig']})',
        'Jianpu generated (${resp['key_label']} · ${resp['time_sig']})',
      );
    });
  }

  Future<void> convertJianpuTextToStaff({
    required String text,
    required String title,
    required String partName,
  }) async {
    if (!await _syncIfLiveModified()) return;
    await _runBusy(s.t('正在从简谱生成标准五线谱...', 'Converting Jianpu → standard staff...'), () async {
      final resp = await _backend.postJson('/api/jianpu/to-musicxml', {
        'text': text,
        'title': title,
        'part_name': partName,
      });
      _tab = WorkspaceTab.editor;
      await _applyScoreResponse(resp, reloadEmbeddedMs4: true);
      _statusToast = s.t('简谱已转为五线谱并载入工作台', 'Converted Jianpu to staff & loaded in Editor');
    });
  }

  Future<String?> exportCurrentToPdf(String savePath, {bool useMs4 = false}) async {
    if (!await _syncIfLiveModified()) return null;
    final d = _doc;
    if (d == null) return null;
    String? out;
    await _runBusy(
      useMs4
          ? s.t('正在调用内置 MuseScore 4 排印出版级 PDF...', 'Engraving PDF via built-in MuseScore 4...')
          : s.t('正在排版并导出 A4 谱架打印高清 PDF...', 'Exporting printable A4 PDF...'),
      () async {
        final endpoint = useMs4 ? '/api/export-ms4-pdf' : '/api/export-pdf';
        final resp = await _backend.postJson(endpoint, {
          'revision': ?_backendRevision,
          'job_id': d.jobId,
          'filename': d.filename,
        });
        final url = resp['download_url'].toString();
        final f = await _backend.downloadToPath(url, savePath);
        out = f.path;
        _statusToast = s.t('PDF 已保存至：${f.path}', 'PDF saved to: ${f.path}');
      },
    );
    return out;
  }

  Future<String?> exportCurrentToMscz(String savePath) async {
    if (!await _syncIfLiveModified()) return null;
    final d = _doc;
    if (d == null) return null;
    String? out;
    await _runBusy(
      s.t('正在通过内置 MuseScore 4 引擎导出 .mscz...', 'Exporting .mscz via built-in MuseScore 4...'),
      () async {
        final resp = await _backend.postJson('/api/export-mscz', {
          'revision': ?_backendRevision,
          'job_id': d.jobId,
          'filename': d.filename,
        });
        final url = resp['download_url'].toString();
        final f = await _backend.downloadToPath(url, savePath);
        out = f.path;
        _statusToast = s.t('已导出 MuseScore 4 工程：${f.path}', 'Saved MuseScore 4 score: ${f.path}');
      },
    );
    return out;
  }

  void _clearPreviewState() {
    _isPlayingAudio = false;
    if (_statusToast == _audioNotice) _statusToast = null;
    _audioNotice = null;
  }

  Future<void> _stopPreview() async {
    _audioGeneration++;
    _clearPreviewState();
    await _backend.stopAudio();
  }

  Future<void> toggleAudioPlayback() async {
    if (_isPlayingAudio) {
      await _stopPreview();
      notifyListeners();
      return;
    }
    if (_busy || !await _syncIfLiveModified() || _busy) return;
    final d = _doc;
    if (d == null) return;
    final ticket = ++_audioGeneration;
    await _runBusy(
      s.t('正在通过内置 MuseScore 4 音源合成管弦乐试听...', 'Synthesizing orchestral playback via built-in MuseScore 4...'),
      () async {
        final resp = await _backend.postJson('/api/render-audio', {
          'revision': ?_backendRevision,
          'job_id': d.jobId,
          'filename': d.filename,
        });
        if (ticket != _audioGeneration || !identical(d, _doc)) return;
        final wavPath = resp['local_path']?.toString();
        if (wavPath == null || !File(wavPath).existsSync()) {
          throw Exception(s.t('音频合成失败', 'Audio synthesis failed'));
        }
        await _backend.playWavFile(
          wavPath,
          onFinished: () {
            if (ticket != _audioGeneration) return;
            _audioGeneration++;
            _clearPreviewState();
            notifyListeners();
          },
        );
        if (ticket != _audioGeneration) return;
        if (!identical(d, _doc)) {
          await _stopPreview();
          return;
        }
        _isPlayingAudio = true;
        _audioNotice = s.t('正在播放管弦乐试听，点击停止可中止播放', 'Playing orchestral audio preview');
        _statusToast = _audioNotice;
      },
    );
  }

  Future<void> saveCurrentMusicXml(String savePath) async {
    if (!await _syncIfLiveModified()) return;
    final score = _doc;
    if (score == null) return;
    await saveFileFromUrl(_versionedUrl(score.downloadUrl), savePath);
  }

  Future<void> saveFileFromUrl(String relUrl, String savePath) async {
    await _runBusy(s.t('正在保存文件...', 'Saving file...'), () async {
      final f = await _backend.downloadToPath(relUrl, savePath);
      _statusToast = s.t('已保存至：${f.path}', 'Saved to: ${f.path}');
    });
  }

  Future<void> refreshTheoryAndSymbols() async {
    final request = ++_symbolRead;
    try {
      final data = await _backend.getTheoryAndSymbols();
      if (_closing || request != _symbolRead) return;
      _customSymbols = ((data['custom_symbols'] as List?) ?? const [])
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
      final warning = data['dictionary_warning']?.toString();
      if (warning != null && warning.isNotEmpty) _errorMessage = warning;
      final terms = data['multilingual_markings'];
      _multilingualMarkings = terms is List
          ? {
              for (final entry in terms.whereType<Map>())
                (entry['semantic_id'] ?? entry['canonical']).toString(): Map<String, dynamic>.from(entry),
            }
          : Map<String, dynamic>.from((terms as Map?) ?? {});
    } catch (error) {
      if (_closing || request != _symbolRead) return;
      final message = s.t('词典读取失败', 'Cannot load dictionary');
      _errorMessage = '$message · $error';
    }
    notifyListeners();
  }

  Future<bool> addCustomSymbol({
    required String rawLabel,
    required String canonical,
    required String zhMeaning,
    required String originStyle,
  }) async {
    if (_busy) return false;
    final draft = symbolDraft;
    var saved = false;
    await _runBusy(s.t('正在写入个人手写符号库...', 'Saving custom symbol...'), () async {
      await _backend.postJson('/api/symbols', {
        'raw_label': rawLabel,
        'canonical': canonical,
        'zh_meaning': zhMeaning,
        'origin_style': originStyle,
      });
      saved = true;
      if (draft == symbolDraft && draft.raw.trim() == rawLabel && draft.canonical.trim() == canonical &&
          draft.meaning.trim() == zhMeaning && draft.origin.trim() == originStyle) {
        symbolDraft = (raw: '', canonical: '', meaning: '', origin: draft.origin);
      }
      await refreshTheoryAndSymbols();
      _statusToast = s.t('已录入自定义符号：$rawLabel → $canonical', 'Saved custom symbol: $rawLabel → $canonical');
    });
    return saved;
  }
}

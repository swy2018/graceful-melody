import 'dart:async';
import 'dart:io';

import 'package:symphony_score_studio/data/services/ms4_embed_service.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:symphony_score_studio/data/services/backend_service.dart';
import 'package:symphony_score_studio/data/services/rust_engine_service.dart';
import 'package:symphony_score_studio/ui/features/workbench/view_models/workbench_view_model.dart';
import 'package:symphony_score_studio/domain/models/score_models.dart';

class DelayedScoreService extends BackendService {
  DelayedScoreService() : super(port: 19998);
  final delayed = Completer<void>();
  int writes = 0;
  bool holdSplit = false;
  final requestedSplit = Completer<void>();
  final policies = <bool>[];
  final splitVersions = <String?>[];
  final downloadUris = <String>[];
  @override
  Future<File> downloadToPath(String relUrl, String savePath) async {
    downloadUris.add(relUrl);
    return File(savePath);
  }
  @override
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
    policies.add(optimizePageTurns);
    splitVersions.add(revision);
    if (holdSplit) {
      requestedSplit.complete();
      await delayed.future;
    }
    return {
      'zip_url': '/parts.zip',
      'parts': [
        {'part_name': 'Viola', 'measure_count': 99, 'filename': 'viola.musicxml'},
      ],
    };
  }
  Map<String, dynamic> score(String id) => {
    'job_id': id,
    'filename': 'score.musicxml',
    'validation': {
      'parts': [
        {'part_id': 'P1', 'measure_count': 99},
      ],
    },
  };
  @override
  Future<void> stopAudio() async {}
  @override
  Future<Map<String, dynamic>> inspectMusicXmlFile(String filePath) async =>
      score('new');
  @override
  Future<Map<String, dynamic>> runOmr({
    required String filePath,
    required String engine,
    required String pages,
    required bool cleanPencil,
    required bool forceSinglePart,
    required bool enrichText,
  }) async => {
    ...score('scan'),
    'pages': [
      {'url': '/original.png'},
    ],
  };
  @override
  Future<Map<String, dynamic>> getMeasureDetail({
    required String jobId,
    required String filename,
    required String partId,
    required String measure,
  }) async {
    if (measure == '12') await delayed.future;
    return {
      'part_id': partId,
      'measure_number': measure,
      'notes': [
        {'step': measure == '12' ? 'D' : 'E', 'octave': 4},
      ],
    };
  }

  @override
  Future<Map<String, dynamic>> postJson(
    String path,
    Map<String, dynamic> body,
  ) async {
    writes++;
    return score('new');
  }
}

class AudioScoreService extends DelayedScoreService {
  final wav = File('${Directory.systemTemp.createTempSync('gm-audio-').path}/test.wav')..writeAsBytesSync([1]);
  final completions = <void Function()>[];
  final previews = <String?>[];
  @override
  Map<String, dynamic> score(String id) => {...super.score(id), 'revision': 'play-$id'};
  int stops = 0;
  bool failStart = false;
  @override
  Future<Map<String, dynamic>> postJson(String path, Map<String, dynamic> body) async {
    if (path == '/api/render-audio') {
      previews.add(body['revision'] as String?);
      return {'local_path': wav.path};
    }
    return super.postJson(path, body);
  }
  @override
  Future<void> playWavFile(String wavPath, {required void Function() onFinished}) async {
    if (failStart) throw ProcessException('test player', [], 'Failed to start');
    completions.add(onFinished);
  }
  @override
  Future<void> stopAudio() async { stops++; }
}

class RevisionScoreService extends DelayedScoreService {
  String version = 'one';
  int pages = 32;
  final sent = <String?>[];

  @override
  Map<String, dynamic> score(String id) => {
    ...super.score(id), 'revision': version, 'render': {'total_pages': pages},
  };

  @override
  Future<Map<String,dynamic>> getMeasureDetail({
    required String jobId, required String filename, required String partId, required String measure,
  }) async => {
    ...await super.getMeasureDetail(jobId: jobId, filename: filename, partId:partId, measure:measure),
    'revision':version,
  };

  @override
  Future<Map<String,dynamic>> postJson(String path, Map<String,dynamic> body) async {
    sent.add(body['revision'] as String?);
    if (sent.last != version) throw Exception('stale copy');
    version = 'change-${sent.length}';
    return super.postJson(path, body);
  }
}

class LiveScoreService extends DelayedScoreService {
  LiveScoreService(this.file);
  final File file;
  int syncs = 0;
  final preparations = <String?>[];
  @override
  Map<String, dynamic> score(String id) => {...super.score(id), 'revision': 'live-$id'};
  bool failing = false;
  bool editDuringSync = false;
  @override
  String get userDataDir => file.parent.path;
  @override
  Future<bool> ensureStarted() async => true;
  @override
  Future<Map<String, dynamic>> getStatus() async => {
    'engines': {'musescore_exe': 'fake.exe'},
  };
  @override
  Future<Map<String, dynamic>> getTheoryAndSymbols() async => {};
  @override
  Future<Map<String, dynamic>> loadDemoScore({bool renderSvg = true}) async => score('demo');
  @override
  Future<Map<String, dynamic>> prepareLiveMs4({
    required String jobId, required String filename, required String lang, String? revision,
  }) async {
    preparations.add(revision);
    return {'mscz_path': file.path, 'mscz_filename': 'live.mscz'};
  }
  @override
  Future<Map<String, dynamic>> syncFromLiveMs4({
    required String jobId, required String filename, required String msczFilename, String? revision,
  }) async {
    syncs++;
    expect(msczFilename, 'live.mscz');
    if (failing) throw Exception('sync failed');
    if (editDuringSync) {
      file.setLastModifiedSync(file.lastModifiedSync().add(const Duration(seconds: 2)));
    }
    return score(jobId);
  }
}

class EmbeddedEditor extends Ms4EmbedService {
  EmbeddedEditor(this.file);
  final File file;
  bool dirty = true;
  bool accepted = true;
  int closeCalls = 0;
  bool refuseClose = false;
  @override
  Future<bool> close() async {
    closeCalls++;
    return !dirty && !refuseClose;
  }
  int saveCalls = 0;
  int confirmed = 0;
  int discarded = 0;
  Duration delay = Duration.zero;
  final ready = Completer<void>();
  @override
  Future<bool> openScore({
    required String exePath, required String filePath, required int x, required int y,
    required int width, required int height, required int cropTop, required bool visible,
  }) async {
    onEmbedded!();
    if (!ready.isCompleted) ready.complete();
    return true;
  }
  @override
  Future<bool?> hasUnsavedChanges() async => dirty;
  @override
  Future<bool> sendSave() async {
    saveCalls++;
    if (!accepted) return false;
    Timer(delay, () {
      file.setLastModifiedSync(file.lastModifiedSync().add(const Duration(seconds: 2)));
      dirty = false;
    });
    return true;
  }
  @override
  Future<bool> confirmClose() async {
    discarded++;
    return true;
  }
  @override
  Future<bool> confirmSavedClose() async {
    if (dirty) return false;
    confirmed++;
    return true;
  }
}

class LifecycleBackend extends LiveScoreService {
  LifecycleBackend() : super(File('${Directory.systemTemp.createTempSync('gm-life-').path}/test.mscz'));
  final demoStarted = Completer<void>();
  final inspected = Completer<void>();
  bool failStart = false;
  bool holdStartup = false;
  bool holdDemo = false;
  bool holdOpen = false;
  int disposed = 0;
  int started = 0;
  int statusChecks = 0;
  int opens = 0;
  @override
  Future<bool> ensureStarted() async {
    started++;
    if (failStart) throw ProcessException('python.exe', [], 'access denied');
    if (holdStartup) await delayed.future;
    return true;
  }
  @override
  Future<Map<String, dynamic>> getStatus() async {
    statusChecks++;
    return {};
  }
  @override
  Future<Map<String, dynamic>> loadDemoScore({bool renderSvg = true}) async {
    demoStarted.complete();
    if (holdDemo) await delayed.future;
    return score('demo');
  }
  @override
  Future<Map<String, dynamic>> inspectMusicXmlFile(String filePath) async {
    opens++;
    if (!inspected.isCompleted) inspected.complete();
    if (holdOpen && opens == 1) await delayed.future;
    return score(filePath);
  }
  @override
  Future<void> dispose() async {
    disposed++;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('lifecycle system exit honours host refusal and stays available for a subsequent save', () async {
    final file = File('${Directory.systemTemp.createTempSync('gm-exit-').path}/test.mscz')
      ..writeAsStringSync('initial');
    final editor = EmbeddedEditor(file);
    final api = LiveScoreService(file);
    final vm = WorkbenchViewModel(rustEngine: RustEngineService(), backend: api, ms4Embed: editor);
    addTearDown(vm.shutdown);
    var prompts = 0;
    vm.onClosePromptRequested = () => prompts++;
    await vm.initialize();
    vm.updateMs4ViewportRect(x: 0, y: 0, width: 1000, height: 700, dpr: 1);
    await editor.ready.future;
    expect(vm.ms4Embedded, isTrue);
    expect(await Future.wait([vm.requestAppExit(), vm.requestAppExit()]), [false, false]);
    expect(editor.closeCalls, 1);
    expect(prompts, 1);
    expect(editor.discarded, 0);
    expect(await vm.saveAndSyncEmbeddedMs4(), isTrue);
    expect(api.syncs, 1);
    editor.refuseClose = true;
    expect(await vm.requestAppExit(), isFalse);
    expect(vm.errorMessage, isNotNull);
    expect(prompts, 1);
    editor.refuseClose = false;
    expect(await vm.requestAppExit(), isTrue);
    expect(editor.closeCalls, 3);
    expect(editor.onRequestClose, isNull);
  });
  group('lifecycle', () {
    late LifecycleBackend api;
    late WorkbenchViewModel vm;
    setUp(() {
      api = LifecycleBackend();
      vm = WorkbenchViewModel(rustEngine: RustEngineService(), backend: api);
    });
    tearDown(() async {
      await vm.shutdown();
    });
    test('boot failure leaves splash with a visible reason and allows retry', () async {
      api.failStart = true;
      await vm.initialize();
      expect(api.started, 1);
      expect(vm.initializing, isFalse);
      expect(vm.health.backendReady, isFalse);
      expect(vm.errorMessage, contains('access denied'));
      api.failStart = false;
      await vm.initialize();
      expect(api.started, 2);
      expect(vm.health.backendReady, isTrue);
      expect(vm.doc!.jobId, 'demo');
      expect(vm.errorMessage, isNull);
    });
    test('shutdown and dispose during startup stop late callbacks', () async {
      api.holdStartup = true;
      final boot = vm.initialize();
      await Future<void>.delayed(Duration.zero);
      expect(api.started, 1);
      await vm.shutdown();
      vm.dispose();
      api.delayed.complete();
      await boot;
      expect(api.statusChecks, 0);
      expect(api.disposed, 1);
    });
    test('exit followed by dispose closes the service once', () async {
      await vm.initialize();
      expect(vm.doc!.jobId, 'demo');
      await Future.wait([vm.shutdown(), vm.shutdown()]);
      vm.dispose();
      expect(api.disposed, 1);
    });
    test('late demo cannot replace a score opened by the musician', () async {
      api.holdDemo = true;
      final boot = vm.initialize();
      await api.demoStarted.future;
      await vm.openMusicXmlFile('rehearsal');
      expect(vm.doc!.jobId, 'rehearsal');
      api.delayed.complete();
      await boot;
      expect(vm.doc!.jobId, 'rehearsal');
    });
    test('repeated clicks cannot launch two conflicting imports', () async {
      api.holdOpen = true;
      final opening = vm.openMusicXmlFile('first');
      await api.inspected.future;
      expect(vm.busy, isTrue);
      await vm.openMusicXmlFile('again');
      final stillBusy = vm.busy;
      api.delayed.complete();
      await opening;
      expect(api.opens, 1);
      expect(stillBusy, isTrue);
      expect(vm.doc!.jobId, 'first');
      expect(vm.busy, isFalse);
    });
  });
  test('current score split, preview and MusicXML download use the server version', () async {
    final api = RevisionScoreService();
    final vm = WorkbenchViewModel(rustEngine: RustEngineService(), backend: api);
    addTearDown(vm.shutdown);
    await vm.openMusicXmlFile('new');
    final preview = Uri.parse(vm.currentPreviewPngUrl!);
    expect(preview.queryParameters['revision'], 'one');
    expect(preview.queryParameters['page'], '1');
    await vm.runSplitCurrentScore(splitDivisi: false, addMultirest: true);
    await vm.runSplitCurrentScore(customFilePath: 'elsewhere', splitDivisi: false, addMultirest: true);
    expect(api.splitVersions, ['one', null]);
    await vm.saveCurrentMusicXml('test.musicxml');
    expect(Uri.parse(api.downloadUris.single).queryParameters['revision'], 'one');
  });
  test('a late audio exit never stops a replacement and editing stops the prior score', () async {
    final audio = AudioScoreService();
    final vm = WorkbenchViewModel(rustEngine: RustEngineService(), backend:audio);
    await vm.openMusicXmlFile('new');
    await vm.toggleAudioPlayback();
    expect(vm.isPlayingAudio,isTrue);
    await vm.toggleAudioPlayback();
    expect(vm.isPlayingAudio,isFalse);
    await vm.toggleAudioPlayback();
    expect(audio.completions.length,2);
    expect(audio.previews, ['play-new', 'play-new']);
    audio.completions.first();
    expect(vm.isPlayingAudio,isTrue);
    final before = audio.stops;
    await vm.addMarkingToCurrentMeasure(rehearsal:'Test');
    expect(audio.writes,1);
    expect(audio.stops,greaterThan(before));
    expect(vm.isPlayingAudio,isFalse);
    await vm.toggleAudioPlayback();
    expect(vm.isPlayingAudio,isTrue);
    audio.completions[1]();
    expect(vm.isPlayingAudio,isTrue);
    audio.completions.last();
    expect(vm.isPlayingAudio,isFalse);
    expect(vm.statusToast, isNot(contains('正在播放')));
  });
  test('a player launch failure does not leave the stop button latched', () async {
    final audio = AudioScoreService()..failStart=true;
    final vm = WorkbenchViewModel(rustEngine: RustEngineService(), backend:audio);
    await vm.openMusicXmlFile('new');
    await vm.toggleAudioPlayback();
    expect(vm.errorMessage,contains('Failed to start'));
    expect(vm.isPlayingAudio,isFalse);
  });
  test('a stale split or a score edit cannot resurrect a previous set of parts', () async {
    final api = DelayedScoreService();
    final vm = WorkbenchViewModel(rustEngine: RustEngineService(), backend: api);
    await vm.openMusicXmlFile('new');
    await vm.runSplitCurrentScore(splitDivisi: false, addMultirest: true);
    expect(vm.splitResults.single.partName, 'Viola');
    expect(vm.splitZipUrl, '/parts.zip');
    await vm.undoLastEdit();
    expect(api.writes, 1);
    expect(vm.splitResults, isEmpty);
    expect(vm.splitZipUrl, isNull);
    api.holdSplit = true;
    final late = vm.runSplitCurrentScore(splitDivisi: false, addMultirest: true, optimizePageTurns: false);
    await api.requestedSplit.future;
    vm.clearSplitResults();
    api.delayed.complete();
    await late;
    expect(api.policies, [true, false]);
    expect(vm.splitResults, isEmpty);
    expect(vm.splitZipUrl, isNull);
  });
  test('no silent discard on a missing prompt or failed save', () async {
    final editor = EmbeddedEditor(File('unused.mscz'));
    final vm = WorkbenchViewModel(
      rustEngine: RustEngineService(), backend: DelayedScoreService(), ms4Embed: editor,
    );
    editor.onRequestClose!();
    await vm.saveAndConfirmExit();
    expect(vm.errorMessage, isNotNull);
    expect(editor.discarded, 0);
    expect(editor.confirmed, 0);
    await vm.confirmExitWithoutSaving();
    expect(editor.discarded, 1);
  });

  test('save and exit requires file write and successful sync of the same revision', () async {
    final dir = Directory.systemTemp.createTempSync('gm_live_');
    final file = File('${dir.path}/live.mscz')..writeAsStringSync('initial');
    final api = LiveScoreService(file);
    final editor = EmbeddedEditor(file);
    final vm = WorkbenchViewModel(
      rustEngine: RustEngineService(), backend: api, ms4Embed: editor,
    );
    addTearDown(vm.shutdown);
    await vm.initialize();
    vm.updateMs4ViewportRect(x: 0, y: 0, width: 900, height: 600, dpr: 1);
    await editor.ready.future.timeout(const Duration(seconds: 5));
    expect(api.preparations, ['live-demo']);
    expect(vm.ms4Embedded, isTrue);
    await vm.openMusicXmlFile('other');
    expect(vm.doc!.jobId, 'demo');
    editor.accepted = false;
    await vm.saveAndConfirmExit();
    expect(editor.saveCalls, 1);
    expect(api.syncs, 0);
    expect(editor.confirmed, 0);
    editor.accepted = true;
    api.failing = true;
    await vm.saveAndConfirmExit();
    expect(api.syncs, 1);
    expect(vm.errorMessage, contains('sync failed'));
    expect(editor.confirmed, 0);
    api.failing = false;
    api.editDuringSync = true;
    editor.dirty = true;
    await vm.saveAndConfirmExit();
    expect(api.syncs, 2);
    expect(editor.confirmed, 0);
    api.editDuringSync = false;
    editor.dirty = true;
    editor.delay = const Duration(milliseconds: 900);
    final saving = vm.saveAndConfirmExit();
    await Future<void>.delayed(const Duration(milliseconds: 850));
    expect(editor.confirmed, 0);
    expect(editor.dirty, isTrue);
    await saving;
    expect(api.syncs, 3);
    expect(editor.saveCalls, 4);
    expect(editor.confirmed, 1);
    expect(editor.discarded, 0);
    expect(vm.errorMessage, isNull);
  });

  test(
    'same score stays on the current page and only submits a displayed revision',
    () async {
      final api = RevisionScoreService();
      final vm = WorkbenchViewModel(rustEngine: RustEngineService(binaryPath:'__absent__'), backend:api);
      await vm.openMusicXmlFile('new');
      vm.setPage(27);
      await vm.loadMeasure('P1','72');
      final n = vm.measureDetail!.notes.single;
      await vm.updateSingleNote(n, n.copyWith(step:'A'));
      expect(api.sent, ['one']);
      expect(api.writes,1);
      expect(vm.currentPage,27);
      expect(vm.selectedMeasure,'72');
      api.pages = 24;
      await vm.undoLastEdit();
      expect(api.sent, ['one','change-1']);
      expect(api.writes,2);
      expect(vm.currentPage,24);
      api.version = 'external';
      await vm.loadMeasure('P1', '73');
      expect(vm.measureDetail, isNull);
      expect(vm.errorMessage, isNotNull);
      await vm.autoPadCurrentMeasure();
      expect(api.writes,2);
      expect(vm.currentPage,24);
    },
  );
  test(
    'a slow reply cannot replace the current measure or save an obsolete edit',
    () async {
      final api = DelayedScoreService();
      final vm = WorkbenchViewModel(
        rustEngine: RustEngineService(binaryPath: '__absent__'),
        backend: api,
      );
      await vm.openMusicXmlFile('new');
      final original = vm.measureDetail!.notes.single;
      final slow = vm.loadMeasure('P1', '12');
      await vm.loadMeasure('P1', '13');
      api.delayed.complete();
      await slow;
      expect(vm.measureDetail!.measure, '13');
      expect(vm.measureDetail!.notes.single.step, 'E');
      await vm.updateSingleNote(original, original.copyWith(step: 'A'));
      expect(api.writes, 0);
      final correct = vm.measureDetail!.notes.single;
      await vm.updateSingleNote(correct, correct.copyWith(step: 'A'));
      expect(api.writes, 1);
    },
  );
  test(
    'opening a different file leaves comparison and detaches the previous scan',
    () async {
      final api = DelayedScoreService();
      final vm = WorkbenchViewModel(
        rustEngine: RustEngineService(binaryPath: '__absent__'),
        backend: api,
      );
      await vm.selectOmrFile('original.pdf');
      await vm.runStaffOmr(
        engine: 'auto',
        pages: '1',
        cleanPencil: false,
        forceSinglePart: false,
        enrichText: true,
      );
      expect(vm.compareOriginal, isTrue);
      expect(vm.doc!.originalScanUrl, '/original.png');
      await vm.openMusicXmlFile('new');
      expect(vm.doc!.jobId, 'new');
      expect(vm.doc!.originalScanUrl, isNull);
      expect(vm.compareOriginal, isFalse);
    },
  );
  test('numeric pitch, bowing and unrelated metadata survive a note edit', () {
    final input = <String, dynamic>{
      'part_id': 'P2',
      'measure_number': '17',
      'time_sig': '2/4',
      'divisions': 12,
      'expected_quarters': 2.0,
      'actual_quarters': 2.0,
      'notes': [
        {
          'index': 0,
          'step': 'C',
          'octave': 4,
          'alter': -0.5,
          'voice': '2',
          'is_chord': false,
          'is_rest': false,
          'is_cue': false,
          'is_grace': false,
          'dotted': false,
          'duration_quarters': 1 / 3,
          'type': 'eighth',
          'bow': 'down-bow',
          'articulation': 'tenuto',
          'notehead': 'diamond',
          'fingering': '2',
          'slur': 'start',
          'tie': null,
        },
      ],
    };
    final bar = MeasureDetail.fromBackendJson(input);
    expect(bar.measure, '17');
    final n = bar.notes.single;
    expect(n.alter, -0.5);
    expect(n.bowing, 'down-bow');
    expect(n.pitch, contains('-0.5'));
    final changed = n.copyWith(bowing: 'up-bow', fingering: '4');
    final json = changed.toBackendJson();
    expect(json['bow'], 'up-bow');
    expect(json['alter'], -0.5);
    expect(json['fingering'], '4');
    for (final key in [
      'index',
      'duration_quarters',
      'is_cue',
      'is_grace',
      'notehead',
      'slur',
      'dotted',
      'articulation',
      'voice',
    ]) {
      expect(json.containsKey(key), isTrue, reason: key);
      expect(json[key], input['notes'][0][key], reason: key);
    }
    expect(n.toBackendJson()['bow'], 'down-bow');
    expect(changed.copyWith(bowing: '').toBackendJson()['bow'], isNull);
  });
}

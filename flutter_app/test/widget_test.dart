import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:symphony_score_studio/domain/models/score_models.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:symphony_score_studio/data/services/backend_service.dart';
import 'package:symphony_score_studio/data/services/ms4_embed_service.dart';
import 'package:symphony_score_studio/data/services/rust_engine_service.dart';
import 'package:symphony_score_studio/ui/core/theme/urtext_theme.dart';
import 'package:symphony_score_studio/ui/features/workbench/view_models/workbench_view_model.dart';
import 'package:symphony_score_studio/ui/features/workbench/views/workbench_shell.dart';

class _WidgetBackend extends BackendService {
  _WidgetBackend() : super(port: 19999);
  @override
  Future<bool> ensureStarted() async => false;
  @override
  Future<Map<String, dynamic>> getTheoryAndSymbols() async => {};
  int? convertedPart;
  @override
  Future<Map<String, dynamic>> toJianpu({
    required String jobId, required String sourceFilename, required String mode, int partIndex = 0, String? revision,
  }) async {
    convertedPart = partIndex;
    return {
      'part_name': 'Viola',
      'text': '1=C 4/4 | 1 2 3 4 |',
      'title': 'Orchestral Suite',
    };
  }
  @override
  Future<Map<String, dynamic>> inspectMusicXmlFile(String filePath) async => {
    'job_id': 'loaded',
    'filename': filePath,
    'render': {'total_pages': 37},
    'validation': {
      'valid': false,
      'error_count': 1,
      'warning_count': 2,
      'parts': [
        for (int i = 1; i <= 30; i++)
          {'part_id': 'P$i', 'part_name': 'Long orchestral instrument name $i', 'measure_count': 274},
      ],
      'issues': [
        for (int i = 1; i <= 3; i++)
          {'part_id': 'P$i', 'measure': '${39+i}', 'severity': i == 3 ? 'error' : 'warning',
           'message': 'Issue $i', 'code': 'measure_duration_mismatch'},
      ],
    },
  };
  @override
  Future<Map<String, dynamic>> getMeasureDetail({
    required String jobId, required String filename, required String partId, required String measure,
  }) async => {
    'part_id': partId,
    'measure_number': measure,
    'time_sig': measure == '200' ? 'senza misura' : '7/16',
    'expected_quarters': measure == '200' ? null : 1.75,
    'actual_quarters': measure == '200' ? 5.0 : 1.75,
    'notes': [
      for (int i = 0; i < 20; i++)
        if (i == 18)
          {'index': i, 'step': null, 'is_unpitched':true, 'display_step':'C', 'display_octave':5,
           'type':'16th', 'duration_quarters':0.25}
        else
          {'index': i, 'step': 'E', 'octave': 4, 'type': '16th', 'pitch': 'E4'},
    ],
  };
  @override
  final String userDataDir = Directory.systemTemp.createTempSync('gm_widget_').path;
}

class _TestFilePicker extends FilePicker {
  final save = Completer<String?>();
  final suggested = <String?>[];
  final selections = <FilePickerResult?>[];

  @override
  Future<String?> saveFile({
    String? dialogTitle, String? fileName, String? initialDirectory,
    FileType type = FileType.any, List<String>? allowedExtensions,
    dynamic bytes, bool lockParentWindow = false,
  }) async {
    suggested.add(fileName);
    return save.future;
  }

  @override
  Future<FilePickerResult?> pickFiles({
    String? dialogTitle, String? initialDirectory, FileType type = FileType.any,
    List<String>? allowedExtensions, Function(FilePickerStatus)? onFileLoading,
    bool allowCompression = true, int compressionQuality = 30, bool allowMultiple = false,
    bool withData = false, bool withReadStream = false, bool lockParentWindow = false,
    bool readSequential = false,
  }) async => selections.removeAt(0);
}

class _ScopeBackend extends _WidgetBackend {
  final changes = <String>[];
  @override
  Future<Map<String, dynamic>> convertClef({
    required String jobId, required String sourceFilename, String? revision,
    required String targetClef, required int octaveShift, required String measureRange, String parts = '',
  }) async {
    changes.add('clef $parts $measureRange');
    return {...await inspectMusicXmlFile('converted.musicxml'), 'job_id': 'clef1'};
  }

  @override
  Future<Map<String, dynamic>> transposeScore({
    required String jobId, required String sourceFilename, String? revision,
    required String interval, required String measureRange, String parts = '',
  }) async {
    changes.add('transpose $parts $measureRange');
    return {...await inspectMusicXmlFile('shifted.musicxml'), 'job_id': 'transpose1'};
  }
}

class _FileBackend extends _WidgetBackend {
  final exports = <String>[];
  final downloads = <String>[];

  @override
  Future<Map<String, dynamic>> postJson(String path, Map<String, dynamic> body) async {
    expect(path, '/api/export-mscz');
    exports.add(body['filename'] as String);
    return {'download_url': '/file/export.mscz'};
  }
  @override
  Future<File> downloadToPath(String relUrl, String savePath) async {
    downloads.add(savePath);
    return File(savePath);
  }
}

class _RetryBackend extends _WidgetBackend {
  int attempts = 0;

  @override
  Future<bool> ensureStarted() async {
    if (++attempts == 1) throw ProcessException('python.exe', [], 'denied');
    return true;
  }
  @override
  Future<Map<String, dynamic>> getStatus() async => {'version': 'test'};
  @override
  Future<Map<String, dynamic>> loadDemoScore({bool renderSvg = true}) =>
      inspectMusicXmlFile('demo.musicxml');
}

class _PreviewAudioBackend extends _WidgetBackend {
  final completions = <void Function()>[];
  @override
  Future<Map<String, dynamic>> postJson(String path, Map<String, dynamic> body) async {
    expect(path, '/api/render-audio');
    expect(body['job_id'],'loaded');
    final wav = File('$userDataDir/preview.wav')..writeAsBytesSync([1,2,3]);
    return {'local_path':wav.path};
  }
  @override
  Future<void> playWavFile(String wavPath, {required void Function() onFinished}) async {
    completions.add(onFinished);
  }
}

class _DictionaryBackend extends _WidgetBackend {
  final saved = <Map<String, dynamic>>[];
  bool reject = true;
  Completer<void>? waiting;
  Completer<Map<String, dynamic>>? firstRead;
  int attempts = 0;

  @override
  Future<Map<String, dynamic>> getTheoryAndSymbols() async {
    final pending = firstRead;
    firstRead = null;
    if (pending != null) return pending.future;
    final theory = jsonDecode(File('../knowledge/orchestral_theory.json').readAsStringSync());
    return {'multilingual_markings': theory['multilingual_markings'], 'custom_symbols': saved};
  }

  @override
  Future<Map<String, dynamic>> postJson(String path, Map<String, dynamic> body) async {
    if (path != '/api/symbols') throw StateError(path);
    attempts++;
    if (reject) throw Exception('duplicate');
    await waiting?.future;
    saved.add(body);
    return body;
  }
}

class _UpdateBackend extends _WidgetBackend {
  final channels = <String>[];
  int starts = 0;
  int cancels = 0;
  bool refuseCancel = false;
  bool missingChecksum = false;
  bool emptyFeed = false;
  bool completed = false;
  static const name = 'GracefulMelody-0.6.0-beta.1-Setup-x64.exe';
  static const url = 'https://github.com/swy2018/graceful-melody/releases/download/v0.6.0-beta.1/$name';

  @override
  Future<Map<String, dynamic>> checkUpdates({String channel = 'stable'}) async {
    channels.add(channel);
    return {
      'channel': channel,
      'current_version': '0.5.0',
      'latest_version': emptyFeed ? null : (channel == 'beta' ? '0.6.0-beta.1' : '0.4.0'),
      'update_available': channel == 'beta',
      'asset_url': url,
      'asset_name': name,
      'asset_size': 30000000,
      if (!missingChecksum) 'sha256_url': '$url.sha256',
    };
  }

  @override
  Future<Map<String, dynamic>> startUpdateDownload({
    required String assetUrl, required String assetName, String? sha256Url,
    int expectedSize = 0, bool launch = true,
  }) async {
    starts++;
    expect(assetUrl, url);
    expect(assetName, name);
    expect(sha256Url, '$url.sha256');
    expect(expectedSize, 30000000);
    return {'state': 'downloading'};
  }

  @override
  Future<Map<String, dynamic>> getUpdateDownloadStatus() async => completed
      ? {'state': 'completed', 'launched': false, 'sha256_verified': true}
      : {'state': 'downloading', 'downloaded_bytes': 1234567, 'total_bytes': 30000000, 'percent': 4.1};

  @override
  Future<Map<String, dynamic>> cancelUpdateDownload() async {
    cancels++;
    if (refuseCancel) throw Exception('cancel failed');
    return {'state': 'cancelled'};
  }
}

class _WidgetEditor extends Ms4EmbedService {
  @override
  Future<bool> close() async => true;
}

class _OfflineEngine extends RustEngineService {
  @override
  Future<({bool ready, String version})> checkHealth() async =>
      (ready: false, version: 'offline');
}

class _DelayedImageAnalysis extends _OfflineEngine {
  final result = Completer<RustImagePrep?>();
  @override
  Future<RustImagePrep?> prepImage(String imagePath) => result.future;
}

class _ScanBackend extends _WidgetBackend {
  String? jianpuPart;
  @override
  Future<Map<String, dynamic>> runJianpuOmr({
    required String filePath, required String pages, required String partName,
  }) async {
    jianpuPart = partName;
    final data = await runOmr(filePath: filePath, engine: 'jianpu', pages: pages, cleanPencil: false,
        forceSinglePart: false, enrichText: false);
    return {...data, 'jianpu_text':'1=C 4/4 | 1 2 3 4 |', 'measure_count':1, 'key_label':'C', 'time_sig':'4/4'};
  }

  String? selected;
  String? requested;
  bool? force;
  @override
  Future<Map<String, dynamic>> runOmr({
    required String filePath, required String engine, required String pages, required bool cleanPencil,
    required bool forceSinglePart, required bool enrichText,
  }) async {
    selected = filePath;
    requested = pages;
    force = forceSinglePart;
    return {
      'job_id': 'orchestra',
      'filename': 'orchestra.musicxml',
      'engine': engine, 'elapsed_seconds': 1.5,
      'validation': {'parts':[{'part_id':'P1','part_name':'Flute','measure_count':20}]},
      'render': {'total_pages':1},
    };
  }
}

class _RehearsalModel extends WorkbenchViewModel {
  _RehearsalModel([_WidgetBackend? api]) : super(ms4Embed: _WidgetEditor(), rustEngine: _OfflineEngine(), backend: api ?? _WidgetBackend());

  @override
  ScoreDocument? get doc => super.doc?.copyWith(rehearsalMarks: [
    for (int i = 1; i <= 20; i++) RehearsalMark(label: 'R$i', measure: '${i * 10}'),
  ]);
}

void main() {
  test('secondary score labels stay legible on the light workbench surfaces', () {
    final ink = UrtextColors.inkFaint.computeLuminance();
    for (final surface in [UrtextColors.matBg, UrtextColors.shellBg, UrtextColors.panelBg,
        UrtextColors.statusBarBg, UrtextColors.paperBg]) {
      final contrast = (surface.computeLuminance() + 0.05) / (ink + 0.05);
      expect(contrast, greaterThanOrEqualTo(4.5), reason: surface.toString());
    }
  });

  testWidgets('backend alone never claims that recognition is ready', (tester) async {
    final service = _RetryBackend()..attempts = 1;
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: service, rustEngine: _OfflineEngine());
    addTearDown(vm.shutdown);
    vm.selectTab(WorkspaceTab.about);
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await vm.initialize();
    expect(vm.health.backendReady, isTrue);
    expect(vm.health.homrReady || vm.health.audiverisReady, isFalse);
    await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
    await tester.pumpAndSettle();
    expect(find.textContaining('OMR 就绪'), findsNothing);
    expect(find.text('制谱服务已连接'), findsOneWidget);
    await tester.tap(find.byKey(const Key('lang_switch_pill')));
    await tester.pumpAndSettle();
    expect(find.text('Score service connected'), findsOneWidget);
  });

  testWidgets('about and updates remain operable at 150 percent text size', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final api = _UpdateBackend();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: _OfflineEngine());
    addTearDown(vm.shutdown);
    await vm.initialize();
    vm.selectTab(WorkspaceTab.about);
    await tester.pumpWidget(MaterialApp(
      theme: buildUrtextTheme(),
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(1.5)), child: child!),
      home: WorkbenchShell(vm: vm),
    ));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    for (final label in ['检查更新', 'Check Updates']) {
      final check = find.text(label);
      await tester.ensureVisible(check);
      await tester.pumpAndSettle();
      await tester.tap(check);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      if (label == '检查更新') {
        await tester.tap(find.byKey(const Key('lang_switch_pill')));
        await tester.pumpAndSettle();
      }
    }
    expect(api.channels, ['stable', 'stable']);
    Future<void> tapVisible(String label) async {
      final control = find.text(label).last;
      await tester.ensureVisible(control);
      await tester.pumpAndSettle();
      await tester.tap(control);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    }
    await tapVisible('Stable');
    await tapVisible('Beta (incl. Stable)');
    await tapVisible('Check Updates');
    await tapVisible('Download & Install');
    expect(api.starts, 1);
    expect(vm.downloadingUpdate, isTrue);
    await tester.pump(const Duration(milliseconds: 500));
    await tapVisible('Cancel');
    expect(api.cancels, 1);
    expect(vm.downloadingUpdate, isFalse);
  });
  testWidgets('editor scopes clef and transposition and keeps the selected measure', (tester) async {
    final api = _ScopeBackend();
    final vm = _RehearsalModel(api);
    addTearDown(vm.shutdown);
    tester.view.physicalSize = const Size(1280, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await vm.initialize();
    await vm.openMusicXmlFile('Concert.musicxml');
    await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
    await tester.pumpAndSettle();
    final problem = find.byKey(const ValueKey('validation_P3_42_2'));
    await tester.ensureVisible(problem);
    await tester.pumpAndSettle();
    await tester.tap(problem);
    await tester.pumpAndSettle();
    expect(vm.selectedMeasure, '42');
    expect(vm.selectedPartId, 'P3');
    final jump = find.byWidgetPredicate((w) => w is TextField && w.decoration?.hintText == vm.s.enterMeasureHint);
    expect(tester.widget<TextField>(jump).controller!.text, '42');
    final scope = find.byKey(const Key('transform_selected_part'));
    final range = find.byKey(const Key('transform_range'));
    expect(tester.widget<CheckboxListTile>(scope).value, isFalse);
    await tester.ensureVisible(scope);
    await tester.tap(scope);
    await tester.pumpAndSettle();
    await tester.enterText(range, '40-44');
    await tester.tap(find.text(vm.s.railAbout));
    await tester.pumpAndSettle();
    await tester.tap(find.text(vm.s.railEdit));
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(jump).controller!.text, '42');
    expect(tester.widget<TextField>(range).controller!.text, '40-44');
    expect(tester.widget<CheckboxListTile>(scope).value, isTrue);
    for (final button in [vm.s.applyClef, vm.s.applyTranspose]) {
      await tester.ensureVisible(find.text(button));
      await tester.pumpAndSettle();
      await tester.tap(find.text(button));
      await tester.pumpAndSettle();
      expect(vm.selectedMeasure, '42');
      expect(vm.selectedPartId, 'P3');
      expect(tester.widget<CheckboxListTile>(scope).value, isTrue);
    }
    expect(api.changes, ['clef P3 40-44', 'transpose P3 40-44']);
    await vm.openMusicXmlFile('Other.musicxml');
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(jump).controller!.text, '1');
    expect(tester.widget<TextField>(range).controller!.text, isEmpty);
    expect(tester.widget<CheckboxListTile>(scope).value, isFalse);
    expect(tester.takeException(), isNull);
  });

  group('file dialogs', () {
    late _TestFilePicker picker;
    late _FileBackend api;
    late WorkbenchViewModel vm;
    Future<void> show(WidgetTester tester) async {
      tester.view.physicalSize = const Size(1280, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      picker = _TestFilePicker();
      FilePicker.platform = picker;
      api = _FileBackend();
      vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: _OfflineEngine());
      await vm.initialize();
      await vm.openMusicXmlFile('Concert: Act I?.musicxml');
      vm.selectTab(WorkspaceTab.splitMerge);
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pumpAndSettle();
    }
    tearDown(() async => vm.shutdown());

    testWidgets('a different score cannot be exported to the previous title', (tester) async {
      await show(tester);
      await tester.tap(find.text(vm.s.exportMscz));
      await tester.pump();
      expect(picker.suggested, hasLength(1));
      await vm.openMusicXmlFile('Another.musicxml');
      vm.selectTab(WorkspaceTab.splitMerge);
      await tester.pump();
      picker.save.complete('Concert.mscz');
      await tester.pumpAndSettle();
      expect(vm.doc!.filename, 'Another.musicxml');
      expect(api.exports, isEmpty);
      expect(api.downloads, isEmpty);
      expect(vm.errorMessage, isNotNull);
    });
    testWidgets('clean suggested title, cancel leaves the score alone', (tester) async {
      await show(tester);
      await tester.tap(find.text(vm.s.exportMscz));
      await tester.pump();
      picker.save.complete(null);
      await tester.pumpAndSettle();
      expect(picker.suggested.single, endsWith('.mscz'));
      expect(picker.suggested.single, isNot(contains(':')));
      expect(picker.suggested.single, isNot(contains('?')));
      expect(api.exports, isEmpty);
      expect(vm.doc!.filename, 'Concert: Act I?.musicxml');
    });
    testWidgets('a mistyped extension must not replace an unrelated file', (tester) async {
      await show(tester);
      await tester.tap(find.text(vm.s.exportMscz));
      await tester.pump();
      expect(picker.suggested, hasLength(1));
      picker.save.complete('Concert.pdf');
      await tester.pumpAndSettle();
      expect(api.exports, isEmpty);
      expect(api.downloads, isEmpty);
      expect(vm.errorMessage, isNotNull);
    });
    testWidgets('successful export uses the chosen path exactly once', (tester) async {
      await show(tester);
      final path = '${api.userDataDir}/弦乐 #3.MSCZ';
      await tester.tap(find.text(vm.s.exportMscz));
      await tester.pump();
      await tester.tap(find.text(vm.s.exportMscz));
      await tester.pump();
      expect(picker.suggested, hasLength(1));
      picker.save.complete(path);
      await tester.pumpAndSettle();
      expect(api.exports, ['Concert: Act I?.musicxml']);
      expect(api.downloads, [path]);
      expect(vm.statusToast, contains(path));
    });

    testWidgets('bare filename never bypasses the existing file confirmation', (tester) async {
      await show(tester);
      final stem = '${api.userDataDir}/rehearsal';
      final previous = File('$stem.mscz')..writeAsStringSync('keep existing score');
      await tester.tap(find.text(vm.s.exportMscz));
      await tester.pump();
      picker.save.complete(stem);
      await tester.pumpAndSettle();
      expect(picker.suggested, hasLength(1));
      expect(api.exports, isEmpty);
      expect(api.downloads, isEmpty);
      expect(previous.readAsStringSync(), 'keep existing score');
      expect(vm.errorMessage, contains('同名文件已存在'));
    });

    testWidgets('opening from the header and cancelling a later choice', (tester) async {
      await show(tester);
      picker.selections.addAll([
        FilePickerResult([PlatformFile(name:'Act II.musicxml',path:'Act II.musicxml',size:120)]),
        null,
      ]);
      await tester.tap(find.text(vm.s.openScore));
      await tester.pumpAndSettle();
      expect(vm.doc!.filename,'Act II.musicxml');
      expect(vm.tab,WorkspaceTab.editor);
      await tester.tap(find.text(vm.s.openScore));
      await tester.pumpAndSettle();
      expect(picker.selections,isEmpty);
      expect(vm.doc!.filename,'Act II.musicxml');
      expect(tester.takeException(),isNull);
    });
    testWidgets('keep split source and merge selections across tabs', (tester) async {
      await show(tester);
      PlatformFile part(String name) => PlatformFile(name:name, path:'C:/Music/$name', size:128);
      picker.selections.addAll([
        FilePickerResult([part('Full.musicxml')]),
        FilePickerResult([part('Flute.musicxml'), part('Oboe.musicxml'), part('flute.musicxml')]),
      ]);
      await tester.tap(find.textContaining(vm.doc!.filename).last);
      await tester.pumpAndSettle();
      await tester.tap(find.text(vm.s.addPartsBtn));
      await tester.pumpAndSettle();
      expect(picker.selections, isEmpty);
      expect(find.text('Full.musicxml'), findsOneWidget);
      expect(find.text('Oboe.musicxml'), findsOneWidget);
      await tester.tap(find.byKey(const Key('optimize_page_turns')));
      await tester.enterText(find.byType(TextField).first, '排练 B');
      await tester.pumpAndSettle();
      await tester.tap(find.text(vm.s.railAbout));
      await tester.pumpAndSettle();
      expect(vm.tab, WorkspaceTab.about);
      await tester.tap(find.text(vm.s.railSplit));
      await tester.pumpAndSettle();
      expect(find.text('Full.musicxml'), findsOneWidget);
      expect(find.text('Flute.musicxml'), findsOneWidget);
      expect(find.text('Oboe.musicxml'), findsOneWidget);
      expect(find.text('flute.musicxml'), findsNothing);
      expect(find.text('排练 B'), findsOneWidget);
      expect(tester.widget<CheckboxListTile>(find.byKey(const Key('optimize_page_turns'))).value, isFalse);
    });
  });

  testWidgets('retry the unavailable score service in English after a failed Chinese startup', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final api = _RetryBackend();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: _OfflineEngine());
    vm.selectTab(WorkspaceTab.about);
    try {
      await vm.initialize();
      expect(api.attempts, 1);
      expect(vm.initializing, isFalse);
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pumpAndSettle();
      expect(find.textContaining('denied'), findsOneWidget);
      expect(find.text('重试启动'), findsOneWidget);
      await tester.tap(find.byKey(const Key('lang_switch_pill')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Retry startup'));
      await tester.pumpAndSettle();
      expect(api.attempts, 2);
      expect(vm.health.backendReady, isTrue);
      expect(vm.doc!.filename, 'demo.musicxml');
      expect(find.text('Retry startup'), findsNothing);
      expect(tester.takeException(), isNull);
    } finally {
      await vm.shutdown();
    }
  });
  testWidgets('Scan changes discard old range and late image analysis, not the open score', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final api = _ScanBackend();
    final engine = _DelayedImageAnalysis();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: engine);
    await vm.initialize();
    try {
      final old = vm.selectOmrFile('cover.jpg');
      await vm.selectOmrFile('Orchestra.pdf');
      engine.result.complete(RustImagePrep.fromJson({'width': 999}));
      await old;
      expect(vm.omrSelectedFile, 'Orchestra.pdf');
      expect(vm.rustImagePrep, isNull);
      vm.selectTab(WorkspaceTab.omr);
      final preview = NetworkImage(api.previewPngUrl('orchestra','orchestra.musicxml',1,1));
      final image = await tester.runAsync(() => createTestImage(width: 600, height: 900));
      PaintingBinding.instance.imageCache.putIfAbsent(
        preview, () => OneFrameImageStreamCompleter(Future.value(ImageInfo(image: image!))),
      );
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pumpAndSettle();
      final pages = find.byType(TextField).first;
      await tester.enterText(pages, '3-4');
      final start = find.text(vm.s.startOmr);
      await tester.ensureVisible(start);
      await tester.pumpAndSettle();
      await tester.tap(start);
      await tester.pumpAndSettle();
      expect(api.requested, '3-4');
      expect(api.selected, 'Orchestra.pdf');
      expect(api.force, isFalse);
      expect(vm.omrSummary, isNotEmpty);
      expect(find.byType(RawImage), findsWidgets);
      expect(find.text('orchestra.musicxml'), findsWidgets);
      await vm.selectOmrFile('Single page.pdf');
      await tester.pumpAndSettle();
      expect(tester.widget<TextField>(pages).controller!.text, '1');
      expect(vm.omrSummary, isEmpty);
      expect(vm.doc!.filename, 'orchestra.musicxml');
      expect(find.byWidgetPredicate((w) => w is Image && w.image is NetworkImage), findsNothing);
      final enginePicker = find.byType(DropdownButtonFormField<String>);
      await tester.ensureVisible(enginePicker);
      await tester.pumpAndSettle();
      await tester.tap(enginePicker);
      await tester.pumpAndSettle();
      await tester.tap(find.text('简谱拍照/PDF OMR 引擎').last);
      await tester.pumpAndSettle();
      expect(find.text(vm.s.omrSinglePart), findsNothing);
      expect(find.text(vm.s.omrCleanPencil), findsNothing);
      final part = find.byKey(const ValueKey('scan_part_name'));
      await tester.ensureVisible(part);
      await tester.enterText(part, 'Cello');
      vm.editJianpuDraft('1=C 4/4 | 2 2 2 2 |', 'My draft', 'Viola');
      await tester.ensureVisible(start);
      await tester.pumpAndSettle();
      await tester.tap(start);
      await tester.pumpAndSettle();
      await tester.tap(find.text('保留草稿'));
      await tester.pumpAndSettle();
      expect(api.jianpuPart, isNull);
      expect(vm.jianpuTitle, 'My draft');
      expect(vm.jianpuPart, 'Viola');
      await tester.ensureVisible(start);
      await tester.pumpAndSettle();
      await tester.tap(start);
      await tester.pumpAndSettle();
      await tester.tap(find.text('替换草稿'));
      await tester.pumpAndSettle();
      expect(api.jianpuPart, 'Cello');
      expect(vm.jianpuText,'1=C 4/4 | 1 2 3 4 |');
      expect(vm.jianpuPart,'Cello');
      expect(api.requested, '1');
      expect(vm.hasCurrentScanResult, isTrue);
      expect(tester.takeException(), isNull);
    } finally {
      await tester.pumpWidget(const SizedBox.shrink());
      await vm.shutdown();
      vm.dispose();
    }
  });

  testWidgets('Scan preflight displays blank page warning and survives a missing preview', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final engine = _DelayedImageAnalysis();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: _ScanBackend(), rustEngine: engine);
    await vm.initialize();
    try {
      vm.selectTab(WorkspaceTab.omr);
      engine.result.complete(RustImagePrep.fromJson({
        'is_blank_or_cover':true, 'width': 120, 'height':120, 'staff_band_count':0,
      }));
      await vm.selectOmrFile('Missing-new-cover.png');
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pumpAndSettle();
      expect(find.textContaining('空白页'), findsOneWidget);
      expect(find.textContaining('无法预览'), findsOneWidget);
      expect(find.textContaining('120×120'), findsOneWidget);
      expect(tester.takeException(), isNull);
      await tester.tap(find.byKey(const Key('lang_switch_pill')));
      await tester.pumpAndSettle();
      expect(find.textContaining('blank page'), findsOneWidget);
      expect(find.textContaining('Preview unavailable'), findsOneWidget);
      expect(tester.takeException(), isNull);
      await vm.selectOmrFile('Replacement.pdf');
      await tester.pumpAndSettle();
      expect(find.textContaining('blank page'), findsNothing);
      expect(find.textContaining('120×120'), findsNothing);
      expect(tester.takeException(), isNull);
    } finally {
      await tester.pumpWidget(const SizedBox.shrink());
      await vm.shutdown();
      vm.dispose();
    }
  });

  testWidgets('Update channel, progress, uncertain cancel and unavailable installer', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final api = _UpdateBackend();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: _OfflineEngine());
    await vm.initialize();
    Future<void> tap(String text) async {
      final target = find.text(text).last;
      await tester.ensureVisible(target);
      await tester.pumpAndSettle();
      await tester.tap(target);
      await tester.pumpAndSettle();
    }
    try {
      vm.selectTab(WorkspaceTab.about);
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pumpAndSettle();
      await tap('检查更新');
      expect(api.channels, ['stable']);
      expect(vm.statusToast, contains('0.5.0'));
      expect(vm.statusToast, contains('0.4.0'));
      await tap('正式版');
      await tap('测试版（含正式版）');
      expect(vm.updateChannel, 'beta');
      expect(vm.updateInfo, isNull);
      expect(vm.statusToast, isNull);
      await tap('检查更新');
      expect(api.channels, ['stable', 'beta']);
      await tap('下载并安装');
      expect(api.starts, 1);
      await tester.pump(const Duration(milliseconds: 450));
      expect(vm.updateDownloadProgress!['percent'], 4.1);
      api.refuseCancel = true;
      await tap('取消下载');
      expect(vm.downloadingUpdate, isTrue);
      expect(vm.errorMessage, contains('cancel failed'));
      api.refuseCancel = false;
      await tap('取消下载');
      expect(api.cancels, 2);
      expect(vm.downloadingUpdate, isFalse);
      expect(vm.statusToast, contains('已取消'));
      await tap('下载并安装');
      api.completed = true;
      await tester.pump(const Duration(milliseconds: 550));
      expect(vm.downloadingUpdate, isFalse);
      expect(vm.statusToast, isNot(contains('已校验并启动')));
      expect(vm.statusToast, contains('校验'));
      api.missingChecksum = true;
      await tap('检查更新');
      expect(find.text('下载并安装'), findsNothing);
      expect(find.text('去下载页'), findsOneWidget);
      expect(api.starts, 2);
      await tester.tap(find.byKey(const Key('lang_switch_pill')));
      await tester.pumpAndSettle();
      await tap('Beta');
      await tap('Stable');
      await tap('Check Updates');
      expect(vm.updateChannel, 'stable');
      expect(vm.statusToast, 'Current V0.5.0 · Latest V0.4.0');
      expect(find.text('Download & Install'), findsNothing);
      api.emptyFeed = true;
      await tap('Check Updates');
      expect(api.channels.last, 'stable');
      expect(vm.updateInfo, isNull);
      expect(vm.statusToast, isNull);
      expect(vm.errorMessage, contains('No matching release'));
      expect(tester.takeException(), isNull);
    } finally {
      await tester.pumpWidget(const SizedBox.shrink());
      await vm.shutdown();
      vm.dispose();
    }
  });

  testWidgets('Orchestral dictionary displays variants and retains unsaved entries', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final api = _DictionaryBackend();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: _OfflineEngine());
    await vm.initialize();
    try {
      vm.selectTab(WorkspaceTab.symbols);
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pumpAndSettle();
      expect(vm.multilingualMarkings.length, 30);
      expect(find.text('con sord.'), findsOneWidget);
      expect(find.textContaining('mit dämpfer'), findsOneWidget);
      final fields = find.byType(TextField);
      await tester.enterText(fields.at(0), 'mit D.');
      await tester.enterText(fields.at(1), 'con sord.');
      await tester.enterText(fields.at(2), '加弱音器');
      await tester.tap(find.text(vm.s.addSymbolBtn));
      await tester.pumpAndSettle();
      expect(api.attempts, 1);
      expect(tester.widget<TextField>(fields.first).controller!.text, 'mit D.');
      expect(vm.customSymbols, isEmpty);
      await tester.tap(find.text(vm.s.railSplit));
      await tester.pumpAndSettle();
      await tester.tap(find.text(vm.s.railSymbols));
      await tester.pumpAndSettle();
      expect(tester.widget<TextField>(fields.first).controller!.text, 'mit D.');
      expect(tester.widget<TextField>(fields.at(1)).controller!.text, 'con sord.');
      expect(tester.widget<TextField>(fields.at(2)).controller!.text, '加弱音器');
      api.reject = false;
      final slow = Completer<Map<String, dynamic>>();
      api.firstRead = slow;
      final refreshing = vm.refreshTheoryAndSymbols();
      expect(api.firstRead, isNull);
      await tester.tap(find.text(vm.s.addSymbolBtn));
      await tester.pumpAndSettle();
      expect(api.attempts, 2);
      expect(vm.customSymbols.single['canonical'], 'con sord.');
      slow.complete({'custom_symbols': []});
      await refreshing;
      await tester.pumpAndSettle();
      expect(vm.customSymbols.single['canonical'], 'con sord.');
      expect(tester.widget<TextField>(fields.first).controller!.text, isEmpty);
      expect(find.textContaining('mit D.  →  con sord.'), findsOneWidget);
      api.waiting = Completer<void>();
      await tester.enterText(fields.first, 's.p.');
      await tester.enterText(fields.at(1), 'sul pont.');
      await tester.tap(find.text(vm.s.addSymbolBtn));
      await tester.pump();
      expect(api.attempts, 3);
      expect(vm.busy, isTrue);
      await tester.tap(find.text(vm.s.railSplit));
      await tester.pump();
      await tester.tap(find.text(vm.s.railSymbols));
      await tester.pump();
      expect(tester.widget<TextField>(fields.first).controller!.text, 's.p.');
      await tester.enterText(fields.first, 's.t.');
      api.waiting!.complete();
      await tester.pumpAndSettle();
      expect(vm.customSymbols.last['raw_label'], 's.p.');
      expect(tester.widget<TextField>(fields.first).controller!.text, 's.t.');
      expect(tester.takeException(), isNull);
    } finally {
      await tester.pumpWidget(const SizedBox.shrink());
      await vm.shutdown();
      vm.dispose();
    }
  });

  testWidgets('Jianpu uses the chosen part and keeps manual edits across tabs', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final api = _WidgetBackend();
    final vm = WorkbenchViewModel(ms4Embed: _WidgetEditor(), backend: api, rustEngine: _OfflineEngine());
    await vm.initialize();
    try {
      await vm.openMusicXmlFile('Suite.musicxml');
      vm.selectTab(WorkspaceTab.jianpu);
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.tap(find.byKey(const Key('jianpu_source_part')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Long orchestral instrument name 3').last);
      await tester.pumpAndSettle();
      expect(vm.selectedPartId, 'P3');
      await tester.tap(find.text(vm.s.toMovable));
      await tester.pumpAndSettle();
      expect(api.convertedPart, 2);
      expect(find.text('Viola'), findsOneWidget);
      const edited = '1=C 4/4 | 5 6 7 1 |';
      await tester.enterText(find.byType(TextField).last, edited);
      await tester.tap(find.text(vm.s.railSplit));
      await tester.pumpAndSettle();
      expect(vm.tab, WorkspaceTab.splitMerge);
      await tester.tap(find.text(vm.s.railJianpu));
      await tester.pumpAndSettle();
      expect(find.text(edited), findsOneWidget);
      expect(find.text('Viola'), findsOneWidget);
      api.convertedPart = null;
      await tester.tap(find.text(vm.s.toFixed));
      await tester.pumpAndSettle();
      expect(find.text('保留草稿'), findsOneWidget);
      await tester.tap(find.text('保留草稿'));
      await tester.pumpAndSettle();
      expect(api.convertedPart, isNull);
      expect(vm.jianpuText, edited);
      await tester.tap(find.text(vm.s.toFixed));
      await tester.pumpAndSettle();
      await tester.tap(find.text('替换草稿'));
      await tester.pumpAndSettle();
      expect(api.convertedPart, 2);
      expect(vm.jianpuMode, 'fixed');
      expect(vm.jianpuText, '1=C 4/4 | 1 2 3 4 |');
      expect(find.text(edited), findsNothing);
      expect(tester.takeException(), isNull);
    } finally {
      await vm.shutdown();
    }
  }, timeout: const Timeout(Duration(seconds: 30)));

  testWidgets('loaded orchestra can reach later notes and validation targets', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final player = _PreviewAudioBackend();
    final vm = _RehearsalModel(player);
    await vm.initialize();
    try {
      await vm.openMusicXmlFile('Symphony No. 5 - Full Orchestra - Rehearsal 2 - very long title.musicxml');
      expect(vm.doc!.parts.length, 30);
      expect(vm.measureDetail!.notes.length, 20);
      for (final page in [1, 2]) {
        vm.setPage(page);
        final image = await tester.runAsync(() => createTestImage(width: 600 + page, height: 900));
        final provider = NetworkImage(vm.currentPreviewPngUrl!);
        PaintingBinding.instance.imageCache.putIfAbsent(
          provider,
          () => OneFrameImageStreamCompleter(Future.value(ImageInfo(image: image!))),
        );
      }
      vm.setPage(1);
      await tester.pumpWidget(MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)));
      await tester.pump(const Duration(milliseconds: 300));
      expect(vm.doc!.validation?.errorCount, 1);
      expect(vm.doc!.validation?.warningCount, 2);
      expect(tester.takeException(), isNull);
      await tester.pumpAndSettle();
      for (final label in [vm.s.playAudio, vm.s.stopAudio, vm.s.playAudio]) {
        final button = find.text(label);
        await tester.ensureVisible(button);
        await tester.pumpAndSettle();
        await tester.tap(button);
        await tester.pumpAndSettle();
      }
      expect(player.completions.length,2);
      player.completions.first();
      await tester.pumpAndSettle();
      expect(find.text(vm.s.stopAudio),findsOneWidget);
      player.completions.last();
      await tester.pumpAndSettle();
      expect(find.text(vm.s.playAudio),findsOneWidget);
      expect(find.text(vm.s.stopAudio),findsNothing);
      final rehearsal = find.text('R20');
      await tester.ensureVisible(rehearsal);
      await tester.pumpAndSettle();
      await tester.tap(rehearsal);
      await tester.pumpAndSettle();
      expect(vm.measureDetail!.measure, '200');
      expect(find.textContaining('自由节拍'), findsWidgets);
      final autoPad = find.widgetWithText(OutlinedButton, vm.s.autoPad);
      final insertBar = find.widgetWithText(OutlinedButton, vm.s.insertBar);
      expect(tester.widget<OutlinedButton>(autoPad).onPressed, isNull);
      expect(tester.widget<OutlinedButton>(insertBar).onPressed, isNull);
      final sheet = find.byWidgetPredicate((w) => w is Image && w.image is NetworkImage);
      final raw = find.descendant(of: sheet, matching: find.byType(RawImage));
      expect(tester.widget<RawImage>(raw).image!.width, 601);
      final width = tester.getSize(sheet).width;
      await tester.tap(find.byTooltip('放大'));
      await tester.pumpAndSettle();
      expect(tester.getSize(sheet).width, greaterThan(width * 1.1));
      await tester.tap(find.byTooltip('缩小'));
      await tester.pumpAndSettle();
      expect(tester.getSize(sheet).width, closeTo(width, 0.1));
      await tester.tap(find.byTooltip('下一页'));
      await tester.pumpAndSettle();
      expect(vm.currentPage, 2);
      expect(tester.widget<RawImage>(raw).image!.width, 602);
      await tester.tap(find.byTooltip('上一页'));
      await tester.pumpAndSettle();
      expect(vm.currentPage, 1);
      expect(tester.widget<RawImage>(raw).image!.width, 601);
      final last = find.byKey(const ValueKey('measure_note_19'));
      await tester.ensureVisible(last);
      await tester.pumpAndSettle();
      await tester.tap(last);
      // The note row also supports double-click to edit.
      await tester.pump(const Duration(milliseconds: 360));
      await tester.pumpAndSettle();
      expect(vm.selectedNoteIndex, 19);
      final percussion = find.byKey(const ValueKey('measure_note_18'));
      expect(find.descendant(of: percussion, matching:find.text('无固定音高')), findsOneWidget);
      expect(vm.measureDetail!.notes[18].toBackendJson()['step'], isNull);
      await tester.ensureVisible(percussion);
      await tester.pumpAndSettle();
      await tester.tap(find.descendant(of: percussion, matching:find.byIcon(Icons.edit_outlined)));
      await tester.pump(const Duration(milliseconds: 360));
      await tester.pumpAndSettle();
      expect(find.byType(AlertDialog), findsOneWidget);
      expect(find.text('音名'), findsNothing);
      expect(find.text('弓法'), findsNothing);
      await tester.tap(find.byKey(const ValueKey('percussion_articulation')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('重音').last);
      await tester.pumpAndSettle();
      expect(find.text('重音'), findsOneWidget);
      await tester.tap(find.text('取消'));
      await tester.pumpAndSettle();
      final third = find.byKey(const ValueKey('validation_P3_42_2'));
      await tester.ensureVisible(third);
      await tester.pumpAndSettle();
      await tester.tap(third);
      await tester.pumpAndSettle();
      expect(vm.selectedPartId, 'P3');
      expect(vm.measureDetail!.measure, '42');
      expect(find.textContaining('1.75 / 1.75'), findsOneWidget);
      expect(tester.widget<OutlinedButton>(autoPad).onPressed, isNotNull);
      expect(tester.widget<OutlinedButton>(insertBar).onPressed, isNotNull);
      await tester.tap(find.byKey(const Key('lang_switch_pill')));
      await tester.pumpAndSettle();
      expect(find.text(vm.s.validationErrors(1)), findsOneWidget);
      expect(tester.takeException(), isNull);
    } finally {
      await vm.shutdown();
    }
  }, timeout: const Timeout(Duration(seconds: 30)));

  for (final size in [const Size(1050, 700), const Size(1280, 800)]) {
    testWidgets('laptop navigation at $size in both languages', (tester) async {
      tester.view.physicalSize = size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final vm = WorkbenchViewModel(
        ms4Embed: _WidgetEditor(),
        rustEngine: _OfflineEngine(),
        backend: _WidgetBackend(),
      );
      await vm.initialize();
      final originalHandler = FlutterError.onError;
      final errors = <String>[];
      FlutterError.onError = (details) {
        errors.add('${vm.tab.name} ${vm.lang.name} ${details.toString()}');
      };
      try {
        await tester.pumpWidget(
          MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)),
        );
        for (final english in [false, true]) {
          if (english) {
            await tester.tap(find.byKey(const Key('lang_switch_pill')));
            await tester.pumpAndSettle();
          }
          final s = vm.s;
          expect(s.isZh, !english);
          final workspaces = {
            s.railOmr: WorkspaceTab.omr,
            s.railSplit: WorkspaceTab.splitMerge,
            s.railJianpu: WorkspaceTab.jianpu,
            s.railSymbols: WorkspaceTab.symbols,
            s.railAbout: WorkspaceTab.about,
            s.railEdit: WorkspaceTab.editor,
          };
          for (final entry in workspaces.entries) {
            await tester.tap(find.text(entry.key).first);
            await tester.pumpAndSettle();
            expect(vm.tab, entry.value, reason: entry.key);
          }
        }
      } finally {
        FlutterError.onError = originalHandler;
        await vm.shutdown();
      }
      expect(errors, isEmpty);
    }, timeout: const Timeout(Duration(seconds: 30)));
  }

  testWidgets('split controls remain accessible on a small Windows laptop', (tester) async {
    tester.view.physicalSize = const Size(1050, 700);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final vm = WorkbenchViewModel(
      ms4Embed: _WidgetEditor(),
      rustEngine: _OfflineEngine(),
      backend: _WidgetBackend(),
    )..selectTab(WorkspaceTab.splitMerge);
    await vm.initialize();
    expect(vm.initializing, isFalse);
    await tester.pumpWidget(
      MaterialApp(theme: buildUrtextTheme(), home: WorkbenchShell(vm: vm)),
    );
    expect(find.text(vm.s.optDivisi), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.tap(find.byKey(const Key('lang_switch_pill')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('workspace_menu')));
    await tester.pumpAndSettle();
    expect(find.text('Split / Merge'), findsOneWidget);
    await tester.tap(find.text('Split / Merge'));
    await tester.pumpAndSettle();
    expect(vm.tab, WorkspaceTab.splitMerge);
    expect(tester.takeException(), isNull);
    const turns = Key('optimize_page_turns');
    expect(tester.widget<CheckboxListTile>(find.byKey(turns)).value, isTrue);
    await tester.tap(find.byKey(turns));
    await tester.pumpAndSettle();
    expect(tester.widget<CheckboxListTile>(find.byKey(turns)).value, isFalse);
    await tester.tap(find.text(vm.s.optDivisi));
    await tester.pumpAndSettle();
    final divisi = find.ancestor(of: find.text(vm.s.optDivisi), matching: find.byType(CheckboxListTile));
    expect(tester.widget<CheckboxListTile>(divisi).value, isTrue);
    await vm.shutdown();
  }, timeout: const Timeout(Duration(seconds: 20)));

  testWidgets('Yunlu Score WorkbenchShell renders default Simplified Chinese, toggles to English, and switches all tabs cleanly',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1600, 960);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);

    final vm = WorkbenchViewModel(
      rustEngine: RustEngineService(binaryPath: '__nonexistent__'),
      backend: _WidgetBackend(),
    );
    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('zh', 'CN'),
        theme: buildUrtextTheme(),
        home: WorkbenchShell(vm: vm),
      ),
    );

    // 1. Default Simplified Chinese verification (丝竹雅韵 v0.1.0)
    expect(find.text('丝竹雅韵'), findsOneWidget);
    expect(find.text('OMR 识谱'), findsOneWidget);
    expect(find.text('总谱拆合'), findsOneWidget);
    expect(find.text('精修与移调'), findsOneWidget);
    expect(find.text('简谱互转'), findsOneWidget);
    expect(find.text('导出 .mscz'), findsOneWidget);
    expect(find.text('交互精修 (内置 MS4)'), findsOneWidget);

    await tester.tap(find.text('总谱拆合'));
    await tester.pump();
    expect(find.text('总谱拆分谱（Full Score → Parts）'), findsOneWidget);
    expect(find.text('分谱合总谱（Parts → Full Score）'), findsOneWidget);

    await tester.tap(find.text('OMR 识谱'));
    await tester.pump();
    expect(find.text('纸质 / PDF / 手写乐谱电子化'), findsOneWidget);

    await tester.tap(find.text('简谱互转'));
    await tester.pump();
    expect(find.text('五线谱 ↔ 简谱双向引擎'), findsOneWidget);

    // 2. Bilingual toggle -> English verification (Graceful Melody)
    await tester.tap(find.byKey(const Key('lang_switch_pill')));
    await tester.pump();
    expect(find.text('Graceful Melody'), findsOneWidget);
    expect(find.text('OMR Scan'), findsOneWidget);
    expect(find.text('Split / Merge'), findsOneWidget);
    expect(find.text('Edit & Transpose'), findsOneWidget);
    expect(find.text('Export .mscz'), findsOneWidget);

    await tester.tap(find.text('Edit & Transpose'));
    await tester.pump();
    expect(find.text('Clef, Transpose & Measure'), findsOneWidget);
    expect(find.text('Interactive Edit (MS4)'), findsOneWidget);

    // 3. Toggle back to Simplified Chinese and verify About & GitHub Updater page
    await tester.tap(find.byKey(const Key('lang_switch_pill')));
    await tester.pump();
    expect(find.text('丝竹雅韵'), findsOneWidget);
    expect(find.text('谱号、移调与小节精修'), findsOneWidget);

    await tester.tap(find.text('关于'));
    await tester.pump();
    expect(find.text('更新日志与仓库更新'), findsOneWidget);
    expect(find.text('检查更新'), findsOneWidget);
    expect(find.text('GNU General Public License v3.0'), findsOneWidget);
    expect(find.text('功能概览'), findsOneWidget);
  });

  testWidgets('All Material 3 buttons resolve explicitly to NotoSansSC with Microsoft YaHei fallback (no mixed CJK weight bug)',
      (WidgetTester tester) async {
    TextStyle? outlinedResolved;
    TextStyle? elevatedResolved;
    TextStyle? textBtnResolved;

    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('zh', 'CN'),
        supportedLocales: const [Locale('zh', 'CN'), Locale('en', 'US')],
        localizationsDelegates: const [
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        theme: buildUrtextTheme(),
        home: Scaffold(
          body: Column(
            children: [
              OutlinedButton(
                onPressed: () {},
                child: Builder(builder: (ctx) {
                  outlinedResolved = DefaultTextStyle.of(ctx).style;
                  return const Text('自动补休止 · 另存无损 .musicxml 工程');
                }),
              ),
              ElevatedButton(
                onPressed: () {},
                child: Builder(builder: (ctx) {
                  elevatedResolved = DefaultTextStyle.of(ctx).style;
                  return const Text('执行移调');
                }),
              ),
              TextButton(
                onPressed: () {},
                child: Builder(builder: (ctx) {
                  textBtnResolved = DefaultTextStyle.of(ctx).style;
                  return const Text('取消');
                }),
              ),
            ],
          ),
        ),
      ),
    );

    for (final st in [outlinedResolved, elevatedResolved, textBtnResolved]) {
      expect(st, isNotNull);
      expect(st!.fontFamily, equals('NotoSansSC'));
      expect(st.fontFamilyFallback, contains('Microsoft YaHei UI'));
    }
  });

  testWidgets('Unsaved-changes close prompt displays native bilingual Chinese dialog and stays open until user clicks',
      (WidgetTester tester) async {
    tester.view.physicalSize = const Size(1600, 960);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);

    final vm = WorkbenchViewModel(
      rustEngine: RustEngineService(binaryPath: '__nonexistent__'),
      backend: _WidgetBackend(),
    );
    await tester.pumpWidget(
      MaterialApp(
        locale: const Locale('zh', 'CN'),
        theme: buildUrtextTheme(),
        home: WorkbenchShell(vm: vm),
      ),
    );

    expect(vm.onClosePromptRequested, isNotNull);
    vm.onClosePromptRequested!();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));

    expect(find.text('保存乐谱修改？'), findsOneWidget);
    expect(find.text('保存并退出'), findsOneWidget);
    expect(find.text('不保存退出'), findsOneWidget);
    expect(find.text('取消'), findsOneWidget);

    await tester.tap(find.text('取消'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('保存乐谱修改？'), findsNothing);
  });
}

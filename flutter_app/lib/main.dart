import 'dart:io';
import 'dart:ui';

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';

import 'data/services/backend_service.dart';
import 'data/services/ms4_embed_service.dart';
import 'data/services/rust_engine_service.dart';
import 'ui/core/l10n/app_strings.dart';
import 'ui/core/theme/urtext_theme.dart';
import 'ui/features/workbench/view_models/workbench_view_model.dart';
import 'ui/features/workbench/views/workbench_shell.dart';

void main(List<String> args) {
  WidgetsFlutterBinding.ensureInitialized();
  String? initialScore;
  for (final arg in args) {
    final trimmed = arg.trim();
    if (trimmed.isNotEmpty && !trimmed.startsWith('-') && File(trimmed).existsSync()) {
      initialScore = trimmed;
      break;
    }
  }
  runApp(YunluScoreApp(initialScorePath: initialScore));
}

class YunluScoreApp extends StatefulWidget {
  const YunluScoreApp({super.key, this.initialScorePath});

  final String? initialScorePath;

  @override
  State<YunluScoreApp> createState() => _YunluScoreAppState();
}

class _YunluScoreAppState extends State<YunluScoreApp> {
  late final RustEngineService _rust;
  late final BackendService _backend;
  late final Ms4EmbedService _ms4Embed;
  late final WorkbenchViewModel _vm;
  late final AppLifecycleListener _lifecycle;

  @override
  void initState() {
    super.initState();
    _rust = RustEngineService();
    _backend = BackendService();
    _ms4Embed = Ms4EmbedService();
    _vm = WorkbenchViewModel(
      rustEngine: _rust,
      backend: _backend,
      ms4Embed: _ms4Embed,
    );
    _vm.initialize(initialScorePath: widget.initialScorePath);
    _lifecycle = AppLifecycleListener(
      onExitRequested: () async {
        return await _vm.requestAppExit() ? AppExitResponse.exit : AppExitResponse.cancel;
      },
    );
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    _vm.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: _vm,
      builder: (context, _) {
        final isZh = _vm.lang == AppLang.zh;
        return MaterialApp(
          title: _vm.s.appFullTitle,
          locale: isZh ? const Locale('zh', 'CN') : const Locale('en', 'US'),
          supportedLocales: const [Locale('zh', 'CN'), Locale('en', 'US')],
          localizationsDelegates: const [
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          debugShowCheckedModeBanner: false,
          theme: buildUrtextTheme(),
          home: WorkbenchShell(vm: _vm),
        );
      },
    );
  }
}

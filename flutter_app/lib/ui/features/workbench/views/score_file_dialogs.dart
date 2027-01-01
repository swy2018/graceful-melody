import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:path/path.dart' as p;

import '../view_models/workbench_view_model.dart';

extension ScoreFileDialogs on WorkbenchViewModel {
  Future<FilePickerResult?> pickInputs({
    required List<String> allowedExtensions,
    bool allowMultiple = false,
  }) => chooseFile(() async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: allowedExtensions,
      allowMultiple: allowMultiple,
    );
    if (result == null || result.files.isEmpty) return null;
    if (!allowMultiple && result.files.length != 1) {
      throw Exception(s.t('请选择一个文件', 'Select a single file.'));
    }
    return result;
  });

  Future<String?> pickOutput({
    required String dialogTitle,
    required String fileName,
    required List<String> allowedExtensions,
    bool bindScore = true,
  }) => chooseFile(() async {
    final suffix = '.${allowedExtensions.first}';
    final save = await FilePicker.platform.saveFile(
      dialogTitle: dialogTitle,
      fileName: _suggestion(fileName, suffix),
      type: FileType.custom,
      allowedExtensions: allowedExtensions,
    );
    if (save == null || save.trim().isEmpty) return null;
    final extension = p.extension(save).toLowerCase();
    if (allowedExtensions.any((e) => extension == '.$e')) return save;
    // A Windows dialog can return a bare file stem. Its overwrite prompt
    // did not cover the suffixed path. Never replace that file implicitly.
    if (extension.isEmpty) {
      final path = '$save$suffix';
      if (FileSystemEntity.typeSync(path, followLinks: false) == FileSystemEntityType.notFound) {
        return path;
      }
      throw Exception(s.t('同名文件已存在，请填写完整文件名确认替换', 'File exists. Enter the full name to confirm replacement.'));
    }
    throw Exception(s.t('请使用 $suffix 扩展名', 'Use the $suffix extension.'));
  }, bindScore: bindScore);
}

// Windows file_picker validates the suggested title inside its dialog
// isolate. Avoid reserved characters before opening that isolate.
String _suggestion(String title, String suffix) {
  var stem = title.toLowerCase().endsWith(suffix) ? title.substring(0, title.length - suffix.length) : title;
  stem = String.fromCharCodes(stem.runes.take(100))
      .replaceAll(RegExp(r'[<>:"/\\|?*\x00-\x1f]'), '_').trim().replaceFirst(RegExp(r'[. ]+$'), '');
  if (stem.isEmpty) stem = 'Score';
  if (RegExp(r'^(con|aux|prn|nul|com[1-9]|lpt[1-9])(\.|$)', caseSensitive: false).hasMatch(stem)) {
    stem = '_$stem';
  }
  return '$stem$suffix';
}

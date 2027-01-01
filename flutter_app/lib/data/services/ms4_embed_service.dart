import 'package:flutter/services.dart';

/// Dart bridge to the native Win32 Ms4EmbedHost inside flutter_window.cpp.
/// Gracefully no-ops in headless widget tests where the Windows Runner channel isn't mounted.
class Ms4EmbedService {
  Ms4EmbedService() {
    _channel.setMethodCallHandler(_handleNativeCall);
  }

  static const MethodChannel _channel = MethodChannel('yunlu/ms4_embed');

  VoidCallback? onEmbedded;
  VoidCallback? onClosed;
  VoidCallback? onRequestClose;
  void Function(String error)? onError;

  Future<dynamic> _handleNativeCall(MethodCall call) async {
    switch (call.method) {
      case 'onEmbedded':
        onEmbedded?.call();
        break;
      case 'onClosed':
        onClosed?.call();
        break;
      case 'onRequestClose':
        onRequestClose?.call();
        break;
      case 'onError':
        final args = call.arguments;
        final msg = args is Map ? (args['error']?.toString() ?? 'MS4 embed error') : 'MS4 embed error';
        onError?.call(msg);
        break;
    }
    return null;
  }

  Future<bool> openScore({
    required String exePath,
    required String filePath,
    required int x,
    required int y,
    required int width,
    required int height,
    required int cropTop,
    required bool visible,
  }) async {
    try {
      final res = await _channel.invokeMethod<bool>('openScore', {
        'exePath': exePath,
        'filePath': filePath,
        'x': x,
        'y': y,
        'width': width,
        'height': height,
        'cropTop': cropTop,
        'visible': visible,
      });
      return res == true;
    } on MissingPluginException {
      return false;
    } catch (_) {
      return false;
    }
  }

  Future<void> setBounds({
    required int x,
    required int y,
    required int width,
    required int height,
    required int cropTop,
    required bool visible,
  }) async {
    try {
      await _channel.invokeMethod<void>('setBounds', {
        'x': x,
        'y': y,
        'width': width,
        'height': height,
        'cropTop': cropTop,
        'visible': visible,
      });
    } on MissingPluginException {
      // Safe no-op in tests
    } catch (_) {}
  }

  Future<bool> sendSave() async {
    try {
      final res = await _channel.invokeMethod<bool>('sendSave');
      return res == true;
    } on MissingPluginException {
      return false;
    } catch (_) {
      return false;
    }
  }

  // The host checks for unsaved edits in the same call that closes the
  // child window. Treat a refusal or a lost response as a cancelled exit.
  Future<bool> close() async {
    try {
      return await _channel.invokeMethod<bool>('close') == true;
    } on MissingPluginException {
      return false;
    } catch (_) {
      return false;
    }
  }

  Future<bool?> hasUnsavedChanges() async {
    try {
      return await _channel.invokeMethod<bool>('hasUnsavedChanges');
    } catch (_) {
      return null;
    }
  }

  Future<bool> confirmSavedClose() async {
    try {
      return await _channel.invokeMethod<bool>('confirmSavedClose') == true;
    } catch (_) {
      return false;
    }
  }

  Future<bool> confirmClose() async {
    try {
      final res = await _channel.invokeMethod<bool>('confirmClose');
      return res == true;
    } on MissingPluginException {
      return false;
    } catch (_) {
      return false;
    }
  }
}

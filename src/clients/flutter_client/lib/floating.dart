import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// 悬浮球状态（仅 Android 原生侧提供）。
class FloatingStatus {
  const FloatingStatus({
    required this.overlayGranted,
    required this.running,
    this.address = '',
  });

  final bool overlayGranted;
  final bool running;
  final String address;
}

/// 与 Android 悬浮球服务通信的桥。非 Android 平台全部安全降级。
class FloatingBridge {
  static const MethodChannel _channel = MethodChannel('shihai/floating');

  static VoidCallback? _openChat;
  static VoidCallback? _openSettings;

  static bool get supported =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  /// 注册一次原生主动唤起聊天的回调（用户点「打开聊天」时）。
  static void install() {
    if (!supported) return;
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'openChatRequested') _openChat?.call();
      if (call.method == 'openSettingsRequested') _openSettings?.call();
      return null;
    });
  }

  static void setOpenChatHandler(VoidCallback? callback) {
    _openChat = callback;
  }

  /// 悬浮球卡片点「改地址」时，回到连接页。
  static void setOpenSettingsHandler(VoidCallback? callback) {
    _openSettings = callback;
  }

  static Future<bool> consumeOpenSettings() async {
    if (!supported) return false;
    try {
      return await _channel.invokeMethod<bool>('consumeOpenSettings') ?? false;
    } catch (_) {
      return false;
    }
  }

  static Future<FloatingStatus?> status() async {
    if (!supported) return null;
    try {
      final map = await _channel.invokeMapMethod<String, dynamic>('status');
      if (map == null) return null;
      return FloatingStatus(
        overlayGranted: map['overlay'] == true,
        running: map['running'] == true,
        address: (map['address'] as String?) ?? '',
      );
    } catch (_) {
      return null;
    }
  }

  static Future<bool> overlayGranted() async {
    final current = await status();
    return current?.overlayGranted ?? false;
  }

  static Future<void> requestOverlay() async {
    if (!supported) return;
    try {
      await _channel.invokeMethod<bool>('requestOverlay');
    } catch (_) {}
  }

  static Future<void> requestNotifications() async {
    if (!supported) return;
    try {
      await _channel.invokeMethod<bool>('requestNotifications');
    } catch (_) {}
  }

  static Future<bool> start(String address) async {
    if (!supported) return false;
    try {
      return await _channel.invokeMethod<bool>(
            'startFloating',
            <String, dynamic>{'address': address},
          ) ??
          false;
    } catch (_) {
      return false;
    }
  }

  static Future<void> stop() async {
    if (!supported) return;
    try {
      await _channel.invokeMethod<bool>('stopFloating');
    } catch (_) {}
  }

  /// 把她这次回复用的表情推给悬浮球（id 与后端 expr / manifest 一致）。
  /// 球没开着时也会记住，下次启动直接是这张脸。
  static Future<void> setExpression(String expr) async {
    if (!supported || expr.trim().isEmpty) return;
    try {
      await _channel.invokeMethod<bool>(
        'setExpression',
        <String, dynamic>{'expr': expr.trim()},
      );
    } catch (_) {}
  }

  static Future<bool> consumeOpenChat() async {
    if (!supported) return false;
    try {
      return await _channel.invokeMethod<bool>('consumeOpenChat') ?? false;
    } catch (_) {
      return false;
    }
  }
}

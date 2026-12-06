import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';

import 'api.dart';

/// 聊天页的嘴巴和耳朵：原生录音（AudioRecord→wav）、原生放音（MediaPlayer）、
/// 以及把录出来的 wav 按 multipart 传给 /api/voice/stt。
///
/// 不引第三方插件：record / just_audio 都要重新联网拉 pub，校内网不稳；
/// 这几件事平台自带的 API 就能做完。
class NativeVoice {
  static const MethodChannel _ch = MethodChannel('shihai/audio');
  static bool _listening = false;

  static Future<bool> hasPermission() async =>
      (await _ch.invokeMethod<bool>('hasPermission')) ?? false;

  static Future<bool> start() async {
    try {
      return (await _ch.invokeMethod<bool>('start')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// 返回 {path, ms, bytes}；太短或取消时 path 为空。
  static Future<Map<String, dynamic>> stop({bool cancel = false}) async {
    try {
      final r = await _ch.invokeMethod<Map>('stop', {'cancel': cancel});
      return r == null ? const {} : Map<String, dynamic>.from(r);
    } catch (_) {
      return const {};
    }
  }

  static Future<bool> playUrl(String url) async {
    try {
      return (await _ch.invokeMethod<bool>('play', {'url': url})) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// [b64] 只放 base64 本体，不带 data: 前缀。
  static Future<bool> playBase64(String b64) async {
    try {
      return (await _ch.invokeMethod<bool>('play', {'data': b64})) ?? false;
    } catch (_) {
      return false;
    }
  }

  static Future<void> stopPlay() async {
    try {
      await _ch.invokeMethod('stopPlay');
    } catch (_) {}
  }

  /// 播完 / 播放失败由原生回调过来，界面好把「正在放」的状态收掉。
  static void onFinished(void Function() cb) {
    if (_listening) return;
    _listening = true;
    _ch.setMethodCallHandler((call) async {
      if (call.method == 'finished' || call.method == 'failed') cb();
    });
  }
}

/// 把一段 wav 传到 POST /api/voice/stt。
///
/// 后端 serve.py 是把整包原样转给 AstrBot 插件的，插件那边只认字段名 `file`，
/// 所以这里必须自己拼 multipart，不能图省事发 JSON（网页版那段死代码就是发 JSON）。
Future<Map<String, dynamic>> uploadStt(String base, String wavPath) async {
  final file = File(wavPath);
  if (!await file.exists()) {
    throw ApiException('录音文件不在了');
  }
  final bytes = await file.readAsBytes();
  if (bytes.length < 4000) {
    throw ApiException('太短了');
  }
  final b = base.replaceAll(RegExp(r'/+$'), '');
  final boundary = 'shihai${DateTime.now().microsecondsSinceEpoch}';
  final body = BytesBuilder();
  void line(String s) => body.add(utf8.encode(s));
  line('--$boundary\r\n');
  line('Content-Disposition: form-data; name="file"; filename="voice.wav"\r\n');
  line('Content-Type: audio/wav\r\n\r\n');
  body.add(bytes);
  line('\r\n--$boundary--\r\n');

  final client = HttpClient()..connectionTimeout = const Duration(seconds: 10);
  try {
    final req = await client.postUrl(Uri.parse('$b/api/voice/stt'));
    req.headers.set(
      HttpHeaders.contentTypeHeader,
      'multipart/form-data; boundary=$boundary',
    );
    req.contentLength = body.length;
    req.add(body.takeBytes());
    final resp = await req.close().timeout(const Duration(seconds: 60));
    final raw = await utf8.decodeStream(resp);
    Map<String, dynamic> json;
    try {
      json = (jsonDecode(raw) as Map).cast<String, dynamic>();
    } catch (_) {
      throw ApiException('转写接口回了看不懂的东西：${raw.substring(0, raw.length > 80 ? 80 : raw.length)}');
    }
    if (resp.statusCode >= 400 && json['message'] == null) {
      throw ApiException('转写失败 ${resp.statusCode}');
    }
    return json;
  } finally {
    client.close(force: true);
  }
}

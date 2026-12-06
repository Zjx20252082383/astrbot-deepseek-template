import 'dart:convert';
import 'dart:io';

/// 极简 HTTP 客户端：原生页面直连 serve.py，不引第三方依赖。
/// 只处理两种情况——拿到 JSON 对象，或者抛出带人话的错误。
Future<Map<String, dynamic>> apiGet(String base, String path,
    {Duration timeout = const Duration(seconds: 6)}) async {
  final client = HttpClient()..connectionTimeout = timeout;
  try {
    final uri = Uri.parse('$base$path');
    final req = await client.getUrl(uri).timeout(timeout);
    final resp = await req.close().timeout(timeout);
    final text = await resp.transform(utf8.decoder).join().timeout(timeout);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw ApiException('HTTP ${resp.statusCode}');
    }
    return _decode(text);
  } on ApiException {
    rethrow;
  } catch (e) {
    throw ApiException('连不上：$e');
  } finally {
    client.close(force: true);
  }
}

Future<Map<String, dynamic>> apiPost(
    String base, String path, Map<String, dynamic> body,
    {Duration timeout = const Duration(seconds: 20)}) =>
    apiSend('POST', base, path, body, timeout: timeout);

/// 曲库/提醒这类接口要 PATCH 与 DELETE，之前只有 GET/POST 两档，补上这两个入口。
Future<Map<String, dynamic>> apiPatch(
        String base, String path, Map<String, dynamic> body,
        {Duration timeout = const Duration(seconds: 20)}) =>
    apiSend('PATCH', base, path, body, timeout: timeout);

Future<Map<String, dynamic>> apiDelete(String base, String path,
        {Duration timeout = const Duration(seconds: 20)}) =>
    apiSend('DELETE', base, path, null, timeout: timeout);

Future<Map<String, dynamic>> apiSend(
    String method, String base, String path, Map<String, dynamic>? body,
    {Duration timeout = const Duration(seconds: 20)}) async {
  final client = HttpClient()..connectionTimeout = timeout;
  try {
    final uri = Uri.parse('$base$path');
    final req = await client.openUrl(method, uri).timeout(timeout);
    if (body != null) {
      final bytes = utf8.encode(jsonEncode(body));
      req.headers.contentType =
          ContentType('application', 'json', charset: 'utf-8');
      // 必须显式给长度：不给的话 Dart 会走 chunked，serve.py 的
      // BaseHTTPRequestHandler 只认 Content-Length，读到的 body 是空串，
      // /api/control 就永远回 {"status":"error"}，参数自然一个都读不出来。
      req.contentLength = bytes.length;
      req.add(bytes);
    }
    final resp = await req.close().timeout(timeout);
    final text = await resp.transform(utf8.decoder).join().timeout(timeout);
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw ApiException('HTTP ${resp.statusCode}');
    }
    return _decode(text);
  } on ApiException {
    rethrow;
  } catch (e) {
    throw ApiException('连不上：$e');
  } finally {
    client.close(force: true);
  }
}

Map<String, dynamic> _decode(String text) {
  try {
    final v = jsonDecode(text);
    if (v is Map<String, dynamic>) return v;
    if (v is Map) return v.map((k, val) => MapEntry('$k', val));
    return {'status': 'ok', 'data': v};
  } catch (_) {
    throw ApiException('返回的不是 JSON');
  }
}

class ApiException implements Exception {
  ApiException(this.message);
  final String message;
  @override
  String toString() => message;
}

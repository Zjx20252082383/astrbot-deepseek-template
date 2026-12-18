import 'dart:convert';
import 'dart:io';

abstract interface class AnalysisClient {
  String get recipient;
  Future<Map<String, dynamic>> send(String body);
}

/// No default destination or credentials. Provision only after checking the
/// service identity, owner authorization, provider policy and isolation.
class ProtectedClient implements AnalysisClient {
  ProtectedClient(this.endpoint, this.recipient, this._credential) {
    if (endpoint.scheme != 'https' ||
        endpoint.host.isEmpty ||
        endpoint.userInfo.isNotEmpty ||
        endpoint.hasQuery ||
        endpoint.hasFragment ||
        endpoint.path != '/api/zhizhang/analysis' ||
        recipient.isEmpty) {
      throw ArgumentError('未验证的服务地址');
    }
  }
  final Uri endpoint;
  @override
  final String recipient;
  final Future<String> Function() _credential;
  @override
  Future<Map<String, dynamic>> send(String body) =>
      sendWhileCurrent(body, () => true);
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active,
  ) async {
    final token = await _credential();
    if (!active() || token.length < 32) throw StateError('未验证身份');
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    try {
      final req = await client.postUrl(endpoint);
      final bytes = utf8.encode(body);
      req
        ..followRedirects = false
        ..contentLength = bytes.length;
      req.headers
        ..contentType = ContentType.json
        ..set(HttpHeaders.authorizationHeader, 'Bearer $token');
      if (!active()) {
        req.abort();
        throw StateError('已撤销');
      }
      req.add(bytes);
      final res = await req.close().timeout(const Duration(seconds: 20));
      if (res.statusCode != 200) throw StateError('服务不可用');
      final output = <int>[];
      await for (final chunk in res.timeout(const Duration(seconds: 10))) {
        if (output.length + chunk.length > 32768) throw const FormatException();
        output.addAll(chunk);
      }
      return jsonDecode(utf8.decode(output)) as Map<String, dynamic>;
    } finally {
      client.close(force: true);
    }
  }
}

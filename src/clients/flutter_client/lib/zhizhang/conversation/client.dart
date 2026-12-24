import 'dart:convert';
import 'dart:io';

enum AnalysisFailure implements Exception {
  upstream('上游服务异常'),
  modelFormat('模型回复格式异常'),
  structure('服务端回复结构异常'),
  validation('服务端回复未通过校验');

  const AnalysisFailure(this.label);
  final String label;
}

abstract interface class AnalysisClient {
  String get recipient;
  Future<Map<String, dynamic>> send(String body);
}

/// No default destination or credentials. Provision only after checking the
/// service identity, owner authorization, provider policy and isolation.
class ProtectedClient implements AnalysisClient {
  ProtectedClient({
    required this.endpoint,
    required this.provider,
    required this.model,
    required this.retention,
    required this._credential,
    List<int>? trustedCertificate,
  }) {
    if (trustedCertificate != null) {
      _trust = SecurityContext(withTrustedRoots: false)
        ..setTrustedCertificatesBytes(trustedCertificate);
    }
    bool secure(Uri u) =>
        u.scheme == 'https' &&
        u.host.isNotEmpty &&
        u.userInfo.isEmpty &&
        !u.hasQuery &&
        !u.hasFragment;
    if (!secure(endpoint) ||
        !secure(provider) ||
        endpoint.path != '/api/zhizhang/analysis' ||
        [model, retention].any(
          (s) =>
              s.trim().isEmpty ||
              s.trim() != s ||
              RegExp(r'[\x00-\x1f\x7f]').hasMatch(s),
        )) {
      throw ArgumentError('未验证的服务地址');
    }
  }
  final Uri endpoint, provider;
  SecurityContext? _trust;
  final String model, retention;
  @override
  String get recipient =>
      '${endpoint.origin}\n模型服务 · $provider\n模型 · $model\n数据保留 · $retention';
  final Future<String> Function() _credential;
  @override
  Future<Map<String, dynamic>> send(String body) =>
      sendWhileCurrent(body, () => true);
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active,
  ) async {
    final token = await _credential();
    if (!active() || !RegExp(r'^[!-~]{32,}$').hasMatch(token)) {
      throw StateError('未验证身份');
    }
    final client = HttpClient(context: _trust)
      ..connectionTimeout = const Duration(seconds: 5);
    if (endpoint.host == '127.0.0.1') client.findProxy = (_) => 'DIRECT';
    try {
      final req = await client.postUrl(endpoint);
      final bytes = utf8.encode(body);
      req
        ..followRedirects = false
        ..contentLength = bytes.length;
      req.headers
        ..contentType = ContentType.json
        ..set(
          'X-Zhizhang-Policy',
          base64Encode(utf8.encode('$provider\n$model\n$retention')),
        )
        ..set(HttpHeaders.authorizationHeader, 'Bearer $token');
      if (!active()) {
        req.abort();
        throw StateError('已撤销');
      }
      req.add(bytes);
      final res = await req.close().timeout(const Duration(seconds: 20));
      if ((res.statusCode != 200 && res.statusCode != 502) ||
          res.headers.contentType?.mimeType != 'application/json' ||
          res.headers.value(HttpHeaders.cacheControlHeader) != 'no-store') {
        throw StateError('服务不可用');
      }
      final output = <int>[];
      await for (final chunk in res.timeout(const Duration(seconds: 10))) {
        if (output.length + chunk.length > 32768) throw const FormatException();
        output.addAll(chunk);
      }
      final response = jsonDecode(utf8.decode(output)) as Map<String, dynamic>;
      if (res.statusCode == 502) {
        final requestId = jsonDecode(body)['request_id'];
        if (requestId != null && response['request_id'] == requestId) {
          switch (response['error']) {
            case 'upstream':
              throw AnalysisFailure.upstream;
            case 'model_format':
              throw AnalysisFailure.modelFormat;
            case 'dialogue_structure':
              throw AnalysisFailure.structure;
            case 'consult_validation':
              throw AnalysisFailure.validation;
          }
        }
        throw StateError('服务不可用');
      }
      return response;
    } finally {
      client.close(force: true);
    }
  }
}

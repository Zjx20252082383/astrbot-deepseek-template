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

abstract interface class StreamingAnalysisClient implements AnalysisClient {
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active, {
    void Function(String)? onDelta,
  });
}

/// No default destination or credentials. Provision only after checking the
/// service identity, owner authorization, provider policy and isolation.
class ProtectedClient implements StreamingAnalysisClient {
  ProtectedClient({
    required this.endpoint,
    required this.provider,
    required this.model,
    required this.retention,
    required Future<String> Function() credential,
    List<int>? trustedCertificate,
    this.phoneAddress,
    this.name = "小满",
  }) : _credential = credential {
    if (phoneAddress != null &&
        (trustedCertificate == null || endpoint.host != '127.0.0.1')) {
      throw ArgumentError('手机连接需要本机服务证书');
    }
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
  // Authenticate the same pinned TLS service as USB. Only the TCP route
  // changes with Wi-Fi. The private certificate is never accepted by exception.
  final InternetAddress? phoneAddress;
  static HttpClient _transport(
    SecurityContext? trust,
    InternetAddress? address,
  ) {
    final client = HttpClient(context: trust)
      ..connectionTimeout = const Duration(seconds: 5);
    if (address != null) {
      client.findProxy = (_) => 'DIRECT';
      client.connectionFactory = (uri, proxy, port) async {
        final task = await Socket.startConnect(address, uri.port);
        final tls = task.socket.then(
          (socket) =>
              SecureSocket.secure(socket, host: uri.host, context: trust),
        );
        return ConnectionTask.fromSocket(tls, task.cancel);
      };
    }
    return client;
  }

  static Future<String> pair(
    InternetAddress address,
    int port,
    String code,
    List<int> certificate,
  ) async {
    final trust = SecurityContext(withTrustedRoots: false)
      ..setTrustedCertificatesBytes(certificate);
    final client = _transport(trust, address);
    try {
      final req = await client.postUrl(
        Uri.https('127.0.0.1:$port', '/api/zhizhang/pair'),
      );
      req
        ..followRedirects = false
        ..contentLength = 8
        ..add(ascii.encode(code));
      final response = await req.close().timeout(const Duration(seconds: 8));
      if (response.statusCode != 200 || response.contentLength != 43) {
        throw const FormatException('配对码无效或已过期');
      }
      final token = await ascii.decoder
          .bind(response)
          .join()
          .timeout(const Duration(seconds: 5));
      if (!RegExp(r'^[A-Za-z0-9_-]{43}$').hasMatch(token)) {
        throw const FormatException();
      }
      return token;
    } finally {
      client.close(force: true);
    }
  }

  static Future<Map<String, dynamic>> device(
    InternetAddress address,
    List<int> certificate,
    String token, {
    bool revoke = false,
  }) async {
    final trust = SecurityContext(withTrustedRoots: false)
      ..setTrustedCertificatesBytes(certificate);
    final client = _transport(trust, address);
    try {
      final action = revoke ? 'revoke' : 'status';
      final req = await client.postUrl(
        Uri.https('127.0.0.1:6192', '/api/zhizhang/$action'),
      );
      req
        ..followRedirects = false
        ..contentLength = 0;
      req.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
      final response = await req.close().timeout(const Duration(seconds: 8));
      if (response.statusCode == 403) throw const FormatException('设备授权已失效');
      if (response.statusCode != 200 ||
          response.headers.value(HttpHeaders.cacheControlHeader) !=
              'no-store') {
        throw StateError('知帐服务暂不可用');
      }
      final bytes = <int>[];
      await for (final chunk in response.timeout(const Duration(seconds: 5))) {
        if (bytes.length + chunk.length > 4096) throw StateError('设备信息异常');
        bytes.addAll(chunk);
      }
      return jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>;
    } finally {
      client.close(force: true);
    }
  }

  final Uri endpoint, provider;
  SecurityContext? _trust;
  final String model, retention, name;
  @override
  String get recipient =>
      '${endpoint.replace(host: phoneAddress?.address).origin}\n模型服务 · $provider\n模型 · $model\n数据保留 · $retention';
  final Future<String> Function() _credential;
  @override
  Future<Map<String, dynamic>> send(String body) =>
      sendWhileCurrent(body, () => true);
  @override
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active, {
    void Function(String)? onDelta,
  }) async {
    final token = await _credential();
    if (!active() || !RegExp(r'^[!-~]{32,}$').hasMatch(token)) {
      throw StateError('未验证身份');
    }
    final client = _transport(_trust, phoneAddress);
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
      final request = jsonDecode(body) as Map;
      final streaming =
          request.containsKey('context') && request['format'] == 'dialogue';
      if (streaming) {
        req.headers.set(HttpHeaders.acceptHeader, 'application/x-ndjson');
      }
      req.add(bytes);
      final res = await req.close().timeout(const Duration(seconds: 120));
      if (streaming &&
          res.statusCode == 200 &&
          res.headers.contentType?.mimeType == 'application/x-ndjson' &&
          res.headers.value(HttpHeaders.cacheControlHeader) == 'no-store') {
        final reply = StringBuffer();
        var bytesRead = 0;
        final chunks = res.timeout(const Duration(seconds: 120)).map<List<int>>(
          (chunk) {
            bytesRead += chunk.length;
            if (bytesRead > 4194304 || !active()) throw const FormatException();
            return chunk;
          },
        );
        final lines = chunks
            .transform(utf8.decoder)
            .transform(const LineSplitter());
        await for (final line in lines) {
          final frame = jsonDecode(line) as Map<String, dynamic>;
          if (!active() ||
              frame['request_id'] != request['request_id'] ||
              frame['version'] != request['version']) {
            throw const FormatException();
          }
          if (frame['done'] == true) {
            return {
              'request_id': frame['request_id'],
              'version': frame['version'],
              'reply': reply.toString(),
            };
          }
          final delta = frame['delta'] as String;
          reply.write(delta);
          if (reply.length > 262144) throw const FormatException();
          onDelta?.call(delta);
        }
        throw AnalysisFailure.upstream;
      }
      if ((res.statusCode != 200 && res.statusCode != 502) ||
          res.headers.contentType?.mimeType != 'application/json' ||
          res.headers.value(HttpHeaders.cacheControlHeader) != 'no-store') {
        throw StateError('服务不可用');
      }
      final output = <int>[];
      await for (final chunk in res.timeout(const Duration(seconds: 10))) {
        if (output.length + chunk.length > 262144) {
          throw const FormatException();
        }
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

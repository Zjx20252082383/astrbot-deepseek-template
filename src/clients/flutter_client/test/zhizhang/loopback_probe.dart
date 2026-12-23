// Invoked only by test_zhizhang_tls.py with an ephemeral loopback listener.
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:shihai_client/zhizhang/conversation/client.dart';

Future<void> main(List<String> args) async {
  final port = int.parse(args[1]), providerPort = int.parse(args[2]);
  final token = Platform.environment['ZHIZHANG_OWNER_TOKEN']!;
  ProtectedClient client(String secret, String policy, {bool pinned = true}) =>
      ProtectedClient(
        trustedCertificate: pinned ? File(args.first).readAsBytesSync() : null,
        endpoint: Uri.parse('https://127.0.0.1:$port/api/zhizhang/analysis'),
        provider: Uri.parse('https://127.0.0.1:$providerPort/v1'),
        model: 'synthetic',
        retention: policy,
        credential: () async => secret,
      );
  final target = client(token, '仅本机测试');
  final random = Random.secure();
  String body(String type, {bool rows = false}) {
    final summary = type != 'follow_up';
    return jsonEncode({
      'request_id': base64Url.encode(
        List.generate(16, (_) => random.nextInt(256)),
      ),
      'type': type,
      'month': '2026-12',
      'version': 2,
      'platform': 'combined',
      'basis': 'daily',
      'voice': 'friendly',
      'topic': summary ? 'all' : '外卖',
      'intent': summary ? 'summary' : 'amount',
      'metrics': [
        {'id': 'M0', 'code': 'current', 'amount': 2400, 'count': 1},
        if (summary) {'id': 'M1', 'code': 'food', 'amount': 2400, 'count': 1},
      ],
      if (rows)
        'rows': [
          {'category': 'food', 'period': 2, 'band': 2},
        ],
    });
  }

  try {
    await client(token, '仅本机测试', pinned: false).send(body('brief'));
    throw StateError('Untrusted certificate accepted');
  } on HandshakeException {
    // Only the provisioned client trusts the temporary certificate.
  }
  for (final sender in [client('x' * 40, '仅本机测试'), client(token, 'changed')]) {
    try {
      await sender.send(body('brief'));
    } on StateError {
      continue;
    }
    throw StateError('Unexpected authorization');
  }
  try {
    await target.send(
      jsonEncode({
        ...jsonDecode(body('brief')) as Map,
        'raw': 'private-marker',
      }),
    );
    throw const FormatException('Raw fields accepted');
  } on StateError {
    // The handler must reject this before it reaches the provider.
  }
  for (final (request, insight) in [
    (body('brief'), 'share'),
    (body('deep'), 'share'),
    (body('follow_up', rows: true), 'band'),
    (body('follow_up'), 'pace'),
  ]) {
    final reply = await target.send(request);
    if (reply['request_id'] != jsonDecode(request)['request_id'] ||
        reply['version'] != 2 ||
        reply['style'] != 'gentle' ||
        reply['insight'] != insight) {
      throw StateError('Invalid analysis response');
    }
  }
  final consult = jsonDecode(body('brief')) as Map<String, dynamic>;
  consult.remove('intent');
  consult.addAll({
    'type': 'consult',
    'format': 'grounded',
    'question': '为什么感觉花不多？',
    'constraints': {
      'keep': ['奶茶'],
      'pendingPrice': true,
    },
    'metrics': [
      {'code': 'food', 'amount': 2400, 'count': 1},
    ],
  });
  final review = await target.send(jsonEncode(consult));
  if (review['request_id'] != consult['request_id'] ||
      review['style'] != 'gentle' ||
      review['comment'] != '每餐看着不贵，合起来再看。[food.sum]。') {
    throw StateError('Invalid consultation response');
  }
}

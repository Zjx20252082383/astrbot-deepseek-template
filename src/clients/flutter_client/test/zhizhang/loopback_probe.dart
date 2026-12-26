// Invoked only by test_zhizhang_tls.py with an ephemeral loopback listener.
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:shihai_client/zhizhang/conversation/client.dart';

Future<void> main(List<String> args) async {
  final port = int.parse(args[1]), providerPort = int.parse(args[2]);
  final cert = File(args.first).readAsBytesSync();
  Future<String> pair(String code) =>
      ProtectedClient.pair(InternetAddress.loopbackIPv4, port, code, cert);
  try {
    await pair('12345678');
    throw StateError('wrong PIN accepted');
  } on FormatException {
    /* denied */
  }
  final token = await pair('07369421');
  if (token != Platform.environment['ZHIZHANG_OWNER_TOKEN']) {
    throw StateError('wrong session');
  }
  try {
    await pair('07369421');
    throw StateError('pairing code replayed');
  } on FormatException {
    /* consumed */
  }
  ProtectedClient client(String secret, String policy, {bool pinned = true}) =>
      ProtectedClient(
        phoneAddress: pinned ? InternetAddress.loopbackIPv4 : null,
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
  for (final item in {
    '还有什么办法': AnalysisFailure.modelFormat,
    '怎样调整': AnalysisFailure.validation,
    '还能怎么省钱': AnalysisFailure.upstream,
  }.entries) {
    try {
      await target.send(
        jsonEncode({
          ...consult,
          'request_id': jsonDecode(body('brief'))['request_id'],
          'format': 'guided',
          'question': item.key,
          'constraints': {
            'keep': ['外卖'],
            'rejected': ['price', 'track'],
          },
        }),
      );
      throw StateError('Expected a redacted error');
    } on AnalysisFailure catch (error) {
      if (error != item.value) throw StateError('Unexpected diagnostic');
    }
  }

  final dialogue = {
    ...consult,
    'request_id': jsonDecode(body('brief'))['request_id'],
    'format': 'dialogue',
    'question': '那还有别的办法吗？',
    'metrics': [
      {'code': 'food', 'amount': 72000, 'count': 35},
      {'code': 'dinner', 'amount': 6000, 'count': 1},
      {'code': 'shopping', 'amount': 42000, 'count': 1},
      {'code': 'living', 'amount': 30000, 'count': 1},
    ],
    'constraints': {
      'protected': {'shopping': 'all', 'living': 'all'},
      'keep': ['外卖', '奶茶'],
      'rejected': ['price', 'track', 'meal'],
      'exceptions': {'meal': '周末'},
    },
  };
  final free = await target.send(jsonEncode(dialogue));
  if (free['request_id'] != dialogue['request_id'] ||
      free['version'] != dialogue['version'] ||
      free['parts'][0]['text'] != '[remaining]。' ||
      free['parts'][1]['text'] != '不用再比价。' ||
      free['parts'][1]['depends'].single != 0 ||
      free.containsKey('history')) {
    throw StateError('Unexpected dialogue payload');
  }
  try {
    await target.send(
      jsonEncode({
        ...dialogue,
        'request_id': jsonDecode(body('brief'))['request_id'],
        'question': '结构异常',
      }),
    );
    throw StateError('Invalid reply accepted');
  } on AnalysisFailure catch (error) {
    if (error != AnalysisFailure.structure) {
      throw StateError('Wrong failure stage');
    }
  }
  final contextual = {
    ...dialogue,
    'request_id': jsonDecode(body('brief'))['request_id'],
    'context': [
      {'question': '我想省钱。', 'reply': '哪一项值得留意？'},
    ],
    'question': '可以，从 AA 聚餐聊起吧。',
  };
  final response = await target.send(jsonEncode(contextual));
  if (response['request_id'] != contextual['request_id'] ||
      response['reply'] != '购物和生活合计720元。\n这两块下月都还会发生吗？') {
    throw StateError('Free dialogue did not round-trip');
  }
}

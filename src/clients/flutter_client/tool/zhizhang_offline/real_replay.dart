// Opt-in only. Run from the Flutter project with the local demo service
// active and ZHIZHANG_LIVE_TEST_DIR pointing to its data/zhizhang directory.
// flutter test --no-pub tool/zhizhang_offline/real_replay.dart
// Uses real paid requests with synthetic data. Read displayed answers in the
// output file as well as checking the transport assertions; review the facts and calculations separately.
import 'dart:convert';
import 'dart:io';

import 'package:cryptography/cryptography.dart';
import 'package:flutter/foundation.dart' show debugPrint;
import 'package:flutter_test/flutter_test.dart';
import 'package:shihai_client/main_zhizhang_demo.dart' show seedNovember;
import 'package:shihai_client/zhizhang/conversation/client.dart';
import 'package:shihai_client/zhizhang/conversation/controller.dart';
import 'package:shihai_client/zhizhang/import/repository.dart';
import 'package:shihai_client/zhizhang/privacy/consent.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

const first = '你觉得我这个月哪些钱花得比较不合理？';
const busy = '主要是图方便，我平时比较忙，不太想去食堂，而且我也不想戒奶茶，你还有什么别的省钱建议吗？';
const books = '那420元是我买学习资料花的钱，是必须要花的，不能省';
const bill = '那300元是交的水电费，也是必须要花的钱。按照我前面说的这些情况，你觉得我还有哪些地方可以省钱？';
const five = '如果我最多只能换5次外卖，还有什么办法能省够100元吗？';
const mainQ = '大肥鱼，帮我分析一下这个月的钱都花在哪了？有没有哪些地方花得不太合理？如果我下个月想省300元，你有什么具体建议？';
const scenarios = {
  'phone': [mainQ],
  'prior': ['只看数字', '下月日常开销想少 100 元，奶茶不动。', '只把外卖换成食堂，最多换 10 次。', five, first],
  'target': ['下个月想省一百元，奶茶不动。', '只把外卖换成食堂，最多换十次', '@reopen', five],
  'ask': [
    '我下个月想省100块钱，但是奶茶我不想戒，最多可以把10次外卖换成食堂，你觉得我该怎么做？',
    five,
    '购物的钱我也不想减少，还有别的办法吗？',
    '可以',
  ],
  'eight': [
    first,
    busy,
    '我没时间比价，还有别的办法吗？',
    '我平时已经很忙了，不想额外记账，也不想比价，有没有更省事的办法？',
    '外卖这方面我暂时不想调整了，你看看我其他方面的消费，有没有什么可以节省的地方？',
    books,
    '那你觉得我还有哪些开支可以调整？',
    '购物不能动，外卖也不能动，还有其他省钱办法吗？',
  ],
  'six': [
    first,
    busy,
    '我平时比较忙，不想每次点外卖都花时间比价，感觉太麻烦了，还有其他的省钱办法吗？',
    books,
    '外卖我暂时也不想调整，而且我不想额外花时间记账，你还有其他的省钱建议吗？',
    bill,
    '那还有别的办法吗？',
    '@reopen',
    '那按照我前面说的这些情况，你觉得还有什么值得省的地方吗?',
  ],
  'free': [
    first,
    '为什么感觉没花多少钱，月底却花了很多？',
    '我的外卖是不是点得太多了？',
    '我不想降低生活质量，有什么省钱办法？',
    '我觉得你这个建议不现实，还有别的办法吗？',
  ],
  'solo': [five],
  'quality': ['我想下个月省300元，又不想降低生活质量，怎么办？', '那就五次吧', '不愿意', '那换六次吧'],
  'number': ['下月日常开销想少 100 元，奶茶不动。', '只把外卖换成食堂，最多换 10 次。', five, first],
};

class Wire implements StreamingAnalysisClient {
  final ProtectedClient target;
  Wire(this.target);
  @override
  String get recipient => target.recipient;
  Map? reply;
  String? approved;
  int calls = 0;
  @override
  Future<Map<String, dynamic>> send(String body) =>
      sendWhileCurrent(body, () => true);

  @override
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active, {
    void Function(String)? onDelta,
  }) async {
    if (approved != body || ++calls != 1) throw StateError('preview mismatch');
    final data = await target.sendWhileCurrent(body, active, onDelta: onDelta);
    reply = {...data}..remove('request_id');
    return data;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  sqfliteFfiInit();
  test('live synthetic ledger', () async {
    HttpOverrides.global = null;
    final rt = Platform.environment['ZHIZHANG_LIVE_TEST_DIR'];
    if (rt == null || rt.isEmpty) {
      fail(
        'Set ZHIZHANG_LIVE_TEST_DIR to a running synthetic demo session. This test uses the paid API.',
      );
    }
    final file = File(
      'build/zhizhang/replay-${DateTime.now().millisecondsSinceEpoch}.jsonl',
    );
    file.parent.createSync(recursive: true);
    final failures = <String>[];
    final service = ProtectedClient(
      endpoint: Uri.https('127.0.0.1:6192', '/api/zhizhang/analysis'),
      provider: Uri.https('api.deepseek.com'),
      model: 'deepseek-v4-pro',
      retention: '服务商保留期未核实，仅限合成账单',
      trustedCertificate: File('$rt/cert.pem').readAsBytesSync(),
      phoneAddress: InternetAddress.loopbackIPv4,
      credential: () async =>
          jsonDecode(File('$rt/session.json').readAsStringSync())['token']
              as String,
    );
    Future<void> runSet(String name) async {
      final wire = Wire(service);
      final dir = await Directory.systemTemp.createTemp('ledger-live-');
      final key = await AesGcm.with256bits().newSecretKey();
      late BillRepository book;
      late Conversation chat;
      Future<void> open() async {
        book = await BillRepository.open(
          path: '${dir.path}/demo.db',
          key: key,
          factory: databaseFactoryFfiNoIsolate,
        );
        await seedNovember(book);
        chat = Conversation(book, wire, syntheticDemo: true);
      }

      await open();
      try {
        await chat.configure(Consent(enabled: true, recipient: wire.recipient));
        int n = 0;
        for (final q in scenarios[name]!) {
          if (q == '@reopen') {
            await book.close();
            await open();
            continue;
          }
          final a = chat.analyze(DateTime.utc(2026, 11), null, true);
          expect(a.current.amount, 144000);
          expect(a.current.count, 37);
          expect(chat.allowed, true);
          wire.approved = null;
          wire.reply = null;
          wire.calls = 0;
          final timer = Stopwatch()..start();
          int? firstMs;
          String? streamed;
          await chat.run(
            a,
            question: q,
            manual: true,
            onProgress: () {
              streamed = chat.partialReply;
              if (streamed!.trim().isNotEmpty) {
                firstMs ??= timer.elapsedMilliseconds;
              }
            },
            choose: (who, body) async {
              final m = jsonDecode(body);
              expect(who, wire.recipient);
              expect(m.containsKey('rows'), false);
              expect(m['question'], q);
              wire.approved = body;
              return SendChoice.once;
            },
          );
          final rec = chat.records(a).last;
          final req = wire.approved == null ? null : jsonDecode(wire.approved!);
          final row = {
            'id': '$name-${++n}',
            'question': q,
            'source': rec['source'],
            'message': rec['message'],
            'reason': rec['diagnostic']?['reason'],
            'calls': wire.calls,
            'ms': timer.elapsedMilliseconds,
            'firstMs': firstMs,
            'constraints': req?['constraints'],
            'raw': wire.reply,
            'refs': (rec['refs'] as List).length,
          };
          file.writeAsStringSync(
            '${jsonEncode(row)}\n',
            mode: FileMode.append,
            flush: true,
          );
          debugPrint(
            '${row["id"]} ${row["source"]} ${row["reason"]} ${row["ms"]}',
          );
          final id = row['id'];
          if (q == '只看数字') {
            if (wire.calls != 0 || wire.approved != null) {
              failures.add('$id unexpected upload');
            }
          } else if (wire.calls != 1 ||
              wire.reply == null ||
              streamed != rec['message'] ||
              row['reason'] != 'ok' ||
              wire.reply!['reply'] != rec['message']) {
            failures.add(
              '$id missing or altered model answer (${row["reason"]})',
            );
          }
          if (wire.reply == null &&
              wire.calls > 0 &&
              n == 1 &&
              row['reason'] == 'connection') {
            fail('connection');
          }
        }
      } finally {
        await book.close();
        await dir.delete(recursive: true);
      }
    }

    final names = Platform.environment['ZHIZHANG_SAMPLE'] == '1'
        ? ['phone', 'solo']
        : scenarios.keys.toList();
    for (int i = 0; i < names.length; i += 2) {
      await Future.wait(names.skip(i).take(2).map(runSet));
    }
    debugPrint('Replay file: ${file.path}');
    expect(failures, isEmpty);
  }, timeout: const Timeout(Duration(minutes: 20)));
}

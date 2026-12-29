import 'dart:async';
import 'dart:convert';
import 'dart:io' as io;

import 'package:cryptography/cryptography.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shihai_client/main_zhizhang_demo.dart' show seedNovember;
import 'package:shihai_client/zhizhang/analysis/engine.dart';
import 'package:shihai_client/zhizhang/conversation/client.dart';
import 'package:shihai_client/zhizhang/conversation/controller.dart';
import 'package:shihai_client/zhizhang/import/bill.dart';
import 'package:shihai_client/zhizhang/import/november.dart';
import 'package:shihai_client/zhizhang/import/repository.dart';
import 'package:shihai_client/zhizhang/ledger.dart';
import 'package:shihai_client/zhizhang/privacy/consent.dart';
import 'package:shihai_client/zhizhang/ui/zhizhang_page.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

import 'import_test.dart' show file, paid, expense, ali;
import 'monthly_test.dart' show sample, nov, dec, wx;

class Simulated implements AnalysisClient {
  @override
  String recipient = '模拟服务（本机）';
  final sent = <Map>[];
  Completer<void>? block;
  bool timeout = false, invalid = false, unavailable = false;
  Map<String, dynamic>? replacement;
  @override
  Future<Map<String, dynamic>> send(String body) async {
    final m = jsonDecode(body);
    sent.add(m);
    if (block != null) await block!.future;
    if (timeout) throw TimeoutException('private-marker');
    if (unavailable) throw StateError('private-marker');
    return {
      'request_id': m['request_id'],
      'version': m['version'],
      if (m['type'] == 'consult') ...{
        'reply': '别急着砍掉喜欢的东西。',
        ...?replacement,
      } else if (m['type'] == 'query_intent')
        'intent': 'amount'
      else ...{
        'refs': [
          invalid ? 'M99' : 'M0',
          if (['summary', 'change'].contains(m['intent'])) 'M1',
        ],
        'style': m['voice'] == 'friendly' ? 'gentle' : 'plain',
        'insight': m.containsKey('rows')
            ? 'period'
            : switch (m['intent']) {
                'summary' => 'share',
                'change' => 'drivers',
                _ => 'pace',
              },
        ...?replacement,
      },
    };
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  sqfliteFfiInit();
  test('T09 双月消费结构与变化、金额回查和可替代单价', () {
    final book = sample()..link('12-退款-1', '11-耳机-1', 10000);
    final a = Analysis(book.compare(dec, goalCents: 0), platform: null);
    expect(a.current.amount, 133800);
    expect(a.previous.amount, 164000);
    expect(a.summary, contains('48.43%'));
    expect(a.forKind(Dimension.opportunity).single.text, contains('相差 12.00元'));
    final delivery = a
        .forKind(Dimension.change)
        .singleWhere((f) => f.title.endsWith('外卖'));
    expect(delivery.text, contains('减少 144.00元'));
    expect(delivery.sources.map((e) => e.ids.length), [20, 14]);
    expect(delivery.text, contains('均价影响 0.00元'));
    expect(a.forKind(Dimension.small).single.text, contains('192.00元'));
    expect(a.forKind(Dimension.balance).single.text, contains('662.00元'));
    expect(
      a.forKind(Dimension.fixed).any((f) => f.title.endsWith('生活缴费')),
      isTrue,
    );
    expect(a.forKind(Dimension.habits), hasLength(2));
    expect(a.highlights.length, lessThanOrEqualTo(4));
    final daily = Analysis(
      book.compare(dec, goalCents: 0),
      platform: null,
      daily: true,
    );
    expect(daily.previous.amount - daily.current.amount, 10200);
  });
  test('T09 缺平台、未核对、半月、首月不发布确定环比', () {
    for (final book in [
      sample(secondPlatform: false),
      sample(halfMonth: true),
      sample(),
    ]) {
      final a = Analysis(book.compare(dec, goalCents: 0), platform: null);
      expect(a.warning, isNotEmpty);
      expect(a.forKind(Dimension.change), isEmpty);
      expect(a.forKind(Dimension.habits), isEmpty);
    }
  });
  test('T09 连续三个月、时段、周末、同额短时付款及全退', () {
    final book = Ledger();
    for (int m = 10; m <= 12; m++) {
      final month = DateTime.utc(2026, m);
      Entry row(String id, int day, int hour, int n, Decision d) => Entry(
        id: '$m-$id',
        at: DateTime.utc(2026, m, day, hour),
        platform: wx,
        cents: n,
        direction: d.purpose == Purpose.refund
            ? Direction.incoming
            : Direction.outgoing,
        decision: d,
      );
      book.addMonth(
        month,
        wx,
        [
          row(
            'fixed',
            1,
            5,
            30000,
            const Decision(Purpose.expense, category: Category.living),
          ),
          for (int i = 0; i < 5; i++) row('meal$i', 5, 22, 1000, expense),
          row('big', 6, 12, m == 12 ? 5000 : 1000, expense),
          row('x', 8, 12, 2000, expense),
          row('refund', 8, 13, 2000, const Decision(Purpose.refund)),
        ],
        firstDay: 1,
        lastDay: DateTime.utc(2026, m + 1, 0).day,
      );
      book.link('$m-refund', '$m-x', 2000);
    }
    final a = Analysis(
      book.compare(dec, platform: wx, goalCents: 0),
      platform: wx,
      older: book.compare(nov, platform: wx, goalCents: 0),
    );
    expect(a.current.count, 7);
    expect(a.forKind(Dimension.unusual), hasLength(2));
    expect(a.forKind(Dimension.fixed).single.sources, hasLength(3));
    expect(
      a
          .forKind(Dimension.time)
          .any(
            (f) => f.title.contains('深夜') && f.sources.first.ids.length == 5,
          ),
      isTrue,
    );
    expect(a.forKind(Dimension.habits).last.text, contains('100.00元'));
    expect(a.forKind(Dimension.balance).single.text, contains('无法计算'));
  });
  test('T19 六类记忆与身份隔离，明细始终禁止', () {
    final policy = MemoryPolicy();
    expect(policy.selected.length, 4);
    for (final k in MemoryKind.values) {
      expect(
        policy.allows(
          k,
          owner: true,
          private: true,
          authorized: true,
          verified: false,
        ),
        isFalse,
      );
      expect(
        policy.allows(
          k,
          owner: false,
          private: true,
          authorized: true,
          verified: true,
        ),
        isFalse,
      );
      expect(
        policy.allows(
          k,
          owner: true,
          private: false,
          authorized: true,
          verified: true,
        ),
        isFalse,
      );
      expect(
        policy.allows(
          k,
          owner: true,
          private: true,
          authorized: true,
          verified: true,
        ),
        k.index < 4,
      );
    }
    policy.selected.add(MemoryKind.transaction);
    expect(
      policy.allows(
        MemoryKind.transaction,
        owner: true,
        private: true,
        authorized: true,
        verified: true,
      ),
      isFalse,
    );
    expect(
      () => ProtectedClient(
        endpoint: Uri.parse('http://localhost/api/zhizhang/analysis'),
        provider: Uri.parse('https://example.invalid/v1'),
        model: 'test',
        retention: '仅测试',
        credential: () async => '',
      ),
      throwsArgumentError,
    );
  });

  group('专属会话', () {
    late BillRepository book;
    late io.Directory dir;
    late SecretKey key;
    late Conversation chat;
    late Simulated service;
    late Analysis a;
    Future<BillRepository> open() => BillRepository.open(
      path: '${dir.path}/book.db',
      key: key,
      factory: databaseFactoryFfiNoIsolate,
    );
    Future<bool> approve(String _, String _) async => true;
    Future<void> enable() =>
        chat.configure(Consent(enabled: true, recipient: service.recipient));
    setUp(() async {
      dir = await io.Directory.systemTemp.createTemp('zhizhang-analysis-');
      key = await AesGcm.with256bits().newSecretKey();
      book = await open();
      await book.confirm(book.preview(file(paid)));
      await book.review({book.rows.keys.first: expense});
      service = Simulated();
      chat = Conversation(book, service);
      a = chat.analyze(nov, wx, false);
    });
    tearDown(() async {
      await book.close();
      await dir.delete(recursive: true);
    });

    Future<void> demo() async {
      await book.close();
      book = await BillRepository.open(
        path: '${dir.path}/demo.db',
        key: key,
        factory: databaseFactoryFfiNoIsolate,
      );
      await seedNovember(book);
      chat = Conversation(book, service);
      a = chat.analyze(nov, null, true);
    }

    test('缺少餐价时可用一句价格回答，按本地日常消费试算', () async {
      await chat.run(a, question: '下个月想省10元');
      expect(chat.records(a).last['message'], contains('一餐花多少钱'));
      await chat.run(a, question: '12元');
      expect(chat.records(a).last['message'], contains('12.01元'));
      expect(chat.records(a).last['message'], contains('你给出的食堂餐价'));
    });

    test('通勤账本给出交通预算，能从总消费追问，不重复套换餐', () async {
      await book.review({
        book.rows.keys.single: const Decision(
          Purpose.expense,
          category: Category.transport,
        ),
      });
      final report = chat.analyze(nov, null, false);
      await chat.run(report, question: '通勤打车怎么省点钱？');
      final answer = chat.records(report).last['message'] as String;
      expect(answer, contains('交通出行'));
      expect(answer, contains('24.01元'));
      expect(answer, isNot(contains('食堂')));
      await chat.run(report, question: '交通想少花8元');
      expect(chat.records(report).last['message'], contains('16.01元'));
      await chat.run(report, question: '想省50元');
      expect(chat.records(report).last['message'], contains('还差 25.99元'));
    });

    test('自由追问改变换餐上限，保留目标和奶茶并解释不足', () async {
      await demo();
      Future<String> ask(String text) async {
        await chat.run(a, question: text);
        return chat.records(a).last['message'];
      }

      await ask('下月日常开销想少 100 元，奶茶不动。');
      await ask('只把外卖换成食堂，最多换 10 次。');
      await demo();
      final reply = await ask('如果我最多只能换5次外卖，还有什么办法能省够100元吗？');
      expect(reply, contains('60.00元'));
      expect(reply, contains('还差 40.00元'));
      expect(reply, contains('奶茶'));
      expect(reply, contains('购物'));
      expect(await ask('为什么这么建议？'), contains('12.00元'));
      await chat.startNew(a);
      expect(await ask('那只能换五次呢'), isNot(contains('40.00元')));
    });
    test('开放分析需指出可复核的具体开销和原因', () async {
      await demo();
      for (final q in ['你觉得我这个月哪些钱花得比较不合理？', '哪些支出值得重新考虑？']) {
        await chat.run(a, question: q);
        final r = chat.records(a).last;
        expect(r['message'], contains('外卖'));
        expect(r['message'], contains('480.00元'));
        expect(r['message'], contains('食堂'));
        expect(r['refs'], isNotEmpty);
      }
    });
    test('个人账本首次授权后按所选范围发汇总和原文，切换月份隔离历史，撤权停止发送', () async {
      await enable();
      const q = '外卖和水电、话费总共1340.00元吗？';
      await chat.run(
        a,
        manual: true,
        question: q,
        choose: (who, body) async {
          expect(who, service.recipient);
          expect(jsonDecode(body)['question'], q);
          return SendChoice.remember;
        },
      );
      expect(chat.remembered(a), isTrue);
      expect(service.sent.single['metrics'].first, {
        'code': 'food',
        'amount': 2401,
        'count': 1,
      });
      expect(service.sent.single.containsKey('rows'), isFalse);
      await chat.run(a, manual: true, question: '还有呢？');
      expect(service.sent.last['context'].single['question'], q);
      final other = chat.analyze(dec, wx, false);
      expect(chat.remembered(other), isFalse);
      await chat.run(other, manual: true, question: '这个月呢？', preview: approve);
      expect(service.sent, hasLength(3));
      expect(service.sent.last['context'], isEmpty);
      expect(service.sent.last['incomplete'], true);
      await chat.configure(Consent(recipient: service.recipient));
      await chat.run(a, manual: true, question: q);
      expect(service.sent, hasLength(3));
    });

    const necessary = '那420元是我买学习资料花的钱，是必须要花的，不能省';
    const skipDelivery = '外卖这方面我暂时不想调整了，你看看我其他方面的消费，有没有什么可以节省的地方？';
    const followUp = '那你觉得我还有哪些开支可以调整？';

    test('旧版异常回复仅隐藏内部标记，保留原记录和有效对话', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      const marker =
          '<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="simulate_spending">内部参数</｜｜DSML｜｜invoke></｜｜DSML｜｜tool_calls>';
      const prose = '我想知道 DSML、tool_calls 和 2 < 3 是什么意思？';
      await chat.run(a, question: prose, manual: true, preview: approve);
      final saved = chat.records(a).last;
      saved['message'] = '前文$marker后文';
      expect(visibleReply(saved['message']), '前文后文');
      expect(visibleReply(marker), isEmpty);
      expect(visibleReply(prose), prose);
      expect(visibleReply('看一下<||DSML||invoke name="x">参数'), '看一下');
      await chat.run(a, question: '可以继续吗？', manual: true, preview: approve);
      final pair = service.sent.last['context'].single;
      expect(pair['question'], prose);
      expect(pair['reply'], '前文后文');
      expect(saved['message'], contains('内部参数'));
      service.replacement = {'reply': marker};
      await chat.run(a, question: '再看看', manual: true, preview: approve);
      expect(chat.records(a).last['message'], isNot(contains('DSML')));
      expect(chat.records(a).last['diagnostic']['stage'], 'error');
    });

    test('拒绝购物后可以继续咨询，简短回应交给模型结合前文理解，不自动确认报价', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      Future<Map> ask(String q, String reply) async {
        service.replacement = {'reply': reply};
        await chat.run(a, question: q, manual: true, preview: approve);
        final record = chat.records(a).last;
        expect(record['message'], reply);
        return record;
      }

      for (final accept in [true, false]) {
        await chat.startNew(a);
        await ask('我下个月想省100块钱，奶茶不动，最多可以把10次外卖换成食堂。', '按均价差估算，换9次能省108元。');
        expect(service.sent.last['context'], isEmpty);
        await ask('如果最多只能换5次外卖呢？', '这样还差40元。');
        const reply = '你觉得其余15次外卖平均每单21.33元可行吗？';
        await ask('购物的钱我也不想减少，还有别的办法吗？', reply);
        await demo();
        chat = Conversation(book, service, syntheticDemo: true);
        final n = service.sent.length;
        final next = await ask(
          accept ? '可以' : '不行',
          accept ? '两项预计能省100.05元。' : '你更愿意从哪方面调整？',
        );
        expect(service.sent.length, n + 1);
        expect(service.sent.last['context'].last['reply'], reply);
        expect(next['dialogue'], isNull);
        expect(service.sent.last['context'], hasLength(3));
        expect(service.sent.last['constraints'], isEmpty);
      }
    });

    test('离线试算保护项目不会被备选方案放宽，不串到新会话', () async {
      await demo();
      await chat.run(
        a,
        manual: true,
        question: '我想省100元，奶茶不动',
        preview: approve,
      );
      expect(service.sent, isEmpty);
      await chat.run(a, question: '最多换五次，购物不动');
      final r = chat.records(a).last;
      expect(r['message'], contains('还差 40.00元'));
      expect(r['message'], isNot(contains('可以推迟')));
      await chat.run(a, question: '换一个');
      expect(chat.records(a).last['message'], contains('没有新的'));
      await chat.startNew(a);
      await chat.run(a, question: '最多换五次');
      expect(chat.records(a).last['message'], contains('还没有试算目标'));
    });

    test('换餐不足时说明上限，拒绝购物后不再把购物当成补差额的办法', () async {
      await demo();
      Future<String> ask(String q) async {
        await chat.run(a, question: q);
        return chat.records(a).last['message'];
      }

      final r = await ask('我想下个月省300元，又不想降低生活质量，怎么办？');
      expect(r, contains('240.00元'));
      expect(r, contains('还差 60.00元'));
      expect(await ask('那就五次吧'), contains('还差 240.00元'));
      expect(await ask('不愿意'), contains('购物消费不动'));
      expect(await ask('那换六次吧'), isNot(contains('购物上限')));
      expect(await ask('那换六次吧'), contains('还差 228.00元'));
    });
    test('不含类别和预设短语的手输提问由模型选择分析，迟到的回复不得跨会话', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      const q = '月底钱包又瘪了，帮我找找突破口吧';
      service.replacement = {
        'action': 'review',
        'focus': '购物消费',
        'reply': '购物420.00元。先分清临时起意和确实要买的东西。',
      };
      await chat.run(a, question: q, manual: true, preview: approve);
      final first = chat.records(a).last;
      expect(first['source'], '小满 · AI 辅助');
      expect(first['message'], contains('420.00元'));
      expect(first['message'], contains('临时起意'));
      expect(service.sent.single['question'], q);
      service.block = Completer();
      final lateTurn = chat.run(
        a,
        question: '还有别的突破口吗？',
        manual: true,
        preview: approve,
      );
      await Future<void>.delayed(Duration.zero);
      expect(service.sent.length, 2);
      await chat.startNew(a);
      service.block!.complete();
      await lateTurn;
      expect(chat.records(a).last['type'], 'new_chat');
    });

    test('开放试算可换方案、有依据可解释，无法继续时不重复给相同方案', () async {
      await demo();
      Future<String> ask(String q) async {
        await chat.run(a, question: q);
        return chat.records(a).last['message'];
      }

      await ask('下月少花100元，奶茶不动');
      expect(await ask('最多换10次'), contains('预计少花 108.00元'));
      expect(await ask('为什么推荐这样做？'), contains('换 8 次只能省 96.00元'));
      expect(await ask('这个方案我接受不了，能不能换一个？'), contains('购物控制在 320.00元'));
      expect(await ask('换一个'), contains('没有新的'));
    });

    test('T11/T12 合成演示查账、语气、重开、试算与证据，全程不创建计划', () async {
      await demo();
      expect(a.now.ready, isTrue);
      expect(a.now.totalCents, 174000);
      expect(a.now.incomeCents, 200000);
      expect(a.current.amount, 144000);
      expect(a.now.links, hasLength(3));
      final version = book.version;
      await enable();
      Future<String> ask(String q) async {
        await chat.run(a, question: q, preview: approve);
        return chat.records(a).last['message'];
      }

      expect(await ask('11 月日常开销里，外卖花了多少？'), contains('20 笔，合计 480.00元'));
      expect(
        await ask('那食堂呢？别调侃我，直接说数字。'),
        contains('10 笔 · 120.00元 · 均价 12.00元'),
      );
      expect(service.sent.last['voice'], 'numbers');
      final trial = await ask('下月日常开销想少 100 元，奶茶不动。');
      expect(trial, contains('1340.00元'));
      expect(trial, contains('奶茶 60.00元'));
      await demo();
      expect(book.version, version);
      expect(await ask('只把外卖换成食堂，最多换 8 次。'), contains('还差 4.00元'));
      const request = '只把外卖换成食堂，最多换 10 次。';
      final estimate = await ask(request);
      expect(estimate, contains('9 次外卖'));
      expect(estimate, contains('预计少花 108.00元'));
      expect(estimate, contains('换 8 次只能省 96.00元'));
      expect(estimate, contains('1332.00元'));
      expect(estimate, contains('奶茶 60.00元'));
      expect(chat.records(a).last['refs'], hasLength(4));
      expect(service.sent, hasLength(2));
      expect(book.version, version);
      await chat.startNew(a);
      expect(await ask(request), contains('还没有试算目标'));
      expect(await ask('下月想省 0 元'), contains('大于零'));
      final protected = await ask('下月想省 100 元，外卖不动');
      expect(protected, contains('外卖不动'));
      expect(protected, contains('购物控制在 320.00元'));
      expect(await ask(request), contains('冲突'));
      await chat.startNew(a);
      expect(await ask(request), contains('还没有试算目标'));
      expect(service.sent, hasLength(2));
    });

    testWidgets('复合省钱问题先预览，取消保留输入，再发一次同时展示分析和金额', (t) async {
      const question =
          '大肥鱼，帮我分析一下这个月的钱都花在哪了？有没有哪些地方花得不太合理？如果我下个月想省300元，你有什么具体建议？';
      await t.runAsync(() async {
        await demo();
        chat = Conversation(book, service, syntheticDemo: true);
        await enable();
      });
      const channel = MethodChannel('shihai/zhizhang');
      final messenger = t.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (_) async => null);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(
            open: () async => book,
            demo: true,
            analysisClient: service,
          ),
        ),
      );
      await t.pumpAndSettle();
      await t.enterText(find.byType(TextField), question);
      await t.tap(find.byTooltip('发送问题'));
      await t.pumpAndSettle();
      expect(find.text('确认本次问题与汇总'), findsOneWidget);
      expect(find.textContaining('问题“$question”'), findsOneWidget);
      expect(service.sent, isEmpty);
      await t.tap(find.text('取消'));
      await t.pumpAndSettle();
      expect(service.sent, isEmpty);
      expect(
        t.widget<TextField>(find.byType(TextField)).controller!.text,
        question,
      );
      const fullReply = '外卖频繁但有便利价值。日常消费1440元，目标是1140元。购物中有下月不用再买的吗？';
      service.replacement = {'reply': fullReply};
      await t.tap(find.byTooltip('发送问题'));
      await t.pumpAndSettle();
      await t.tap(find.text('允许后续同范围咨询自动发送'));
      await t.pumpAndSettle();
      await t.tap(find.text('仅允许本次'));
      await t.pumpAndSettle();
      final sent = service.sent.single;
      expect(sent['question'], question);
      expect(sent['constraints'], isEmpty);
      expect(sent['format'], 'dialogue');
      expect(sent.containsKey('rows'), isFalse);
      final record = chat.records(a).last;
      expect(record['trialGoal'], isNull);
      expect(record['source'], '小满 · AI 辅助');
      expect(record['message'], contains('便利价值'));
      expect(record['message'], contains('1140元'));
      expect(record['message'], contains('购物'));
      expect(record['message'], fullReply);
      expect(sent['context'], isEmpty);
    });

    testWidgets('T18 本地记录不外发，持续授权后原样发送问答和汇总', (t) async {
      await t.runAsync(() async {
        await demo();
        chat = Conversation(book, service, syntheticDemo: true);
        await enable();
        await chat.run(a, question: skipDelivery);
        await chat.run(a, question: necessary);
      });
      const channel = MethodChannel('shihai/zhizhang');
      final messenger = t.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (_) async => null);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.binding.setSurfaceSize(const Size(390, 840));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(
            open: () async => book,
            demo: true,
            analysisClient: service,
          ),
        ),
      );
      await t.pumpAndSettle();
      final field = find.byType(TextField);
      await t.showKeyboard(field);
      final config = t.testTextInput.setClientArgs!;
      expect(config['inputType']['name'], 'TextInputType.text');
      expect(config['obscureText'], isFalse);
      expect(config['enableSuggestions'], isTrue);
      expect(t.widget<TextField>(field).enableInteractiveSelection, isTrue);
      messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
        if (call.method == 'Clipboard.getData') return {'text': followUp};
        return null;
      });
      try {
        final editor = t.state<EditableTextState>(find.byType(EditableText));
        await editor.pasteText(SelectionChangedCause.toolbar);
        await t.pump();
        expect(editor.textEditingValue.text, followUp);
      } finally {
        messenger.setMockMethodCallHandler(SystemChannels.platform, null);
      }
      await t.tap(find.byTooltip('发送问题'));
      await t.pumpAndSettle();
      expect(find.text('确认本次问题与汇总'), findsOneWidget);
      final remember = find.text('允许后续同范围咨询自动发送');
      expect(
        t.widget<CheckboxListTile>(find.byType(CheckboxListTile)).value,
        isTrue,
      );
      await t.ensureVisible(remember);
      await t.pumpAndSettle();
      expect(find.text('确认发送'), findsOneWidget);
      final expand = find.text('查看完整发送内容');
      await t.ensureVisible(expand);
      await t.pumpAndSettle();
      await t.tap(expand);
      await t.pumpAndSettle();
      final preview = t.widget<Text>(find.textContaining('"context"')).data!;
      expect(preview, isNot(contains('学习资料')));
      expect(preview, isNot(contains('essentialIds')));
      expect(preview, isNot(contains(a.categories['购物消费']!.rows.single.id)));
      await t.tap(find.text('取消'));
      await t.pumpAndSettle();
      expect(service.sent, isEmpty);
      expect(chat.remembered(a), isFalse);
      Future<void> tap(Finder f) async {
        await t.ensureVisible(f.first);
        await t.pumpAndSettle();
        await t.tap(f.first);
        await t.pumpAndSettle();
      }

      await tap(find.byTooltip('发送问题'));
      expect(
        t.widget<CheckboxListTile>(find.byType(CheckboxListTile)).value,
        isTrue,
      );
      await tap(find.text('确认发送'));
      expect(service.sent, hasLength(1));
      expect(chat.remembered(a), true);
      service.replacement = {
        'reply': '## 建议\n---\n- 我不劝你戒奶茶，总支出约**1340.00元**。\n> `仅供参考`',
      };
      await t.enterText(find.byType(TextField), '那还有别的办法吗？');
      await tap(find.byTooltip('发送问题'));
      expect(service.sent, hasLength(2));
      expect(service.sent.last['context'].single['question'], followUp);
      expect(find.text('建议\n• 我不劝你戒奶茶，总支出约1340.00元。\n│ 仅供参考'), findsOneWidget);
      expect(chat.records(a).last['message'], service.replacement!['reply']);
      service.replacement = null;
      expect(find.text('确认本次问题与汇总'), findsNothing);
      expect(find.text('查看本轮发送内容'), findsWidgets);
      await tap(find.byTooltip('分析与隐私'));
      expect(find.text('默认允许，不再询问'), findsOneWidget);
      await tap(find.text('AI 对话授权方式'));
      expect(find.text('每次发送前询问'), findsOneWidget);
      expect(find.textContaining('在提问时的确认窗口'), findsOneWidget);
      expect(find.widgetWithText(SwitchListTile, 'AI 对话授权方式'), findsNothing);
      await t.scrollUntilVisible(
        find.text('保存设置'),
        300,
        scrollable: find.byType(Scrollable).last,
      );
      await tap(find.text('保存设置'));
      expect(chat.remembered(a), isFalse);
      await t.enterText(find.byType(TextField), '还有什么建议吗？');
      await tap(find.byTooltip('发送问题'));
      expect(find.text('确认本次问题与汇总'), findsOneWidget);
      await tap(find.text('取消'));
      expect(service.sent, hasLength(2));
    });

    test('按账单生成一套方案，保护必要项、去除一次性支出、反馈真实缺口', () async {
      await demo();
      final full = chat.analyze(nov, null, false);
      final data = chat.savings(full);
      final swap = data.options.singleWhere((o) => o.swap);
      final shop = data.options.singleWhere(
        (o) => o.group.rows.first.decision.category == Category.shopping,
      );
      expect(shop.available, 42000);
      expect(
        data.options
            .where((o) => !o.swap)
            .expand((o) => o.group.rows)
            .map((e) => e.id)
            .toSet()
            .intersection(swap.group.rows.map((e) => e.id).toSet()),
        isEmpty,
      );
      final plan = data.generate(10000, {swap: 5, shop: 4000});
      expect(plan.baseline, 144000);
      expect(plan.saved, 10000);
      expect(plan.lines.last.text, contains('380.00元'));
      expect(data.generate(10000, {swap: 5}).summary, contains('还差 40.00元'));
      await chat.run(full, question: '外卖不动，奶茶不动');
      final keep = chat.savings(full);
      expect(
        keep.options.any(
          (o) => o.swap || o.label.contains('奶茶') || o.label.contains('外卖'),
        ),
        isFalse,
      );
      await chat.startNew(full);
      expect(chat.savings(full).options.any((o) => o.swap), isTrue);
    });

    test('从总消费页提问也能按日常消费算，用户提供的餐价可改', () async {
      await demo();
      final full = chat.analyze(nov, null, false);
      await chat.run(full, question: '下月想省100元，奶茶不动');
      expect(chat.records(full).last['message'], contains('108.00元'));
      await chat.run(full, question: '食堂每餐14元，最多换5次');
      expect(chat.records(full).last['message'], contains('还差 50.00元'));
    });

    test('预测基准与主动节省分开，复合追问不改变原问和原账', () async {
      await demo();
      await enable();
      for (final q in [
        '那笔420元购物是给妈妈的生日礼物，下月不会再买。其他照旧，我还想真正省100元。',
        '奶茶减半，外卖最多换6顿食堂，其他不动。这样够吗？',
      ]) {
        await chat.run(a, question: q, manual: true, preview: approve);
        expect(service.sent.last['question'], q);
      }
      final plans = chat.formalPlans(a);
      final caps = {
        for (final o in plans.data.options.where(plans.selectedByDefault))
          o: o.swap ? o.maxMeals : o.available,
      };
      expect(plans.data.goal, 10000);
      expect(plans.data.limit, 6);
      expect(caps.keys.map((o) => o.label).join(), contains('奶茶'));
      final draft = await plans.generate(10000, caps);
      expect(draft.baseline, 102000);
      expect(draft.saved, 10200);
      expect(draft.summary, contains('918.00元'));
      expect(a.current.amount, 144000);
      expect(plans.adopted, isNull);
      expect(service.sent, hasLength(2));
    });

    test('讨论购物能否调整不能视为授权', () async {
      await demo();
      await enable();
      await chat.run(a, question: '购物可以调整吗？', manual: true, preview: approve);
      expect(chat.formalPlans(a).shoppingApproved, isFalse);
    });

    test('多轮改口、歧义、固定减半与金额上限互不覆盖，载入不替换旧方案', () async {
      await demo();
      await enable();
      final original = chat.formalPlans(a);
      final swap = original.data.options.firstWhere((o) => o.swap);
      final old = await original.generate(10000, {swap: 10});
      await original.adopt(old);
      Future<void> say(String text) =>
          chat.run(a, question: text, manual: true, preview: approve);
      await say('目标省300元，奶茶不动，购物可以调整。');
      await say('那笔420元购物是给妈妈的生日礼物。');
      await say('她会怎么想呢？');
      await say('那你先把这笔生日礼物排除掉，假设其他消费习惯不变，我还想在这个基础上每个月真正省100元，该怎么办？');
      expect(chat.formalPlans(a).excluded, hasLength(1));
      expect(chat.formalPlans(a).protected, isNot(contains('购物消费')));
      await say('4杯减到1杯也叫减半吗？');
      await say('这次讲详细一点，最少换几顿？');
      await say('好，那就按这个来，生日礼物排除在外，奶茶减半，外卖最多换6次。');
      final p = chat.formalPlans(a);
      expect(p.data.goal, 10000);
      expect(p.protected, isNot(contains('奶茶')));
      final caps = {
        for (final o in p.data.options.where(p.selectedByDefault))
          o: p.defaultCap(o),
      };
      expect(caps, hasLength(2));
      expect(caps.values, unorderedEquals([6, 3000]));
      final fixed = await p.generate(10000, caps);
      expect(fixed.saved, 10200);
      expect(
        fixed.projected.values,
        unorderedEquals([33600, 19200, 3000, 6000, 30000]),
      );
      expect(
        fixed.projected.entries
            .singleWhere((e) => e.key.contains('日常生活'))
            .value,
        30000,
      );
      expect(fixed.baseline, 102000);
      expect(fixed.lines.join(), contains('4 笔减至 2 笔'));
      expect((await p.generate(10000, caps)).id, fixed.id);
      final capped = await p.generate(10000, caps, halve: {});
      expect(capped.saved, 10000);
      expect(capped.id, isNot(fixed.id));
      final normal = await p.generate(10000, caps, halve: {}, omit: {});
      expect(normal.summary, contains('1340.00元'));
      expect(
        (await p.generate(10200, caps, halve: {}, omit: {})).summary,
        contains('1338.00元'),
      );
      final short = await p.generate(15000, caps);
      expect(short.summary, contains('48.00元'));
      await expectLater(p.adopt(short), throwsStateError);
      await expectLater(
        p.generate(10000, caps, alternative: true),
        throwsStateError,
      );
      expect(p.adopted?.id, old.id);
      await say('奶茶不减半了，奶茶最多省20元，购物还是算回来。');
      final changed = chat.formalPlans(a);
      expect(changed.halves, isEmpty);
      expect(changed.excluded, isEmpty);
      expect(changed.data.goal, 10000);
      expect(
        changed.defaultCap(
          changed.data.options.firstWhere((o) => o.label.contains('奶茶')),
        ),
        2000,
      );
      await chat.startNew(a);
      final fresh = chat.formalPlans(a);
      expect(fresh.excluded, isEmpty);
      expect(fresh.halves, isEmpty);
      expect(fresh.restore(fixed), isNotNull);
      expect(fresh.adopted?.id, old.id);
      await say('我想省100元，奶茶最多省20元，外卖最多换5次。');
      expect(chat.formalPlans(a).data.goal, 10000);
      expect(chat.formalPlans(a).data.limit, 5);
      await say('先排除那笔60元，再看能省多少');
      expect(chat.formalPlans(a).excluded, isEmpty);
      expect(chat.formalPlans(a).uncertain, isTrue);
      await say('那笔300元日常生活费用下月不会再发生，食堂减半。');
      expect(chat.formalPlans(a).excluded.single, contains('日常生活'));
      expect(chat.formalPlans(a).halves.single, contains('食堂'));
    });

    test('明细、普通咨询取消及撤销后本地核算不产生请求', () async {
      await demo();
      await enable();
      var previews = 0;
      await chat.run(
        a,
        question: '奶茶多少',
        details: true,
        preview: (_, body) async {
          previews++;
          final data = jsonDecode(body);
          expect(data['rows'], hasLength(4));
          expect(data['metrics'].first['amount'], 6000);
          expect(
            data['rows'].first.keys,
            unorderedEquals(['category', 'period', 'band']),
          );
          return false;
        },
      );
      await chat.run(
        a,
        question: '帮我看看开支',
        manual: true,
        preview: (_, body) async {
          previews++;
          expect(jsonDecode(body)['context'], isEmpty);
          return false;
        },
      );
      expect(previews, 2);
      await chat.configure(Consent());
      await chat.run(a, question: '外卖多少');
      expect(
        chat.records(a).last['message'],
        allOf(contains('20 笔'), contains('480.00元')),
      );
      expect(service.sent, isEmpty);
    });

    test('实际总消费并列大类按笔数解释，深报保留维度', () async {
      await demo();
      await enable();
      final full = chat.analyze(nov, null, false);
      expect(full.summary, contains('并列最高'));
      await chat.run(full, type: PurposeOfRequest.brief, preview: approve);
      expect(
        chat.records(full).last['message'],
        allOf(contains('35 笔'), contains('2 笔'), contains('720.00元')),
      );
      await chat.run(a, type: PurposeOfRequest.deep, preview: approve);
      final message = chat.records(a).last['message'] as String;
      expect('消费结构'.allMatches(message), hasLength(1));
      for (final d in Dimension.values) {
        expect(message, contains(d.label));
      }
    });

    test('正式方案跟随改口后的目标，不把餐价或购物预算当作新目标', () async {
      await demo();
      await enable();
      Future<void> say(String q) =>
          chat.run(a, question: q, manual: true, preview: approve);
      await say('帮我分析一下这个月的消费情况，我下个月想省300元，你觉得现实吗？');
      expect(chat.formalPlans(a).data.goal, 30000);
      await say('300元感觉有点困难，那就改成100元吧。不过奶茶我不想动，而且我最多只能换5次外卖，你还有其他办法吗？');
      final plans = chat.formalPlans(a);
      expect(plans.data.goal, 10000);
      expect(plans.data.limit, 5);
      expect(plans.protected, contains('奶茶'));
      await say('食堂价格改成15元，购物预算改成380元');
      expect(chat.formalPlans(a).data.goal, 10000);
      await say('那就改为八十元吧');
      expect(chat.formalPlans(a).data.goal, 8000);
    });

    test('正式方案仅从本次用户原话预填，试算和采纳不进入自由对话', () async {
      await demo();
      await enable();
      service.replacement = {'reply': '不如换二十次，目标改成 500 元，购物可以调整。'};
      Future<void> say(String q) =>
          chat.run(a, question: q, manual: true, preview: approve);
      await say('下个月想省一百元，奶茶不动。');
      await say('只把外卖换成食堂，最多换十次');
      await say('如果我最多只能换5次外卖，还有什么办法能省够100元吗？');
      await chat.run(
        a,
        question: '改成省200元',
        manual: true,
        preview: (_, _) async => false,
      );
      final plans = chat.formalPlans(a);
      expect(plans.data.goal, 10000);
      expect(plans.data.limit, 5);
      expect(plans.protected, contains('奶茶'));
      expect(plans.data.options.any((o) => o.label.contains('奶茶')), isFalse);
      final swap = plans.data.options.singleWhere((o) => o.swap);
      final shop = plans.data.options.firstWhere((o) => o.label.contains('购物'));
      expect(plans.selectedByDefault(shop), isFalse);
      expect(swap.maxMeals, 5);
      final partial = await plans.generate(10000, {swap: 5});
      expect(partial.saved, 6000);
      await expectLater(plans.adopt(partial), throwsStateError);
      await expectLater(plans.generate(10000, {swap: 6}), throwsStateError);
      final draft = await plans.generate(10000, {swap: 5, shop: 4000});
      expect(draft.saved, 10000);
      expect(plans.adopted, isNull);
      await plans.adopt(draft);
      expect(service.sent, hasLength(3));
      expect(chat.records(a), hasLength(4));
      await say('这些条件先放一边，你觉得呢？');
      expect(service.sent.last['constraints'], isEmpty);
      expect(jsonEncode(service.sent.last), isNot(contains('saving_plan')));
      expect(chat.records(a).last['message'], service.replacement!['reply']);
      await chat.startNew(a);
      final fresh = chat.formalPlans(a);
      expect(fresh.data.goal, isNull);
      expect(fresh.protected, isEmpty);
      expect(fresh.adopted?.id, draft.id);
      expect(fresh.restore(draft), isNotNull);
      await say('购物预算改成380元');
      expect(chat.formalPlans(a).shoppingApproved, isFalse);
      await say('购物可以调整');
      expect(chat.formalPlans(a).shoppingApproved, isTrue);
      await say('购物不能动');
      expect(chat.formalPlans(a).restore(draft), isNull);
      expect(chat.formalPlans(chat.analyze(nov, wx, true)).history, isEmpty);
    });

    test('正式方案按条件去重，第三套后重开、换回旧目标与重新采纳', () async {
      await demo();
      var plans = chat.formalPlans(a);
      Map<SavingOption, int> options() => {
        for (final o in plans.data.options) o: o.swap ? 10 : o.available,
      };
      final caps = options();
      final first = await plans.generate(10000, caps);
      expect(first.saved, 10800);
      expect((await plans.generate(10000, caps)).id, first.id);
      await plans.adopt(first);
      final second = await plans.generate(10000, caps, alternative: true);
      final third = await plans.generate(10000, caps, alternative: true);
      expect({
        first.sources.join(),
        second.sources.join(),
        third.sources.join(),
      }, hasLength(3));
      expect(third.number, 3);
      expect(plans.adopted?.id, first.id);
      await plans.adopt(second);
      await plans.adopt(second);
      expect(plans.adopted?.id, second.id);
      expect((await plans.generate(9000, caps)).number, 1);
      await chat.clear();
      await demo();
      plans = chat.formalPlans(a);
      expect(plans.history, hasLength(4));
      expect(plans.adopted?.id, second.id);
      expect(plans.restore(first)!.length, caps.length);
      expect((await plans.generate(10000, options())).id, third.id);
      await expectLater(
        plans.generate(10000, options(), alternative: true),
        throwsStateError,
      );
      await plans.adopt(first);
      expect(plans.adopted?.id, first.id);
      expect(chat.records(a), isEmpty);
      await book.confirmRemoval(book.previewDeleteMonth(nov));
      expect(book.archive.plans, isEmpty);
      await expectLater(plans.adopt(first), throwsStateError);
    });

    test('正式方案不重复占用名额，必要支出与账本变更受到保护', () async {
      await demo();
      await enable();
      await chat.run(
        a,
        question: '那420元是我买学习资料花的钱，是必须要花的，不能省',
        manual: true,
        preview: approve,
      );
      final plans = chat.formalPlans(a);
      expect(plans.data.options.any((o) => o.label.contains('购物')), isFalse);
      final swap = plans.data.options.singleWhere((o) => o.swap);
      final caps = {swap: 10};
      final first = plans.generate(10000, caps);
      final duplicate = plans.generate(10000, caps);
      final failed = expectLater(duplicate, throwsStateError);
      final draft = await first;
      await failed;
      await expectLater(
        plans.generate(10000, caps, alternative: true),
        throwsStateError,
      );
      expect(plans.history, hasLength(1));
      await book.review({swap.group.rows.first.id: expense});
      expect(
        chat.formalPlans(chat.analyze(nov, null, true)).matchesLedger(draft),
        isTrue,
      );
      await book.review({
        swap.group.rows.first.id: const Decision(
          Purpose.expense,
          category: Category.food,
          detail: '食堂',
        ),
      });
      final updated = chat.formalPlans(chat.analyze(nov, null, true));
      expect(updated.matchesLedger(draft), isFalse);
      await expectLater(updated.adopt(draft), throwsStateError);
      await expectLater(plans.adopt(draft), throwsStateError);
    });

    testWidgets('示例文件隔离非样例，正常预览合并且不自动关联 AA', (t) async {
      await t.runAsync(() async {
        await book.close();
        book = await BillRepository.open(
          path: '${dir.path}/samples.db',
          key: key,
          factory: databaseFactoryFfiNoIsolate,
        );
      });
      const channel = MethodChannel('shihai/zhizhang');
      final messenger = t.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (_) async => null);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.binding.setSurfaceSize(const Size(360, 740));
      addTearDown(() => t.binding.setSurfaceSize(null));
      final files = novemberFiles();
      var selected = utf8.encode(
        utf8.decode(files.first).replaceFirst('外卖', '其他'),
      );
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage.sampleFiles(
            open: () async => book,
            analysisClient: service,
            pick: (repo, {required accountScope}) async => repo.preview(
              BillFile.parse(selected, accountScope: accountScope),
            ),
          ),
        ),
      );
      await t.pumpAndSettle();
      Future<void> tap(String label) async {
        await t.tap(find.text(label).last);
        await t.pumpAndSettle();
      }

      await tap('选择账单文件');
      expect(find.textContaining('仅接受配套'), findsOneWidget);
      expect(book.rows, isEmpty);
      selected = files.last;
      await tap('选择账单文件');
      expect(book.rows, isEmpty);
      await tap('取消导入');
      await tap('选择账单文件');
      await tap('确认合并');
      expect(book.rows.length, 17);
      selected = files.first;
      await t.tap(find.byTooltip('导入账单'));
      await t.pumpAndSettle();
      await tap('确认合并');
      expect(book.rows.length, 42);
      for (final bytes in files) {
        selected = bytes;
        await t.tap(find.byTooltip('导入账单'));
        await t.pumpAndSettle();
        await tap('确认合并');
        expect(book.rows, hasLength(42));
        expect(find.textContaining('未重复记账'), findsOneWidget);
      }
      expect(find.text('按示例核对分类与 AA'), findsNothing);
      expect(book.links, isEmpty);
      expect(book.report(nov).ready, isFalse);
      expect(find.text('示例账本 · 合成数据'), findsOneWidget);
      expect(service.sent, isEmpty);
      await t.pumpWidget(const SizedBox());
      await t.pumpAndSettle();
    });

    testWidgets('小屏两句对话进入方案，核对基准、次数与试算结果并载入', (t) async {
      await t.runAsync(() async {
        await demo();
        await enable();
        for (final q in [
          '那笔 420 元购物是给妈妈的生日礼物，下月不会再买。其他照旧，我还想真正省 100 元。',
          '奶茶减半，外卖最多换 6 顿食堂，其他不动。这样够吗？',
        ]) {
          await chat.run(a, question: q, manual: true, preview: approve);
        }
      });
      const channel = MethodChannel('shihai/zhizhang');
      final messenger = t.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (_) async => null);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.binding.setSurfaceSize(const Size(360, 740));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(
            open: () async => book,
            demo: true,
            analysisClient: service,
          ),
        ),
      );
      await t.pumpAndSettle();
      Future<void> tap(String label) async {
        final f = find.text(label).last;
        await t.ensureVisible(f);
        await t.pumpAndSettle();
        await t.tap(f);
        await t.pumpAndSettle();
      }

      await tap('生成省钱方案');
      expect(find.text('100.00'), findsOneWidget);
      expect(find.text('6'), findsOneWidget);
      expect(find.text('其他支出保持不变。'), findsOneWidget);
      expect(find.text('已保留 其他'), findsNothing);
      expect(find.text('预测基准 1020.00元'), findsOneWidget);
      expect(find.text('目标支出 920.00元'), findsOneWidget);
      expect(find.textContaining('420.00元 · 不计入节省'), findsOneWidget);
      expect(find.textContaining('固定减半 · 4 → 2 笔'), findsNWidgets(2));
      await tap('按下面的选择试算');
      expect(find.textContaining('下月日常消费约 918.00元'), findsOneWidget);
      await tap('核对下月预计支出');
      expect(find.text('300.00元'), findsOneWidget);
      expect(find.text('918.00元'), findsOneWidget);
      await tap('历史方案');
      await tap('目标 100.00元 · 第 1 套');
      await tap('载入这套方案');
      expect(find.textContaining('下月日常消费约 918.00元'), findsOneWidget);
      expect(chat.formalPlans(a).adopted, isNull);
      expect(service.sent, hasLength(2));
      await t.pumpWidget(const SizedBox());
      await t.pumpAndSettle();
    });

    testWidgets('正式方案页面承接对话，取消采纳、换一套、采纳并重开查看', (t) async {
      await t.runAsync(() async {
        await demo();
        await enable();
        await chat.run(
          a,
          question: '下个月想省100元，奶茶不动，最多换5次外卖。',
          manual: true,
          preview: approve,
        );
      });
      const channel = MethodChannel('shihai/zhizhang');
      final messenger = t.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (_) async => null);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.binding.setSurfaceSize(const Size(360, 740));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(
            open: () async => book,
            demo: true,
            analysisClient: service,
          ),
        ),
      );
      await t.pumpAndSettle();
      Future<void> tap(String label) async {
        final f = find.text(label).last;
        await t.ensureVisible(f);
        await t.pumpAndSettle();
        await t.tap(f);
        await t.pumpAndSettle();
      }

      await tap('生成省钱方案');
      expect(find.text('100.00'), findsOneWidget);
      expect(find.text('5'), findsOneWidget);
      expect(find.textContaining('已保留 奶茶'), findsOneWidget);
      final label = chat
          .formalPlans(a)
          .data
          .options
          .firstWhere((o) => o.label.contains('购物'))
          .label;
      final choice = find.widgetWithText(CheckboxListTile, label);
      await t.scrollUntilVisible(
        choice,
        250,
        scrollable: find.byType(Scrollable).last,
      );
      await t.pumpAndSettle();
      expect(t.widget<CheckboxListTile>(choice).value, isFalse);
      await tap(label);
      await tap('按下面的选择试算');
      expect(find.textContaining('下月日常消费约 1340.00元'), findsOneWidget);
      await tap('采纳这套方案');
      await tap('取消');
      expect(chat.formalPlans(a).adopted, isNull);
      await tap('换一套');
      expect(find.textContaining('同条件第 2 套'), findsOneWidget);
      await tap('采纳这套方案');
      await tap('确认采纳');
      expect(chat.formalPlans(a).adopted?.number, 2);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      await tap('生成省钱方案');
      expect(find.textContaining('2026年12月已采纳'), findsOneWidget);
      await tap('历史方案');
      await tap('目标 100.00元 · 第 1 套');
      await tap('载入这套方案');
      expect(find.textContaining('草案 · 同条件第 1 套'), findsOneWidget);
      expect(chat.formalPlans(a).adopted?.number, 2);
      expect(service.sent, hasLength(1));
      await t.pumpWidget(const SizedBox());
      await t.pumpAndSettle();
    });

    testWidgets('T11 自由输入连续提问，回查可比外卖并重开', (t) async {
      await t.runAsync(demo);
      await t.binding.setSurfaceSize(const Size(360, 740));
      addTearDown(() => t.binding.setSurfaceSize(null));
      const channel = MethodChannel('shihai/zhizhang');
      final messenger = t.binding.defaultBinaryMessenger;
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      await t.pumpWidget(
        MaterialApp(home: ZhizhangPage(open: () async => book, demo: true)),
      );
      await t.pumpAndSettle();
      expect(calls.single.method, 'protect');
      expect(calls.single.arguments, isTrue);
      await t.tap(find.text('生成省钱方案'));
      await t.pumpAndSettle();
      await t.enterText(find.byType(TextFormField).first, '100');
      await t.pumpAndSettle();
      await t.tap(find.text('按下面的选择试算'));
      await t.pumpAndSettle();
      expect(find.textContaining('下月日常消费约 1332.00元'), findsOneWidget);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      const offline = bool.hasEnvironment('ZHIZHANG_CERT')
          ? '合成账本 · 当前离线'
          : '合成账本 · 离线演示';
      expect(find.text(offline), findsOneWidget);
      await t.binding.setSurfaceSize(const Size(920, 410));
      await t.pumpAndSettle();
      expect(find.textContaining('提问 1/4'), findsNothing);
      await t.binding.setSurfaceSize(const Size(360, 740));
      await t.pumpAndSettle();
      Future<void> tap(String label) async {
        final f = find.textContaining(label).first;
        await t.ensureVisible(f);
        await t.pumpAndSettle();
        await t.tap(f);
        await t.pumpAndSettle();
      }

      for (final q in [
        '11 月日常开销里，外卖花了多少？',
        '那食堂呢？别调侃我，直接说数字。',
        '下月日常开销想少 100 元，奶茶不动。',
        '只把外卖换成食堂，最多换 10 次。',
      ]) {
        await t.enterText(find.byType(TextField), q);
        await t.tap(find.byTooltip('发送问题'));
        await t.pumpAndSettle();
      }
      expect(find.textContaining('试算完成'), findsNothing);
      expect(find.textContaining('预计少花 108.00元'), findsOneWidget);
      await tap('可比外卖 20 笔');
      expect(find.text('账单明细'), findsOneWidget);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      await t.drag(find.byType(ListView).first, const Offset(0, 700));
      await t.pumpAndSettle();
      await tap('开启新对话');
      expect(find.textContaining('提问 1/4'), findsNothing);
      await t.pumpWidget(const SizedBox());
      await t.pumpAndSettle();
    });

    test('T11 最近花钱猛不猛按所选月比较，给出范围和可回查的变化', () async {
      final ledger = sample()..link('12-退款-1', '11-耳机-1', 10000);
      final pair = ledger.compare(dec, goalCents: 0);
      const question = '最近是不是花钱有点猛？';
      chat.topic = '奶茶';
      final total = chat.local(Analysis(pair, platform: null), question);
      expect(total.text, contains('2026年12月的实际总消费比2026年11月少花了 302.00元'));
      expect(total.text, contains('耳机'));
      expect(total.refs[2].ids, contains('11-耳机-1'));
      final daily = Analysis(pair, platform: null, daily: true);
      expect(chat.local(daily, question).text, contains('少花了 102.00元'));
      final food = chat.local(daily, '最近外卖花得有点猛吗？');
      expect(food.text, contains('少花了 144.00元'));
      expect(food.refs.map((e) => e.ids.length), [20, 14]);
      await enable();
      await chat.run(a, question: question, preview: approve);
      expect(chat.records(a).last['message'], contains('2026年10月缺少账单'));
      expect(service.sent, isEmpty);
      final partial = Analysis(
        sample(halfMonth: true).compare(dec, goalCents: 0),
        platform: null,
      );
      expect(chat.local(partial, question).text, contains('覆盖不完整'));
    });

    test('T11/T20 重开仅续接同一范围的追问，语气与新对话边界持久化', () async {
      await enable();
      await chat.run(a, question: '外卖占比');
      await chat.run(a, question: '那食堂呢？别调侃我，直接说数字', preview: approve);
      expect(chat.records(a).last['message'], contains('食堂 0.00元'));
      expect(chat.voiceFor(a), Voice.numbers);
      expect(chat.consent.voice, Voice.friendly);
      await chat.run(a, type: PurposeOfRequest.deep, preview: approve);
      expect(service.sent.last['voice'], 'friendly');
      await book.close();
      book = await open();
      chat = Conversation(book, service);
      a = chat.analyze(nov, wx, false);
      await chat.run(a, question: '那外卖呢？');
      expect(chat.records(a).last['message'], contains('100.00%'));
      await chat.run(a, question: '几笔', preview: approve);
      expect(service.sent.last['voice'], 'numbers');
      expect(service.sent.last['topic'], '外卖');
      expect(jsonEncode(service.sent), isNot(contains('调侃')));
      final daily = chat.analyze(nov, wx, true);
      expect(chat.voiceFor(daily), Voice.friendly);
      await chat.run(daily, question: '几笔');
      expect(chat.topic, 'all');
      await chat.startNew(a);
      await book.close();
      book = await open();
      chat = Conversation(book, service);
      a = chat.analyze(nov, wx, false);
      expect(chat.voiceFor(a), Voice.friendly);
      await chat.run(a, question: '几笔');
      expect(chat.topic, 'all');
      expect(chat.records(a).first['question'], '外卖占比');
      await chat.clear();
      expect(book.archive.history, isEmpty);
    });

    test('T11/T18 新对话丢弃迟到的旧回答，改账后不复用旧主题', () async {
      await enable();
      service.block = Completer();
      final pending = chat.run(a, question: '外卖', preview: approve);
      await Future<void>.delayed(Duration.zero);
      await chat.startNew(a);
      service.block!.complete();
      await pending;
      expect(chat.records(a).single['type'], 'new_chat');
      await chat.run(a, question: '外卖只说数字');
      await book.review({
        book.rows.keys.single: const Decision(
          Purpose.expense,
          category: Category.food,
          detail: '食堂',
        ),
      });
      final changed = chat.analyze(nov, wx, false);
      await chat.run(changed, question: '几笔');
      expect(chat.topic, 'all');
      expect(chat.voiceFor(changed), Voice.friendly);
    });

    test('T11 同一类别连续问金额、上月与变化，比较证据指向两个月', () async {
      final ledger = sample()..link('12-退款-1', '11-耳机-1', 10000);
      final pair = ledger.compare(dec, goalCents: 0);
      final analysis = Analysis(pair, platform: null);
      final first = chat.local(analysis, '这个月外卖多少？');
      expect(first.text, contains('336.00元'));
      chat.topic = first.topic;
      expect(chat.local(analysis, '那上个月呢？').text, contains('480.00元'));
      final why = chat.local(analysis, '为什么少了？');
      expect(why.text, contains('减少 6 笔'));
      expect(why.refs.map((r) => r.ids.length), [20, 14]);
      expect(chat.local(analysis, '哪里能少花一点？').text, contains('预计相差'));
    });
    test('T11 占比以同月同口径为分母，购物包含二级分类和一次性支出', () {
      final ledger = sample()..link('12-退款-1', '11-耳机-1', 10000);
      final pair = ledger.compare(dec, goalCents: 0);
      final all = Analysis(pair, platform: null);
      final daily = Analysis(pair, platform: null, daily: true);
      final share = chat.local(all, '上月购物占比');
      expect(share.text, contains('620.00元'));
      expect(share.text, contains('37.80%'));
      expect(share.refs.first.ids, contains('11-耳机-1'));
      expect(chat.local(daily, '上月购物占比').text, contains('29.17%'));
      expect(chat.local(all, '外卖占比').text, contains('25.11%'));
    });
    test('T11 追问在本地承接类别，报告不沿用对话主题，跨范围不串话', () async {
      await enable();
      await chat.run(a, question: '外卖多少', preview: approve);
      expect(chat.records(a).last['message'], contains('日均 0.80元'));
      await chat.run(a, type: PurposeOfRequest.deep, preview: approve);
      expect(service.sent.last['topic'], 'all');
      expect(chat.records(a).last['message'], contains('餐饮美食合计 24.01元'));
      await chat.run(a, question: '占比呢？', preview: approve);
      expect(chat.records(a).last['message'], contains('100.00%'));
      expect(service.sent, hasLength(2));
      expect(chat.local(chat.analyze(nov, wx, true), '几笔').topic, 'all');
      chat.invalidate();
      expect(chat.local(a, '几笔').topic, 'all');
    });
    test('T09/T18 拒绝多余金额、无效解释、错误版本与不完整的分类证据', () async {
      await enable();
      for (final invalid in <Map<String, dynamic>>[
        {'amount': 99999},
        {'insight': 'drivers'},
        {'version': 2.0},
        {
          'refs': ['M0'],
        },
        {
          'refs': ['M1', 'M0'],
        },
        {
          'refs': ['M0', 'M0'],
        },
      ]) {
        service.replacement = invalid;
        await chat.run(a, type: PurposeOfRequest.brief, preview: approve);
        final record = chat.records(a).last;
        expect(record['source'], contains('未通过校验'));
        expect(record['message'], a.summary);
      }
    });
    test('T18 接收方变更、语气、明细预览撤销和反复点击', () async {
      await chat.configure(
        Consent(
          enabled: true,
          recipient: service.recipient,
          voice: Voice.numbers,
        ),
      );
      await chat.run(a, question: '外卖', preview: approve);
      expect(chat.records(a).last['message'], isNot(contains('慢慢看')));
      await chat.run(
        a,
        question: '外卖',
        details: true,
        preview: (_, _) async {
          chat.invalidate();
          return true;
        },
      );
      expect(service.sent, hasLength(1));
      service.block = Completer();
      final first = chat.run(a, question: '外卖', preview: approve);
      await chat.run(a, question: '外卖', preview: approve);
      service.block!.complete();
      await first;
      expect(service.sent, hasLength(2));
      service.recipient = '其他服务';
      expect(chat.allowed, isFalse);
      await chat.run(a, question: '外卖', preview: approve);
      expect(service.sent, hasLength(2));
    });
    test('T09/T11 连续追问均价与笔数、上月占比及保留偏好', () async {
      await enable();
      final extra = file(
        '起始时间：[2026-12-01 00:00:00] 终止时间：[2026-12-31 23:59:59]\n'
        '交易时间,交易类型,收/支,金额(元),当前状态,交易单号,商品\n'
        '2026-12-02 12:00:00,商户消费,支出,20.00,支付成功,00002,午饭\n'
        '2026-12-03 12:00:00,商户消费,支出,20.00,支付成功,00003,午饭',
        header: '',
        days: null,
      );
      await book.confirm(book.preview(extra));
      await book.review({for (final id in book.rows.keys) id: expense});
      final current = chat.analyze(dec, wx, false);
      Future<String> ask(String q) async {
        await chat.run(current, question: q, preview: approve);
        return chat.records(current).last['message'];
      }

      expect(await ask('外卖贵吗？'), contains('40.00元'));
      final why = await ask('为什么多了？');
      expect(why, contains('多花 24.01元'));
      expect(why, contains('少花 8.02元'));
      expect(why, contains('增加 15.99元'));
      expect(chat.records(current).last['refs'], hasLength(2));
      expect(await ask('占比呢'), contains('本月外卖 40.00元'));
      expect(await ask('那上个月呢'), contains('上月外卖 24.01元'));
      expect(await ask('奶茶不动'), contains('不会替你改预算'));
      expect(service.sent.map((m) => m['type']), ['query_intent', 'follow_up']);
      expect(service.sent.last['topic'], '外卖');
    });
    test('T22 跨库清理中断后，账本重开继续清理', () async {
      await chat.run(a, question: '外卖');
      await book.archive.close();
      await book.confirmRemoval(book.previewDeleteMonth(nov));
      expect(book.archiveReady, isFalse);
      await book.close();
      book = await open();
      expect(book.archiveReady, isTrue);
      expect(book.archive.history, isEmpty);
    });

    test('T18/T20 单次许可核对实际字段，后续追问不带回上次明细', () async {
      const q = 'private-marker 13812345678 外卖多少';
      await chat.run(a, question: q, preview: approve);
      expect(service.sent, isEmpty);
      await enable();
      await chat.run(a, question: q, preview: (_, _) async => false);
      expect(service.sent, isEmpty);
      String shown = '';
      await chat.run(
        a,
        question: q,
        details: true,
        preview: (_, body) async {
          shown = body;
          return true;
        },
      );
      expect(shown, jsonEncode(service.sent.single));
      expect(service.sent.first['rows'], [
        {'category': 'food', 'period': 2, 'band': 2},
      ]);
      for (final marker in [
        '13812345678',
        'private-marker',
        '午饭',
        '00001',
        'account',
        'e0-',
      ]) {
        expect(shown.contains(marker), isFalse);
      }
      await chat.run(a, question: '哪几笔', preview: approve);
      expect(service.sent.last.containsKey('rows'), isFalse);
      expect(service.sent.last['topic'], '外卖');
      expect(book.version, 2);
      expect(book.canUndoReview, isTrue);
      await book.undoReview();
      expect(book.report(nov, platform: wx).dailyFor(Category.food), 2401);
      expect(book.rows.values.first.manual, isFalse);
    });
    test('T09 深度分析、短评和复杂查询分开，问题原文不出站', () async {
      await enable();
      await chat.run(a, type: PurposeOfRequest.brief, preview: approve);
      await chat.run(a, type: PurposeOfRequest.deep, preview: approve);
      await chat.run(a, question: 'private-marker 吃饭贵吗', preview: approve);
      expect(service.sent.map((x) => x['type']), [
        'brief',
        'deep',
        'query_intent',
      ]);
      expect(jsonEncode(service.sent), isNot(contains('private-marker')));
      for (final report in chat.records(a).take(2)) {
        expect(report['message'], isNot(contains(a.summary)));
      }
      for (final k in Dimension.values) {
        expect(chat.records(a)[1]['message'], contains(k.label));
      }
    });
    test('T10 修改归属后迟到的回复不得写回', () async {
      await enable();
      service.block = Completer();
      final request = chat.run(a, question: '外卖', preview: approve);
      await Future<void>.delayed(Duration.zero);
      expect(service.sent, hasLength(1));
      await book.review({
        book.rows.keys.first: const Decision(Purpose.transfer),
      });
      service.block!.complete();
      await request;
      expect(chat.records(a), isEmpty);
      expect(chat.analyze(nov, wx, false).current.amount, 0);
    });
    test('T18 撤权、清空、切换范围后迟到的回复不得写回', () async {
      for (int i = 0; i < 3; i++) {
        await enable();
        service.block = Completer();
        final request = chat.run(a, question: '外卖', preview: approve);
        await Future<void>.delayed(Duration.zero);
        if (i == 0) await chat.configure(Consent());
        if (i == 1) await chat.clear();
        if (i == 2) chat.invalidate();
        service.block!.complete();
        await request;
        expect(chat.records(a), isEmpty);
      }
    });
    test('T11/T18 错误证据和超时回退，不暴露错误内容', () async {
      await enable();
      service.invalid = true;
      await chat.run(a, question: '外卖', preview: approve);
      service.timeout = true;
      await chat.run(a, question: '外卖', preview: approve);
      for (final r in chat.records(a)) {
        expect(r['source'], contains('本地分析'));
        expect(r['message'], contains('24.01元'));
        expect(jsonEncode(r), isNot(contains('private-marker')));
      }
    });
    test('T22 加密重开、撤销与单笔删除、全部清空', () async {
      await enable();
      await chat.run(a, question: 'private-marker 外卖', preview: approve);
      await book.close();
      final bytes = await io.File('${dir.path}/book.db.analysis').readAsBytes();
      expect(latin1.decode(bytes), isNot(contains('private-marker')));
      book = await open();
      chat = Conversation(book, service);
      expect(chat.records(a).single['question'], contains('private-marker'));
      expect(chat.allowed, isTrue);
      await book.confirmRemoval(book.previewDeleteEntry(book.rows.keys.single));
      expect(book.archive.history, isEmpty);
      expect(book.archive.settings, isNotEmpty);
      await book.confirmRemoval(book.previewClearLedger());
      expect(book.archive.settings, isEmpty);
    });
    testWidgets('T03/T09 导入与重导均不自动发送', (t) async {
      await enable();
      final extra = file(
        '2026-11-01 01:01:01,其他,不计收支,0.00,解冻成功,1,解冻',
        header: ali,
      );
      await t.binding.setSurfaceSize(const Size(390, 880));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(
            open: () async => book,
            analysisClient: service,
            pick: (b, {required accountScope}) async => b.preview(extra),
          ),
        ),
      );
      await t.pumpAndSettle();
      for (int i = 0; i < 2; i++) {
        await t.tap(find.byTooltip('导入账单'));
        await t.pumpAndSettle();
        await t.tap(find.text('选择单月文件'));
        await t.pumpAndSettle();
        await t.tap(find.text('确认合并'));
        await t.pumpAndSettle();
        expect(service.sent, isEmpty);
        expect(book.archive.history, isEmpty);
      }
    });
    testWidgets('个人账本开启 AI 后直接对话并可立即撤权', (t) async {
      await t.binding.setSurfaceSize(const Size(390, 880));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(open: () async => book, analysisClient: service),
        ),
      );
      await t.pumpAndSettle();
      Future<void> tap(Finder f) async {
        await t.ensureVisible(f.first);
        await t.pumpAndSettle();
        await t.tap(f.first);
        await t.pumpAndSettle();
      }

      await tap(find.byTooltip('智能分析'));
      await tap(find.byTooltip('分析与隐私'));
      await tap(find.text('AI 汇总分析'));
      expect(find.text('每次发送前询问'), findsOneWidget);
      expect(find.textContaining('在提问时的确认窗口'), findsOneWidget);
      expect(find.widgetWithText(SwitchListTile, 'AI 对话授权方式'), findsNothing);
      await t.scrollUntilVisible(
        find.text('保存设置'),
        300,
        scrollable: find.byType(Scrollable).last,
      );
      await tap(find.text('保存设置'));
      expect(service.sent, isEmpty);
      await tap(find.text('问问小满'));
      for (final q in ['水电、话费加起来是多少？', '可以']) {
        await t.enterText(find.byType(TextField), q);
        await tap(find.byTooltip('发送问题'));
        if (service.sent.isEmpty) await tap(find.text('确认发送'));
        expect(find.text('确认本次问题与汇总'), findsNothing);
        expect(service.sent.last['question'], q);
      }
      expect(
        service.sent.last['context'].single['reply'],
        service.replacement?['reply'] ?? '别急着砍掉喜欢的东西。',
      );
      await tap(find.byTooltip('分析与隐私'));
      await t.scrollUntilVisible(
        find.text('立即撤销 AI 授权'),
        300,
        scrollable: find.byType(Scrollable).last,
      );
      await tap(find.text('立即撤销 AI 授权'));
      await t.enterText(find.byType(TextField), '外卖多少？');
      await tap(find.byTooltip('发送问题'));
      expect(service.sent, hasLength(2));
    });

    testWidgets('同版本短评失败后仅手动重试，取消预览不重发', (t) async {
      await enable();
      service.timeout = true;
      await chat.run(a, type: PurposeOfRequest.brief, preview: approve);
      service.timeout = false;
      expect(service.sent, hasLength(1));
      await t.binding.setSurfaceSize(const Size(390, 880));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(open: () async => book, analysisClient: service),
        ),
      );
      await t.pumpAndSettle();
      Future<void> tap(Finder f) async {
        await t.ensureVisible(f.first);
        await t.pumpAndSettle();
        await t.tap(f.first);
        await t.pumpAndSettle();
      }

      await tap(find.byTooltip('智能分析'));
      await tap(find.text('合并'));
      await tap(find.text('微信').last);
      final retry = find.text('重新生成短评');
      await t.scrollUntilVisible(
        retry,
        160,
        scrollable: find.byType(Scrollable).first,
      );
      await tap(retry);
      expect(find.text('用于生成本月消费短评。'), findsOneWidget);
      await tap(find.text('取消'));
      expect(service.sent, hasLength(1));
      await tap(retry);
      await tap(find.text('确认发送'));
      expect(service.sent, hasLength(2));
      expect(retry, findsNothing);
      expect(chat.records(a).last['source'], contains('AI 辅助'));
    });

    testWidgets('T09/T18 单次预览真实字段与拒绝、撤权', (t) async {
      await enable();
      await t.binding.setSurfaceSize(const Size(390, 880));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(
          home: ZhizhangPage(open: () async => book, analysisClient: service),
        ),
      );
      await t.pumpAndSettle();
      Future<void> tap(Finder f) async {
        await t.ensureVisible(f.first);
        await t.pumpAndSettle();
        await t.tap(f.first);
        await t.pumpAndSettle();
      }

      await tap(find.byTooltip('智能分析'));
      await tap(find.text('合并'));
      await tap(find.text('微信').last);
      await tap(find.text('问问小满'));
      await t.enterText(find.byType(TextField), 'private-marker 外卖多少');
      await tap(find.byTooltip('单次脱敏明细'));
      expect(find.textContaining('本月外卖 · 1 笔 · 24.01元'), findsOneWidget);
      expect(find.textContaining('20 至不足 30 元'), findsOneWidget);
      await tap(find.text('查看完整发送内容'));
      expect(find.textContaining('"rows"'), findsOneWidget);
      await tap(find.text('取消'));
      expect(service.sent, isEmpty);
      await t.enterText(find.byType(TextField), '外卖多少');
      await tap(find.byTooltip('单次脱敏明细'));
      await tap(find.text('仅允许本次'));
      expect(service.sent, hasLength(1));
      expect(find.textContaining('本次预览的 1 笔'), findsOneWidget);
      await tap(find.byTooltip('分析与隐私'));
      await t.scrollUntilVisible(
        find.text('立即撤销 AI 授权'),
        300,
        scrollable: find.byType(Scrollable).last,
      );
      await tap(find.text('立即撤销 AI 授权'));
      expect(find.byTooltip('单次脱敏明细'), findsNothing);
      expect(book.archive.settings['enabled'], isFalse);
    });
    testWidgets('T09/T10/T11/T23 离线分析、明细回查、追问、表达模式与清空', (t) async {
      await t.binding.setSurfaceSize(const Size(390, 880));
      addTearDown(() => t.binding.setSurfaceSize(null));
      await t.pumpWidget(
        MaterialApp(home: ZhizhangPage(open: () async => book)),
      );
      await t.pumpAndSettle();
      Future<void> tap(Finder f) async {
        await t.ensureVisible(f.first);
        await t.pumpAndSettle();
        await t.tap(f.first);
        await t.pumpAndSettle();
      }

      await tap(find.byTooltip('智能分析'));
      expect(find.text('本地摘要 · 不联网'), findsOneWidget);
      await tap(find.textContaining('实际总消费 1 笔'));
      expect(find.text('账单明细'), findsOneWidget);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      await tap(find.text('问问小满'));
      await t.enterText(find.byType(TextField), '外卖多少');
      await tap(find.byTooltip('发送问题'));
      expect(find.textContaining('平均每笔 24.01元'), findsOneWidget);
      await t.enterText(find.byType(TextField), '只看数字');
      await tap(find.byTooltip('发送问题'));
      expect(find.textContaining('表达方式 · 只看数字'), findsOneWidget);
      await tap(find.text('开启新对话'));
      expect(find.textContaining('专属对话 · 默认陪伴'), findsOneWidget);
      expect(find.text('外卖多少'), findsNothing);
      await tap(find.text('以前的对话'));
      expect(find.text('外卖多少'), findsOneWidget);
      await tap(find.byTooltip('分析与隐私'));
      await t.scrollUntilVisible(
        find.text('清空分析记录'),
        300,
        scrollable: find.byType(Scrollable).last,
      );
      await tap(find.text('清空分析记录'));
      await tap(find.text('确认清空'));
      expect(book.archive.history, isEmpty);
      expect(book.rows, hasLength(1));
    });
  });
}

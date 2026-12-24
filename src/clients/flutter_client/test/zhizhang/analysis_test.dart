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
        'action': 'save',
        'focus': '外卖',
        'goal': null,
        'limit': null,
        'protect': [],
        'method': 'auto',
        'style': 'gentle',
        'comment': '别急着砍掉喜欢的东西。',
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
    test('合成咨询逐次展示当前问题，重开只带条件，保护项及缺口始终受本地核算约束', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      Future<Map> ask(String q) async {
        String? shown;
        await chat.run(
          a,
          question: q,
          manual: true,
          preview: (_, b) async {
            shown = b;
            return true;
          },
        );
        if (shown != null) expect(shown, jsonEncode(service.sent.last));
        return chat.records(a).last;
      }

      final first = await ask('下个月想省一百元，奶茶不动。');
      expect(first['trialGoal'], 10000);
      await ask('只把外卖换成食堂，最多换十次');
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      service.replacement = {'limit': 5};
      final r = await ask('如果我最多只能换5次外卖，还有什么办法能省够100元吗？');
      expect(r['source'], '本地分析');
      expect(r['message'], contains('还差 40.00元'));
      expect(r['message'], contains('380.00元'));
      expect(r['dialogue']['state']['limit'], 5);
      expect(r['dialogue']['state']['keep'], ['奶茶']);
      expect(service.sent, isEmpty);
      service.replacement = null;
      expect((await ask('可以'))['message'], contains('两项合计预计少花 100.00元'));
      await chat.startNew(a);
      service.replacement = {
        'action': 'review',
        'comment': '最值得先调整的是外卖。[delivery]。\n方便去食堂时可以试试，[swap]。',
      };
      final analysis = await ask('你觉得我这个月哪些钱花得比较不合理？');
      expect(service.sent.last['constraints'], isEmpty);
      expect(analysis['message'], contains('33.33%'));
      expect(analysis['message'], startsWith('最值得先调整的是外卖'));
      expect(analysis['message'], contains('预计省12.00元'));
      expect(analysis['message'], isNot(contains('先别急着给自己打分')));
      final n = service.sent.length;
      await chat.run(
        a,
        manual: true,
        question: '我该怎么省？',
        preview: (_, _) async => false,
      );
      expect(chat.records(a).last['source'], contains('未发送'));
      await ask('我叫张三，电话13812345678，该怎么省？');
      expect(service.sent.length, n);
      service.replacement = {'goal': 999, 'comment': '少花999元'};
      expect((await ask('怎么省？'))['source'], contains('未通过校验'));
      service.replacement = {'goal': 999};
      expect((await ask('怎么省？'))['source'], contains('未通过校验'));
      service.timeout = true;
      final fallback = await ask('哪些钱花得不合理？');
      expect(fallback['message'], contains('480.00元'));
      expect(fallback['source'], contains('本地分析'));
    });

    test('体感落差由模型解释，本地只填引用的数字和证据，不强塞换餐建议', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      const q = '我总感觉平时花的钱也不是很多，但每次一统计就发现其实花的不少，你觉得这是为什么';
      Future<Map> ask(String comment) async {
        service.replacement = {
          'action': 'review',
          'focus': 'all',
          'comment': comment,
        };
        await chat.run(a, question: q, manual: true, preview: approve);
        return chat.records(a).last;
      }

      final r = await ask(
        '可能是单次花费不显眼，累积起来就多了。[delivery.mean]，但[delivery.sum]。\n偶尔的大笔开销也容易被忽略。[shopping.sum]。不妨每周看一次合计。',
      );
      expect(service.sent.last['format'], 'dialogue');
      expect(r['source'], '大肥鱼 · AI 辅助');
      expect(r['message'], contains('平均每笔24.00元'));
      expect(r['message'], contains('20笔合计480.00元'));
      expect(r['message'], contains('420.00元'));
      expect(r['message'], contains('偶尔的大笔开销'));
      expect(r['message'], isNot(contains('食堂')));
      expect(r['refs'], hasLength(3));
      for (final bad in [
        '这是错误引用[other]',
        '随意报出999元[total]',
        '购物共999元',
        '已帮你保存新计划',
      ]) {
        final result = await ask(bad);
        expect(result['source'], contains('未通过校验'));
        expect(result['message'], isNot(contains(bad)));
      }
    });

    test('模型不得用自由文本绕过用户保留项，换话题后不自动同意上轮试算', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      await chat.run(
        a,
        question: '我想省100元，奶茶不动，最多换五次',
        manual: true,
        preview: approve,
      );
      service.replacement = {
        'action': 'review',
        'comment': '建议少喝奶茶。[tea.sum]。',
      };
      await chat.run(
        a,
        question: '你觉得哪些开销值得注意？',
        manual: true,
        preview: approve,
      );
      expect(chat.records(a).last['source'], contains('未通过校验'));
      expect(chat.records(a).last['message'], isNot(contains('少喝奶茶')));
      service.replacement = {
        'action': 'review',
        'comment': '先区分必需品和临时起意的开销。[shopping.share]。',
      };
      await chat.run(
        a,
        question: '你觉得哪些开销值得注意？',
        manual: true,
        preview: approve,
      );
      final r = chat.records(a).last;
      expect(r['message'], contains('29.17%'));
      expect(r['dialogue']['state']['pendingShop'], isNull);
      expect(r['dialogue']['state']['keep'], contains('奶茶'));
    });

    test('问是否太多属于判断，价格和整月试算必须由账本填入', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      const question = '我的外卖是不是点得太多了？';
      service.replacement = {
        'action': 'review',
        'idea': 'meal',
        'comment': '我觉得外卖点得偏多了。[delivery.sum]。不赶时间时可以换成食堂。[swap.5]。',
      };
      await chat.run(a, question: question, manual: true, preview: approve);
      expect(service.sent.single['question'], question);
      final r = chat.records(a).last;
      expect(r['source'], '大肥鱼 · AI 辅助');
      expect(r['message'], startsWith('我觉得外卖点得偏多了'));
      expect(r['message'], contains('60.00元'));
      expect(r['refs'], hasLength(3));
      for (final bad in [
        '[swap.21]',
        '[swap.0]',
        '[swap.5][swap.6]',
        '[shopping.4]',
      ]) {
        service.replacement!['comment'] = '我觉得外卖点得偏多了。$bad';
        await chat.run(a, question: question, manual: true, preview: approve);
        expect(chat.records(a).last['source'], contains('未通过校验'));
      }
      final n = service.sent.length;
      await chat.run(
        a,
        question: '外卖比上个月多了多少？',
        manual: true,
        preview: approve,
      );
      expect(service.sent.skip(n).any((e) => e['type'] == 'consult'), isFalse);
    });

    test('拒绝食堂且不戒奶茶，同一轮预览、AI 回复和后续追问都尊重限制', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      Future<Map> ask(String q) async {
        await chat.run(a, question: q, manual: true, preview: approve);
        return chat.records(a).last;
      }

      const first = '你觉得我这个月哪些钱花得比较不合理？';
      service.replacement = {
        'action': 'review',
        'idea': 'meal',
        'focus': 'all',
        'comment': '外卖点得偏多。[delivery.sum]。换成食堂试试。[swap.5]。',
      };
      expect((await ask(first))['message'], contains('60.00元'));
      service.replacement = {
        'action': 'review',
        'idea': 'price',
        'comment':
            '不用去食堂，也不用戒奶茶。[delivery.sum]。同一份餐，先看含包装和配送的实付价。[discount.100]。',
      };
      final r = await ask('主要是图方便，我平时比较忙，不太想去食堂，而且我也不想戒奶茶，你还有什么别的省钱建议吗？');
      expect(service.sent.last['constraints'], {
        'keepQuality': true,
        'keep': ['奶茶'],
        'rejected': ['meal'],
      });
      expect(jsonEncode(service.sent.last), isNot(contains(first)));
      expect(r['source'], '大肥鱼 · AI 辅助');
      expect(r['message'], contains('20.00元。'));
      expect(r['message'], isNot(contains('。。')));
      expect(r['message'], contains('实付价'));
      expect(r['dialogue']['state']['keep'], ['奶茶']);
      service.replacement = {
        'action': 'review',
        'idea': 'pause',
        'comment': '只推迟不急用的购物。[shopping.sum]。',
      };
      await ask('还有什么别的省钱建议吗？');
      expect(service.sent.last['constraints']['rejected'], ['meal']);
      expect(service.sent.last['constraints']['keep'], ['奶茶']);
      await chat.startNew(a);
      await ask(first);
      expect(service.sent.last['constraints'], isEmpty);
    });

    const necessary = '那420元是我买学习资料花的钱，是必须要花的，不能省';
    const skipDelivery = '外卖这方面我暂时不想调整了，你看看我其他方面的消费，有没有什么可以节省的地方？';
    const followUp = '那你觉得我还有哪些开支可以调整？';

    Future<Map> consult(
      String question,
      Map<String, dynamic> reply, {
      bool cancel = false,
    }) async {
      service.replacement = reply;
      String? shown;
      final before = service.sent.length;
      await chat.run(
        a,
        question: question,
        manual: true,
        preview: (_, body) async {
          shown = body;
          return !cancel;
        },
      );
      expect(shown, isNotNull, reason: question);
      expect(service.sent.length, before + (cancel ? 0 : 1));
      if (!cancel) expect(jsonEncode(service.sent.last), shown);
      return chat.records(a).last;
    }

    Map<String, dynamic> review(
      String idea,
      String comment, [
      String focus = '外卖',
    ]) => {
      'action': 'review',
      'idea': idea,
      'comment': comment,
      'focus': focus,
    };

    test('八轮连续咨询：不改写拒绝项，回退后保留单笔必要支出，最后才保护全部购物', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      final first = await consult(
        '你觉得我这个月哪些钱花得比较不合理？',
        review('meal', '外卖点得偏多。[delivery.sum]。换成食堂试试。[swap.5]。'),
      );
      expect(first['message'], contains('60.00元'));
      final second = await consult(
        '主要是图方便，我平时比较忙，不太想去食堂，而且我也不想戒奶茶，你还有什么别的省钱建议吗？',
        review('price', '不用去食堂。[delivery.sum]。[discount.100]。'),
      );
      expect(second['message'], contains('20.00元'));
      final third = await consult(
        '我没时间比价，还有别的办法吗？',
        review('track', '记下每单实付价。[delivery.sum]。月底再比较。'),
      );
      expect(third['source'], contains('未通过校验'));
      expect(third['message'], isNot(contains('月底')));
      final fourth = await consult(
        '我平时已经很忙了，不想额外记账，也不想比价，有没有更省事的办法？',
        review('other', '同一家店比较套餐的实付价。[delivery.sum]。'),
      );
      expect(fourth['source'], contains('未通过校验'));
      expect(
        service.sent.last['constraints']['rejected'],
        containsAll(['meal', 'price', 'track']),
      );
      final fifth = await consult(
        skipDelivery,
        review('other', '[shopping.sum]。这笔购物是做什么用的？', '购物消费'),
      );
      expect(fifth['source'], contains('AI 辅助'));
      expect(
        service.sent.last['constraints']['keep'],
        containsAll(['外卖', '奶茶']),
      );
      service.unavailable = true;
      final sixth = await consult(necessary, {});
      expect(sixth['source'], contains('未收到可用'));
      expect(sixth['message'], contains('必要'));
      expect(sixth['message'], isNot(contains('private-marker')));
      service.unavailable = false;
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      final seventh = await consult(
        followUp,
        review('pause', '购物不是日常必需。[shopping.sum]。可以推迟购买。', '购物消费'),
      );
      final conditions = service.sent.last['constraints'];
      expect(conditions['keep'], containsAll(['奶茶', '外卖']));
      expect(conditions['keep'], isNot(contains('购物消费')));
      expect(conditions['protected']['shopping'], 'all');
      expect(conditions['keepQuality'], true);
      expect(conditions['rejected'], containsAll(['meal', 'track', 'price']));
      expect(conditions['goal'], isNull);
      expect(seventh['source'], contains('未通过校验'));
      expect(seventh['message'], contains('300.00元'));
      expect(seventh['message'], isNot(contains('推迟')));
      final wire = jsonEncode(service.sent.last);
      expect(wire, isNot(contains('学习资料')));
      expect(wire, isNot(contains(a.categories['购物消费']!.rows.single.id)));
      final eighth = await consult(
        '购物不能动，外卖也不能动，还有其他省钱办法吗？',
        review('other', '记录每笔外卖实付价。[delivery.sum]。下次对比选低价。'),
      );
      expect(
        service.sent.last['constraints']['keep'],
        containsAll(['奶茶', '外卖', '购物消费']),
      );
      expect(eighth['source'], contains('未通过校验'));
      expect(eighth['message'], isNot(matches('记录每笔|对比选低价|推迟购物|套餐')));
      expect(a.current.amount, 144000);
      await chat.startNew(a);
      await consult('还有哪些开销？', review('meal', '外卖偏多。[delivery.sum]。可以换餐。'));
      expect(service.sent.last['constraints'], isEmpty);
    });

    for (final mode in ['ok', 'timeout', 'unavailable', 'invalid', 'cancel']) {
      test('必要支出在 $mode 后继续生效，不能变成目标或整个类别', () async {
        await demo();
        chat = Conversation(book, service, syntheticDemo: true);
        await enable();
        await consult(
          skipDelivery,
          review('other', '[shopping.sum]。这笔购物有必要吗？', '购物消费'),
        );
        service.timeout = mode == 'timeout';
        service.unavailable = mode == 'unavailable';
        final result = await consult(necessary, {
          'action': 'clarify',
          'focus': '购物消费',
          'comment': '这笔属于必要支出，先保留。',
          if (mode == 'invalid') 'goal': 420,
          'protect': ['购物消费'],
        }, cancel: mode == 'cancel');
        expect(
          result['source'],
          contains(switch (mode) {
            'ok' => 'AI 辅助',
            'timeout' => '超时',
            'unavailable' => '未收到可用',
            'invalid' => '未通过校验',
            _ => '未发送',
          }),
        );
        expect(result['message'], contains('必要'));
        service.timeout = service.unavailable = false;
        final next = await consult(followUp, {
          'action': 'clarify',
          'comment': '日常生活支出主要用在什么地方？',
        });
        expect(next['source'], contains('AI 辅助'));
        final limits = service.sent.last['constraints'];
        expect(limits['protected']['shopping'], 'all');
        expect(limits['keep'], ['外卖']);
        expect(limits['goal'], isNull);
        await chat.run(a, question: '下月想省100元');
        expect(chat.records(a).last['message'], isNot(contains('购物控制在')));
      });
    }

    test('拒绝记账与比价不依赖上轮标签，允许说明无需比价，拒绝变相操作和无依据判断', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      await consult('不想额外记账，也没时间比价', {
        'action': 'clarify',
        'comment': '不用比价，看看其他开支好吗？',
      });
      expect(
        service.sent.last['constraints']['rejected'],
        containsAll(['track', 'price']),
      );
      expect(chat.records(a).last['source'], contains('AI 辅助'));
      for (final text in [
        '下次下单选更便宜的。',
        '每笔记下实付金额。',
        '同店套餐哪个实付更低就选哪个。',
        '这笔购物不是日常必需。',
        '把日常生活费先推迟。',
      ]) {
        final r = await consult(followUp, {
          'action': 'clarify',
          'comment': text,
        });
        expect(r['source'], contains('未通过校验'), reason: text);
      }
      await consult('现在可以比价了', {'action': 'clarify', 'comment': '想看看实付价吗？'});
      expect(service.sent.last['constraints']['rejected'], ['track']);
    });

    test('两笔同额购物先澄清日期，只扣除指定交易，改账后不复用', () async {
      await demo();
      final original = a.categories['购物消费']!.rows.single;
      await book.confirm(
        book.preview(
          file(
            '2026-11-28 15:00:00,商户消费,支出,420.00,支付成功,1000008,模拟购物',
            scope: '合成演示',
          ),
        ),
      );
      final id = book.rows.keys.singleWhere(
        (id) => book.rows[id]!.decision.purpose == Purpose.pending,
      );
      await book.review({
        id: const Decision(Purpose.expense, category: Category.shopping),
      });
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      a = chat.analyze(nov, null, true);
      expect(a.categories['购物消费']!.count, 2);
      await chat.run(a, question: necessary, manual: true, preview: approve);
      final r = chat.records(a).last;
      expect(r['message'], contains('几号'));
      expect(r['dialogue']['state']['facts']?.keys, isNull);
      expect(service.sent, isEmpty);
      await chat.run(a, question: '28号那笔', manual: true, preview: approve);
      expect(service.sent, isEmpty);
      expect(chat.records(a).last['dialogue']['state']['facts']?.keys, [id]);
      await consult(followUp, {
        'action': 'clarify',
        'comment': '其他购物的用途是什么？',
        'protect': ['购物消费'],
      });
      expect(service.sent.last['constraints']['protected']['shopping'], 'some');
      await chat.run(a, question: '外卖不动，下月想省100元');
      final trial = chat.records(a).last;
      expect(trial['message'], contains('320.00元'));
      expect(trial['message'], isNot(contains('740.00元')));
      expect(
        trial['dialogue']['state']['facts']?.keys,
        isNot(contains(original.id)),
      );
      await book.review({id: expense});
      a = chat.analyze(nov, null, true);
      await consult(followUp, {'action': 'clarify', 'comment': '还想看哪些消费？'});
      expect(service.sent.last['constraints'], isEmpty);
    });

    test('普通分析和新思路跨三轮与重开仍可继续，不消耗试算名额', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      for (final text in [
        '时间也有价值。',
        '可以先看看通勤和用餐的安排。',
        '不妨把常用物品集中放在门口，避免临时再买。',
        '不用强求再省。',
      ]) {
        final r = await consult('还有别的办法吗？', {'comment': text});
        expect(r['message'], text);
        expect(r['dialogue']['state']['shown'], isNull);
        expect(service.sent.last['constraints'], isEmpty);
      }
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      final r = await consult('换个思路', {'comment': '先考虑省下来的时间能用来做什么。'});
      expect(r['source'], contains('AI 辅助'));
      expect(service.sent.length, 5);
    });

    test('拒绝食堂时拦截违背条件的建议，超时和取消也不丢掉偏好', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      for (final mode in ['meal', 'other', 'tea', 'timeout', 'cancel']) {
        await chat.startNew(a);
        service.timeout = mode == 'timeout';
        service.replacement = {
          'action': 'review',
          'idea': mode == 'meal' ? 'meal' : 'other',
          'comment': mode == 'tea'
              ? '少喝奶茶也可以省钱。[tea.sum]。'
              : '建议换成食堂。[delivery.sum]。',
        };
        final before = service.sent.length;
        await chat.run(
          a,
          question: '主要是图方便，我平时比较忙，不太想去食堂，而且我也不想戒奶茶，你还有什么别的省钱建议吗？',
          manual: true,
          preview: (_, _) async => mode != 'cancel',
        );
        final r = chat.records(a).last;
        expect(service.sent.length, before + (mode == 'cancel' ? 0 : 1));
        expect(
          r['source'],
          contains(switch (mode) {
            'timeout' => '超时',
            'cancel' => '未发送',
            _ => '未通过校验',
          }),
        );
        expect(r['message'], isNot(matches('换成食堂|少喝奶茶|每单便宜')));
        expect(r['message'], contains('奶茶照旧'));
        expect(r['message'], contains('1380.00元'));
        expect(r['dialogue']['state']['rejected'], ['meal']);
        expect(r['dialogue']['state']['keep'], ['奶茶']);
        service.timeout = true;
        await chat.run(a, question: '下月想省60元', manual: true, preview: approve);
        expect(chat.records(a).last['message'], isNot(contains('换成食堂')));
        expect(chat.records(a).last['dialogue']['state']['keep'], ['奶茶']);
      }
    });

    test('换思路不等于永久拒绝，生活质量条件在新会话清空', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      service.replacement = {
        'action': 'review',
        'idea': 'price',
        'comment': '下单前比较实付价。[delivery.mean]。',
      };
      const first = '我不想降低生活质量，有什么省钱办法？';
      await chat.run(a, question: first, manual: true, preview: approve);
      const follow = '我觉得你这个建议不现实，还有别的办法吗？';
      service.replacement = {
        'action': 'review',
        'idea': 'pause',
        'comment': '不急用的先放进收藏夹。[shopping.sum]。',
      };
      await chat.run(a, question: follow, manual: true, preview: approve);
      expect(service.sent.last['constraints'], {'keepQuality': true});
      expect(jsonEncode(service.sent.last), isNot(contains(first)));
      expect(chat.records(a).last['message'], contains('收藏夹'));
      await chat.startNew(a);
      await chat.run(a, question: '帮我看看购物开销', manual: true, preview: approve);
      expect(service.sent.last['constraints'], isEmpty);
    });

    test('拒绝购物即使被识别为澄清也保留限制，剩余外卖的报价须确认', () async {
      await demo();
      chat = Conversation(book, service, syntheticDemo: true);
      await enable();
      Future<Map> ask(String q) async {
        await chat.run(a, question: q, manual: true, preview: approve);
        return chat.records(a).last;
      }

      for (final accept in [true, false]) {
        await chat.startNew(a);
        // "最多可以" sets a cap. The model may mistake it for "只允许".
        service.replacement = {'method': 'meal'};
        final first = await ask(
          '我下个月想省100块钱，但是奶茶我不想戒，最多可以把10次外卖换成食堂，你觉得我该怎么做？',
        );
        expect(first['message'], contains('108.00元'));
        expect(first['dialogue']['state']['method'], isNull);
        await ask('如果我最多只能换5次外卖，还有什么办法能省够100元吗？');
        service.replacement = {'action': 'clarify', 'comment': '你愿意从哪里找空间？'};
        final r = await ask('购物的钱我也不想减少，还有别的办法吗？');
        expect(r['message'], contains('还差 40.00元'));
        expect(r['message'], contains('15 次外卖'));
        expect(r['message'], contains('21.33元'));
        expect(r['message'], isNot(contains('380.00元')));
        expect(r['message'], endsWith('行吗？'));
        await demo();
        chat = Conversation(book, service, syntheticDemo: true);
        final next = await ask(accept ? '可以' : '不行');
        expect(service.sent, isEmpty);
        final c = next['dialogue']['state'];
        expect(c['keep'], containsAll(['购物消费', '奶茶']));
        expect(c['pendingShop'], isNull);
        expect(c['priceChoice'], accept);
        expect(c['limit'], 5);
        expect(
          next['message'],
          accept ? contains('100.05元') : isNot(contains('21.33元')),
        );
      }
    });

    test('保护项目不会被备选方案放宽，不串到普通账本或新会话', () async {
      await demo();
      await enable();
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
        'comment': '[shopping]。先分清临时起意和确实要买的东西。',
      };
      await chat.run(a, question: q, manual: true, preview: approve);
      final first = chat.records(a).last;
      expect(first['source'], '大肥鱼 · AI 辅助');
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

    testWidgets('T18 必要购物在下一轮预览可见，不发送历史原话和交易标识', (t) async {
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
      await t.enterText(find.byType(TextField), followUp);
      await t.tap(find.byTooltip('发送问题'));
      await t.pumpAndSettle();
      expect(find.text('确认本次问题与汇总'), findsOneWidget);
      final remember = find.text('默认允许，下次不再询问');
      expect(
        t.widget<CheckboxListTile>(find.byType(CheckboxListTile)).value,
        isFalse,
      );
      await t.ensureVisible(remember);
      await t.pumpAndSettle();
      await t.tap(remember);
      await t.pumpAndSettle();
      expect(find.text('确认发送'), findsOneWidget);
      expect(find.textContaining('保留 · 外卖'), findsOneWidget);
      expect(find.textContaining('购物消费 · 本月记录全部保留'), findsOneWidget);
      final expand = find.text('查看完整发送内容');
      await t.ensureVisible(expand);
      await t.pumpAndSettle();
      await t.tap(expand);
      await t.pumpAndSettle();
      final preview = t.widget<Text>(find.textContaining('"protected"')).data!;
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
        isFalse,
      );
      await tap(remember);
      await tap(find.text('确认发送'));
      expect(service.sent, hasLength(1));
      expect(chat.remembered(a), true);
      service.replacement = {'comment': '外卖共999元。private-marker'};
      await t.enterText(find.byType(TextField), '那还有别的办法吗？');
      await tap(find.byTooltip('发送问题'));
      expect(service.sent, hasLength(2));
      expect(find.text('本地分析 · 回复未通过校验 · 数字无法核实'), findsOneWidget);
      expect(find.textContaining('private-marker'), findsNothing);
      service.replacement = null;
      expect(find.text('确认本次问题与汇总'), findsNothing);
      expect(find.text('查看本轮发送内容'), findsWidgets);
      await tap(find.byTooltip('分析与隐私'));
      expect(find.text('默认允许，不再询问'), findsOneWidget);
      await tap(find.text('AI 对话授权方式'));
      expect(find.text('每次发送前询问'), findsOneWidget);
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

    testWidgets('T11 合成演示入口按顺序提问，回查可比外卖并重开', (t) async {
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
      expect(find.text('合成账本 · 离线演示'), findsOneWidget);
      await t.binding.setSurfaceSize(const Size(920, 410));
      await t.pumpAndSettle();
      expect(find.textContaining('提问 1/4').hitTestable(), findsOneWidget);
      await t.binding.setSurfaceSize(const Size(360, 740));
      await t.pumpAndSettle();
      Future<void> tap(String label) async {
        final f = find.textContaining(label).first;
        await t.ensureVisible(f);
        await t.pumpAndSettle();
        await t.tap(f);
        await t.pumpAndSettle();
      }

      for (int i = 1; i <= 4; i++) {
        await tap('提问 $i/4');
      }
      expect(find.textContaining('试算完成'), findsOneWidget);
      expect(find.textContaining('预计少花 108.00元'), findsOneWidget);
      await tap('可比外卖 20 笔');
      expect(find.text('账单明细'), findsOneWidget);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      await t.drag(find.byType(ListView).first, const Offset(0, 700));
      await t.pumpAndSettle();
      await tap('开启新对话');
      expect(find.textContaining('提问 1/4'), findsOneWidget);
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
        await chat.run(a, type: PurposeOfRequest.brief);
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
      expect(book.report(nov, platform: wx).pending, isNotEmpty);
    });
    test('T09 深度分析、短评和复杂查询分开，问题原文不出站', () async {
      await enable();
      await chat.run(a, type: PurposeOfRequest.brief);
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
    testWidgets('T03/T09 已授权导入生成一次短评，重导不重复', (t) async {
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
        expect(service.sent.single['type'], 'brief');
        expect(book.archive.history, hasLength(1));
      }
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
      await tap(find.text('问问大肥鱼'));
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
      await tap(find.text('问问大肥鱼'));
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

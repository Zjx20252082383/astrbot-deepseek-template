import 'dart:async';
import 'dart:convert';
import 'dart:io' as io;

import 'package:cryptography/cryptography.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shihai_client/main_zhizhang_demo.dart' show seedNovember;
import 'package:shihai_client/zhizhang/analysis/engine.dart';
import 'package:shihai_client/zhizhang/conversation/client.dart';
import 'package:shihai_client/zhizhang/conversation/controller.dart';
import 'package:shihai_client/zhizhang/import/repository.dart';
import 'package:shihai_client/zhizhang/privacy/consent.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

import '../../tool/zhizhang_offline/real_replay.dart' show scenarios;

class Replay implements AnalysisClient {
  @override
  String recipient = '仅本机模拟';
  final sent = <Map>[];
  Object reply = '没看到值得削减的开销。';
  @override
  Future<Map<String, dynamic>> send(String body) async {
    final m = jsonDecode(body);
    sent.add(m);
    if (reply is Exception) throw reply;
    return {
      'request_id': m['request_id'],
      'version': m['version'],
      if (reply is String)
        'reply': reply
      else
        ...(reply as Map<String, dynamic>),
    };
  }
}

class FragmentReplay extends Replay implements StreamingAnalysisClient {
  @override
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active, {
    void Function(String)? onDelta,
  }) async {
    for (final ch in (reply as String).split('')) {
      if (active()) onDelta?.call(ch);
    }
    return send(body);
  }
}

class InterruptedReplay extends Replay implements StreamingAnalysisClient {
  @override
  Future<Map<String, dynamic>> sendWhileCurrent(
    String body,
    bool Function() active, {
    void Function(String)? onDelta,
  }) async {
    sent.add(jsonDecode(body));
    if (active()) onDelta?.call('未完成的试算');
    if (active()) onDelta?.call('还有半句');
    throw AnalysisFailure.upstream;
  }
}

const first = '你觉得我这个月哪些钱花得比较不合理？';
const second = '主要是图方便，我平时比较忙，不太想去食堂，而且我也不想戒奶茶，你还有什么别的省钱建议吗？';
const books = '那420元是我买学习资料花的钱，是必须要花的，不能省';
const utilities = '那300元是交的水电费，也是必须要花的钱。按照我前面说的这些情况，你觉得我还有哪些地方可以省钱？';
const more = '那还有别的办法吗？';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  sqfliteFfiInit();
  late io.Directory dir;
  late SecretKey key;
  late BillRepository book;
  late Replay api;
  late Conversation chat;
  late Analysis a;
  Future<void> open() async {
    book = await BillRepository.open(
      path: '${dir.path}/book.db',
      key: key,
      factory: databaseFactoryFfiNoIsolate,
    );
    await seedNovember(book);
    chat = Conversation(book, api, syntheticDemo: true);
    a = chat.analyze(DateTime.utc(2026, 11), null, true);
  }

  setUp(() async {
    dir = await io.Directory.systemTemp.createTemp('dialogue-');
    key = await AesGcm.with256bits().newSecretKey();
    api = Replay();
    await open();
    await chat.configure(Consent(enabled: true, recipient: api.recipient));
  });
  tearDown(() async {
    await book.close();
    await dir.delete(recursive: true);
  });
  Future<Map> ask(String q, Object reply, {bool cancel = false}) async {
    api.reply = reply;
    String? shown;
    final n = api.sent.length;
    await chat.run(
      a,
      manual: true,
      question: q,
      preview: (who, b) async {
        expect(who, api.recipient);
        shown = b;
        return !cancel;
      },
    );
    expect(api.sent.length, n + (cancel ? 0 : 1), reason: q);
    if (!cancel) {
      final request = api.sent.last;
      expect(jsonEncode(request), shown);
      expect(request['question'], q);
      expect(request.containsKey('rows'), isFalse);
      for (final id in book.rows.keys) {
        expect(shown, isNot(contains(id)));
      }
    }
    final record = chat.records(a).last;
    expect(record['question'], q);
    return record;
  }

  test('旧服务的分片工具标记不闪现、不入回复，普通比较符和前后文保留', () async {
    api = FragmentReplay();
    chat = Conversation(book, api, syntheticDemo: true);
    a = chat.analyze(DateTime.utc(2026, 11), null, true);
    api.reply = '3 < 5。<｜｜DSML｜｜tool_calls>参数</｜｜DSML｜｜tool_calls>继续。';
    final shown = <String>[];
    await chat.run(
      a,
      manual: true,
      question: first,
      preview: (_, _) async => true,
      onProgress: () => shown.add(chat.partialReply),
    );
    expect(shown.last, '3 < 5。');
    expect(shown.every((s) => '3 < 5。'.startsWith(s)), isTrue);
    expect(chat.records(a).last['message'], '3 < 5。继续。');
    await ask(second, '当然。');
    expect(api.sent.last['context'].single['reply'], '3 < 5。继续。');
  });

  test('流式回答中断或撤销后丢弃半句，重试不带残缺历史', () async {
    api = InterruptedReplay();
    chat = Conversation(book, api, syntheticDemo: true);
    a = chat.analyze(DateTime.utc(2026, 11), null, true);
    final visible = <String>[];
    for (final invalidate in [false, true]) {
      await chat.run(
        a,
        manual: true,
        question: first,
        preview: (_, _) async => true,
        onProgress: () {
          visible.add(chat.partialReply);
          if (invalidate) chat.invalidate();
        },
      );
      expect(chat.partialReply, isEmpty);
      expect(chat.waiting, isFalse);
      expect(jsonEncode(chat.records(a)), isNot(contains('未完成的试算')));
    }
    expect(visible, ['未完成的试算', '未完成的试算还有半句', '未完成的试算']);
    expect(api.sent.last['context'], isEmpty);
  });

  test('原43回合离线检查：预览、原话、同会话上下文、重开与原样展示', () async {
    int turns = 0;
    for (final scenario in scenarios.entries) {
      await chat.startNew(a);
      final context = <Map<String, String>>[];
      for (final question in scenario.value) {
        if (question == '@reopen') {
          await book.close();
          await open();
          continue;
        }
        turns++;
        if (question == '只看数字') {
          final count = api.sent.length;
          await chat.run(a, manual: true, question: question);
          expect(api.sent.length, count);
          continue;
        }
        final answer = '第$turns轮。你可以从自己最看重的体验出发。';
        final result = await ask(question, {'reply': answer});
        expect(result['source'], '小满 · AI 辅助');
        expect(result['message'], answer);
        final data = api.sent.last;
        expect(data['context'], context);
        expect((data['constraints'] as Map).keys, isNot(contains('method')));
        expect(data['metrics'], isNotEmpty);
        context.add({'question': question, 'reply': answer});
      }
    }
    expect(turns, 43);
    expect(api.sent, hasLength(42));
  });

  test('自由回答支持长文、标点、数字和新思路，未获准的内容不得进入上下文', () async {
    await ask('这句我决定不发送', '本地', cancel: true);
    final question = "AA 后这两块怎么想？🙂\n${'我还想聊聊这个。' * 45}";
    final reply = "外卖20笔合计480元。购物共420元。\n${'周末一起吃一顿也有社交价值。' * 90}";
    final result = await ask(question, {'reply': reply});
    expect(api.sent.last['context'], isEmpty);
    expect(result['message'], reply);
    expect(result['refs'], isNotEmpty);
    await ask('有没有新的角度？', {'reply': '整体上看不算浪费。'});
    expect(api.sent.last['context'], [
      {'question': question, 'reply': reply},
    ]);
    await chat.startNew(a);
    await ask('可以', {'reply': '你想接着聊哪件事？'});
    expect(api.sent.last['context'], isEmpty);
  });

  test('试算、占比、否定、金额和日常词汇原样展示并进入下一轮', () async {
    final history = <Map<String, String>>[];
    for (final text in [
      '最多换10次：外卖 10.00 笔，食堂 20.00 笔。',
      '外卖换食堂 5 次。',
      '换满 10 次，总支出约 1320.00 元。',
      '这样总支出约 1340.00 元。',
      '换后总支出 1320.00 元。',
      '试算后总开销约 1332.00 元。',
      '学习资料和生活合计720元，占总支出50.00%。',
      '外卖占餐饮美食约66.67%。',
      '外卖均价24元变食堂12元。',
      '我不建议你换食堂，也不劝你戒奶茶。',
      '水电、话费，银行卡活动，1440.00 元，420 + 300。',
    ]) {
      final result = await ask(second, text);
      expect(result['message'], text);
      expect(api.sent.last['context'], history);
      expect(api.sent.last['constraints'], isEmpty);
      history.add({'question': second, 'reply': text});
    }
    await book.close();
    await open();
    await ask('那1340.00元呢？', '可以继续算。');
    expect(api.sent.last['context'], history);
  });

  test('旧版曾经回退的回答按屏幕所见续接，取消的提问保持本地', () async {
    await book.archive.save({
      'type': 'follow_up',
      'scope': a.scope,
      'version': a.now.version,
      'months': [a.now.month.toIso8601String()],
      'question': books,
      'message': '学习资料 420 元按必要支出保留。',
      'sent': {'recipient': api.recipient, 'body': '{}'},
      'diagnostic': {'stage': 'client', 'reason': 'amount'},
    }, () => true);
    await ask('不要发这句', '取消', cancel: true);
    await ask(more, '还可以看看其他支出。');
    expect(api.sent.last['context'], [
      {'question': books, 'reply': '学习资料 420 元按必要支出保留。'},
    ]);
  });

  test('模型只能返回文字，回答和额外字段不会修改账单或自动执行操作', () async {
    final version = book.version;
    final result = await ask('能调整预算吗？', {
      'reply': '可以讨论这个预算。',
      'goal': 100,
      'action': 'save',
    });
    expect(result['message'], '可以讨论这个预算。');
    expect(result['trialGoal'], isNull);
    expect(result['dialogue'], isNull);
    expect(book.version, version);
    expect(a.current.amount, 144000);
  });

  test('服务失败显示真实错误，不用本地方案顶替或污染历史', () async {
    await ask(books, '这笔学习资料先保留。');
    final result = await ask(utilities, AnalysisFailure.upstream);
    expect(result['message'], AnalysisFailure.upstream.label);
    expect(result['diagnostic']['stage'], 'error');
    await ask(more, '继续聊。');
    expect(api.sent.last['context'], [
      {'question': books, 'reply': '这笔学习资料先保留。'},
    ]);
  });

  Map getState() => chat.records(a).last['dialogue']['state'];
  Future<String> local(String q) async {
    await chat.run(a, question: q);
    return chat.records(a).last['message'];
  }

  test('区分换餐上限、自然用语和未核实的消费次数', () async {
    await ask('下个月想省一百元，奶茶不动。', '可以在顺路时去食堂。');
    final r = await ask('只把外卖换成食堂，最多换十次', '十次以内就能接近目标。');
    expect(r['message'], contains('十次以内'));
    final natural = await ask('我该怎么做？', '按上限换十次就能接近目标。顺路去食堂吃一顿。');
    expect(natural['message'], contains('顺路去食堂吃一顿'));
    expect(api.sent.last['context'], hasLength(2));
  });

  test('自然建议中的一次、一顿不是消费笔数，拒绝无需再强调', () async {
    final r = await ask(first, '下次可以试试食堂多带一顿，少凑一次单。');
    expect(r['message'], contains('少凑一次单'));
    final later = await ask('不想比价，也不想记账，有其他办法吗？', '不急用的先放一放，不用记录或比价。');
    expect(later['message'], contains('不用记录或比价'));
  });

  test('只看数字后明确询问建议，恢复预览和 AI 分析', () async {
    await local('只看数字');
    await local('下月日常开销想少 100 元，奶茶不动。');
    await local('只把外卖换成食堂，最多换 10 次。');
    expect(api.sent, isEmpty);
    final r = await ask('如果我最多只能换5次外卖，还有什么办法能省够100元吗？', '购物先看是否急用。');
    expect(r['message'], contains('购物先看是否急用'));
    expect(r['message'], '购物先看是否急用。');
    expect(api.sent.last['question'], contains('还有什么办法'));
  });

  test('区分复述拒绝与建议，已知资料用途仍能询问其他类别', () async {
    await ask(first, '这两块占比较高。');
    final reply = await ask(second, '你说不去食堂，可以先看看购物是不是必需品。');
    expect(reply['message'], contains('你说不去食堂'));
    await ask(books, '学习资料保留。');
    final living = await ask(more, '日常生活那笔具体花在哪儿？');
    expect(living['message'], contains('日常生活那笔'));
    expect(api.sent.last['context'].last['question'], books);
  });

  test('同一轮两种用途和一笔部分必要，保护取并集，停止试算不影响条件', () async {
    await local('420元是教材必须花，300元是水电费必须花');
    expect(getState()['facts'].length, 2);
    expect(await local(more), contains('720.00元'));
    await local('420元那笔解除保护');
    expect(getState()['facts'].length, 1);
    await local('420元购物里只有200元是必要的');
    expect(await local(more), contains('940.00元'));
    expect(await local('外卖不动，下月省100元'), contains('120.00元'));
    await local('停止试算');
    expect(getState()['goal'], isNull);
    expect(getState()['facts'].length, 2);
    await local('购物不能动');
    expect(await local(more), contains('240.00元'));
    await local('购物可以调整了');
    expect(await local(more), contains('460.00元'));
  });

  test('同额跨类先澄清，对应日期和净承担，错误月份不改变状态', () async {
    a = chat.analyze(a.now.month, null, false);
    expect(await local('那300元是必须花的'), contains('几号'));
    expect(getState()['pending']['ids'], hasLength(2));
    expect(await local('生活缴费那笔'), contains('300.00元'));
    expect(
      getState()['facts'].keys.single,
      a.categories['日常生活']!.rows.single.id,
    );
    await local('聚餐60元是必要支出');
    expect(getState()['facts'].length, 2);
    await local('10月那420元是必需品');
    await local('我下课晚');
    expect(getState()['facts'].length, 2);
    expect(getState()['keep'], isNull);
    expect(getState()['rejected'], isNull);
  });

  test('保留项目和行为分开撤销，周末例外不得放宽工作日', () async {
    await local('外卖的钱我愿意花，不想比价，不想去食堂');
    expect(getState()['keep'], ['外卖']);
    await local('外卖也许可以调整了');
    expect(getState()['keep'], ['外卖']);
    await local('外卖可以调整了');
    expect(getState()['keep'], isNull);
    expect(getState()['rejected'], containsAll(['meal', 'price']));
    await local('周末可以去食堂');
    expect(getState()['exceptions'], {'meal': '周末'});
    await local('现在可以去食堂了');
    expect(getState()['rejected'], ['price']);
    await local('现在可以比价了');
    expect(getState()['rejected'], isNull);
  });

  test('同条件试算改述解释回看不增名额，目标改变独立计数', () async {
    await local('下月省100元，最多换10次');
    await local('为什么这样算？');
    await local('下个月想少花一百元');
    expect(getState()['shown'], ['meal']);
    await local('换一个');
    expect(getState()['shown'], ['meal', 'shop']);
    await local('目标改为80元');
    expect(getState()['shown'], ['meal']);
    await local('目标改为100元');
    expect(getState()['shown'], ['meal', 'shop']);
    await ask(more, '也可以先不调整。');
    expect(chat.records(a).last['dialogue'], isNull);
    expect(api.sent.length, 1);
  });

  test('旧记录迁移仅保留可靠条件，原会话可回看，新会话不继承', () async {
    final id = a.categories['购物消费']!.rows.single.id;
    await book.archive.save({
      'type': 'follow_up',
      'scope': a.scope,
      'version': a.now.version,
      'months': [a.now.month.toIso8601String()],
      'question': '旧问题',
      'message': '旧回答',
      'plan': {
        'essentialIds': [id],
        'keep': ['奶茶'],
        'refused': ['track'],
        'rejected': ['meal', 'track'],
        'shownIdeas': ['meal', 'track', 'other'],
      },
    }, () => true);
    await ask(more, '有些开销值得保留。');
    expect(api.sent.last['context'], isEmpty);
    expect(jsonEncode(api.sent.last), isNot(contains('旧问题')));
    await chat.startNew(a);
    await ask(first, '[total]。');
    expect(api.sent.last['constraints'], isEmpty);
    expect(chat.records(a).first['message'], '旧回答');
  });

  for (final scenario in ['直接升级', '已取消预览', '后来同意比价', '只在周末同意']) {
    test('旧会话恢复明确拒绝，不引用推断或已撤销限制 · $scenario', () async {
      Future<void> save(String q, Map<String, dynamic> fields) =>
          book.archive.save({
            'type': 'follow_up',
            'scope': a.scope,
            'version': a.now.version,
            'months': [a.now.month.toIso8601String()],
            'question': q,
            'message': '如果可以比价，我会再问。',
            ...fields,
          }, () => true);
      const noPrice = '我平时比较忙，不想每次点外卖都花时间比价，感觉太麻烦了，还有其他的省钱办法吗？';
      await save(noPrice, {
        'source': '本地分析 · 服务端回复未通过校验',
        'plan': {
          'rejected': ['price', 'pause'],
        },
      });
      final id = a.categories['购物消费']!.rows.single.id;
      await save('外卖我暂时也不想调整，而且我不想额外花时间记账，你还有其他的省钱建议吗？', {
        'plan': {
          'essentialIds': [id],
          'keep': ['奶茶', '外卖'],
          'refused': ['meal', 'track'],
          'rejected': ['meal', 'track', 'price', 'pause'],
        },
      });
      if (scenario != '直接升级') {
        await save(
          switch (scenario) {
            '后来同意比价' => '现在可以比价了',
            '只在周末同意' => '周末可以比价',
            _ => utilities,
          },
          {
            'source': '本地分析 · 未发送',
            'dialogue': {
              'schema': 2,
              'state': {
                'keep': ['奶茶', '外卖'],
                'rejected': ['meal', 'track'],
                'facts': {
                  id: {'cents': 42000, 'label': '购物消费'},
                },
              },
            },
          },
        );
      }
      await book.close();
      await open();
      await local(utilities);
      final c = getState();
      expect(c['facts'], hasLength(2));
      expect(
        c['rejected'],
        unorderedEquals(['meal', 'track', if (scenario != '后来同意比价') 'price']),
      );
      expect(c['exceptions'], scenario == '只在周末同意' ? {'price': '周末'} : null);
      expect(jsonEncode(api.sent), isNot(contains(noPrice)));
      await local('现在可以比价了');
      expect(getState()['rejected'], isNot(contains('price')));
    });
  }

  test('T18 逐次与记住、重开、新会话、撤权、敏感信息和明细', () async {
    int previews = 0;
    Future<void> request(SendChoice decision, {String q = more}) async {
      await chat.run(
        a,
        manual: true,
        question: q,
        choose: (who, body) async {
          previews++;
          expect(who, api.recipient);
          expect(jsonDecode(body)['question'], q);
          return decision;
        },
      );
    }

    expect(chat.remembered(a), false);
    await request(SendChoice.cancel);
    expect(api.sent, isEmpty);
    expect(chat.remembered(a), false);
    await request(SendChoice.once);
    await request(SendChoice.once);
    await request(SendChoice.remember);
    expect(previews, 4);
    expect(chat.remembered(a), true);
    expect(book.archive.settings.containsKey('consult_permission'), false);
    await book.close();
    await open();
    await chat.startNew(a);
    await request(SendChoice.cancel, q: first);
    expect(previews, 4);
    expect(api.sent.length, 4);
    expect(chat.records(a).last['sent']['body'], jsonEncode(api.sent.last));
    expect(chat.remembered(chat.analyze(a.now.month, null, false)), false);
    await request(SendChoice.remember, q: '水电、话费加起来是1340.00元吗？');
    await chat.run(
      a,
      question: '外卖花了多少？',
      manual: true,
      details: true,
      preview: (_, body) async {
        previews++;
        expect(jsonDecode(body)['rows'], isNotEmpty);
        return false;
      },
    );
    expect(previews, 5);
    expect(api.sent.length, 5);
    await chat.configure(
      Consent(enabled: true, recipient: api.recipient),
      remember: false,
    );
    await request(SendChoice.cancel);
    expect(previews, 6);
    await chat.configure(
      Consent(enabled: true, recipient: api.recipient),
      remember: true,
      scope: a,
    );
    expect(chat.remembered(a), false);
    api.recipient = '变更服务和保留政策';
    expect(chat.remembered(a), false);
    await request(SendChoice.remember);
    expect(api.sent.length, 5);
    await chat.configure(Consent(recipient: api.recipient));
    await chat.configure(Consent(enabled: true, recipient: api.recipient));
    expect(chat.remembered(a), false);
    await request(SendChoice.cancel);
    expect(previews, 7);
  });

  test('诊断区分协议、超时和结构错误，不重试，不含原始输入', () async {
    for (final (reply, code) in <(Object, String)>[
      (<String, dynamic>{'version': -1, 'comment': '已保存。'}, 'protocol'),
      (TimeoutException('private-marker'), 'timeout'),
      (AnalysisFailure.structure, 'structure'),
      (AnalysisFailure.modelFormat, 'modelFormat'),
      (AnalysisFailure.upstream, 'upstream'),
      (<String, dynamic>{'parts': []}, 'structure'),
    ]) {
      final r = await ask(first, reply);
      expect(r['diagnostic']['reason'], code);
      expect(
        jsonEncode(r['diagnostic']),
        isNot(matches('private-marker|不合理|已保存')),
      );
    }
    expect(api.sent.length, 6);
  });

  test('切换账本、过期实例、同库并发和恢复副本不复用授权', () async {
    await chat.configure(
      Consent(enabled: true, recipient: api.recipient),
      remember: true,
      scope: a,
    );
    await chat.run(
      a,
      question: first,
      manual: true,
      choose: (_, _) async => SendChoice.remember,
    );
    api.sent.clear();
    final old = a;
    await book.close();
    for (final suffix in ['', '.analysis']) {
      await io.File('${dir.path}/book.db$suffix')
          .copy('${dir.path}/copy.db$suffix');
    }
    final copy = await BillRepository.open(
      path: '${dir.path}/copy.db',
      key: key,
      factory: databaseFactoryFfiNoIsolate,
    );
    try {
      final another = Conversation(copy, api, syntheticDemo: true);
      final sameVersion = another.analyze(old.now.month, null, true);
      expect(sameVersion.now.version, old.now.version);
      expect(another.remembered(sameVersion), false);
      await another.run(
        old,
        manual: true,
        question: first,
        preview: (_, _) async => true,
      );
      expect(api.sent, isEmpty);
      expect(another.records(old), isEmpty);
    } finally {
      await copy.close();
    }
    await open();
    expect(chat.remembered(a), true);
    await chat.run(old, question: first, manual: true);
    expect(api.sent, isEmpty);
    final second = Conversation(book, api, syntheticDemo: true);
    await chat.configure(
      Consent(enabled: true, recipient: api.recipient),
      remember: false,
    );
    await chat.run(
      a,
      manual: true,
      question: first,
      choose: (_, _) async {
        await second.startNew(a);
        return SendChoice.remember;
      },
    );
    expect(chat.records(a).last['type'], 'new_chat');
    expect(chat.remembered(a), false);
    expect(api.sent, isEmpty);
    await chat.configure(
      Consent(enabled: true, recipient: api.recipient),
      remember: true,
      scope: a,
    );
    await book.confirmRemoval(book.previewClearLedger());
    expect(chat.remembered(a), false);
    expect(book.archive.settings, isEmpty);
    expect(book.archive.history, isEmpty);
  });

  test('只看数字、否定、明确更正和部分放宽不造成重复扣减', () async {
    await local('我不是不想去食堂，今天下课晚');
    await local('如果我不想比价怎么办？');
    expect(getState()['rejected'], isNull);
    await local('420元那笔是必要的');
    await local('420元这笔只保留200元，其余可以调整');
    expect(getState()['facts'].values.single['cents'], 20000);
    await local('外卖先别动，外卖可以调整了');
    expect(getState()['keep'], ['外卖']);
    final localAmount = await local('还有哪些开销？');
    expect(localAmount, contains('760.00元'));
    final answer = await ask('只看数字，还有哪些开销？', {'reply': '760元'});
    expect(api.sent.last['voice'], 'numbers');
    expect(answer['message'], '760元');
    expect(chat.remembered(a), isFalse);
  });

  test('改口说明用途不能解除已有必要支出，已答用途不再反复追问', () async {
    await local(books);
    await local('说错了，420元是教材');
    expect(getState()['facts'].values.single['label'], '教材');
    expect(getState()['facts'].values.single['cents'], 42000);
  });

  test('本地试算金额精确到分', () async {
    await local('那420元购物中只有200.50元是必要的');
    await local('外卖不动，下月省100.25元');
    expect(getState()['goal'], 10025);
    expect(chat.records(a).last['message'], contains('119.25元'));
    await local('我不想省200元');
    expect(getState()['goal'], 10025);
  });

  test('八类与两个项目的显式保护、模糊改口、追问和解除', () async {
    for (final subject in [
      '购物消费',
      '日常生活',
      '学习教育',
      '餐饮美食',
      '交通出行',
      '休闲娱乐',
      '人情社交',
      '其他',
      '聚餐',
      '食堂',
    ]) {
      await chat.startNew(a);
      await local('$subject先别动');
      await local('$subject也许可以调整了');
      final reply = await ask('能帮我分析一下$subject的价值吗？', '先考虑实际需要和时间成本。');
      expect(api.sent.last['constraints'], isEmpty);
      expect(reply['message'], contains('时间成本'));
      await local('现在可以调整$subject了');
      expect(getState()['keep'], isNull);
    }
  });

  // Each row is a fresh conversation. The second turn deliberately omits
  // the subject of the first. Verify both the rendered answer and the wire.
  const variants = <String, List<String>>{
    'price': [
      '我没时间比价',
      '不想比价',
      '不愿意比较价格',
      '别让我比价',
      '不要再比价',
      '没有精力比价',
      '比价太麻烦',
      '不考虑对比价格',
      '我没空比价',
      '拒绝比价',
    ],
    'track': [
      '不想记账',
      '我不想额外记账',
      '没时间记账',
      '不用了，我不愿意记账',
      '我不打算记帐',
      '我没空手动记账',
      '不要让我记录',
      '别让我记每笔',
      '记录太累，不要记账',
      '记账就算了',
    ],
    'meal': [
      '我不太想去食堂',
      '食堂太远',
      '食堂不方便',
      '我不想换餐',
      '我没空去食堂',
      '不要换成食堂',
      '我不愿意改吃食堂',
      '不想经常去食堂',
      '没时间去食堂',
      '不考虑去食堂',
    ],
    '外卖': [
      '保留外卖',
      '外卖的钱我愿意花',
      '外卖先别动',
      '我不想调整外卖',
      '外卖暂时不动',
      '外卖不能动',
      '外卖照旧',
      '外卖我不想动',
      '先别动外卖',
      '外卖这方面我暂时不想调整了',
    ],
    '奶茶': [
      '保留奶茶',
      '奶茶先别动',
      '我不想戒奶茶',
      '奶茶不动',
      '奶茶照旧',
      '奶茶也不能动',
      '奶茶的钱我愿意花',
      '我不想少喝奶茶',
      '奶茶预算不动',
      '不要调整奶茶',
    ],
  };
  const questions = [
    '换个思路吧',
    '你怎么看呢？',
    '还有其他建议吗？',
    '我想听听其他可能性',
    '不妨再聊聊',
    '给我一个不同的视角',
    '能换个角度想想吗？',
    '能说说理由吗？',
    '你会怎么权衡？',
    '那我下一步怎么办？',
  ];
  for (final entry in variants.entries) {
    for (final (i, q) in entry.value.indexed) {
      test('连续表达 · $q', () async {
        const reply = '不妨先看时间成本。';
        await ask(q, reply);
        final result = await ask(questions[i], '接着刚才的想法聊。');
        expect(api.sent.last['context'], [
          {'question': q, 'reply': reply},
        ]);
        expect(result['message'], '接着刚才的想法聊。');
      });
    }
  }
}

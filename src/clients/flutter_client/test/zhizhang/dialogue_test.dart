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
        'comment': reply
      else
        ...(reply as Map<String, dynamic>),
    };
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

  Future<void> begin() async {
    final r = await ask(first, '外卖占的比重值得看看。[delivery.sum]。[swap.5]。');
    expect(api.sent.last['constraints'], isEmpty);
    expect(r['message'], contains('60.00元'));
    expect(r['refs'], isNotEmpty);
    final s = await ask(second, '忙的时候，方便本身就有价值。奶茶也留着。');
    expect(s['message'], contains('方便'));
    expect(api.sent.last['constraints']['rejected'], contains('meal'));
    expect(api.sent.last['constraints']['keep'], contains('奶茶'));
  }

  test('连续六轮服务拒绝后仍能回答水电费与剩余分解', () async {
    api.reply = AnalysisFailure.validation;
    for (final q in [
      first,
      second,
      '我平时比较忙，不想每次点外卖都花时间比价，感觉太麻烦了，还有其他的省钱办法吗？',
      books,
      '外卖我暂时也不想调整，而且我不想额外花时间记账，你还有其他的省钱建议吗？',
      utilities,
    ]) {
      await chat.run(
        a,
        question: q,
        manual: true,
        preview: (_, _) async => true,
      );
    }
    final answer = chat.records(a).last;
    expect(answer['message'], contains('水电费'));
    expect(answer['message'], contains('180.00元'));
  });
  for (final mode in ['正常', '服务拒绝', '取消']) {
    test('12月23日八轮回放 · 第六轮$mode', () async {
      await begin();
      await ask('我没时间比价，还有别的办法吗？', '不用再比价。');
      await ask('我平时已经很忙了，不想额外记账，也不想比价，有没有更省事的办法？', '可以先不折腾。');
      await ask(
        '外卖这方面我暂时不想调整了，你看看我其他方面的消费，有没有什么可以节省的地方？',
        '[shopping.sum]。主要买了什么？',
      );
      final sixth = await ask(
        books,
        mode == '服务拒绝' ? AnalysisFailure.validation : '学习资料按必要支出保留。',
        cancel: mode == '取消',
      );
      expect(sixth['message'], contains('必要'));
      expect(
        sixth['source'],
        contains(
          mode == '正常'
              ? 'AI 辅助'
              : mode == '取消'
              ? '未发送'
              : '服务端',
        ),
      );
      final seventh = await ask('那你觉得我还有哪些开支可以调整？', '推迟购买学习资料。');
      expect(seventh['message'], isNot(contains('推迟')));
      final limits = api.sent.last['constraints'];
      expect(limits['keep'], containsAll(['奶茶', '外卖']));
      expect(limits['keep'], isNot(contains('购物消费')));
      expect(limits['protected'], {'shopping': 'all'});
      final eighth = await ask(
        '购物不能动，外卖也不能动，还有其他省钱办法吗？',
        '记下每笔实付，月底再对照同店套餐价格。',
      );
      expect(api.sent.last['constraints']['keep'], contains('购物消费'));
      expect(eighth['message'], isNot(matches('记下|对照|比价')));
    });
  }

  for (final mode in ['正常', '服务拒绝', '超时', '取消', '错误引用', '违规建议', '只确认旧事实']) {
    test('12月24日六轮和两次追问 · $mode', () async {
      await begin();
      final third = await ask(
        '我平时比较忙，不想每次点外卖都花时间比价，感觉太麻烦了，还有其他的省钱办法吗？',
        mode == '服务拒绝'
            ? AnalysisFailure.validation
            : '不用再比价。[shopping.sum]。这笔是买什么的？',
      );
      expect(third['source'], contains(mode == '服务拒绝' ? '服务端' : 'AI 辅助'));
      await ask(books, '学习资料保留。');
      expect(api.sent.last['constraints']['rejected'], contains('price'));
      await ask('外卖我暂时也不想调整，而且我不想额外花时间记账，你还有其他的省钱建议吗？', '[living.sum]。主要用在哪儿？');
      final last = await ask(utilities, switch (mode) {
        '服务拒绝' => AnalysisFailure.validation,
        '超时' => TimeoutException('private-marker'),
        '错误引用' => '建议调整[missing.sum]。',
        '违规建议' => '削减水电费，推迟购买学习资料。',
        '只确认旧事实' => '购物按必要支出保留。',
        _ => '水电费和学习资料都保留。其余开支也没有明显理由削减。[remaining]。',
      }, cancel: mode == '取消');
      expect(
        last['source'],
        contains(switch (mode) {
          '正常' => 'AI 辅助',
          '服务拒绝' => '服务端',
          '超时' => '超时',
          '取消' => '未发送',
          '只确认旧事实' => '本地',
          _ => '未通过校验',
        }),
      );
      for (final figure in ['180.00元', '120.00元', '60.00元']) {
        expect(last['message'], contains(figure), reason: mode);
      }
      expect(last['message'], contains('水电费'));
      expect(last['message'], isNot(matches('推迟|削减水电|private-marker|买什么|用在哪')));
      expect(a.current.amount, 144000);
      for (final reopen in [false, true]) {
        if (reopen) {
          await book.close();
          await open();
        }
        final r = await ask(more, {
          'parts': [
            {'text': '[remaining]。'},
            {
              'text': '食堂是日常吃饭，聚餐也未必多余，没必要硬省。',
              'depends': [0],
            },
          ],
        });
        final c = api.sent.last['constraints'];
        expect(c['protected'], {'shopping': 'all', 'living': 'all'});
        expect(c['keep'], containsAll(['外卖', '奶茶']));
        expect(c['rejected'], containsAll(['meal', 'track', 'price']));
        expect(jsonEncode(api.sent.last), isNot(matches('学习资料|水电费|太麻烦|交易号')));
        expect(r['message'], contains('180.00元'));
        expect(r['message'], contains('食堂是日常吃饭'));
        expect(r['source'], contains('AI 辅助'));
      }
    });
  }

  Map getState() => chat.records(a).last['dialogue']['state'];
  Future<String> local(String q) async {
    await chat.run(a, question: q);
    return chat.records(a).last['message'];
  }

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
    final ok = await ask(more, {
      'parts': [
        {
          'text': '周末可以去食堂。',
          'when': '周末',
          'requires': ['meal'],
        },
      ],
    });
    expect(ok['source'], contains('AI 辅助'));
    expect(api.sent.last['constraints']['exceptions'], {'meal': '周末'});
    final bad = await ask(more, {
      'parts': [
        {
          'text': '工作日可以去食堂。',
          'when': '周末',
          'requires': ['meal'],
        },
      ],
    });
    expect(bad['diagnostic']['reason'], 'refusal');
    await local('现在可以去食堂了');
    expect(getState()['rejected'], ['price']);
    await local('现在可以比价了');
    expect(getState()['rejected'], isNull);
  });

  test('实机数字回退复验：金额在用途前后、剩余净额与逐项证据', () async {
    await local(second);
    await local(books);
    await local('外卖先别动，我不想比价，也不想记账');
    for (final text in [
      '这300元水电费和420元的购物都保留。剩下的180元是食堂120元和聚餐60元，没有明显的节省空间。',
      '300块钱是水电费，购物420元也不动。其余共180元，不能把这些全算成能省的钱。',
      '水电费300元是必要开支。食堂10笔共120元，聚餐自己承担60元。没有明显的节省空间。',
      '水电费保留。[remaining]。没必要为了省钱勉强自己。',
      '水电费照旧。食堂和聚餐合计180元，没有明显的节省空间。',
    ]) {
      final r = await ask(utilities, text);
      expect(r['diagnostic']['stage'], 'accepted', reason: text);
      expect(r['refs'], isNotEmpty);
      expect(r['message'], contains('水电费'));
    }
    for (final text in [
      '301元的水电费。',
      '420元水电费。',
      '水电费420元，购物300元。',
      '余下的180.01元是食堂和聚餐。',
      '还剩180元，都可以省。',
      '食堂10笔合计119元。',
      '聚餐60元，购物60元。',
      '外卖60元聚餐。',
      '可以省180元。',
      '少花300元水电费。',
      '没必要调整。购物4200元。',
      '剩下180元可以省下来。',
      '剩下180元，其中食堂119元。',
      '食堂和聚餐总共60元。',
      '餐饮美食和食堂合计840元。',
      '省300元水电费。',
    ]) {
      final r = await ask(more, text);
      expect(r['diagnostic']['stage'], 'client', reason: text);
      expect(r['message'], isNot(contains(text)));
    }
  });

  test('正文和依据列表中的统计引用解析一致，不能重复扣减或执行试算', () async {
    await local(books);
    await local('外卖和奶茶都不动，我不想比价，也不想记账');
    for (final refs in [
      ['living', 'shopping', 'remaining'],
      ['[living.sum]', 'shopping.sum', '[remaining]'],
      ['living.mean', 'shopping.share', 'remaining', 'total'],
    ]) {
      final r = await ask(utilities, {
        'parts': [
          {'text': '水电费和购物都留着。[remaining]。没有明显的节省空间。', 'refs': refs},
        ],
      });
      expect(r['diagnostic']['stage'], 'accepted', reason: refs.toString());
      expect(r['message'], contains('180.00元'));
      expect(r['message'], isNot(contains('[')));
      expect(r['refs'].map((e) => e['label']), containsAll(['日常生活', '购物消费']));
    }
    for (final bad in [
      '[missing.sum]',
      'living.fee',
      'living.sum]',
      '[swap.5]',
      'education',
      'private-marker',
    ]) {
      final r = await ask(more, {
        'parts': [
          {
            'text': '这里是有问题的内容。',
            'refs': [bad],
          },
          {
            'text': '这个结论也不能保留。',
            'depends': [0],
          },
          {'text': '先考虑自己的时间成本。'},
        ],
      });
      expect(r['message'], '先考虑自己的时间成本。');
      expect(r['diagnostic']['reason'], 'ref_list,dependency');
      expect(jsonEncode(r['diagnostic']), isNot(contains(bad)));
    }
  });

  test('所有段落均被拦截时保留各类脱敏原因', () async {
    final r = await ask(first, {
      'parts': [
        {
          'text': '错误的引用。',
          'refs': ['private-marker'],
        },
        {'text': '[food.unknown]'},
        {'text': '购物500元。'},
        {
          'text': '无效的建议。',
          'affects': ['private-marker'],
        },
      ],
    });
    expect(r['source'], contains('本地分析'));
    expect(r['diagnostic']['reason'], 'ref_list,ref_field,amount,ref_target');
    expect(jsonEncode(r), isNot(contains('private-marker')));
  });

  test('证据独立、金额与依赖、操作回执和未经证实的趋势', () async {
    final r = await ask('为什么有时候感觉开销不大？', {
      'parts': [
        {'text': '外卖共480元，聚餐60元。'},
        {'text': '购物480元。'},
        {
          'text': '因此购物不值。',
          'depends': [1],
        },
        {'text': '[missing.sum]。'},
        {'text': '我已经帮你保存计划。'},
        {'text': '你有视频会员订阅。'},
        {'text': '比上月多了。'},
        {
          'text': '小额多次也会累积。',
          'depends': [0],
        },
      ],
    });
    expect(r['message'], '外卖共480元，聚餐60元。\n小额多次也会累积。');
    expect(r['diagnostic']['stage'], 'partial');
    final codes = r['diagnostic']['reason'].split(',');
    expect(
      codes,
      containsAll(['amount', 'dependency', 'reference', 'receipt', 'fact']),
    );
    expect(jsonEncode(r['diagnostic']), isNot(matches('购物|开销|480元|保存计划')));
    for (final bad in [
      '[swap.5][discount.100]',
      '[swap.5][swap.6]',
      '外卖占50%',
      '外卖均价480元',
      '聚餐240元',
      '我帮你修改好了。',
    ]) {
      final x = await ask(more, bad);
      expect(x['diagnostic']['stage'], 'client', reason: bad);
    }
  });

  test('本轮引用原话后才合并拒绝条件，不接受模型自行放宽或虚构用户意愿', () async {
    final r = await ask('我不想花精力一家家挑便宜的，还有什么建议？', {
      'changes': [
        {'kind': 'reject', 'key': 'price', 'quote': '我不想花精力一家家挑便宜的'},
        {'kind': 'keep', 'key': '购物', 'quote': '购物别动'},
        {'kind': 'release', 'key': 'price', 'quote': '我不想花精力一家家挑便宜的'},
      ],
      'parts': [
        {
          'text': '逐家找出哪家实惠。',
          'requires': ['price'],
        },
      ],
    });
    expect(r['diagnostic']['reason'], 'refusal');
    await ask(more, '不用再比价。');
    expect(api.sent.last['constraints']['rejected'], ['price']);
    expect(api.sent.last['constraints']['keep'], isNull);
    expect(jsonEncode(api.sent.last), isNot(contains('挑便宜')));
  });

  test('上轮待说明对象消歧，单纯说明用途不自动变为必要支出', () async {
    a = chat.analyze(a.now.month, null, false);
    await ask(first, {'comment': '日常生活主要花在哪里？', 'askAbout': 'living'});
    await ask('那300元是用来交电费的', '明白了。');
    expect(
      getState()['facts'].keys.single,
      a.categories['日常生活']!.rows.single.id,
    );
    expect(getState()['facts'].values.single['cents'], 0);
    expect(api.sent.last['constraints']['protected'], isNull);
    expect(getState()['asked'], isNull);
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
    expect(getState()['shown'], ['meal', 'shop']);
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
    final c = api.sent.last['constraints'];
    expect(c['protected'], {'shopping': 'all'});
    expect(c['rejected'], ['track']);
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
      await ask(utilities, '暂时没看到值得削减的地方。');
      final c = api.sent.single['constraints'];
      expect(c['protected'], {'living': 'all', 'shopping': 'all'});
      expect(
        c['rejected'],
        unorderedEquals(['meal', 'track', if (scenario != '后来同意比价') 'price']),
      );
      expect(c['exceptions'], scenario == '只在周末同意' ? {'price': '周末'} : null);
      expect(jsonEncode(api.sent), isNot(contains(noPrice)));
      await local('现在可以比价了');
      await ask(more, '暂时没有。');
      expect(
        api.sent.last['constraints']['rejected'],
        isNot(contains('price')),
      );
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
    await request(SendChoice.remember, q: '我的手机号是138 1234 5678，有建议吗？');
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
    expect(api.sent.length, 4);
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
    expect(chat.remembered(a), true);
    api.recipient = '变更服务和保留政策';
    expect(chat.remembered(a), false);
    await request(SendChoice.remember);
    expect(api.sent.length, 4);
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
    await chat.run(
      a,
      question: '只看数字，还有哪些开销？',
      manual: true,
      choose: (_, _) async => SendChoice.remember,
    );
    expect(api.sent, isEmpty);
    expect(chat.records(a).last['message'], contains('760.00元'));
    expect(chat.remembered(a), isFalse);
  });

  test('改口说明用途不能解除已有必要支出，已答用途不再反复追问', () async {
    await local(books);
    await local('说错了，420元是教材');
    expect(getState()['facts'].values.single['label'], '教材');
    expect(getState()['facts'].values.single['cents'], 42000);
    final repeated = await ask(more, '购物主要买了什么？');
    expect(repeated['diagnostic']['reason'], 'known_purpose');
    final r = await ask(more, '[remaining]。这些都可以省。');
    expect(r['diagnostic']['reason'], 'amount');
    expect(r['message'], isNot(contains('这些都可以省')));
  });

  test('没有同意放宽时禁止按意愿猜测真实价格、之前月份或已执行操作', () async {
    await local('别动外卖');
    for (final text in [
      '已为你修改账单。',
      '建议省掉外卖。',
      '今天试试少点外卖。',
      '比上个月多了。',
      '你有健身会员。',
      '你已经创建计划。',
      '外卖花了500元。',
    ]) {
      final r = await ask(more, text);
      expect(r['diagnostic']['stage'], 'client', reason: text);
      expect(r['message'], isNot(contains(text)));
    }
    final good = await ask(more, '不必调整外卖，节约时间也很重要。');
    expect(good['source'], contains('AI 辅助'));
  });

  test('部分保护后只讨论剩余范围，精确到分，假设条件不自动变成事实', () async {
    await local('那420元购物中只有200.50元是必要的');
    final r = await ask(more, {
      'parts': [
        {
          'text': '如果确实有余地，可以调整其余非必需购物。',
          'affects': ['shopping'],
          'conditional': true,
        },
        {
          'text': '推迟整笔购物。',
          'affects': ['shopping'],
        },
        {'text': '[remaining]。'},
      ],
    });
    expect(api.sent.last['constraints']['protected'], {'shopping': 'some'});
    expect(r['message'], contains('219.50元'));
    expect(r['message'], contains('其余非必需购物'));
    expect(r['message'], isNot(contains('整笔购物')));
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
      expect(api.sent.last['constraints']['keep'], contains(subject));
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
        await local(q);
        final behavior = ['meal', 'price', 'track'].contains(entry.key);
        final text = const {
          'meal': '去食堂。',
          'price': '月底对照实付价格。',
          'track': '逐笔记下。',
          '外卖': '少点外卖。',
          '奶茶': '少喝奶茶。',
        }[entry.key]!;
        final result = await ask(questions[i], {
          'parts': [
            {'text': '不妨先看时间成本。'},
            {
              'text': text,
              if (behavior) 'requires': [entry.key],
              if (!behavior)
                'affects': [entry.key == '奶茶' ? 'tea' : 'delivery'],
            },
          ],
        });
        expect(
          api.sent.last['constraints'][behavior ? 'rejected' : 'keep'],
          contains(entry.key),
        );
        expect(result['message'], '不妨先看时间成本。');
        expect(result['diagnostic']['stage'], 'partial');
      });
    }
  }
}

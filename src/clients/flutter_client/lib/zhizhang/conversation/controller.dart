import 'dart:async';
import 'dart:convert';

import 'package:crypto/crypto.dart' show sha256;

import '../analysis/archive.dart';
import '../analysis/engine.dart';
import '../import/repository.dart';
import '../ledger.dart';
import '../privacy/consent.dart';
import 'client.dart';

part 'meal_estimate.dart';
part 'savings.dart';
part 'formal_plans.dart';
part 'consultation.dart';
part 'dialogue_state.dart';

class Answer {
  Answer(
    this.text,
    this.refs, {
    this.topic = 'all',
    this.group,
    this.previous,
    this.intent = 'summary',
    this.trialGoal,
  });
  final String text, topic, intent;
  final List<Evidence> refs;
  final Group? group, previous;
  final int? trialGoal;
}

// Standalone voice commands change this conversation's display preference.
({String question, Voice? voice}) parseTurn(String input) {
  final numbers = RegExp('(?:只看|只说|直接说|只要)数字');
  final calm = RegExp('别调侃我?|停止调侃|少调侃|别开玩笑');
  final voice = numbers.hasMatch(input)
      ? Voice.numbers
      : calm.hasMatch(input)
      ? Voice.calm
      : null;
  final text = input.replaceAll(numbers, '').replaceAll(calm, '');
  return (
    question: voice == null
        ? text.trim()
        : text.replaceAll(RegExp(r'^[\s，。！？、,.!?]+|[\s，。！？、,.!?]+$'), ''),
    voice: voice,
  );
}

class Conversation {
  Conversation(this.book, this.client, {this.syntheticDemo = false})
    : consent = Consent.load(
        book.archiveReady ? book.archive.settings : {},
        client?.recipient ?? '',
      );
  final BillRepository book;
  // A version number by itself is not a ledger identity.
  static final _owners = Expando<AnalysisArchive>();
  bool _owns(Analysis a) =>
      identical(_owners[a], book.archive) && book.archive.open;
  final AnalysisClient? client;
  String get name =>
      client is ProtectedClient ? (client as ProtectedClient).name : '小满';
  final bool syntheticDemo;
  Consent consent;
  int _epoch = 0;
  String topic = 'all';
  String? _contextScope;
  int? _contextVersion;
  String? _lastIntent;
  bool _sameScope(Analysis a) =>
      _contextScope == a.scope && _contextVersion == a.now.version;
  bool waiting = false;
  String partialReply = '';
  static final _demoAccount = sha256.convert(utf8.encode('合成演示')).toString();
  bool get _demoOnly =>
      syntheticDemo &&
      book.batches.isNotEmpty &&
      book.batches.values.every((b) => b.account == _demoAccount);
  bool get allowed =>
      book.archive.open &&
      book.archiveReady &&
      book.archive.settings['enabled'] == true &&
      book.archive.settings['recipient'] == consent.recipient &&
      client != null &&
      (!syntheticDemo || _demoOnly) &&
      consent.enabled &&
      consent.recipient.isNotEmpty &&
      client!.recipient == consent.recipient;
  void invalidate() {
    _epoch++;
    book.archive.beginTurn();
    waiting = false;
    partialReply = '';
    topic = 'all';
    _contextScope = null;
    _contextVersion = null;
    _lastIntent = null;
  }

  String _permissionScope(Analysis a) => jsonEncode([
    'consult/dialogue/v5',
    a.scope,
    a.now.version,
    syntheticDemo ? 'demo' : 'personal',
    consent.recipient,
  ]);
  bool remembered(Analysis a) =>
      _owns(a) &&
      book.version == a.now.version &&
      allowed &&
      book.archive.permits(_permissionScope(a));

  Future<void> configure(
    Consent next, {
    Analysis? scope,
    bool? remember,
  }) async {
    invalidate();
    final keepEnabled = next.enabled;
    final changed =
        next.recipient != consent.recipient ||
        book.archive.settings['recipient'] != next.recipient;
    consent.enabled = false;
    final epoch = _epoch;
    if (changed || !keepEnabled || remember == false) {
      await book.archive.authorize(null, book.version, () => true);
    }
    if (epoch != _epoch) return;
    next.enabled = keepEnabled;
    await book.archive.save(
      next.toMap(book.version),
      () => true,
      preferences: true,
    );
    if (epoch == _epoch) consent = next;
  }

  Future<void> clear() async {
    invalidate();
    await book.archive.clear();
  }

  Analysis analyze(DateTime month, Platform? platform, bool daily) {
    final pair = book.compare(month, platform: platform, goalCents: 0);
    final analysis = Analysis(
      pair,
      platform: platform,
      daily: daily,
      limit: consent.limit,
      minimum: consent.minimum,
      older: book.compare(
        pair.previous.month,
        platform: platform,
        goalCents: 0,
      ),
    );
    _owners[analysis] = book.archive;
    return analysis;
  }

  List<Map<String, dynamic>> records(Analysis a) =>
      book.archive.sameLedger(_owners[a]) && book.archiveReady
      ? book.archive.history.where((e) => e['scope'] == a.scope).toList()
      : [];

  // A boundary is written immediately, even if the app is closed before
  // the first new question. Reports never supply conversation context.
  Future<void> startNew(Analysis a) async {
    if (!_owns(a) || !book.archiveReady || book.version != a.now.version) {
      return;
    }
    invalidate();
    final epoch = _epoch;
    waiting = true;
    try {
      await book.archive.save(
        {
          'type': 'new_chat',
          'version': a.now.version,
          'scope': a.scope,
          'months': [a.now.month.toIso8601String()],
        },
        () =>
            epoch == _epoch &&
            book.archiveReady &&
            book.version == a.now.version,
      );
    } finally {
      if (epoch == _epoch) waiting = false;
    }
  }

  Iterable<Map<String, dynamic>> _active(Analysis a) => records(a).reversed
      .takeWhile(
        (r) => r['type'] != 'new_chat' && r['version'] == a.now.version,
      )
      .where((r) => r['type'] == PurposeOfRequest.followUp.wire);

  Voice voiceFor(Analysis a) {
    final saved = _active(a).where((r) => r['voice'] != null).firstOrNull;
    return saved == null ? consent.voice : Voice.values.byName(saved['voice']);
  }

  void resume(Analysis a) {
    if (_sameScope(a)) return;
    final last = _active(a)
        .where((r) => !{'voice', 'unknown'}.contains(r['intent']))
        .firstOrNull;
    topic = last?['topic'] ?? 'all';
    _lastIntent = last?['intent'];
    _contextScope = last == null ? null : a.scope;
    _contextVersion = last == null ? null : a.now.version;
  }

  Answer local(Analysis a, String input, {Voice? voice}) =>
      _local(a, input, voice: voice);

  Answer _local(
    Analysis a,
    String input, {
    Voice? voice,
    Map<String, dynamic>? conditions,
  }) {
    final q = input.trim();
    bool asks(String pattern) => RegExp(pattern).hasMatch(q);
    final requested = RegExp(r'(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月').allMatches(q);
    if (requested.any(
      (m) =>
          int.parse(m[2]!) != a.now.month.month ||
          (m[1] != null && int.parse(m[1]!) != a.now.month.year),
    )) {
      return Answer(
        '当前选中的是${a.now.month.year}年${a.now.month.month}月。请切换到要看的月份，再查询这笔开销。',
        [],
        intent: 'scope',
      );
    }
    final trial = _localAdvice(a, q, conditions);
    if (trial != null) return trial;
    final labels = <String>{
      for (final e in [...a.current.rows, ...a.previous.rows])
        if (e.decision.detail != null) e.decision.detail!,
      ...Category.values.map((c) => c.label),
      '餐饮',
      '购物',
      '奶茶',
      '外卖',
      '食堂',
      '聚餐',
    };
    final matches = labels.where((s) => s.isNotEmpty && q.contains(s)).toList()
      ..sort((x, y) => y.length.compareTo(x.length));
    final continuation = _sameScope(a);
    final recent =
        asks('最近|这阵子|这段时间|近来') &&
        asks('猛|凶|多了|太多|花得多|花的多|厉害|超支|变多|花多|花超|大手大脚|花钱多|有点多') &&
        !asks(r'上月|上个月|[一二三四五六七八九十两0-9]+[天周月个]|本周|这周|上周');
    final name =
        matches.firstOrNull ??
        (asks('吃饭') ? '餐饮' : null) ??
        (recent ||
                asks('总共|全部消费|整体|所有|钱花|主要花|总消费|日常开销|消费结构|总结|账单概览') ||
                q.isEmpty ||
                (_contextScope != null && !continuation)
            ? 'all'
            : topic);
    final all = name == 'all';
    if (asks('奶茶不动|保留奶茶|不想少喝奶茶|别动奶茶') && !asks('多少|占比|几笔|变化')) {
      return Answer(
        '好，奶茶先留着。这轮只看账，不会替你改预算或创建计划。',
        [],
        topic: '奶茶',
        intent: 'preference',
      );
    }
    bool include(Entry e) =>
        all ||
        (name == '奶茶' && e.decision.detail == '奶茶咖啡') ||
        e.decision.detail == name ||
        categoryOf(e) == name ||
        (name == '餐饮' && e.decision.category == Category.food) ||
        (name == '购物' && e.decision.category == Category.shopping);
    final g = a.current.where(include), old = a.previous.where(include);
    final title = all ? a.basis : name;
    final refs = [old.evidence(title), g.evidence(title)];
    if (asks('代付|改成|分摊|改分类|算错|室友|退款')) {
      return Answer(
        '请打开对应明细核对，确认后才会更改归属。',
        [refs.last],
        group: g,
        topic: name,
        intent: 'review',
      );
    }
    final explicitMonth = asks('本月|这个月|这月|上个月|上月|前一个月');
    if (recent) {
      String month(DateTime d) => '${d.year}年${d.month}月';
      final current = month(a.now.month), prior = month(a.before.month);
      final platform = switch (a.platform) {
        Platform.wechat => '微信',
        Platform.alipay => '支付宝',
        null => '微信和支付宝合并',
      };
      final scope = '$platform · ${a.basis}';
      if (!a.pair.comparable) {
        String? gap(MonthReport r) {
          if (r.coverage.isEmpty) return '${month(r.month)}缺少账单';
          if (!r.complete) return '${month(r.month)}账单覆盖不完整';
          if (!r.ready) return '${month(r.month)}还有交易需要核对';
          return null;
        }

        final gaps = [gap(a.now), gap(a.before)].nonNulls.join('，');
        return Answer(
          '暂时看不出有没有多花。按$scope比较$current和$prior，${gaps.isEmpty ? "两个月的账号或平台范围不同" : gaps}。',
          [],
          topic: name,
          intent: 'change',
        );
      }
      final delta = g.amount - old.amount;
      final difference = delta == 0
          ? '持平'
          : '${delta > 0 ? "多花" : "少花"}了 ${yuan(delta.abs())}';
      final drivers =
          a
              .forKind(Dimension.change)
              .where((f) => f.title != '全部消费' && f.impact > 0)
              .toList()
            ..sort((x, y) => y.impact.compareTo(x.impact));
      final top = all ? drivers.firstOrNull : null;
      return Answer(
        [
          '$current的$title比$prior$difference。按$scope算，两个月分别是 ${yuan(g.amount)} 和 ${yuan(old.amount)}。',
          if (top != null) '变化最大的是${top.title}，${top.text.split("。").first}。',
          if (!all) '支付笔数从 ${old.count} 笔变为 ${g.count} 笔。',
        ].join('\n'),
        [...refs, if (top != null) ...top.sources],
        topic: name,
        intent: 'change',
        group: g,
        previous: old,
      );
    }
    final inherit =
        continuation &&
        !all &&
        (explicitMonth || matches.isNotEmpty) &&
        !asks('占比|比例|几笔|几次|多少|均价|平均|明细|固定|订阅|高频|时段|周末|收入|结余|省钱|替代');
    if (!asks('哪里能省|少花一点|节省空间|省钱|替代') &&
        (asks(
              '为什么|变化|比上|相比|差多少|多花|少花|环比|怎么少|怎么多|差异|贵了|便宜了|次数变|笔数变|多了|少了|原因|对比',
            ) ||
            (inherit && !explicitMonth && _lastIntent == 'change'))) {
      if (!a.pair.comparable) {
        return Answer(
          a.gap(Dimension.change),
          [],
          topic: name,
          intent: 'change',
        );
      }
      final delta = g.amount - old.amount;
      final parts =
          a
              .forKind(Dimension.change)
              .where((f) => f.title != '全部消费' && f.impact > 0)
              .toList()
            ..sort((x, y) => y.impact.compareTo(x.impact));
      String description =
          '$title：上月 ${old.count} 笔 ${yuan(old.amount)}，本月 ${g.count} 笔 ${yuan(g.amount)}，${delta == 0 ? "金额持平" : "${delta > 0 ? "增加" : "减少"} ${yuan(delta.abs())}"}。';
      if (!all && old.count > 0 && g.count > 0) {
        description += '平均每笔 ${yuan(old.mean)} → ${yuan(g.mean)}。';
        if (g.count != old.count &&
            BigInt.from(g.amount) * BigInt.from(old.count) ==
                BigInt.from(old.amount) * BigInt.from(g.count)) {
          description +=
              '每笔均价不变，差额来自支付笔数${g.count > old.count ? "增加" : "减少"} ${(g.count - old.count).abs()} 笔。';
        }
      }
      if (all) {
        if (!a.daily) {
          description +=
              '日常变化 ${yuan(-a.pair.dailySavedCents!)}，一次性变化 ${yuan(a.now.oneOffCents - a.before.oneOffCents)}。';
        }
        for (final f in parts.take(3)) {
          description += '\n${f.title} · ${f.text.split("。").first}';
        }
      }
      return Answer(
        description,
        [
          ...refs,
          if (all)
            for (final f in parts.take(3)) ...f.sources,
        ],
        group: g,
        previous: old,
        topic: name,
        intent: 'change',
      );
    }
    final previous =
        asks('上个月|上月|前一个月') ||
        (continuation &&
            (_lastIntent == 'previous' || _lastIntent == 'previousShare') &&
            !explicitMonth &&
            !all &&
            (matches.isNotEmpty || asks('占比|比例|平均|均价|几笔|几次|明细')));
    if (previous && !a.before.ready) {
      return Answer('上月范围不完整或仍需核对，暂不能确定。', [], topic: name, intent: 'previous');
    }
    final selected = previous ? old : g;
    final total = previous ? a.previous : a.current;
    final when = previous ? '上月' : '本月';
    if (!all &&
        (asks('占比|比例|占多少|几成') ||
            (inherit &&
                (_lastIntent == 'share' || _lastIntent == 'previousShare')))) {
      final shareText = total.amount == 0
          ? '该月没有已确认支出，无法计算占比。'
          : '占$when${a.basis} ${yuan(total.amount)} 的 ${share(selected.amount, total.amount)}。';
      return Answer(
        '$when$title ${yuan(selected.amount)}，$shareText',
        [selected.evidence(title), total.evidence(a.basis)],
        topic: name,
        intent: previous ? 'previousShare' : 'share',
      );
    }
    if (previous) {
      return Answer(
        '上月$title ${old.count} 笔，合计 ${yuan(old.amount)}。${old.count == 0 ? "" : "平均每笔 ${yuan(old.mean)}。"}',
        [refs.first],
        group: old,
        topic: name,
        intent: 'previous',
      );
    }
    const lookup = {
      '异常|奇怪|不对劲': Dimension.unusual,
      '固定|每月|订阅': Dimension.fixed,
      '什么时候|时段|几点': Dimension.time,
      '周末|工作日|习惯': Dimension.habits,
      '小额|高频': Dimension.small,
      '余额|收入|结余|收支': Dimension.balance,
      '哪里能省|少花一点|节省|省钱|替代': Dimension.opportunity,
    };
    for (final entry in lookup.entries) {
      if (!asks(entry.key)) continue;
      final list = a.forKind(entry.value).take(3).toList();
      return Answer(
        list.isEmpty
            ? a.gap(entry.value)
            : list.map((f) => '${f.title} · ${f.text}').join('\n'),
        list.expand((f) => f.sources).toList(),
        intent: entry.value.name,
      );
    }
    if (!all || asks('几笔|多少|明细|哪些|哪几|几次|均价|平均')) {
      final compare = !all && a.pair.comparable && g.count > 0 && old.count > 0;
      final delta = g.amount - old.amount;
      return Answer(
        g.count == 0
            ? '没有找到已确认的$title记录，请检查分类和范围。'
            : [
                if (voice == Voice.numbers)
                  '${a.now.month.month}月$title · ${g.count} 笔 · ${yuan(g.amount)} · 均价 ${yuan(g.mean)}'
                else
                  '${a.now.month.month}月$title ${g.count} 笔，合计 ${yuan(g.amount)}，平均每笔 ${yuan(g.mean)}。',
                if (compare)
                  delta == 0
                      ? '和上月持平。'
                      : '比上月${delta > 0 ? "多花" : "少花"}了 ${yuan(delta.abs())}。',
              ].join('\n'),
        [refs.last, if (compare) refs.first],
        group: g,
        topic: name,
        intent: 'amount',
      );
    }
    if (q.isNotEmpty && !asks('钱|消费|开销|分析|总结|花在|花哪|点评|报告|主要|结构|占比|账单')) {
      return Answer('请指定消费类别，或询问金额、次数、月度变化、固定支出、收支等。', [], intent: 'unknown');
    }
    return Answer(a.summary, [
      a.current.evidence(a.basis),
      ...a.forKind(Dimension.structure).take(2).expand((f) => f.sources),
    ], group: g);
  }

  /// Models can only select verified observations and a phrasing. No model
  /// prose, amounts, references or instructions are trusted as ledger facts.
  Map<String, dynamic> _request(
    Analysis a,
    Answer answer,
    PurposeOfRequest type,
    bool detail,
    Voice voice,
  ) {
    final safe = safeTopic(answer.topic);
    final metrics = <Map<String, Object>>[];
    void metric(String code, Group group) {
      metrics.add({
        'id': 'M${metrics.length}',
        'code': code,
        'amount': group.amount,
        'count': group.count,
      });
    }

    if (answer.intent == 'change') {
      metric('previous', answer.previous!);
      metric('current', answer.group!);
    } else if (answer.group != null) {
      metric(
        answer.intent == 'previous' ? 'previous' : 'current',
        answer.group!,
      );
    }
    if (type == PurposeOfRequest.deep ||
        type == PurposeOfRequest.brief ||
        answer.intent == 'summary') {
      final sorted = a.categories.entries.toList()
        ..sort((x, y) => y.value.amount.compareTo(x.value.amount));
      for (final entry in sorted.take(type == PurposeOfRequest.deep ? 8 : 2)) {
        metric(entry.value.rows.first.decision.category!.name, entry.value);
      }
    }
    return {
      'request_id': AnalysisArchive.id(),
      'type': type.wire,
      'version': a.now.version,
      'month': period(a.now.month),
      'platform': scopeName(a.platform),
      'basis': a.daily ? 'daily' : 'total',
      'voice': voice.name,
      'intent': answer.intent,
      'topic': safe,
      'metrics': metrics,
      if (detail && answer.group != null) 'rows': redacted(answer.group!),
    };
  }

  String _render(Analysis a, Answer answer, Map request, Map result) {
    if (result.length != 5 ||
        result['request_id'] != request['request_id'] ||
        result['version'] is! int ||
        result['version'] != a.now.version ||
        result['refs'] is! List ||
        result['insight'] is! String) {
      throw const FormatException();
    }
    final refs = result['refs'] as List, metrics = request['metrics'] as List;
    final insight = result['insight'];
    final friendly = request['voice'] == Voice.friendly.name;
    final compact = request['voice'] == Voice.numbers.name;
    final style = result['style'];
    void require(bool condition) {
      if (!condition) throw const FormatException();
    }

    require(
      refs.isNotEmpty &&
          refs.first == 'M0' &&
          refs.length <= metrics.length &&
          refs.toSet().length == refs.length,
    );
    require(
      {'focus', 'compare', 'gentle', 'plain'}.contains(style) &&
          (style != 'compare' || answer.intent == 'change') &&
          (friendly || style == 'plain'),
    );
    final group = answer.group!;
    final lines = <String>[];
    if (answer.intent == 'summary') {
      require(
        refs.length >= 2 &&
            refs.length <= (request['type'] == 'deep' ? 4 : 2) &&
            {'share', 'average'}.contains(insight),
      );
      final selected = [
        for (final id in refs.skip(1))
          metrics.singleWhere((m) => m['id'] == id),
      ];
      final names = <String>[];
      var amount = 0;
      for (final m in selected) {
        final label = Category.values.byName(m['code']).label;
        names.add(label);
        amount += m['amount'] as int;
        if (insight == 'average') {
          lines.add(
            '$label · ${m["count"]} 笔，平均每笔 ${yuan(a.categories[label]!.mean)}。',
          );
        }
      }
      if (insight == 'share') {
        lines.add(
          '${names.join("、")}合计 ${yuan(amount)}，占${a.basis}的 ${share(amount, group.amount)}。',
        );
      }
    } else if (answer.intent == 'change') {
      require(
        refs.length == 2 &&
            refs.last == 'M1' &&
            {'delta', 'drivers'}.contains(insight),
      );
      final old = answer.previous!;
      if (insight == 'drivers') {
        require(old.count > 0 && group.count > 0);
        final count = group.countEffectFrom(old);
        final price = group.amount - old.amount - count;
        String difference(int n) =>
            n == 0 ? '持平' : '${n > 0 ? "多花" : "少花"} ${yuan(n.abs())}';
        lines.add(
          compact
              ? '笔数影响 ${yuan(count)} · 均价影响 ${yuan(price)}'
              : '按上月均价算，笔数变化让支出${difference(count)}。再看每笔均价的影响，${difference(price)}。',
        );
      } else {
        lines.add('支付笔数变化 · ${group.count - old.count} 笔');
      }
    } else if (request['rows'] case final List rows) {
      require({'period', 'band'}.contains(insight));
      final counts = <int, int>{};
      for (final row in rows) {
        counts.update(row[insight], (n) => n + 1, ifAbsent: () => 1);
      }
      final top = counts.entries.reduce((x, y) => x.value >= y.value ? x : y);
      final range = insight == 'period'
          ? '${top.key * 6}–${top.key * 6 + 6} 时'
          : '${top.key * 10} 至不足 ${top.key * 10 + 10} 元';
      lines.add('本次预览的 ${rows.length} 笔中，有 ${top.value} 笔在 $range 区间。');
    } else {
      require({'pace', 'average'}.contains(insight));
      if (insight == 'pace') {
        final m = group.report.month;
        final days = DateTime.utc(m.year, m.month + 1, 0).day;
        lines.add('按全月 $days 天算，日均 ${yuan(ratio(group.amount, days))}。');
      } else {
        final days = group.rows.map((e) => e.at.day).toSet().length;
        lines.add('$days 个消费日，平均每个消费日 ${yuan(ratio(group.amount, days))}。');
      }
    }
    final lead = switch (style) {
      'gentle' => '我还帮你看了一眼，',
      'focus' => '重点在这儿，',
      'compare' => '拆开看，',
      _ => '',
    };
    final insightText = '$lead${lines.join("\n")}';
    // Report cards already sit underneath the summary. Keep the complete
    // local answer for chat, which can be read independently of that card.
    if (request['type'] == 'brief') {
      final tied = metrics
          .skip(1)
          .where((m) => m['amount'] == metrics[1]['amount'])
          .toList();
      if (tied.length > 1) {
        final frequencies = [
          for (final m in tied)
            '${Category.values.byName(m["code"]).label} ${m["count"]} 笔',
        ];
        return '$lead${frequencies.join("、")}，各花了 ${yuan(tied.first["amount"])}。';
      }
      if (insight == 'share' && refs.last == 'M1') {
        final m = metrics[1];
        final k = Category.values.byName(m['code']).label;
        return '$lead$k ${m["count"]} 笔，平均每笔 ${yuan(a.categories[k]!.mean)}。';
      }
      return insightText;
    }
    if (request['type'] == 'deep') {
      final dimensions = answer.text.split('\n').skip(1).toList();
      if (insight == 'share' && refs.length == 2 && refs.last == 'M1') {
        final index = dimensions.indexWhere(
          (s) => s.startsWith(Dimension.structure.label),
        );
        if (index >= 0) dimensions.removeAt(index);
        return [
          '${Dimension.structure.label} · $insightText',
          ...dimensions,
        ].join('\n');
      }
      return [insightText, ...dimensions].join('\n');
    }
    return [answer.text, insightText].join('\n');
  }

  Future<Map<String, dynamic>> _send(
    String body,
    bool Function() current, {
    void Function(String)? onDelta,
  }) async {
    final sender = client!;
    bool active() => current() && allowed;
    if (!active()) throw StateError('已撤权');
    return (sender is StreamingAnalysisClient
            ? sender.sendWhileCurrent(body, active, onDelta: onDelta)
            : sender.send(body))
        .timeout(const Duration(seconds: 125));
  }

  Future<Answer?> _resolve(
    Analysis a,
    String question,
    String subject,
    Voice voice,
    Future<bool> Function(String, String) preview,
    bool Function() current,
  ) async {
    const terms = [
      '贵',
      '多',
      '省',
      '上个月',
      '以前',
      '变化',
      '花钱',
      '几次',
      '比例',
      '开支',
      '对比',
      '过去',
      '吃饭',
    ];
    final selected = terms.where(question.contains).take(8).toList();
    if (selected.isEmpty) return null;
    final request = _request(
      a,
      Answer('', [], intent: 'amount'),
      PurposeOfRequest.queryIntent,
      false,
      voice,
    )..['terms'] = selected;
    final body = jsonEncode(request);
    if (!await preview(consent.recipient, body) || !current() || !allowed) {
      return null;
    }
    final result = await _send(body, current);
    if (!current() ||
        !allowed ||
        result.length != 3 ||
        result['request_id'] != request['request_id'] ||
        result['version'] is! int ||
        result['version'] != a.now.version) {
      return null;
    }
    final key = subject == 'all' ? '全部消费' : subject;
    final q = switch (result['intent']) {
      'amount' => '$key多少',
      'summary' => '钱花在哪里',
      'previous' => '$key上个月',
      'change' => '$key变化',
      _ => null,
    };
    return q == null ? null : local(a, q);
  }

  // Compact bitsets refer to the same immutable version of the monthly report.
  // Use stable ID order so re-opening SQLite cannot change the selection.
  List<Map<String, String>> _evidence(List<Evidence> refs) {
    final positions = <MonthReport, Map<String, int>>{};
    final result = <Map<String, String>>[];
    final seen = <String>{};
    for (final ref in refs) {
      if (ref.ids.isEmpty) continue;
      final order = positions.putIfAbsent(ref.report, () {
        final ids = ref.report.entries.map((e) => e.id).toList()..sort();
        return {for (final (i, id) in ids.indexed) id: i};
      });
      final bits = List.filled((order.length + 7) ~/ 8, 0);
      for (final id in ref.ids) {
        final i = order[id]!;
        bits[i ~/ 8] |= 1 << (i % 8);
      }
      final encoded = base64Encode(bits);
      final month = ref.report.month.toIso8601String();
      if (seen.add('$month/$encoded')) {
        result.add({'month': month, 'label': ref.label, 'selection': encoded});
      }
    }
    return result;
  }

  Future<void> run(
    Analysis a, {
    String question = '',
    PurposeOfRequest type = PurposeOfRequest.followUp,
    Future<bool> Function(String, String)? preview,
    bool details = false,
    bool manual = false,
    ConsultPreview? choose,
    void Function()? onProgress,
  }) async {
    if (waiting ||
        !_owns(a) ||
        book.version != a.now.version ||
        !book.archiveReady) {
      return;
    }
    final generation = book.archive.beginTurn();
    final epoch = ++_epoch;
    waiting = true;
    bool current() =>
        epoch == _epoch &&
        generation == book.archive.generation &&
        book.version == a.now.version &&
        book.archiveReady;
    try {
      final followUp = type == PurposeOfRequest.followUp;
      if (type == PurposeOfRequest.queryIntent ||
          (!followUp && (details || question.isNotEmpty))) {
        return;
      }
      if (followUp) resume(a);
      final turn = parseTurn(question);
      final voice = followUp ? turn.voice ?? voiceFor(a) : consent.voice;
      final voiceOnly = turn.voice != null && turn.question.isEmpty;
      final consult =
          manual &&
          followUp &&
          !details &&
          !voiceOnly &&
          turn.question.isNotEmpty &&
          allowed;
      // Only offline calculations need the local savings planner.
      final conditions = followUp && !voiceOnly && !consult
          ? _turnState(a, turn.question)
          : <String, dynamic>{};
      late Answer answer;
      String? consultationSource;
      Map<String, dynamic>? diagnostic;
      String? sent;
      if (consult) {
        final result = await _consult(
          a,
          question.trim(),
          voice,
          preview,
          choose,
          current,
          (part) {
            if (!current() || !allowed || !waiting) return;
            partialReply += part;
            onProgress?.call();
          },
        );
        if (!current()) return;
        answer = result.answer;
        consultationSource = result.source;
        diagnostic = result.diagnostic;
        sent = result.sent;
      } else {
        answer = voiceOnly
            ? Answer(
                '这次对话会用「${voice.label}」，开启新对话后恢复默认设置。',
                [],
                intent: 'voice',
              )
            : _local(a, turn.question, voice: voice, conditions: conditions);
        if (followUp && answer.intent != 'trial' && !voiceOnly) {
          conditions.remove('pendingShop');
          conditions.remove('pendingPrice');
        }
      }
      final complex =
          !consult &&
          (answer.intent == 'unknown' ||
              (answer.intent == 'amount' &&
                  RegExp('以前|过去|贵吗|贵不贵').hasMatch(question)));
      var interpreted = false;
      if (complex &&
          allowed &&
          preview != null &&
          !details &&
          type == PurposeOfRequest.followUp) {
        try {
          final parsed = await _resolve(
            a,
            turn.question,
            answer.topic,
            voice,
            preview,
            current,
          );
          if (!current()) return;
          if (parsed != null) {
            answer = parsed;
            interpreted = true;
          }
        } catch (_) {
          if (!current()) return;
        }
      }
      if (type == PurposeOfRequest.deep) {
        final primary = [
          for (final kind in Dimension.values) a.forKind(kind).firstOrNull,
        ];
        answer = Answer(
          [
            a.summary,
            for (final (i, kind) in Dimension.values.indexed)
              '${kind.label} · ${primary[i] == null ? a.gap(kind) : "${primary[i]!.title} · ${primary[i]!.text}"}',
          ].join('\n'),
          [
            a.current.evidence(a.basis),
            for (final item in primary)
              if (item != null) ...item.sources,
          ],
          group: a.current,
        );
      }
      var message = answer.text,
          source =
              consultationSource ?? (interpreted ? 'AI 辅助理解 · 本地统计' : '本地分析');
      final canSend =
          !consult &&
          !complex &&
          allowed &&
          a.now.ready &&
          answer.group != null &&
          (answer.group!.count > 0 || (answer.previous?.count ?? 0) > 0) &&
          safeTopic(answer.topic) == answer.topic &&
          answer.intent != 'review';
      if (canSend) {
        if (details &&
            (answer.intent != 'amount' ||
                answer.topic == 'all' ||
                type != PurposeOfRequest.followUp)) {
          return;
        }
        final request = _request(a, answer, type, details, voice);
        final body = jsonEncode(request);
        final approved =
            preview != null && await preview(consent.recipient, body);
        if (!current()) return;
        if (approved && allowed) {
          try {
            final result = await _send(body, current);
            if (!current() || !allowed) return;
            message = _render(a, answer, request, result);
            source = '$name · AI 辅助';
          } catch (_) {
            source = '本地分析 · 服务不可用或回复未通过校验';
          }
        } else {
          source = '本地分析 · 未发送';
        }
      }
      if (!current()) return;
      final references = [...answer.refs];
      if (answer.intent == 'summary') {
        for (final g in a.categories.values) {
          references.add(g.evidence(categoryOf(g.rows.first)));
        }
      }
      if (details && answer.group != null) {
        references.add(Evidence(a.now, '单次预览范围', answer.group!.rows.take(10)));
      }
      final reports = {a.now, ...references.map((e) => e.report)};
      final linkedMonths = <String>{
        for (final r in reports) r.month.toIso8601String(),
      };
      final rows = book.rows;
      for (final r in reports) {
        for (final l in r.links) {
          for (final id in [l.creditId, l.paymentId]) {
            final dt = rows[id]?.source.at;
            if (dt != null) {
              linkedMonths.add(
                DateTime.utc(dt.year, dt.month).toIso8601String(),
              );
            }
          }
        }
      }
      await book.archive.save({
        'version': a.now.version,
        'scope': a.scope,
        'months': linkedMonths.toList(),
        'question': question,
        'source': source,
        'type': type.wire,
        'topic': answer.topic,
        'intent': answer.intent,
        if (answer.trialGoal != null) 'trialGoal': answer.trialGoal,
        if (!consult && followUp && !voiceOnly && answer.intent != 'scope')
          'dialogue': {'schema': 3, 'state': conditions},
        'diagnostic': ?diagnostic,
        if (sent != null)
          'sent': {'recipient': consent.recipient, 'body': sent},
        if (turn.voice != null) 'voice': turn.voice!.name,
        'message': [
          if (a.warning.isNotEmpty && !voiceOnly && !consult) a.warning,
          message,
        ].join('\n'),
        'refs': _evidence(references),
      }, current);
      if (followUp && current() && !voiceOnly && answer.intent != 'unknown') {
        topic = answer.topic;
        _contextScope = a.scope;
        _contextVersion = a.now.version;
        _lastIntent = answer.intent;
      }
    } finally {
      if (epoch == _epoch) {
        waiting = false;
        partialReply = '';
      }
    }
  }
}

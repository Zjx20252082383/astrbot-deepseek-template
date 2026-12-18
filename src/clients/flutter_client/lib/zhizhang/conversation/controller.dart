import 'dart:async';
import 'dart:convert';

import '../analysis/archive.dart';
import '../analysis/engine.dart';
import '../import/repository.dart';
import '../ledger.dart';
import '../privacy/consent.dart';
import 'client.dart';

class Answer {
  Answer(
    this.text,
    this.refs, {
    this.topic = 'all',
    this.group,
    this.intent = 'summary',
  });
  final String text, topic, intent;
  final List<Evidence> refs;
  final Group? group;
}

class Conversation {
  Conversation(this.book, this.client)
    : consent = Consent.load(
        book.archiveReady ? book.archive.settings : {},
        client?.recipient ?? '',
      );
  final BillRepository book;
  final AnalysisClient? client;
  Consent consent;
  int _epoch = 0;
  String topic = 'all';
  bool waiting = false;
  bool get allowed =>
      book.archiveReady &&
      client != null &&
      consent.enabled &&
      consent.recipient.isNotEmpty &&
      client!.recipient == consent.recipient;
  void invalidate() {
    _epoch++;
    waiting = false;
    topic = 'all';
  }

  Future<void> configure(Consent next) async {
    invalidate();
    consent.enabled = false;
    final epoch = _epoch;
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
    return Analysis(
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
  }

  List<Map<String, dynamic>> records(Analysis a) => book.archiveReady
      ? book.archive.history.where((e) => e['scope'] == a.scope).toList()
      : [];
  Answer local(Analysis a, String input) {
    final q = input.trim();
    bool asks(String pattern) => RegExp(pattern).hasMatch(q);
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
    final name =
        matches.firstOrNull ??
        (asks('吃饭') ? '餐饮' : null) ??
        (asks('总共|全部消费|整体|所有|钱花|主要花|总消费|日常开销|吃饭') || q.isEmpty ? 'all' : topic);
    final all = name == 'all';
    bool include(Entry e) =>
        all ||
        (name == '奶茶' && e.decision.detail == '奶茶咖啡') ||
        e.decision.detail == name ||
        categoryOf(e) == name ||
        (name == '餐饮' && e.decision.category == Category.food) ||
        (name == '购物' &&
            e.decision.category == Category.shopping &&
            e.decision.detail == null);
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
    if (!asks('哪里能省|少花一点|节省空间|省钱|替代') &&
        asks('为什么|变化|比上|相比|差多少|多花|少花|环比|怎么少|怎么多|差异')) {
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
        description +=
            '日常变化 ${yuan(-a.pair.dailySavedCents!)}，一次性变化 ${yuan(a.now.oneOffCents - a.before.oneOffCents)}。';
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
        topic: name,
        intent: 'change',
      );
    }
    if (asks('上个月|上月|前一个月')) {
      if (!a.before.ready) {
        return Answer(
          '上月范围不完整或仍需核对，暂不能确定。',
          [],
          topic: name,
          intent: 'previous',
        );
      }
      return Answer(
        '上月$title ${old.count} 笔，合计 ${yuan(old.amount)}。',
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
    if (!all || asks('几笔|多少|明细|哪些|哪几|几次')) {
      return Answer(
        g.count == 0
            ? '没有找到已确认的$title记录，请检查分类和范围。'
            : '$title ${g.count} 笔，合计 ${yuan(g.amount)}，平均每笔 ${yuan(g.mean)}。',
        [refs.last],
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
      for (final ref in answer.refs.take(2)) {
        metric(
          ref.report == a.now ? 'current' : 'previous',
          Group(
            ref.report,
            ref.report.entries.where((e) => ref.ids.contains(e.id)),
          ),
        );
      }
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
      'voice': consent.voice.name,
      'intent': answer.intent,
      'topic': safe,
      'metrics': metrics,
      if (detail && answer.group != null) 'rows': redacted(answer.group!),
    };
  }

  String _render(Analysis a, Answer answer, Map request, Map result) {
    if (result.length != 4 ||
        result['request_id'] != request['request_id'] ||
        result['version'] != a.now.version ||
        result['refs'] is! List) {
      throw const FormatException();
    }
    final refs = result['refs'] as List, metrics = request['metrics'] as List;
    if (refs.isEmpty ||
        refs.length > metrics.length ||
        refs.toSet().length != refs.length) {
      throw const FormatException();
    }
    final lines = <String>[];
    for (final id in refs) {
      final m = metrics.singleWhere((m) => m['id'] == id);
      final code = m['code'];
      if (code == 'current' || code == 'previous') continue;
      final label = Category.values.byName(code).label;
      lines.add('$label · ${yuan(m["amount"])}（${m["count"]} 笔）');
    }
    if (request['rows'] case final List rows) {
      final bands = <int, int>{}, times = <int, int>{};
      for (final row in rows) {
        bands.update(row['band'], (n) => n + 1, ifAbsent: () => 1);
        times.update(row['period'], (n) => n + 1, ifAbsent: () => 1);
      }
      final group = result['style'] == 'focus' ? times : bands;
      final top = group.entries.reduce((x, y) => x.value > y.value ? x : y);
      final range = identical(group, times)
          ? '${top.key * 6}–${top.key * 6 + 6} 时'
          : '${top.key * 10} 至不足 ${top.key * 10 + 10} 元';
      lines.add('本次预览的 ${rows.length} 笔中，有 ${top.value} 笔在 $range 区间。');
    }
    final phrase = switch (result['style']) {
      'focus' => '先看看这几项。',
      'compare' when answer.intent == 'change' => '把两个月放一起看，变化就清楚了。',
      'gentle' => '我帮你理了一下，慢慢看就好。',
      'plain' => '',
      _ => throw const FormatException(),
    };
    return [
      if (consent.voice == Voice.friendly && phrase.isNotEmpty) phrase,
      answer.text,
      ...lines,
    ].join('\n');
  }

  Future<Map<String, dynamic>> _send(
    String body,
    bool Function() current,
  ) async {
    final sender = client!;
    bool active() => current() && allowed;
    if (!active()) throw StateError('已撤权');
    return (sender is ProtectedClient
            ? sender.sendWhileCurrent(body, active)
            : sender.send(body))
        .timeout(const Duration(seconds: 25));
  }

  Future<Answer?> _resolve(
    Analysis a,
    String question,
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
        result['version'] != a.now.version) {
      return null;
    }
    final key = selected.contains('吃饭')
        ? '餐饮'
        : topic == 'all'
        ? '全部消费'
        : topic;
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
  }) async {
    if (waiting || book.version != a.now.version || !book.archiveReady) return;
    final epoch = ++_epoch;
    waiting = true;
    bool current() =>
        epoch == _epoch && book.version == a.now.version && book.archiveReady;
    try {
      var answer = local(a, question);
      final complex =
          answer.intent == 'unknown' ||
          RegExp('对比|以前|过去|吃饭').hasMatch(question);
      var interpreted = false;
      if (complex &&
          allowed &&
          preview != null &&
          !details &&
          type == PurposeOfRequest.followUp) {
        try {
          final parsed = await _resolve(a, question, preview, current);
          if (!current()) return;
          if (parsed != null) {
            answer = parsed;
            interpreted = true;
          }
        } catch (_) {
          if (!current()) return;
        }
      }
      topic = answer.topic;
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
          source = interpreted ? 'AI 辅助理解 · 本地统计' : '本地分析';
      final canSend =
          !complex &&
          allowed &&
          a.now.ready &&
          answer.group != null &&
          answer.group!.count > 0 &&
          safeTopic(answer.topic) == answer.topic &&
          answer.intent != 'review';
      if (canSend) {
        if (details &&
            (answer.intent != 'amount' ||
                answer.topic == 'all' ||
                type != PurposeOfRequest.followUp)) {
          return;
        }
        final request = _request(a, answer, type, details);
        final body = jsonEncode(request);
        final approved =
            type == PurposeOfRequest.brief && !details ||
            preview != null && await preview(consent.recipient, body);
        if (!current()) return;
        if (approved && allowed) {
          try {
            final result = await _send(body, current);
            if (!current() || !allowed) return;
            message = _render(a, answer, request, result);
            source = '大肥鱼 · AI 辅助';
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
        'topic': topic,
        'message': [if (a.warning.isNotEmpty) a.warning, message].join('\n'),
        'refs': _evidence(references),
      }, current);
    } finally {
      if (epoch == _epoch) waiting = false;
    }
  }
}

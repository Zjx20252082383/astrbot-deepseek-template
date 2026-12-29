import '../ledger.dart';

enum Dimension {
  structure('消费结构'),
  frequency('消费频率'),
  time('消费时间'),
  small('小额高频'),
  change('消费变化'),
  unusual('异常消费'),
  fixed('固定支出'),
  habits('消费习惯'),
  balance('收支平衡'),
  opportunity('潜在节省空间');

  const Dimension(this.label);
  final String label;
}

String yuan(int cents) =>
    '${cents < 0 ? "−" : ""}${cents.abs() ~/ 100}.${(cents.abs() % 100).toString().padLeft(2, "0")}元';
int ratio(int a, int b) =>
    ((BigInt.from(a.abs()) + BigInt.from(b ~/ 2)) ~/ BigInt.from(b)).toInt() *
    a.sign;
String share(int a, int b) {
  final p =
      ((BigInt.from(a) * BigInt.from(10000) + BigInt.from(b ~/ 2)) ~/
              BigInt.from(b))
          .toInt();
  return '${p ~/ 100}.${(p % 100).toString().padLeft(2, "0")}%';
}

String period(DateTime m) => '${m.year}-${m.month.toString().padLeft(2, "0")}';

class Evidence {
  Evidence(this.report, this.label, Iterable<Entry> rows)
    : ids = Set.unmodifiable(rows.map((e) => e.id));
  final MonthReport report;
  final String label;
  final Set<String> ids;
}

class Finding {
  Finding(
    this.kind,
    this.title,
    this.text,
    this.sources, {
    this.impact = 0,
    this.estimate = false,
  });
  final Dimension kind;
  final String title, text;
  final List<Evidence> sources;
  final int impact;
  final bool estimate;
}

/// A group always refers to a single report. The same IDs drive both the sum and the drill-down.
class Group {
  Group(this.report, Iterable<Entry> entries)
    : rows = entries.toList(growable: false);
  final MonthReport report;
  final List<Entry> rows;
  late final int amount = rows.fold<int>(
    0,
    (n, e) => n + report.netCents[e.id]!,
  );
  int get count => rows.length;
  int get mean => count == 0 ? 0 : ratio(amount, count);
  int countEffectFrom(Group old) =>
      ((BigInt.from(count - old.count) * BigInt.from(old.amount)) ~/
              BigInt.from(old.count))
          .toInt();
  Group where(bool Function(Entry) test) => Group(report, rows.where(test));
  Evidence evidence(String title) => Evidence(report, title, rows);
  Map<String, Group> split(String Function(Entry) key) {
    final groups = <String, List<Entry>>{};
    for (final e in rows) {
      (groups[key(e)] ??= []).add(e);
    }
    return groups.map((k, v) => MapEntry(k, Group(report, v)));
  }
}

String categoryOf(Entry e) => e.decision.category!.label;
String itemOf(Entry e) => e.decision.detail == null
    ? categoryOf(e)
    : '${categoryOf(e)} · ${e.decision.detail}';
String slot(Entry e) {
  final h = e.at.hour;
  return h < 6
      ? '凌晨 00–06'
      : h < 11
      ? '上午 06–11'
      : h < 14
      ? '中午 11–14'
      : h < 17
      ? '下午 14–17'
      : h < 22
      ? '晚间 17–22'
      : '深夜 22–24';
}

class Analysis {
  Analysis(
    this.pair, {
    required this.platform,
    this.daily = false,
    this.limit = 2000,
    this.minimum = 5,
    this.older,
  }) {
    if (limit <= 0 || minimum < 1) throw ArgumentError('阈值须大于零');
    _calculate();
  }
  final MonthComparison pair;
  final MonthComparison? older;
  final Platform? platform;
  final bool daily;
  final int limit, minimum;
  Analysis get dailyBasis => daily
      ? this
      : Analysis(
          pair,
          platform: platform,
          daily: true,
          limit: limit,
          minimum: minimum,
          older: older,
        );
  MonthReport get now => pair.current;
  MonthReport get before => pair.previous;
  String get basis => daily ? '日常消费' : '实际总消费';
  String get scope =>
      '${period(now.month)}/${platform?.name ?? "combined"}/${daily ? "daily" : "total"}/$limit/$minimum';
  String get warning => now.coverage.isEmpty
      ? '所选范围没有账单'
      : now.ready
      ? ''
      : '暂算 · 仅含已确认收支。${now.complete ? "" : "覆盖不完整。"}待核对 ${now.pending.length} 笔，忽略 ${now.ignored.length} 笔，未结算 ${now.unsettled.length} 笔。';
  Group expenses(MonthReport r) => Group(
    r,
    r.entries.where(
      (e) => (r.netCents[e.id] ?? 0) > 0 && (!daily || !e.decision.oneOff),
    ),
  );
  late final current = expenses(now), previous = expenses(before);
  late final items = current.split(itemOf), prior = previous.split(itemOf);
  late final _oldItems = older?.comparable == true
      ? expenses(older!.previous).split(itemOf)
      : <String, Group>{};
  final _sorted = <MonthReport, List<Entry>>{};
  MonthReport reportFor(String month) => [
    now,
    before,
    if (older != null) older!.previous,
  ].firstWhere((r) => r.month.toIso8601String() == month);
  List<Entry> entriesById(MonthReport report) => _sorted.putIfAbsent(
    report,
    () => report.entries.toList()..sort((x, y) => x.id.compareTo(y.id)),
  );
  late final categories = current.split(categoryOf);
  late final _linkedPayments = now.links.map((l) => l.paymentId).toSet();
  Group comparableMeals(String name) => current.where(
    (e) =>
        e.decision.category == Category.food &&
        e.decision.detail == name &&
        !e.decision.oneOff &&
        !_linkedPayments.contains(e.id),
  );
  final findings = <Finding>[];
  List<Finding> forKind(Dimension d) =>
      findings.where((f) => f.kind == d).toList();
  late final List<Finding> highlights = () {
    final ranked =
        findings.where((f) => f.impact > 0 && f.sources.isNotEmpty).toList()
          ..sort((a, b) => b.impact.compareTo(a.impact));
    final seen = <Dimension>{};
    return ranked.where((f) => seen.add(f.kind)).take(4).toList();
  }();
  String get summary {
    if (current.count == 0) {
      return now.ready ? '当前口径无本人承担的有效支出。' : '暂无可分析的已确认消费，请先核对交易和覆盖范围。';
    }
    final top = categories.entries.reduce(
      (a, b) => a.value.amount >= b.value.amount ? a : b,
    );
    final tied = categories.keys
        .where((k) => categories[k]!.amount == top.value.amount)
        .toList();
    final suffix = tied.length > 1 ? '并列最高，各占' : '占比最高，为';
    return '$basis ${yuan(current.amount)}，共 ${current.count} 笔。${tied.join("、")}$suffix ${share(top.value.amount, current.amount)}。';
  }

  String gap(Dimension d) => switch (d) {
    Dimension.change => '相邻月缺失、范围不同或仍有未核对项，无法确定变化。',
    Dimension.fixed => '尚无可验证的连续月份周期付款。',
    Dimension.unusual => '缺少可比历史或未发现符合条件的记录。',
    Dimension.small => '未发现单笔不超过 ${yuan(limit)} 且至少 $minimum 笔的同类消费。',
    Dimension.habits => '需要完整月份并核对交易，才能比较日均消费。',
    Dimension.opportunity => '缺少可比的外卖与食堂价格，暂不估算。',
    _ => '暂无符合条件的已确认记录。',
  };

  void _calculate() {
    void add(
      Dimension d,
      String title,
      String text,
      List<Evidence> refs, {
      int impact = 0,
      bool estimate = false,
    }) => findings.add(
      Finding(d, title, text, refs, impact: impact, estimate: estimate),
    );
    for (final map in [categories, items]) {
      final sorted = map.entries.toList()
        ..sort((a, b) => b.value.amount.compareTo(a.value.amount));
      for (final entry in sorted) {
        final name = entry.key, g = entry.value;
        if (identical(map, items) && !name.contains(' · ')) continue;
        add(
          Dimension.structure,
          name,
          '${yuan(g.amount)} · 占$basis ${share(g.amount, current.amount)}',
          [g.evidence(name)],
          impact: identical(map, categories) ? g.amount : 0,
        );
      }
    }
    for (final entry in {'全部消费': current, ...items}.entries) {
      final g = entry.value;
      if (g.count == 0) continue;
      final days = g.rows.map((e) => e.at.day).toSet().length;
      add(
        Dimension.frequency,
        entry.key,
        '${g.count} 笔 · $days 个消费日 · 平均每笔 ${yuan(g.mean)}',
        [g.evidence(entry.key)],
      );
    }
    for (final map in [
      current.split(slot),
      current.split((e) => '${e.at.day} 日'),
    ]) {
      for (final MapEntry(key: name, value: g) in map.entries) {
        add(Dimension.time, name, '${g.count} 笔 · ${yuan(g.amount)}', [
          g.evidence(name),
        ]);
      }
    }
    for (final MapEntry(key: name, value: g) in items.entries) {
      final small = g.where((e) => now.netCents[e.id]! <= limit);
      if (small.count >= minimum) {
        add(
          Dimension.small,
          name,
          '单笔 ≤ ${yuan(limit)} · ${small.count} 笔合计 ${yuan(small.amount)}',
          [small.evidence('$name · 小额')],
          impact: small.amount,
        );
      }
      final ordered = g.rows.toList()..sort((a, b) => a.at.compareTo(b.at));
      final nearby = <Entry>{};
      for (int i = 1; i < ordered.length; i++) {
        final a = ordered[i - 1], b = ordered[i];
        if (b.at.difference(a.at).inMinutes < 10 &&
            now.netCents[a.id] == now.netCents[b.id]) {
          nearby.addAll([a, b]);
        }
      }
      if (nearby.isNotEmpty) {
        add(
          Dimension.unusual,
          name,
          '10 分钟内出现同类同额付款，共涉及 ${nearby.length} 笔。可核对是否为不同订单。',
          [Evidence(now, '相近付款', nearby)],
        );
      }
    }
    if (pair.comparable) {
      for (final name in {'全部消费', ...items.keys, ...prior.keys}) {
        final g = name == '全部消费' ? current : items[name] ?? Group(now, []);
        final old = name == '全部消费'
            ? previous
            : prior[name] ?? Group(before, []);
        final delta = g.amount - old.amount;
        final refs = [old.evidence(name), g.evidence(name)];
        String attribution = '';
        if (old.count > 0 && g.count > 0) {
          final countPart = g.countEffectFrom(old);
          attribution =
              '按上月均价拆分，笔数影响 ${yuan(countPart)}，均价影响 ${yuan(delta - countPart)}。';
        }
        add(
          Dimension.change,
          name,
          '${delta == 0 ? "持平" : "${delta > 0 ? "增加" : "减少"} ${yuan(delta.abs())}"}。上月 ${old.count} 笔 ${yuan(old.amount)}，本月 ${g.count} 笔 ${yuan(g.amount)}。$attribution',
          refs,
          impact: delta.abs(),
        );
        if (name == '全部消费' || old.count == 0 || g.count == 0) continue;
        final large = g.where((e) => now.netCents[e.id]! >= old.mean * 3);
        if (old.count >= 3 && large.count > 0) {
          add(
            Dimension.unusual,
            name,
            '${large.count} 笔达到上月同类平均金额 ${yuan(old.mean)} 的 3 倍或以上，请核对。',
            [refs.first, large.evidence('较大付款')],
            impact: large.amount,
          );
        }
        bool recurring(Group a, Group b) =>
            a.count == 1 &&
            b.count == 1 &&
            !a.rows.single.decision.oneOff &&
            !b.rows.single.decision.oneOff &&
            (a.rows.single.at.day - b.rows.single.at.day).abs() <= 4 &&
            (a.amount - b.amount).abs() <= b.amount ~/ 20;
        if (recurring(g, old)) {
          final third = _oldItems[name];
          final stable = third != null && recurring(old, third);
          add(
            Dimension.fixed,
            name,
            '${stable ? "连续三个月有较稳定的周期付款" : "连续两个月疑似固定支出"}，本月 ${yuan(g.amount)}。需本人确认。',
            [if (stable) third.evidence(name), ...refs],
            estimate: true,
          );
        }
      }
    }
    if (now.ready) {
      final days = DateTime.utc(now.month.year, now.month.month + 1, 0).day;
      for (final weekend in [false, true]) {
        final n = List.generate(
          days,
          (i) => DateTime.utc(now.month.year, now.month.month, i + 1),
        ).where((dt) => (dt.weekday > 5) == weekend).length;
        final g = current.where((e) => (e.at.weekday > 5) == weekend);
        final label = weekend ? '周末' : '工作日';
        add(
          Dimension.habits,
          label,
          '$n 天合计 ${yuan(g.amount)}，日均 ${yuan(ratio(g.amount, n))}',
          [g.evidence(label)],
        );
      }
    }
    final income = now.entries.where(
      (e) => e.status == Status.settled && e.decision.purpose == Purpose.income,
    );
    final all = now.entries.where((e) => (now.netCents[e.id] ?? 0) > 0);
    add(
      Dimension.balance,
      '按实际总消费计算',
      '收入 ${yuan(now.incomeCents)}，支出 ${yuan(now.totalCents)}，归属月结余 ${yuan(now.balanceCents)}。支出占收入 ${now.spendingRatioText}。',
      [Evidence(now, '收入', income), Evidence(now, '实际总消费', all)],
    );
    final a = comparableMeals('外卖'), b = comparableMeals('食堂');
    if (a.count > 0 && b.count > 0 && a.mean > b.mean) {
      add(
        Dimension.opportunity,
        '外卖与食堂',
        '外卖 ${a.count} 笔均价 ${yuan(a.mean)}，食堂 ${b.count} 笔均价 ${yuan(b.mean)}。若单次可替代，预计相差 ${yuan(a.mean - b.mean)}。尚未计为已节省。',
        [a.evidence('可比外卖'), b.evidence('可比食堂')],
        estimate: true,
      );
    }
  }
}

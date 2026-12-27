part of 'zhizhang_page.dart';

String _coverage(Set<int> days) {
  if (days.isEmpty) return '覆盖未知';
  final spans = <String>[];
  final ordered = days.toList()..sort();
  for (int i = 0; i < ordered.length; i++) {
    final first = ordered[i];
    while (i + 1 < ordered.length && ordered[i + 1] == ordered[i] + 1) {
      i++;
    }
    spans.add(first == ordered[i] ? '$first' : '$first–${ordered[i]}');
  }
  return '${spans.join("、")} 日';
}

extension _Overview on _PageState {
  Widget _overview(MonthReport r) {
    final comparison = book.compare(month!, platform: platform, goalCents: 0);
    bool spent(MonthReport m, Entry e) => m.netCents.containsKey(e.id);
    bool earned(MonthReport m, Entry e) =>
        e.status == Status.settled && e.decision.purpose == Purpose.income;
    final categories = <Category, int>{}, days = <int, int>{};
    for (final e in r.entries) {
      final n = r.netCents[e.id];
      if (n == null) continue;
      categories.update(e.decision.category!, (x) => x + n, ifAbsent: () => n);
      days.update(e.at.day, (x) => x + n, ifAbsent: () => n);
    }
    bool automatic(Entry e) =>
        e.status == Status.settled &&
        !rows[e.id]!.manual &&
        (e.decision.purpose == Purpose.expense ||
            e.decision.purpose == Purpose.income);
    final groups = <String, bool Function(Entry)>{
      '自动分类': (e) =>
          automatic(e) && !e.decision.suggested && !e.decision.unclassified,
      '建议复核': (e) => automatic(e) && e.decision.suggested,
      '待分类': (e) => e.status == Status.settled && e.decision.unclassified,
    };
    final sorted = categories.entries.toList()
      ..sort((a, b) => b.value.compareTo(a.value));
    Widget metric(
      String name,
      int value,
      bool Function(MonthReport, Entry) test, {
      bool main = false,
    }) => InkWell(
      key: ValueKey(name),
      onTap: () => _show(name, test),
      borderRadius: BorderRadius.circular(12),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 9, horizontal: 6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              name,
              style: const TextStyle(color: Color(0xffdeebff), fontSize: 13),
            ),
            FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                _money(value),
                style: TextStyle(
                  color: Colors.white,
                  fontWeight: FontWeight.w600,
                  fontSize: main ? 34 : 19,
                ),
              ),
            ),
          ],
        ),
      ),
    );
    Widget card(List<Widget> children) => Card(
      margin: const EdgeInsets.only(top: 14),
      color: Colors.white,
      elevation: 0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: children,
        ),
      ),
    );
    return ListView(
      key: const PageStorageKey('overview'),
      padding: const EdgeInsets.fromLTRB(16, 6, 16, 32),
      children: [
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            DropdownButton<DateTime>(
              value: month,
              underline: const SizedBox.shrink(),
              items: [
                for (final m in months)
                  DropdownMenuItem(value: m, child: Text(_month(m))),
              ],
              onChanged: (m) => _scope(m, platform),
            ),
            TextButton.icon(
              onPressed: () => _show('全部流水', (_, _) => true),
              icon: const Icon(Icons.receipt_long_outlined),
              label: Text('全部明细 · ${r.entries.length}'),
            ),
          ],
        ),
        SegmentedButton<int>(
          showSelectedIcon: false,
          segments: [
            for (final (i, p) in [null, ...Platform.values].indexed)
              ButtonSegment(value: i, label: Text(_platform(p))),
          ],
          selected: {platform == null ? 0 : platform!.index + 1},
          onSelectionChanged: (v) =>
              _scope(month, v.first == 0 ? null : Platform.values[v.first - 1]),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 12),
          child: Text(
            [
              for (final e in r.coverage.entries)
                '${_platform(e.key)} ${_coverage(e.value)}${r.partialPlatforms.contains(e.key) ? "（不完整）" : ""}',
              for (final p in r.missingPlatforms) '${_platform(p)}未导入',
            ].join('   '),
            style: const TextStyle(color: Color(0xff52617c)),
          ),
        ),
        if (r.coverage.isEmpty)
          Center(
            child: OutlinedButton(
              onPressed: _import,
              child: const Text('当前平台暂无账单，补充导入'),
            ),
          )
        else ...[
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              gradient: const LinearGradient(
                colors: [_ink, Color(0xff364d9f)],
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
              ),
              borderRadius: BorderRadius.circular(22),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (!r.ready)
                  const Text(
                    '  暂算 · 仅汇总已确认的收支',
                    style: TextStyle(color: Color(0xffffde97)),
                  ),
                metric('实际总消费', r.totalCents, spent, main: true),
                const Divider(color: Colors.white24),
                Row(
                  children: [
                    Expanded(
                      child: metric(
                        '日常消费',
                        r.dailyCents,
                        (m, e) => spent(m, e) && !e.decision.oneOff,
                      ),
                    ),
                    Expanded(
                      child: metric(
                        '一次性消费',
                        r.oneOffCents,
                        (m, e) => spent(m, e) && e.decision.oneOff,
                      ),
                    ),
                  ],
                ),
                Row(
                  children: [
                    Expanded(child: metric('总收入', r.incomeCents, earned)),
                    Expanded(
                      child: metric(
                        '归属月结余',
                        r.balanceCents,
                        (m, e) => spent(m, e) || earned(m, e),
                      ),
                    ),
                  ],
                ),
                InkWell(
                  onTap: () =>
                      _show('收支依据', (m, e) => spent(m, e) || earned(m, e)),
                  child: Padding(
                    padding: const EdgeInsets.all(6),
                    child: Text(
                      '支出占收入  ${r.spendingRatioText}',
                      style: const TextStyle(color: Colors.white),
                    ),
                  ),
                ),
                const Padding(
                  padding: EdgeInsets.all(6),
                  child: Text(
                    '结余按消费归属月计算，不代表账户余额',
                    style: TextStyle(color: Color(0xffdae4ff), fontSize: 12),
                  ),
                ),
              ],
            ),
          ),
          if ((!widget.demo || sampleFiles) && r.entries.any(automatic))
            Wrap(
              spacing: 8,
              children: [
                for (final group in groups.entries)
                  TextButton(
                    onPressed: () => _show(group.key, (_, e) => group.value(e)),
                    child: Text(
                      '${group.key} · ${r.entries.where(group.value).length} 笔',
                    ),
                  ),
              ],
            ),
          if (comparison.comparable)
            card([
              Text(
                '日常消费较上月${comparison.dailySavedCents! >= 0 ? "减少" : "增加"} ${_money(comparison.dailySavedCents!.abs())}${comparison.dailyChangeBps == null ? "" : "  ·  环比 ${_percent(comparison.dailyChangeBps!)}"}',
              ),
              Wrap(
                children: [
                  for (final m in [comparison.previous, comparison.current])
                    TextButton(
                      onPressed: () {
                        _scope(m.month, platform);
                        _show(
                          '日常消费',
                          (m, e) => spent(m, e) && !e.decision.oneOff,
                        );
                      },
                      child: Text('${m.month.month}月 ${_money(m.dailyCents)}'),
                    ),
                ],
              ),
            ])
          else if (comparison.previous.coverage.isNotEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 12),
              child: Text('两月范围不一致或仍有未决项，暂不比较。'),
            ),
          for (final (name, items, select) in [
            ('待核对', r.pending, (MonthReport m) => m.pending),
            ('已忽略', r.ignored, (MonthReport m) => m.ignored),
            ('未结算', r.unsettled, (MonthReport m) => m.unsettled),
          ])
            if (items.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Material(
                  color: const Color(0xffffefd4),
                  borderRadius: BorderRadius.circular(16),
                  child: ListTile(
                    title: Text('$name · ${items.length} 笔'),
                    subtitle: Text(_money(_sum(items.values))),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () =>
                        _show(name, (m, e) => select(m).containsKey(e.id)),
                  ),
                ),
              ),
          card([
            const _Heading('消费分类'),
            const Text('按本人实际承担额 · 含一次性消费'),
            if (sorted.isEmpty)
              const Padding(
                padding: EdgeInsets.only(top: 12),
                child: Text('尚无已确认消费'),
              ),
            for (final item in sorted)
              InkWell(
                onTap: () => _show(
                  item.key.label,
                  (m, e) => spent(m, e) && e.decision.category == item.key,
                ),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  child: Column(
                    children: [
                      Row(
                        children: [
                          Expanded(child: Text(item.key.label)),
                          Text(_money(item.value)),
                          if (r.totalCents > 0)
                            Text(
                              '   ${(item.value / r.totalCents * 100).toStringAsFixed(1)}%',
                            ),
                        ],
                      ),
                      const SizedBox(height: 7),
                      LinearProgressIndicator(
                        minHeight: 7,
                        borderRadius: BorderRadius.circular(6),
                        value: r.totalCents == 0
                            ? 0
                            : item.value / r.totalCents,
                        color: item.key.index.isEven ? _blue : _sea,
                        backgroundColor: const Color(0xffe9edfa),
                      ),
                    ],
                  ),
                ),
              ),
          ]),
          card([
            const _Heading('每日消费趋势'),
            const Text('按原单日统计本人承担额 · 滑动选日，点金额查明细'),
            _Trend(
              r,
              days,
              (day) => _show(
                '${month!.month}月$day日',
                (m, e) => spent(m, e) && e.at.day == day,
              ),
            ),
          ]),
        ],
      ],
    );
  }
}

class _Heading extends StatelessWidget {
  const _Heading(this.title);
  final String title;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 6),
    child: Text(
      title,
      style: const TextStyle(
        fontWeight: FontWeight.bold,
        fontSize: 18,
        color: _ink,
      ),
    ),
  );
}

class _Trend extends StatefulWidget {
  const _Trend(this.report, this.days, this.open);
  final MonthReport report;
  final Map<int, int> days;
  final ValueChanged<int> open;
  @override
  State<_Trend> createState() => _TrendState();
}

class _TrendState extends State<_Trend> {
  int? selected;
  @override
  void didUpdateWidget(_Trend old) {
    super.didUpdateWidget(old);
    if (old.report.month != widget.report.month ||
        old.report.version != widget.report.version ||
        old.report.coverage.keys
            .toSet()
            .difference(widget.report.coverage.keys.toSet())
            .isNotEmpty ||
        old.report.coverage.length != widget.report.coverage.length) {
      selected = null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final report = widget.report, days = widget.days;
    final count = DateTime.utc(
      report.month.year,
      report.month.month + 1,
      0,
    ).day;
    final highest = days.values.fold(0, math.max);
    final peak = days.keys.where((i) => days[i] == highest).firstOrNull;
    final current = selected ?? peak ?? 1;
    bool known(int d) =>
        report.missingPlatforms.isEmpty &&
        report.coverage.values.every((s) => s.contains(d));
    final amount = days[current];
    final label =
        '$current日 · ${amount == null && !known(current) ? "覆盖未知" : _money(amount ?? 0)}${peak == current ? " · 最高" : ""}';
    void select(int day) => setState(() => selected = day.clamp(1, count));
    return Column(
      children: [
        Row(
          children: [
            IconButton(
              tooltip: '前一天',
              onPressed: current <= 1 ? null : () => select(current - 1),
              icon: const Icon(Icons.chevron_left),
            ),
            Expanded(
              child: TextButton(
                onPressed: amount == null ? null : () => widget.open(current),
                child: Text(label, textAlign: TextAlign.center),
              ),
            ),
            IconButton(
              tooltip: '后一天',
              onPressed: current == count ? null : () => select(current + 1),
              icon: const Icon(Icons.chevron_right),
            ),
          ],
        ),
        LayoutBuilder(
          builder: (ctx, box) {
            void point(Offset p) =>
                select((p.dx * count / box.maxWidth).floor() + 1);
            return GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapUp: (d) => point(d.localPosition),
              onHorizontalDragUpdate: (d) => point(d.localPosition),
              child: SizedBox(
                height: 118,
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    for (int day = 1; day <= count; day++)
                      Expanded(
                        child: Container(
                          color: day == current
                              ? const Color(0xffe7ecff)
                              : null,
                          alignment: Alignment.bottomCenter,
                          padding: const EdgeInsets.symmetric(horizontal: 1.5),
                          child: Column(
                            mainAxisAlignment: MainAxisAlignment.end,
                            children: [
                              if (!known(day))
                                Container(
                                  width: 4,
                                  height: 4,
                                  decoration: const BoxDecoration(
                                    shape: BoxShape.circle,
                                    color: Colors.blueGrey,
                                  ),
                                ),
                              const SizedBox(height: 4),
                              Container(
                                height: days[day] == null
                                    ? 2
                                    : math.max(
                                        4.0,
                                        days[day]! / math.max(1, highest) * 102,
                                      ),
                                decoration: BoxDecoration(
                                  color: days[day] == null
                                      ? Colors.black12
                                      : day == current
                                      ? _blue
                                      : _sea,
                                  borderRadius: BorderRadius.circular(3),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            );
          },
        ),
        LayoutBuilder(
          builder: (context, box) => SizedBox(
            height: 24,
            child: Stack(
              children: [
                for (final i in [1, 6, 11, 16, 21, if (count >= 30) 26, count])
                  Positioned(
                    left: ((i - 0.5) * box.maxWidth / count - 10).clamp(
                      0.0,
                      math.max(0.0, box.maxWidth - 20),
                    ),
                    width: 20,
                    child: Text(
                      '$i',
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                        fontSize: 12,
                        color: Colors.blueGrey,
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
        if (!report.complete)
          const Text('灰点表示覆盖不足，已有金额为暂算。', style: TextStyle(fontSize: 12)),
      ],
    );
  }
}

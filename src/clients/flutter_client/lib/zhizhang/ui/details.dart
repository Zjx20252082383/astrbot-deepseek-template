part of 'zhizhang_page.dart';

class _Details extends StatefulWidget {
  const _Details(this.page, this.report, this.filter);
  final _PageState page;
  final MonthReport report;
  final _Filter filter;
  @override
  State<_Details> createState() => _DetailsState();
}

class _DetailsState extends State<_Details> {
  _PageState get page => widget.page;
  final selected = <String>{};
  String query = '';
  @override
  void didUpdateWidget(_Details old) {
    super.didUpdateWidget(old);
    if (widget.report.version != old.report.version) selected.clear();
  }

  Future<void> _review(List<String> ids) async {
    final result = await page._route<_Edit>(_Review(page, ids));
    if (result == null || !mounted) return;
    await page._run(() async {
      await page.book.review(
        result.changes,
        notes: result.notes,
        remember: result.remember,
      );
      final report = page.book.report(
        widget.report.month,
        platform: page.platform,
      );
      final remaining = report.entries
          .where(
            (e) =>
                e.decision.purpose.isCredit && report.pending.containsKey(e.id),
          )
          .length;
      page.notice = remaining > 0
          ? '用途已保存。本月还有 $remaining 笔回款或退款待关联。展开对应明细，点「关联 AA 或退款」选择原单。'
          : '核对已保存，受影响月份已重算。可在右上角撤销。';
    });
  }

  Future<void> _allocate(String id) async {
    final link = await page._route<Link>(_Allocation(page, id));
    if (link == null || !mounted) return;
    await page._run(() async {
      await page.book.link(link.creditId, link.paymentId, link.cents);
      page.notice = '已关联，原消费月已重算。';
    });
  }

  Future<void> _unlink(Link link) async {
    if (!await _ask(
          context,
          '解除关联',
          '解除 ${_money(link.cents)} 的抵扣，原单本人承担额将增加，回款恢复待核对。',
        ) ||
        !mounted) {
      return;
    }
    await page._run(() async {
      await page.book.unlink(link.creditId, link.paymentId);
      page.notice = '已解除关联并重算';
    });
  }

  @override
  Widget build(BuildContext context) {
    final r = widget.report, filter = widget.filter;
    final list = r.entries.where((e) {
      final row = page.rows[e.id]!;
      return filter.includes(r, e) &&
          (query.isEmpty ||
              [
                _description(row.source),
                row.note,
                _label(e.decision),
                _money(e.cents),
                if (r.netCents[e.id] != null) _money(r.netCents[e.id]!),
                _time(e.at),
                row.source.reference ?? '',
                e.id,
              ].join(' ').toLowerCase().contains(query));
    }).toList()..sort((a, b) => b.at.compareTo(a.at));
    final links = <String, List<Link>>{};
    for (final l in r.links) {
      for (final id in [l.creditId, l.paymentId]) {
        (links[id] ??= []).add(l);
      }
    }
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
          child: TextField(
            onChanged: (s) => setState(() {
              query = s.trim().toLowerCase();
              selected.clear();
            }),
            decoration: const InputDecoration(
              isDense: true,
              prefixIcon: Icon(Icons.search),
              hintText: '搜商品、备注、日期、单号或金额',
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  '${_month(r.month)} · ${_platform(page.platform)}\n${filter.title} · ${list.length} 笔',
                ),
              ),
              TextButton(
                onPressed: list.isEmpty
                    ? null
                    : () => setState(() {
                        if (selected.isNotEmpty) {
                          selected.clear();
                        } else {
                          selected.addAll(
                            list
                                .where((e) => e.status == Status.settled)
                                .map((e) => e.id),
                          );
                        }
                      }),
                child: Text(selected.isNotEmpty ? '取消选择' : '全选已结算'),
              ),
            ],
          ),
        ),
        if (selected.isNotEmpty)
          FilledButton(
            onPressed: () => _review(selected.toList()),
            child: Text('批量核对 ${selected.length} 笔'),
          ),
        if (list.isEmpty)
          const Expanded(child: Center(child: Text('没有符合条件的流水')))
        else
          Expanded(
            child: ListView.builder(
              padding: const EdgeInsets.fromLTRB(10, 0, 10, 24),
              itemCount: list.length,
              itemBuilder: (ctx, i) {
                final e = list[i],
                    id = e.id,
                    row = page.rows[id]!,
                    s = row.source,
                    d = e.decision;
                final active = e.status == Status.settled;
                return Card(
                  color: Colors.white,
                  elevation: 0,
                  child: ExpansionTile(
                    key: ValueKey(id),
                    tilePadding: const EdgeInsets.symmetric(horizontal: 8),
                    leading: Checkbox(
                      value: selected.contains(id),
                      onChanged: active
                          ? (v) => setState(() {
                              if (v == true) {
                                selected.add(id);
                              } else {
                                selected.remove(id);
                              }
                            })
                          : null,
                    ),
                    title: Text(
                      _description(s),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    subtitle: Text(
                      [
                        '${_platform(e.platform)} · ${_time(e.at)}',
                        '${_direction(s.direction)} ${_money(e.cents)}',
                        if (r.netCents[id] != null)
                          '本人承担 ${_money(r.netCents[id]!)}',
                        if (r.pending[id] != null)
                          '待核对 ${_money(r.pending[id]!)}',
                        active ? _label(d) : s.rawStatus,
                      ].join('\n'),
                    ),
                    childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                    expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Text(
                        '本地账号 · 来源第 ${s.line} 行 · ${s.rawStatus}\n${s.description}',
                      ),
                      if (active && d.purpose == Purpose.expense && !d.oneOff)
                        const Text('偶尔才买？点「核对与编辑」开启「本笔为一次性消费」，从日常消费中扣除。'),
                      if (s.reference != null) Text('交易号 ${s.reference}'),
                      if (row.note.isNotEmpty) Text('备注 · ${row.note}'),
                      if (row.manual)
                        const Text('已人工核对')
                      else if (d.category != null)
                        const Text('导入时匹配同账号、商家和商品规则'),
                      for (final link in links[id] ?? <Link>[])
                        Builder(
                          builder: (_) {
                            final other = link.paymentId == id
                                ? link.creditId
                                : link.paymentId;
                            final linked = page.rows[other]!,
                                src = linked.source;
                            return Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  '关联 ${_money(link.cents)} · ${_platform(page.batches[linked.batch]!.platform)} · ${_time(src.at)}\n${_description(src)} · ${_label(linked.decision)} · 原始 ${_money(src.cents)}',
                                ),
                                TextButton(
                                  onPressed: () => _unlink(link),
                                  child: const Text('解除关联'),
                                ),
                              ],
                            );
                          },
                        ),
                      Wrap(
                        children: [
                          TextButton(
                            onPressed: () => _review([id]),
                            child: Text(active ? '核对与编辑' : '编辑备注'),
                          ),
                          if (active &&
                              (d.purpose.isCredit ||
                                  d.purpose == Purpose.expense))
                            TextButton(
                              onPressed: () => _allocate(id),
                              child: const Text('关联 AA 或退款'),
                            ),
                          TextButton(
                            onPressed: () => page._remove(
                              page.book.previewDeleteEntry(id),
                              '删除单笔交易',
                            ),
                            child: const Text('删除交易'),
                          ),
                        ],
                      ),
                    ],
                  ),
                );
              },
            ),
          ),
      ],
    );
  }
}

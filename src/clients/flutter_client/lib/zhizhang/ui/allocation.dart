part of 'zhizhang_page.dart';

class _Allocation extends StatefulWidget {
  const _Allocation(this.page, this.id);
  final _PageState page;
  final String id;
  @override
  State<_Allocation> createState() => _AllocationState();
}

class _AllocationState extends State<_Allocation> {
  _PageState get page => widget.page;
  String get id => widget.id;
  SavedRow get row => page.rows[id]!;
  bool get credit => row.decision.purpose.isCredit;
  final input = TextEditingController();
  String? selected;
  String query = '';
  late final remaining = {
    for (final item in page.rows.entries) item.key: item.value.source.cents,
  };
  final existing = <String>{};
  @override
  void initState() {
    super.initState();
    for (final l in page.book.links) {
      for (final i in [l.creditId, l.paymentId]) {
        remaining[i] = remaining[i]! - l.cents;
      }
      if (l.creditId == id) existing.add(l.paymentId);
      if (l.paymentId == id) existing.add(l.creditId);
    }
  }

  @override
  void dispose() {
    input.dispose();
    super.dispose();
  }

  int limit(String i) => math.min(remaining[id]!, remaining[i]!);
  int score(String i) {
    final a = row.source, b = page.rows[i]!.source;
    final days = a.at.difference(b.at).inDays.abs();
    return (a.product.isNotEmpty && a.product == b.product ? 100 : 0) +
        (a.merchant.isNotEmpty && a.merchant == b.merchant ? 50 : 0) +
        (remaining[i] == remaining[id] ? 20 : 0) +
        (page.rows[i]!.note.isNotEmpty && row.note == page.rows[i]!.note
            ? 15
            : 0) -
        math.min(days, 90);
  }

  @override
  Widget build(BuildContext context) {
    final list = page.rows.keys.where((i) {
      final other = page.rows[i]!, s = other.source;
      if (existing.contains(i) || limit(i) <= 0 || s.status != Status.settled) {
        return false;
      }
      if (credit
          ? other.decision.purpose != Purpose.expense
          : !other.decision.purpose.isCredit) {
        return false;
      }
      final c = credit ? row : other, p = credit ? other : row;
      if (c.decision.purpose == Purpose.refund &&
          c.source.at.isBefore(p.source.at)) {
        return false;
      }
      return '${s.description} ${other.note} ${_time(s.at)} ${_money(s.cents)}'
          .contains(query);
    }).toList()..sort((a, b) => score(b).compareTo(score(a)));
    final other = selected;
    final parts = input.text.split('.');
    final cents = RegExp(r'^\d{1,14}(\.\d{1,2})?$').hasMatch(input.text)
        ? int.parse(parts.first) * 100 +
              (parts.length == 1 ? 0 : int.parse(parts.last.padRight(2, '0')))
        : 0;
    final valid = other != null && cents > 0 && cents <= limit(other);
    final payment = credit ? other : id;
    return Scaffold(
      appBar: AppBar(title: Text(credit ? '选择消费原单' : '选择已核对的回款')),
      body: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '${_description(row.source)} · 可分配 ${_money(remaining[id]!)}',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                  const Text('按商品、商家、余额、备注及时间推荐，需手动确认。'),
                  TextField(
                    decoration: const InputDecoration(
                      hintText: '搜索其他月份或平台',
                      isDense: true,
                    ),
                    onChanged: (s) => setState(() {
                      query = s.trim();
                      selected = null;
                    }),
                  ),
                ],
              ),
            ),
            if (list.isEmpty)
              const Expanded(
                child: Center(child: Text('暂无可关联流水，请先核对消费、AA 回款或退款用途。')),
              )
            else
              Expanded(
                child: ListView.builder(
                  itemCount: list.length,
                  itemBuilder: (_, i) {
                    final k = list[i], r = page.rows[k]!;
                    return ListTile(
                      selected: k == selected,
                      title: Text(_description(r.source)),
                      subtitle: Text(
                        '${_platform(page.batches[r.batch]!.platform)} · ${_time(r.source.at)}\n${_label(r.decision)} · 剩余 ${_money(remaining[k]!)} ${r.note}',
                      ),
                      trailing: k == selected ? const Icon(Icons.check) : null,
                      onTap: () => setState(() {
                        selected = k;
                        input.text = _money(limit(k)).substring(1);
                      }),
                    );
                  },
                ),
              ),
            if (other != null)
              Flexible(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.all(14),
                  child: Column(
                    children: [
                      TextField(
                        controller: input,
                        keyboardType: const TextInputType.numberWithOptions(
                          decimal: true,
                        ),
                        onChanged: (_) => setState(() {}),
                        decoration: InputDecoration(
                          labelText: '分配金额（元）',
                          errorText: valid
                              ? null
                              : '请输入正金额，最多 ${_money(limit(other))}',
                        ),
                      ),
                      if (valid)
                        Text(
                          '${_month(page.rows[payment]!.source.at)}原单本人承担 ${_money(remaining[payment]!)} → ${_money(remaining[payment]! - cents)}',
                        ),
                      FilledButton(
                        onPressed: valid
                            ? () => Navigator.pop<Link>(context, (
                                creditId: credit ? id : other,
                                paymentId: payment!,
                                cents: cents,
                              ))
                            : null,
                        child: const Text('确认关联'),
                      ),
                    ],
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

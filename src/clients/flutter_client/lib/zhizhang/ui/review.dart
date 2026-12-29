part of 'zhizhang_page.dart';

// 线索只用于引导核对，不能把转账或红包直接计入收支。
String? _hint(SavedRow row) {
  final src = row.source;
  if (row.decision.purpose != Purpose.pending) return null;
  final value = '${src.description} ${row.note}';
  if (RegExp('借款|还款|借钱|还钱').hasMatch(value)) return '可能是借还款，本金不计入收入或消费。';
  if (RegExp('提现|充值到零钱|余额转出').hasMatch(value)) return '请核对是否为自有资金转移。';
  if (RegExp('AA|分摊|代付|垫付|代买', caseSensitive: false).hasMatch(value)) {
    return src.ledgerDirection == Direction.incoming
        ? '可能是 AA 回款，确认后还需关联原单。'
        : '如为垫付，先确认消费，再关联收回的款项。';
  }
  if (value.contains('红包')) return '红包可能是人情支出或回款，请按实际用途核对。';
  if (value.contains('转账')) return '请核对是否为分摊、借还款或自有资金转移。';
  return null;
}

typedef _Edit = ({
  Map<String, Decision> changes,
  Map<String, String> notes,
  RuleKey? remember,
});

class _Review extends StatefulWidget {
  const _Review(this.page, this.ids);
  final _PageState page;
  final List<String> ids;
  @override
  State<_Review> createState() => _ReviewState();
}

class _ReviewState extends State<_Review> {
  _PageState get page => widget.page;
  String get id => widget.ids.first;
  SavedRow get row => page.rows[id]!;
  bool get single => widget.ids.length == 1;
  late final key = page.book.keyOf(id);
  late final note = TextEditingController(text: single ? row.note : '');
  late final detail = TextEditingController(
    text: single ? row.decision.detail : '',
  );
  late Purpose? purpose = single ? row.decision.purpose : null;
  late Category? category = single ? row.decision.category : null;
  late bool oneOff = single && row.decision.oneOff;
  bool remember = false, includeManual = false;
  int range = 0;
  @override
  void dispose() {
    note.dispose();
    detail.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final active = row.source.status == Status.settled;
    final dirs = widget.ids
        .map((id) => page.rows[id]!.source.ledgerDirection)
        .toSet();
    final direction = dirs.length == 1 ? dirs.single : null;
    final expense = purpose == Purpose.expense;
    final canExpand = single && expense && key.merchant.isNotEmpty;
    final canSave = canExpand && key.product.isNotEmpty;
    final ids = [...widget.ids];
    if (canExpand && range != 0) {
      for (final item in page.rows.entries) {
        final src = item.value.source;
        if (item.key == id ||
            src.ledgerDirection != Direction.outgoing ||
            src.status != Status.settled) {
          continue;
        }
        final k = page.book.keyOf(item.key);
        if (k.platform != key.platform ||
            k.account != key.account ||
            k.merchant != key.merchant) {
          continue;
        }
        if (range == 1 && _month(src.at) != _month(row.source.at)) continue;
        ids.add(item.key);
      }
    }
    final manual = ids
        .where((i) => page.rows[i]!.manual && (!single || i != id))
        .toSet();
    if (!includeManual) ids.removeWhere(manual.contains);
    final linked = {
      for (final l in page.book.links) ...[l.creditId, l.paymentId],
    };
    final blocked =
        active &&
        ids.any(
          (i) =>
              linked.contains(i) && page.rows[i]!.decision.purpose != purpose,
        );
    final valid =
        !blocked &&
        ids.isNotEmpty &&
        (!active || purpose != null && (!expense || category != null));
    final names = category == null
        ? <String>{}
        : page.book.detailsFor(category!);
    void save() {
      final changes = <String, Decision>{};
      if (active) {
        for (final i in ids) {
          final previous = page.rows[i]!.decision;
          changes[i] = expense
              ? Decision(
                  Purpose.expense,
                  category: category,
                  detail: detail.text.trim().isEmpty
                      ? null
                      : detail.text.trim(),
                  oneOff: single
                      ? (i == id ? oneOff : previous.oneOff)
                      : oneOff || previous.oneOff,
                )
              : Decision(purpose!);
        }
      }
      final notes = <String, String>{if (single) id: note.text.trim()};
      Navigator.pop<_Edit>(context, (
        changes: changes,
        notes: notes,
        remember: canSave && remember ? key : null,
      ));
    }

    return Scaffold(
      appBar: AppBar(title: Text(single ? '核对交易' : '批量核对')),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: FilledButton(
            onPressed: valid ? save : null,
            child: Text('保存 ${ids.length} 笔'),
          ),
        ),
      ),
      body: ListView(
        padding: const EdgeInsets.all(18),
        children: [
          if (single) ...[
            _Heading(_description(row.source)),
            if (row.decision.suggested && !row.manual)
              const Text('根据交易类别、商家和商品推测，已计入消费，可在下方纠正。'),
            if (row.decision.unclassified)
              const Text('已计入消费，补充分类后可以查看更准确的分类占比。'),
            Text('${_time(row.source.at)} · ${_money(row.source.cents)}'),
          ],
          if (active) ...[
            const SizedBox(height: 16),
            const _Heading('交易用途'),
            if (single && _hint(row) != null)
              Text(_hint(row)!, style: const TextStyle(color: _sea)),
            if (direction == null) const Text('所选流水方向不同，仅可批量设置共同用途。'),
            Wrap(
              spacing: 6,
              children: [
                for (final p in [
                  Purpose.pending,
                  if (direction == Direction.outgoing) Purpose.expense,
                  if (direction == Direction.incoming) ...[
                    Purpose.income,
                    Purpose.share,
                    Purpose.refund,
                  ],
                  if (direction == Direction.neutral) Purpose.neutral,
                  Purpose.loan,
                  Purpose.transfer,
                  Purpose.ignored,
                ])
                  ChoiceChip(
                    label: Text(_purpose(p)),
                    selected: purpose == p,
                    onSelected: (_) => setState(() => purpose = p),
                  ),
              ],
            ),
            if (purpose?.isCredit == true) const Text('保存后展开明细，关联消费原单才会冲减。'),
            if (expense) ...[
              const SizedBox(height: 12),
              const _Heading('消费分类'),
              Wrap(
                spacing: 6,
                children: [
                  for (final c in Category.values)
                    ChoiceChip(
                      label: Text(c.label),
                      selected: category == c,
                      onSelected: (_) => setState(() {
                        if (category != c) detail.clear();
                        category = c;
                      }),
                    ),
                ],
              ),
              const SizedBox(height: 12),
              TextField(
                controller: detail,
                maxLength: 40,
                decoration: const InputDecoration(labelText: '二级分类（可选）'),
              ),
              Wrap(
                spacing: 5,
                children: [
                  for (final name in names)
                    ActionChip(
                      label: Text(name),
                      onPressed: () => detail.text = name,
                    ),
                ],
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(single ? '本笔为一次性消费' : '所选交易均标为一次性消费'),
                subtitle: Text(
                  single ? '保留在实际总消费中，从日常消费扣除' : '不开启时保留每笔原有的一次性标记',
                ),
                value: oneOff,
                onChanged: (v) => setState(() => oneOff = v),
              ),
              if (canExpand) ...[
                const _Heading('更正范围'),
                Text('同平台、同账号 · ${key.merchant}'),
                Wrap(
                  spacing: 6,
                  children: [
                    for (final (i, name) in ['仅本笔', '本月同商家', '历史同商家'].indexed)
                      ChoiceChip(
                        label: Text(name),
                        selected: range == i,
                        onSelected: (_) => setState(() {
                          range = i;
                          includeManual = false;
                        }),
                      ),
                  ],
                ),
                if (canSave)
                  CheckboxListTile(
                    contentPadding: EdgeInsets.zero,
                    value: remember,
                    onChanged: (v) => setState(() => remember = v == true),
                    title: const Text('记住分类供以后导入使用'),
                    subtitle: Text('仅精确匹配商品「${key.product}」，不沿用一次性标记。'),
                  ),
              ] else if (single)
                const Text('缺少独立商家信息，只更正本笔。'),
            ],
            if (manual.isNotEmpty) ...[
              CheckboxListTile(
                contentPadding: EdgeInsets.zero,
                value: includeManual,
                onChanged: (v) => setState(() => includeManual = v == true),
                title: Text('同时覆盖 ${manual.length} 笔已有人工更正'),
              ),
              for (final i in manual.take(3))
                Text(
                  '已核对 · ${_description(page.rows[i]!.source)} · ${_label(page.rows[i]!.decision)}',
                ),
            ],
            if (!single || range != 0) ...[
              _Heading('影响 ${ids.length} 笔'),
              for (final i in ids.take(3))
                Text(
                  '${_description(page.rows[i]!.source)} · ${_money(page.rows[i]!.source.cents)}',
                ),
            ],
            if (blocked)
              const Text(
                '已有回款关联，改变用途前请先解除关联。',
                style: TextStyle(color: Colors.red),
              ),
          ],
          if (single)
            Padding(
              padding: const EdgeInsets.only(top: 16),
              child: TextField(
                controller: note,
                maxLength: 300,
                decoration: const InputDecoration(labelText: '本笔备注'),
              ),
            ),
        ],
      ),
    );
  }
}

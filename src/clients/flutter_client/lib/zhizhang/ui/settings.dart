part of 'zhizhang_page.dart';

class _Settings extends StatefulWidget {
  const _Settings(this.book);
  final BillRepository book;
  @override
  State<_Settings> createState() => _SettingsState();
}

class _SettingsState extends State<_Settings> {
  BillRepository get book => widget.book;
  Category category = Category.food;
  bool busy = false;
  Future<void> write(Future<void> Function() task) async {
    if (!mounted || busy) return;
    setState(() => busy = true);
    try {
      await task();
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('未能保存，请核对分类或重新打开账本。')));
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> edit({String? from, bool remove = false, RuleKey? key}) async {
    var cat = key == null ? category : book.rules[key]!.category!;
    var name = key == null ? '' : book.rules[key]!.detail ?? '';
    final used =
        from != null &&
        (book.rows.values.any(
              (r) => r.decision.category == cat && r.decision.detail == from,
            ) ||
            book.rules.values.any(
              (d) => d.category == cat && d.detail == from,
            ));
    if (remove && !used) {
      if (await _ask(context, '删除二级分类', '确认删除「$from」？')) {
        await write(() => book.deleteUnusedDetail(cat, from!));
      }
      return;
    }
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, update) => AlertDialog(
          scrollable: true,
          title: Text(
            key != null
                ? '修改规则'
                : remove
                ? '迁移并删除'
                : from == null
                ? '新增二级分类'
                : '重命名二级分类',
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (key != null)
                DropdownButton<Category>(
                  value: cat,
                  items: [
                    for (final c in Category.values)
                      DropdownMenuItem(value: c, child: Text(c.label)),
                  ],
                  onChanged: (v) => update(() => cat = v!),
                ),
              if (used) Text('所有「$from」交易和规则将迁移至新名称，保留备注和一次性标记。'),
              TextFormField(
                initialValue: name,
                maxLength: 40,
                decoration: InputDecoration(labelText: remove ? '迁移到' : '二级分类'),
                onChanged: (v) => update(() => name = v.trim()),
              ),
              Wrap(
                children: [
                  for (final n in book.detailsFor(cat))
                    if (n != from)
                      TextButton(
                        onPressed: () {
                          name = n;
                          Navigator.pop(ctx, true);
                        },
                        child: Text('使用 $n'),
                      ),
                ],
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: key == null && (name.isEmpty || name == from)
                  ? null
                  : () => Navigator.pop(ctx, true),
              child: const Text('确认保存'),
            ),
          ],
        ),
      ),
    );
    if (confirmed == true) {
      await write(
        () => key != null
            ? book.changeRule(
                key,
                Decision(
                  Purpose.expense,
                  category: cat,
                  detail: name.isEmpty ? null : name,
                ),
              )
            : book.changeDetail(cat, from: from, to: name),
      );
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: !busy,
    child: Scaffold(
      appBar: AppBar(title: const Text('分类与规则')),
      body: IgnorePointer(
        ignoring: busy,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (busy) const LinearProgressIndicator(),
            const _Heading('二级分类'),
            Wrap(
              spacing: 6,
              children: [
                for (final c in Category.values)
                  ChoiceChip(
                    label: Text(c.label),
                    selected: category == c,
                    onSelected: (_) => setState(() => category = c),
                  ),
              ],
            ),
            for (final n in book.detailsFor(category))
              ListTile(
                title: Text(n),
                onTap: () => edit(from: n),
                trailing: IconButton(
                  tooltip: '删除分类',
                  onPressed: () => edit(from: n, remove: true),
                  icon: const Icon(Icons.delete_outline),
                ),
              ),
            OutlinedButton(
              onPressed: () => edit(),
              child: const Text('新增二级分类'),
            ),
            const SizedBox(height: 22),
            const _Heading('以后导入时使用的规则'),
            const Text('在核对消费时勾选记住分类。点规则可编辑，修改或删除规则不会追溯改变已有交易。'),
            for (final item in book.rules.entries)
              ListTile(
                title: Text('${item.key.merchant} · ${item.key.product}'),
                subtitle: Text(
                  '${_platform(item.key.platform)} · ${item.key.account} · ${_label(item.value)}',
                ),
                onTap: () => edit(key: item.key),
                trailing: IconButton(
                  tooltip: '删除规则',
                  onPressed: () async {
                    if (await _ask(context, '删除规则', '以后导入将不再使用此规则。')) {
                      await write(() => book.changeRule(item.key, null));
                    }
                  },
                  icon: const Icon(Icons.delete_outline),
                ),
              ),
          ],
        ),
      ),
    ),
  );
}

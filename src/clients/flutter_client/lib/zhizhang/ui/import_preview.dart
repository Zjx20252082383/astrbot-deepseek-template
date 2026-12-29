part of 'zhizhang_page.dart';

String _accountLabel(Iterable<String> known, String id) {
  if (id == accountId('常用账号')) return '常用账号';
  final index = known.toSet().toList().indexOf(id);
  return index < 0 ? '本地账号' : '本地账号 ${index + 1}';
}

class _Account extends StatefulWidget {
  const _Account(this.current, this.known);
  final String current;
  final Set<String> known;
  @override
  State<_Account> createState() => _AccountState();
}

class _AccountState extends State<_Account> {
  late final name = TextEditingController(
    text: widget.current.startsWith('saved:') ? '' : widget.current,
  );
  late String? saved = widget.current.startsWith('saved:')
      ? widget.current.substring(6)
      : null;
  @override
  void dispose() {
    name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('导入月账单')),
    body: ListView(
      padding: const EdgeInsets.all(22),
      children: [
        const _Heading('选择本地账号别名'),
        const Text('同一平台的同一账号请始终用同一个别名，避免重复入账。无需输入真实账号。'),
        const SizedBox(height: 20),
        TextField(
          controller: name,
          maxLength: 32,
          decoration: const InputDecoration(labelText: '本地别名'),
          onChanged: (_) => setState(() => saved = null),
        ),
        Wrap(
          spacing: 8,
          children: [
            for (final v in widget.known)
              ChoiceChip(
                label: Text(_accountLabel(widget.known, v)),
                selected: saved == v,
                onSelected: (active) => setState(() {
                  name.clear();
                  saved = active ? v : null;
                }),
              ),
          ],
        ),
        const SizedBox(height: 18),
        FilledButton(
          onPressed: saved == null && name.text.trim().isEmpty
              ? null
              : () => Navigator.pop(
                  context,
                  saved == null ? name.text.trim() : 'saved:$saved',
                ),
          child: const Text('选择单月文件'),
        ),
        const Text(
          '微信 XLSX / 支付宝 CSV · 不超过 8 MiB\n仅支持未加密的单月导出文件。',
          textAlign: TextAlign.center,
        ),
      ],
    ),
  );
}

String _kind(ChangeKind k) => ['新增', '重复', '状态或描述变化', '待匹配', '冲突'][k.index];

class _Preview extends StatefulWidget {
  const _Preview(this.p, this.rows, this.book, {required this.sampleFiles});
  final bool sampleFiles;
  final ImportPreview p;
  final Map<String, SavedRow> rows;
  final BillRepository book;
  @override
  State<_Preview> createState() => _PreviewState();
}

class _PreviewState extends State<_Preview> {
  final resolve = <int, String?>{};
  ChangeKind? filter;
  @override
  Widget build(BuildContext context) {
    final p = widget.p, f = p.file;
    final changes = filter == null
        ? p.changes
        : p.changes.where((c) => c.kind == filter).toList();
    final blocked = f.issues.isNotEmpty || p.count(ChangeKind.conflict) > 0;
    final remaining = p.count(ChangeKind.uncertain) - resolve.length;
    final used = {
      for (final c in p.changes)
        if (c.localId != null) c.localId!,
      ...resolve.values.whereType<String>(),
    };
    return Scaffold(
      appBar: AppBar(title: const Text('导入预览')),
      bottomNavigationBar: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Row(
            children: [
              TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('取消导入'),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: FilledButton(
                  onPressed: blocked || remaining > 0
                      ? null
                      : () => Navigator.pop(context, resolve),
                  child: Text(
                    blocked
                        ? '请核对来源后重选'
                        : remaining > 0
                        ? '还有 $remaining 笔待匹配'
                        : '确认合并',
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
      body: ListView.builder(
        padding: const EdgeInsets.all(16),
        itemCount: 1 + f.issues.length + changes.length,
        itemBuilder: (ctx, i) {
          if (i == 0) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _Heading(
                  '${_platform(f.platform)} · ${f.month == null ? "月份未知" : _month(f.month!)}',
                ),
                Text(
                  '${widget.sampleFiles ? '示例账本' : _accountLabel(widget.book.batches.values.map((b) => b.account), f.account)} · ${f.firstDay == null ? "覆盖未知" : "覆盖 ${f.firstDay}–${f.lastDay} 日"} · 有效 ${f.rows.length} 笔',
                ),
                for (final d in Direction.values)
                  Text(
                    '${_direction(d)}  ${f.total(d).count} 笔   ${_money(f.total(d).cents)}',
                  ),
                const Text('明确消费自动计入，待分类也计入支出。用途不清的转账和红包可稍后核对。'),
                if (p.replayed) const Text('文件已导入，再次确认不会重复计入。'),
                Wrap(
                  spacing: 6,
                  children: [
                    for (final k in ChangeKind.values)
                      FilterChip(
                        selected: filter == k,
                        label: Text('${_kind(k)} ${p.count(k)}'),
                        onSelected: (v) =>
                            setState(() => filter = v ? k : null),
                      ),
                  ],
                ),
                if (f.issues.isNotEmpty)
                  Text(
                    '异常 ${f.issues.length} 项',
                    style: const TextStyle(color: Colors.red),
                  ),
              ],
            );
          }
          if (i <= f.issues.length) {
            final issue = f.issues[i - 1];
            return Text(
              '${issue.line == 0 ? "文件" : "第 ${issue.line} 行"} · ${issue.reason}',
            );
          }
          final c = changes[i - 1 - f.issues.length], s = c.source;
          final old = widget.rows[c.localId];
          final rule = c.kind == ChangeKind.add
              ? widget.book.suggestion(f, s)
              : null;
          return Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text('第 ${s.line} 行 · ${_kind(c.kind)} · ${_money(s.cents)}'),
                  Text(
                    '${_time(s.at)} · ${_direction(s.direction)}\n${_description(s)} · ${s.rawStatus}',
                  ),
                  if (rule != null)
                    Text(
                      '${rule.suggested ? '建议复核' : '自动识别'} · ${_label(rule)}',
                    ),
                  if (c.reason.isNotEmpty)
                    Text(
                      c.reason,
                      style: const TextStyle(color: Colors.deepOrange),
                    ),
                  if (old != null &&
                      (c.kind == ChangeKind.update ||
                          c.kind == ChangeKind.conflict))
                    Text(
                      '原记录 · ${old.source.rawStatus} · ${old.source.description} · ${_label(old.decision)}',
                    ),
                  if (c.kind == ChangeKind.uncertain) ...[
                    for (final id in c.candidates)
                      Builder(
                        builder: (_) {
                          final row = widget.rows[id]!, src = row.source;
                          final selected = resolve[s.line] == id;
                          return OutlinedButton(
                            onPressed:
                                (!selected && used.contains(id)) ||
                                    src.status != s.status ||
                                    src.refund != s.refund
                                ? null
                                : () => setState(() => resolve[s.line] = id),
                            child: Text(
                              '${selected ? "✓ " : ""}匹配 $id · ${_description(src)} · ${src.rawStatus} · ${_label(row.decision)} ${row.note}',
                            ),
                          );
                        },
                      ),
                    OutlinedButton(
                      onPressed: () => setState(() => resolve[s.line] = null),
                      child: Text(
                        '${resolve.containsKey(s.line) && resolve[s.line] == null ? "✓ " : ""}作为新交易',
                      ),
                    ),
                  ],
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

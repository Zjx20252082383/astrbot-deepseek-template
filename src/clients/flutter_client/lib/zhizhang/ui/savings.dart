part of 'zhizhang_page.dart';

class _SavingsPage extends StatefulWidget {
  const _SavingsPage(this.data);
  final Savings data;
  @override
  State<_SavingsPage> createState() => _SavingsPageState();
}

class _SavingsPageState extends State<_SavingsPage> {
  Savings get data => widget.data;
  final caps = <SavingOption, int>{};
  final invalid = <SavingOption>{};
  late int goal;
  SavingPlan? plan;

  @override
  void initState() {
    super.initState();
    goal = data.goal ?? 0;
    for (final o in data.options.where((o) => o.suggested)) {
      caps[o] = o.swap ? o.maxMeals : o.available;
    }
  }

  int _amount(String raw) {
    final m = RegExp(r'^(\d{1,10})(?:\.(\d{1,2}))?$').firstMatch(raw.trim());
    return m == null
        ? 0
        : int.parse(m[1]!) * 100 + int.parse((m[2] ?? '').padRight(2, '0'));
  }

  String _decimal(int n) =>
      '${n ~/ 100}.${(n % 100).toString().padLeft(2, '0')}';

  Widget _option(SavingOption o) {
    final selected = caps.containsKey(o);
    final maximum = o.swap ? o.maxMeals : o.available;
    return Column(
      children: [
        CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(o.label),
          subtitle: Text(
            o.swap
                ? '每次预计省 ${yuan(o.perMeal)}，可替换 $maximum 次'
                : '共 ${yuan(o.group.amount)}，其中 ${yuan(o.available)} 可参与试算',
          ),
          value: selected,
          onChanged: (value) => setState(() {
            plan = null;
            invalid.remove(o);
            if (value == true) {
              caps[o] = maximum;
            } else {
              caps.remove(o);
            }
          }),
        ),
        if (selected)
          TextFormField(
            key: ObjectKey(o),
            initialValue: o.swap ? '$maximum' : _decimal(maximum),
            keyboardType: TextInputType.numberWithOptions(decimal: !o.swap),
            decoration: InputDecoration(
              labelText: o.swap ? '最多换几次' : '最多愿意少花多少',
              suffixText: o.swap ? '次' : '元',
              errorText: invalid.contains(o)
                  ? '请输入大于零且不超过上述范围的${o.swap ? "次数" : "金额"}'
                  : null,
              border: const OutlineInputBorder(),
            ),
            onChanged: (s) => setState(() {
              plan = null;
              final n = o.swap ? int.tryParse(s) ?? 0 : _amount(s);
              if (n < 1 || n > maximum) {
                invalid.add(o);
              } else {
                invalid.remove(o);
                caps[o] = n;
              }
            }),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final a = data.daily;
    final result = plan;
    return Scaffold(
      appBar: AppBar(title: const Text('省钱方案')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(18, 4, 18, 28),
          children: [
            Text(
              '${_month(a.now.month)} · ${_platform(a.platform)} · 日常消费 ${yuan(a.current.amount)}',
              style: const TextStyle(fontWeight: FontWeight.w600, color: _ink),
            ),
            if (!a.now.ready) Text(a.warning),
            const SizedBox(height: 16),
            TextFormField(
              initialValue: goal > 0 ? _decimal(goal) : '',
              autofocus: goal == 0,
              keyboardType: const TextInputType.numberWithOptions(
                decimal: true,
              ),
              decoration: const InputDecoration(
                labelText: '下月想少花多少',
                suffixText: '元',
                hintText: '例如 100',
                border: OutlineInputBorder(),
              ),
              onChanged: (s) => setState(() {
                goal = _amount(s);
                plan = null;
              }),
            ),
            const SizedBox(height: 12),
            FilledButton(
              onPressed: goal > 0 && caps.isNotEmpty && invalid.isEmpty
                  ? () => setState(() {
                      FocusScope.of(context).unfocus();
                      plan = data.generate(goal, caps);
                    })
                  : null,
              child: Text(result == null ? '按下面的选择试算' : '重新试算'),
            ),
            if (result != null)
              Card(
                margin: const EdgeInsets.symmetric(vertical: 12),
                color: const Color(0xffe4f4f1),
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        result.summary,
                        style: const TextStyle(
                          color: _ink,
                          fontWeight: FontWeight.bold,
                          fontSize: 17,
                        ),
                      ),
                      for (final line in result.lines) ...[
                        const Divider(),
                        Text(line.text, style: const TextStyle(height: 1.5)),
                        for (final ref in [
                          line.option.group.evidence(line.option.label),
                          if (line.option.swap && !line.option.quoted)
                            a.comparableMeals('食堂').evidence('食堂'),
                        ])
                          TextButton(
                            onPressed: () => Navigator.pop(context, ref),
                            child: Text('查看${ref.label} · ${ref.ids.length} 笔'),
                          ),
                      ],
                      const Text('按本月同等消费规模估算，未计入一次性支出。'),
                    ],
                  ),
                ),
              ),
            const SizedBox(height: 12),
            const _Heading('愿意调整的支出'),
            const Text('只勾选愿意调整的部分，其他支出照旧。可改金额或次数后再算。'),
            if (data.keep.isNotEmpty) Text('已保留 ${data.keep.join("、")}'),
            if (data.options.isEmpty)
              const Text('目前没有可调整的明细。可以补充分类，或在对话里更新保留条件。')
            else if (caps.isEmpty)
              const Text('请选一项愿意调整的支出。', style: TextStyle(color: _sea)),
            for (final o in data.options) _option(o),
          ],
        ),
      ),
    );
  }
}

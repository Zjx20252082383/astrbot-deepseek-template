part of 'zhizhang_page.dart';

class _SavingsPage extends StatefulWidget {
  const _SavingsPage(this.plans);
  final FormalPlans plans;
  @override
  State<_SavingsPage> createState() => _SavingsPageState();
}

class _SavingsPageState extends State<_SavingsPage> {
  FormalPlans get plans => widget.plans;
  Savings get data => plans.data;
  final caps = <SavingOption, int>{};
  late final omitted = Set.of(plans.excluded);
  late final fixed = Set.of(plans.halves);
  final invalid = <SavingOption>{};
  final scroll = ScrollController();
  late int goal;
  int revision = 0;
  PlanDraft? plan;
  String? notice;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    goal = data.goal ?? 0;
    for (final o in data.options.where(plans.selectedByDefault)) {
      caps[o] = plans.defaultCap(o);
    }
  }

  @override
  void dispose() {
    scroll.dispose();
    super.dispose();
  }

  int _amount(String raw) {
    final m = RegExp(r'^(\d{1,10})(?:\.(\d{1,2}))?$').firstMatch(raw.trim());
    return m == null
        ? 0
        : int.parse(m[1]!) * 100 + int.parse((m[2] ?? '').padRight(2, '0'));
  }

  String _decimal(int n) =>
      '${n ~/ 100}.${(n % 100).toString().padLeft(2, '0')}';

  void _edited() {
    plan = null;
    notice = null;
  }

  Future<void> _save(Future<PlanDraft> Function() operation) async {
    if (busy) return;
    FocusScope.of(context).unfocus();
    setState(() {
      busy = true;
      notice = null;
    });
    try {
      final result = await operation();
      if (mounted) setState(() => plan = result);
    } on StateError catch (error) {
      if (mounted) setState(() => notice = error.message);
    } catch (_) {
      if (mounted) setState(() => notice = '方案未能保存，请检查本机存储后重试。');
    } finally {
      if (mounted) {
        setState(() => busy = false);
        if (scroll.hasClients) scroll.jumpTo(0);
      }
    }
  }

  Future<void> _adopt(PlanDraft draft) async {
    final accepted = await _ask(
      context,
      '确认采纳这套方案？',
      '${_month(plans.targetMonth)} · ${_platform(data.daily.platform)}\n'
          '预测基准 ${yuan(draft.baseline)}。'
          '${draft.excluded.isEmpty ? "" : "仅本次排除 ${draft.excluded.join("、")}。"}'
          '目标少花 ${yuan(draft.goal)}。\n${draft.summary}\n'
          '${draft.lines.join("\n")}\n'
          '${plans.adopted == null ? "" : "将替换同月同范围的已采纳方案，旧方案仍可回看。"}仅在本机保存。',
      action: '确认采纳',
    );
    if (!accepted || !mounted || plan != draft) return;
    await _save(() async {
      await plans.adopt(draft);
      return draft;
    });
  }

  Future<void> _history({bool showAdopted = false}) async {
    final adopted = plans.adopted;
    final drafts = plans.history;
    if (adopted != null) {
      drafts.removeWhere((d) => d.id == adopted.id);
      drafts.insert(0, adopted);
    }
    final draft = await showModalBottomSheet<PlanDraft>(
      context: context,
      showDragHandle: true,
      useSafeArea: true,
      builder: (context) => ListView(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 24),
        children: [
          _Heading('${_month(plans.targetMonth)} · 方案记录'),
          for (final d in drafts)
            ExpansionTile(
              initiallyExpanded: showAdopted && d.id == adopted?.id,
              title: Text(
                '${d.id == adopted?.id ? "已采纳 · " : ""}目标 ${yuan(d.goal)} · 第 ${d.number} 套',
              ),
              subtitle: Text(
                [
                  d.summary,
                  if (d.excluded.isNotEmpty) '排除 ${d.excluded.join("、")}',
                  for (final e in d.caps.entries)
                    d.halves.contains(e.key)
                        ? '${e.key}减半'
                        : '${e.key}最多 ${e.key == "外卖换食堂" ? "${e.value} 次" : yuan(e.value)}',
                ].join(' · '),
              ),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              childrenPadding: const EdgeInsets.all(12),
              children: [
                Text('预测基准 ${yuan(d.baseline)}'),
                if (d.keep.isNotEmpty) Text('保留 ${d.keep.join("、")}'),
                for (final entry in d.caps.entries.where(
                  (e) => !d.halves.contains(e.key),
                ))
                  Text(
                    '${entry.key}上限 ${entry.key == "外卖换食堂" ? "${entry.value} 次" : yuan(entry.value)}',
                  ),
                for (final line in d.lines) Text(line),
                if (!plans.matchesLedger(d))
                  const Text('基准账单已变化，仅供回看。请重新试算。')
                else if (plans.restore(d) == null)
                  const Text('与当前保留项、单价或调整范围不符，仅供回看。')
                else
                  TextButton(
                    onPressed: () => Navigator.pop(context, d),
                    child: const Text('载入这套方案'),
                  ),
              ],
            ),
        ],
      ),
    );
    if (!mounted || draft == null) return;
    final limits = plans.restore(draft);
    if (limits == null) return;
    setState(() {
      revision++;
      caps
        ..clear()
        ..addAll(limits);
      invalid.clear();
      omitted
        ..clear()
        ..addAll(draft.excluded);
      fixed
        ..clear()
        ..addAll(draft.halves);
      goal = draft.goal;
      plan = draft;
      notice = null;
    });
    scroll.jumpTo(0);
  }

  Widget _result(PlanDraft draft) {
    final selected = plans.adopted?.id == draft.id;
    final short = draft.saved < draft.goal;
    final options = {for (final o in data.options) o.label: o};
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 12),
      color: const Color(0xffe4f4f1),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '${selected ? "已采纳" : "草案"} · 同条件第 ${draft.number} 套 / 最多 3 套',
              style: const TextStyle(color: _sea),
            ),
            const SizedBox(height: 8),
            Text(
              draft.summary,
              style: const TextStyle(
                color: _ink,
                fontWeight: FontWeight.bold,
                fontSize: 17,
              ),
            ),
            for (final (index, line) in draft.lines.indexed) ...[
              const Divider(),
              Text(line, style: const TextStyle(height: 1.5)),
              if (options[draft.sources[index]] case final option?)
                for (final ref in [
                  option.group.evidence(option.label),
                  if (option.swap && !option.quoted)
                    data.daily.comparableMeals('食堂').evidence('食堂'),
                ])
                  TextButton(
                    onPressed: () => Navigator.pop(context, ref),
                    child: Text('查看${ref.label} · ${ref.ids.length} 笔'),
                  ),
            ],
            if (draft.projected.isNotEmpty)
              ExpansionTile(
                key: ValueKey(draft.id),
                tilePadding: EdgeInsets.zero,
                title: const Text('核对下月预计支出'),
                children: [
                  for (final entry in draft.projected.entries)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 4),
                      child: Row(
                        children: [
                          Expanded(child: Text(entry.key)),
                          Text(yuan(entry.value)),
                        ],
                      ),
                    ),
                  const Divider(),
                  Row(
                    children: [
                      const Expanded(child: Text('合计')),
                      Text(yuan(draft.baseline - draft.saved)),
                    ],
                  ),
                ],
              ),
            const Text('按本月同等消费规模估算，未计入一次性支出。'),
            if (!data.daily.now.ready)
              const Text('账单尚未核对完整，暂算结果不能采纳。')
            else if (short)
              TextButton(
                onPressed: () => setState(() {
                  goal = draft.saved;
                  revision++;
                  _edited();
                  notice = '已调整目标，请核对后重新试算。';
                }),
                child: Text('将目标调为 ${yuan(draft.saved)}'),
              ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              children: [
                if (!selected && !short && data.daily.now.ready)
                  FilledButton(
                    onPressed: () => _adopt(draft),
                    child: const Text('采纳这套方案'),
                  ),
                if (!short)
                  OutlinedButton(
                    onPressed: () => _save(
                      () => plans.generate(
                        goal,
                        caps,
                        alternative: true,
                        omit: omitted,
                        halve: fixed,
                      ),
                    ),
                    child: const Text('换一套'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _basis() {
    final baseline = plans.baseline(omitted);
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 10),
      color: const Color(0xffedf6f5),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '预测基准 ${yuan(baseline)}',
              style: const TextStyle(
                fontSize: 17,
                color: _ink,
                fontWeight: FontWeight.bold,
              ),
            ),
            for (final k in omitted)
              Text('排除 $k ${yuan(data.daily.items[k]!.amount)} · 不计入节省'),
            if (goal > 0 && baseline >= goal)
              Text('目标支出 ${yuan(baseline - goal)}'),
            for (final k in fixed)
              Text(
                '$k固定减半 · ${data.daily.items[k]!.count} → ${data.daily.items[k]!.count ~/ 2} 笔',
              ),
            if (plans.uncertain)
              const Text(
                '部分条件无法唯一对应，请核对排除项和调整方式。',
                style: TextStyle(color: Color(0xff95481b)),
              ),
            if (plans.excludable.isNotEmpty)
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: const Text('调整下月不再发生的支出'),
                subtitle: const Text('按整项排除，仅用于预测，不改账本。'),
                children: [
                  for (final k in plans.excludable)
                    CheckboxListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text('$k · ${yuan(data.daily.items[k]!.amount)}'),
                      value: omitted.contains(k),
                      onChanged: (v) => setState(() {
                        _edited();
                        if (v == true) {
                          omitted.add(k);
                          fixed.remove(k);
                          caps.removeWhere((o, _) => o.label == k);
                          invalid.removeWhere((o) => o.label == k);
                        } else {
                          omitted.remove(k);
                        }
                      }),
                    ),
                ],
              ),
          ],
        ),
      ),
    );
  }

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
            _edited();
            invalid.remove(o);
            if (value == true) {
              caps[o] = maximum;
            } else {
              caps.remove(o);
              fixed.remove(o.label);
            }
          }),
        ),
        if (selected && o.canHalve)
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: Text('固定减半 · ${o.group.count} → ${o.group.count ~/ 2} 笔'),
            subtitle: Text('按原均价预计省 ${yuan(o.halfAmount)}'),
            value: fixed.contains(o.label),
            onChanged: (value) => setState(() {
              _edited();
              invalid.remove(o);
              if (value) {
                fixed.add(o.label);
                caps[o] = o.halfAmount;
              } else {
                fixed.remove(o.label);
              }
            }),
          ),
        if (selected && !fixed.contains(o.label))
          TextFormField(
            key: ValueKey((revision, o)),
            initialValue: o.swap ? '${caps[o]}' : _decimal(caps[o]!),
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
              _edited();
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
    final adopted = plans.adopted;
    return PopScope(
      canPop: !busy,
      child: Scaffold(
        appBar: AppBar(
          title: const Text('省钱方案'),
          actions: [
            if (plans.history.isNotEmpty)
              TextButton(
                onPressed: busy ? null : _history,
                child: const Text('历史方案'),
              ),
          ],
        ),
        body: SafeArea(
          child: IgnorePointer(
            ignoring: busy,
            child: SingleChildScrollView(
              controller: scroll,
              padding: const EdgeInsets.fromLTRB(18, 4, 18, 28),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    '${_month(a.now.month)} · ${_platform(a.platform)} · 日常消费 ${yuan(a.current.amount)}',
                    style: const TextStyle(
                      fontWeight: FontWeight.w600,
                      color: _ink,
                    ),
                  ),
                  if (!a.now.ready) Text(a.warning),
                  if (adopted != null)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.check_circle, color: _sea),
                      title: Text(
                        '${_month(plans.targetMonth)}已采纳 · 预计少花 ${yuan(adopted.saved)}',
                      ),
                      subtitle: Text(
                        plans.matchesLedger(adopted)
                            ? '查看已保存的方案和调整依据'
                            : '基准账单已变化，请重新核对',
                      ),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => _history(showAdopted: true),
                    ),
                  if (plans.fromChat)
                    const Text(
                      '已参考本次对话，请核对目标和下方勾选项。',
                      style: TextStyle(color: _sea),
                    ),
                  if (plans.protectedNote.isNotEmpty) Text(plans.protectedNote),
                  _basis(),
                  if (data.limit != null) Text('对话中的换餐上限：${data.limit} 次'),
                  const SizedBox(height: 16),
                  TextFormField(
                    key: ValueKey(revision),
                    initialValue: goal > 0 ? _decimal(goal) : '',
                    autofocus:
                        goal == 0 && adopted == null && plans.history.isEmpty,
                    keyboardType: const TextInputType.numberWithOptions(
                      decimal: true,
                    ),
                    decoration: InputDecoration(
                      labelText: '下月想少花多少',
                      suffixText: '元',
                      hintText: '例如 100',
                      helperText: '目标月 ${_month(plans.targetMonth)} · 试算后可确认采纳',
                      border: const OutlineInputBorder(),
                    ),
                    onChanged: (s) => setState(() {
                      goal = _amount(s);
                      _edited();
                    }),
                  ),
                  const SizedBox(height: 12),
                  FilledButton(
                    onPressed:
                        goal > 0 &&
                            caps.isNotEmpty &&
                            invalid.isEmpty &&
                            !busy &&
                            plans.current
                        ? () => _save(
                            () => plans.generate(
                              goal,
                              caps,
                              omit: omitted,
                              halve: fixed,
                            ),
                          )
                        : null,
                    child: Text(
                      busy
                          ? '正在保存…'
                          : plan == null
                          ? '按下面的选择试算'
                          : '重新试算',
                    ),
                  ),
                  if (!plans.current) const Text('请重新打开账本后再保存方案。'),
                  if (notice != null)
                    Text(
                      notice!,
                      style: const TextStyle(color: Color(0xff95481b)),
                    ),
                  if (plan case final draft?) _result(draft),
                  const SizedBox(height: 12),
                  const _Heading('愿意调整的支出'),
                  const Text('只勾选愿意调整的部分，其他支出照旧。可改金额或次数后再算。'),
                  if (data.options.isEmpty)
                    const Text('目前没有可调整的明细。可以补充分类，或在对话里更新保留条件。')
                  else if (caps.isEmpty)
                    const Text('请选一项愿意调整的支出。', style: TextStyle(color: _sea)),
                  for (final o in data.options.where(
                    (o) => !omitted.contains(o.label),
                  ))
                    _option(o),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

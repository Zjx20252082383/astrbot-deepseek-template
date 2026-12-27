part of 'controller.dart';

// Only entering the plan page reads the user's words. No plan or extracted
// constraint is added to the conversational prompt or written back to a turn.
extension FormalPlanning on Conversation {
  FormalPlans formalPlans(Analysis a) {
    if (!_owns(a) || a.now.version != book.version) {
      throw StateError('账本已更新，请重新打开');
    }
    final turns = _active(a).toList().reversed;
    final online = turns.any((r) => r['diagnostic']?['reason'] == 'ok');
    // Preserve offline-only clarifications, including short replies to a
    // missing price question. Online turns have no local planner snapshot.
    var state = online ? <String, dynamic>{} : _state(a);
    for (final turn in turns) {
      if (!online) break;
      final diagnostic = turn['diagnostic'];
      if (diagnostic != null && diagnostic['reason'] != 'ok') continue;
      if (turn['intent'] == 'voice' || turn['intent'] == 'scope') continue;
      final raw = turn['question'];
      if (raw is! String || raw.isEmpty) continue;
      final text = parseTurn(raw).question;
      final q = _normalize(text);
      if (RegExp('上月|上个月|去年|环比|比上').hasMatch(q)) continue;
      state = _applyConditions(a, text, state);
      if (RegExp('^(取消试算|不试算了|停止试算|取消省钱目标)').hasMatch(q)) continue;
      final fields = _constraints(q);
      // A follow-up can omit "省钱目标". Only accept a standalone revision,
      // so changes to shopping budgets and meal prices stay separate.
      if (state['goal'] != null) {
        for (final clause in text.split(RegExp(r'[，,。！？!?；;\n]'))) {
          final change = RegExp(
            r'^(?:那就|那|就|还是|我想|我)?(?:改成|改为|调到|降到)(\d{1,7})(?:\.(\d{1,2}))?(?:元|块)(?:吧|好了|就行了?)?$',
          ).firstMatch(_normalize(clause));
          if (change != null) fields['goal'] = _cents(change);
        }
      }
      if (fields.containsKey('keep')) {
        final keep = _list(state, 'keep')..addAll(_list(fields, 'keep'));
        _putList(state, 'keep', keep);
        fields.remove('keep');
      }
      if (fields.containsKey('limit') &&
          !RegExp('外卖|食堂|换餐|换成|换到|换[0-9]|那就[0-9]').hasMatch(q)) {
        fields.remove('limit');
      }
      if (RegExp('还有什么办法|其他办法|也可以调整').hasMatch(q)) {
        state.remove('method');
      }
      state.addAll(fields);
    }
    final data = savings(a, conditions: state);
    final locked = _Allocation(data.daily, state).locked;
    final protected = <String>{
      ...data.keep,
      for (final row in data.daily.current.rows)
        if (locked[row.id]! > 0 &&
            !data.keep.contains(_item(row)) &&
            !data.keep.contains(categoryOf(row)))
          '${_item(row)} ${yuan(locked[row.id]!)}',
    };
    return FormalPlans._(
      book,
      data,
      protected,
      state.isNotEmpty,
      state['method'] == 'shop' || state['method'] == 'both',
    );
  }
}

class PlanDraft {
  PlanDraft._(this.record);
  final Map<String, dynamic> record;
  String get id => record['id'];
  String get conditions => record['conditions'];
  int get goal => record['goal'];
  int get saved => record['saved'];
  int get number => record['number'];
  int get baseline => record['baseline'];
  String get summary => record['summary'];
  List<String> get lines => List<String>.from(record['lines']);
  List<String> get sources => List<String>.from(record['sources']);
  Map<String, int> get caps => Map<String, int>.from(record['caps']);
  List<String> get keep => List<String>.from(record['keep']);
}

class FormalPlans {
  FormalPlans._(
    this._book,
    this.data,
    this.protected,
    this.fromChat,
    this.shoppingApproved,
  );
  final bool shoppingApproved;
  bool selectedByDefault(SavingOption option) =>
      option.group.rows.first.decision.category == Category.shopping
      ? shoppingApproved
      : option.suggested;
  final BillRepository _book;
  final Savings data;
  final Set<String> protected;
  final bool fromChat;
  Analysis get _daily => data.daily;
  DateTime get targetMonth =>
      DateTime.utc(_daily.now.month.year, _daily.now.month.month + 1);
  String get _scope =>
      '${period(targetMonth)}/${_daily.platform?.name ?? "combined"}/daily';
  bool get current =>
      _book.archiveReady &&
      _book.archive.open &&
      _book.version == _daily.now.version;
  Iterable<Map<String, dynamic>> get _records =>
      _book.archive.plans.reversed.where((r) => r['scope'] == _scope);
  List<PlanDraft> get history =>
      _records.where((r) => r['id'] != null).map(PlanDraft._).toList();
  PlanDraft? get adopted {
    final id = _records
        .where((r) => r['adopted'] != null)
        .firstOrNull?['adopted'];
    return history.where((d) => d.id == id).firstOrNull;
  }

  // Revalidate the actual daily basis, not the global database revision.
  // Importing an unrelated month must not erase the three-choice limit.
  late final String _basis = sha256
      .convert(
        utf8.encode(
          jsonEncode([
            _daily.now.ready,
            for (final row
                in (_daily.current.rows.toList()
                  ..sort((a, b) => a.id.compareTo(b.id))))
              [row.id, _daily.now.netCents[row.id], itemOf(row)],
          ]),
        ),
      )
      .toString();
  bool matchesLedger(PlanDraft draft) => draft.record['basis'] == _basis;

  String _key(int goal, Map<SavingOption, int> caps) {
    final options = caps.keys.toList()
      ..sort((a, b) => a.label.compareTo(b.label));
    return jsonEncode([
      goal,
      protected.toList()..sort(),
      for (final o in options) [o.label, caps[o], if (o.swap) o.canteenPrice],
    ]);
  }

  Map<SavingOption, int>? restore(PlanDraft draft) {
    if (!matchesLedger(draft)) return null;
    final limits = draft.caps;
    final caps = {
      for (final o in data.options)
        if (limits.containsKey(o.label)) o: limits[o.label]!,
    };
    if (!_validCaps(caps) || caps.length != limits.length) {
      return null;
    }
    // A new conversation can have fewer restrictions. Never re-enable an
    // unavailable option or reuse a calculation at a different meal price.
    if (caps.keys.where((o) => o.swap).firstOrNull?.canteenPrice !=
        draft.record['canteenPrice']) {
      return null;
    }
    return caps;
  }

  bool _validCaps(Map<SavingOption, int> caps) =>
      caps.isNotEmpty &&
      caps.entries.every(
        (e) =>
            data.options.contains(e.key) &&
            e.value > 0 &&
            e.value <= (e.key.swap ? e.key.maxMeals : e.key.available),
      );

  // Use different sources of savings, never tiny changes to the same split.
  Iterable<SavingPlan> _choices(int goal, Map<SavingOption, int> caps) sync* {
    final first = data.generate(goal, caps);
    yield first;
    if (first.saved < goal) return;
    for (final o in data.options.where(caps.containsKey)) {
      final single = data.generate(goal, {o: caps[o]!});
      if (single.saved >= goal) yield single;
    }
    for (final line in first.lines) {
      final remaining = Map.of(caps)..remove(line.option);
      final other = data.generate(goal, remaining);
      if (other.saved >= goal) yield other;
    }
  }

  Map<String, dynamic> get _header => {
    'type': 'saving_plan',
    'scope': _scope,
    'version': _daily.now.version,
    'months': [_daily.now.month.toIso8601String()],
  };

  Future<void> _write(Map<String, dynamic> record) async {
    final previous = _records.firstOrNull?['event'];
    bool valid() => current && previous == _records.firstOrNull?['event'];
    if (!valid()) throw StateError('账本已变化');
    await _book.archive.save({..._header, ...record}, valid);
    if (!current || _records.firstOrNull?['event'] != record['event']) {
      throw StateError('方案已更新，请重新查看');
    }
  }

  Future<PlanDraft> generate(
    int goal,
    Map<SavingOption, int> limits, {
    bool alternative = false,
  }) async {
    final caps = Map.of(limits);
    if (!current || goal <= 0 || !_validCaps(caps)) {
      throw StateError('请核对目标和调整上限');
    }
    final key = _key(goal, caps);
    final previous = history
        .where((d) => d.conditions == key && matchesLedger(d))
        .toList();
    if (!alternative && previous.isNotEmpty) return previous.first;
    if (previous.length >= 3) throw StateError('相同条件下已展示三套，请回看历史或调整条件。');
    final seen = previous.map((d) => d.record['actions']).toSet();
    for (final plan in _choices(goal, caps)) {
      final actions = jsonEncode(
        plan.lines.map((l) => l.option.label).toList()..sort(),
      );
      if (seen.contains(actions)) continue;
      final id = AnalysisArchive.id();
      final record = {
        'event': id,
        'id': id,
        'conditions': key,
        'basis': _basis,
        'number': previous.length + 1,
        'actions': actions,
        'goal': goal,
        'baseline': plan.baseline,
        'saved': plan.saved,
        'caps': {for (final o in caps.keys) o.label: caps[o]},
        'canteenPrice': caps.keys
            .where((o) => o.swap)
            .firstOrNull
            ?.canteenPrice,
        'keep': protected.toList(),
        'summary': plan.summary,
        'lines': [for (final line in plan.lines) line.text],
        'sources': [for (final line in plan.lines) line.option.label],
      };
      await _write(record);
      return PlanDraft._(record);
    }
    throw StateError('当前条件下没有找到明显不同的达标方案。可回看历史或调整条件。');
  }

  Future<void> adopt(PlanDraft draft) async {
    if (!current || !_daily.now.ready) throw StateError('请先核对完整账单');
    final saved = history.where((d) => d.id == draft.id).firstOrNull;
    if (saved == null || restore(saved) == null || saved.saved < saved.goal) {
      throw StateError('请按当前条件重新试算');
    }
    if (adopted?.id == saved.id) return;
    await _write({'event': AnalysisArchive.id(), 'adopted': saved.id});
  }
}

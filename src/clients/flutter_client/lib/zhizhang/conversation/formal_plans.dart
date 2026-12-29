part of 'controller.dart';

// Only entering the plan page reads the user's words. No plan or extracted
// constraint is added to the conversational prompt or written back to a turn.
class _Forecast {
  _Forecast(this.daily);
  final Analysis daily;
  final excluded = <String>{};
  final halves = <String>{};
  final descriptions = <String, String>{};
  final caps = <String, int>{};
  bool uncertain = false;
  bool onlyNamed = false;
  bool allowShopping = false;

  bool names(String q, String label) {
    final row = daily.items[label]!.rows.first;
    return (row.decision.detail?.isNotEmpty == true &&
            q.contains(row.decision.detail!)) ||
        q.contains(_item(row)) ||
        q.contains(categoryOf(row)) ||
        _aliases.entries.any(
          (e) => e.value == categoryOf(row) && q.contains(e.key),
        ) ||
        (row.decision.detail?.contains('咖啡') == true && q.contains('咖啡'));
  }

  // This runs only after the user opens the form. A uniquely identified
  // payment may be referred to in a later turn by its user-supplied name.
  void read(String text, Map<String, dynamic> state) {
    String? last;
    for (final m in RegExp(
      r'([^，,。！？!?；;\n]+)([，,。！？!?；;\n]?)',
    ).allMatches(text)) {
      final q = _normalize(m[1]!);
      if (q.isEmpty ||
          m[2] == '?' ||
          m[2] == '？' ||
          RegExp('如果|要是|能不能|可不可以|是否|可能|也许|是不是|真的|为什么|吗|不确定|要不要|不是说|怎么')
              .hasMatch(q)) {
        last = null;
        continue;
      }
      if (RegExp('其他(?:的|消费|支出)?(?:都)?(?:不动|照旧|不变)').hasMatch(q)) {
        onlyNamed = true;
        allowShopping = false;
      }
      final named = daily.items.keys.where((k) => names(q, k)).toList();
      final money = _cash.allMatches(q).toList();
      final amount = money.length == 1 ? _cents(money.single) : null;
      final matches = amount == null
          ? <String>[]
          : daily.items.keys.where((k) {
              final g = daily.items[k]!;
              return (named.isEmpty || named.contains(k)) &&
                  (g.amount == amount ||
                      g.rows.any((r) => daily.now.netCents[r.id] == amount));
            }).toList();
      String? label = named.length == 1 && money.isEmpty ? named.single : null;
      if (matches.length == 1 && daily.items[matches.single]!.count == 1) {
        label = matches.single;
        final description = RegExp(r'(?:是|用来|买了)([^，。]+)$').firstMatch(q)?[1];
        if (description != null) descriptions[label] = description;
      }
      if (named.isEmpty && money.isEmpty) {
        final refs = descriptions.keys.where((k) {
          final description = descriptions[k]!;
          final tail = description.split('的').last;
          return tail.length >= 2 && q.contains(tail);
        }).toList();
        if (refs.length == 1) label = refs.single;
      }
      final restore = RegExp('不再排除|不要排除|别排除|不排除|算回来|算回去|重新计入|还是要买').hasMatch(q);
      final omit = RegExp(
        '排除|剔除|不计入|不算入|下个?月(?:就|也)?不(?:会|用|需|打算)?再?(?:买|花|付|缴|交|发生|有)',
      ).hasMatch(q);
      if (restore || omit) {
        if (named.isEmpty &&
            money.isEmpty &&
            (RegExp('^(?:下个?月|这笔|那笔|先排除|排除掉)').hasMatch(q))) {
          label ??= last;
        }
        if (label == null ||
            (daily.items[label]!.count > 1 && !q.contains('全部'))) {
          uncertain = true;
        } else if (restore) {
          excluded.remove(label);
        } else {
          excluded.add(label);
          halves.remove(label);
          caps.remove(label);
        }
      }
      last = label;
      if (RegExp(
            '^(?:我|那|现在|这次|那就)?(?:同意|可以|愿意)?(?:只)?(?:调整|减|动|加上|考虑)购物|购物(?:消费)?(?:也)?(?:可以|愿意)(?:调整|少花|削减|减)',
          ).hasMatch(q) &&
          !RegExp('不|别|拒绝').hasMatch(q)) {
        allowShopping = true;
      }
      if (RegExp('购物.*(?:不能动|别动|不动|不想|不调整)').hasMatch(q)) allowShopping = false;
      if (named.length != 1) {
        if (q.contains('减半')) uncertain = true;
        continue;
      }
      final key = named.single;
      final entry = daily.items[key]!.rows.first;
      final fixed = RegExp(r'(?:减半|减少一半|少(?:喝|买|点|花)一半)(?:吧|了|就行)?$')
          .hasMatch(q);
      final cap = RegExp(
        r'(?:最多|上限|至多)(?:省|少花|减少?|为)?(\d{1,7})(?:\.(\d{1,2}))?(?:元|块)',
      ).firstMatch(q);
      if (RegExp('不要|不想|取消|不再|不减|不能|别|不动|照旧|保留|不调整|不愿|拒绝|不接受').hasMatch(q)) {
        halves.remove(key);
        caps.remove(key);
      } else if (fixed || cap != null) {
        final keep = _list(state, 'keep')
          ..remove(_item(entry))
          ..remove(entry.decision.detail);
        _putList(state, 'keep', keep);
        state.remove('method');
        if (entry.decision.category == Category.shopping) allowShopping = true;
        excluded.remove(key);
        if (fixed) {
          halves.add(key);
          caps.remove(key);
        } else {
          halves.remove(key);
          caps[key] = _cents(cap!);
        }
      }
    }
  }
}

extension FormalPlanning on Conversation {
  FormalPlans formalPlans(Analysis a) {
    if (!_owns(a) || a.now.version != book.version) {
      throw StateError('账本已更新，请重新打开');
    }
    var forecast = _Forecast(a.dailyBasis);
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
      if (RegExp('^(取消试算|不试算了|停止试算|取消省钱目标)').hasMatch(q)) {
        forecast = _Forecast(a.dailyBasis);
        continue;
      }
      final fields = _constraints(q);
      int? revisedGoal;
      // A follow-up can omit "省钱目标". Only accept a standalone revision,
      // so changes to shopping budgets and meal prices stay separate.
      if (state['goal'] != null) {
        for (final clause in text.split(RegExp(r'[，,。！？!?；;\n]'))) {
          final change = RegExp(
            r'^(?:那就|那|就|还是|我想|我)?(?:改成|改为|调到|降到)(\d{1,7})(?:\.(\d{1,2}))?(?:元|块)(?:吧|好了|就行了?)?$',
          ).firstMatch(_normalize(clause));
          if (change != null) revisedGoal = _cents(change);
        }
      }
      // _applyConditions already handles protection clause by clause.
      // Joining clauses can attach "不动" to the next, unrelated subject.
      fields.remove('keep');
      if (fields.containsKey('limit') &&
          !RegExp('外卖|食堂|换餐|换成|换到|换[0-9]|那就[0-9]').hasMatch(q)) {
        fields.remove('limit');
      }
      if (RegExp('还有什么办法|其他办法|也可以调整').hasMatch(q)) {
        state.remove('method');
      }
      // Keep an explicit monthly goal even when a different clause also
      // sets a category ceiling. Neither monetary cap is a meal count.
      final clauses = text.split(RegExp(r'[，,。！？!?；;\n]')).map(_normalize);
      bool categoryCap(String clause) =>
          RegExp(r'(?:最多|至多)(?:省|少花|减少?)\d').hasMatch(clause) &&
          forecast.daily.items.keys.any((key) => forecast.names(clause, key));
      if (clauses.any(categoryCap)) {
        fields.remove('goal');
        for (final clause in clauses.where((q) => !categoryCap(q))) {
          final goal = _constraints(clause)['goal'];
          if (goal != null) fields['goal'] = goal;
        }
      }
      for (final clause in clauses.where(
        (q) => RegExp('外卖|换餐|换成|换到|换[0-9]').hasMatch(q),
      )) {
        final limit = _constraints(clause)['limit'];
        if (limit != null) fields['limit'] = limit;
      }
      if (revisedGoal != null) fields['goal'] = revisedGoal;
      forecast.read(text, state);
      if (!forecast.allowShopping &&
          (fields['method'] == 'both' || fields['method'] == 'shop')) {
        fields.remove('method');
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
      state.isNotEmpty ||
          forecast.excluded.isNotEmpty ||
          forecast.halves.isNotEmpty ||
          forecast.caps.isNotEmpty,
      online
          ? forecast.allowShopping && !_noPause(state)
          : state['method'] == 'shop' || state['method'] == 'both',
      forecast,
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
  Map<String, int> get projected =>
      Map<String, int>.from(record['projected'] ?? const {});
  Set<String> get excluded => _list(record, 'excluded');
  Set<String> get halves => _list(record, 'halves');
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
    this._forecast,
  );
  final bool shoppingApproved;
  final _Forecast _forecast;
  late final excluded = _forecast.excluded.where(excludable.contains).toSet();
  late final halves = {
    for (final o in data.options)
      if (o.canHalve && _forecast.halves.contains(o.label)) o.label,
  };
  late final excludable = {
    for (final o in data.options)
      if (!o.swap &&
          o.group.amount == o.available &&
          o.group.count == _daily.items[o.label]?.count)
        o.label,
  };
  bool get uncertain =>
      _forecast.uncertain ||
      excluded.length != _forecast.excluded.length ||
      halves.length != _forecast.halves.length ||
      _forecast.caps.keys.any(
        (k) => !data.options.any(
          (o) => o.label == k && _forecast.caps[k]! <= o.available,
        ),
      );
  int baseline(Set<String> omitted) =>
      _daily.current.amount -
      omitted.fold<int>(0, (n, k) => n + _daily.items[k]!.amount);
  int defaultCap(SavingOption o) => o.swap
      ? o.maxMeals
      : halves.contains(o.label)
      ? o.halfAmount
      : (_forecast.caps[o.label] ?? o.available).clamp(0, o.available);
  bool selectedByDefault(SavingOption option) {
    if (excluded.contains(option.label) || defaultCap(option) == 0) {
      return false;
    }
    if (halves.contains(option.label) ||
        _forecast.caps.containsKey(option.label)) {
      return true;
    }
    if (option.group.rows.first.decision.category == Category.shopping) {
      return shoppingApproved;
    }
    if (_forecast.onlyNamed) return option.swap && data.limit != null;
    return option.suggested;
  }

  final BillRepository _book;
  final Savings data;
  final Set<String> protected;
  String get protectedNote {
    final named = protected.where(
      (name) => !_forecast.onlyNamed || name != '其他',
    );
    return [
      if (named.isNotEmpty) '已保留 ${named.join("、")}。',
      if (_forecast.onlyNamed) '其他支出保持不变。',
    ].join();
  }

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

  String _key(
    int goal,
    Map<SavingOption, int> caps,
    Set<String> omitted,
    Set<String> fixed,
  ) {
    final options = caps.keys.toList()
      ..sort((a, b) => a.label.compareTo(b.label));
    return jsonEncode([
      goal,
      protected.toList()..sort(),
      if (omitted.isNotEmpty) ['excluded', omitted.toList()..sort()],
      if (fixed.isNotEmpty) ['halves', fixed.toList()..sort()],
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
    if (!_validCaps(caps) ||
        caps.length != limits.length ||
        !_validForecast(caps, draft.excluded, draft.halves) ||
        baseline(draft.excluded) != draft.baseline) {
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

  bool _validForecast(
    Map<SavingOption, int> caps,
    Set<String> omitted,
    Set<String> fixed,
  ) =>
      excludable.containsAll(omitted) &&
      !caps.keys.any((o) => omitted.contains(o.label)) &&
      fixed.every(
        (k) => caps.keys.any(
          (o) => o.label == k && o.canHalve && caps[o] == o.halfAmount,
        ),
      );

  bool _validCaps(Map<SavingOption, int> caps) =>
      caps.isNotEmpty &&
      caps.entries.every(
        (e) =>
            data.options.contains(e.key) &&
            e.value > 0 &&
            e.value <= (e.key.swap ? e.key.maxMeals : e.key.available),
      );

  // Use different sources of savings, never tiny changes to the same split.
  Iterable<SavingPlan> _choices(
    int goal,
    Map<SavingOption, int> caps,
    Set<String> omitted,
    Set<String> fixed,
  ) sync* {
    SavingPlan trial(Map<SavingOption, int> choices) =>
        data.generate(goal, choices, halves: fixed, excluded: omitted);
    final required = {
      for (final o in caps.keys)
        if (fixed.contains(o.label)) o: caps[o]!,
    };
    final first = trial(caps);
    yield first;
    if (first.saved < goal) return;
    for (final o in data.options.where(caps.containsKey)) {
      final single = trial({...required, o: caps[o]!});
      if (single.saved >= goal) yield single;
    }
    for (final line in first.lines) {
      if (required.containsKey(line.option)) continue;
      final remaining = Map.of(caps)..remove(line.option);
      final other = trial(remaining);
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
    Set<String>? omit,
    Set<String>? halve,
  }) async {
    final caps = Map.of(limits);
    final omitted = Set.of(omit ?? excluded);
    final fixed = Set.of(
      halve ?? halves.where((k) => caps.keys.any((o) => o.label == k)).toSet(),
    );
    for (final o in caps.keys.where((o) => fixed.contains(o.label))) {
      if (caps[o]! >= o.halfAmount && caps[o]! <= o.available) {
        caps[o] = o.halfAmount;
      }
    }
    if (!current ||
        goal <= 0 ||
        !_validCaps(caps) ||
        !_validForecast(caps, omitted, fixed)) {
      throw StateError('请核对目标和调整上限');
    }
    final key = _key(goal, caps, omitted, fixed);
    final previous = history
        .where((d) => d.conditions == key && matchesLedger(d))
        .toList();
    if (!alternative && previous.isNotEmpty) return previous.first;
    if (previous.length >= 3) throw StateError('相同条件下已展示三套，请回看历史或调整条件。');
    final seen = previous.map((d) => d.record['actions']).toSet();
    for (final plan in _choices(goal, caps, omitted, fixed)) {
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
        'projected': plan.projected,
        if (omitted.isNotEmpty) 'excluded': omitted.toList(),
        if (fixed.isNotEmpty) 'halves': fixed.toList(),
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

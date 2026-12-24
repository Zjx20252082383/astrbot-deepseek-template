part of 'controller.dart';

// Only these structured conditions can leave the device. The actual purpose,
// row IDs and the candidate set for an ambiguous reference stay in the archive.
const _label = {
  'delivery': '可比外卖',
  'canteen': '可比食堂',
  'tea': '奶茶',
  'dinner': '聚餐',
};
const adviceLabels = {
  'meal': '换餐',
  'price': '比价',
  'track': '记录核对',
  'pause': '推迟购买',
};
String consultationLabel(String code) =>
    _label[code] ?? Category.values.byName(code).label;

String _item(Entry e) => switch (e.decision.detail) {
  '奶茶咖啡' => '奶茶',
  final String s when topics.contains(s) => s,
  _ => categoryOf(e),
};
Map<String, Group> _groups(Analysis a) => {
  for (final g in a.categories.values) g.rows.first.decision.category!.name: g,
  'delivery': a.comparableMeals('外卖'),
  'canteen': a.comparableMeals('食堂'),
  'tea': a.current.where((e) => _item(e) == '奶茶'),
  'dinner': a.current.where((e) => _item(e) == '聚餐'),
};
const _aliases = {
  '购物': '购物消费',
  '餐饮': '餐饮美食',
  '娱乐': '休闲娱乐',
  '交通': '交通出行',
  '教育': '学习教育',
  '社交': '人情社交',
  '生活费': '日常生活',
};
final _subjects = {..._aliases.keys, ...topics.where((s) => s != 'all'), '游戏'};
Set<String> _list(Map state, String key) =>
    Set<String>.from(state[key] ?? const []);
void _putList(Map state, String key, Set<String> values) {
  if (values.isEmpty) {
    state.remove(key);
  } else {
    state[key] = values.toList();
  }
}

bool _declinesCanteen(String q) => RegExp(
  '不(?:太)?(?:想|愿意?|方便|能|打算|考虑|要)(?:再|经常)?(?:去|吃|去吃|换成|换到|改吃|改去|把外卖换成)?食堂|没(?:时间|空)去食堂|食堂(?:太远|不方便|去不了)|不想换餐',
).hasMatch(q);

Set<String> _refusals(String q) {
  const no = '没(?:有)?(?:时间|空|精力)|不(?:太)?(?:想|愿意?|打算|需要|方便|考虑|能|要)|别|拒绝';
  const prefix = '(?:$no)(?:再|去|做|额外|手动|自己|每天|逐笔|每次|花时间|专门|让我|都|点外卖)*';
  return {
    if (RegExp('$prefix(?:比价|比较价格|对比价格|比价格|对比实付|比较实付)|比价(?:太麻烦|没时间|就算了)')
        .hasMatch(q))
      'price',
    if (RegExp('$prefix(?:记账|记帐|记录|记下|记价格|记每笔)|(?:记账|记帐)(?:太麻烦|就算了)')
        .hasMatch(q))
      'track',
    if (_declinesCanteen(q)) 'meal',
  };
}

bool _blocksSwap(Map s) =>
    _list(s, 'rejected').contains('meal') ||
    _list(s, 'keep').any(['外卖', '食堂', '餐饮美食'].contains);
bool _noPrice(Map s) =>
    _list(s, 'rejected').contains('price') ||
    s['priceChoice'] == false ||
    _list(s, 'keep').any(['外卖', '餐饮美食'].contains);
bool _noPause(Map s) =>
    _list(s, 'keep').contains('购物消费') || _list(s, 'rejected').contains('pause');
bool _hasNecessary(Map s) =>
    (s['facts'] as Map?)?.isNotEmpty == true || s['pending'] != null;
bool _necessary(String q) =>
    !RegExp('不是必|并非必|非必|是否|是不是|有必要吗|能不能省|可以省吗|可能|假如|如果').hasMatch(q) &&
    RegExp('必须|必需|必要|刚需|不能省|不能削减|不能动|别动|省不了|要保留').hasMatch(q);

final _cash = RegExp(r'(?<![\d.])(\d{1,7})(?:\.(\d{1,2}))?(?:元|块)');
int _cents(RegExpMatch m) =>
    int.parse(m[1]!) * 100 + int.parse((m[2] ?? '').padRight(2, '0'));
final _day = RegExp(r'(\d{1,2})(?:号|日)(?!常)');
bool _clarifyingDay(String q) =>
    RegExp(r'^(?:是)?(?:本月)?\d{1,2}(?:号|日)(?:的)?(?:那笔|这笔)?$').hasMatch(q);

/// The only source of protected amounts. A category, a row and a portion of
/// that row can overlap. Each net payment contributes at most once.
class _Allocation {
  _Allocation(this.a, this.state) {
    final keep = _list(state, 'keep');
    final pending = _list(state['pending'] ?? {}, 'ids');
    for (final e in a.current.rows) {
      final n = a.now.netCents[e.id]!;
      final full =
          keep.contains(categoryOf(e)) ||
          keep.contains(_item(e)) ||
          keep.contains(e.decision.detail) ||
          pending.contains(e.id);
      final part = state['facts']?[e.id]?['cents'] as int? ?? 0;
      locked[e.id] = full ? n : part.clamp(0, n);
    }
  }
  final Analysis a;
  final Map state;
  final locked = <String, int>{};
  int available(Entry e) => a.now.netCents[e.id]! - locked[e.id]!;
  int remaining(Group g) => g.rows.fold(0, (n, e) => n + available(e));
  Group untouched(Group g) => g.where((e) => locked[e.id] == 0);
  Map<String, String> scopes(Map<String, Group> groups) => {
    for (final entry in groups.entries)
      if (entry.value.rows.any(
        (e) => (state['facts']?[e.id]?['cents'] ?? 0) > 0,
      ))
        entry.key: remaining(entry.value) == 0 ? 'all' : 'some',
  };
  String breakdown() {
    final parts = <String, int>{};
    for (final e in a.current.rows) {
      if (available(e) > 0) {
        final item = _item(e);
        parts[item] = (parts[item] ?? 0) + available(e);
      }
    }
    final rest = remaining(a.current);
    final detail = parts.entries
        .map((e) => '${e.key}${e.key == "聚餐" ? "本人承担" : ""}${yuan(e.value)}')
        .join('、');
    return '除保留项外还有${yuan(rest)}${detail.isEmpty ? "" : "（$detail）"}';
  }
}

Iterable<String> _definiteClauses(String text) => text
    .split(RegExp('[，,。！？!?；;]'))
    .map(_normalize)
    .where(
      (clause) =>
          clause.isNotEmpty &&
          !RegExp('如果|要是|也许|可能|考虑一下|能不能|是不是|吗|不确定|不代表|并非|不是不').hasMatch(clause),
    );

void _updateRefusals(Map<String, dynamic> state, Iterable<String> clauses) {
  final rejected = _list(state, 'rejected');
  final explicit = <String>{};
  for (final clause in clauses) {
    explicit.addAll(_refusals(clause));
    final yes = RegExp(
      r'^(?:现在|这次|我|我现在)?(周末|工作日)?(?:可以|愿意|同意)(?:再|手动)?(比价|记账|去食堂)了?$',
    ).firstMatch(clause);
    if (yes != null) {
      final key = const {'比价': 'price', '记账': 'track', '去食堂': 'meal'}[yes[2]]!;
      if (yes[1] != null) {
        if (rejected.contains(key)) {
          (state['exceptions'] ??= <String, dynamic>{})[key] = yes[1];
        }
      } else {
        rejected.remove(key);
        state['exceptions']?.remove(key);
        if (key == 'price') state.remove('priceChoice');
      }
    }
  }
  rejected.addAll(explicit);
  for (final key in explicit) {
    state['exceptions']?.remove(key);
  }
  _putList(state, 'rejected', rejected);
}

extension _TurnConditions on Conversation {
  // Legacy plans could lose an explicit refusal on a later fallback. A v2
  // snapshot (including a cancelled preview) may already contain that loss.
  // Repair only mixed/legacy conversations, from local user words in order.
  // Never infer refusals from assistant text or the old plan.rejected list.
  Map<String, dynamic> _restoreRefusals(
    List<Map<String, dynamic>> active,
    Map<String, dynamic> state,
  ) {
    if (!active.any((r) => r['plan'] is Map)) return state;
    for (final record in active.reversed) {
      final text = record['question'];
      if (text is! String || record['intent'] == 'scope') continue;
      final q = parseTurn(text).question;
      if (RegExp('上月|上个月|去年|环比|比上').hasMatch(_normalize(q))) continue;
      _updateRefusals(state, _definiteClauses(q));
    }
    return state;
  }

  Map<String, dynamic> _state(Analysis a) {
    final active = _active(a).toList();
    for (final record in active) {
      final saved = record['dialogue'];
      if (saved is Map) {
        final schema = saved['schema'];
        if (schema != 2 && schema != 3) return {};
        final Map<String, dynamic> state = jsonDecode(
          jsonEncode(saved['state']),
        );
        return schema == 2 ? _restoreRefusals(active, state) : state;
      }
      // Old lastIdea, inferred rejections and unquoted guesses are not consent.
      final old = record['plan'];
      if (old is Map) {
        final ids = _list(old, 'essentialIds');
        return _restoreRefusals(active, {
          for (final k in [
            'keep',
            'goal',
            'limit',
            'method',
            'keepQuality',
            'pendingShop',
            'pendingPrice',
            'priceChoice',
            'shown',
            'conditions',
            'option',
          ])
            if (old[k] != null) k: old[k],
          if (old['refused'] != null) 'rejected': old['refused'],
          if (ids.isNotEmpty)
            'facts': {
              for (final e in a.current.rows)
                if (ids.contains(e.id))
                  e.id: {
                    'cents': a.now.netCents[e.id],
                    'label': _item(e),
                    'origin': 'legacy',
                  },
            },
        });
      }
      if (record['intent'] == 'stopTrial') break;
      if (record['trialGoal'] is int) return {'goal': record['trialGoal']};
    }
    return {};
  }

  Map<String, dynamic> _turnState(Analysis a, String text) {
    final state = _state(a);
    final q = _normalize(text);
    if (RegExp('上月|上个月|去年|环比|比上').hasMatch(q)) return state;
    final keep = _list(state, 'keep');
    final clauses = _definiteClauses(text);
    _updateRefusals(state, clauses);
    for (final clause in clauses) {
      if (!clause.contains('那笔') &&
          !clause.contains('这笔') &&
          !_cash.hasMatch(clause)) {
        keep.addAll(_list(_constraints(clause), 'keep'));
        for (final name in _subjects) {
          if (RegExp(
            '(?:保留|先别动|别动|不动)$name|$name(?:的钱|支出|预算)?(?:我)?(?:先|暂时|目前|也)?(?:不调整|别动|不动|不能动|照旧|不能省|愿意花|不想调整|不想动)',
          ).hasMatch(clause)) {
            keep.add(_aliases[name] ?? name);
          }
        }
      } else if (!RegExp('这笔|那笔|必要|必须|刚需').hasMatch(clause)) {
        keep.addAll(_list(_constraints(clause), 'keep'));
      }
      for (final name in _subjects) {
        if (RegExp('^(?:现在|这次|我)?(?:$name可以调整|可以调整$name|解除$name保护)了?\$')
            .hasMatch(clause)) {
          final subject = _aliases[name] ?? name;
          if (!_list(_constraints(q), 'keep').contains(subject) &&
              !q.contains('别动') &&
              !q.contains('不能动')) {
            keep.remove(subject);
          }
        }
      }
    }
    if (RegExp(
      '不.{0,4}(降低|牺牲|影响|改变).{0,4}(生活质量|生活品质|体验)|保持.{0,4}(生活质量|生活品质)|图方便|省时间|很忙|比较忙|下课晚',
    ).hasMatch(q)) {
      state['keepQuality'] = true;
    }
    if (_declinedShopping(state, q)) keep.add('购物消费');
    _putList(state, 'keep', keep);
    if (_noPrice(state)) state.remove('pendingPrice');
    _updateFacts(a, text, state);
    if (state['asked'] != null && !RegExp('那笔|这笔|是|用于|买|交').hasMatch(q)) {
      state.remove('asked');
    }
    if (RegExp('^(取消试算|不试算了|停止试算|取消省钱目标)').hasMatch(q)) {
      state.removeWhere((k, _) => _trialFields.contains(k));
    }
    return state;
  }
}

const _trialFields = {
  'goal',
  'limit',
  'method',
  'pendingPrice',
  'priceChoice',
  'pendingShop',
  'option',
  'conditions',
  'shown',
};

void _updateFacts(Analysis a, String text, Map<String, dynamic> state) {
  final facts = Map<String, dynamic>.from(state['facts'] ?? {});
  final pending = state['pending'];
  final q = _normalize(text);
  if (pending != null && RegExp(r'^(取消这笔保护|取消这次保护|刚才说错了|取消待确认)$').hasMatch(q)) {
    state.remove('pending');
    return;
  }
  final day = _day.firstMatch(q);
  final clarifying =
      pending != null && (day != null || _subjects.any(q.contains));
  final asked = state['asked'];
  final groups = _groups(a);
  final amounts = _cash.allMatches(q).toList();
  final release =
      RegExp('解除保护|不再保留|可以调整了|不再是必要|取消保护').hasMatch(q) &&
      !RegExp('可能|如果|也许|不确定|吗|不能|别动|必须').hasMatch(q);
  final partial =
      RegExp(r'其中|里面|只保留|有\d+(?:\.\d{1,2})?(?:元|块)(?:是|要)').hasMatch(q) &&
      amounts.length == 2;
  final needed = _necessary(q) || partial && q.contains('只保留');
  if (!clarifying &&
      amounts.isEmpty &&
      release &&
      !RegExp('那笔|这笔').hasMatch(q)) {
    return;
  }
  final stated =
      RegExp('是|用来|买了|交了').hasMatch(q) &&
      !RegExp('是不是|可能|也许|假设|如果|是否|吗').hasMatch(q);
  if (!needed &&
      !release &&
      !clarifying &&
      !(stated && (asked != null || amounts.isNotEmpty))) {
    return;
  }
  if (amounts.isEmpty &&
      !clarifying &&
      !RegExp('这笔|那笔').hasMatch(q) &&
      asked == null) {
    return;
  }
  if (pending != null && !clarifying && amounts.isEmpty) return;
  final count = partial || amounts.isEmpty ? 1 : amounts.length;
  for (var i = 0; i < count; i++) {
    final m = amounts.isEmpty ? null : amounts[i];
    final segment = count == 1
        ? q
        : q.substring(
            m!.start,
            i + 1 < count ? amounts[i + 1].start : q.length,
          );
    if (m != null &&
        RegExp(r'(省|目标(?:改成|为|改为|是)?|少花|减少)$')
            .hasMatch(q.substring(0, m.start))) {
      continue;
    }
    if (count > 1 &&
        !_necessary(segment) &&
        !RegExp('都|均').hasMatch(q) &&
        !release) {
      continue;
    }
    final total = m == null ? null : _cents(m);
    final part = partial ? _cents(amounts[1]) : null;
    final description = RegExp(
      r'(?:是|买|交|用来)(?:我)?(?:交的|买的?|付的)?([\u4e00-\u9fa5]{1,12}?)(?:花的钱|也是|是必|必须|不能|很有|要保留|属于|都是|的费用|$)',
    ).firstMatch(segment)?[1];
    final label =
        description != null &&
            !RegExp('^(必须|必要|必需|刚需|不能|要保留|花的|不动)').hasMatch(description)
        ? description
        : null;
    final candidates = a.current.where(
      (e) =>
          (total == null || a.now.netCents[e.id] == total) &&
          (!clarifying || _list(pending, 'ids').contains(e.id)) &&
          (day == null || e.at.day == int.parse(day[1]!)) &&
          (!release || facts.containsKey(e.id)),
    );
    var rows = candidates.rows;
    final named = _subjects
        .where(segment.contains)
        .map((s) => _aliases[s] ?? s)
        .toSet();
    if (named.isNotEmpty) {
      final matches = rows
          .where(
            (e) => named.contains(_item(e)) || named.contains(categoryOf(e)),
          )
          .toList();
      if (matches.isNotEmpty || count == 1) rows = matches;
    }
    if (rows.length > 1 &&
        day == null &&
        named.isEmpty &&
        asked == null &&
        RegExp('那笔|这笔').hasMatch(q)) {
      final described = rows
          .where((e) => facts[e.id] != null && q.contains(facts[e.id]['label']))
          .toList();
      if (described.length == 1) rows = described;
    }
    if (rows.length > 1 && groups[asked] != null) {
      final narrowed = rows.where(groups[asked]!.rows.contains).toList();
      if (narrowed.isNotEmpty) rows = narrowed;
    }
    if (rows.length != 1) {
      if (!release && !clarifying && (needed || asked != null)) {
        state['pending'] = {
          'ids': [for (final e in rows) e.id],
          'label': label,
          'part': part,
          'necessary': needed,
        };
      }
      continue;
    }
    final e = rows.single;
    final n = a.now.netCents[e.id]!;
    final amount = part ?? (clarifying ? pending['part'] : null) ?? n;
    if (amount > n || amount <= 0) {
      state['pending'] = {
        'ids': [e.id],
        'necessary': needed,
        'invalidPart': true,
      };
      continue;
    }
    if (release) {
      facts.remove(e.id);
    } else {
      final was = facts[e.id];
      final previous = was?['cents'] ?? 0;
      final required = needed || clarifying && pending['necessary'] == true;
      facts[e.id] = {
        'cents': required && (amount >= previous || q.contains('只保留'))
            ? amount
            : previous,
        'label':
            (clarifying ? pending['label'] : label) ??
            was?['label'] ??
            _item(e),
        'origin': 'user',
      };
    }
    state.remove('asked');
    if (clarifying ||
        _list(state['pending'] ?? {}, 'ids').contains(e.id) ||
        _list(state['pending'] ?? {}, 'ids').isEmpty) {
      state.remove('pending');
    }
    if (e.decision.category == Category.shopping) state.remove('pendingShop');
  }
  if (facts.isEmpty) {
    state.remove('facts');
  } else {
    state['facts'] = facts;
  }
}

Answer _localFacts(
  Analysis a,
  Map<String, dynamic> state, {
  bool explain = true,
}) {
  final allocation = _Allocation(a, state);
  final refs = <Evidence>[a.current.evidence(a.basis)];
  final notes = <String>[];
  final pending = state['pending'];
  if (pending != null) {
    final ids = _list(pending, 'ids');
    final group = a.current.where((e) => ids.contains(e.id));
    if (pending['invalidPart'] == true) {
      return Answer('要保留的部分应大于零且不超过本人的净承担额。请再确认一次金额。', [
        group.evidence('待确认支出'),
      ], intent: 'clarify');
    }
    return Answer(
      group.count == 0
          ? '当前口径没有找到对应付款。能再确认一下金额和类别吗？'
          : '有多笔符合，先保留这些候选。你说的是几号、哪一类的付款？',
      [if (group.count > 0) group.evidence('待确认支出')],
      intent: 'clarify',
    );
  }
  for (final e in a.current.rows) {
    final fact = state['facts']?[e.id];
    if (fact == null) continue;
    final n = fact['cents'];
    notes.add(
      '${fact["label"]}${yuan(n > 0 ? n : a.now.netCents[e.id]!)}${n > 0 ? "按必要支出保留" : "的用途已说明"}。',
    );
    refs.add(Evidence(a.now, n > 0 ? '必要${_item(e)}' : '已说明用途', [e]));
  }
  final keep = _list(state, 'keep');
  if (keep.isNotEmpty) notes.add('${keep.join("、")}照旧。');
  if (explain || notes.isEmpty) {
    if (a.current.count == 0) return Answer(a.summary, [], intent: 'clarify');
    notes.add('${allocation.breakdown()}。仅凭账单还不能判断有多少可以省。');
    for (final group in a.current.split(_item).entries) {
      if (allocation.remaining(group.value) > 0) {
        refs.add(group.value.evidence(group.key));
      }
    }
  }
  return Answer(notes.join('\n'), refs, intent: 'clarify');
}

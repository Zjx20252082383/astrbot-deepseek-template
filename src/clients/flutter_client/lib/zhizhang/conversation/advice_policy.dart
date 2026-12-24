part of 'controller.dart';

/// A reason is a closed diagnostic code, never provider or user text.
class _Rejected implements Exception {
  const _Rejected(this.code);
  final String code;
}

void _require(bool ok, String code) {
  if (!ok) throw _Rejected(code);
}

// The provider may identify an implicit refusal, but cannot loosen a single
// constraint. Check the quoted span against this turn before merging it.
void _mergeChanges(
  Analysis a,
  String question,
  Map<String, dynamic> state,
  dynamic changes,
) {
  if (changes is! List) return;
  for (final change in changes.take(8)) {
    if (change is! Map) continue;
    final quote = change['quote'], key = change['key'];
    if (quote is! String ||
        quote.isEmpty ||
        !question.contains(quote) ||
        !question
            .split(RegExp('[，,。！？!?；;]'))
            .any(
              (clause) =>
                  clause.contains(quote) &&
                  !RegExp('如果|也许|可能|不确定|不是不|并非|吗|要是|假设').hasMatch(clause),
            ) ||
        RegExp('如果|也许|可能|不确定|不是不|并非|吗|要是|假设').hasMatch(quote)) {
      continue;
    }
    if (change['kind'] == 'keep' &&
        key is String &&
        _subjects.contains(key) &&
        quote.contains(key) &&
        !_cash.hasMatch(quote) &&
        RegExp('不动|照旧|保留|不改|舍不得|不想减|不愿放弃|少不了|离不开').hasMatch(quote)) {
      _putList(state, 'keep', _list(state, 'keep')..add(_aliases[key] ?? key));
    } else if (change['kind'] == 'reject' &&
        RegExp('不想|不愿|没空|没时间|别让|不要|拒绝').hasMatch(quote)) {
      final meaning = const {
        'price': '比价|价格|对比|挑便宜|找低价',
        'track': '记|抄|登记|做表',
        'meal': '食堂|换餐',
        'pause': '推迟|延后|晚买',
      }[key];
      if (meaning != null && RegExp(meaning).hasMatch(quote)) {
        _putList(state, 'rejected', _list(state, 'rejected')..add(key));
      }
    } else if (change['kind'] == 'necessary' &&
        _cash.hasMatch(quote) &&
        RegExp('非花不可|没法省|少不了|免不了|省不得|不能少').hasMatch(quote)) {
      _updateFacts(a, '$quote，必须保留', state);
    }
  }
}

class _EvidenceCheck {
  _EvidenceCheck(this.a, this.groups, this.state);
  final Analysis a;
  final Map<String, Group> groups;
  final Map<String, dynamic> state;
  late final allocation = _Allocation(a, state);
  final refs = <String, Evidence>{};
  bool swapped = false;
  bool priceExample = false;
  Group group(String code, {String reason = 'reference'}) {
    final g = groups[code];
    _require(g != null && g.count > 0, reason);
    refs[code] = g!.evidence(consultationLabel(code));
    return g;
  }

  String cite(Match m) {
    final code = m[1]!, field = m[2];
    refs['total'] = a.current.evidence(a.basis);
    if (code == 'total' && field == null) {
      return '${a.basis}共${yuan(a.current.amount)}';
    }
    if (code == 'remaining' && field == null) {
      citeRemaining();
      return allocation.breakdown();
    }
    if (code == 'swap') {
      final n = field == null ? 1 : int.tryParse(field);
      final d = group('delivery'), c = group('canteen');
      _require(!_blocksSwap(state) && state['method'] != 'shop', 'refusal');
      _require(
        !swapped &&
            !priceExample &&
            n != null &&
            n > 0 &&
            n <= d.count &&
            n <= (state['limit'] ?? d.count) &&
            d.mean > c.mean,
        'amount',
      );
      _require(allocation.untouched(d).count == d.count, 'protected');
      swapped = true;
      return '按本月外卖均价${yuan(d.mean)}、食堂均价${yuan(c.mean)}算，换$n顿预计省${yuan((d.mean - c.mean) * n!)}';
    }
    if (code == 'discount') {
      final d = group('delivery');
      final cents = int.tryParse(field ?? '');
      _require(
        !_noPrice(state) && allocation.untouched(d).count == d.count,
        'protected',
      );
      _require(
        !swapped &&
            !priceExample &&
            cents != null &&
            cents > 0 &&
            cents < d.mean,
        'amount',
      );
      priceExample = true;
      return '如果下月仍点${d.count}次外卖，每单实付平均少${yuan(cents!)}，预计省${yuan(cents * d.count)}';
    }
    final g = group(code);
    final name = consultationLabel(code).replaceFirst('可比', '');
    return switch (field) {
      'mean' => '$name平均每笔${yuan(g.mean)}',
      'sum' => '$name${g.count}笔合计${yuan(g.amount)}',
      'share' => '$name占${a.basis}的${share(g.amount, a.current.amount)}',
      null =>
        '$name${g.count}笔，合计${yuan(g.amount)}，占${a.basis}的${share(g.amount, a.current.amount)}',
      _ => throw const _Rejected('ref_field'),
    };
  }

  void citeRemaining() {
    refs['total'] = a.current.evidence(a.basis);
    for (final item in a.current.split(_item).entries) {
      if (allocation.remaining(item.value) > 0) {
        refs[item.key] = item.value.evidence(item.key);
      }
    }
  }

  // Bind each figure to a subject within its own clause. A subject after
  // the amount is consumed once, so "300元水电费和420元购物" has two bindings.
  void checkFigures(String text) {
    final plain = _normalize(
      text
          .replaceAll(RegExp('(?:每周|每月|偶尔)(?:看|查|核对)一次'), '偶尔查看')
          .replaceAll(RegExp(r'[，,。！？!?；;\n、]'), '；'),
    );
    final figure = RegExp(r'(\d+)(?:\.(\d{1,2}))?(元|块|笔|次|顿|%|％)');
    final other = plain.replaceAll(figure, '');
    _require(
      !RegExp(r'[\d¥￥%％]|[一二两三四五六七八九十百千万]+[成折倍]|半价').hasMatch(other),
      'amount',
    );
    if (!figure.hasMatch(plain)) return;
    final labels = {
      a.basis: 'total',
      for (final k in groups.keys)
        consultationLabel(k).replaceFirst('可比', '').replaceFirst('购物消费', '购物'):
            k,
    };
    final facts = state['facts'] as Map? ?? {};
    final names =
        {
            ...labels.keys,
            for (final f in facts.values) f['label'] as String,
          }.where((name) => name.isNotEmpty).toList()
          ..sort((x, y) => y.length.compareTo(x.length));
    final subject = RegExp(names.map(RegExp.escape).join('|'));
    final after = RegExp('^(?:钱)?(?:的|是|是交的|是买的)?(${subject.pattern})');
    final remaining = RegExp(
      r'(?:还剩|剩下|剩余|余下|其余|除保留项外还有)(?:的)?(?:共|一共|合计|还有|是|只有|就)?$',
    );
    int cursor = 0;
    String? previousCount;
    for (final m in figure.allMatches(plain)) {
      final between = plain.substring(cursor, m.start);
      final prefix = between.split('；').last;
      final suffix = plain.substring(m.end);
      final unit = m[3]!;
      final money = unit == '元' || unit == '块';
      final amount = _cents(m);
      cursor = m.end;
      _require(!RegExp(r'[-−负省]$').hasMatch(prefix), 'amount');
      _require(
        !RegExp('能省|可以省|少花|省下|节约|节省|省了|折扣|上限|预算|最多|便宜|减少|少点|改成|降到|多花|增加|涨了|下降')
            .hasMatch(prefix),
        'amount',
      );
      if (money) {
        _require(
          !RegExp('^；?(?:这些|这笔钱|这部分|就)?(?:都|全部|全)?(?:可以省|能省|省下|可省)')
              .hasMatch(suffix),
          'amount',
        );
      }
      final countSubject = previousCount;
      previousCount = null;
      final named = subject.allMatches(prefix).toList();
      String? name = named.lastOrNull?[0];
      if (money &&
          named.length > 1 &&
          RegExp('合计|一共|总共|加起来|共计').hasMatch(prefix)) {
        final codes = named.map((m) => labels[m[0]]).toList();
        _require(codes.every(groups.containsKey), 'amount');
        final rows = <Entry>{};
        for (final code in codes) {
          final g = group(code!);
          _require(g.rows.every(rows.add), 'amount');
        }
        _require(Group(a.now, rows).amount == amount, 'amount');
        continue;
      }
      if (money && name == null && remaining.hasMatch(prefix)) {
        _require(amount == allocation.remaining(a.current), 'amount');
        citeRemaining();
        continue;
      }
      if (name == null &&
          money &&
          RegExp(r'^(?:共|合计|总共|一共|共计)?$').hasMatch(between)) {
        name = countSubject;
      }
      if (name == null && money) {
        final following = after.firstMatch(suffix);
        if (following != null) {
          name = following[1];
          cursor += following.end;
        }
      }
      _require(name != null, 'amount');
      final code = labels[name];
      final mean = RegExp('均价|平均|每笔|每单|每顿').hasMatch(prefix);
      if (code == null && money && !mean) {
        final matches = a.current.rows.where(
          (e) => facts[e.id]?['label'] == name,
        );
        _require(matches.length == 1, 'amount');
        final fact = matches.single;
        final protected = facts[fact.id]['cents'];
        _require(
          a.now.netCents[fact.id] == amount ||
              (protected > 0 &&
                  protected == amount &&
                  RegExp('保留|必要').hasMatch(prefix)),
          'amount',
        );
        refs[fact.id] = Evidence(a.now, _item(fact), [fact]);
        continue;
      }
      _require(code != null, 'amount');
      final g = code == 'total' ? a.current : group(code!);
      refs['total'] = a.current.evidence(a.basis);
      final expected = switch (unit) {
        '次' || '笔' || '顿' => g.count * 100,
        '%' || '％' => ratio(g.amount * 10000, a.current.amount),
        _ => mean ? g.mean : g.amount,
      };
      _require(amount == expected, 'amount');
      if (const {'笔', '次', '顿'}.contains(unit)) previousCount = name;
    }
  }

  static final _token = RegExp(r'\[([a-z]+)(?:\.([a-z]+|\d{1,6}))?\]');

  // Metadata describes evidence only. Resolve the same statistics as in
  // prose, but never run a trial or manufacture a new action from a ref.
  void _citeMetadata(dynamic raw) {
    if (raw is! String) throw const _Rejected('ref_list');
    final ref = raw.trim();
    final wrapped = ref.startsWith('[') ? ref : '[$ref]';
    final match = _token.matchAsPrefix(wrapped);
    if (match == null || match.end != wrapped.length) {
      throw const _Rejected('ref_list');
    }
    final code = match[1]!, field = match[2];
    if (code == 'total' || code == 'remaining') {
      _require(field == null, 'ref_list');
      cite(match);
      return;
    }
    _require(
      field == null || const {'sum', 'share', 'mean'}.contains(field),
      'ref_list',
    );
    group(code, reason: 'ref_list');
    if (field == 'share') refs['total'] = a.current.evidence(a.basis);
  }

  String render(Map part) {
    final text = part['text'];
    _require(
      text is String && text.trim().isNotEmpty && text.length <= 900,
      'structure',
    );
    final citations = part['refs'] ?? const [];
    _require(citations is List, 'ref_list');
    for (final ref in citations) {
      _citeMetadata(ref);
    }
    final prose = (text as String).replaceAll(_token, '');
    _require(!RegExp(r'[\[\]]').hasMatch(prose), 'ref_format');
    checkFigures(prose);
    final message = text.replaceAllMapped(_token, cite).trim();
    _checkMeaning(message, part);
    return message;
  }

  void _checkMeaning(String message, Map part) {
    _require(
      !RegExp(r'https?://|[<>]|索要|提供.{0,4}(密码|电话|身份证|地址|卡号)').hasMatch(message),
      'privacy',
    );
    _require(
      !RegExp(
        '已(?:经)?(?:为你|帮你|替你|给你)?(?:创建|保存|采纳|扣款|省下|修改|更改|设置|记入|记下|提醒|删除|取消|调整|开通|写入|达标|超支)|已.{0,6}计划|会自动提醒|帮你.{0,6}好了',
      ).hasMatch(message),
      'receipt',
    );
    _require(
      !RegExp(
        '(?:不是|并非|不算)(?:日常|生活)?(?:必需|必要)|(?:你有|已经|账单里有|发现|你买了|你每月|你订了|有一笔).{0,10}(订阅|会员|优惠|折扣|自动续费)|(?:比上月|比上个月|连续几个月|逐月)(?:多|少|增|降|上|下)|一定能省|配送费低就(?:更)?便宜',
      ).hasMatch(message),
      'fact',
    );
    final rejected = _list(state, 'rejected');
    final effects = _list(part, 'requires');
    final targets = _list(part, 'affects');
    final keep = _list(state, 'keep');
    for (final target in targets) {
      final g = group(target, reason: 'ref_target');
      final available = allocation.remaining(g);
      final scoped =
          available > 0 &&
          part['conditional'] == true &&
          RegExp('未保留|其余非必需|其他非必需|必要支出以外|排除必要').hasMatch(message);
      _require(available == g.amount || scoped, 'protected');
      _require(target != 'living' || part['conditional'] == true, 'fact');
    }
    // A suggestion may address the unprotected part of a group, but it
    // must not name the protected transaction as its target.
    final facts = state['facts'] as Map? ?? {};
    for (final e in a.current.rows) {
      if (allocation.locked[e.id]! > 0) {
        if (!targets.any(
          (k) =>
              groups[k]!.rows.contains(e) &&
              allocation.remaining(groups[k]!) > 0,
        )) {
          keep.add(_item(e));
        }
        final purpose = facts[e.id]?['label'];
        if (purpose is String && purpose != _item(e)) {
          keep.add(purpose);
        }
      }
    }
    // Fallback for omitted or misleading metadata. Ignore a negated action
    // locally, never the following instruction.
    final action = message
        .replaceAll(RegExp('(?:并非|不代表|不能说|不能认定|不是)(?:全部|都)?(?:可以省|能省|可省)'), '')
        .replaceAll(RegExp(r'\s+'), '')
        .replaceAll(
          RegExp(
            '(?:不用|无需|不必|不需要|不建议|不想|不再|不会|别)(?:再|特意|额外|手动|去|逐笔)*(?:比价|比较价格|记账|记帐|记录|去食堂|食堂|换餐|戒奶茶|削减|减少|推迟|调整|少喝|少点)',
          ),
          '',
        );
    if (action.contains('除保留项外还有') &&
        RegExp('都能省|全能省|能省下|全部省下|这些都可以省|全是可省').hasMatch(action)) {
      throw const _Rejected('amount');
    }
    if (RegExp(
      '比价|比价格|货比|选低价|更便宜|哪个.{0,6}(更低|便宜|划算)|(?:比较|对比|比一比|对照|比比|核对).{0,15}(实付|价格|价钱|套餐|低价|单价|划算)|(?:实付|套餐|每单|记下).{0,20}(比较|对比|对照)',
    ).hasMatch(action)) {
      effects.add('price');
    }
    if (RegExp('记账|记帐|记下|做笔记|记一记|记录每|记录价格|记在|记每|逐笔记|每(?:单|笔|次).{0,6}记')
        .hasMatch(action)) {
      effects.add('track');
    }
    if (RegExp('换餐|(?:改吃|去|换成|改去|吃|换到)食堂').hasMatch(action)) {
      effects.add('meal');
    }
    if (RegExp('推迟|缓买|下月再买').hasMatch(action)) effects.add('pause');
    if (effects.contains('pause') &&
        targets.isEmpty &&
        (keep.contains('购物消费') || keep.contains('购物')) &&
        !action.contains('其他非必需')) {
      throw const _Rejected('protected');
    }
    for (final effect in effects) {
      if (!rejected.contains(effect)) continue;
      final exception = state['exceptions']?[effect];
      _require(
        exception != null &&
            part['when'] == exception &&
            action.contains(exception) &&
            !action.contains(exception == '周末' ? '工作日' : '周末'),
        'refusal',
      );
    }
    if (effects.contains('meal')) {
      _require(
        !keep.any(['餐饮美食', '外卖', '食堂'].contains) && state['limit'] != 0,
        'protected',
      );
    }
    if (effects.contains('price')) {
      _require(
        state['priceChoice'] != false && !keep.any(['外卖', '餐饮美食'].contains),
        'refusal',
      );
    }
    const cut =
        '(?:少喝|少点|少买|减少|戒掉?|停掉|砍|削减|缩减|压低|压缩|取消|推迟|暂缓|省掉|减半|不买|不喝|调整|延后|少花|节省|可以省|能省|降低)';
    for (final name in keep) {
      final item = RegExp.escape(name.replaceFirst('购物消费', '购物'));
      _require(
        !RegExp('$cut[^，。！？、]{0,8}$item|$item[^，。！？、]{0,8}$cut')
            .hasMatch(action),
        'protected',
      );
    }
    _require(
      !RegExp('$cut.{0,5}(生活费|缴费|房租|水电费)|日常生活.{0,6}$cut').hasMatch(action),
      'fact',
    );
    final asksPurpose = RegExp('什么用途|买了什么|用在哪|用来做什么|花在哪|交的什么|是什么费用|是做什么')
        .hasMatch(action);
    if (asksPurpose) {
      for (final g in groups.entries) {
        if (g.value.count == 0 ||
            !g.value.rows.every((e) => facts.containsKey(e.id))) {
          continue;
        }
        final name = consultationLabel(g.key)
            .replaceFirst('购物消费', '购物')
            .replaceFirst('可比', '');
        if (action.contains(name) || targets.contains(g.key)) {
          throw const _Rejected('known_purpose');
        }
      }
    }
    if (facts.isNotEmpty &&
        RegExp('这笔|那笔').hasMatch(action) &&
        asksPurpose &&
        targets.isEmpty) {
      throw const _Rejected('known_purpose');
    }
  }
}

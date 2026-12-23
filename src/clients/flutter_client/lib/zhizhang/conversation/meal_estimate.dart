part of 'controller.dart';

// Normalize amounts and counts on device before parsing or previewing them.
String _normalize(String text) => text
    .replaceAll(RegExp(r'[\s，,。！？!?]'), '')
    .replaceAllMapped(RegExp(r'[零一二两三四五六七八九十百千]+(?=次|顿|餐|块|元|笔)'), (m) {
      int sum = 0, n = 0;
      for (final c in m[0]!.replaceAll('两', '二').split('')) {
        final unit = const {'十': 10, '百': 100, '千': 1000}[c];
        if (unit == null) {
          n = '零一二三四五六七八九'.indexOf(c);
        } else {
          sum += (n == 0 ? 1 : n) * unit;
          n = 0;
        }
      }
      return (sum + n).toString();
    });

Map<String, dynamic> _constraints(String q) {
  final money = RegExp(
    r'(?:省(?:下|够|出|到|个)?|少花?|节约|节省|减少|目标(?:改成|是|为)?|改为|改成)(\d{1,7})(?:元|块)',
  ).firstMatch(q);
  final times = RegExp(r'(\d{1,4})(?:次|顿|餐)').firstMatch(q);
  final keep = <String>{};
  for (final item in ['奶茶', '外卖', '食堂', '购物', '餐饮', '聚餐', '游戏', '娱乐']) {
    if (RegExp(
      '(?:保留|不动|别动|不能动|不太?想(?:少喝|减少|戒掉?|放弃)|不愿意?戒掉?)$item|$item(?:和.{1,5})?(?:的钱|支出|预算)?我?也?(?:不动|别动|不能动|不减|照旧|不想少|不想减|不太?想戒|不想动|不愿减)',
    ).hasMatch(q)) {
      keep.add(switch (item) {
        '购物' => '购物消费',
        '餐饮' => '餐饮美食',
        '娱乐' => '休闲娱乐',
        _ => item,
      });
    }
  }
  return {
    if (money != null) 'goal': int.parse(money[1]!) * 100,
    if (times != null && RegExp('换|替|最多|只能|至多|顶多|上限|就[0-9]+次').hasMatch(q))
      'limit': int.parse(times[1]!),
    if (keep.isNotEmpty) 'keep': keep.toList(),
    if (RegExp('只(?:把|将|能把|能将)?外卖换|只换外卖|只靠换餐').hasMatch(q)) 'method': 'meal',
    if (RegExp('只(?:动|考虑|调整|减|从)购物').hasMatch(q)) 'method': 'shop',
    if (!RegExp('不可以|不同意|不想|不考虑|不要|不愿|不动|不行|可以吗').hasMatch(q) &&
        RegExp('购物也可以|可以.*购物|购物可以|同意.*购物|加上购物').hasMatch(q))
      'method': 'both',
  };
}

extension _MealEstimate on Conversation {
  bool _declinedShopping(Map<String, dynamic> prior, String q) =>
      prior['pendingShop'] == true &&
      (RegExp(r'^(不行|算了|不要|不可以|不愿意|不同意|不考虑购物|购物不动|购物不能动)(还有|换个|有别的|$)')
              .hasMatch(q) ||
          (_constraints(q)['keep'] as List?)?.contains('购物消费') == true);

  Map<String, dynamic> _plan(Analysis a) {
    for (final r in _active(a)) {
      if (r['intent'] == 'stopTrial') break;
      if (r['plan'] != null) return Map<String, dynamic>.from(r['plan']);
      if (r['trialGoal'] != null) {
        return {
          'goal': r['trialGoal'],
          'keep': ['奶茶'],
        };
      }
    }
    return {};
  }

  Answer? _localAdvice(Analysis a, String text) {
    final q = _normalize(text);
    bool has(String regex) => RegExp(regex).hasMatch(q);
    if (has('^(取消试算|不试算了|停止试算|取消省钱目标)')) {
      return Answer('已停止这次试算，预算没有变化。', [], intent: 'stopTrial');
    }
    if (has('上月|上个月|去年|环比|比上')) return null;
    final input = _constraints(q);
    final history = _plan(a);
    final prior = _adviceState(history, q, input);
    if (_declinedShopping(prior, q) || _priceAnswer(prior, q) != null) {
      if (_declinedShopping(prior, q)) {
        input['keep'] = <String>{
          ...List<String>.from(input['keep'] ?? []),
          '购物消费',
        }.toList();
      }
      return _estimate(a, q, prior, 'save', input);
    }
    if (input['goal'] == null && input['limit'] == null) {
      if (has('不合理|值得.*(调整|考虑|注意)|浪费|没必要|不必要|不该花|冤枉|花得值')) {
        return _review(a, 'all', prior);
      }
      if (!has('怎么省|如何省|怎么节约|怎么节省|省点钱|少花点|省钱建议|想省钱') &&
          !_asksForDifferentAdvice(q) &&
          !_declinesCanteen(q) &&
          !(history.isNotEmpty &&
              has(
                '换一个|换个|换一套|别的方案|为什么|怎么得|不接受|不愿意|不动|保留|可以.*购物|购物.*可以|其他办法|同意|就按|^可以',
              ))) {
        return null;
      }
    }
    final action = has('换一个|换个|换一套|不接受|其他方案')
        ? 'alternative'
        : has('为什么|怎么算|怎么得')
        ? 'explain'
        : 'save';
    return _estimate(a, q, prior, action, input);
  }

  Answer _review(Analysis a, String focus, Map<String, dynamic> state) {
    if (a.current.count == 0) {
      return Answer(a.summary, [], intent: 'reviewSpend');
    }
    final delivery = a.comparableMeals('外卖'), canteen = a.comparableMeals('食堂');
    final keep = List<String>.from(state['keep'] ?? []);
    final canSwap =
        delivery.count > 0 &&
        canteen.count > 0 &&
        delivery.mean > canteen.mean &&
        !_blocksSwap(state);
    final lines = <String>[];
    final refs = <Evidence>[];
    if (canSwap && ['all', '外卖', '餐饮美食', '食堂'].contains(focus)) {
      lines.add(
        '可以先看外卖。${a.now.month.month}月可比外卖 ${delivery.count} 笔，共 ${yuan(delivery.amount)}，占${a.basis}的 ${share(delivery.amount, a.current.amount)}。',
      );
      lines.add(
        '外卖平均每餐 ${yuan(delivery.mean)}，食堂 ${yuan(canteen.mean)}。方便去食堂时，换一餐预计少花 ${yuan(delivery.mean - canteen.mean)}。',
      );
      refs.addAll([
        delivery.evidence('可比外卖'),
        canteen.evidence('可比食堂'),
        a.current.evidence(a.basis),
      ]);
    }
    final sorted = a.categories.entries.toList()
      ..sort((x, y) => y.value.amount.compareTo(x.value.amount));
    final chosen =
        sorted
            .where((e) => e.key == focus || (focus == '购物' && e.key == '购物消费'))
            .firstOrNull ??
        sorted
            .where((e) => !keep.contains(e.key) && e.key != '餐饮美食')
            .firstOrNull ??
        sorted.first;
    if (lines.isEmpty && ['外卖', '奶茶', '食堂', '聚餐'].contains(focus)) {
      final g = a.current.where(
        (e) =>
            e.decision.detail == focus ||
            focus == '奶茶' && e.decision.detail == '奶茶咖啡',
      );
      if (g.count == 0) {
        return Answer('本月没有已核对的$focus记录，暂时无法判断。', [], intent: 'reviewSpend');
      }
      return Answer(
        '$focus共 ${g.count} 笔，合计 ${yuan(g.amount)}，占${a.basis}的 ${share(g.amount, a.current.amount)}。'
        '${keep.contains(focus) ? "按你的要求，这项先保留。" : "你希望保留现在的频率，还是想控制每次的花费？"}',
        [g.evidence(focus), a.current.evidence(a.basis)],
        topic: focus,
        intent: 'reviewSpend',
      );
    }
    if (lines.isEmpty ||
        (focus == 'all' &&
            chosen.key == '购物消费' &&
            !keep.contains(chosen.key))) {
      final g = chosen.value;
      lines.add(
        '${chosen.key} ${g.count} 笔，共 ${yuan(g.amount)}。${chosen.key == "购物消费" && !keep.contains(chosen.key) ? "可以查一下哪些东西近期用得上，必需品照常买。" : "光看金额没法判断是否浪费，先核对哪些是必需支出。"}',
      );
      refs.add(g.evidence(chosen.key));
    }
    return Answer(lines.join('\n'), refs, topic: focus, intent: 'reviewSpend');
  }

  bool? _priceAnswer(Map<String, dynamic> prior, String q) {
    if (prior['pendingPrice'] != true) return null;
    if (RegExp(r'^(行|好|可以|愿意|同意|可以试试|试试吧)$').hasMatch(q)) return true;
    if (RegExp(r'^(算了|不行|不愿意|不可以|不要|不同意|不想|太难|做不到)(降低?外卖均价|还有|换个|有别的|$)')
        .hasMatch(q)) {
      return false;
    }
    return null;
  }

  Answer _estimate(
    Analysis a,
    String q,
    Map<String, dynamic> prior,
    String action,
    Map<String, dynamic> input,
  ) {
    Answer ask(String reason) => Answer(reason, [], intent: 'clarify');
    if (!a.daily) return ask('切到「日常消费」再试算，避免把一次性消费算进下月。');
    if (!a.now.ready) return ask('请先补齐账单并核对交易，再计算可以省多少。');
    final state = {...prior, ...input};
    final keep = <String>{
      ...List<String>.from(prior['keep'] ?? []),
      ...List<String>.from(input['keep'] ?? []),
    };
    state['keep'] = keep.toList()..sort();
    final int? target = state['goal'];
    final int? limit = state['limit'];
    final tea = a.current.where(
      (e) => const {'奶茶', '奶茶咖啡'}.contains(e.decision.detail),
    );
    final delivery = a.comparableMeals('外卖'), canteen = a.comparableMeals('食堂');
    final shopping = a.current.where(
      (e) => e.decision.category == Category.shopping && !e.decision.oneOff,
    );
    final evidence = [
      a.current.evidence(a.basis),
      tea.evidence('奶茶'),
      delivery.evidence('可比外卖'),
      canteen.evidence('可比食堂'),
    ];
    Answer reply(String s) =>
        Answer(s, evidence, intent: 'trial', trialGoal: target, plan: state);
    if (target == null) {
      final rejected = List<String>.from(state['rejected'] ?? []);
      if (rejected.contains('meal') &&
          !rejected.contains('price') &&
          state['priceChoice'] != false &&
          state['method'] != 'shop' &&
          !keep.any(['外卖', '餐饮美食'].contains) &&
          delivery.count > 0) {
        state['lastIdea'] = 'price';
        final teaNote = keep.contains('奶茶') ? '奶茶照常喝，' : '';
        return Answer(
          '$teaNote外卖也可以照常点。下次在常点的店里，看看同一份餐单点和套餐哪个实付更低，把包装费和配送费都算上，不用为凑单多买。\n'
          '本月外卖 ${delivery.count} 笔，平均每单 ${yuan(delivery.mean)}。${delivery.mean > 100 ? "${_priceExample(delivery)}。" : ""}',
          [delivery.evidence('可比外卖')],
          topic: '外卖',
          intent: 'reviewSpend',
          plan: state,
        );
      }
      if (limit != null) return ask('还没有试算目标。下月想少花多少元？');
      final review = _review(a, 'all', state);
      return Answer(
        '${review.text}\n下月想少花多少？${keep.isEmpty ? "哪些开销希望保留？" : ""}',
        review.refs,
        intent: 'trial',
        plan: state,
      );
    }
    if (target <= 0 || target > a.current.amount) {
      return ask('本月日常消费 ${yuan(a.current.amount)}，请给一个大于零且不超过这笔开销的目标。');
    }
    final baseline =
        '以${a.now.month.month}月日常消费 ${yuan(a.current.amount)} 为准，下月想少花 ${yuan(target)}，对应上限 ${yuan(a.current.amount - target)}。';
    final protected = keep
        .map((s) => s == '奶茶' ? '奶茶 ${yuan(tea.amount)}' : s)
        .join('、');
    final preserve = protected.isEmpty ? '' : '$protected不动。';
    final mealBlocked = _blocksSwap(state);
    final shopOK = shopping.count > 0 && !keep.contains('购物消费');
    if (prior['pendingShop'] == true &&
        RegExp(r'^(可以|同意|行|好|加上购物)$').hasMatch(q)) {
      state['method'] = 'both';
    }
    state.remove('pendingShop');
    state.remove('pendingPrice');
    final method = state['method'] ?? 'auto';
    final onlyMeal = method == 'meal';
    if (mealBlocked && onlyMeal) return ask('保留项和换餐要求有冲突，你愿意调整哪一项？');
    final saving = delivery.mean - canteen.mean;
    final canSwap =
        !mealBlocked && delivery.count > 0 && canteen.count > 0 && saving > 0;
    final prices =
        '按本月外卖均价 ${yuan(delivery.mean)}、食堂均价 ${yuan(canteen.mean)} 算，每次预计省 ${yuan(saving)}。';
    final signature = jsonEncode([
      target,
      limit,
      state['keep'],
      method,
      if (mealBlocked) 'noMeal',
    ]);
    if (state['conditions'] != signature) {
      state['conditions'] = signature;
      state['shown'] = <String>[];
      state.remove('option');
      state.remove('priceChoice');
    } else {
      final choice = _priceAnswer(prior, q);
      if (choice != null) state['priceChoice'] = choice;
    }
    final shown = List<String>.from(state['shown'] ?? []);
    var option =
        state['option'] ?? (method == 'shop' || mealBlocked ? 'shop' : 'meal');
    if (action == 'alternative') {
      if (onlyMeal || method == 'shop') {
        return reply('$preserve目前只允许调整这一项。你愿意放宽哪些限制？');
      }
      option = option == 'shop' ? 'meal' : 'shop';
      if ((option == 'shop' && !shopOK) ||
          (option == 'meal' && !canSwap) ||
          shown.contains(option) ||
          shown.length >= 3) {
        return reply('$preserve相同条件下没有新的可核算方案了。想调整哪项限制？');
      }
    }
    Answer propose(String s, String key) {
      state['option'] = key;
      if (!shown.contains(key)) shown.add(key);
      state['shown'] = shown;
      return reply('$s\n这是试算，尚未创建计划。');
    }

    if (option == 'shop') {
      if (!shopOK) return reply('$baseline$preserve没有可核对的购物调整空间。你愿意调整哪一项？');
      evidence.add(shopping.evidence('日常购物'));
      final available = shopping.amount;
      if (available < target) {
        return reply(
          '$baseline$preserve购物合计只有 ${yuan(available)}，单靠这一项无法达标。还有哪项可以调整？',
        );
      }
      return propose(
        '$baseline$preserve本月购物 ${yuan(available)}。如果其中有 ${yuan(target)} 可推迟，下月把购物控制在 ${yuan(available - target)} 以内就能达到目标。先核对是否有必需品，能推迟的部分有多少？',
        'shop',
      );
    }
    if (!canSwap) {
      if (delivery.count == 0 || canteen.count == 0) {
        return reply(
          '$baseline$preserve缺少可比的${delivery.count == 0 ? "外卖" : "食堂"}价格，平时一餐大约多少钱？',
        );
      }
      return reply('$baseline$preserve食堂均价没有更低，换餐暂时省不下钱。还有哪项可以调整？');
    }
    if (limit == null) {
      final ceiling = delivery.count * saving;
      final gap = target > ceiling
          ? '即使把 ${delivery.count} 次都换成食堂，预计也只能省 ${yuan(ceiling)}，还差 ${yuan(target - ceiling)}。'
          : '';
      return reply('$baseline$preserve\n$prices$gap\n如果把外卖换成食堂，你最多愿意换几次？');
    }
    final available = limit < delivery.count ? limit : delivery.count;
    final times = (target + saving - 1) ~/ saving;
    if (times > available) {
      final gap = target - available * saving;
      final prefix =
          '最多换 $available 次，预计省 ${yuan(available * saving)}，离 ${yuan(target)} 还差 ${yuan(gap)}。$preserve\n$prices';
      state['option'] = 'meal';
      // Only reduce the price of orders that were NOT swapped. A quote
      // is conditional: the app has no evidence these prices are available.
      final remaining = delivery.count - available;
      if (keep.contains('购物消费') &&
          method == 'auto' &&
          remaining > 0 &&
          state['priceChoice'] != false &&
          action != 'alternative') {
        final cap = delivery.mean - (gap + remaining - 1) ~/ remaining;
        if (cap > 0) {
          final price =
              '如果下月点餐总次数和本月一样，剩下的 $remaining 次外卖平均每单控制在 ${yuan(cap)} 以内，就有机会补上差额。';
          if (state['priceChoice'] == true) {
            final combined =
                available * saving + remaining * (delivery.mean - cap);
            return propose(
              '$prefix\n$price按这个均价，两项合计预计省 ${yuan(combined)}。',
              'meal',
            );
          }
          state['pendingPrice'] = true;
          return reply('$prefix\n$price比如优先选免配送费的同类套餐，这个均价你觉得行吗？');
        }
      }
      if (!shopOK ||
          (onlyMeal &&
              !RegExp('其他|还有|别的|别处|另外').hasMatch(q) &&
              action != 'explain')) {
        return reply('$prefix\n只靠换餐无法达标。你愿意再调整哪项开销？');
      }
      evidence.add(shopping.evidence('日常购物'));
      if (shopping.amount < gap) {
        return reply(
          '$prefix\n本月购物 ${yuan(shopping.amount)}，即使全省下也不够。你愿意再看哪项开销？',
        );
      }
      final shop =
          '本月购物 ${yuan(shopping.amount)}，如果里面有 ${yuan(gap)} 可以推迟，下月购物上限就是 ${yuan(shopping.amount - gap)}。';
      if (method == 'both') {
        return propose(
          '$prefix\n$shop两项合计预计少花 ${yuan(target)}，日常开销约 ${yuan(a.current.amount - target)}。请先核对可推迟的部分。',
          'both',
        );
      }
      state['pendingShop'] = true;
      return reply('$prefix\n$shop愿意把非必需购物也纳入试算吗？');
    }
    final saved = times * saving;
    return propose(
      '下月把 $times 次外卖换成食堂，预计少花 ${yuan(saved)}，日常开销约 ${yuan(a.current.amount - saved)}。$preserve\n$prices${times > 1 ? "换 ${times - 1} 次只能省 ${yuan((times - 1) * saving)}。" : ""}',
      'meal',
    );
  }
}

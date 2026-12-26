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
    r'(?<!不想)(?<!不要)(?<!不能)(?<!不再)(?:省(?:下|够|出|到|个)?|少花?|节约|节省|减少|目标(?:改成|是|为|改为)?)(\d{1,7})(?:\.(\d{1,2}))?(?:元|块)',
  ).firstMatch(q);
  final quote = RegExp(
    r'食堂(?:1顿|每顿|1餐|每餐|均价|大概|大约|约|只要|是|要|吃饭|价格|花|一般)*(?:按)?(\d{1,5})(?:\.(\d{1,2}))?(?:元|块)',
  ).firstMatch(q);
  final times = RegExp(r'(\d{1,4})(?:次|顿|餐)')
      .firstMatch(quote == null ? q : q.replaceFirst(quote[0]!, ''));
  final keep = <String>{};
  final items = {
    '奶茶',
    '咖啡',
    '外卖',
    '食堂',
    '聚餐',
    '游戏',
    ..._aliases.keys,
    ...Category.values.map((c) => c.label),
  };
  final joined = '(?:[和与跟、](?:${items.join("|")}))*';
  for (final item in items) {
    if (RegExp(
          '(?:保留|不动|别动|不能动|不太?想(?:少喝|减少|戒掉?|放弃)|不愿意?戒掉?)$item|$item$joined(?:的钱|支出|预算)?我?也?都?(?:不动|别动|不能动|不减|照旧|不想少|不想减|不太?想戒|不想动|不愿减)',
        ).hasMatch(q) ||
        RegExp(
          '$item(?:这方面|这部分|这一块|方面|支出|开销)?我?(?:暂时|暂且|先|目前|现在)?(?:也)?(?:不太?想|不愿意?|不要|不能|别|不)(?:再)?(?:调整|改动|动|改变|削减)|(?:暂时|先)?(?:不想|不愿意?|不能|不要|别|不)(?:再)?(?:调整|改动|改变|削减)$item',
        ).hasMatch(q)) {
      keep.add(_aliases[item] ?? item);
    }
  }
  return {
    if (money != null) 'goal': _cents(money),
    if (quote != null && _cents(quote) > 0) 'canteenPrice': _cents(quote),
    if (times != null && RegExp('换|替|最多|只能|至多|顶多|上限|就[0-9]+次').hasMatch(q))
      'limit': int.parse(times[1]!),
    if (keep.isNotEmpty && !RegExp('这笔|那笔|必要|必须').hasMatch(q))
      'keep': keep.toList(),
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

  Answer? _localAdvice(
    Analysis a,
    String text,
    Map<String, dynamic>? conditions,
  ) {
    final q = _normalize(text);
    bool has(String regex) => RegExp(regex).hasMatch(q);
    final prior = conditions ?? _turnState(a, text);
    if (has('^(取消试算|不试算了|停止试算|取消省钱目标)')) {
      return Answer('已停止这次试算，预算没有变化。', [], intent: 'stopTrial');
    }
    if (has('上月|上个月|去年|环比|比上')) return null;
    final input = _constraints(q);
    if (prior.remove('awaitingCanteen') == true) {
      final quoted = RegExp(
        r'^(?:大概|大约|差不多|算|按|是)?(\d{1,5})(?:\.(\d{1,2}))?(?:元|块钱|块)?(?:左右|吧|一餐|一顿|1餐|1顿)?$',
      ).firstMatch(q);
      if (quoted != null && _cents(quoted) > 0) {
        input['canteenPrice'] = _cents(quoted);
      }
    }
    if (prior['pending'] != null ||
        _clarifyingDay(q) ||
        (_hasNecessary(prior) &&
            (_necessary(q) || has('还有|节省空间|能省|可以省|省钱建议|哪些开支')) &&
            input['goal'] == null &&
            input['limit'] == null)) {
      return _localFacts(a, prior, explain: has('还有|节省空间|能省|可以省|省钱|哪些|怎么办'));
    }
    if (prior['goal'] != null &&
        input['goal'] == null &&
        input['limit'] == null &&
        has('别的办法|还有哪些|其他建议|是否合理|值得吗|想聊|还有别的') &&
        !_declinedShopping(prior, q) &&
        _priceAnswer(prior, q) == null) {
      return _localFacts(a, prior);
    }
    if (_declinedShopping(prior, q) || _priceAnswer(prior, q) != null) {
      if (_declinedShopping(prior, q)) {
        input['keep'] = <String>{
          ...List<String>.from(input['keep'] ?? []),
          '购物消费',
        }.toList();
      }
      return _estimate(a, q, prior, 'save', input);
    }
    if (input['goal'] == null &&
        input['limit'] == null &&
        input['canteenPrice'] == null) {
      if (prior['goal'] != null &&
          has('为什么|原因') &&
          !has('建议|推荐|这样|这么|方案|试算|能省|还差|怎么算|怎么得')) {
        return null;
      }
      if (has('不合理|值得.*(调整|考虑|注意)|浪费|没必要|不必要|不该花|冤枉|花得值')) {
        return _review(a, prior);
      }
      if (!has(
            '怎么省|如何省|怎么节约|怎么节省|省点钱|少花点|省钱建议|想省钱|还能省|省钱方案|节流|省钱的办法|怎样省|哪里能省|可以省|省在哪|省钱计划|能省什么|省点|省一些|少花一点|开源节流|降低开销|缩减开销|省钱|省一笔|省些',
          ) &&
          !has('换一个|换个|换一套|还有.*办法|别的办法|其他办法') &&
          !(_refusals(q).isNotEmpty ||
              has(
                '(?:其他|还有|哪些).*(?:开支|开销|消费).*(?:调整|省)|(?:外卖|购物).*(?:不想调整|不能动)',
              )) &&
          !(prior['goal'] != null &&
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

  Answer _review(Analysis a, Map<String, dynamic> state) {
    if (a.current.count == 0) {
      return Answer(a.summary, [], intent: 'reviewSpend');
    }
    if (_hasNecessary(state) || _blocksSwap(state) || _noPrice(state)) {
      return _localFacts(a, state);
    }
    final delivery = a.comparableMeals('外卖'), canteen = a.comparableMeals('食堂');
    if (delivery.count == 0 || canteen.count == 0) return _localFacts(a, state);
    return Answer(
      '${a.now.month.month}月可比外卖 ${delivery.count} 笔，共 ${yuan(delivery.amount)}。外卖平均每餐 ${yuan(delivery.mean)}，食堂 ${yuan(canteen.mean)}。只看价格无法判断这笔时间成本是否值得。',
      [
        delivery.evidence('可比外卖'),
        canteen.evidence('可比食堂'),
        a.current.evidence(a.basis),
      ],
      intent: 'reviewSpend',
    );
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
    a = a.dailyBasis;
    if (a.current.count == 0) return ask('还没有能用来试算的日常消费。可以先导入账单或核对待确认的付款。');
    final state = prior;
    final keep = <String>{
      ...List<String>.from(prior['keep'] ?? []),
      ...List<String>.from(input['keep'] ?? []),
    };
    if (input['goal'] != null && input['goal'] <= 0) {
      return ask('本月日常消费 ${yuan(a.current.amount)}，请给一个大于零且不超过这笔开销的目标。');
    }
    if (input['goal'] == null && prior['goal'] == null) {
      if (input['limit'] != null) return ask('还没有试算目标。下月想少花多少元？');
      if (input['canteenPrice'] != null) {
        state['canteenPrice'] = input['canteenPrice'];
      }
      final options = savings(a, conditions: state);
      final meal = options.options.where((o) => o.swap).firstOrNull;
      final named = options.options.any((o) => !o.swap && o.matches(q));
      if (meal != null && !named) {
        final times = meal.maxMeals.clamp(1, 4);
        final plan = options.generate(times * meal.perMeal, {meal: times});
        return Answer(
          '本月有 ${meal.group.count} 笔可比外卖，共 ${yuan(meal.group.amount)}。如果方便去食堂，可以从不赶时间的日子开始。${plan.lines.first.text}',
          [
            meal.group.evidence('可比外卖'),
            a.comparableMeals('食堂').evidence('可比食堂'),
          ],
          intent: 'reviewSpend',
        );
      }
      return _budgetAdvice(a, state, question: q) ?? _review(a, prior);
    }
    state.addAll(input);
    state['keep'] = keep.toList()..sort();
    final int target = state['goal'];
    final int? limit = state['limit'];
    final tea = a.current.where(
      (e) => const {'奶茶', '奶茶咖啡'}.contains(e.decision.detail),
    );
    final allocation = _Allocation(a, state);
    final delivery = allocation.untouched(a.comparableMeals('外卖')),
        canteen = a.comparableMeals('食堂');
    final shopping = a.current.where(
      (e) =>
          e.decision.category == Category.shopping &&
          allocation.available(e) > 0,
    );
    final shopAmount = allocation.remaining(shopping);
    final evidence = [
      a.current.evidence(a.basis),
      tea.evidence('奶茶'),
      delivery.evidence('可比外卖'),
      canteen.evidence('可比食堂'),
    ];
    final overview = RegExp(
      '花在|花哪|花到哪|钱都去|消费结构|支出结构|开销分布|分析.*(?:消费|开销|账单|支出|钱)',
    ).hasMatch(q);
    if (overview) {
      evidence.addAll(a.categories.entries.map((e) => e.value.evidence(e.key)));
    }
    Answer reply(String s) {
      if (overview) {
        final categories = a.categories.entries.toList()
          ..sort((x, y) => y.value.amount.compareTo(x.value.amount));
        final amounts = categories.map(
          (e) => '${e.key} ${yuan(e.value.amount)}',
        );
        s = '${a.basis}中，${amounts.join("、")}。\n$s';
      }
      return Answer(s, evidence, intent: 'trial', trialGoal: target);
    }

    if (target > a.current.amount) {
      return reply(
        '本月日常消费共 ${yuan(a.current.amount)}，即使全部省下，距离 ${yuan(target)} 还差 ${yuan(target - a.current.amount)}。你还想看看哪些开支能调整？',
      );
    }
    if (target <= 0) {
      return ask('本月日常消费 ${yuan(a.current.amount)}，请给一个大于零且不超过这笔开销的目标。');
    }
    final baseline =
        '以${a.now.month.month}月日常消费 ${yuan(a.current.amount)} 为准，下月想少花 ${yuan(target)}，对应上限 ${yuan(a.current.amount - target)}。';
    final protected = keep
        .map((s) => s == '奶茶' ? '奶茶 ${yuan(tea.amount)}' : s)
        .join('、');
    final preserve = protected.isEmpty ? '' : '$protected不动。';
    final mealBlocked = _blocksSwap(state);
    final shopOK = shopping.count > 0 && !_noPause(state);
    final shopLabel = _hasNecessary(state) ? '扣除必要支出后的购物' : '购物';
    if (prior['pendingShop'] == true &&
        RegExp(r'^(可以|同意|行|好|加上购物)$').hasMatch(q)) {
      state['method'] = 'both';
    }
    final choice = _priceAnswer(state, q);
    state.remove('pendingShop');
    state.remove('pendingPrice');
    final method = state['method'] ?? 'auto';
    final onlyMeal = method == 'meal';
    if (mealBlocked && onlyMeal) return ask('保留项和换餐要求有冲突，你愿意调整哪一项？');
    final quoted = state['canteenPrice'] as int?;
    final canteenMean = quoted ?? canteen.mean;
    final saving = delivery.mean - canteenMean;
    final canSwap =
        !mealBlocked && delivery.count > 0 && canteenMean > 0 && saving > 0;
    final prices =
        '按本月外卖均价 ${yuan(delivery.mean)}、${quoted == null ? '食堂均价' : '你给出的食堂餐价'} ${yuan(canteenMean)} 算，每次预计省 ${yuan(saving)}。';
    final signature = jsonEncode([
      target,
      limit,
      state['keep'],
      ?quoted,
      method,
      if (mealBlocked) 'noMeal',
      if ((state['rejected'] as List?)?.contains('price') == true) 'noPrice',
      if (_noPause(state)) 'noPause',
      if (_hasNecessary(state))
        [
          for (final id
              in (state['facts'] as Map).keys.cast<String>().toList()..sort())
            [id, state['facts'][id]['cents']],
        ],
    ]);
    if (state['conditions'] != signature) {
      state['conditions'] = signature;
      state['shown'] = (state['proposals'] as Map?)?[signature] ?? <String>[];
      state.remove('option');
      if (state['priceChoice'] != false) state.remove('priceChoice');
    } else {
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
      if (!shown.contains(key) && shown.length >= 3) {
        return reply('相同条件下已经展示过三套方案了。');
      }
      state['option'] = key;
      if (!shown.contains(key)) shown.add(key);
      state['shown'] = shown;
      (state['proposals'] ??= <String, dynamic>{})[signature] = shown;
      return reply('$s\n这是试算，尚未创建计划。');
    }

    if (method == 'auto' &&
        action != 'alternative' &&
        ((delivery.count == 0 && !shopOK) ||
            RegExp('娱乐|游戏|咖啡|交通|出行|电影|通勤|打车|地铁|公交|社交|买书|话费|会员|伙食')
                .hasMatch(q))) {
      final plan = _budgetAdvice(a, state, target: target, question: q);
      if (plan != null) return plan;
    }
    if (!canSwap && method == 'auto' && shopOK && delivery.count == 0) {
      option = 'shop';
    }
    if (option == 'shop') {
      if (!shopOK) return reply('$baseline$preserve没有可核对的购物调整空间。你愿意调整哪一项？');
      evidence.add(shopping.evidence('日常购物'));
      final available = shopAmount;
      if (available < target) {
        return reply(
          '$baseline$preserve$shopLabel合计只有 ${yuan(available)}，即使全部推迟也还差 ${yuan(target - available)}。还有哪项可以调整？',
        );
      }
      return propose(
        '$baseline$preserve本月$shopLabel ${yuan(available)}。如果其中有 ${yuan(target)} 可推迟，下月把$shopLabel控制在 ${yuan(available - target)} 以内就能达到目标。先核对是否有必需品，能推迟的部分有多少？',
        'shop',
      );
    }
    if (!canSwap) {
      if (delivery.count > 0 && canteenMean == 0) {
        state['awaitingCanteen'] = true;
        return reply(
          '$baseline$preserve本月可比外卖 ${delivery.count} 笔，均价 ${yuan(delivery.mean)}。如果换成食堂，你通常一餐花多少钱？',
        );
      }
      if (delivery.count == 0) {
        return reply('$baseline$preserve没有能直接比较的外卖记录。你愿意调整的是哪一类开销？');
      }
      return reply('$baseline$preserve食堂均价没有更低，换餐暂时省不下钱。还有哪项可以调整？');
    }
    if (limit == null) {
      final ceiling = delivery.count * saving;
      final gap = target > ceiling
          ? '即使把 ${delivery.count} 次都换成食堂，预计也只能省 ${yuan(ceiling)}，还差 ${yuan(target - ceiling)}。'
          : '';
      if (target <= ceiling) {
        final required = (target + saving - 1) ~/ saving;
        return propose(
          '$baseline$preserve\n$prices\n按这个差价，下月换 $required 次就能省约 ${yuan(required * saving)}，日常消费约 ${yuan(a.current.amount - required * saving)}。如果不方便，可以告诉我最多愿意换几次。',
          'meal',
        );
      }
      if (!onlyMeal && shopOK && shopAmount >= target - ceiling) {
        // Try half the orders, increasing only if the rest exceeds shopping.
        final minimum = (target - shopAmount + saving - 1) ~/ saving;
        final swaps = minimum.clamp((delivery.count + 1) ~/ 2, delivery.count);
        final saved = swaps * saving;
        final rest = target - saved;
        evidence.add(shopping.evidence('日常购物'));
        final example =
            '$baseline$preserve\n$prices$gap\n'
            '举个例子，换 $swaps 次预计省 ${yuan(saved)}。如果下月原本有 ${yuan(rest)} 的非必需购物可以推迟，'
            '把$shopLabel从 ${yuan(shopAmount)} 控制到 ${yuan(shopAmount - rest)}，两项合计就能少花 ${yuan(target)}。';
        if (method == 'both') return propose(example, 'both');
        state['pendingShop'] = true;
        return reply('$example购物里有能推迟的部分吗？');
      }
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
          !_noPrice(state) &&
          method == 'auto' &&
          remaining > 0 &&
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
          return reply('$prefix\n$price按含包装和配送的实付价算，这个均价你觉得行吗？');
        }
      }
      if (!shopOK ||
          (onlyMeal &&
              !RegExp('其他|还有|别的|别处|另外').hasMatch(q) &&
              action != 'explain')) {
        return reply('$prefix\n只靠换餐无法达标。你愿意再调整哪项开销？');
      }
      evidence.add(shopping.evidence('日常购物'));
      if (shopAmount < gap) {
        return reply(
          '$prefix\n本月$shopLabel ${yuan(shopAmount)}，即使全省下也不够。你愿意再看哪项开销？',
        );
      }
      final shop =
          '本月$shopLabel ${yuan(shopAmount)}，如果里面有 ${yuan(gap)} 可以推迟，下月$shopLabel上限就是 ${yuan(shopAmount - gap)}。';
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

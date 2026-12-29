part of 'controller.dart';

/// One line covers a disjoint set of daily payments. Amounts are net of
/// refunds, AA credits and the protected part of each payment.
class SavingOption {
  SavingOption(
    this.label,
    this.group,
    this.available, {
    this.perMeal = 0,
    this.maxMeals = 0,
    this.canteenPrice = 0,
    this.quoted = false,
  });
  final String label;
  final Group group;
  final int available, perMeal, maxMeals, canteenPrice;
  final bool quoted;
  bool get swap => perMeal > 0;
  bool get canHalve =>
      !swap &&
      group.count > 0 &&
      group.count.isEven &&
      available == group.amount &&
      available > 1;
  int get halfAmount => ratio(group.amount, 2);
  bool get suggested =>
      swap ||
      group.rows.first.decision.category == Category.entertainment ||
      group.rows.first.decision.category == Category.shopping;
  bool matches(String q) {
    final category = group.rows.first.decision.category!;
    final detail = group.rows.first.decision.detail;
    if (detail != null && q.contains(detail)) return true;
    if (q.contains(category.label)) return true;
    if (_aliases.entries.any(
      (item) => item.value == category.label && q.contains(item.key),
    )) {
      return true;
    }
    return switch (category) {
      Category.transport => RegExp('通勤|出行|打车|地铁|公交').hasMatch(q),
      Category.entertainment => RegExp('电影|游戏|会员').hasMatch(q),
      Category.education => RegExp('学习|教材|买书').hasMatch(q),
      Category.social => q.contains('人情'),
      Category.living => RegExp('话费|套餐|缴费|日用品').hasMatch(q),
      Category.food => RegExp('吃饭|伙食|吃喝').hasMatch(q),
      _ => false,
    };
  }

  String get action => switch (group.rows.first.decision.category!) {
    Category.shopping => '把可等的购买推迟到下月以后',
    Category.entertainment => '先取消闲置续费或少安排一次付费娱乐',
    Category.transport => '如果有短途打车，挑时间充裕的几趟改乘公交或地铁，通勤刚需照旧',
    Category.food when label.contains('奶茶') || label.contains('咖啡') =>
      '少买几次饮品，改为自带',
    Category.food when label.contains('聚餐') => '和朋友约一个人均预算，按自己承担的部分算',
    Category.food when label.contains('外卖') => '保留点餐次数，先从非必需的凑单和加购里省',
    Category.food => '正常三餐照旧，优先减少额外的零食和加购',
    Category.social => '和朋友商量一次花费更低的活动',
    Category.education => '优先借阅或使用已有学习资料',
    Category.living => '先检查重复缴费和闲置套餐',
    Category.other => '核对明细后，推迟其中可选的部分',
  };
}

class SavingPlan {
  SavingPlan(this.baseline, this.goal, this.lines, this.saved, this.projected);
  final Map<String, int> projected;
  final int baseline, goal, saved;
  final List<({SavingOption option, String text})> lines;
  String get summary {
    final difference = goal - saved;
    return '预计少花 ${yuan(saved)}，下月日常消费约 ${yuan(baseline - saved)}。'
        '${difference > 0 ? "离目标还差 ${yuan(difference)}。" : ""}';
  }
}

class Savings {
  Savings(this.daily, this.options, this.keep, this.limit, this.goal);
  final Analysis daily;
  final List<SavingOption> options;
  final Set<String> keep;
  final int? limit, goal;

  SavingPlan generate(
    int target,
    Map<SavingOption, int> limits, {
    Set<String> halves = const {},
    Set<String> excluded = const {},
  }) {
    if (target <= 0) throw ArgumentError('请输入大于零的目标');
    final lines = <({SavingOption option, String text})>[];
    var saved = 0;
    final projected = daily.items.map(
      (label, group) => MapEntry(label, group.amount),
    );
    var baseline = daily.current.amount;
    for (final label in excluded) {
      final group = daily.items[label];
      if (group == null ||
          limits.keys.any((o) => o.group.rows.any((e) => itemOf(e) == label))) {
        throw ArgumentError('排除项不能重复参与节省');
      }
      baseline -= group.amount;
      projected.remove(label);
    }
    // A fixed frequency is a commitment, not a monetary ceiling.
    for (final label in halves) {
      final o = limits.keys.singleWhere((o) => o.label == label);
      if (!o.canHalve || limits[o]! < o.halfAmount) {
        throw ArgumentError('请核对减半条件');
      }
      saved += o.halfAmount;
      projected[label] = projected[label]! - o.halfAmount;
      lines.add((
        option: o,
        text:
            '${o.label}按原均价估算，${o.group.count} 笔减至 ${o.group.count ~/ 2} 笔，'
            '预计少花 ${yuan(o.halfAmount)}，还需 ${yuan(o.group.amount - o.halfAmount)}。',
      ));
    }
    // The meal replacement has a measured unit price. Allocate any remaining
    // gap proportionally across the user's selected spending caps.
    final selected = options
        .where((o) => !halves.contains(o.label) && (limits[o] ?? 0) > 0)
        .toList();
    var pool = selected
        .where((o) => !o.swap)
        .fold<int>(0, (n, o) => n + limits[o]!.clamp(0, o.available));
    for (final o in selected) {
      final gap = target - saved;
      if (gap <= 0) break;
      if (o.swap) {
        final n = BigInt.from(o.group.count);
        final spread =
            BigInt.from(o.group.amount) - BigInt.from(o.canteenPrice) * n;
        final needed = (BigInt.from(gap) * n + spread - BigInt.one) ~/ spread;
        final count = needed.toInt().clamp(0, limits[o]!.clamp(0, o.maxMeals));
        // Round the total once to avoid a negative balance when replacing
        // all meals whose exact mean contains a fraction of a cent.
        final from = itemOf(o.group.rows.first);
        final to = '${Category.food.label} · 食堂';
        final cost = count * o.canteenPrice;
        final removed =
            ((BigInt.from(o.group.amount) * BigInt.from(count) + (n >> 1)) ~/ n)
                .toInt();
        final amount = removed - cost;
        projected[from] = projected[from]! - removed;
        projected[to] = (projected[to] ?? 0) + cost;
        saved += amount;
        lines.add((
          option: o,
          text:
              '把 $count 次外卖换成食堂，预计少花 ${yuan(amount)}。'
              '外卖均价 ${yuan(o.group.mean)}，${o.quoted ? "按你提供的" : "账单中的"}食堂餐价 ${yuan(o.canteenPrice)}，每餐预计相差 ${yuan(o.perMeal)}。',
        ));
      } else {
        final cap = limits[o]!.clamp(0, o.available);
        final amount = gap >= pool
            ? cap
            : ((BigInt.from(cap) * BigInt.from(gap) + BigInt.from(pool ~/ 2)) ~/
                      BigInt.from(pool))
                  .toInt();
        pool -= cap;
        if (amount == 0) continue;
        final total = o.group.amount;
        projected[o.label] = projected[o.label]! - amount;
        saved += amount;
        lines.add((
          option: o,
          text:
              '${o.label}本月 ${o.group.count} 笔，共 ${yuan(total)}。'
              '${o.action}，下月控制在 ${yuan(total - amount)} 以内，预计少花 ${yuan(amount)}。',
        ));
      }
    }
    if (projected.values.any((v) => v < 0) ||
        projected.values.fold<int>(0, (n, v) => n + v) != baseline - saved) {
      throw StateError('支出分项与预计总额不符，请重新核对');
    }
    return SavingPlan(baseline, target, lines, saved, projected);
  }
}

extension SavingsAnalysis on Conversation {
  Savings savings(
    Analysis a, {
    Map<String, dynamic>? conditions,
    int? canteenPrice,
  }) {
    final state = conditions ?? _state(a);
    final daily = a.dailyBasis;
    final allocation = _Allocation(daily, state);
    final options = <SavingOption>[];
    final meals = allocation.untouched(daily.comparableMeals('外卖'));
    final price =
        canteenPrice ??
        state['canteenPrice'] as int? ??
        daily.comparableMeals('食堂').mean;
    final limit = state['limit'] as int?;
    final n = (limit ?? meals.count).clamp(0, meals.count);
    final swapIds = <String>{};
    if (!_blocksSwap(state) &&
        n > 0 &&
        price > 0 &&
        meals.mean > price &&
        state['method'] != 'shop') {
      options.add(
        SavingOption(
          '外卖换食堂',
          meals,
          meals.amount,
          maxMeals: n,
          perMeal: meals.mean - price,
          canteenPrice: price,
          quoted: canteenPrice != null || state['canteenPrice'] != null,
        ),
      );
      swapIds.addAll(meals.rows.map((e) => e.id));
    }
    final groups = daily.current
        .where(
          (e) =>
              !swapIds.contains(e.id) &&
              allocation.available(e) > 0 &&
              !e.decision.unclassified &&
              !(e.decision.category == Category.shopping && _noPause(state)) &&
              !(e.decision.detail == '外卖' && _noPrice(state)) &&
              state['method'] != 'meal' &&
              (state['method'] != 'shop' ||
                  e.decision.category == Category.shopping),
        )
        .split(itemOf);
    final bySize = groups.entries.toList()
      ..sort((a, b) => b.value.amount.compareTo(a.value.amount));
    for (final entry in bySize) {
      options.add(
        SavingOption(entry.key, entry.value, allocation.remaining(entry.value)),
      );
    }
    return Savings(
      daily,
      options,
      _list(state, 'keep'),
      limit,
      state['goal'] as int?,
    );
  }

  Answer? _budgetAdvice(
    Analysis a,
    Map<String, dynamic> state, {
    int? target,
    String? question,
  }) {
    final data = savings(a, conditions: state);
    final selectable = data.options.where(
      (o) =>
          !o.swap &&
          !(o.group.rows.first.decision.detail == '食堂' && _blocksSwap(state)),
    );
    final named = selectable
        .where((o) => question != null && o.matches(question))
        .toList();
    final candidates = named.isNotEmpty
        ? named
        : selectable.where((o) => o.suggested).toList();
    if (candidates.isEmpty) {
      final flexible = selectable
          .where(
            (o) =>
                const {
                  Category.food,
                  Category.transport,
                  Category.social,
                }.contains(o.group.rows.first.decision.category) &&
                o.group.rows.first.decision.detail != '食堂',
          )
          .firstOrNull;
      if (flexible != null) candidates.add(flexible);
    }
    if (candidates.isEmpty) return null;
    final first = candidates.first;
    if (target == null && candidates.length > 1) {
      candidates.removeRange(1, candidates.length);
    }
    final goal =
        target ??
        (first.group.count > 1 ? first.group.mean : (first.available + 9) ~/ 10)
            .clamp(1, first.available);
    final plan = data.generate(goal, {
      for (final o in candidates) o: o.available,
    });
    final note = target == null
        ? (first.group.count > 1 ? '可以先按一笔平均开销试试。' : '先按这项开销的十分之一试算，看看是否能接受。')
        : '目标是少花 ${yuan(target)}。';
    return Answer(
      [
        '$note以${a.now.month.month}月日常消费 ${yuan(plan.baseline)} 为基准，只调整可选支出。',
        for (final line in plan.lines) line.text,
        plan.summary,
        if (data.keep.isNotEmpty)
          '${data.keep.join("、")}照旧。除保留项外的日常开支共 ${yuan(_Allocation(data.daily, state).remaining(data.daily.current))}。',
        '你可以告诉我哪部分必须保留，我再按实际情况重算。',
      ].join('\n'),
      [
        for (final line in plan.lines)
          line.option.group.evidence(line.option.label),
      ],
      intent: target == null ? 'reviewSpend' : 'trial',
      trialGoal: target,
    );
  }
}

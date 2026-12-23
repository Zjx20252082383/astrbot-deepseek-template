part of 'controller.dart';

/// A local what-if calculation, never a budget change or a saved plan.
extension _MealEstimate on Conversation {
  Answer? _mealEstimate(Analysis a, String text) {
    final q = text.replaceAll(RegExp(r'[\s，,。！？!?]'), '');
    final goal = RegExp(
      r'^下个?月(?:日常(?:开销|消费))?(?:我)?想(?:少花?|省下?)(\d{1,7})(?:元|块钱?)(?:奶茶不动|保留奶茶|别动奶茶)?$',
    ).firstMatch(q);
    final rule = RegExp(r'^只(?:把|将)?外卖换成?食堂最多(?:换)?(\d{1,4})次$').firstMatch(q);
    final cancel = q == '取消试算' || q == '不试算了';
    if (goal == null &&
        rule == null &&
        !cancel &&
        !RegExp(r'下个?月.*(?:少|省).*\d|外卖.*换.*食堂').hasMatch(q)) {
      return null;
    }
    Answer stop(String reason) => Answer(reason, [], intent: 'stopTrial');
    if (cancel) return stop('已停止这次试算，预算没有变化。');
    if (!a.daily) return stop('切到「日常消费」再试算，这样不会把一次性消费算进下月日常开销。');
    if (!a.now.ready) return stop('先补齐本月账单并核对交易，才能按这份账本估算。');
    if (rule == null && goal == null) {
      return stop('我只会试算外卖换食堂，不会自行调整其他项目。请说清下月想少花多少元，再确认最多换几次。');
    }
    final prior = _active(a)
        .where((r) => r['trialGoal'] != null || r['intent'] == 'stopTrial')
        .firstOrNull;
    final int? previousGoal = prior?['trialGoal'];
    final target = goal == null ? previousGoal : int.parse(goal[1]!) * 100;
    if (target == null) return stop('还没有试算目标。下月日常开销想少花多少元？');
    if (target <= 0 || target > a.current.amount) {
      return stop('本月日常开销是 ${yuan(a.current.amount)}，请给一个大于零且不超过这笔开销的目标。');
    }
    final delivery = a.comparableMeals('外卖'), canteen = a.comparableMeals('食堂');
    final tea = a.current.where(
      (e) => const {'奶茶', '奶茶咖啡'}.contains(e.decision.detail),
    );
    final evidence = [
      a.current.evidence(a.basis),
      tea.evidence('奶茶'),
      delivery.evidence('可比外卖'),
      canteen.evidence('可比食堂'),
    ];
    Answer reply(String message) =>
        Answer(message, evidence, intent: 'trial', trialGoal: target);
    final keep = tea.count == 0 ? '其他开销不动' : '奶茶 ${yuan(tea.amount)}和其他开销都不动';
    final baseline =
        '${a.now.month.month}月日常消费 ${yuan(a.current.amount)}，下月想少花 ${yuan(target)}，对应上限 ${yuan(a.current.amount - target)}。';
    if (delivery.count == 0 || canteen.count == 0) {
      return reply(
        '$baseline$keep。缺少可比的${delivery.count == 0 ? "外卖" : "食堂"}价格，请先核对相关明细。',
      );
    }
    final saving = delivery.mean - canteen.mean;
    if (saving <= 0) return reply('$baseline食堂均价没有更低，换餐暂时省不下钱。');
    final prices =
        '按本月外卖均价 ${yuan(delivery.mean)}、食堂均价 ${yuan(canteen.mean)} 算，每次预计省 ${yuan(saving)}。';
    if (rule == null) {
      return reply('$baseline$keep。\n$prices\n如果只把外卖换成食堂，你最多愿意换几次？');
    }
    final limit = int.parse(rule[1]!);
    final available = limit < delivery.count ? limit : delivery.count;
    final times = (target + saving - 1) ~/ saving;
    if (times > available) {
      return reply(
        '按你的限制和现有外卖笔数，最多换 $available 次，预计省 ${yuan(available * saving)}，还差 ${yuan(target - available * saving)}。$keep。\n$prices',
      );
    }
    final saved = times * saving;
    return reply(
      '下月把 $times 次外卖换成食堂，预计少花 ${yuan(saved)}，日常开销约 ${yuan(a.current.amount - saved)}。$keep。\n$prices${times > 1 ? "换 ${times - 1} 次只能省 ${yuan((times - 1) * saving)}。" : ""}\n这是试算，尚未创建计划。',
    );
  }
}

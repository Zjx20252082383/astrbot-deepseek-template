part of 'controller.dart';

// Keep direct lookups, cross-month comparisons and exact ledger operations on
// the narrower existing channel. Only manual demo turns may include question text.
bool _needsAdvice(String q, Answer local) {
  if ({
    'scope',
    'stopTrial',
    'voice',
    'previous',
    'previousShare',
    'change',
    'share',
    'balance',
    'fixed',
    'unusual',
    'time',
    'habits',
    'small',
  }.contains(local.intent)) {
    return false;
  }
  if (RegExp('退款|分摊|代付|改分类|上个月|上月|环比').hasMatch(q)) return false;
  if (local.intent == 'amount' &&
      RegExp(
        r'^(?:那|本月|这个月|这月|我|\d{1,2}月|日常开销里|日常消费|[，, ]|外卖|奶茶|食堂|购物|聚餐|花|了|共|一共|多少|钱|几次|几笔|均价|平均|每笔|呢|[?？。])+$',
      ).hasMatch(q)) {
    return false;
  }
  return true;
}

const _actions = {
  'review',
  'save',
  'alternative',
  'explain',
  'lookup',
  'clarify',
  'overview',
};
const _protected = {'外卖', '食堂', '购物消费', '奶茶', '聚餐', '餐饮美食', '游戏', '休闲娱乐'};
const _label = {'delivery': '可比外卖', 'canteen': '可比食堂', 'tea': '奶茶'};
String consultationLabel(String code) =>
    _label[code] ?? Category.values.byName(code).label;

extension _Consultation on Conversation {
  Future<({Answer answer, String source})> _consult(
    Analysis a,
    String question,
    Voice voice,
    Answer fallback,
    Future<bool> Function(String, String)? preview,
    bool Function() current,
  ) async {
    final q = _normalize(question);
    final prior = _plan(a);
    if (_declinedShopping(prior, q)) {
      return (answer: fallback, source: '本地分析');
    }
    final offline =
        {'trial', 'reviewSpend', 'clarify'}.contains(fallback.intent)
        ? fallback
        : Answer('我还不能确定你的意思。想看哪些开销值得调整，还是按目标试算下月能省多少？', [], intent: 'clarify');
    if (!allowed || !a.now.ready || preview == null || a.current.count == 0) {
      return (answer: offline, source: '本地分析');
    }
    // Never attach history, custom labels, row data or previous prompts.
    if (question.length > 180 ||
        RegExp(
          r'[^一-龥0-9，。？！、,.!?%％：: 元（）()“”「」\s]|[0-9]{6}|姓名|电话|住址|身份证|联系|订单|卡号|账号|微信号|单号|地址|密码|密钥|商户|商家|我叫|路\d|小区|学校名|转账',
        ).hasMatch(question) ||
        RegExp(r'\d{6}').hasMatch(q)) {
      return (
        answer: Answer(
          '这条问题可能含个人信息、特殊符号或过长，已留在本机。请用简短中文描述目标，去掉姓名、联系方式和订单等信息。',
          [],
          intent: 'clarify',
        ),
        source: '本地分析 · 未发送',
      );
    }
    final groups = <String, Group>{
      for (final g in a.categories.values)
        g.rows.first.decision.category!.name: g,
      'delivery': a.comparableMeals('外卖'),
      'canteen': a.comparableMeals('食堂'),
      'tea': a.current.where(
        (e) => const {'奶茶', '奶茶咖啡'}.contains(e.decision.detail),
      ),
    };
    final data = {
      'type': 'consult',
      'request_id': AnalysisArchive.id(),
      'version': a.now.version,
      'month': period(a.now.month),
      'basis': a.daily ? 'daily' : 'total',
      'platform': scopeName(a.platform),
      'topic': safeTopic(topic),
      'voice': voice.name,
      'question': question.trim().replaceAll(RegExp(r'\s+'), ' '),
      'constraints': {
        for (final k in [
          'goal',
          'limit',
          'keep',
          'method',
          'pendingShop',
          'option',
        ])
          if (prior.containsKey(k)) k: prior[k],
      },
      'metrics': [
        for (final e in groups.entries)
          if (e.value.count > 0)
            {'code': e.key, 'amount': e.value.amount, 'count': e.value.count},
      ],
    };
    final body = jsonEncode(data);
    if (!await preview(consent.recipient, body) || !current() || !allowed) {
      return (answer: offline, source: '本地分析 · 未发送');
    }
    try {
      final r = await _send(body, current);
      if (!current() || !allowed) throw const FormatException();
      final answer = _interpret(a, q, prior, r, data, voice);
      return (answer: answer, source: '大肥鱼 · AI 辅助');
    } catch (_) {
      return (answer: offline, source: '本地分析 · 服务不可用或回复未通过校验');
    }
  }

  Answer _interpret(
    Analysis a,
    String q,
    Map<String, dynamic> prior,
    Map<String, dynamic> r,
    Map<String, dynamic> request,
    Voice voice,
  ) {
    void ensure(bool ok) {
      if (!ok) throw const FormatException();
    }

    const fields = {
      'request_id',
      'version',
      'action',
      'focus',
      'comment',
      'style',
      'protect',
      'goal',
      'limit',
      'method',
    };
    ensure(
      r.length == fields.length &&
          fields.containsAll(r.keys) &&
          r['request_id'] == request['request_id'] &&
          r['version'] is int &&
          r['version'] == a.now.version,
    );
    final String action = r['action'],
        focus = r['focus'],
        comment = r['comment'];
    final keep = List<String>.from(r['protect']);
    ensure(
      _actions.contains(action) &&
          topics.contains(focus) &&
          keep.every(_protected.contains),
    );
    ensure(
      {'plain', 'gentle', 'focus'}.contains(r['style']) &&
          comment.length <= 100 &&
          !RegExp(
            r'[\d¥￥%<>/\n]|[零一二三四五六七八九十百千万两]+[元块次笔顿%]|已[为帮]?你?(创建|保存|扣款|省下)|https?|转账',
          ).hasMatch(comment),
    );
    final input = _constraints(q);
    // An inferred value must be quoted in this turn, never copied from metrics.
    for (final key in ['goal', 'limit']) {
      final x = r[key];
      if (x == null || input.containsKey(key)) continue;
      ensure(x is int && x >= 0 && x <= (key == 'goal' ? 99999 : 9999));
      final unit = key == 'goal' ? '元|块' : '次|餐|顿';
      ensure(RegExp('(?<![0-9.])$x(?:$unit)').hasMatch(q));
      input[key] = key == 'goal' ? x * 100 : x;
    }
    input['keep'] = <String>{
      ...keep,
      ...List<String>.from(input['keep'] ?? []),
    }.toList();
    final method = r['method'];
    ensure({'auto', 'meal', 'shop', 'both'}.contains(method));
    if (method != 'auto' &&
        !input.containsKey('method') &&
        !RegExp('不可以|不同意|不想|不考虑|不要|不愿|不动|不行|可以吗').hasMatch(q) &&
        q.contains(method == 'meal' ? '外卖' : '购物') &&
        RegExp('只|可以|愿意|同意|加上|也算').hasMatch(q)) {
      input['method'] = method;
    }
    final state = {
      ...prior,
      ...input,
      'keep': <String>{
        ...List<String>.from(prior['keep'] ?? []),
        ...input['keep'],
      }.toList(),
    };
    final Answer result;
    final acceptsShopping =
        prior['pendingShop'] == true &&
        RegExp(r'^(可以|同意|行|好|加上购物)$').hasMatch(q);
    if (action == 'clarify' &&
        !acceptsShopping &&
        input['goal'] == null &&
        input['limit'] == null) {
      return Answer(
        comment.isEmpty ? '具体想调整哪类开销？' : comment,
        [],
        intent: 'clarify',
      );
    } else if ({'save', 'alternative', 'explain'}.contains(action) ||
        acceptsShopping ||
        input['limit'] != null ||
        input['goal'] != null) {
      result = _estimate(a, q, prior, action, input);
    } else if (action == 'lookup') {
      result = local(a, '${focus == 'all' ? '整体' : focus}多少', voice: voice);
    } else if (action == 'overview') {
      final sorted = a.categories.entries.toList()
        ..sort((x, y) => y.value.amount.compareTo(x.value.amount));
      result = Answer(
        [
          a.summary,
          for (final e in sorted.take(3))
            '${e.key} ${yuan(e.value.amount)}（${share(e.value.amount, a.current.amount)}）',
        ].join('\n'),
        [for (final e in sorted.take(3)) e.value.evidence(e.key)],
        intent: 'overview',
      );
    } else {
      result = _review(a, focus, state);
    }
    final lead =
        voice == Voice.friendly && r['style'] == 'gentle' && action == 'review'
        ? '先别急着给自己打分。'
        : '';
    final note =
        comment.isEmpty || voice == Voice.numbers || result.intent == 'clarify'
        ? ''
        : '$lead$comment\n';
    return Answer(
      '$note${result.text}',
      result.refs,
      topic: result.topic,
      intent: result.intent,
      trialGoal: result.trialGoal,
      plan: result.plan ?? (keep.isNotEmpty ? state : null),
    );
  }
}

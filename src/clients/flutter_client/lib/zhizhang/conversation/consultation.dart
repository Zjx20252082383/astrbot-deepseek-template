part of 'controller.dart';

// Keep direct lookups, cross-month comparisons and exact ledger operations on
// the narrower existing channel. Only manual demo turns may include question text.
bool _needsAdvice(String q, Answer local) {
  if (RegExp('退款|分摊|代付|改分类|上个月|上月|环比').hasMatch(q)) return false;
  // "为什么" alone is not evidence of a month-to-month comparison.
  if (local.intent == 'change') {
    if (RegExp('太多|太频繁|偏多|合不合理|不合理|多不多|划算|值不值|浪费').hasMatch(q) &&
        !RegExp('同比|对比|比上|相比|变化|比以前|比之前|上期|上个').hasMatch(q)) {
      return true;
    }
    return RegExp('为什么|原因').hasMatch(q) &&
        !RegExp('变化|比上|相比|差多少|多花|少花|差异|贵了|便宜了|次数变|笔数变|多了|少了|对比|最近').hasMatch(q);
  }
  if ({
    'scope',
    'stopTrial',
    'voice',
    'previous',
    'previousShare',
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
const adviceLabels = {
  'meal': '换餐',
  'price': '比价或减少附加费',
  'pause': '推迟非急需购买',
  'track': '记录核对',
  'portion': '调整分量或搭配',
  'other': '其他做法',
};

bool _asksForDifferentAdvice(String q) => RegExp(
  '不现实|做不到|不适合|不接受|不想这样|换个|换一套|换种|还有.*办法|(?:别的|其他|其它)(?:省钱|节省|省开支)?(?:建议|办法|方案|思路)',
).hasMatch(q);

bool _declinesCanteen(String q) => RegExp(
  '不(?:太)?(?:想|愿意?|方便|能|打算|考虑|要)(?:再|经常)?(?:去|吃|去吃|换成|换到|改吃|改去|把外卖换成)?食堂|没(?:时间|空)去食堂|食堂(?:太远|不方便|去不了)|不想换餐',
).hasMatch(q);

bool _blocksSwap(Map<String, dynamic> state) =>
    (state['rejected'] as List?)?.contains('meal') == true ||
    List<String>.from(state['keep'] ?? []).any(['外卖', '食堂', '餐饮美食'].contains);

String _priceExample(Group delivery) => delivery.mean > 100
    ? '如果下月也点${delivery.count}次，平均每单便宜1元，就能少花约${yuan(delivery.count * 100)}'
    : '';

// Use the same explicit preferences for preview, local fallback and validation.
// Amounts and caps remain separate so the calculator can detect a new trial.
Map<String, dynamic> _adviceState(
  Map<String, dynamic> prior,
  String q,
  Map<String, dynamic> input,
) {
  final keep = <String>{
    ...List<String>.from(prior['keep'] ?? []),
    ...List<String>.from(input['keep'] ?? []),
  };
  final last = prior['lastIdea'];
  final noCanteen = _declinesCanteen(q);
  final rejected = <String>{
    ...List<String>.from(prior['rejected'] ?? []),
    if (noCanteen) 'meal',
    if (last is String && _asksForDifferentAdvice(q)) last,
  };
  final quality =
      RegExp('不.{0,4}(降低|牺牲|影响|改变).{0,4}(生活质量|生活品质|体验)|保持.{0,4}(生活质量|生活品质)')
          .hasMatch(q) ||
      (noCanteen && RegExp('图方便|省事|省时间|忙|没时间|没空|不方便').hasMatch(q));
  return {
    ...prior,
    if (quality) 'keepQuality': true,
    if (rejected.isNotEmpty) 'rejected': rejected.toList(),
    if (keep.isNotEmpty) 'keep': keep.toList(),
  };
}

// A second guard for explicit cuts in free prose. The actual calculator
// always enforces keep/limit separately, even when the comment is discarded.
bool _conflictsWithPlan(String text, Map<String, dynamic> state) {
  final keep = List<String>.from(state['keep'] ?? []);
  final names = <String>{
    for (final item in keep)
      switch (item) {
        '购物消费' => '购物|买东西|买衣服|shopping',
        '餐饮美食' => '餐饮|外卖|奶茶|食堂|聚餐|food|delivery|canteen|tea',
        '奶茶' => '奶茶|tea',
        '外卖' => '外卖|delivery',
        '食堂' => '食堂|canteen',
        _ => item,
      },
  };
  if (state['limit'] == 0 || state['method'] == 'shop' || _blocksSwap(state)) {
    final advice = text.replaceAll(
      RegExp(
        '(?:不必|不用|不需要|无需|不想|不太想|不方便|不建议|不考虑|不再|不)(?:再|特意)?(?:去食堂|换餐|换成食堂|改吃食堂)',
      ),
      '',
    );
    if (RegExp(r'换餐|(?:改吃|去|换成|改去|吃|换到)食堂|\[swap(?:\.\d+)?\]')
        .hasMatch(advice)) {
      return true;
    }
  }
  if (state['priceChoice'] == false &&
      RegExp('外卖.{0,8}(降价|便宜|均价|单价)|压低.{0,5}外卖').hasMatch(text)) {
    return true;
  }
  if (names.isEmpty) return false;
  final item = '(?:${names.join("|")})';
  const cut = '(?:少喝|少点|少买|减少|戒掉?|停掉|砍|削减|缩减|压低|压缩|取消|推迟|暂缓|省掉|减半|不买|不喝)';
  final advice = text.replaceAll(
    RegExp('(?:不用|无需|不需要|不必|不想|不建议|不考虑|别|不)$cut'),
    '',
  );
  return RegExp('$cut[^，。！？、]{0,8}$item|$item[^，。！？、]{0,8}$cut')
      .hasMatch(advice);
}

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
    final input = _constraints(q);
    final prior = _adviceState(_plan(a), q, input);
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
    final lastIdea = prior['lastIdea'];
    final rejected = List<String>.from(prior['rejected'] ?? []);
    if (lastIdea != null &&
        rejected.length >= 3 &&
        _asksForDifferentAdvice(q) &&
        prior['goal'] == null &&
        input.isEmpty) {
      return (
        answer: Answer(
          '这些条件下已经看过三种做法了。你最想保留的是时间、口味，还是别的体验？',
          [],
          intent: 'clarify',
        ),
        source: '本地分析 · 未发送',
      );
    }
    final data = {
      'type': 'consult',
      'format': 'guided',
      'request_id': AnalysisArchive.id(),
      'version': a.now.version,
      'month': period(a.now.month),
      'basis': a.daily ? 'daily' : 'total',
      'platform': scopeName(a.platform),
      'topic': safeTopic(topic),
      'voice': voice.name,
      'question': question.trim().replaceAll(RegExp(r'\s+'), ' '),
      'constraints': {
        if (prior['keepQuality'] == true) 'keepQuality': true,
        if (lastIdea is String && adviceLabels.containsKey(lastIdea))
          'lastIdea': lastIdea,
        if (rejected.isNotEmpty) 'rejected': rejected,
        for (final k in [
          'goal',
          'limit',
          'keep',
          'method',
          'pendingShop',
          'pendingPrice',
          'priceChoice',
          'option',
        ])
          if (prior.containsKey(k) &&
              (k != 'keep' || (prior[k] as List).isNotEmpty))
            k: prior[k],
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
    final Map<String, dynamic> r;
    try {
      r = await _send(body, current);
    } on TimeoutException {
      return (answer: offline, source: '本地分析 · 等待服务超时');
    } catch (_) {
      return (answer: offline, source: '本地分析 · 未收到可用的服务回复');
    }
    try {
      if (!current() || !allowed) throw const FormatException();
      final answer = _interpret(a, q, prior, r, data, voice, groups);
      return (answer: answer, source: '大肥鱼 · AI 辅助');
    } catch (_) {
      return (answer: offline, source: '本地分析 · 回复未通过校验');
    }
  }

  Answer _interpret(
    Analysis a,
    String q,
    Map<String, dynamic> prior,
    Map<String, dynamic> r,
    Map<String, dynamic> request,
    Voice voice,
    Map<String, Group> groups,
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
    final idea = r['idea'];
    ensure(
      (idea == null || adviceLabels.containsKey(idea)) &&
          r.length == fields.length + (idea == null ? 0 : 1) &&
          r.keys.toSet().containsAll(fields) &&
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
          comment.length <= 360 &&
          !RegExp(
            r'[\d¥￥%％<>/]|[零一二三四五六七八九十百千万两〇点半]+[元块倍成折百千万%]|[二三四五六七八九十百千万两]+[次笔顿]|已[为帮]?你?(创建|保存|扣款|省下)|https?|转账|自动提醒|已.{0,5}计划|一定能|必须减少|已经?达标|已经?超支',
          ).hasMatch(comment.replaceAll(RegExp(r'\[swap\.[1-9]\d{0,3}\]'), '')),
    );
    final input = _constraints(q);
    final declined =
        _declinedShopping(prior, q) ||
        (prior['pendingShop'] == true && keep.contains('购物消费'));
    if (declined) keep.add('购物消费');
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
        (method == 'both'
            ? RegExp('可以|愿意|同意|加上|也算').hasMatch(q)
            : RegExp('只靠|仅靠|仅限|只考虑|只调整|只动|只把|只换').hasMatch(q))) {
      input['method'] = method;
    }
    final state = {
      ...prior,
      ...input,
      if (request['constraints']['keepQuality'] == true) 'keepQuality': true,
      'keep': <String>{
        ...List<String>.from(prior['keep'] ?? []),
        ...input['keep'],
      }.toList(),
    };
    if ((state['keep'] as List).contains('购物消费')) {
      state.remove('pendingShop');
    }
    final conflict = _conflictsWithPlan(comment, state);
    final Answer result;
    final acceptsShopping =
        state['pendingShop'] == true &&
        RegExp(r'^(可以|同意|行|好|加上购物)$').hasMatch(q);
    final priceReply = _priceAnswer(prior, q) != null;
    final trial =
        priceReply ||
        declined ||
        acceptsShopping ||
        input['limit'] != null ||
        input['goal'] != null;
    final analysis =
        {'review', 'overview'}.contains(action) ||
        ({'save', 'alternative'}.contains(action) &&
            state['goal'] == null &&
            comment.contains('['));
    if (!trial && analysis && voice != Voice.numbers) {
      ensure(!conflict);
      final rejected = List<String>.from(
        request['constraints']['rejected'] ?? [],
      );
      ensure(!rejected.contains(idea));
      if (rejected.isNotEmpty) state['rejected'] = rejected;
      if (idea != null) {
        state['lastIdea'] = idea;
      } else {
        state.remove('lastIdea');
      }
      state.remove('pendingShop');
      state.remove('pendingPrice');
      return _groundedReview(a, groups, comment, focus, state);
    }
    if (action == 'clarify' && !trial) {
      ensure(!conflict && !RegExp(r'[\[\]a-zA-Z]').hasMatch(comment));
      state.remove('pendingShop');
      state.remove('pendingPrice');
      return Answer(
        comment.isEmpty || voice == Voice.numbers ? '具体想调整哪类开销？' : comment,
        [],
        intent: 'clarify',
        plan: state,
      );
    } else if (trial || {'save', 'alternative', 'explain'}.contains(action)) {
      result = _estimate(
        a,
        q,
        prior,
        declined || priceReply ? 'save' : action,
        input,
      );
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
    final note =
        comment.isEmpty ||
            conflict ||
            voice == Voice.numbers ||
            result.intent != 'trial' ||
            priceReply ||
            (declined && action != 'save') ||
            action == 'clarify' ||
            RegExp(r'[\[\]a-zA-Z]').hasMatch(comment)
        ? ''
        : '$comment\n';
    return Answer(
      '$note${result.text}',
      result.refs,
      topic: result.topic,
      intent: result.intent,
      trialGoal: result.trialGoal,
      plan: result.plan ?? (input['keep'].isNotEmpty ? state : null),
    );
  }

  // The model chooses the explanation and where to cite facts. Only
  // approved groups supply the figures and drill-down links.
  Answer _groundedReview(
    Analysis a,
    Map<String, Group> groups,
    String text,
    String focus,
    Map<String, dynamic> state,
  ) {
    final refs = <String, Evidence>{};
    final seen = <String>{};
    final token = RegExp(r'\[([a-z]+)(?:\.(sum|mean|share|[1-9]\d{0,3}))?\]');
    final prose = text.replaceAll(token, '');
    if (RegExp(r'[\[\]a-zA-Z]').hasMatch(prose) ||
        prose.trim().length < 6 ||
        !token.hasMatch(text) ||
        a.current.amount <= 0) {
      throw const FormatException();
    }
    final keep = List<String>.from(state['keep']);
    final message = text.trim().replaceAllMapped(token, (m) {
      final code = m[1]!;
      final count = int.tryParse(m[2] ?? '');
      if (!seen.add(m[0]!) ||
          (count != null && code != 'swap') ||
          (m[2] != null &&
              (code == 'total' || (code == 'swap' && count == null)))) {
        throw const FormatException();
      }
      if (code == 'swap') {
        final d = groups['delivery']!, c = groups['canteen']!;
        if ((count != null &&
                (count > d.count || count > (state['limit'] ?? d.count))) ||
            (state['rejected'] as List?)?.contains('meal') == true ||
            !seen.add('swap') ||
            d.count == 0 ||
            c.count == 0 ||
            d.mean <= c.mean ||
            keep.any(['外卖', '食堂', '餐饮美食'].contains) ||
            state['limit'] == 0 ||
            state['method'] == 'shop') {
          throw const FormatException();
        }
        refs['delivery'] = d.evidence('可比外卖');
        refs['canteen'] = c.evidence('可比食堂');
        if (count != null) {
          return '按本月均价，外卖一顿${yuan(d.mean)}，食堂一顿${yuan(c.mean)}。'
              '每换一顿预计省${yuan(d.mean - c.mean)}，一个月换$count顿就能少花约${yuan((d.mean - c.mean) * count)}';
        }
        return '按外卖均价${yuan(d.mean)}和食堂均价${yuan(c.mean)}算，换一餐预计省${yuan(d.mean - c.mean)}';
      }
      refs['total'] = a.current.evidence(a.basis);
      if (code == 'total') return '${a.basis}共${yuan(a.current.amount)}';
      final g = groups[code];
      if (g == null || g.count == 0) throw const FormatException();
      final label = switch (code) {
        'delivery' => '外卖',
        'canteen' => '食堂',
        _ => consultationLabel(code),
      };
      refs[code] = g.evidence(consultationLabel(code));
      switch (m[2]) {
        case 'mean':
          return '$label平均每笔${yuan(g.mean)}';
        case 'sum':
          if (code == 'delivery' &&
              state['lastIdea'] == 'price' &&
              (state['rejected'] as List?)?.contains('meal') == true &&
              !keep.any(['外卖', '餐饮美食'].contains) &&
              state['goal'] == null &&
              g.count > 1 &&
              g.mean > 100) {
            return '外卖${g.count}笔合计${yuan(g.amount)}，平均每单${yuan(g.mean)}。${_priceExample(g)}';
          }
          return g.count == 1
              ? '$label只有1笔，花了${yuan(g.amount)}'
              : '$label${g.count}笔合计${yuan(g.amount)}';
        case 'share':
          return '$label占${a.basis}的${share(g.amount, a.current.amount)}';
      }
      final mean = g.count == 1 ? '' : '，平均每笔${yuan(g.mean)}';
      return '$label${g.count}笔，合计${yuan(g.amount)}$mean，占${a.basis}的${share(g.amount, a.current.amount)}';
    });
    return Answer(
      message,
      refs.values.toList(),
      topic: focus,
      intent: 'reviewSpend',
      plan: state,
    );
  }
}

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

enum SendChoice { cancel, once, remember }

typedef ConsultPreview = Future<SendChoice> Function(
  String recipient,
  String body,
);

bool _privateQuestion(String question) =>
    question.length > 180 ||
    RegExp(
      r'[^一-龥0-9，。？！、,.!?%％：: 元（）()“”「」\s]|[0-9]{6}|姓名|电话|住址|身份证|联系|订单|卡号|账号|微信号|单号|地址|密码|密钥|商户|商家|我叫|路\d|小区|学校名|转账|真实姓名|手机号|学号|银行卡|收件人|邮箱|我的名字',
    ).hasMatch(_normalize(question)) ||
    RegExp(r'\d{6}').hasMatch(question.replaceAll(RegExp(r'[\s，。、,.]'), ''));

extension _Consultation on Conversation {
  Future<
    ({
      Answer answer,
      String source,
      Map<String, dynamic> diagnostic,
      String? sent,
    })
  >
  _consult(
    Analysis a,
    String question,
    Voice voice,
    Answer fallback,
    Map<String, dynamic> state,
    Future<bool> Function(String, String)? preview,
    ConsultPreview? choose,
    bool Function() current,
  ) async {
    final q = _normalize(question);
    final groups = _groups(a);
    final id = AnalysisArchive.id();
    String? sent;
    final asks = RegExp('还有|哪里|哪些|怎么|如何|别的|其他|空间|办法|建议').hasMatch(q);
    final compound = _necessary(q) && asks;
    Answer offline() {
      if (fallback.intent == 'reviewSpend' &&
          state['facts'] == null &&
          state['keep'] == null &&
          state['rejected'] == null) {
        return fallback;
      }
      if (_hasNecessary(state) ||
          state['rejected'] != null ||
          state['keep'] != null) {
        return _localFacts(a, state, explain: asks || !_necessary(q));
      }
      if (fallback.intent == 'amount' && fallback.group != null) {
        return fallback;
      }
      return Answer('暂时无法判断。可以先查某类开销的金额和笔数。', [], intent: 'clarify');
    }

    result(Answer answer, String source, String stage, String reason) => (
      answer: answer,
      source: source,
      diagnostic: <String, dynamic>{
        'request_id': id,
        'stage': stage,
        'reason': reason,
      },
      sent: sent,
    );
    if (state['pending'] != null ||
        _clarifyingDay(q) ||
        !allowed ||
        !a.now.ready ||
        a.current.count == 0) {
      return result(offline(), '本地分析', 'local', 'scope');
    }
    if (_privateQuestion(question)) {
      return result(
        Answer(
          '这条问题可能含个人信息、特殊符号或过长，已留在本机。请去掉姓名、联系方式和订单等信息。',
          [],
          intent: 'clarify',
        ),
        '本地分析 · 未发送',
        'local',
        'privacy',
      );
    }
    if (voice == Voice.numbers) {
      return result(
        Answer(
          '${a.basis} ${yuan(a.current.amount)}\n${_Allocation(a, state).breakdown()}',
          [a.current.evidence(a.basis)],
          intent: 'reviewSpend',
        ),
        '本地核算',
        'local',
        'numbers',
      );
    }
    final protected = _Allocation(a, state).scopes(groups);
    final data = {
      'type': 'consult',
      'format': 'dialogue',
      'request_id': id,
      'version': a.now.version,
      'month': period(a.now.month),
      'basis': a.daily ? 'daily' : 'total',
      'platform': scopeName(a.platform),
      'topic': safeTopic(topic),
      'voice': voice.name,
      'question': question.trim().replaceAll(RegExp(r'\s+'), ' '),
      'constraints': {
        if (protected.isNotEmpty) 'protected': protected,
        for (final k in [
          'goal',
          'limit',
          'keep',
          'method',
          'pendingShop',
          'pendingPrice',
          'priceChoice',
          'option',
          'keepQuality',
          'rejected',
          'exceptions',
          'asked',
        ])
          if (state[k] != null &&
              !(state[k] is List && state[k].isEmpty) &&
              !(state[k] is Map && state[k].isEmpty))
            k: state[k],
      },
      'metrics': [
        for (final e in groups.entries)
          if (e.value.count > 0)
            {'code': e.key, 'amount': e.value.amount, 'count': e.value.count},
      ],
    };
    final body = jsonEncode(data);
    final who = consent.recipient;
    final scope = _permissionScope(a);
    bool active() =>
        current() &&
        allowed &&
        who == consent.recipient &&
        _permissionScope(a) == scope;
    final approved = remembered(a)
        ? SendChoice.once
        : choose != null
        ? await choose(who, body)
        : preview != null && await preview(who, body)
        ? SendChoice.once
        : SendChoice.cancel;
    if (approved == SendChoice.cancel || !active()) {
      return result(offline(), '本地分析 · 未发送', 'cancel', 'not_sent');
    }
    if (approved == SendChoice.remember) {
      await book.archive.authorize(scope, book.version, active);
      if (!active() || !remembered(a)) {
        return result(offline(), '本地分析 · 未发送', 'cancel', 'revoked');
      }
    }
    final Map<String, dynamic> response;
    try {
      sent = body;
      response = await _send(body, active);
    } on AnalysisFailure catch (error) {
      return result(offline(), '本地分析 · ${error.label}', 'server', error.name);
    } on TimeoutException {
      return result(offline(), '本地分析 · 等待服务超时', 'transport', 'timeout');
    } catch (_) {
      return result(offline(), '本地分析 · 未收到可用的服务回复', 'transport', 'connection');
    }
    try {
      _require(
        active() &&
            response['version'] is int &&
            response['version'] == a.now.version &&
            response['request_id'] == id,
        'protocol',
      );
      _require(
        response['goal'] == null && response['limit'] == null,
        'protocol',
      );
      _mergeChanges(a, question, state, response['changes']);
      if (state['pending'] != null) {
        return result(
          _localFacts(a, state),
          '本地分析 · 待确认',
          'local',
          'ambiguous',
        );
      }
      final parts =
          response['parts'] ??
          [
            {'text': response['comment']},
          ];
      _require(
        parts is List && parts.isNotEmpty && parts.length <= 10,
        'structure',
      );
      final accepted = <int>{};
      final notes = <String>[];
      final refs = <String, Evidence>{};
      final codes = <String>{};
      bool swapped = false, price = false;
      for (final (i, part) in (parts as List).indexed) {
        try {
          _require(part is Map, 'structure');
          final deps = part['depends'] ?? [];
          _require(
            deps is List && deps.every((d) => d is int && accepted.contains(d)),
            'dependency',
          );
          final check = _EvidenceCheck(a, groups, state)
            ..swapped = swapped
            ..priceExample = price;
          final text = check.render(part);
          refs.addAll(check.refs);
          notes.add(text);
          swapped = check.swapped;
          price = check.priceExample;
          accepted.add(i);
        } on _Rejected catch (e) {
          codes.add(e.code);
        } catch (_) {
          codes.add('structure');
        }
      }
      if (accepted.isEmpty) throw _Rejected(codes.join(','));
      final focus = topics.contains(response['focus'])
          ? response['focus'] as String
          : 'all';
      state.remove('asked');
      if (codes.isEmpty && (groups[response['askAbout']]?.count ?? 0) > 0) {
        state['asked'] = response['askAbout'];
      }
      final message = notes.join('\n');
      final incomplete =
          compound &&
          (!RegExp('省|削减|调整|空间|减少|余下|剩|除保留项').hasMatch(message) ||
              !message.contains('除保留项') &&
                  !(state['facts'] as Map? ?? {}).values.any(
                    (f) =>
                        q.contains(f['label']) && message.contains(f['label']),
                  ));
      if (incomplete) {
        final supplement = _localFacts(a, state);
        notes.add(supplement.text);
        refs['all'] = a.current.evidence(a.basis);
        codes.add('incomplete');
      }
      final answer = Answer(
        notes.join('\n'),
        refs.values.toList(),
        intent: 'reviewSpend',
        topic: focus,
      );
      return result(
        answer,
        codes.isEmpty ? '大肥鱼 · AI 辅助' : '大肥鱼 · AI 部分采用 · 本地核对',
        codes.isEmpty ? 'accepted' : 'partial',
        codes.isEmpty ? 'ok' : codes.join(','),
      );
    } on _Rejected catch (e) {
      return result(offline(), '本地分析 · 回复未通过校验', 'client', e.code);
    } catch (_) {
      return result(offline(), '本地分析 · 回复未通过校验', 'client', 'structure');
    }
  }
}

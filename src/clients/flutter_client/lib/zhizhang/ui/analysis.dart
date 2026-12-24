part of 'zhizhang_page.dart';

extension _Insights on _PageState {
  Future<SendChoice> _previewAnalysis(
    Analysis a,
    String who,
    String body,
  ) async {
    final data = jsonDecode(body) as Map<String, dynamic>;
    final rows = data['rows'] as List?;
    final terms = data['terms'] as List?;
    final consulting = data['type'] == 'consult';
    final limits = data['constraints'] as Map?;
    final topic = data['topic'] == 'all' ? a.basis : data['topic'];
    final purpose = switch (data['type']) {
      'deep' => '生成深度报告',
      'consult' => '分析合成账本，回答这次提问',
      'query_intent' => '理解你的问题',
      _ => '回答你对$topic的追问',
    };
    String label(String code) => switch (code) {
      _ when consulting => consultationLabel(code),
      'previous' => '上月$topic',
      'current' => '本月$topic',
      _ => Category.values.byName(code).label,
    };
    var remember = false;
    return await showDialog<SendChoice>(
          context: context,
          builder: (ctx) => StatefulBuilder(
            builder: (ctx, change) => AlertDialog(
              scrollable: true,
              title: Text(
                consulting
                    ? '确认本次问题与汇总'
                    : rows != null
                    ? '单次脱敏明细'
                    : terms != null
                    ? '确认发送关键词'
                    : '确认发送汇总',
              ),
              content: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('用于$purpose。取消后仍可查看本地统计。'),
                  const SizedBox(height: 12),
                  Text('发给谁', style: Theme.of(ctx).textTheme.titleSmall),
                  Text(who),
                  const SizedBox(height: 12),
                  Text('本次发送', style: Theme.of(ctx).textTheme.titleSmall),
                  if (consulting) ...[
                    Text('问题“${data['question']}”'),
                    if (data['format'] == 'dialogue' &&
                        data['voice'] == 'friendly')
                      const Text(
                        '本机根据大肥鱼的人格和心智选择表达提示（如温和、直接或简洁）给模型，不发送人设原文或心智数值。',
                      ),
                    const Text('请先检查问题中没有真实姓名、商家或其他私人信息。取消后可改写。'),
                    if (data['topic'] != 'all') Text('上轮话题 · ${data['topic']}'),
                    if (limits?['keepQuality'] == true)
                      const Text('保留生活质量与便利性'),
                    if (limits?['rejected'] != null)
                      Text(
                        '这次避开 · ${(limits!['rejected'] as List).map((k) => adviceLabels[k]).join("、")}',
                      ),
                    if (limits?['goal'] != null)
                      Text('原目标 · 少花 ${yuan(limits!['goal'])}'),
                    if (limits?['limit'] != null)
                      Text('原换餐上限 · ${limits!['limit']} 次'),
                    if (limits?['keep']?.isNotEmpty == true)
                      Text('保留 · ${limits!['keep'].join("、")}'),
                    for (final entry
                        in (limits?['protected'] as Map? ?? {}).entries)
                      Text(
                        '${consultationLabel(entry.key)} · ${entry.value == "all" ? "本月记录全部保留" : "部分金额或记录保留"}',
                      ),
                    for (final entry
                        in (limits?['exceptions'] as Map? ?? {}).entries)
                      Text('${adviceLabels[entry.key]}仅在${entry.value}可考虑'),
                    if (limits?['asked'] != null)
                      Text('待说明用途 · ${consultationLabel(limits!["asked"])}'),
                    if (limits?['method'] != null)
                      Text('原可调范围 · ${_methodLabel(limits!['method'])}'),
                    if (limits?['option'] != null)
                      Text('上轮试算 · ${_methodLabel(limits!['option'])}'),
                    if (limits?['pendingShop'] == true) const Text('待确认是否考虑购物'),
                    if (limits?['pendingPrice'] == true)
                      const Text('待确认是否降低剩余外卖均价'),
                    if (limits?['priceChoice'] != null)
                      Text(
                        limits!['priceChoice'] ? '愿意降低剩余外卖均价' : '不接受降低剩余外卖均价',
                      ),
                    const Text('以下为本机已知条件和汇总。外卖、食堂、奶茶和聚餐已计入餐饮。'),
                  ],
                  Text(
                    '${_month(a.now.month)} · ${_platform(a.platform)} · ${a.basis} · ${Voice.values.byName(data["voice"]).label}',
                  ),
                  if (terms != null) Text('关键词“${terms.join("、")}”。不发送消费金额。'),
                  for (final metric in data['metrics'] as List)
                    Text(
                      '${label(metric["code"])} · ${metric["count"]} 笔 · ${yuan(metric["amount"])}',
                    ),
                  if (rows != null) ...[
                    const SizedBox(height: 8),
                    Text('另发 ${rows.length} 笔的类别、时段和金额区间。只允许这一次。'),
                    for (final row in rows)
                      Text(
                        '${label(row["category"])} · ${row["period"] * 6}–${row["period"] * 6 + 6} 时 · ${row["band"] * 10} 至不足 ${row["band"] * 10 + 10} 元',
                      ),
                  ],
                  const SizedBox(height: 12),
                  Text(
                    consulting
                        ? '仅本次使用以上信息，不附历史聊天或交易明细。'
                        : '不发送问题原文、商家、备注或订单号。',
                  ),
                  if (consulting)
                    CheckboxListTile(
                      contentPadding: EdgeInsets.zero,
                      title: const Text('默认允许，下次不再询问'),
                      subtitle: const Text(
                        '仅限本机合成账本同一范围、同一接收方的主动咨询。重启和开启新对话后仍有效。可在分析与隐私中撤销。明细仍须逐次确认，不写入共享记忆。',
                      ),
                      value: remember,
                      onChanged: (v) => change(() => remember = v == true),
                    ),
                  ExpansionTile(
                    tilePadding: EdgeInsets.zero,
                    title: const Text('查看完整发送内容'),
                    children: [
                      Text(const JsonEncoder.withIndent('  ').convert(data)),
                    ],
                  ),
                ],
              ),
              actions: [
                TextButton(
                  onPressed: () => Navigator.pop(ctx, SendChoice.cancel),
                  child: const Text('取消'),
                ),
                FilledButton(
                  onPressed: () => Navigator.pop(
                    ctx,
                    remember ? SendChoice.remember : SendChoice.once,
                  ),
                  child: Text(
                    remember || rows == null && !consulting ? '确认发送' : '仅允许本次',
                  ),
                ),
              ],
            ),
          ),
        ) ??
        SendChoice.cancel;
  }

  String _methodLabel(String code) => switch (code) {
    'shop' => '购物',
    'meal' => '外卖换食堂',
    'both' => '换餐和购物',
    _ => '待定',
  };

  Future<void> _request(
    PurposeOfRequest type, {
    String question = '',
    bool details = false,
    bool manual = false,
  }) async {
    if (dialog.waiting || !book.archiveReady) return;
    final a = analysis;
    try {
      final task = dialog.run(
        a,
        type: type,
        question: question,
        details: details,
        manual: manual,
        choose: (who, body) async {
          final choice = await _previewAnalysis(a, who, body);
          return mounted && input.text.trim() == question
              ? choice
              : SendChoice.cancel;
        },
        preview: (who, body) async =>
            await _previewAnalysis(a, who, body) == SendChoice.once &&
            (!manual || input.text.trim() == question),
      );
      _update(() {
        notice = null;
      });
      await task;
      if (mounted &&
          (!manual ||
              dialog.records(a).lastOrNull?['source'] != '本地分析 · 未发送') &&
          a.now.version == book.version &&
          input.text.trim() == question) {
        input.clear();
      }
    } catch (_) {
      if (mounted) notice = '分析记录未能保存，请检查本地存储。';
    }
    if (mounted) _update(() {});
  }

  Future<void> _askQuestion({bool details = false}) async {
    final text = input.text.trim();
    if (text.isEmpty) return;
    final turn = parseTurn(text);
    if (details) {
      dialog.resume(analysis);
      final answer = dialog.local(analysis, turn.question);
      if (!dialog.allowed ||
          !analysis.now.ready ||
          answer.group == null ||
          answer.group!.count == 0 ||
          answer.intent != 'amount' ||
          answer.topic == 'all' ||
          !topics.contains(answer.topic)) {
        _update(() {
          notice = '仅可对已核对完整的指定标准类别请求单次明细分析，请先使用本地统计。';
        });
        return;
      }
    }
    await _request(
      PurposeOfRequest.followUp,
      question: text,
      details: details,
      manual: true,
    );
    if (mounted &&
        turn.voice != null &&
        notice == null &&
        dialog.voiceFor(analysis) == turn.voice) {
      _update(() => notice = '表达方式 · ${turn.voice!.label}');
    }
  }

  Future<void> _savePreferences(Consent c, {bool? remember}) async {
    try {
      await dialog.configure(
        c,
        scope: widget.demo && month != null ? analysis : null,
        remember: remember,
      );
      snapshot = null;
      if (mounted) {
        _update(() {
          notice = null;
        });
      }
    } catch (_) {
      if (mounted) {
        _update(() {
          notice = '权限变更未保存，本次会话已停止发送。';
        });
      }
    }
  }

  Future<void> _preferences() async {
    if (!book.archiveReady) {
      _update(() {
        notice = '请重新打开账本以恢复分析存储。';
      });
      return;
    }
    final who = dialog.consent.recipient;
    final c = Consent.load(dialog.consent.toMap(book.version), who);
    var remember = widget.demo && month != null && dialog.remembered(analysis);
    final result = await _route<String>(
      StatefulBuilder(
        builder: (context, change) => Scaffold(
          appBar: AppBar(title: const Text('分析与隐私')),
          body: ListView(
            padding: const EdgeInsets.all(18),
            children: [
              const Text(
                '本地账本与专属对话',
                style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
              ),
              const Text(
                '报告、问题与回复加密保存在本机。普通聊天和 QQ 无查账入口。关闭授权会停止后续发送，不能收回已送达的数据。',
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('AI 汇总分析'),
                subtitle: Text(
                  who.isEmpty
                      ? '尚未配置经过身份、传输和隔离验证的服务，仅本地分析。'
                      : '接收方 · $who\n允许新导入后自动短评，发送月份、平台、口径、版本、表达模式、合计和主要分类金额及笔数。深度分析与追问发送前可预览。',
                ),
                value: c.enabled,
                onChanged: who.isEmpty
                    ? null
                    : (v) => change(() {
                        c.enabled = v;
                        if (!v) remember = false;
                      }),
              ),
              Text(
                widget.demo
                    ? '明细须逐次授权。自由咨询只发当前问题、必要条件和分类汇总，不附原账单或历史对话。请勿输入私人信息。'
                    : '明细须逐次预览授权。不会发送原文件、姓名、订单号、商家、备注或原始问题。',
              ),
              const Divider(height: 32),
              if (widget.demo && month != null && c.enabled) ...[
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('AI 对话授权方式'),
                  subtitle: Text(remember ? '默认允许，不再询问' : '每次发送前询问'),
                  value: remember,
                  onChanged: (v) async {
                    if (v &&
                        !await _ask(
                          context,
                          '允许同范围的后续咨询',
                          '接收方 · $who\n仅限本机合成账本 ${_month(analysis.now.month)} · ${_platform(analysis.platform)} · ${analysis.basis}。主动提问时发送当前问题、话题、表达方式、有效条件和分类金额、笔数。重启和新对话后仍有效。明细另行确认，长期记忆关闭。保存设置后生效。',
                          action: '确认允许',
                        )) {
                      return;
                    }
                    if (context.mounted) change(() => remember = v);
                  },
                ),
                const Divider(height: 32),
              ],
              const Text('大肥鱼的默认表达方式'),
              Wrap(
                spacing: 6,
                children: [
                  for (final v in Voice.values)
                    ChoiceChip(
                      label: Text(v.label),
                      selected: c.voice == v,
                      onSelected: (_) => change(() => c.voice = v),
                    ),
                ],
              ),
              const SizedBox(height: 18),
              const Text('小额高频筛选'),
              Wrap(
                spacing: 20,
                children: [
                  DropdownButton<int>(
                    value: c.limit,
                    items: [
                      for (final n in [1000, 1500, 2000, 3000, 5000])
                        DropdownMenuItem(
                          value: n,
                          child: Text('单笔 ≤ ${n ~/ 100} 元'),
                        ),
                    ],
                    onChanged: (v) => change(() => c.limit = v!),
                  ),
                  DropdownButton<int>(
                    value: c.minimum,
                    items: [
                      for (final n in [3, 5, 8, 10])
                        DropdownMenuItem(value: n, child: Text('至少 $n 笔')),
                    ],
                    onChanged: (v) => change(() => c.minimum = v!),
                  ),
                ],
              ),
              const Divider(height: 32),
              const Text(
                '长期记忆 · 写入关闭',
                style: TextStyle(fontWeight: FontWeight.bold),
              ),
              const Text('目前无法验证本人私聊限制及逐条删除回执。以下仅设置候选范围，未来须另行授权并预览具体事实。'),
              for (final k in MemoryKind.values)
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  title: Text(k.label),
                  value: c.memory.selected.contains(k),
                  onChanged: k == MemoryKind.transaction
                      ? null
                      : (v) => change(() {
                          if (v == true) {
                            c.memory.selected.add(k);
                          } else {
                            c.memory.selected.remove(k);
                          }
                        }),
                ),
              Text(
                '预览示例 · ${c.memory.preview(MemoryKind.preference, "保留奶茶预算")}（不会写入）',
              ),
              const SizedBox(height: 14),
              FilledButton(
                onPressed: () => Navigator.pop(context, 'save'),
                child: const Text('保存设置'),
              ),
              if (dialog.consent.enabled)
                TextButton(
                  onPressed: () => Navigator.pop(context, 'revoke'),
                  child: const Text('立即撤销 AI 授权'),
                ),
              TextButton(
                onPressed: () async {
                  if (await _ask(
                        context,
                        '清空分析记录',
                        '删除本机所有分析报告、对话和相关缓存，保留账本与设置。独立备份不受影响。',
                        action: '确认清空',
                      ) &&
                      context.mounted) {
                    Navigator.pop(context, 'clear');
                  }
                },
                child: const Text(
                  '清空分析记录',
                  style: TextStyle(color: Colors.red),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    if (!mounted || result == null) return;
    if (result == 'clear') {
      input.clear();
      await _run(() async {
        await dialog.clear();
        snapshot = null;
        notice = '已清空分析记录';
      });
    } else {
      if (result == 'revoke') c.enabled = false;
      await _savePreferences(c, remember: widget.demo ? remember : null);
    }
  }

  Widget _ref(Evidence e) => ActionChip(
    avatar: const Icon(Icons.receipt_long_outlined, size: 16),
    label: Text(
      '${e.report.month.month}月 · ${e.label} ${e.ids.length} 笔',
      overflow: TextOverflow.ellipsis,
    ),
    onPressed: () {
      if (book.version != e.report.version) return;
      origin = month;
      month = e.report.month;
      _show(
        e.label,
        (r, row) => r.version == e.report.version && e.ids.contains(row.id),
      );
    },
  );
  Widget _finding(Finding f) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 8),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '${f.estimate ? "估算 / 待确认 · " : ""}${f.title}',
          style: const TextStyle(fontWeight: FontWeight.bold, color: _ink),
        ),
        Text(f.text),
        Wrap(
          spacing: 6,
          children: [
            for (final e in f.sources)
              if (e.ids.isNotEmpty) _ref(e),
          ],
        ),
      ],
    ),
  );
  String _sourceLabel(Map<String, dynamic> record) {
    final source = record['source'] as String;
    final diagnostic = record['diagnostic'];
    if (!widget.demo ||
        diagnostic is! Map ||
        !{'client', 'partial'}.contains(diagnostic['stage'])) {
      return source;
    }
    const labels = {
      'amount': '数字无法核实',
      'reference': '依据无法核实',
      'ref_list': '依据列表与本次汇总不符',
      'ref_field': '统计字段无法核实',
      'ref_target': '调整对象不在本次汇总内',
      'ref_format': '正文引用格式有误',
      'known_purpose': '重复询问已说明的用途',
      'dependency': '依赖的内容无效',
      'refusal': '与已拒绝的做法冲突',
      'protected': '涉及保留支出',
      'fact': '缺少事实依据',
      'receipt': '操作未确认',
      'privacy': '隐私限制',
      'structure': '回复格式异常',
      'protocol': '请求与回复不匹配',
      'incomplete': '本机补充了未答部分',
    };
    final codes = diagnostic['reason'];
    if (codes is! String) return source;
    final reasons = codes
        .split(',')
        .map((c) => labels[c])
        .whereType<String>()
        .toSet();
    return reasons.isEmpty ? source : '$source · ${reasons.join("、")}';
  }

  Widget _turn(Analysis a, Map<String, dynamic> record) {
    final stale = record['version'] != book.version;
    final message = record['message'] as String;
    // Older brief reports included the entire summary already visible above.
    final brief =
        !stale &&
        record['type'] == 'brief' &&
        message.startsWith('${a.summary}\n');
    return Card(
      color: Colors.white,
      elevation: 0,
      child: Padding(
        padding: EdgeInsets.all(widget.demo && chat ? 10 : 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (record['question'] != '')
              Row(
                children: [
                  Expanded(
                    child: Text(
                      record['question'],
                      style: const TextStyle(fontWeight: FontWeight.bold),
                    ),
                  ),
                  if (widget.demo && chat && !stale)
                    IconButton(
                      tooltip: '改写这条提问',
                      visualDensity: VisualDensity.compact,
                      onPressed: dialog.waiting
                          ? null
                          : () {
                              final text = record['question'] as String;
                              input.value = TextEditingValue(
                                text: text,
                                selection: TextSelection.collapsed(
                                  offset: text.length,
                                ),
                              );
                            },
                      icon: const Icon(Icons.edit_outlined, size: 18),
                    ),
                ],
              ),
            Text(
              stale ? '历史记录 · 数据已变化，请重新分析' : _sourceLabel(record),
              style: TextStyle(
                color: stale ? Colors.deepOrange : _sea,
                fontSize: 12,
              ),
            ),
            Text(
              brief ? message.substring(a.summary.length + 1) : message,
              style: TextStyle(height: 1.55, color: stale ? Colors.grey : _ink),
            ),
            if (record['sent'] != null)
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: const Text('查看本轮发送内容'),
                children: [
                  Text(record['sent']['recipient']),
                  Text(
                    const JsonEncoder.withIndent('  ')
                        .convert(jsonDecode(record['sent']['body'])),
                  ),
                ],
              ),
            if (!stale)
              Wrap(
                spacing: 6,
                children: [
                  for (final r in record['refs'])
                    _ref(
                      Evidence(
                        a.reportFor(r['month']),
                        r['label'],
                        _entries(a, r),
                      ),
                    ),
                ],
              ),
          ],
        ),
      ),
    );
  }

  Iterable<Entry> _entries(Analysis a, Map ref) {
    final bits = base64Decode(ref['selection']);
    final rows = a.entriesById(a.reportFor(ref['month']));
    return [
      for (final (i, row) in rows.indexed)
        if ((bits[i ~/ 8] & (1 << (i % 8))) != 0) row,
    ];
  }

  Widget _demoPrompt(Analysis a, Iterable<Map<String, dynamic>> turns) {
    const prompts = [
      '11 月日常开销里，外卖花了多少？',
      '那食堂呢？别调侃我，直接说数字。',
      '下月日常开销想少 100 元，奶茶不动。',
      '只把外卖换成食堂，最多换 10 次。',
    ];
    if (!a.daily || a.platform != null || !a.now.ready) {
      return const Text('演示使用核对完整的合并账单，请选择「日常消费」。');
    }
    var step = 0;
    for (final turn in turns.toList().reversed) {
      if (turn['version'] == book.version &&
          turn['question'] != prompts[step]) {
        return const Text('可以继续追问，或点明细查看依据', style: TextStyle(color: _sea));
      }
      if (turn['version'] == book.version &&
          turn['question'] == prompts[step]) {
        step++;
      }
      if (step == prompts.length) {
        return const Text('试算完成 · 点下方明细可回查依据', style: TextStyle(color: _sea));
      }
    }
    return FilledButton.tonalIcon(
      icon: const Icon(Icons.chat_outlined, size: 18),
      onPressed: dialog.waiting
          ? null
          : () => _request(PurposeOfRequest.followUp, question: prompts[step]),
      label: Text('提问 ${step + 1}/4　${prompts[step]}'),
    );
  }

  Widget _analysisBody(Analysis a) {
    final compact = widget.demo && chat && a.daily && a.platform == null;
    final history = dialog.records(a).reversed;
    final turns = history.where(
      (r) => r['type'] == 'follow_up' || r['type'] == 'new_chat',
    );
    final active = turns.takeWhile((r) => r['type'] != 'new_chat');
    final older = turns
        .skip(active.length)
        .where((r) => r['type'] == 'follow_up');
    final brief = history.where((r) => r['type'] == 'brief').firstOrNull;
    final deep = history.where((r) => r['type'] == 'deep').firstOrNull;
    return Column(
      children: [
        Expanded(
          child: ListView(
            key: ValueKey((chat, a.scope, active.firstOrNull?['time'])),
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
            children: [
              if (!compact)
                Wrap(
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    DropdownButton<DateTime>(
                      value: month,
                      items: [
                        for (final m in months)
                          DropdownMenuItem(value: m, child: Text(_month(m))),
                      ],
                      onChanged: (v) => _scope(v, platform),
                    ),
                    DropdownButton<int>(
                      value: platform == null ? 0 : platform!.index + 1,
                      items: [
                        for (final (i, p) in [null, ...Platform.values].indexed)
                          DropdownMenuItem(value: i, child: Text(_platform(p))),
                      ],
                      onChanged: (v) => _scope(
                        month,
                        v == 0 ? null : Platform.values[v! - 1],
                      ),
                    ),
                  ],
                ),
              if (!compact)
                SegmentedButton<bool>(
                  showSelectedIcon: false,
                  segments: const [
                    ButtonSegment(value: false, label: Text('实际总消费')),
                    ButtonSegment(value: true, label: Text('日常消费')),
                  ],
                  selected: {daily},
                  onSelectionChanged: (v) => _update(() {
                    dialog.invalidate();
                    daily = v.first;
                    input.clear();
                  }),
                ),
              if (a.warning.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  child: Text(
                    a.warning,
                    style: const TextStyle(color: Color(0xff95481b)),
                  ),
                ),
              if (!compact)
                Container(
                  margin: const EdgeInsets.symmetric(vertical: 12),
                  padding: const EdgeInsets.all(18),
                  decoration: BoxDecoration(
                    color: _ink,
                    borderRadius: BorderRadius.circular(20),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        dialog.allowed ? '大肥鱼 · 汇总分析已授权' : '本地摘要 · 不联网',
                        style: const TextStyle(color: Color(0xffb2eae0)),
                      ),
                      const SizedBox(height: 8),
                      Text(
                        a.summary,
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 17,
                          height: 1.5,
                        ),
                      ),
                      if (a.current.count > 0)
                        _ref(a.current.evidence(a.basis)),
                    ],
                  ),
                ),
              if (dialog.waiting)
                const Padding(
                  padding: EdgeInsets.all(8),
                  child: Text('正在处理本次分析…', style: TextStyle(color: _sea)),
                ),
              if (!chat) ...[
                if (brief != null) _turn(a, brief),
                if (dialog.allowed &&
                    a.now.ready &&
                    (brief == null || brief['version'] != book.version))
                  OutlinedButton(
                    onPressed: dialog.waiting
                        ? null
                        : () => _request(PurposeOfRequest.brief),
                    child: const Text('生成短评'),
                  ),
                if (a.highlights.isNotEmpty) ...[
                  const Text(
                    '本月值得关注',
                    style: TextStyle(
                      color: _ink,
                      fontSize: 19,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  for (final item in a.highlights) _finding(item),
                ],
                FilledButton.tonalIcon(
                  onPressed: dialog.waiting || !book.archiveReady
                      ? null
                      : () => _request(PurposeOfRequest.deep),
                  icon: const Icon(Icons.auto_awesome_outlined),
                  label: const Text('生成深度报告'),
                ),
                if (deep != null) _turn(a, deep),
                const SizedBox(height: 16),
                const Text(
                  '全部分析维度',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
                ),
                for (final kind in Dimension.values)
                  ExpansionTile(
                    key: PageStorageKey(kind),
                    tilePadding: EdgeInsets.zero,
                    title: Text(kind.label),
                    expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (a.forKind(kind).isEmpty) Text(a.gap(kind)),
                      for (final item in a.forKind(kind)) _finding(item),
                    ],
                  ),
              ] else ...[
                Wrap(
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Text(
                      compact
                          ? '${_month(a.now.month)} · 合并 · ${a.basis} ${yuan(a.current.amount)} · ${dialog.voiceFor(a).label}'
                          : '专属对话 · ${dialog.voiceFor(a).label} · 仅保存在本机',
                    ),
                    TextButton.icon(
                      icon: const Icon(Icons.add_comment_outlined, size: 18),
                      label: const Text('开启新对话'),
                      onPressed: dialog.waiting || busy || active.isEmpty
                          ? null
                          : () => _run(() async {
                              await dialog.startNew(a);
                              if (!mounted) return;
                              input.clear();
                              visibleTurns = 12;
                              notice = '已开启新对话，之前的对话仍可回看。';
                            }),
                    ),
                  ],
                ),
                if (widget.demo) ...[
                  if (widget.analysisClient != null && !dialog.allowed)
                    TextButton.icon(
                      onPressed: _preferences,
                      icon: const Icon(Icons.shield_outlined),
                      label: const Text('启用大肥鱼汇总分析'),
                    ),
                  _demoPrompt(a, active),
                ] else
                  Wrap(
                    spacing: 6,
                    children: [
                      for (final q in [
                        '钱花在哪里？',
                        '最近是不是花钱有点猛？',
                        '外卖比上月少花多少？',
                        '有哪些固定支出？',
                        '查看收支平衡',
                      ])
                        ActionChip(
                          label: Text(q),
                          onPressed: () {
                            input.text = q;
                          },
                        ),
                    ],
                  ),
                for (final r in active.take(visibleTurns)) _turn(a, r),
                if (active.length > visibleTurns)
                  TextButton(
                    onPressed: () => _update(() {
                      visibleTurns += 12;
                    }),
                    child: const Text('查看更早对话'),
                  ),
                if (older.isNotEmpty)
                  ExpansionTile(
                    key: PageStorageKey('previous-${a.scope}-${older.length}'),
                    title: const Text('以前的对话'),
                    subtitle: const Text('仅供回看，不用于当前追问'),
                    children: [
                      for (final r in older.take(visibleTurns)) _turn(a, r),
                      if (older.length > visibleTurns)
                        TextButton(
                          onPressed: () => _update(() => visibleTurns += 12),
                          child: const Text('查看更多历史'),
                        ),
                    ],
                  ),
              ],
            ],
          ),
        ),
        if (!chat)
          Padding(
            padding: const EdgeInsets.all(12),
            child: SizedBox(
              width: double.infinity,
              child: FilledButton.icon(
                onPressed: book.archiveReady
                    ? () => _update(() {
                        chat = true;
                      })
                    : null,
                icon: const Icon(Icons.chat_bubble_outline),
                label: const Text('问问大肥鱼'),
              ),
            ),
          )
        else
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 4, 6, 10),
            child: Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: input,
                    enableIMEPersonalizedLearning: false,
                    enableSuggestions: false,
                    autocorrect: false,
                    maxLength: 300,
                    decoration: const InputDecoration(
                      hintText: '询问本月消费…',
                      counterText: '',
                      border: OutlineInputBorder(),
                    ),
                    onSubmitted: (_) => _askQuestion(),
                  ),
                ),
                if (dialog.allowed)
                  IconButton(
                    tooltip: '单次脱敏明细',
                    onPressed: dialog.waiting
                        ? null
                        : () => _askQuestion(details: true),
                    icon: const Icon(Icons.policy_outlined),
                  ),
                IconButton(
                  tooltip: '发送问题',
                  onPressed: dialog.waiting ? null : () => _askQuestion(),
                  icon: const Icon(Icons.send_rounded, color: _sea),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

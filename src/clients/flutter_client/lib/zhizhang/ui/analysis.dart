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
    final topic = data['topic'] == 'all' ? a.basis : data['topic'];
    final purpose = switch (data['type']) {
      'brief' => '生成本月消费短评',
      'deep' => '生成深度报告',
      'consult' => '分析所选账单，回答这次提问',
      'query_intent' => '理解你的问题',
      _ => '回答你对$topic的追问',
    };
    String label(String code) => switch (code) {
      _ when consulting => consultationLabel(code),
      'previous' => '上月$topic',
      'current' => '本月$topic',
      _ => Category.values.byName(code).label,
    };
    var remember = consulting;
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
                  Text('用于$purpose。'),
                  const SizedBox(height: 12),
                  Text('发给谁', style: Theme.of(ctx).textTheme.titleSmall),
                  Text(who),
                  const SizedBox(height: 12),
                  Text('本次发送', style: Theme.of(ctx).textTheme.titleSmall),
                  if (consulting) ...[
                    Text('问题“${data['question']}”'),
                    if ((data['context'] as List?)?.isNotEmpty == true)
                      ExpansionTile(
                        tilePadding: EdgeInsets.zero,
                        title: Text('随本次发送的前文（${data["context"].length} 轮）'),
                        children: [
                          for (final pair in data['context'])
                            ListTile(
                              title: Text(pair['question']),
                              subtitle: Text(pair['reply']),
                            ),
                        ],
                      ),
                    if (data['format'] == 'dialogue' &&
                        data['voice'] == 'friendly')
                      Text(
                        '本机根据${dialog.name}的人格和心智选择表达提示（如温和、直接或简洁）给模型，不发送人设原文或心智数值。',
                      ),
                    if (data['incomplete'] == true) Text(a.warning),
                    if (data['metrics'].any(
                      (m) => [
                        'delivery',
                        'canteen',
                        'tea',
                        'dinner',
                      ].contains(m['code']),
                    ))
                      const Text('餐饮子项已计入餐饮合计。'),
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
                        ? '问题和本次对话中已发送的问答会原样交给模型，连同所选账单的分类汇总一起发送。'
                        : '不发送问题原文、商家、备注或订单号。',
                  ),
                  if (consulting)
                    CheckboxListTile(
                      contentPadding: EdgeInsets.zero,
                      title: const Text('允许后续同范围咨询自动发送'),
                      subtitle: const Text(
                        '仅限本账本、本月、所选平台和消费口径。后续问题、已授权前文及汇总会自动发送给上方接收方。可随时撤销。',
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
        onProgress: () {
          if (mounted) _update(() {});
        },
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
      if (!mounted) return;
      final last = dialog.records(a).lastOrNull;
      final keepInput =
          last?['source'] == '本地分析 · 未发送' ||
          last?['diagnostic']?['stage'] == 'error';
      if ((!manual || !keepInput) &&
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
        scope: month != null ? analysis : null,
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
    var remember = month != null && dialog.remembered(analysis);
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
              if (widget.onConnectAi != null) ...[
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.cloud_sync_outlined),
                  title: Text(_client == null
                      ? '连接电脑 AI 解读（可选）'
                      : '电脑 AI 已连接'),
                  subtitle: Text(
                    _client == null
                        ? '不配对也能完整记账和看本地分析；需要小满深度解读时再连。'
                        : dialog.consent.recipient,
                  ),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () {
                    final connect = widget.onConnectAi!;
                    Navigator.pop(context);
                    connect();
                  },
                ),
                const Divider(height: 24),
              ],
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('AI 汇总分析'),
                subtitle: Text(
                  who.isEmpty
                      ? '尚未配置经过身份、传输和隔离验证的服务，仅本地分析。'
                      : '接收方 · $who\n开启后首次提问仍须确认发送范围。',
                ),
                value: c.enabled,
                onChanged: who.isEmpty
                    ? null
                    : (v) => change(() {
                        c.enabled = v;
                        if (!v) remember = false;
                      }),
              ),
              const Text(
                '主动提问时，向上述接收方发送所选月份的分类金额、笔数、表达偏好、问题原文和本次对话已发送的问答。明细另行确认。',
              ),
              const Divider(height: 32),
              if (c.enabled) ...[
                if (remember)
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('AI 对话授权方式'),
                    subtitle: const Text('默认允许，不再询问'),
                    value: true,
                    onChanged: (v) => change(() => remember = v),
                  )
                else
                  const ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text('AI 对话授权方式'),
                    subtitle: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('每次发送前询问'),
                        Text('在提问时的确认窗口勾选「允许后续同范围咨询自动发送」，确认发送后即可开启。'),
                      ],
                    ),
                  ),
                const Divider(height: 32),
              ],
              Text('${dialog.name}的默认表达方式'),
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
              const Text('专属对话保存在本机。共享长期记忆已关闭。'),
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
                        '删除本机所有分析报告、对话和相关缓存，保留账本、省钱方案与设置。独立备份不受影响。',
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
      await _savePreferences(c, remember: remember);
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
    if (diagnostic is! Map ||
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
    final raw = record['message'] as String;
    final message = record['diagnostic']?['stage'] == 'dialogue'
        ? visibleReply(raw)
        : raw;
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
                  if (chat && !stale)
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
            if (record['diagnostic']?['stage'] == 'dialogue')
              _replyText(
                message.trim().isEmpty ? '这条回复格式异常，未收到有效回答。' : message,
                stale ? Colors.grey : _ink,
              )
            else
              Text(
                brief ? message.substring(a.summary.length + 1) : message,
                style: TextStyle(
                  height: 1.55,
                  color: stale ? Colors.grey : _ink,
                ),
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
    final retryBrief =
        brief != null &&
        brief['version'] == book.version &&
        brief['source']?.toString().startsWith('本地分析') == true;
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
                        dialog.allowed
                            ? '${dialog.name} · AI 已开启'
                            : '本地摘要 · 不联网',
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
              if (a.now.dailyCents > 0 && !dialog.waiting)
                OutlinedButton.icon(
                  icon: const Icon(Icons.savings_outlined),
                  label: const Text('生成省钱方案'),
                  onPressed: () async {
                    final ref = await _route<Evidence>(
                      _SavingsPage(dialog.formalPlans(a)),
                    );
                    if (ref != null &&
                        mounted &&
                        book.version == ref.report.version) {
                      origin = month;
                      _show(
                        ref.label,
                        (r, e) =>
                            r.version == ref.report.version &&
                            ref.ids.contains(e.id),
                      );
                    }
                  },
                ),
              if (dialog.waiting)
                Padding(
                  padding: const EdgeInsets.all(8),
                  child: chat && dialog.partialReply.isNotEmpty
                      ? _replyText(dialog.partialReply, _sea)
                      : const Text('正在处理本次分析…', style: TextStyle(color: _sea)),
                ),
              if (!chat) ...[
                if (brief != null) _turn(a, brief),
                if (dialog.allowed &&
                    a.now.ready &&
                    (brief == null ||
                        brief['version'] != book.version ||
                        retryBrief))
                  OutlinedButton(
                    onPressed: dialog.waiting
                        ? null
                        : () => _request(PurposeOfRequest.brief),
                    child: Text(retryBrief ? '重新生成短评' : '生成短评'),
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
                if (_client != null && !dialog.allowed)
                  TextButton.icon(
                    onPressed: _preferences,
                    icon: const Icon(Icons.shield_outlined),
                    label: Text('启用${dialog.name}汇总分析'),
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
                label: Text('问问${dialog.name}'),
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
                    // Android maps disabled suggestions to visible-password input.
                    enableIMEPersonalizedLearning: false,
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

// Display only. The archive and the next model turn keep the original text.
Widget _replyText(String raw, Color color) {
  final spans = <TextSpan>[];
  final emphasis = RegExp(r'\*\*([^\n]+?)\*\*|__([^\n]+?)__|`([^`\n]+)`');
  final lines = raw.trim().split(RegExp(r'\r?\n'));
  for (final line in lines) {
    final text = line.trimRight().replaceFirst(RegExp(r'^\s*>\s+'), '│ ');
    if (RegExp(r'^\s*(?:-{3,}|\*{3,}|_{3,})\s*$').hasMatch(text)) continue;
    if (text.isEmpty) continue;
    if (spans.isNotEmpty) spans.add(const TextSpan(text: '\n'));
    final heading = RegExp(r'^#{1,6}\s+').firstMatch(text);
    final body = text
        .substring(heading?.end ?? 0)
        .replaceFirst(RegExp(r'^\s*[-*+]\s+'), '• ');
    final style = heading == null
        ? null
        : const TextStyle(fontWeight: FontWeight.bold, fontSize: 17);
    var start = 0;
    for (final match in emphasis.allMatches(body)) {
      spans.add(
        TextSpan(text: body.substring(start, match.start), style: style),
      );
      spans.add(
        TextSpan(
          text: match[1] ?? match[2] ?? match[3],
          style: match[3] != null
              ? const TextStyle(fontFamily: 'monospace')
              : const TextStyle(fontWeight: FontWeight.bold),
        ),
      );
      start = match.end;
    }
    spans.add(TextSpan(text: body.substring(start), style: style));
  }
  return Text.rich(
    TextSpan(children: spans),
    style: TextStyle(height: 1.55, color: color),
  );
}

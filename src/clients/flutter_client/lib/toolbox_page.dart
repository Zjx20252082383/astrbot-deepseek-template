import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart';
import 'zhizhang/ui/plugin_stub.dart'
    if (dart.library.io) 'zhizhang/ui/plugin.dart';

import 'api.dart';
import 'chess_page.dart';
import 'douyin_page.dart';
import 'future_page.dart' show NewCronSheet;
import 'promise_page.dart';
import 'ui.dart';

/// 工具箱：棋盘、抖音、承诺账簿、快递通知、定时任务、取件设置都收在这一页。
///
/// 2026-12-18 鑫鑫定：观测台只管「看」（总览、日志、审计、曲线、参数那一串），
/// 要动手过日子的东西归工具箱。原来挂在 观测台 → 未来管理 里的
/// 定时提醒和短信（快递）任务整块搬到这儿，观测台那边就只剩观测。
/// 2026-12-26 改：棋盘、抖音、承诺账簿都只放入口行，点进去是全屏那一页——
/// 之前棋盘直接嵌了 520 高，点开工具箱满屏是棋局，别的都藏在下面。
class ToolboxPage extends StatefulWidget {
  const ToolboxPage({super.key, required this.base});
  final String base;

  @override
  State<ToolboxPage> createState() => _ToolboxPageState();
}

class _ToolboxPageState extends State<ToolboxPage> {
  bool _loading = true;
  String? _error;

  /// 定时任务（cron）
  List<Map<String, dynamic>> _jobs = [];

  /// 快递：还在等你去取的，和已经结束的（忽略/过期/已取）分开摆，
  /// 不然一个月攒下来十几条全塞在一页里，通知就等于没有通知。
  List<Map<String, dynamic>> _expressLive = [];
  List<Map<String, dynamic>> _expressDone = [];

  // 取件与提醒设置（真正喂给快递提醒的那几个值）
  late Map<String, TextEditingController> _ctxCtl;
  bool _savingCtx = false;

  static const _liveStatus = {
    'pending_confirm',
    'awaiting_confirm',
    'deferred',
    'scheduled',
    'pending',
  };

  static const _statusLabel = {
    'pending_confirm': '等你确认',
    'awaiting_confirm': '待取',
    'deferred': '已推迟',
    'scheduled': '已排提醒',
    'pending': '待处理',
    'ignored': '已忽略',
    'expired': '已过期',
    'done': '已取',
  };

  @override
  void initState() {
    super.initState();
    _ctxCtl = {
      'class_end': TextEditingController(),
      'station_close': TextEditingController(),
      'walk_minutes': TextEditingController(),
      'pickup_location': TextEditingController(),
      'quiet_start': TextEditingController(),
      'quiet_end': TextEditingController(),
      'remind_before_close_minutes': TextEditingController(),
    };
    _loadAll();
  }

  @override
  void dispose() {
    for (final c in _ctxCtl.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _loadAll() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      // 快递通知：短信解析出来的取件任务
      final t = await apiGet(
        widget.base,
        '/api/tasks',
        timeout: const Duration(seconds: 10),
      );
      final tasks = ((t['data'] as Map?)?['tasks'] as List?) ?? const [];
      final express = tasks
          .whereType<Map>()
          .map((m) => m.map((k, v) => MapEntry('$k', v)))
          .where((m) => '${m['kind'] ?? ''}'.startsWith('express'))
          .toList();
      _expressLive = express
          .where((m) => _liveStatus.contains('${m['status'] ?? ''}'))
          .toList();
      _expressDone =
          express
              .where((m) => !_liveStatus.contains('${m['status'] ?? ''}'))
              .toList()
            ..sort(
              (a, b) => _num(b['created_at']).compareTo(_num(a['created_at'])),
            );

      // 定时任务
      final jobs = await apiGet(
        widget.base,
        '/api/cron/jobs',
        timeout: const Duration(seconds: 10),
      );
      _jobs = (((jobs['data'] as List?) ?? const [])
          .whereType<Map>()
          .map((m) => m.map((k, v) => MapEntry('$k', v)))
          .toList());

      // 取件设置
      try {
        final c = await apiGet(widget.base, '/api/task_context');
        final ctx = (c['data'] as Map?)?.map((k, v) => MapEntry('$k', v)) ?? {};
        final qh = (ctx['quiet_hours'] as List?) ?? const [];
        _ctxCtl['class_end']!.text = '${ctx['class_end'] ?? ''}';
        _ctxCtl['station_close']!.text = '${ctx['station_close'] ?? ''}';
        _ctxCtl['walk_minutes']!.text = '${ctx['walk_minutes'] ?? ''}';
        _ctxCtl['pickup_location']!.text = '${ctx['pickup_location'] ?? ''}';
        _ctxCtl['quiet_start']!.text = qh.isNotEmpty ? '${qh[0]}' : '';
        _ctxCtl['quiet_end']!.text = qh.length > 1 ? '${qh[1]}' : '';
        _ctxCtl['remind_before_close_minutes']!.text =
            '${ctx['remind_before_close_minutes'] ?? ''}';
      } catch (_) {}

      if (!mounted) return;
      setState(() => _loading = false);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = '$e';
      });
    }
  }

  static num _num(Object? v) {
    if (v is num) return v;
    return num.tryParse('${v ?? ''}') ?? 0;
  }

  /// 服务端给的是 epoch 秒，偶尔也会给 ISO 字符串，两种都收。
  String _fmt(Object? v) {
    if (v == null) return '';
    DateTime? t;
    if (v is num) {
      t = DateTime.fromMillisecondsSinceEpoch((v * 1000).round());
    } else {
      final s = '$v';
      final n = num.tryParse(s);
      t = n != null
          ? DateTime.fromMillisecondsSinceEpoch((n * 1000).round())
          : DateTime.tryParse(s);
    }
    if (t == null) return '$v';
    final l = t.toLocal();
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${p(l.month)}-${p(l.day)} ${p(l.hour)}:${p(l.minute)}';
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _toggleJob(Map<String, dynamic> job) async {
    final id = '${job['job_id'] ?? job['id'] ?? ''}';
    if (id.isEmpty) return;
    final enable = job['enabled'] == false;
    try {
      final j = await apiPatch(
        widget.base,
        '/api/cron/jobs/${Uri.encodeComponent(id)}',
        {'enabled': enable},
      );
      if (!mounted) return;
      _snack(
        j['status'] == 'ok'
            ? (enable ? '已启用' : '已停用')
            : '操作失败：${j['message'] ?? ''}',
      );
      if (j['status'] == 'ok') _loadAll();
    } catch (e) {
      if (mounted) _snack('操作失败：$e');
    }
  }

  Future<void> _deleteJob(Map<String, dynamic> job) async {
    final id = '${job['job_id'] ?? job['id'] ?? ''}';
    if (id.isEmpty) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('删掉这条任务？'),
        content: Text('「${job['name'] ?? '任务'}」到点就不会再跑了。'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('算了'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('删除'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final j = await apiDelete(
        widget.base,
        '/api/cron/jobs/${Uri.encodeComponent(id)}',
      );
      if (!mounted) return;
      _snack(j['status'] == 'ok' ? '已删除' : '删除失败：${j['message'] ?? ''}');
      if (j['status'] == 'ok') _loadAll();
    } catch (e) {
      if (mounted) _snack('删除失败：$e');
    }
  }

  Future<void> _newJob() async {
    String session = '';
    try {
      final j = await apiGet(widget.base, '/api/cron_defaults');
      session = '${j['session'] ?? ''}';
    } catch (_) {}
    if (!mounted) return;
    final created = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(18)),
      ),
      builder: (_) => NewCronSheet(base: widget.base, session: session),
    );
    if (created == true) {
      _snack('任务已创建，到点她会主动发消息');
      _loadAll();
    }
  }

  Future<void> _saveCtx() async {
    final body = <String, dynamic>{
      'class_end': _ctxCtl['class_end']!.text.trim(),
      'station_close': _ctxCtl['station_close']!.text.trim(),
      'walk_minutes': _ctxCtl['walk_minutes']!.text.trim(),
      'pickup_location': _ctxCtl['pickup_location']!.text.trim(),
      'remind_before_close_minutes': _ctxCtl['remind_before_close_minutes']!
          .text
          .trim(),
      'quiet_hours': [
        _ctxCtl['quiet_start']!.text.trim(),
        _ctxCtl['quiet_end']!.text.trim(),
      ],
    };
    setState(() => _savingCtx = true);
    try {
      final j = await apiPost(
        widget.base,
        '/api/task_context',
        body,
        timeout: const Duration(seconds: 10),
      );
      if (!mounted) return;
      _snack(
        j['status'] == 'ok' ? '设置已保存，下一轮提醒按新值走' : '保存失败：${j['message'] ?? ''}',
      );
    } catch (e) {
      if (mounted) _snack('保存失败：$e');
    } finally {
      if (mounted) setState(() => _savingCtx = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        title: const Text('工具箱'),
        actions: [
          IconButton(
            onPressed: _loading ? null : _loadAll,
            icon: const Icon(Icons.refresh),
            tooltip: '刷新',
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _loadAll,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 28),
          children: [
            _boardCard(),
            const SizedBox(height: 12),
            _douyinCard(),
            const SizedBox(height: 12),
            _promiseCard(),
            if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android)
              _card(
                title: '知帐',
                subtitle: '本地账单与省钱方案',
                child: _entry(
                  icon: Icons.account_balance_wallet_outlined,
                  title: '打开知帐',
                  hint: '分析消费，和小满聊聊怎么省钱',
                  onTap: () => openZhizhang(context, widget.base),
                ),
              ),
            const SizedBox(height: 12),
            _expressCard(theme),
            const SizedBox(height: 12),
            _cronCard(theme),
            const SizedBox(height: 12),
            _ctxCard(theme),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(
                _error!,
                style: TextStyle(
                  color: theme.colorScheme.error,
                  fontSize: 12.5,
                ),
              ),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton(
                  onPressed: _loadAll,
                  child: const Text('重试'),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  // ---------- 棋盘 ----------

  /// 棋盘只给入口：真下棋是一整页（盘面 + 走子面板），塞进滚动页里
  /// 只剩一条五百多高的缝，看也看不全、拖子也别扭，点进去全屏更顺。
  Widget _boardCard() {
    return _card(
      title: '棋盘',
      subtitle: '跟小满下一盘 · 算棋在电脑上，手机只管摆子',
      child: _entry(
        icon: Icons.grid_on,
        title: '进棋盘',
        hint: '点开是全屏的一盘',
        onTap: () => Navigator.of(
          context,
        ).push(MaterialPageRoute(builder: (_) => ChessPage(base: widget.base))),
      ),
    );
  }

  // ---------- 抖音 ----------

  /// 她刷到什么、回过谁、发过什么，都记在电脑这边的台账里。
  /// 量会一直长，所以这页放外面点开看，不摊进工具箱。
  Widget _douyinCard() {
    return _card(
      title: '抖音',
      subtitle: '她刷到的、回过的评论、发出去的作品',
      child: _entry(
        icon: Icons.play_circle_outline,
        title: '看她的抖音',
        hint: '浏览记录 · 评论 · 作品',
        onTap: () => Navigator.of(context).push(
          MaterialPageRoute(builder: (_) => DouyinPage(base: widget.base)),
        ),
      ),
    );
  }

  // ---------- 承诺账簿 ----------

  /// 她答应下来的事都在这里：待办的、结过的、错过的。
  /// 之前只落在本机 self_ledger，人翻不到，就变成"说了也算说了"。
  Widget _promiseCard() {
    return _card(
      title: '承诺账簿',
      subtitle: '她答应你的事，一条条都记着',
      child: _entry(
        icon: Icons.receipt_long_outlined,
        title: '翻账簿',
        hint: '待办 · 已完成 · 错过',
        onTap: () => Navigator.of(context).push(
          MaterialPageRoute(builder: (_) => PromisePage(base: widget.base)),
        ),
      ),
    );
  }

  /// 入口行的统一样子：左边图标、中间标题与一句说明、右边箭头。
  Widget _entry({
    required IconData icon,
    required String title,
    required String hint,
    required VoidCallback onTap,
  }) {
    return ListTile(
      contentPadding: const EdgeInsets.symmetric(horizontal: 14),
      leading: Icon(icon, size: 20, color: kIce),
      title: Text(
        title,
        style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
      ),
      subtitle: Text(hint, style: const TextStyle(fontSize: 11.5, color: kDim)),
      trailing: const Icon(Icons.chevron_right, size: 20),
      onTap: onTap,
    );
  }

  // ---------- 快递通知 ----------

  Widget _expressCard(ThemeData theme) {
    final live = _expressLive;
    final done = _expressDone;
    return _card(
      title: '快递通知',
      subtitle: live.isEmpty ? '没有待取的快递' : '待取 ${live.length} 件',
      child: Padding(
        padding: const EdgeInsets.fromLTRB(4, 4, 4, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (live.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 14,
                ),
                child: Text(
                  '现在没有要取的快递。短信里解析出取件码，会自动出现在这儿。',
                  style: TextStyle(
                    fontSize: 12.5,
                    color: theme.hintColor,
                    height: 1.5,
                  ),
                ),
              )
            else
              ...live.map((t) => _expressTile(t, theme)),
            if (done.isNotEmpty)
              Theme(
                data: theme.copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  tilePadding: const EdgeInsets.symmetric(horizontal: 12),
                  childrenPadding: const EdgeInsets.only(bottom: 6),
                  title: Text(
                    '已结束 ${done.length} 条',
                    style: const TextStyle(fontSize: 13),
                  ),
                  children: done
                      .take(10)
                      .map((t) => _expressTile(t, theme, dim: true))
                      .toList(),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _expressTile(
    Map<String, dynamic> t,
    ThemeData theme, {
    bool dim = false,
  }) {
    final ev = (t['evidence'] as Map?) ?? const {};
    final status = '${t['status'] ?? ''}';
    final label = _statusLabel[status] ?? status;
    final bits = <String>[
      if ('${ev['carrier'] ?? ''}'.isNotEmpty) '${ev['carrier']}',
      if ('${ev['place'] ?? t['location'] ?? ''}'.isNotEmpty)
        '${ev['place'] ?? t['location']}',
      if ('${ev['pickup'] ?? ''}'.isNotEmpty) '取件码 ${ev['pickup']}',
      if (label.isNotEmpty) label,
    ];
    final when = t['window_end'] ?? t['remind_at'] ?? t['created_at'];
    return ListTile(
      dense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 12),
      leading: Icon(
        Icons.local_shipping_outlined,
        size: 20,
        color: dim ? theme.disabledColor : kIce,
      ),
      title: Text(
        '${t['title'] ?? '取快递'}',
        style: TextStyle(
          fontSize: 13.5,
          fontWeight: FontWeight.w600,
          color: dim ? theme.disabledColor : null,
        ),
      ),
      subtitle: Text(
        bits.join(' · '),
        style: TextStyle(
          fontSize: 11.5,
          color: dim ? theme.disabledColor : kDim,
        ),
      ),
      trailing: Text(
        _fmt(when),
        style: TextStyle(
          fontSize: 11,
          fontFamily: 'monospace',
          color: theme.hintColor,
        ),
      ),
    );
  }

  // ---------- 定时任务 ----------

  Widget _cronCard(ThemeData theme) {
    return _card(
      title: '定时任务',
      subtitle: _jobs.isEmpty
          ? '还没有任务'
          : '${_jobs.where((j) => j['enabled'] != false).length} 个在跑',
      trailing: TextButton.icon(
        onPressed: _newJob,
        icon: const Icon(Icons.add, size: 18),
        label: const Text('新建'),
      ),
      child: Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_loading)
              const Padding(
                padding: EdgeInsets.all(18),
                child: Center(child: CircularProgressIndicator()),
              )
            else if (_jobs.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 14,
                ),
                child: Text(
                  '点右上「新建」写一条，到点她会主动发消息。',
                  style: TextStyle(fontSize: 12.5, color: theme.hintColor),
                ),
              )
            else
              ..._jobs.map((j) => _jobTile(j, theme)),
          ],
        ),
      ),
    );
  }

  Widget _jobTile(Map<String, dynamic> job, ThemeData theme) {
    final enabled = job['enabled'] != false;
    final note = '${job['note'] ?? job['description'] ?? ''}'.trim();
    final next = _fmt(job['next_run_time'] ?? job['run_at']);
    final cron = '${job['cron_expression'] ?? ''}'.trim();
    final sub = <String>[
      if (next.isNotEmpty) '下次 $next',
      if (cron.isNotEmpty) cron,
    ].join(' · ');
    return ListTile(
      dense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 12),
      leading: Icon(
        enabled ? Icons.schedule : Icons.pause_circle_outline,
        size: 20,
        color: enabled ? kCyan : theme.disabledColor,
      ),
      title: Text(
        '${job['name'] ?? '任务'}',
        style: TextStyle(
          fontSize: 13.5,
          fontWeight: FontWeight.w600,
          color: enabled ? null : theme.disabledColor,
        ),
      ),
      subtitle: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (sub.isNotEmpty)
            Text(
              sub,
              style: const TextStyle(
                fontSize: 11.5,
                fontFamily: 'monospace',
                color: kDim,
              ),
            ),
          if (note.isNotEmpty)
            Text(
              note,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                height: 1.4,
                color: theme.hintColor,
              ),
            ),
        ],
      ),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          IconButton(
            onPressed: () => _toggleJob(job),
            icon: Icon(
              enabled ? Icons.pause_circle_outline : Icons.play_circle_outline,
              size: 20,
            ),
            tooltip: enabled ? '停用' : '启用',
          ),
          IconButton(
            onPressed: () => _deleteJob(job),
            icon: const Icon(Icons.delete_outline, size: 20),
            tooltip: '删除',
          ),
        ],
      ),
    );
  }

  // ---------- 取件设置 ----------

  Widget _ctxCard(ThemeData theme) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFDCE5F7)),
      ),
      child: Theme(
        data: theme.copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          tilePadding: const EdgeInsets.symmetric(horizontal: 14),
          title: const Text(
            '取件与提醒设置',
            style: TextStyle(fontWeight: FontWeight.w600),
          ),
          subtitle: const Text(
            '她判断「来不来得及取」用这几个值',
            style: TextStyle(fontSize: 11.5, color: kDim),
          ),
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 0, 14, 14),
              child: Column(
                children: [
                  _field('class_end', '下课时间', '例如 15:05'),
                  _field('station_close', '驿站关门', '例如 21:00'),
                  _field('walk_minutes', '步行分钟', '例如 12'),
                  _field('pickup_location', '默认取件点', '例如 菜鸟驿站(大学城店)'),
                  Row(
                    children: [
                      Expanded(
                        child: _field('quiet_start', '安静开始', '例如 23:00'),
                      ),
                      const SizedBox(width: 10),
                      Expanded(child: _field('quiet_end', '安静结束', '例如 07:00')),
                    ],
                  ),
                  _field('remind_before_close_minutes', '提前提醒(分)', '例如 60'),
                  const SizedBox(height: 6),
                  Align(
                    alignment: Alignment.centerRight,
                    child: FilledButton(
                      onPressed: _savingCtx ? null : _saveCtx,
                      child: Text(_savingCtx ? '保存中…' : '保存'),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _field(String key, String label, String hint) {
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: TextField(
        controller: _ctxCtl[key],
        keyboardType:
            key == 'walk_minutes' || key == 'remind_before_close_minutes'
            ? TextInputType.number
            : TextInputType.text,
        decoration: InputDecoration(
          labelText: label,
          hintText: hint,
          isDense: true,
          border: const OutlineInputBorder(),
        ),
      ),
    );
  }

  // ---------- 通用外壳 ----------

  Widget _card({
    required String title,
    String? subtitle,
    Widget? trailing,
    required Widget child,
  }) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFDCE5F7)),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 12, 8, 10),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        style: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      if (subtitle != null && subtitle.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.only(top: 2),
                          child: Text(
                            subtitle,
                            style: const TextStyle(fontSize: 11.5, color: kDim),
                          ),
                        ),
                    ],
                  ),
                ),
                if (trailing != null) trailing,
              ],
            ),
          ),
          const Divider(height: 1),
          child,
        ],
      ),
    );
  }
}

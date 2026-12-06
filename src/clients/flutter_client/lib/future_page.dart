import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 未来管理（原生）：定时提醒、短信任务、调度配置。
/// 三个都是「写进去就生效」，所以原生端拿来做手机侧的主入口。
class FuturePage extends StatefulWidget {
  const FuturePage({super.key, required this.base});
  final String base;

  @override
  State<FuturePage> createState() => _FuturePageState();
}

class _FuturePageState extends State<FuturePage> {
  bool _loading = true;
  String? _error;

  List<Map<String, dynamic>> _jobs = [];
  List<Map<String, dynamic>> _tasks = [];

  // 调度配置
  Map<String, dynamic> _ctx = {};
  late Map<String, TextEditingController> _ctxCtl;
  bool _savingCtx = false;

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
      final jobs = await apiGet(widget.base, '/api/cron/jobs',
          timeout: const Duration(seconds: 10));
      final raw = (jobs['data'] as List?) ?? const [];
      _jobs = raw
          .whereType<Map>()
          .map((m) => m.map((k, v) => MapEntry('$k', v)))
          .toList();
      try {
        final t = await apiGet(widget.base, '/api/tasks');
        final data = t['data'] as Map?;
        final list = (data?['tasks'] as List?) ?? const [];
        _tasks = list
            .whereType<Map>()
            .map((m) => m.map((k, v) => MapEntry('$k', v)))
            .toList();
      } catch (_) {}
      try {
        final c = await apiGet(widget.base, '/api/task_context');
        _ctx = (c['data'] as Map?)?.map((k, v) => MapEntry('$k', v)) ?? {};
        final qh = (_ctx['quiet_hours'] as List?) ?? const [];
        _ctxCtl['class_end']!.text = '${_ctx['class_end'] ?? ''}';
        _ctxCtl['station_close']!.text = '${_ctx['station_close'] ?? ''}';
        _ctxCtl['walk_minutes']!.text = '${_ctx['walk_minutes'] ?? ''}';
        _ctxCtl['pickup_location']!.text = '${_ctx['pickup_location'] ?? ''}';
        _ctxCtl['quiet_start']!.text = qh.isNotEmpty ? '${qh[0]}' : '';
        _ctxCtl['quiet_end']!.text = qh.length > 1 ? '${qh[1]}' : '';
        _ctxCtl['remind_before_close_minutes']!.text =
            '${_ctx['remind_before_close_minutes'] ?? ''}';
      } catch (_) {}
      if (!mounted) return;
      setState(() => _loading = false);
    } catch (e) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '$e';
        });
      }
    }
  }

  Future<void> _toggleJob(Map<String, dynamic> job) async {
    final id = '${job['job_id'] ?? ''}';
    if (id.isEmpty) return;
    final enable = job['enabled'] == false;
    try {
      final j = await apiPatch(widget.base, '/api/cron/jobs/${Uri.encodeComponent(id)}',
          {'enabled': enable});
      if (!mounted) return;
      if (j['status'] == 'ok') {
        _snack(enable ? '已启用' : '已停用');
        _loadAll();
      } else {
        _snack('操作失败：${j['message'] ?? ''}');
      }
    } catch (e) {
      if (mounted) _snack('操作失败：$e');
    }
  }

  Future<void> _deleteJob(Map<String, dynamic> job) async {
    final id = '${job['job_id'] ?? ''}';
    if (id.isEmpty) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('删掉这条提醒？'),
        content: Text('「${job['name'] ?? '提醒'}」到点就不会再发消息了。'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('算了')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('删除')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final j = await apiDelete(widget.base, '/api/cron/jobs/${Uri.encodeComponent(id)}');
      if (!mounted) return;
      if (j['status'] == 'ok') {
        _snack('已删除');
        _loadAll();
      } else {
        _snack('删除失败：${j['message'] ?? ''}');
      }
    } catch (e) {
      if (mounted) _snack('删除失败：$e');
    }
  }

  Future<void> _saveCtx() async {
    final body = <String, dynamic>{
      'class_end': _ctxCtl['class_end']!.text.trim(),
      'station_close': _ctxCtl['station_close']!.text.trim(),
      'walk_minutes': _ctxCtl['walk_minutes']!.text.trim(),
      'pickup_location': _ctxCtl['pickup_location']!.text.trim(),
      'remind_before_close_minutes': _ctxCtl['remind_before_close_minutes']!.text.trim(),
      'quiet_hours': [
        _ctxCtl['quiet_start']!.text.trim(),
        _ctxCtl['quiet_end']!.text.trim(),
      ],
    };
    setState(() => _savingCtx = true);
    try {
      final j = await apiPost(widget.base, '/api/task_context', body,
          timeout: const Duration(seconds: 10));
      if (!mounted) return;
      _snack(j['status'] == 'ok'
          ? '调度配置已保存（任务引擎下一轮采用新值）'
          : '保存失败：${j['message'] ?? ''}');
    } catch (e) {
      if (mounted) _snack('保存失败：$e');
    } finally {
      if (mounted) setState(() => _savingCtx = false);
    }
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  Future<void> _openCreate() async {
    String? session;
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
      builder: (_) => _NewCronSheet(base: widget.base, session: session ?? ''),
    );
    if (created == true) {
      _snack('提醒已创建，到点她会主动发消息');
      _loadAll();
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        title: const Text('未来管理'),
        backgroundColor: Colors.white,
        foregroundColor: const Color(0xFF2F4070),
        elevation: 0,
        actions: [
          IconButton(
            onPressed: _loading ? null : _loadAll,
            icon: const Icon(Icons.refresh),
            tooltip: '刷新',
          ),
          IconButton(
            onPressed: _openCreate,
            icon: const Icon(Icons.add_alarm),
            tooltip: '新建提醒',
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.fromLTRB(14, 12, 14, 28),
              children: [
                if (_error != null)
                  sectionCard('读取失败', [
                    Text(_error!, style: TextStyle(fontSize: 12.5, color: theme.colorScheme.error)),
                    const SizedBox(height: 8),
                    OutlinedButton(onPressed: _loadAll, child: const Text('重试')),
                  ]),
                sectionCard(
                  '定时提醒  CRON',
                  [
                    Text('到点由她主动发消息，写进去即生效。',
                        style: TextStyle(fontSize: 11.5, color: theme.hintColor)),
                    const SizedBox(height: 8),
                    if (_jobs.isEmpty)
                      infoRow('还没有提醒', '右上角提醒图标可以新建一条', value: '0')
                    else
                      for (final job in _jobs) _jobTile(job),
                    OutlinedButton.icon(
                      onPressed: _openCreate,
                      icon: const Icon(Icons.add, size: 18),
                      label: const Text('新建提醒'),
                    ),
                  ],
                  trailing: '${_jobs.length} 条',
                ),
                sectionCard(
                  '短信任务  TASKS',
                  [
                    if (_tasks.isEmpty)
                      infoRow('暂无短信任务', '短信解析出的取件、缴费会落在这里', value: '0')
                    else
                      for (final t in _tasks)
                        infoRow(
                          '${t['title'] ?? t['id'] ?? ''}',
                          '${t['kind'] ?? ''}',
                          value: '${t['status'] ?? ''}',
                          valueColor: (t['status'] == 'ignored' || t['status'] == 'done')
                              ? kDim
                              : kCyan,
                        ),
                    Text('确认或忽略请在聊天里回复她，这里只做查看。',
                        style: TextStyle(fontSize: 11.5, color: theme.hintColor)),
                  ],
                  trailing: '${_tasks.length} 条',
                ),
                sectionCard('调度配置  CONTEXT', [
                  _ctxField('class_end', '下课时间 HH:MM'),
                  _ctxField('station_close', '驿站关门 HH:MM'),
                  _ctxField('walk_minutes', '步行分钟'),
                  _ctxField('pickup_location', '取件地点'),
                  Row(
                    children: [
                      Expanded(child: _ctxField('quiet_start', '静默开始(时)')),
                      const SizedBox(width: 10),
                      Expanded(child: _ctxField('quiet_end', '静默结束(时)')),
                    ],
                  ),
                  _ctxField('remind_before_close_minutes', '提前提醒(分)'),
                  const SizedBox(height: 4),
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '保存即写 task_context.json，运行中的任务引擎下一轮采用新值。',
                          style: TextStyle(fontSize: 11.5, height: 1.4, color: theme.hintColor),
                        ),
                      ),
                      const SizedBox(width: 8),
                      FilledButton(
                        onPressed: _savingCtx ? null : _saveCtx,
                        child: Text(_savingCtx ? '保存中…' : '保存'),
                      ),
                    ],
                  ),
                ]),
              ],
            ),
    );
  }

  Widget _ctxField(String key, String label) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: TextField(
        controller: _ctxCtl[key],
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
          isDense: true,
        ),
        style: const TextStyle(fontSize: 13.5),
      ),
    );
  }

  Widget _jobTile(Map<String, dynamic> job) {
    final once = job['run_once'] == true;
    final enabled = job['enabled'] != false;
    final when = once
        ? prettyTime(job['run_at'] as String?)
        : (job['next_run_time'] != null
            ? '下次 ${prettyTime(job['next_run_time'] as String?)}'
            : '${job['cron_expression'] ?? ''}');
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(12, 10, 10, 8),
      decoration: BoxDecoration(
        color: const Color(0xFFF6F9FF),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFDDE6F7)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '${job['name'] ?? '提醒'}',
                  style: TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w500,
                    color: enabled ? const Color(0xFF2F4070) : kDim,
                  ),
                ),
              ),
              badge(once ? '一次性' : '周期', color: once ? kWarn : kIce),
              if (!enabled) ...[
                const SizedBox(width: 6),
                badge('已停用', color: kDim),
              ],
            ],
          ),
          const SizedBox(height: 4),
          Text(when, style: const TextStyle(fontSize: 11.5, fontFamily: 'monospace', color: kDim)),
          if (job['note'] != null && '${job['note']}'.isNotEmpty)
            Text('${job['note']}',
                style: const TextStyle(fontSize: 11.5, height: 1.4, color: Color(0xFF4A5F92))),
          const SizedBox(height: 4),
          Row(
            children: [
              TextButton(
                style: TextButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 8), minimumSize: Size.zero),
                onPressed: () => _toggleJob(job),
                child: Text(enabled ? '停用' : '启用', style: const TextStyle(fontSize: 12)),
              ),
              TextButton(
                style: TextButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 8), minimumSize: Size.zero),
                onPressed: () => _deleteJob(job),
                child: const Text('删除',
                    style: TextStyle(fontSize: 12, color: Color(0xFFD95757))),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// 新建提醒：一次性给日期时间，周期给 cron 表达式。
class _NewCronSheet extends StatefulWidget {
  const _NewCronSheet({required this.base, required this.session});
  final String base;
  final String session;

  @override
  State<_NewCronSheet> createState() => _NewCronSheetState();
}

class _NewCronSheetState extends State<_NewCronSheet> {
  final _name = TextEditingController();
  final _note = TextEditingController();
  final _cron = TextEditingController();
  late final TextEditingController _session;
  bool _recur = false;
  DateTime _at = DateTime.now().add(const Duration(hours: 1));
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _session = TextEditingController(text: widget.session);
  }

  @override
  void dispose() {
    _name.dispose();
    _note.dispose();
    _cron.dispose();
    _session.dispose();
    super.dispose();
  }

  String _dtLabel() {
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${_at.year}-${p(_at.month)}-${p(_at.day)} ${p(_at.hour)}:${p(_at.minute)}';
  }

  Future<void> _pick() async {
    final d = await showDatePicker(
      context: context,
      initialDate: _at,
      firstDate: DateTime.now(),
      lastDate: DateTime.now().add(const Duration(days: 3650)),
    );
    if (d == null) return;
    if (!mounted) return;
    final t = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(_at),
    );
    if (t == null) return;
    setState(() => _at = DateTime(d.year, d.month, d.day, t.hour, t.minute));
  }

  Future<void> _submit() async {
    final name = _name.text.trim();
    final note = _note.text.trim();
    final session = _session.text.trim();
    if (name.isEmpty || note.isEmpty || session.isEmpty) {
      ScaffoldMessenger.of(context)
          .showSnackBar(const SnackBar(content: Text('名称、提醒内容、目标会话都要填')));
      return;
    }
    final body = <String, dynamic>{
      'name': name,
      'note': note,
      'session': session,
      'enabled': true,
    };
    if (_recur) {
      final cron = _cron.text.trim();
      if (cron.isEmpty) {
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('周期提醒要填 cron 表达式')));
        return;
      }
      body['run_once'] = false;
      body['cron_expression'] = cron;
    } else {
      body['run_once'] = true;
      body['run_at'] = _at.toUtc().toIso8601String();
    }
    setState(() => _saving = true);
    try {
      final j = await apiPost(widget.base, '/api/cron/jobs', body,
          timeout: const Duration(seconds: 15));
      if (!mounted) return;
      if (j['status'] == 'ok') {
        Navigator.pop(context, true);
      } else {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('创建失败：${j['message'] ?? ''}')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('创建失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottom = MediaQuery.of(context).viewInsets.bottom;
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 16, 16, 16 + bottom),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                const Expanded(
                  child: Text('新建提醒',
                      style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
                ),
                TextButton(
                  onPressed: () => Navigator.pop(context, false),
                  child: const Text('取消'),
                ),
              ],
            ),
            const SizedBox(height: 6),
            SegmentedButton<bool>(
              segments: const [
                ButtonSegment(value: false, label: Text('一次性')),
                ButtonSegment(value: true, label: Text('周期')),
              ],
              selected: {_recur},
              onSelectionChanged: (s) => setState(() => _recur = s.first),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _name,
              decoration: const InputDecoration(
                  labelText: '提醒名称', border: OutlineInputBorder(), isDense: true),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _note,
              minLines: 2,
              maxLines: 4,
              decoration: const InputDecoration(
                  labelText: '到点她说什么', border: OutlineInputBorder(), isDense: true),
            ),
            const SizedBox(height: 10),
            if (_recur)
              TextField(
                controller: _cron,
                decoration: const InputDecoration(
                  labelText: 'cron 表达式（分 时 日 月 周）',
                  hintText: '30 23 * * *',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              )
            else
              OutlinedButton.icon(
                onPressed: _pick,
                icon: const Icon(Icons.schedule, size: 18),
                label: Text(_dtLabel()),
              ),
            const SizedBox(height: 10),
            TextField(
              controller: _session,
              decoration: const InputDecoration(
                labelText: '目标会话',
                helperText: '默认取自后端 /api/cron_defaults，一般不用改',
                border: OutlineInputBorder(),
                isDense: true,
              ),
            ),
            const SizedBox(height: 14),
            FilledButton(
              onPressed: _saving ? null : _submit,
              child: Text(_saving ? '创建中…' : '创建提醒'),
            ),
          ],
        ),
      ),
    );
  }
}

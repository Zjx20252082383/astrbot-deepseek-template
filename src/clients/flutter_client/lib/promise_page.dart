import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 承诺账簿：她在对话里答应下来的事（几点提醒、什么时候做完、每天几点）。
///
/// 只读。写账在插件那一侧（她说到这里就落一条），手机端只管看得见——
/// 之前这些只躺在本机 self_ledger 里，人翻不到，账就容易越记越空。
class PromisePage extends StatefulWidget {
  const PromisePage({super.key, required this.base});
  final String base;

  @override
  State<PromisePage> createState() => _PromisePageState();
}

class _PromisePageState extends State<PromisePage> {
  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _items = [];
  Map<String, dynamic> _summary = const {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final raw = await apiGet(
        widget.base,
        '/api/commitments',
        timeout: const Duration(seconds: 10),
      );
      // 服务端把内容包在 data 层里，网页端与旧版客户端读的层级不同，两层都认。
      final r = (raw['data'] is Map)
          ? (raw['data'] as Map).map((k, v) => MapEntry('$k', v))
          : raw;
      final items = (((r['items'] as List?) ?? const [])
          .whereType<Map>()
          .map((m) => m.map((k, v) => MapEntry('$k', v)))
          .toList());
      final summary =
          (r['summary'] as Map?)?.map((k, v) => MapEntry('$k', v)) ??
          const <String, dynamic>{};
      if (!mounted) return;
      setState(() {
        _items = items;
        _summary = summary;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = '$e';
        _loading = false;
      });
    }
  }

  static num _num(Object? v) {
    if (v is num) return v;
    return num.tryParse('${v ?? ''}') ?? 0;
  }

  /// 服务端已经给过 due_text（她原话里的时间说法），优先用它；
  /// 没有就按 epoch 秒自己摆一个。
  String _when(Map<String, dynamic> m) {
    final text = '${m['due_text'] ?? ''}'.trim();
    if (text.isNotEmpty) return text;
    final ts = _num(m['due_ts']);
    if (ts <= 0) return '';
    final t = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round())
        .toLocal();
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${p(t.month)}-${p(t.day)} ${p(t.hour)}:${p(t.minute)}';
  }

  static const _statusLabel = {
    'open': '待办',
    'done': '已完成',
    'missed': '已错过',
    'cancelled': '已取消',
    'other': '其他',
  };

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final open = _items.where((m) => '${m['status']}' == 'open').toList();
    final closed = _items.where((m) => '${m['status']}' != 'open').toList();
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        title: const Text('承诺账簿'),
        actions: [
          IconButton(
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh),
            tooltip: '刷新',
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : ListView(
                padding: const EdgeInsets.fromLTRB(12, 10, 12, 28),
                children: [
                  if (_error != null) ...[
                    Text(
                      _error!,
                      style: TextStyle(
                        color: theme.colorScheme.error,
                        fontSize: 12.5,
                      ),
                    ),
                    const SizedBox(height: 10),
                  ],
                  _summaryCard(theme),
                  const SizedBox(height: 12),
                  _block(
                    theme,
                    title: '还欠着的',
                    hint: open.isEmpty ? '没有待办' : '${open.length} 条',
                    rows: open,
                  ),
                  const SizedBox(height: 12),
                  _block(
                    theme,
                    title: '结过的',
                    hint: closed.isEmpty ? '还没有结过的账' : '${closed.length} 条',
                    rows: closed,
                  ),
                ],
              ),
      ),
    );
  }

  Widget _summaryCard(ThemeData theme) {
    int n(String k) => (_num(_summary[k])).toInt();
    final chips = <Widget>[
      _chip('全部 ${n('total')}', kIce),
      _chip('待办 ${n('open')}', kCyan),
      _chip('完成 ${n('done')}', const Color(0xFF3E9E6A)),
      _chip('错过 ${n('missed')}', const Color(0xFFD9534F)),
      if (n('cancelled') > 0) _chip('取消 ${n('cancelled')}', kDim),
    ];
    return Container(
      padding: const EdgeInsets.fromLTRB(14, 14, 14, 14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFDCE5F7)),
      ),
      child: Wrap(spacing: 8, runSpacing: 8, children: chips),
    );
  }

  Widget _chip(String text, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Text(text, style: TextStyle(fontSize: 12, color: color)),
    );
  }

  Widget _block(
    ThemeData theme, {
    required String title,
    required String hint,
    required List<Map<String, dynamic>> rows,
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
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 10),
            child: Row(
              children: [
                Text(
                  title,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(width: 8),
                Text(hint, style: const TextStyle(fontSize: 11.5, color: kDim)),
              ],
            ),
          ),
          const Divider(height: 1),
          if (rows.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(horizontal: 14, vertical: 16),
              child: Text('空着', style: TextStyle(fontSize: 12.5, color: kDim)),
            )
          else
            ...rows.map((m) => _row(m, theme)),
        ],
      ),
    );
  }

  Widget _row(Map<String, dynamic> m, ThemeData theme) {
    final status = '${m['status'] ?? 'open'}';
    final overdue = m['overdue'] == true;
    final when = _when(m);
    final owner = '${m['owner_label'] ?? ''}';
    final repeat = '${m['repeat'] ?? ''}';
    final bits = <String>[
      if (when.isNotEmpty) when,
      if (owner.isNotEmpty) owner,
      if (repeat == 'daily') '每天',
      if (repeat == 'weekly') '每周',
      _statusLabel[status] ?? status,
    ];
    return ListTile(
      dense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 2),
      leading: Icon(
        status == 'done'
            ? Icons.check_circle_outline
            : overdue
            ? Icons.error_outline
            : Icons.radio_button_unchecked,
        size: 20,
        color: overdue
            ? const Color(0xFFD9534F)
            : status == 'done'
            ? const Color(0xFF3E9E6A)
            : kIce,
      ),
      title: Text(
        '${m['text'] ?? ''}',
        style: TextStyle(
          fontSize: 13.5,
          height: 1.4,
          color: status == 'open' ? null : theme.disabledColor,
        ),
      ),
      subtitle: Text(
        bits.join(' · '),
        style: TextStyle(
          fontSize: 11.5,
          color: overdue ? const Color(0xFFD9534F) : kDim,
        ),
      ),
    );
  }
}

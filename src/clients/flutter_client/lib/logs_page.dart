import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'ui.dart';

/// 日志（原生）：原来观测台里那个黑底滚动窗口，改成原生列表。
/// 数据来源 /api/logs（serve.py 读 astrbot.log 最后 160 行），1.5 秒一轮，
/// 本地累积去重，最多留 300 行——比整页刷新稳，也不会把屏幕刷飞。
class LogsPage extends StatefulWidget {
  const LogsPage({super.key, required this.base});
  final String base;

  @override
  State<LogsPage> createState() => _LogsPageState();
}

class _LogRow {
  const _LogRow(this.ts, this.level, this.src, this.text);
  final String ts;
  final String level;
  final String src;
  final String text;
  String get key => '$ts|$level|$text';
}

class _LogsPageState extends State<LogsPage> {
  final List<_LogRow> _rows = [];
  final Set<String> _keys = {};
  final Set<String> _levels = {};
  final ScrollController _scroll = ScrollController();
  final TextEditingController _q = TextEditingController();
  Timer? _timer;
  bool _paused = false;
  bool _follow = true;
  bool _busy = false;
  String? _err;
  String _file = 'astrbot.log';
  String _query = '';

  static const _filters = ['DEBUG', 'INFO', 'WARNING', 'ERROR'];

  @override
  void initState() {
    super.initState();
    _pull();
    _timer = Timer.periodic(const Duration(milliseconds: 1500), (_) {
      if (!_paused) _pull();
    });
    _scroll.addListener(() {
      if (!_scroll.hasClients) return;
      final atBottom = _scroll.position.pixels >=
          _scroll.position.maxScrollExtent - 24;
      if (atBottom != _follow) setState(() => _follow = atBottom);
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    _scroll.dispose();
    _q.dispose();
    super.dispose();
  }

  Future<void> _pull() async {
    if (_busy) return;
    _busy = true;
    try {
      final j = await apiGet(widget.base, '/api/logs',
          timeout: const Duration(seconds: 8));
      final rows = j['rows'];
      if (rows is! List) throw ApiException('${j['message'] ?? '返回里没有 rows'}');
      if (!mounted) return;
      var added = 0;
      for (final raw in rows) {
        final m = raw is Map ? raw : const {};
        final r = _LogRow(
          '${m['ts'] ?? ''}',
          '${m['level'] ?? 'INFO'}'.toUpperCase(),
          '${m['src'] ?? ''}',
          '${m['text'] ?? ''}',
        );
        if (r.text.isEmpty && r.ts.isEmpty) continue;
        if (_keys.add(r.key)) {
          _rows.add(r);
          added++;
        }
      }
      if (_rows.length > 300) {
        final drop = _rows.length - 300;
        for (var i = 0; i < drop; i++) {
          _keys.remove(_rows[i].key);
        }
        _rows.removeRange(0, drop);
      }
      setState(() {
        _err = null;
        _file = '${j['file'] ?? _file}';
      });
      if (added > 0 && _follow) {
        WidgetsBinding.instance.addPostFrameCallback((_) => _toBottom());
      }
    } catch (e) {
      if (mounted) setState(() => _err = '$e');
    } finally {
      _busy = false;
    }
  }

  void _toBottom() {
    if (!_scroll.hasClients) return;
    _scroll.jumpTo(_scroll.position.maxScrollExtent);
  }

  bool get _filtering => _levels.isNotEmpty || _query.isNotEmpty;

  bool _visible(_LogRow r) {
    if (_levels.isNotEmpty && !_levels.contains(r.level)) return false;
    if (_query.isNotEmpty) {
      final q = _query.toLowerCase();
      return r.text.toLowerCase().contains(q) ||
          r.src.toLowerCase().contains(q) ||
          r.level.toLowerCase().contains(q);
    }
    return true;
  }

  Color _levelColor(String l) {
    switch (l) {
      case 'ERROR':
        return const Color(0xFFD95757);
      case 'WARNING':
        return kWarn;
      case 'DEBUG':
        return kDim;
      default:
        return kCyan;
    }
  }

  void _toggleLevel(String l) {
    setState(() {
      if (_levels.contains(l)) {
        _levels.remove(l);
      } else {
        _levels.add(l);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final shown = _filtering ? _rows.where(_visible).toList() : _rows;
    final visible = shown.length > 220 ? shown.sublist(shown.length - 220) : shown;
    return Scaffold(
      backgroundColor: const Color(0xFFF4F6FD),
      appBar: AppBar(
        title: const Text('日志'),
        actions: [
          IconButton(
            tooltip: _paused ? '继续刷新' : '暂停刷新',
            onPressed: () => setState(() => _paused = !_paused),
            icon: Icon(_paused ? Icons.play_arrow : Icons.pause),
          ),
          IconButton(
            tooltip: '清屏（只清本地显示）',
            onPressed: () => setState(() {
              _rows.clear();
              _keys.clear();
            }),
            icon: const Icon(Icons.layers_clear_outlined),
          ),
        ],
      ),
      floatingActionButton: _follow && !_filtering
          ? null
          : FloatingActionButton.small(
              onPressed: () {
                setState(() => _follow = true);
                _toBottom();
              },
              tooltip: '跳到最新',
              child: const Icon(Icons.vertical_align_bottom),
            ),
      body: SafeArea(
        child: Column(
          children: [
            Container(
              color: Colors.white,
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 8),
              child: Column(
                children: [
                  Row(
                    children: [
                      badge(_paused ? 'PAUSED' : 'LIVE', color: _paused ? kDim : kCyan),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          '$_file · ${_rows.length} 行${_filtering ? ' / 显示 ${shown.length}' : ''}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 11, color: kDim),
                        ),
                      ),
                      if (_err != null)
                        TextButton(
                          onPressed: _pull,
                          child: const Text('重试', style: TextStyle(fontSize: 12)),
                        ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    height: 32,
                    child: ListView(
                      scrollDirection: Axis.horizontal,
                      children: [
                        _chip('全部', !_filtering, () => setState(() {
                          _levels.clear();
                          _q.clear();
                          _query = '';
                        })),
                        for (final l in _filters)
                          _chip(l, _levels.contains(l), () => _toggleLevel(l)),
                      ],
                    ),
                  ),
                  const SizedBox(height: 8),
                  SizedBox(
                    height: 38,
                    child: TextField(
                      controller: _q,
                      style: const TextStyle(fontSize: 13),
                      decoration: InputDecoration(
                        isDense: true,
                        prefixIcon: const Icon(Icons.search, size: 18),
                        hintText: '过滤：关键词 / 模块名 / 级别',
                        hintStyle: const TextStyle(fontSize: 12.5),
                        suffixIcon: _q.text.isEmpty
                            ? null
                            : IconButton(
                                icon: const Icon(Icons.close, size: 16),
                                onPressed: () {
                                  _q.clear();
                                  setState(() => _query = '');
                                },
                              ),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(10),
                        ),
                      ),
                      onChanged: (v) => setState(() => _query = v.trim()),
                      onSubmitted: (_) => FocusScope.of(context).unfocus(),
                    ),
                  ),
                  if (_err != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text('拉取失败：$_err（保留已有日志）',
                          style: const TextStyle(fontSize: 11.5, color: Color(0xFFD95757))),
                    ),
                ],
              ),
            ),
            Expanded(
              child: Container(
                margin: const EdgeInsets.fromLTRB(12, 10, 12, 12),
                decoration: BoxDecoration(
                  color: const Color(0xFF101A2E),
                  borderRadius: BorderRadius.circular(14),
                ),
                clipBehavior: Clip.antiAlias,
                child: visible.isEmpty
                    ? Center(
                          child: Padding(
                            padding: const EdgeInsets.all(24),
                            child: Text(
                              _rows.isEmpty ? '正在等第一行日志…' : '没有匹配的行',
                              style: const TextStyle(fontSize: 12.5, color: Color(0xFF8FA3C8)),
                            ),
                          ),
                        )
                      : ListView.builder(
                          controller: _scroll,
                          padding: const EdgeInsets.fromLTRB(10, 8, 10, 14),
                          itemCount: visible.length,
                          itemBuilder: (ctx, i) => _row(visible[i]),
                        ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _chip(String label, bool on, VoidCallback tap) {
    return Padding(
      padding: const EdgeInsets.only(right: 6),
      child: InkWell(
        borderRadius: BorderRadius.circular(999),
        onTap: tap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 5),
          decoration: BoxDecoration(
            color: on ? kIce.withValues(alpha: 0.12) : Colors.black.withValues(alpha: 0.03),
            borderRadius: BorderRadius.circular(999),
            border: Border.all(
                color: on ? kIce.withValues(alpha: 0.45) : Colors.black.withValues(alpha: 0.06)),
          ),
          child: Text(
            label,
            style: TextStyle(
                fontSize: 11.5,
                fontWeight: on ? FontWeight.w600 : FontWeight.w400,
                color: on ? kIce : Colors.black54),
          ),
        ),
      ),
    );
  }

  Widget _row(_LogRow r) {
    final c = _levelColor(r.level);
    return InkWell(
      onLongPress: () async {
        await Clipboard.setData(
            ClipboardData(text: '[${r.ts}] [${r.level}] ${r.src} ${r.text}'));
        if (!mounted) return;
        ScaffoldMessenger.of(context)
            .showSnackBar(const SnackBar(content: Text('已复制这一行')));
      },
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 3),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 58,
              child: Text(r.ts,
                  style: const TextStyle(
                      fontFamily: 'monospace',
                      fontSize: 10.5,
                      height: 1.5,
                      color: Color(0xFF6E82A8))),
            ),
            Container(
              margin: const EdgeInsets.only(top: 3, right: 6),
              width: 3,
              height: 13,
              decoration: BoxDecoration(color: c, borderRadius: BorderRadius.circular(2)),
            ),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    r.text,
                    style: TextStyle(
                      fontFamily: 'monospace',
                      fontSize: 11.5,
                      height: 1.5,
                      color: r.level == 'ERROR'
                          ? const Color(0xFFFF9B9B)
                          : const Color(0xFFD5E1F5),
                    ),
                  ),
                  if (r.src.isNotEmpty)
                    Text(r.src,
                        style: const TextStyle(
                            fontFamily: 'monospace',
                            fontSize: 9.5,
                            height: 1.3,
                            color: Color(0xFF5D7196))),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

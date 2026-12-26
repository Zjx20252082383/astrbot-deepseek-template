import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'ui.dart';

/// 审计看板（原生）：把 ops/audit_board.py 的七张图搬进 App。
/// 数据来源 /api/audit（serve.py 复用同一套 build_* 聚合，30 秒服务端缓存），
/// 页面 30 秒一刷，也可以手动下拉。零外链、不联网，账本不出本机。
class AuditPage extends StatefulWidget {
  const AuditPage({super.key, required this.base});
  final String base;

  @override
  State<AuditPage> createState() => _AuditPageState();
}

class _AuditPageState extends State<AuditPage> {
  Map<String, dynamic>? _b;
  String? _err;
  bool _busy = false;
  DateTime? _loaded;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(const Duration(seconds: 30), (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    if (_busy) return;
    _busy = true;
    try {
      final r = await apiGet(
        widget.base,
        '/api/audit',
        timeout: const Duration(seconds: 12),
      );
      if (!mounted) return;
      final board = r['board'];
      setState(() {
        if (r['status'] == 'ok' && board is Map && board.isNotEmpty) {
          _b = Map<String, dynamic>.from(board);
          _err = null;
        } else {
          _err = '${r['message'] ?? '服务端没给数据'}';
        }
        _loaded = DateTime.now();
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _err = '$e');
    } finally {
      _busy = false;
    }
  }

  String get _stamp {
    final d = _loaded;
    if (d == null) return '未加载';
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${p(d.hour)}:${p(d.minute)}:${p(d.second)}';
  }

  @override
  Widget build(BuildContext context) {
    final b = _b;
    return Scaffold(
      backgroundColor: const Color(0xFFF3F5FA),
      appBar: AppBar(
        title: const Text('审计看板',
            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.white,
        elevation: 0.5,
        actions: [
          Center(
            child: Text('更新 $_stamp',
                style: const TextStyle(fontSize: 11, color: kDim)),
          ),
          IconButton(
            onPressed: _busy ? null : _load,
            icon: const Icon(Icons.refresh, size: 20),
            tooltip: '现在刷新',
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        color: kIce,
        child: b == null
            ? _emptyState()
            : ListView(
                padding: const EdgeInsets.fromLTRB(12, 10, 12, 28),
                children: [
                  if (_err != null) _errBanner(_err!),
                  _kpi(b['kpi']),
                  _funnel(b['funnel']),
                  _thoughts(b['thoughts']),
                  _dayGrid(b['grid']),
                  _heat(b['heat']),
                  _snf(b['snf']),
                  _recon(b['recon']),
                  _q(b['q']),
                  _gate(b['gate']),
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(
                      '数据全部来自本机账本：fire_eval / thought_trace / decisions / '
                      'shihai_audit / self_ledger / q_reset_log / feed_gate。'
                      '服务端 30 秒缓存，页面 30 秒自动刷新。',
                      style: const TextStyle(fontSize: 10.5, height: 1.5, color: kDim),
                    ),
                  ),
                ],
              ),
      ),
    );
  }

  Widget _emptyState() {
    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 60, 20, 20),
      children: [
        Icon(Icons.assignment_outlined, size: 44, color: kDim.withValues(alpha: 0.6)),
        const SizedBox(height: 14),
        const Text('正在读账本…',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 14, color: kDim)),
        if (_err != null) ...[
          const SizedBox(height: 12),
          Text(_err!,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 12, color: kWarn, height: 1.5)),
          const SizedBox(height: 10),
          Center(
            child: TextButton(onPressed: _load, child: const Text('重试')),
          ),
        ],
        const SizedBox(height: 20),
        const Text('下拉刷新；若一直空白，先确认电脑端 serve.py 在跑、'
            '地址填的是同一台电脑。',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 11, height: 1.5, color: kDim)),
      ],
    );
  }

  Widget _errBanner(String msg) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: kWarn.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: kWarn.withValues(alpha: 0.3)),
      ),
      child: Text(msg, style: const TextStyle(fontSize: 11.5, color: kWarn, height: 1.4)),
    );
  }

  // ── ① KPI ──────────────────────────────────────────────
  Widget _kpi(dynamic raw) {
    final items = _list(raw);
    if (items.isEmpty) return const SizedBox.shrink();
    return sectionCard('今日概况 · 六项硬指标', [
      LayoutBuilder(builder: (ctx, c) {
        final w = (c.maxWidth - 10) / 2;
        return Wrap(
          spacing: 10,
          runSpacing: 10,
          children: items.map((e) {
            final it = _map(e);
            return SizedBox(
              width: w,
              child: Container(
                padding: const EdgeInsets.fromLTRB(12, 10, 12, 11),
                decoration: BoxDecoration(
                  color: const Color(0xFFF7F9FD),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: Colors.black.withValues(alpha: 0.05)),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('${it['v']}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 19,
                          height: 1.1,
                          fontWeight: FontWeight.w700,
                          color: kIce,
                        )),
                    const SizedBox(height: 5),
                    Text('${it['k']}',
                        style: const TextStyle(fontSize: 12.5, height: 1.2)),
                    const SizedBox(height: 3),
                    Text('${it['s'] ?? ''}',
                        style: const TextStyle(fontSize: 10.5, height: 1.35, color: kDim)),
                  ],
                ),
              ),
            );
          }).toList(),
        );
      }),
    ]);
  }

  // ── ② 开口漏斗 ─────────────────────────────────────────
  Widget _funnel(dynamic raw) {
    final f = _map(raw);
    final layers = _list(f['layers']);
    final kinds = _map(f['kinds']);
    final total = f['total'] ?? 0;
    final first = layers.isEmpty ? 0 : (layers.first['n'] ?? 0);
    final maxN = first is num && first > 0 ? first.toDouble() : 1.0;
    final spoke = f['dec_speak'] ?? 0;
    final hold = f['dec_hold'] ?? 0;
    return sectionCard(
      '开口漏斗 · 起念 $total 次',
      [
        ...layers.map((e) {
          final it = _map(e);
          final n = it['n'] ?? 0;
          final frac = n is num ? (n / maxN).clamp(0.0, 1.0) : 0.0;
          return Padding(
            padding: const EdgeInsets.only(bottom: 9),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text('${it['name']}',
                          style: const TextStyle(fontSize: 12.5)),
                    ),
                    Text('$n',
                        style: const TextStyle(
                            fontSize: 13, fontWeight: FontWeight.w700, color: kIce)),
                  ],
                ),
                const SizedBox(height: 4),
                ClipRRect(
                  borderRadius: BorderRadius.circular(4),
                  child: LinearProgressIndicator(
                    value: frac.toDouble(),
                    minHeight: 7,
                    backgroundColor: const Color(0xFFEDF1F9),
                    valueColor: const AlwaysStoppedAnimation<Color>(kIce),
                  ),
                ),
                if ('${it['note'] ?? ''}'.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 3),
                    child: Text('${it['note']}',
                        style: const TextStyle(fontSize: 10, color: kDim, height: 1.3)),
                  ),
              ],
            ),
          );
        }),
        const Divider(height: 18),
        infoRow('真实外发 / 沉默', 'decisions.jsonl 里 speak 与 hold 的条数',
            value: 'speak $spoke · hold $hold'),
        infoRow('当下冲动', '最近一条开火判定：u 与阈值 θ 的差值',
            value: 'u=${_num(f['u'])} θ=${_num(f['thr'])}',
            valueColor: _gapColor(f['gap'])),
        if (kinds.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text('五态分布：${kinds.entries.map((e) => '${e.key} ${e.value}').join(' · ')}',
                style: const TextStyle(fontSize: 10.5, color: kDim, height: 1.4)),
          ),
      ],
    );
  }

  Color _gapColor(dynamic gap) {
    if (gap is num) {
      if (gap >= 0) return kCyan;
      if (gap > -0.3) return kWarn;
    }
    return kDim;
  }

  // ── ③ 念头流 ───────────────────────────────────────────
  Widget _thoughts(dynamic raw) {
    final rows = _list(raw);
    return sectionCard('念头流 · LLM 每次生成（含被拦）', [
      if (rows.isEmpty)
        const Text('账本里还没有念头。她下次生成时会自动落一行。',
            style: TextStyle(fontSize: 11.5, color: kDim, height: 1.4))
      else
        ...rows.map((e) => _ThoughtTile(data: _map(e))),
    ]);
  }

  // ── ④ 日常格栅 ─────────────────────────────────────────
  Widget _dayGrid(dynamic raw) {
    final g = _map(raw);
    final days = _list(g['days']).map((e) => '$e').toList();
    final courses = _list(g['courses']);
    final events = _list(g['events']);
    if (days.isEmpty) {
      return sectionCard('日常格栅 · 她在什么时候做事', [
        const Text('self_ledger 里还没有可铺的活动记录。',
            style: TextStyle(fontSize: 11.5, color: kDim)),
      ]);
    }
    return sectionCard('日常格栅 · 最近 ${days.length} 天', [
      Row(
        children: [
          const SizedBox(width: 46),
          Expanded(
            child: Row(
              children: [
                for (final h in [0, 6, 12, 18])
                  Expanded(
                    flex: 6,
                    child: Text('$h时',
                        style: const TextStyle(fontSize: 9.5, color: kDim)),
                  ),
              ],
            ),
          ),
        ],
      ),
      const SizedBox(height: 4),
      ...days.map((d) {
        final cs = courses.where((c) => _map(c)['day'] == d).map(_map).toList();
        final evs = events.where((e) => _map(e)['day'] == d).map(_map).toList();
        return Padding(
          padding: const EdgeInsets.only(bottom: 5),
          child: Row(
            children: [
              SizedBox(
                width: 46,
                child: Text(d.length >= 10 ? d.substring(5) : d,
                    style: const TextStyle(fontSize: 10, color: kDim)),
              ),
              Expanded(
                child: SizedBox(
                  height: 20,
                  child: LayoutBuilder(builder: (ctx, c) {
                    final w = c.maxWidth;
                    final cell = w / 24;
                    return Stack(
                      children: [
                        // 底：24 小时格，深夜（23:30-06:00）压暗
                        Row(
                          children: List.generate(24, (i) {
                            final night = i < 6 || i >= 23;
                            return Container(
                              width: cell,
                              height: 20,
                              margin: const EdgeInsets.only(right: 0.6),
                              decoration: BoxDecoration(
                                color: night
                                    ? const Color(0xFFE7EAF2)
                                    : const Color(0xFFF4F7FC),
                                borderRadius: BorderRadius.circular(2),
                              ),
                            );
                          }),
                        ),
                        // 课表窗口
                        ...cs.map((c) {
                          final from = _dbl(c['from']);
                          final to = _dbl(c['to']);
                          final left = (from / 24 * w).clamp(0.0, w);
                          final width =
                              ((to - from) / 24 * w).clamp(1.0, w - left);
                          return Positioned(
                            left: left,
                            width: width,
                            top: 0,
                            height: 20,
                            child: Container(
                              decoration: BoxDecoration(
                                color: kIce.withValues(alpha: 0.16),
                                borderRadius: BorderRadius.circular(2),
                                border: Border.all(
                                    color: kIce.withValues(alpha: 0.36),
                                    width: 0.8),
                              ),
                            ),
                          );
                        }),
                        // 事件点：产出=青、外发=亮蓝
                        ...evs.map((ev) {
                          final at = _dbl(ev['at']);
                          final x = (at / 24 * w).clamp(0.0, w - 6);
                          final out = '${ev['kind'] ?? ''}'.contains('外发');
                          return Positioned(
                            left: x,
                            top: out ? 2 : 9,
                            child: Container(
                              width: out ? 7 : 5,
                              height: out ? 7 : 5,
                              decoration: BoxDecoration(
                                color: out ? const Color(0xFF1E6BFF) : kCyan,
                                borderRadius: BorderRadius.circular(4),
                                boxShadow: out
                                    ? [
                                        BoxShadow(
                                          color: const Color(0xFF1E6BFF)
                                              .withValues(alpha: 0.35),
                                          blurRadius: 3,
                                        ),
                                      ]
                                    : null,
                              ),
                            ),
                          );
                        }),
                      ],
                    );
                  }),
                ),
              ),
            ],
          ),
        );
      }),
      const SizedBox(height: 6),
      Wrap(
        spacing: 14,
        runSpacing: 4,
        children: [
          _legend(kIce.withValues(alpha: 0.25), '课表窗口（课前 45 分 / 课中 / 课后 20 分）'),
          _legend(kCyan, '产出落点'),
          _legend(const Color(0xFF1E6BFF), '真外发'),
          _legend(const Color(0xFFE7EAF2), '深夜静默带'),
        ],
      ),
    ]);
  }

  Widget _legend(Color c, String text) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(color: c, borderRadius: BorderRadius.circular(2)),
        ),
        const SizedBox(width: 4),
        Text(text, style: const TextStyle(fontSize: 10, color: kDim)),
      ],
    );
  }

  // ── ⑤ 题材热力 ─────────────────────────────────────────
  Widget _heat(dynamic raw) {
    final h = _map(raw);
    final rows = _list(h['rows']);
    final themes = _list(h['themes']).map((e) => '$e').toList();
    final count = _map(h['count']);
    final dup = _map(h['dup']);
    final n = h['n'] ?? rows.length;
    final maxC = count.values.fold<num>(1, (a, b) => b is num && b > a ? b : a);
    return sectionCard('题材热力 · 近 $n 次产物', [
      if (themes.isEmpty)
        const Text('还没有产物主题。她画第一张画时会落一行。',
            style: TextStyle(fontSize: 11.5, color: kDim))
      else
        ...themes.map((t) {
          final c = count[t];
          final isDup = dup.containsKey(t);
          final frac = c is num ? (c / maxC).clamp(0.05, 1.0) : 0.05;
          return Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Row(
              children: [
                SizedBox(
                  width: 62,
                  child: Text(t,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                          fontSize: 12,
                          color: isDup ? kWarn : Colors.black87)),
                ),
                Expanded(
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(4),
                    child: LinearProgressIndicator(
                      value: frac.toDouble(),
                      minHeight: 9,
                      backgroundColor: const Color(0xFFEDF1F9),
                      valueColor: AlwaysStoppedAnimation<Color>(
                          isDup ? kWarn : kCyan),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Text('×$c',
                    style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w600,
                        color: isDup ? kWarn : kDim)),
              ],
            ),
          );
        }),
      if (rows.isNotEmpty) ...[
        const Divider(height: 16),
        ...rows.map((e) {
          final it = _map(e);
          final t = '${it['theme'] ?? '其他'}';
          final isDup = dup.containsKey(t);
          return Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text('${it['t'] ?? ''}',
                        style: const TextStyle(fontSize: 10, color: kDim)),
                    const SizedBox(width: 6),
                    Flexible(
                      child: Text('${it['kind'] ?? ''}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 10.5, color: kDim)),
                    ),
                    const SizedBox(width: 6),
                    badge(t, color: isDup ? kWarn : kCyan),
                  ],
                ),
                const SizedBox(height: 2),
                Text('${it['text'] ?? ''}',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 11.5, height: 1.4)),
              ],
            ),
          );
        }),
      ],
      const SizedBox(height: 4),
      const Text('红色 = 同一题材出现两次以上。这一栏专门回答「创意为什么这么低」。',
          style: TextStyle(fontSize: 10, height: 1.4, color: kDim)),
    ]);
  }

  // ── ⑥ SNF 双栏 ─────────────────────────────────────────
  Widget _snf(dynamic raw) {
    final rows = _list(raw);
    return sectionCard('自我叙述双栏 · 她说的 vs 账本写的', [
      if (rows.isEmpty)
        const Text('samples 还是空的：等她下一次主动表达后会落一条。',
            style: TextStyle(fontSize: 11.5, color: kDim))
      else
        ...rows.map((e) {
          final it = _map(e);
          return Container(
            margin: const EdgeInsets.only(bottom: 10),
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFE),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: Colors.black.withValues(alpha: 0.05)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text('${it['t'] ?? ''}',
                        style: const TextStyle(fontSize: 10, color: kDim)),
                    const SizedBox(width: 6),
                    badge('${it['action'] ?? ''}'),
                  ],
                ),
                const SizedBox(height: 6),
                _snfLine('她对外说的', '${it['said'] ?? ''}', kIce),
                const SizedBox(height: 6),
                _snfLine('账本里的由头', '${it['why'] ?? ''}', kCyan),
                if ('${it['anchor'] ?? ''}'.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  _snfLine('素材锚点', '${it['anchor']}', kDim),
                ],
              ],
            ),
          );
        }),
    ]);
  }

  Widget _snfLine(String tag, String text, Color color) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          margin: const EdgeInsets.only(top: 1, right: 8),
          padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
          decoration: BoxDecoration(
            color: color.withValues(alpha: 0.12),
            borderRadius: BorderRadius.circular(4),
          ),
          child: Text(tag, style: TextStyle(fontSize: 9.5, color: color)),
        ),
        Expanded(
          child: Text(text,
              style: const TextStyle(fontSize: 11.5, height: 1.45)),
        ),
      ],
    );
  }

  // ── ⑦ 三本账对账 ───────────────────────────────────────
  Widget _recon(dynamic raw) {
    final rows = _list(raw);
    if (rows.isEmpty) {
      return sectionCard('三本账对账', [
        const Text('没有可对账的日期。', style: TextStyle(fontSize: 11.5, color: kDim)),
      ]);
    }
    return sectionCard('三本账对账 · decisions / audit / 念头 / 开火', [
      Row(
        children: const [
          Expanded(flex: 4, child: Text('日期', style: TextStyle(fontSize: 10, color: kDim))),
          Expanded(flex: 2, child: Text('dec', style: TextStyle(fontSize: 10, color: kDim))),
          Expanded(flex: 2, child: Text('aud', style: TextStyle(fontSize: 10, color: kDim))),
          Expanded(flex: 2, child: Text('念头', style: TextStyle(fontSize: 10, color: kDim))),
          Expanded(flex: 2, child: Text('开火', style: TextStyle(fontSize: 10, color: kDim))),
        ],
      ),
      const SizedBox(height: 4),
      ...rows.map((e) {
        final it = _map(e);
        final dec = it['dec'] ?? 0;
        final aud = it['aud'] ?? 0;
        final th = it['th'] ?? 0;
        final fe = it['fe'] ?? 0;
        final blank = (dec is num && dec == 0) &&
            (aud is num && aud == 0) &&
            (th is num && th == 0) &&
            (fe is num && fe == 0);
        final day = '${it['day'] ?? ''}';
        final short = day.length >= 10 ? day.substring(5) : day;
        return Container(
          padding: const EdgeInsets.symmetric(vertical: 4),
          color: blank ? kWarn.withValues(alpha: 0.10) : null,
          child: Row(
            children: [
              Expanded(
                flex: 4,
                child: Text(short, style: const TextStyle(fontSize: 11)),
              ),
              _cell(dec, 2),
              _cell(aud, 2),
              _cell(th, 2),
              _cell(fe, 2),
            ],
          ),
        );
      }),
      const SizedBox(height: 6),
      const Text('整行标橙 = 那天四本账都空。跨通道漏记就会在这里露出来。',
          style: TextStyle(fontSize: 10, color: kDim)),
    ]);
  }

  Widget _cell(dynamic v, int flex) {
    final empty = v is num && v == 0;
    return Expanded(
      flex: flex,
      child: Text('$v',
          textAlign: TextAlign.right,
          style: TextStyle(
              fontSize: 11,
              color: empty ? kDim : Colors.black87,
              fontWeight: empty ? FontWeight.normal : FontWeight.w600)),
    );
  }

  // ── ⑧ Q 表 ─────────────────────────────────────────────
  Widget _q(dynamic raw) {
    final q = _map(raw);
    final cur = _map(q['cur']);
    final resets = _list(q['resets']);
    if (cur.isEmpty) return const SizedBox.shrink();
    return sectionCard('动作价值表 Q · 谁被历史压住了', [
      ...cur.entries.map((e) {
        final v = e.value is num ? (e.value as num).toDouble() : 0.0;
        final neg = v < 0;
        return Padding(
          padding: const EdgeInsets.only(bottom: 7),
          child: Row(
            children: [
              Expanded(
                child: Text(e.key, style: const TextStyle(fontSize: 12)),
              ),
              SizedBox(
                width: 74,
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(3),
                  child: LinearProgressIndicator(
                    value: v.abs().clamp(0.0, 0.2) / 0.2,
                    minHeight: 6,
                    backgroundColor: const Color(0xFFEDF1F9),
                    valueColor: AlwaysStoppedAnimation<Color>(
                        neg ? kWarn : kCyan),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              SizedBox(
                width: 42,
                child: Text(v.toStringAsFixed(3),
                    textAlign: TextAlign.right,
                    style: TextStyle(
                        fontSize: 11.5,
                        fontFamily: 'monospace',
                        color: neg ? kWarn : Colors.black87)),
              ),
            ],
          ),
        );
      }),
      if (resets.isNotEmpty) ...[
        const Divider(height: 16),
        ...resets.map((e) {
          final it = _map(e);
          return Text(
            '${it['t']}  ${it['key']}  ${it['before']} → ${it['after']}'
            '${(it['clamped'] == true) ? '（请求 ${it['requested']}，受钳制域限制）' : ''}',
            style: const TextStyle(fontSize: 10.5, height: 1.6, color: kDim),
          );
        }),
      ],
      const SizedBox(height: 4),
      const Text('Q 值是乘在表达意愿上的系数，负意味着这个动作被历史失败压住了。',
          style: TextStyle(fontSize: 10, height: 1.4, color: kDim)),
    ]);
  }

  // ── ⑨ 隐私闸 ───────────────────────────────────────────
  Widget _gate(dynamic raw) {
    final rows = _list(raw);
    return sectionCard('说说隐私闸', [
      if (rows.isEmpty)
        const Text('还没有判定记录。她下一次发说说时，闸口会把命中的词写在这里。',
            style: TextStyle(fontSize: 11.5, color: kDim, height: 1.4))
      else
        ...rows.map((e) {
          final it = _map(e);
          // 账本字段叫 ok，pass 是同一件事的别名；两个都认，免得一边改了另一边全标成拦下。
          final pass = (it['ok'] ?? it['pass']) == true;
          return Padding(
            padding: const EdgeInsets.only(bottom: 7),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                badge(pass ? '放行' : '拦下', color: pass ? kCyan : kWarn),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '${it['t'] ?? ''}  ${it['hits'] ?? ''}  ${it['text'] ?? ''}',
                    style: const TextStyle(fontSize: 11, height: 1.4),
                  ),
                ),
              ],
            ),
          );
        }),
    ]);
  }

  // ── 工具 ───────────────────────────────────────────────
  List<dynamic> _list(dynamic v) => v is List ? v : const [];

  Map<String, dynamic> _map(dynamic v) {
    if (v is Map<String, dynamic>) return v;
    if (v is Map) return v.map((k, val) => MapEntry('$k', val));
    return const {};
  }

  double _dbl(dynamic v) => v is num ? v.toDouble() : 0.0;

  String _num(dynamic v) => v is num ? v.toStringAsFixed(3) : '—';
}

/// 一条念头：默认折叠，点开看 system 与 output 全文（可选中复制）。
class _ThoughtTile extends StatefulWidget {
  const _ThoughtTile({required this.data});
  final Map<String, dynamic> data;

  @override
  State<_ThoughtTile> createState() => _ThoughtTileState();
}

class _ThoughtTileState extends State<_ThoughtTile> {
  bool _open = false;

  @override
  Widget build(BuildContext context) {
    final d = widget.data;
    final dur = d['dur'];
    final attempt = d['attempt'] ?? 1;
    final err = d['err'];
    final out = '${d['output'] ?? ''}';
    final sys = '${d['system'] ?? ''}';
    final prompt = '${d['prompt'] ?? ''}';
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(10, 9, 10, 9),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFE),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: err != null
              ? kWarn.withValues(alpha: 0.35)
              : Colors.black.withValues(alpha: 0.05),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text('${d['t'] ?? ''}',
                  style: const TextStyle(fontSize: 10, color: kDim)),
              const SizedBox(width: 6),
              Flexible(
                child: Text('${d['action'] ?? ''}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w600,
                        color: kIce)),
              ),
              const SizedBox(width: 6),
              if (attempt is num && attempt > 1)
                badge('第 ${attempt.toInt()} 遍', color: kWarn),
            ],
          ),
          const SizedBox(height: 3),
          Text(
            '${d['caller'] ?? ''}${dur is num ? ' · ${dur}ms' : ''}'
            '${'${d['intent'] ?? ''}'.isNotEmpty ? ' · ${d['intent']}' : ''}',
            style: const TextStyle(fontSize: 10, color: kDim, height: 1.3),
          ),
          const SizedBox(height: 6),
          Text(
            out.isEmpty ? '（空输出）' : out,
            maxLines: _open ? 60 : 3,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11.5, height: 1.45),
          ),
          if (err != null) ...[
            const SizedBox(height: 4),
            Text('err: $err',
                style: const TextStyle(fontSize: 10.5, color: kWarn, height: 1.35)),
          ],
          const SizedBox(height: 4),
          Row(
            children: [
              GestureDetector(
                onTap: () => setState(() => _open = !_open),
                child: Text(
                  _open ? '收起' : '展开输入（system ${d['sys_n'] ?? 0} 字）',
                  style: const TextStyle(fontSize: 10.5, color: kIce),
                ),
              ),
              const Spacer(),
              if (_open)
                GestureDetector(
                  onTap: () {
                    Clipboard.setData(ClipboardData(
                      text: '### system\n$sys\n\n### prompt\n$prompt\n\n### output\n$out',
                    ));
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(content: Text('已复制到剪贴板')),
                    );
                  },
                  child: const Text('复制全文',
                      style: TextStyle(fontSize: 10.5, color: kDim)),
                ),
            ],
          ),
          if (_open) ...[
            const SizedBox(height: 8),
            _block('SYSTEM', sys, d['system_truncated'] == true),
            if (prompt.isNotEmpty) _block('PROMPT', prompt, false),
          ],
        ],
      ),
    );
  }

  Widget _block(String tag, String text, bool cut) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.all(8),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: Colors.black.withValues(alpha: 0.05)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(tag,
                  style: const TextStyle(
                      fontSize: 9.5, letterSpacing: 1, color: kDim)),
              if (cut) ...[
                const SizedBox(width: 6),
                const Text('已截断',
                    style: TextStyle(fontSize: 9.5, color: kWarn)),
              ],
            ],
          ),
          const SizedBox(height: 4),
          Text(text.isEmpty ? '（空）' : text,
              style: const TextStyle(fontSize: 10.5, height: 1.55)),
        ],
      ),
    );
  }
}

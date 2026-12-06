import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 心智总览（原生）：把原观测台的「总览」那一屏搬进来。
/// 数据只有一条来源——每 2 秒拉一次 /api/state（AstrBot 插件快照），
/// 不再经过 WebView，也不碰 29 MB 的 history.jsonl。
class OverviewPage extends StatefulWidget {
  const OverviewPage({super.key, required this.base});
  final String base;

  @override
  State<OverviewPage> createState() => _OverviewPageState();
}

class _OverviewPageState extends State<OverviewPage> {
  Map<String, dynamic> _st = const {};
  Map<String, dynamic> _link = const {};
  String? _err;
  DateTime? _at;
  Timer? _stateTimer;
  Timer? _linkTimer;
  bool _pulling = false;
  bool _firing = false;
  int _page = 0;

  /// 六维情绪最近 36 次采样的迷你曲线
  final Map<String, List<double>> _hist = {};

  static const _titles = ['动机与决定', '人格 ψ', '情绪场 e', '图谱与记忆', '目标与策略'];
  static const _moods = {
    'happy': '开心',
    'sad': '难过',
    'angry': '生气',
    'fear': '害怕',
    'love': '依恋',
    'surprise': '惊讶',
  };

  @override
  void initState() {
    super.initState();
    _pullState();
    _pullLink();
    _stateTimer = Timer.periodic(const Duration(seconds: 2), (_) => _pullState());
    _linkTimer = Timer.periodic(const Duration(seconds: 8), (_) => _pullLink());
  }

  @override
  void dispose() {
    _stateTimer?.cancel();
    _linkTimer?.cancel();
    super.dispose();
  }

  Map<String, dynamic> _map(dynamic v) =>
      v is Map ? v.map((k, val) => MapEntry('$k', val)) : const {};

  double _num(dynamic v, [double d = 0]) {
    if (v is num) return v.toDouble();
    if (v is String) return double.tryParse(v) ?? d;
    return d;
  }

  Future<void> _pullState() async {
    if (_pulling) return;
    _pulling = true;
    try {
      final j = await apiGet(widget.base, '/api/state',
          timeout: const Duration(seconds: 8));
      final payload = _map(j['payload']);
      final st = _map(payload['state']);
      if (st.isEmpty) {
        throw ApiException(payload['status'] == null
            ? '后端没给状态'
            : '插件返回 ${payload['status']}');
      }
      if (!mounted) return;
      setState(() {
        _st = st;
        _err = null;
        _at = DateTime.now();
      });
      _pushHistory(_map(st['e']));
    } catch (e) {
      if (mounted) setState(() => _err = '$e');
    } finally {
      _pulling = false;
    }
  }

  Future<void> _pullLink() async {
    try {
      final j = await apiGet(widget.base, '/api/link',
          timeout: const Duration(seconds: 6));
      if (!mounted) return;
      setState(() => _link = _map(j['link']));
    } catch (_) {
      if (mounted) setState(() => _link = const {});
    }
  }

  void _pushHistory(Map<String, dynamic> e) {
    for (final k in e.keys) {
      final v = e[k];
      if (v is! num) continue;
      final list = _hist.putIfAbsent(k, () => <double>[]);
      list.add(v.toDouble().clamp(0.0, 1.0));
      if (list.length > 36) list.removeAt(0);
    }
  }

  /// 引擎两道串联闸：闸1 u >= a，闸2 u > b；快照里带 gate 就以它为准
  Map<String, double> _gate() {
    final th = _map(_st['theta']);
    final g = _map(_st['gate']);
    final base = _num(th['fire_threshold'], 2.1);
    final streak = _num(_st['streak_gate']);
    final eff = _num(_st['threshold_effective'], base);
    const ceiling = 3.0;
    var a = math.min(base + streak, math.min(3.5, ceiling - 0.01));
    var b = math.min(eff, ceiling - 0.01);
    if (g['a'] is num && g['b'] is num) {
      a = (g['a'] as num).toDouble();
      b = (g['b'] as num).toDouble();
    }
    final line = g['line'] is num
        ? (g['line'] as num).toDouble()
        : math.max(a, b);
    return {
      'a': a,
      'b': b,
      'line': line,
      'base': base,
      'streak': streak,
      'eff': eff,
      'rho': _num(g['rho'], 0.5),
    };
  }

  bool _pass(double u, Map<String, double> g) => u >= g['a']! && u > g['b']!;

  /// r_release：优先用引擎在过闸那一刻写下的真值（last_ego，30 分钟内有效）
  Map<String, dynamic> _ego() {
    final le = _map(_st['last_ego']);
    final ts = _num(le['ts']);
    if (le['r_release'] is num && ts > 0) {
      final age = DateTime.now().millisecondsSinceEpoch / 1000 - ts;
      if (age <= 1800) {
        final branch = le['branch'];
        return {
          'v': _num(le['r_release']),
          'why': '真实判定${branch == null ? '' : '·$branch'}'
              '（${math.max(0, (age / 60).round())} 分钟前）',
        };
      }
    }
    final u = _num(_st['urge']);
    final g = _gate();
    final r = _num(_st['r_feedback']);
    if (u >= 3.0) return {'v': 1.0, 'why': '高位放行（u ≥ 念头天花板）'};
    if (u < 0.5 * g['base']!) return {'v': 0.0, 'why': '低位拦截（气话或随口）'};
    final psiN = _num(_map(_st['psi'])['N'], 0.5);
    final floor = psiN >= 0.6 ? 0.35 : 0.30;
    final inh =
        math.min(math.max(floor, 0.30 + 0.20 * math.min(1, math.max(0, r) / 0.30)), g['rho']!);
    if (_num(_st['conflict_steps']) > 0) return {'v': inh, 'why': '冲突窗口'};
    if (r < 0.3) return {'v': inh, 'why': '强负反馈（r < 0.30）'};
    if (_num(_st['streak_count']) > 3) return {'v': inh, 'why': '连续冷落'};
    return {'v': 1.0, 'why': '默认放行'};
  }

  Future<void> _fire() async {
    final u = _num(_st['urge']).toStringAsFixed(2);
    final g = _gate();
    final go = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('把念头推过阈值'),
        content: Text(
          '会把她的念头往上推（现在 u=$u，门槛 θ=${g['line']!.toStringAsFixed(2)}）。\n\n'
          '但只推高 u 不等于她会开口——没有可用由头（锚点为空）时，她仍然不会发消息。\n\n'
          '这一下是真实写入心智核。',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('推')),
        ],
      ),
    );
    if (go != true || !mounted) return;
    setState(() => _firing = true);
    try {
      final j = await apiPost(widget.base, '/api/control', {'op': 'fire'},
          timeout: const Duration(seconds: 25));
      final payload = _map(j['payload']);
      final st = _map(payload['state']);
      if (st.isNotEmpty) setState(() => _st = st);
      final over = _pass(_num(st['urge']), _gate());
      final noAnchor = _map(st['fire_pending'])['reason'] == null;
      _snack(over && noAnchor
          ? '念头已过阈值，但没有可用由头：她仍不会开口'
          : '已写入心智核：${payload['message'] ?? 'fire'}');
    } catch (e) {
      _snack('写入失败：$e');
    } finally {
      if (mounted) setState(() => _firing = false);
    }
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  String _fmtTs(num? ts) {
    if (ts == null || ts <= 0) return '—';
    final d = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round());
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${d.month}-${p(d.day)} ${p(d.hour)}:${p(d.minute)}';
  }

  @override
  Widget build(BuildContext context) {
    final st = _st;
    final u = _num(st['urge']);
    final g = _gate();
    final over = _pass(u, g);
    final suppressLeft = _num(st['suppress_until']) -
        DateTime.now().millisecondsSinceEpoch / 1000;
    final pending = _map(st['fire_pending'])['reason'] != null;
    final stage = suppressLeft > 0
        ? 'SUPPRESSED'
        : pending
            ? 'PENDING'
            : over
                ? 'READY·待由头'
                : 'ACTIVE';
    final stageColor = pending
        ? kIce
        : over
            ? kWarn
            : kCyan;

    return Scaffold(
      backgroundColor: const Color(0xFFF4F6FD),
      appBar: AppBar(
        title: const Text('心智总览'),
        actions: [
          IconButton(
            onPressed: _firing ? null : _fire,
            tooltip: '把念头推过阈值',
            icon: _firing
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.bolt_outlined),
          ),
          IconButton(
            onPressed: _pullState,
            tooltip: '立刻刷新',
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: SafeArea(
        child: RefreshIndicator(
          onRefresh: _pullState,
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 10, 12, 24),
            children: [
              _headline(u, g, stage, stageColor, suppressLeft),
              _metersCard(),
              _gateCard(u, g, over, pending, suppressLeft),
              _thoughtCard(u, g, over),
              _decisionCard(),
              if (_err != null) _offlineCard(),
              const SizedBox(height: 4),
              Center(
                child: Text(
                  _at == null
                      ? '等待第一份快照…'
                      : '最后更新 ${_fmtTs(_at!.millisecondsSinceEpoch / 1000)} · 每 2 秒自动刷新',
                  style: const TextStyle(fontSize: 11.5, color: kDim),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _headline(double u, Map<String, double> g, String stage, Color stageColor,
      double suppressLeft) {
    final over = u >= g['a']! && u > g['b']!;
    final qq = _link['qq'] == true;
    final ab = _link['astrbot'] == true;
    return sectionCard('此刻', [
      Row(
        children: [
          _linkDot('QQ', qq),
          const SizedBox(width: 12),
          _linkDot('AstrBot', ab),
          const Spacer(),
          badge(stage, color: stageColor),
        ],
      ),
      const SizedBox(height: 14),
      Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Text('${u - g['line']! >= 0 ? '+' : ''}${(u - g['line']!).toStringAsFixed(2)}',
              style: TextStyle(
                  fontFamily: 'monospace',
                  fontSize: 32,
                  height: 1.0,
                  fontWeight: FontWeight.w600,
                  color: u >= g['line']! ? kIce : kDim)),
          const SizedBox(width: 6),
          Padding(
            padding: const EdgeInsets.only(bottom: 4),
            child: Text('u ${u.toStringAsFixed(2)} − θ ${g['line']!.toStringAsFixed(2)}',
                style: const TextStyle(
                    fontFamily: 'monospace', fontSize: 12, color: kDim)),
          ),
          const Spacer(),
          Text(
            suppressLeft > 0 ? '闭嘴期还剩 ${(suppressLeft / 60).round()} 分钟' : '表达意愿度',
            style: const TextStyle(fontSize: 12, color: kDim),
          ),
        ],
      ),
      const SizedBox(height: 10),
      _bar(u / math.max(0.01, g['line']!), over ? kWarn : kIce),
      const SizedBox(height: 12),
      Row(
        children: [
          Expanded(child: _mini('对方的回应', _num(_st['r_feedback']).toStringAsFixed(2))),
          Expanded(
              child: _mini('被冷落', '${_num(_st['streak_count']).toInt()} 次',
                  warn: _num(_st['streak_count']) > 3)),
          Expanded(
              child: _mini(
                  'ψ 飘移',
                  _num(_map(_st['psi'])['E'], 0).toStringAsFixed(2),
                  hint: '外向度')),
        ],
      ),
    ]);
  }

  Widget _linkDot(String name, bool on) {
    final c = on ? kCyan : const Color(0xFFD95757);
    return Row(
      children: [
        Container(
          width: 7,
          height: 7,
          decoration: BoxDecoration(color: c, shape: BoxShape.circle),
        ),
        const SizedBox(width: 5),
        Text(name, style: TextStyle(fontSize: 12, color: on ? Colors.black87 : c)),
      ],
    );
  }

  Widget _mini(String label, String value, {String? hint, bool warn = false}) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: const TextStyle(fontSize: 11, color: kDim)),
        const SizedBox(height: 2),
        Text(value,
            style: TextStyle(
                fontFamily: 'monospace',
                fontSize: 16,
                fontWeight: FontWeight.w600,
                color: warn ? kWarn : kIce)),
        if (hint != null)
          Text(hint, style: const TextStyle(fontSize: 10.5, color: kDim)),
      ],
    );
  }

  Widget _bar(double ratio, Color color) {
    final v = ratio.clamp(0.0, 1.0);
    return ClipRRect(
      borderRadius: BorderRadius.circular(999),
      child: LinearProgressIndicator(
        value: v,
        minHeight: 6,
        backgroundColor: Colors.black.withValues(alpha: 0.06),
        valueColor: AlwaysStoppedAnimation<Color>(color),
      ),
    );
  }

  // ---------------------------------------------------------------- 量表页

  List<_Meter> _rows(int page) {
    final st = _st;
    final e = _map(st['e']);
    final psi = _map(st['psi']);
    final graph = _map(st['graph']);
    final g = _gate();
    final u = _num(st['urge']);
    final r = _num(st['r_feedback']);
    if (page == 0) {
      final supLeft = _num(st['suppress_until']) -
          DateTime.now().millisecondsSinceEpoch / 1000;
      return [
        _Meter('表达意愿度',
            '${u - g['line']! >= 0 ? '+' : ''}${(u - g['line']!).toStringAsFixed(2)}',
            '冲动 u ${u.toStringAsFixed(2)} − 门槛 θ ${g['line']!.toStringAsFixed(2)}；正=想开口，负=还憋着',
            ((u - g['line']!) / 3).clamp(0.0, 1.0)),
        _Meter('对方的回应', r.toStringAsFixed(2),
            '掉到 0.30 以下会触发抑制档', r),
        _Meter('被冷落后的憋劲', _num(st['streak_gate']).toStringAsFixed(2),
            '被冷落 ${_num(st['streak_count']).toInt()} 次', _num(st['streak_gate']) / 1.2),
        _Meter(
            '暂时不想说话',
            supLeft > 0 ? '还剩 ${(supLeft / 60).round()} 分钟' : '没有',
            supLeft > 0 ? '主动闭嘴期还在' : '闭嘴期已过 · 仍在等一个理由',
            0),
      ];
    }
    if (page == 1) {
      return [
        _Meter('ψ_O 开放性', _num(psi['O']).toStringAsFixed(2), '新经验接受度', _num(psi['O'])),
        _Meter('ψ_C 尽责性', _num(psi['C']).toStringAsFixed(2), '稳定与自律', _num(psi['C'])),
        _Meter('ψ_E 外向', _num(psi['E']).toStringAsFixed(2), '主动表达倾向', _num(psi['E'])),
        _Meter('ψ_A 宜人性', _num(psi['A']).toStringAsFixed(2), '调制发脾气阈值', _num(psi['A'])),
        _Meter('ψ_N 神经质', _num(psi['N']).toStringAsFixed(2), '情绪波动放大', _num(psi['N'])),
      ];
    }
    if (page == 2) {
      final dom = st['e_dom'] ?? '—';
      return [
        for (final k in ['happy', 'sad', 'angry', 'fear', 'love', 'surprise'])
          _Meter(_moods[k]!, _num(e[k]).toStringAsFixed(2),
              '主导情绪 ${_moods[dom] ?? dom}', _num(e[k])),
      ];
    }
    if (page == 3) {
      final tops = graph['top_active'];
      final top = tops is List && tops.isNotEmpty ? _map(tops.first) : const {};
      return [
        _Meter('记忆条目', '${_num(graph['nodes']).toInt()}', '攒下来的事实总数',
            _num(graph['nodes']) / 1200),
        _Meter('记忆之间的连接', '${_num(graph['edges']).toInt()}',
            '两条记忆被一起想起的次数', _num(graph['edges']) / 6000),
        _Meter('用过的开口理由', '${_num(graph['anchors_used']).toInt()}',
            '一次性的由头，用了就没了', _num(graph['anchors_used']) / 6),
        _Meter(
            '最想起来的记忆',
            top['a'] is num ? _num(top['a']).toStringAsFixed(2) : '—',
            top['content'] == null ? '暂无活跃节点' : '${top['content']}',
            _num(top['a'])),
      ];
    }
    final goals = _map(st['goals']);
    final q = _map(st['q_table']);
    final out = <_Meter>[];
    for (final k in goals.keys) {
      out.add(_Meter(k, _num(goals[k]).toStringAsFixed(2), '目标权重 g', _num(goals[k])));
    }
    for (final k in q.keys) {
      out.add(_Meter(k, _num(q[k]).toStringAsFixed(2), '行为 Q 值', _num(q[k]).abs()));
    }
    return out;
  }

  Widget _metersCard() {
    final rows = _rows(_page);
    return sectionCard('仪表 · ${_titles[_page]}', [
      Wrap(
        spacing: 6,
        runSpacing: 6,
        children: [
          for (var i = 0; i < _titles.length; i++)
            _pageChip(i),
        ],
      ),
      const SizedBox(height: 12),
      if (rows.isEmpty)
        const Padding(
          padding: EdgeInsets.only(bottom: 6),
          child: Text('这一页此刻没有数据。', style: TextStyle(fontSize: 12, color: kDim)),
        )
      else
        LayoutBuilder(builder: (ctx, c) {
          final two = c.maxWidth > 340;
          return Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final m in rows)
                SizedBox(
                  width: two ? (c.maxWidth - 8) / 2 : c.maxWidth,
                  child: _meterTile(m),
                ),
            ],
          );
        }),
      if (_page == 2 && _hist.isNotEmpty) ...[
        const SizedBox(height: 4),
        const Divider(height: 18),
        const Text('最近 72 秒',
            style: TextStyle(fontSize: 11, letterSpacing: 1.2, color: kDim)),
        const SizedBox(height: 8),
        for (final k in ['happy', 'sad', 'angry', 'fear', 'love', 'surprise'])
          if (_hist[k] != null) _sparkRow(k, _hist[k]!),
      ],
    ]);
  }

  Widget _pageChip(int i) {
    final on = i == _page;
    return InkWell(
      borderRadius: BorderRadius.circular(999),
      onTap: () => setState(() => _page = i),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
        decoration: BoxDecoration(
          color: on ? kIce.withValues(alpha: 0.12) : Colors.black.withValues(alpha: 0.03),
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
              color: on ? kIce.withValues(alpha: 0.45) : Colors.black.withValues(alpha: 0.06)),
        ),
        child: Text(
          _titles[i],
          style: TextStyle(
              fontSize: 11.5,
              fontWeight: on ? FontWeight.w600 : FontWeight.w400,
              color: on ? kIce : Colors.black54),
        ),
      ),
    );
  }

  Widget _meterTile(_Meter m) {
    return Container(
      padding: const EdgeInsets.fromLTRB(10, 9, 10, 10),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: Colors.black.withValues(alpha: 0.06)),
        color: const Color(0xFFFAFBFF),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(m.label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11, color: kDim)),
          const SizedBox(height: 3),
          Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Flexible(
                child: Text(m.value,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                        fontFamily: 'monospace',
                        fontSize: 16,
                        height: 1.1,
                        color: kIce,
                        fontWeight: FontWeight.w600)),
              ),
            ],
          ),
          const SizedBox(height: 3),
          Text(m.sub,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 10.5, height: 1.35, color: kDim)),
          const SizedBox(height: 6),
          _bar(m.ratio, kIce.withValues(alpha: 0.75)),
        ],
      ),
    );
  }

  Widget _sparkRow(String key, List<double> data) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Row(
        children: [
          SizedBox(
            width: 40,
            child: Text(_moods[key] ?? key,
                style: const TextStyle(fontSize: 11.5, color: kDim)),
          ),
          Expanded(
            child: SizedBox(
              height: 16,
              child: CustomPaint(painter: _Spark(data)),
            ),
          ),
          const SizedBox(width: 8),
          SizedBox(
            width: 38,
            child: Text(data.last.toStringAsFixed(2),
                textAlign: TextAlign.right,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 11.5, color: kIce)),
          ),
        ],
      ),
    );
  }

  // ---------------------------------------------------------------- 开口闸

  Widget _gateCard(double u, Map<String, double> g, bool over, bool pending, double supLeft) {
    final ego = _ego();
    final egoOK = _num(ego['v']) > g['rho']!;
    final rows = <Widget>[
      _gateRow(
        '阈值',
        over,
        'u ${u.toStringAsFixed(2)} / θ ${g['line']!.toStringAsFixed(2)}',
        '闸1 ${g['a']!.toStringAsFixed(2)} = 基 ${g['base']!.toStringAsFixed(2)} + 冷落 ${g['streak']!.toStringAsFixed(2)}'
            '｜闸2 ${g['b']!.toStringAsFixed(2)} = 效 ${g['eff']!.toStringAsFixed(2)}',
      ),
      _gateRow(
        '许可',
        egoOK,
        'r_release ${_num(ego['v']).toStringAsFixed(2)} / ρ ${g['rho']!.toStringAsFixed(2)}',
        '${ego['why']}',
      ),
      _gateRow('压制', supLeft <= 0, supLeft > 0 ? 'suppress 中' : '未压制',
          supLeft > 0 ? '还剩 ${(supLeft / 60).round()} 分钟' : '没有主动闭嘴期'),
      _gateRow('由头', pending, pending ? '有' : '无',
          pending ? '锚点候选非空，她有了开口的理由' : 'fire_pending 为空：即使过阈值也不会开口'),
    ];
    return sectionCard('开口闸 · 四道都过才发', rows);
  }

  Widget _gateRow(String name, bool ok, String value, String why) {
    final c = ok ? kCyan : kWarn;
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            margin: const EdgeInsets.only(top: 1),
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
            decoration: BoxDecoration(
              color: c.withValues(alpha: 0.12),
              borderRadius: BorderRadius.circular(999),
              border: Border.all(color: c.withValues(alpha: 0.4)),
            ),
            child: Text(ok ? '过' : '不过', style: TextStyle(fontSize: 10.5, color: c)),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text(name,
                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(value,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontFamily: 'monospace', fontSize: 11.5, color: kIce)),
                    ),
                  ],
                ),
                const SizedBox(height: 2),
                Text(why, style: const TextStyle(fontSize: 11, height: 1.4, color: kDim)),
              ],
            ),
          ),
        ],
      ),
    );
  }

  // ---------------------------------------------------------------- 念头 / 决定

  Widget _thoughtCard(double u, Map<String, double> g, bool over) {
    final fp = _map(_st['fire_pending']);
    final anchors = fp['anchors'] is List ? (fp['anchors'] as List) : const [];
    final reason = fp['reason'];
    final headline = reason != null
        ? '$reason'
        : over
            ? '已过阈值（u=${u.toStringAsFixed(2)} > θ=${g['line']!.toStringAsFixed(2)}），但还没产生开口信号'
            : '未到阈值（u=${u.toStringAsFixed(2)} < θ=${g['line']!.toStringAsFixed(2)}）';
    return sectionCard('当前念头', [
      Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Text(headline,
                style: const TextStyle(fontSize: 13.5, height: 1.5)),
          ),
          const SizedBox(width: 8),
          badge(
            reason != null ? 'PENDING · u=${_num(fp['urge'], u).toStringAsFixed(2)}'
                : (over ? 'GATE · ANCHOR' : 'BELOW θ'),
            color: reason != null ? kIce : (over ? kWarn : kDim),
          ),
        ],
      ),
      const SizedBox(height: 12),
      if (anchors.isEmpty)
        const Text('暂无待发锚点：fire_pending 为空，她还没有「为什么开口」的由头。',
            style: TextStyle(fontSize: 11.5, height: 1.5, color: kDim))
      else
        for (var i = 0; i < math.min(4, anchors.length); i++)
          _anchorRow(i + 1, _map(anchors[i])),
    ]);
  }

  Widget _anchorRow(int i, Map<String, dynamic> a) {
    var c = '${a['content'] ?? ''}';
    if (c.length > 46) c = '${c.substring(0, 46)}…';
    return Padding(
      padding: const EdgeInsets.only(bottom: 9),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 22,
            child: Text('#$i',
                style: const TextStyle(fontFamily: 'monospace', fontSize: 11.5, color: kDim)),
          ),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${a['kind'] ?? '锚点'}${a['when'] == null ? '' : ' · ${a['when']}'}',
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: 2),
                Text(c, style: const TextStyle(fontSize: 11.5, height: 1.45, color: kDim)),
              ],
            ),
          ),
          const SizedBox(width: 8),
          badge('score ${a['score'] ?? '—'}', color: kCyan),
        ],
      ),
    );
  }

  Widget _decisionCard() {
    final ld = _map(_st['last_decision']);
    final text = ld['text'];
    final reason = ld['reason'];
    final hasLd = ld['intent_id'] != null || text != null;
    final proactive = _st['last_proactive_text'];
    final replied = _st['last_proactive_replied'] == true;
    return sectionCard('最近一次主动', [
      Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('决定了什么', style: TextStyle(fontSize: 11, color: kDim)),
                const SizedBox(height: 3),
                Text(
                  hasLd
                      ? (text == null ? '（无文本）' : '「$text」')
                      : '还没有主动决定记录（她每次主动开口后，决定档案会落在这里）',
                  style: const TextStyle(fontSize: 13, height: 1.5),
                ),
                if (hasLd && reason != null) ...[
                  const SizedBox(height: 3),
                  Text('← $reason',
                      style: const TextStyle(fontSize: 11.5, height: 1.45, color: kDim)),
                ],
              ],
            ),
          ),
          const SizedBox(width: 8),
          badge(
            '${_fmtTs(_num(ld['ts']))}${ld['action'] == null ? '' : ' · ${ld['action']}'}',
            color: kDim,
          ),
        ],
      ),
      const Divider(height: 20),
      Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('最近主动消息', style: TextStyle(fontSize: 11, color: kDim)),
                const SizedBox(height: 3),
                Text(proactive == null ? '—' : '$proactive',
                    style: const TextStyle(fontSize: 13, height: 1.5)),
              ],
            ),
          ),
          const SizedBox(width: 8),
          badge(proactive == null ? '—' : (replied ? '已回应' : '待回应'),
              color: proactive == null ? kDim : (replied ? kCyan : kWarn)),
        ],
      ),
    ]);
  }

  Widget _offlineCard() {
    return sectionCard('连不上', [
      Text('${_err!}\n\n服务端 6191 没起、地址变了、或 AstrBot 插件没加载。拉不到就保持上一份快照。',
          style: const TextStyle(fontSize: 12, height: 1.55, color: Color(0xFFD95757))),
      const SizedBox(height: 10),
      Align(
        alignment: Alignment.centerLeft,
        child: OutlinedButton.icon(
          onPressed: _pullState,
          icon: const Icon(Icons.refresh, size: 18),
          label: const Text('重试'),
        ),
      ),
    ]);
  }
}

class _Meter {
  const _Meter(this.label, this.value, this.sub, this.ratio);
  final String label;
  final String value;
  final String sub;
  final double ratio;
}

/// 迷你走势线（六维情绪用）
class _Spark extends CustomPainter {
  const _Spark(this.data);
  final List<double> data;

  @override
  void paint(Canvas canvas, Size size) {
    if (data.length < 2) return;
    final paint = Paint()
      ..color = kIce.withValues(alpha: 0.75)
      ..strokeWidth = 1.2
      ..style = PaintingStyle.stroke;
    final path = Path();
    for (var i = 0; i < data.length; i++) {
      final x = size.width * i / (data.length - 1);
      final y = size.height - data[i].clamp(0.0, 1.0) * size.height;
      if (i == 0) {
        path.moveTo(x, y);
      } else {
        path.lineTo(x, y);
      }
    }
    canvas.drawPath(path, paint);
    canvas.drawCircle(
      Offset(size.width, size.height - data.last.clamp(0.0, 1.0) * size.height),
      1.8,
      Paint()..color = kIce,
    );
  }

  @override
  bool shouldRepaint(covariant _Spark old) => true;
}

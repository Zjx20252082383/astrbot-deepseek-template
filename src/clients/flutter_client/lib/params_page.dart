import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 全部脑参数（原生）。
/// 观测台「监护设置 / 人物设定」里能调的、和其实藏在滑杆后面的参数，
/// 这里一次性全列出来：/api/control 的 op=params 会给 60 项（key/lo/hi/int/desc/value），
/// 写完走 op=tune 热生效。分组只是给人看的，写回一律按 key。
class ParamsPage extends StatefulWidget {
  const ParamsPage({super.key, required this.base});
  final String base;

  @override
  State<ParamsPage> createState() => _ParamsPageState();
}

class _ParamsPageState extends State<ParamsPage> {
  bool _loading = true;
  String? _error;
  int _count = 0;
  String _filter = '';
  final Map<String, Map<String, dynamic>> _params = {};
  final Set<String> _busy = {};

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
      final j = await apiPost(widget.base, '/api/control', {'op': 'params'},
          timeout: const Duration(seconds: 12));
      final payload = j['payload'] as Map?;
      final rows = (payload?['params'] as List?) ?? const [];
      _params.clear();
      for (final r in rows.whereType<Map>()) {
        final key = '${r['key']}';
        _params[key] = {
          'value': r['value'],
          'lo': (r['lo'] as num?)?.toDouble() ?? 0.0,
          'hi': (r['hi'] as num?)?.toDouble() ?? 1.0,
          'int': r['int'] == true,
          'desc': '${r['desc'] ?? ''}',
        };
      }
      _count = _params.length;
      if (!mounted) return;
      setState(() {});
    } catch (e) {
      if (mounted) {
        setState(() => _error = '${widget.base}/api/control 读取失败：$e');
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _tune(String key, Object value) async {
    setState(() => _busy.add(key));
    try {
      final j = await apiPost(
          widget.base, '/api/control', {'op': 'tune', 'key': key, 'value': value},
          timeout: const Duration(seconds: 12));
      final inner = j['payload'] as Map?;
      final ok = (inner?['status'] ?? j['status']) == 'ok';
      if (!mounted) return;
      if (ok) {
        setState(() => _params[key]?['value'] = value);
        _snack('$key = $value 已热生效');
      } else {
        _snack('写入失败：${inner?['message'] ?? j['message'] ?? '未知原因'}');
      }
    } catch (e) {
      if (mounted) _snack('写入失败：$e');
    } finally {
      if (mounted) setState(() => _busy.remove(key));
    }
  }

  void _snack(String t) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t)));
  }

  // ==================== 分组 ====================

  static const _groups = <String, List<String>>{
    '人格 ψ  OCEAN': ['O', 'C', 'E', 'A', 'N'],
    '关系与记忆权重': ['g_relation', 'g_memory', 'g_self', 'g_avoid'],
    '开口闸与阈值': [
      'fire_threshold',
      'threshold_max',
      'threshold_floor',
      'threshold_low_ratio',
      'send_threshold',
      'tantrum_threshold',
      'urge_ceiling',
      'ego_rho',
      'delta_delay',
      'silence_hours',
      'silence_step',
      'streak_gate_step',
      'suppress_hours',
      'theta_act',
    ],
    '自我调节与回流': ['ego_enabled', 'reflux_enabled'],
    '安静时段': ['quiet_start', 'quiet_end'],
    '主动开口节奏': [
      'base_rate',
      'care_after_hours',
      'reengage_minutes',
      'reengage_step',
      'rhythm_on',
      'rhythm_off',
      'q_gain',
      'kappa',
      'eff',
      'eff_gain',
      'eff_drop',
      'dream_hour',
    ],
    '情绪衰减 τ': [
      'tau_happy',
      'tau_sad',
      'tau_angry',
      'tau_fear',
      'tau_love',
      'tau_surprise',
      'lambda_emotion',
      'alpha_coupling',
    ],
    '记忆检索与图': [
      'lambda_fact',
      'lambda_event',
      'lambda_highlight',
      'recall_k',
      'max_keywords_per_msg',
      'spread_hops',
      'node_retention_days',
      'prune_edge_below',
      'edge_init',
      'w_max',
      'gamma_hebbian',
      'eta_adapt',
      'eta_relax',
    ],
  };

  List<String> _groupOf(String key) {
    for (final e in _groups.entries) {
      if (e.value.contains(key)) return [e.key];
    }
    return const ['其他'];
  }

  bool _visible(String key) {
    if (_filter.isEmpty) return true;
    final f = _filter.toLowerCase();
    final desc = '${_params[key]?['desc'] ?? ''}'.toLowerCase();
    return key.toLowerCase().contains(f) || desc.contains(f);
  }

  // ==================== 行 ====================

  Widget _row(String key) {
    final p = _params[key]!;
    final desc = '${p['desc'] ?? ''}';
    final v = p['value'];
    final busy = _busy.contains(key);

    if (v is bool) {
      return SwitchListTile(
        contentPadding: EdgeInsets.zero,
        dense: true,
        title: Text(key, style: const TextStyle(fontSize: 13.5)),
        subtitle: Text(desc,
            style: const TextStyle(fontSize: 11, height: 1.4, color: kDim)),
        value: v,
        onChanged: busy ? null : (on) => _tune(key, on ? 1 : 0),
      );
    }

    if (v == null) {
      return infoRow(key, desc, value: '—', valueColor: kDim);
    }

    final lo = p['lo'] as double? ?? 0.0;
    final hi = p['hi'] as double? ?? 1.0;
    final isInt = p['int'] == true;
    final num cur = v is num ? v : 0;
    final curD = cur.toDouble().clamp(lo, hi);

    if (hi <= lo) {
      return infoRow(key, desc, value: '$v', valueColor: kIce);
    }

    final divisions = isInt
        ? (hi - lo).round().clamp(1, 60)
        : (hi - lo) <= 1.0
            ? 40
            : 60;

    return ParamSlider(
      title: key,
      desc: desc,
      value: curD,
      min: lo,
      max: hi,
      divisions: divisions,
      enabled: !busy,
      onChanged: (x) => setState(() => _params[key]!['value'] = x),
      onDone: (x) => _tune(key, isInt ? x.round() : x),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final groupNames = [..._groups.keys, '其他'];
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        title: const Text('全部参数'),
        backgroundColor: Colors.white,
        foregroundColor: const Color(0xFF2F4070),
        elevation: 0,
        actions: [
          IconButton(
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh),
            tooltip: '重新读取',
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.fromLTRB(14, 10, 14, 28),
              children: [
                if (_error != null)
                  sectionCard('读取失败', [
                    Text(_error!,
                        style:
                            TextStyle(fontSize: 12.5, color: theme.colorScheme.error)),
                    const SizedBox(height: 8),
                    Text('排查顺序：手机能不能打开观测台 → 地址是不是电脑当前 IP → '
                        '电脑上 serve.py 有没有在跑。',
                        style: TextStyle(fontSize: 11.5, height: 1.5, color: kDim)),
                    const SizedBox(height: 8),
                    OutlinedButton(onPressed: _load, child: const Text('重试')),
                  ])
                else
                  sectionCard('已读通  LIVE', [
                    infoRow('参数来源', '${widget.base}/api/control  op=params',
                        value: '$_count 项'),
                    infoRow('写入方式', 'op=tune，热生效，不用重启 AstrBot'),
                    const SizedBox(height: 4),
                    TextField(
                      decoration: const InputDecoration(
                        isDense: true,
                        prefixIcon: Icon(Icons.search, size: 18),
                        hintText: '搜参数名或说明，比如 阈值 / 情绪 / 记忆',
                        border: OutlineInputBorder(),
                      ),
                      onChanged: (s) => setState(() => _filter = s.trim()),
                    ),
                  ]),
                for (final g in groupNames)
                  if (_params.keys.any((k) => _groupOf(k).first == g && _visible(k)))
                    sectionCard(g, [
                      for (final k in _params.keys
                          .where((k) => _groupOf(k).first == g && _visible(k))
                          .toList()
                        ..sort())
                        _row(k),
                    ]),
              ],
            ),
    );
  }
}

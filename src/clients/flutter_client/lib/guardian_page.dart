import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 监护设置（原生）。
/// 说明一下口径：观测台那六个开关里，只有一部分背后真有可写参数；
/// 守护层注入、决定档案前置、后置校验降级、语录通道是守护插件的固定行为，
/// 改了也没人读，所以这里做成只读，写明「恒定执行」。
/// 能真写的（自我调节、释放阈值、开口阈值、安静时段、冲突延缓、受控回流）
/// 全部走 /api/control 的 tune，改完立刻热生效。
class GuardianPage extends StatefulWidget {
  const GuardianPage({super.key, required this.base});
  final String base;

  @override
  State<GuardianPage> createState() => _GuardianPageState();
}

class _GuardianPageState extends State<GuardianPage> {
  bool _loading = true;
  String? _error;
  final Map<String, Map<String, dynamic>> _params = {};
  final Set<String> _busy = {};

  final _quietStart = TextEditingController();
  final _quietEnd = TextEditingController();
  bool _savingQuiet = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _quietStart.dispose();
    _quietEnd.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final prm = await apiPost(widget.base, '/api/control', {'op': 'params'},
          timeout: const Duration(seconds: 10));
      final rows = ((prm['payload'] as Map?)?['params'] as List?) ?? const [];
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
      _quietStart.text = _intVal('quiet_start').toStringAsFixed(0);
      _quietEnd.text = _intVal('quiet_end').toStringAsFixed(0);
      if (!mounted) return;
      setState(() {});
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  double _num(String key, double fallback) {
    final v = _params[key]?['value'];
    if (v is num) return v.toDouble();
    if (v is bool) return v ? 1.0 : 0.0;
    return fallback;
  }

  int _intVal(String key) => _num(key, 0).round();

  bool _flag(String key) {
    final v = _params[key]?['value'];
    if (v is bool) return v;
    if (v is num) return v >= 0.5;
    return false;
  }

  Future<void> _tune(String key, Object value) async {
    setState(() => _busy.add(key));
    try {
      final j = await apiPost(
          widget.base, '/api/control', {'op': 'tune', 'key': key, 'value': value},
          timeout: const Duration(seconds: 10));
      final inner = j['payload'] as Map?;
      final ok = j['status'] == 'ok' && (inner?['status'] ?? 'ok') == 'ok';
      if (!mounted) return;
      if (ok) {
        setState(() => _params[key]?['value'] = value);
        _snack('$key 已写入，热生效');
      } else {
        _snack('写入失败：${inner?['message'] ?? j['message'] ?? ''}');
      }
    } catch (e) {
      if (mounted) _snack('写入失败：$e');
    } finally {
      if (mounted) setState(() => _busy.remove(key));
    }
  }

  Future<void> _saveQuiet() async {
    final a = int.tryParse(_quietStart.text.trim());
    final b = int.tryParse(_quietEnd.text.trim());
    if (a == null || b == null || a < 0 || a > 23 || b < 0 || b > 23) {
      _snack('静默时段要填 0–23 的整点');
      return;
    }
    setState(() => _savingQuiet = true);
    try {
      await _tune('quiet_start', a);
      await _tune('quiet_end', b);
    } finally {
      if (mounted) setState(() => _savingQuiet = false);
    }
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  Widget _switch(String key, String title, String desc) {
    if (_params[key] == null) return infoRow(title, desc, value: '—', valueColor: kDim);
    final on = _flag(key);
    return SwitchListTile(
      contentPadding: EdgeInsets.zero,
      dense: true,
      title: Text(title, style: const TextStyle(fontSize: 13.5)),
      subtitle: Text(desc,
          style: const TextStyle(fontSize: 11.5, height: 1.45, color: kDim)),
      value: on,
      onChanged: _busy.contains(key)
          ? null
          : (v) => _tune(key, v ? 1 : 0),
    );
  }

  Widget _slider(String key, String title, String desc) {
    final p = _params[key];
    if (p == null) return infoRow(title, desc, value: '—', valueColor: kDim);
    return ParamSlider(
      title: title,
      desc: desc,
      value: _num(key, 0.5),
      min: (p['lo'] as double?) ?? 0.0,
      max: (p['hi'] as double?) ?? 3.0,
      divisions: 60,
      enabled: !_busy.contains(key),
      onChanged: (v) => setState(() => _params[key]!['value'] = v),
      onDone: (v) => _tune(key, v),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        title: const Text('监护设置'),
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
              padding: const EdgeInsets.fromLTRB(14, 12, 14, 28),
              children: [
                if (_error != null)
                  sectionCard('读取失败', [
                    Text(_error!, style: TextStyle(fontSize: 12.5, color: theme.colorScheme.error)),
                    const SizedBox(height: 8),
                    OutlinedButton(onPressed: _load, child: const Text('重试')),
                  ]),
                sectionCard('开关  LIVE PARAMS', [
                  _switch('ego_enabled', '自我调节总开关',
                      '开着时她的每条主动发送都要过 r_release > ρ 的许可；关掉就是说了就发'),
                  _switch('reflux_enabled', '受控自我回流',
                      '论文 §17 扩展模式，默认关；开之前先想清楚要观测什么'),
                ]),
                sectionCard('开口闸  GATES', [
                  Text('这三根线决定她「憋不憋得住」。数值越大越不容易开口。',
                      style: TextStyle(fontSize: 11.5, color: theme.hintColor)),
                  const SizedBox(height: 6),
                  _slider('fire_threshold', '开口阈值基准 FIRE_THRESHOLD', '论文口径 2.10'),
                  _slider('threshold_max', '有效阈值硬上限', '两道闸叠加后的天花板，默认 3.5'),
                  _slider('ego_rho', '释放阈值 ρ', 'r_release 严格大于 ρ 才放行，默认 0.5'),
                  _slider('delta_delay', '冲突延缓系数 δ', '冷落/冲突期把门槛抬高多少'),
                  _slider('silence_hours', '冷场判定（小时）', '多久没回她算冷场，默认 2'),
                ]),
                sectionCard('安静时段  QUIET', [
                  Text('这段时间里她不会主动开口，除非你@她。',
                      style: TextStyle(fontSize: 11.5, color: theme.hintColor)),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _quietStart,
                          keyboardType: TextInputType.number,
                          decoration: const InputDecoration(
                            labelText: '开始（点）',
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: TextField(
                          controller: _quietEnd,
                          keyboardType: TextInputType.number,
                          decoration: const InputDecoration(
                            labelText: '结束（点）',
                            border: OutlineInputBorder(),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 10),
                      FilledButton(
                        onPressed: _savingQuiet ? null : _saveQuiet,
                        child: Text(_savingQuiet ? '写入中…' : '写入'),
                      ),
                    ],
                  ),
                ]),
                sectionCard('恒定执行  FIXED', [
                  Text('下面四条是守护插件的行为约束，没有可写开关——写进配置也没人读，所以这里只做说明。',
                      style: TextStyle(fontSize: 11.5, height: 1.5, color: theme.hintColor)),
                  const SizedBox(height: 10),
                  infoRow('守护层注入', 'σ(ψ) 表达参数 + 审计，注入职责归意图包出口', value: '恒定'),
                  infoRow('决定档案前置', '主动开口生成前先注入 self_view', value: '恒定'),
                  infoRow('后置校验降级', '强度偏差 > 0.35 只降级措辞，不拦截发送', value: '恒定'),
                  infoRow('语录通道', 'bot_quotes 独立 few-shot，quote 不进事实召回', value: '恒定'),
                ]),
              ],
            ),
    );
  }
}

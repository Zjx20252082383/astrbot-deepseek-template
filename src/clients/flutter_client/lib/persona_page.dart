import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 人物设定（原生）：文字人设 + 数值人格九根滑杆。
/// 文字人设走 /api/persona/update，滑杆走 /api/control 的 tune 操作，
/// 两者都是「改完立刻热生效」，不需要重启 AstrBot。
class PersonaPage extends StatefulWidget {
  const PersonaPage({super.key, required this.base});
  final String base;

  @override
  State<PersonaPage> createState() => _PersonaPageState();
}

/// 页面上要显示的那九项，顺序照观测台「人物设定」页排。
const _sliderSpecs = <Map<String, String>>[
  {'key': 'O', 'name': '开放性 O', 'desc': '对新体验、新想法的接纳度'},
  {'key': 'C', 'name': '尽责性 C', 'desc': '自律、条理与计划性'},
  {'key': 'E', 'name': '外向性 E', 'desc': '社交能量与主动开口概率'},
  {'key': 'A', 'name': '宜人性 A', 'desc': '共情、合作，也调制发脾气阈值'},
  {'key': 'N', 'name': '神经质 N', 'desc': '情绪波动与焦虑倾向'},
  {'key': 'g_relation', 'name': '关系目标 g_relation', 'desc': '维系与你的联结'},
  {'key': 'g_memory', 'name': '记忆目标 g_memory', 'desc': '回忆与调取过往'},
  {'key': 'g_self', 'name': '自我目标 g_self', 'desc': '自我表达与成长'},
  {'key': 'g_avoid', 'name': '回避目标 g_avoid', 'desc': '规避不适的倾向'},
];

class _PersonaPageState extends State<PersonaPage> {
  bool _loading = true;
  String? _error;

  List<Map<String, dynamic>> _personas = [];
  String? _personaId;
  final _text = TextEditingController();
  bool _saving = false;

  /// key → {value, lo, hi, int}
  final Map<String, Map<String, dynamic>> _params = {};
  final Set<String> _tuning = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final persona = await apiGet(widget.base, '/api/persona',
          timeout: const Duration(seconds: 8));
      final raw = (persona['data'] as List?) ?? const [];
      _personas = raw
          .whereType<Map>()
          .map((m) => m.map((k, v) => MapEntry('$k', v)))
          .toList();
      if (_personas.isNotEmpty) {
        final hit = _personas.firstWhere(
          (p) => '${p['persona_id']}' == '小满',
          orElse: () => _personas.first,
        );
        _personaId = '${hit['persona_id'] ?? ''}';
        _text.text = '${hit['system_prompt'] ?? ''}';
      }
      try {
        final prm = await apiPost(
            widget.base, '/api/control', {'op': 'params'},
            timeout: const Duration(seconds: 10));
        final rows = ((prm['payload'] as Map?)?['params'] as List?) ?? const [];
        for (final r in rows.whereType<Map>()) {
          final key = '${r['key']}';
          _params[key] = {
            'value': r['value'],
            'lo': (r['lo'] as num?)?.toDouble() ?? 0.0,
            'hi': (r['hi'] as num?)?.toDouble() ?? 1.0,
            'int': r['int'] == true,
          };
        }
      } catch (_) {
        // 参数读不到不影响改人设文字，滑杆区单独提示
      }
      if (!mounted) return;
      setState(() {});
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  double _valOf(String key) {
    final v = _params[key]?['value'];
    if (v is num) return v.toDouble();
    if (v is bool) return v ? 1.0 : 0.0;
    return 0.5;
  }

  Future<void> _savePersona() async {
    if (_personaId == null) return;
    final text = _text.text.trim();
    if (text.isEmpty) {
      _snack('人设内容不能为空');
      return;
    }
    setState(() => _saving = true);
    try {
      final j = await apiPost(widget.base, '/api/persona/update', {
        'persona_id': _personaId,
        'system_prompt': text,
      });
      if (!mounted) return;
      _snack(j['status'] == 'ok' ? '已保存，下一条消息生效' : '保存失败：${j['message'] ?? ''}');
    } catch (e) {
      if (mounted) _snack('保存失败：$e');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _tune(String key, double value, {bool quiet = false}) async {
    setState(() => _tuning.add(key));
    try {
      final j = await apiPost(
          widget.base, '/api/control', {'op': 'tune', 'key': key, 'value': value},
          timeout: const Duration(seconds: 10));
      final inner = j['payload'] as Map?;
      final ok = j['status'] == 'ok' && (inner?['status'] ?? 'ok') == 'ok';
      if (!mounted) return;
      if (!ok && !quiet) {
        _snack('写入失败：${inner?['message'] ?? j['message'] ?? ''}');
      }
    } catch (e) {
      if (mounted && !quiet) _snack('写入失败：$e');
    } finally {
      if (mounted) setState(() => _tuning.remove(key));
    }
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        title: const Text('人物设定'),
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
                  ])
                else ...[
                  sectionCard('文字人设  SYSTEM PROMPT', [
                    if (_personas.length > 1) ...[
                      DropdownButtonFormField<String>(
                        initialValue: _personaId,
                        decoration: const InputDecoration(
                          labelText: '人格',
                          border: OutlineInputBorder(),
                          isDense: true,
                        ),
                        items: _personas
                            .map((p) => DropdownMenuItem<String>(
                                  value: '${p['persona_id']}',
                                  child: Text('${p['persona_id']}'),
                                ))
                            .toList(),
                        onChanged: _saving
                            ? null
                            : (id) {
                                if (id == null) return;
                                final hit = _personas.firstWhere(
                                    (p) => '${p['persona_id']}' == id,
                                    orElse: () => <String, dynamic>{});
                                setState(() {
                                  _personaId = id;
                                  _text.text = '${hit['system_prompt'] ?? ''}';
                                });
                              },
                      ),
                      const SizedBox(height: 10),
                    ],
                    TextField(
                      controller: _text,
                      minLines: 10,
                      maxLines: 20,
                      enabled: !_saving,
                      style: const TextStyle(fontSize: 13.5, height: 1.55),
                      decoration: const InputDecoration(
                        labelText: '她是谁、怎么说话、记什么',
                        alignLabelWithHint: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            '保存后下一条消息就按新设定说；这里只改文字，不动记忆和语料。',
                            style: TextStyle(fontSize: 11.5, color: theme.hintColor),
                          ),
                        ),
                        const SizedBox(width: 8),
                        FilledButton(
                          onPressed: _saving ? null : _savePersona,
                          child: Text(_saving ? '保存中…' : '保存'),
                        ),
                      ],
                    ),
                  ]),
                  sectionCard('数值人格  PSI / GOALS', [
                    Text(
                      _params.isEmpty
                          ? '参数没读到，先在上面重试一次连接。'
                          : '拖动即写入，热生效；松手才发请求，不会一路上刷。',
                      style: TextStyle(fontSize: 11.5, color: theme.hintColor),
                    ),
                    const SizedBox(height: 8),
                    for (final spec in _sliderSpecs)
                      ..._buildSlider(spec['key']!, spec['name']!, spec['desc']!),
                  ]),
                ],
              ],
            ),
    );
  }

  List<Widget> _buildSlider(String key, String name, String desc) {
    final p = _params[key];
    if (p == null) {
      return [
        infoRow(name, desc, value: '—', valueColor: kDim),
      ];
    }
    final lo = (p['lo'] as double?) ?? 0.0;
    final hi = (p['hi'] as double?) ?? 1.0;
    return [
      ParamSlider(
        title: name,
        desc: desc,
        value: _valOf(key),
        min: lo,
        max: hi,
        divisions: 100,
        enabled: !_tuning.contains(key),
        onChanged: (v) => setState(() => _params[key]!['value'] = v),
        onDone: (v) => _tune(key, v),
      ),
    ];
  }
}

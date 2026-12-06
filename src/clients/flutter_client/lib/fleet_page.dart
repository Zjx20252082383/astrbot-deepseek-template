import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 插件编队（原生）：六件套清单 + 链路自检 I1–I4 + 平台连接状态。
/// 清单是静态的（插件版本随发布走），自检与连接状态每次都读实时接口。
class FleetPage extends StatefulWidget {
  const FleetPage({super.key, required this.base});
  final String base;

  @override
  State<FleetPage> createState() => _FleetPageState();
}

const _fleet = <Map<String, String>>[
  {
    'glyph': '∑',
    'name': '识海·核心 心智引擎',
    'ver': 'v1.1.0',
    'acts': '6 个行为',
    'desc': '情绪场 ODE + 神经图谱 + 念头 + 自适应（z = [e, a, θ, ψ, u, g]），行为出口在行为总成。',
  },
  {
    'glyph': 'π',
    'name': '识海·行为与适配 行为总成',
    'ver': 'v3.0.0',
    'acts': '90 个行为',
    'desc': '涌现行为空间 + 策略 π + 意图包出口：告状 / 语音 / 余额 / QQ 动作 / 短记 / 控制台 / RVC 翻唱 / 画图。',
  },
  {
    'glyph': '§',
    'name': '识海·守护 一致性守护层',
    'ver': 'v1.0.0',
    'acts': '2 个行为',
    'desc': '时序锚定 R_t + quote 隔离 + 表达归界 + 生成后校验（I1–I4），只读 z(t) 不写快状态。',
  },
  {
    'glyph': 'ψ',
    'name': '识海·心理 人格与心理模型',
    'ver': 'v1.0.0',
    'acts': '3 个行为',
    'desc': '大五人格 / 依恋 / 认知失调 / 条件反射 / 防御机制 / 自我效能，含调参接口。',
  },
  {
    'glyph': '∿',
    'name': '识海·语音件 克隆语音',
    'ver': 'v3.0.3',
    'acts': '2 个行为',
    'desc': '自定义克隆音色开口说话，与念头触发的主动语音共用同一出口。',
  },
  {
    'glyph': '∫',
    'name': '识海·工具箱',
    'ver': 'v2.0.1',
    'acts': '3 个行为',
    'desc': '封装 100+ 免费 API：天气、IP 归属、翻译、热搜、二维码、OCR、图片处理等。',
  },
];

class _FleetPageState extends State<FleetPage> {
  bool _loading = true;
  String? _error;
  Map<String, dynamic>? _link;
  Map<String, dynamic>? _checks;
  Map<String, dynamic>? _counters;
  int _runs = 0;
  double _traceTs = 0;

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
      try {
        final l = await apiGet(widget.base, '/api/link');
        _link = (l['link'] as Map?)?.map((k, v) => MapEntry('$k', v));
      } catch (_) {}
      final e = await apiGet(widget.base, '/api/events',
          timeout: const Duration(seconds: 10));
      final rows = (e['rows'] as List?) ?? const [];
      if (rows.isNotEmpty) {
        final last = (rows.last as Map).map((k, v) => MapEntry('$k', v));
        _checks = (last['result'] as Map?)?.map((k, v) => MapEntry('$k', v));
        final c = (last['counters'] as Map?) ?? const {};
        _counters = c.map((k, v) => MapEntry('$k', v));
        _runs = (c['runs'] as num?)?.toInt() ?? 0;
        _traceTs = (last['ts'] as num?)?.toDouble() ?? 0;
      }
    } catch (e) {
      _error = '$e';
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  bool? _passOf(String key) => (_checks?[key] as Map?)?['pass'] as bool?;

  /// 计数器口径：violations 是违规数、passes 是通过轮数、conflicts 是键空间冲突数
  String _chk(String key, String unit) {
    if (_checks == null) return '—';
    final n = (_counters?[key] as num?)?.toInt() ?? 0;
    if (unit == 'passes') return '$n $unit';
    return '$n $unit';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final link = _link;
    final astrbotOk = link?['astrbot'] == true;
    final qqOk = link?['qq'] == true;
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        title: const Text('插件编队'),
        backgroundColor: Colors.white,
        foregroundColor: const Color(0xFF2F4070),
        elevation: 0,
        actions: [
          IconButton(
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh),
            tooltip: '刷新',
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
                sectionCard(
                  '平台连接  LINK',
                  [
                    infoRow('AstrBot', '插件宿主是否在线', value: astrbotOk ? '在线' : '离线',
                        valueColor: astrbotOk ? kCyan : const Color(0xFFD95757)),
                    infoRow('QQ 适配器', 'OneBot 连接是否建立', value: qqOk ? '已连接' : '未连接',
                        valueColor: qqOk ? kCyan : const Color(0xFFD95757)),
                    if (_traceTs > 0)
                      Text('最近一次守护自检：${prettyTime(
                        DateTime.fromMillisecondsSinceEpoch((_traceTs * 1000).toInt())
                            .toIso8601String(),
                      )}',
                          style: TextStyle(fontSize: 11.5, color: theme.hintColor)),
                  ],
                ),
                sectionCard(
                  '链路自检  GUARD TRACE',
                  [
                    infoRow('I1 时序单调', 'R_t 按 (created, id) 全序，新者在前',
                        value: _chk('i1', 'violations'),
                        valueColor: _passOf('i1') == true ? kCyan : const Color(0xFFD95757)),
                    infoRow('I2 通道隔离', 'quote 不进 G_active / 锚点 / R_t',
                        value: _chk('i2', 'violations'),
                        valueColor: _passOf('i2') == true ? kCyan : const Color(0xFFD95757)),
                    infoRow('I3 表达归界', 'S 无状态断言，M 无身份风格',
                        value: _chk('i3', 'passes'),
                        valueColor: _passOf('i3') == true ? kCyan : kWarn),
                    infoRow('I4 解释权唯一', '状态字段与风格字段键空间不相交',
                        value: _chk('i4', 'conflicts'),
                        valueColor: _passOf('i4') == true ? kCyan : const Color(0xFFD95757)),
                    Text('累计运行 $_runs 轮；FAIL 是拦截生效，不是故障。',
                        style: TextStyle(fontSize: 11.5, color: theme.hintColor)),
                  ],
                  trailing: '$_runs runs',
                ),
                sectionCard(
                  '插件编队  PLUGIN FLEET',
                  [
                    for (final p in _fleet) _pluginTile(p),
                  ],
                  trailing: '${_fleet.length} ONLINE',
                ),
              ],
            ),
    );
  }

  Widget _pluginTile(Map<String, String> p) {
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
      decoration: BoxDecoration(
        color: const Color(0xFFF6F9FF),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFDDE6F7)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 34,
            height: 34,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: kIce.withValues(alpha: 0.10),
              borderRadius: BorderRadius.circular(10),
            ),
            child: Text(p['glyph'] ?? '',
                style: const TextStyle(fontSize: 17, color: kIce)),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(p['name'] ?? '',
                    style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w500)),
                const SizedBox(height: 3),
                Row(
                  children: [
                    badge(p['ver'] ?? ''),
                    const SizedBox(width: 6),
                    badge(p['acts'] ?? '', color: kDim),
                  ],
                ),
                const SizedBox(height: 5),
                Text(p['desc'] ?? '',
                    style: const TextStyle(fontSize: 11.5, height: 1.5, color: kDim)),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

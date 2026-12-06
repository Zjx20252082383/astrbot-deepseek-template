import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 时间曲线（原生）。
/// 以前这一页在手机上要整包拉 29 MB 的 assets/history.jsonl，十秒一次，必卡。
/// 现在只拉 `/api/series?hours=&bucket=` 的结果：电脑把 14 万行按桶聚合完，
/// 返回几百个点，手机这边纯粹画线。
class CurvePage extends StatefulWidget {
  const CurvePage({super.key, required this.base});
  final String base;

  @override
  State<CurvePage> createState() => _CurvePageState();
}

class _Series {
  const _Series(this.key, this.label, this.color, this.lo, this.hi);
  final String key;
  final String label;
  final Color color;
  final double lo;
  final double hi;
}

const kSeries = <_Series>[
  _Series('happy', '开心', Color(0xFFE8B13C), 0, 1),
  _Series('sad', '难过', Color(0xFF4F7FD6), 0, 1),
  _Series('angry', '生气', Color(0xFFD95757), 0, 1),
  _Series('fear', '害怕', Color(0xFF8B6FD9), 0, 1),
  _Series('surprise', '意外', Color(0xFF2FA89E), 0, 1),
  _Series('love', '依恋', Color(0xFFE06B9A), 0, 1),
  // 2026-12-04 参数合并：原来「想开口的冲动 u」和「开口的门槛 θ」两条线，
  // 现在只留一条带符号的「表达意愿度」= u − θ。正=在门槛之上（想开口），
  // 负=还压着（憋着不说），过 0 就是真的过了那道槛。
  // 「总体情绪强度」删掉——它只是六维的模长，没有独立信息。
  _Series('edrive', '表达意愿度', Color(0xFFD97A35), -3, 3),
  _Series('r', '对方的回应', Color(0xFF9AA8C9), 0, 1),
  // 2026-12-04：原名「闲得慌」改为「探索欲（活跃度）」——同一个量，说法换成她的口吻
  _Series('boredom', '探索欲（活跃度）', Color(0xFF7D6BD8), 0, 1),
  _Series('curiosity', '想琢磨点什么', Color(0xFF37A06B), 0, 1),
];

class _CurvePageState extends State<CurvePage> {
  int _hours = 6;
  int _bucket = 60;
  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _points = const [];
  Map<String, dynamic> _latest = const {};
  int _rows = 0;
  DateTime? _updated;
  Timer? _timer;
  final Set<String> _on = {
    'happy', 'sad', 'angry', 'love', 'edrive', 'boredom', 'curiosity',
  };

  @override
  void initState() {
    super.initState();
    _load();
    // 电脑那边是一秒一条在写，十秒刷一次够看，也不费电
    _timer = Timer.periodic(const Duration(seconds: 10), (_) => _load(silent: true));
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load({bool silent = false}) async {
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final j = await apiGet(
          widget.base, '/api/series?hours=$_hours&bucket=$_bucket',
          timeout: const Duration(seconds: 15));
      final d = (j['data'] as Map?) ?? const {};
      final pts = (d['points'] as List?) ?? const [];
      if (!mounted) return;
      setState(() {
        _points = pts.whereType<Map>().map((e) => Map<String, dynamic>.from(e)).toList();
        _latest = Map<String, dynamic>.from((d['latest'] as Map?) ?? const {});
        _rows = (d['rows'] as num?)?.toInt() ?? 0;
        _updated = DateTime.now();
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    } finally {
      if (mounted && !silent) setState(() => _loading = false);
    }
  }

  String _clock(DateTime? t) {
    if (t == null) return '—';
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${p(t.hour)}:${p(t.minute)}:${p(t.second)}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        title: const Text('时间曲线'),
        backgroundColor: Colors.white,
        foregroundColor: const Color(0xFF2F4070),
        elevation: 0,
        actions: [
          IconButton(
            onPressed: _loading ? null : () => _load(),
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
                        style: TextStyle(fontSize: 12.5, color: theme.colorScheme.error)),
                    const SizedBox(height: 8),
                    OutlinedButton(onPressed: () => _load(), child: const Text('重试')),
                  ]),
                sectionCard('窗口', [
                  Wrap(
                    spacing: 8,
                    children: [
                      for (final h in [1, 3, 6, 12, 24])
                        ChoiceChip(
                          label: Text('$h h'),
                          selected: _hours == h,
                          onSelected: (_) {
                            setState(() {
                              _hours = h;
                              _bucket = h <= 3 ? 30 : (h <= 12 ? 60 : 300);
                            });
                            _load();
                          },
                        ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  infoRow('点数', '${_points.length} 个桶 · 桶宽 $_bucket s · 源行 $_rows 条',
                      value: _clock(_updated), valueColor: kCyan),
                ]),
                sectionCard('曲线', [
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final s in kSeries)
                        FilterChip(
                          label: Text(s.label, style: const TextStyle(fontSize: 11.5)),
                          selected: _on.contains(s.key),
                          selectedColor: s.color.withValues(alpha: 0.18),
                          onSelected: (v) => setState(() {
                            if (v) {
                              _on.add(s.key);
                            } else {
                              _on.remove(s.key);
                            }
                          }),
                        ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    height: 220,
                    child: CustomPaint(
                      painter: _ChartPainter(
                        points: _points,
                        series: kSeries.where((s) => _on.contains(s.key)).toList(),
                      ),
                      child: const SizedBox.expand(),
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text('每条曲线都按自己的量程拉伸：情绪是 0–1，表达意愿度是 −3 到 +3，'
                      '探索欲和想琢磨点什么也是 0–1。\n'
                      '表达意愿度 = 冲动 u − 门槛 θ，一条线看两件事：在 0 以上就是她压过了门槛'
                      '（正得越多越想开口），在 0 以下就是还压着（负得越多越不想说）。\n'
                      '后面两条不是情绪。探索欲（活跃度）是多久没人说话、乘以时段的系数，'
                      '想琢磨点什么看的是今天有多少新鲜事、心里起伏了多少——'
                      '它们只在她一个人待着的时候，慢慢地动。',
                      style: TextStyle(fontSize: 11, height: 1.45, color: theme.hintColor)),
                ]),
                sectionCard('情绪场  NOW', [
                  for (final s in kSeries.take(6))
                    _emoRow(s, (_latest[s.key] as num?)?.toDouble()),
                ]),
              ],
            ),
    );
  }

  Widget _emoRow(_Series s, double? v) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        children: [
          SizedBox(
            width: 52,
            child: Text(s.label, style: const TextStyle(fontSize: 12.5)),
          ),
          Expanded(
            child: SizedBox(
              height: 26,
              child: CustomPaint(
                painter: _SparkPainter(points: _points, series: s),
                child: const SizedBox.expand(),
              ),
            ),
          ),
          const SizedBox(width: 8),
          SizedBox(
            width: 44,
            child: Text(
              v == null ? '—' : v.toStringAsFixed(3),
              textAlign: TextAlign.right,
              style: TextStyle(fontSize: 12.5, color: s.color, fontFamily: 'monospace'),
            ),
          ),
        ],
      ),
    );
  }
}

/// history.jsonl 里老行还有 theta/enorm/urge 这三列，新行只有一条 edrive（u−θ）。
/// 老键不再有曲线在用它，缺值就是缺值，直接当 null 处理。
double? _seriesValue(Map<String, dynamic> p, String key) {
  final v = p[key];
  if (v is! num) return null;
  return v.toDouble();
}

class _ChartPainter extends CustomPainter {
  _ChartPainter({required this.points, required this.series});
  final List<Map<String, dynamic>> points;
  final List<_Series> series;

  @override
  void paint(Canvas canvas, Size size) {
    final grid = Paint()
      ..color = const Color(0x14000000)
      ..strokeWidth = 1;
    for (var i = 0; i <= 4; i++) {
      final y = size.height * i / 4;
      canvas.drawLine(Offset(0, y), Offset(size.width, y), grid);
    }
    if (points.length < 2) {
      final tp = TextPainter(
        text: const TextSpan(
            text: '这段窗口里还没有数据',
            style: TextStyle(fontSize: 12, color: Color(0xFF7D8DB8))),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(canvas, Offset(size.width / 2 - tp.width / 2, size.height / 2 - 8));
      return;
    }
    final t0 = (points.first['t'] as num?)?.toDouble() ?? 0;
    final t1 = (points.last['t'] as num?)?.toDouble() ?? (t0 + 1);
    final span = math.max(1.0, t1 - t0);

    for (final s in series) {
      final path = Path();
      var started = false;
      for (final p in points) {
        final val = _seriesValue(p, s.key);
        if (val == null) continue;
        final x = ((p['t'] as num).toDouble() - t0) / span * size.width;
        final norm = ((val - s.lo) / (s.hi - s.lo)).clamp(0.0, 1.0);
        final y = size.height * (1 - norm) * 0.92 + size.height * 0.04;
        if (!started) {
          path.moveTo(x, y);
          started = true;
        } else {
          path.lineTo(x, y);
        }
      }
      if (!started) continue;
      canvas.drawPath(
        path,
        Paint()
          ..color = s.color.withValues(alpha: 0.9)
          ..strokeWidth = 1.6
          ..style = PaintingStyle.stroke,
      );
    }
    // 时间轴：左中右三个刻度
    for (var i = 0; i <= 2; i++) {
      final t = t0 + span * i / 2;
      final d = DateTime.fromMillisecondsSinceEpoch((t * 1000).round());
      String p(int n) => n < 10 ? '0$n' : '$n';
      final tp = TextPainter(
        text: TextSpan(
            text: '${p(d.hour)}:${p(d.minute)}',
            style: const TextStyle(fontSize: 10, color: Color(0xFF9AA8C9))),
        textDirection: TextDirection.ltr,
      )..layout();
      var x = size.width * i / 2 - tp.width / 2;
      x = x.clamp(0.0, size.width - tp.width);
      tp.paint(canvas, Offset(x, size.height - 12));
    }
  }

  @override
  bool shouldRepaint(covariant _ChartPainter old) =>
      old.points.length != points.length || old.series.length != series.length;
}

class _SparkPainter extends CustomPainter {
  _SparkPainter({required this.points, required this.series});
  final List<Map<String, dynamic>> points;
  final _Series series;

  @override
  void paint(Canvas canvas, Size size) {
    final vals = <double>[];
    for (final p in points) {
      final v = _seriesValue(p, series.key);
      if (v != null) vals.add(((v - series.lo) / (series.hi - series.lo)).clamp(0.0, 1.0));
    }
    if (vals.length < 2) return;
    final path = Path();
    for (var i = 0; i < vals.length; i++) {
      final x = size.width * i / (vals.length - 1);
      final y = size.height * (1 - vals[i]) * 0.9 + size.height * 0.05;
      i == 0 ? path.moveTo(x, y) : path.lineTo(x, y);
    }
    canvas.drawPath(
      path,
      Paint()
        ..color = series.color.withValues(alpha: 0.85)
        ..strokeWidth = 1.4
        ..style = PaintingStyle.stroke,
    );
  }

  @override
  bool shouldRepaint(covariant _SparkPainter old) => old.points.length != points.length;
}

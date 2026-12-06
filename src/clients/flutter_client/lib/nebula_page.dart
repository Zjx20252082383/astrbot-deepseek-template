import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import 'api.dart';
import 'ui.dart';

/// 记忆星云（原生版）。
///
/// 网页版 `记忆星云.html` 是 Canvas 2D 的 3D 投影星盘：半径 = 重要性排名、
/// 角度 = 时间（最新的一天从 0° 起，越旧越往后绕一圈）、薄盘 y 抖动、
/// 光晕 + 尘埃层。这里用 CustomPainter 原样搬过来，省掉 WebView 那层，
/// 手机里不用再切网页看记忆长什么样。
///
/// 位置算法一字不改地照抄，是为了「同一份数据、同一个角度，长得和网页一样」：
/// 换了一套布局就再也没法和网页上的截图对得上。
class NebulaPage extends StatefulWidget {
  const NebulaPage({super.key, required this.base});

  final String base;

  @override
  State<NebulaPage> createState() => _NebulaPageState();
}

class _NebulaPageState extends State<NebulaPage> with SingleTickerProviderStateMixin {
  final _model = _Nebula();
  final _repaint = ValueNotifier<int>(0);
  late final Ticker _ticker;

  bool _loading = true;
  String? _err;
  int _nodeCount = 0;
  int _edgeCount = 0;
  double _fps = 0;

  DateTime _lastFrame = DateTime.now();

  @override
  void initState() {
    super.initState();
    _load();
    _ticker = createTicker(_onTick)..start();
  }

  @override
  void dispose() {
    _ticker.dispose();
    _repaint.dispose();
    super.dispose();
  }

  void _onTick(Duration _) {
    final now = DateTime.now();
    final dt = now.difference(_lastFrame).inMilliseconds;
    if (dt < 30) return; // 30fps 够用，省电也省热
    _lastFrame = now;
    _fps = 1000 / dt;
    _model.k = (dt / 16.667).clamp(0.5, 3.0);
    _model.spinStep();
    _repaint.value++;
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _err = null;
    });
    try {
      // 手机上少拉一点：1400 个点在 30fps 下是稳的，2800 会烫手
      final j = await apiGet(widget.base, '/api/graph?nodes=1400&edges=1600',
          timeout: const Duration(seconds: 25));
      if (j['status'] != 'ok') {
        throw ApiException('${j['message'] ?? '取不到图谱数据'}');
      }
      _model.load(j);
      _nodeCount = _model.nodes.length;
      _edgeCount = _model.edges.length;
      if (mounted) setState(() => _loading = false);
    } catch (e) {
      if (mounted) {
        setState(() {
          _err = '$e';
          _loading = false;
        });
      }
    }
  }

  void _reset() {
    _model.resetCamera();
    _repaint.value++;
    setState(() {});
  }

  void _tap(Offset p) {
    final i = _model.pick(p);
    setState(() {
      _model.sel = i;
    });
    _repaint.value++;
  }

  void _search(String q) {
    _model.query = q.trim();
    final ql = _model.query.toLowerCase();
    if (ql.isNotEmpty) {
      for (var i = 0; i < _model.nodes.length; i++) {
        final n = _model.nodes[i];
        if (n.c.toLowerCase().contains(ql)) {
          _model.sel = i;
          _model.focusTo(n);
          break;
        }
      }
    }
    _repaint.value++;
    setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final sel = _model.sel >= 0 && _model.sel < _model.nodes.length
        ? _model.nodes[_model.sel]
        : null;
    return Scaffold(
      backgroundColor: const Color(0xFF05070F),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0A1020),
        foregroundColor: Colors.white,
        elevation: 0,
        titleSpacing: 4,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text('记忆星云', style: TextStyle(fontSize: 15)),
            Text(
              '$_nodeCount 个点 · $_edgeCount 条连线 · ${_fps.toStringAsFixed(0)} fps',
              style: const TextStyle(fontSize: 10.5, color: Color(0xFF8FA3CC)),
            ),
          ],
        ),
        actions: [
          IconButton(
            tooltip: '刷新',
            icon: const Icon(Icons.refresh, size: 20),
            onPressed: _loading ? null : _load,
          ),
        ],
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(46),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(8, 0, 8, 8),
            child: Row(
              children: [
                Expanded(
                  child: SizedBox(
                    height: 34,
                    child: TextField(
                      onSubmitted: _search,
                      onChanged: (v) {
                        _model.query = v.trim();
                        _repaint.value++;
                      },
                      style: const TextStyle(fontSize: 12.5, color: Colors.white),
                      decoration: InputDecoration(
                        isDense: true,
                        hintText: '搜记忆内容…',
                        hintStyle:
                            const TextStyle(fontSize: 12, color: Color(0xFF6C7FA6)),
                        prefixIcon: const Icon(Icons.search, size: 16,
                            color: Color(0xFF8FA3CC)),
                        filled: true,
                        fillColor: const Color(0xFF131C33),
                        contentPadding: const EdgeInsets.symmetric(vertical: 4),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(999),
                          borderSide: BorderSide.none,
                        ),
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 6),
                _chip('连线', _model.showEdges, () {
                  setState(() => _model.showEdges = !_model.showEdges);
                  _repaint.value++;
                }),
                const SizedBox(width: 6),
                _chip('自转', _model.spin, () {
                  setState(() => _model.spin = !_model.spin);
                }),
                const SizedBox(width: 6),
                _chip('分层', _model.grid, () {
                  setState(() => _model.regrid());
                  _repaint.value++;
                }),
                const SizedBox(width: 6),
                _chip('复位', false, _reset),
              ],
            ),
          ),
        ),
      ),
      body: Stack(
        children: [
          Positioned.fill(
            child: _loading
                ? const Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        CircularProgressIndicator(color: kIce),
                        SizedBox(height: 12),
                        Text('正在把记忆铺成星盘…',
                            style: TextStyle(fontSize: 12, color: Color(0xFF8FA3CC))),
                      ],
                    ),
                  )
                : (_err != null
                    ? Center(
                        child: Padding(
                          padding: const EdgeInsets.all(28),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              const Icon(Icons.cloud_off, color: Color(0xFF8FA3CC), size: 34),
                              const SizedBox(height: 10),
                              Text('取不到图谱：$_err',
                                  textAlign: TextAlign.center,
                                  style: const TextStyle(fontSize: 12,
                                      height: 1.6, color: Color(0xFF8FA3CC))),
                              const SizedBox(height: 12),
                              FilledButton.tonal(onPressed: _load, child: const Text('重试')),
                            ],
                          ),
                        ),
                      )
                    : _canvas()),
          ),
          Positioned(
            left: 10,
            top: 8,
            child: Text(
              '离中心越近越重 · 绕一圈是时间轴，0° 是最近一天',
              style: TextStyle(
                fontSize: 10.5,
                color: Colors.white.withValues(alpha: 0.42),
              ),
            ),
          ),
          if (sel != null) _detail(sel),
        ],
      ),
    );
  }

  Widget _chip(String label, bool on, VoidCallback tap) {
    final c = on ? const Color(0xFF7FD7FF) : const Color(0xFF6C7FA6);
    return GestureDetector(
      onTap: tap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: c.withValues(alpha: on ? 0.16 : 0.06),
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: c.withValues(alpha: on ? 0.5 : 0.22)),
        ),
        child: Text(label, style: TextStyle(fontSize: 11.5, color: c)),
      ),
    );
  }

  Widget _canvas() {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapUp: (d) => _tap(d.localPosition),
      onDoubleTap: _reset,
      onScaleStart: (d) {
        _model.gestureStart(d.localFocalPoint);
      },
      onScaleUpdate: (d) {
        _model.gestureUpdate(d.localFocalPoint, d.scale, d.pointerCount,
            d.focalPointDelta);
        _repaint.value++;
      },
      child: RepaintBoundary(
        child: CustomPaint(
          painter: _NebulaPainter(_model, repaint: _repaint),
          size: Size.infinite,
        ),
      ),
    );
  }

  Widget _detail(_N n) {
    final type = _typeLabel(n.t);
    final owner = n.s == 'bot' ? '她自己记的' : (n.s.isEmpty ? '无归属' : '鑫鑫说的');
    final when = n.ts > 0
        ? _fmt(DateTime.fromMillisecondsSinceEpoch(n.ts * 1000))
        : '没有时间戳';
    final nbrs = _model.neighbours(n);
    return Positioned(
      left: 10,
      right: 10,
      bottom: 10,
      child: Material(
        color: const Color(0xFF101A2E).withValues(alpha: 0.94),
        borderRadius: BorderRadius.circular(16),
        child: InkWell(
          borderRadius: BorderRadius.circular(16),
          onTap: () {
            setState(() => _model.sel = -1);
            _repaint.value++;
          },
          child: Padding(
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    badge(type, color: _typeColor(n)),
                    const SizedBox(width: 6),
                    badge(owner, color: const Color(0xFF8FA3CC)),
                    const Spacer(),
                    Text(when,
                        style: const TextStyle(fontSize: 11, color: Color(0xFF8FA3CC))),
                  ],
                ),
                const SizedBox(height: 9),
                Text(n.c.isEmpty ? n.id : n.c,
                    style: const TextStyle(fontSize: 13.5, height: 1.55,
                        color: Colors.white)),
                const SizedBox(height: 8),
                Text(
                  '激活 ${n.a.toStringAsFixed(2)} · 联结 ${n.d} · 重要性 ${n.imp.toStringAsFixed(2)}',
                  style: const TextStyle(fontSize: 11, color: Color(0xFF8FA3CC)),
                ),
                if (nbrs.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Text(
                    '连得最近的：${nbrs.map((e) => e).join(' · ')}',
                    style: const TextStyle(fontSize: 11, height: 1.5,
                        color: Color(0xFFB6C6E6)),
                  ),
                ],
                const SizedBox(height: 6),
                const Text('点空白处收起',
                    style: TextStyle(fontSize: 10.5, color: Color(0xFF6C7FA6))),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Color _typeColor(_N n) {
    if (n.s == 'bot') return const Color(0xFFECF8FF);
    if (n.s.isEmpty) return const Color(0xFF687694);
    switch (n.t) {
      case 'event':
        return const Color(0xFFFFD479);
      case 'anchor':
        return const Color(0xFFA8FFCF);
      case 'emotion':
        return const Color(0xFFFF9AA8);
      default:
        return const Color(0xFF7FD7FF);
    }
  }

  String _typeLabel(String t) {
    switch (t) {
      case 'event':
        return '事件';
      case 'anchor':
        return '锚点';
      case 'emotion':
        return '情绪';
      default:
        return '事实';
    }
  }

  String _fmt(DateTime d) {
    String p(int v) => v < 10 ? '0$v' : '$v';
    return '${d.year}-${p(d.month)}-${p(d.day)} ${p(d.hour)}:${p(d.minute)}';
  }
}

// ---------------------------------------------------------------------------
// 数据与相机
// ---------------------------------------------------------------------------

class _N {
  _N(this.id, this.c, this.t, this.s, this.a, this.d, this.ts);
  final String id;
  final String c;
  final String t;
  final String s;
  final double a;
  final int d;
  final int ts;

  double impRaw = 0, imp = 0, rank = 0;
  double rT = 0, angT = 0, r = 0, ang = 0, x = 0, y = 0, z = 0;
  double sx = 0, sy = 0, persp = 1, zr = 0;
}

class _Dust {
  double x = 0, y = 0, z = 0, r = 0, sx = 0, sy = 0, persp = 1, zr = 0;
}

class _Nebula {
  List<_N> nodes = [];
  List<List<num>> edges = [];
  List<_Dust> dust = [];
  List<List<int>> adj = [];
  /// 本图连线权重的峰值，连线亮度按它归一
  double wMax = 1;

  double yaw = 0.55, pitch = -0.72, zoom = 1.0, px = 0, py = 0;
  bool grid = false, showEdges = true, spin = true;
  double baseR = 0.88, k = 1.0;
  int sel = -1;
  String query = '';
  double focusX = 0, focusY = 0, focusZ = 0;
  double _fx = 0, _fy = 0, _fz = 0;

  // 手势基准




  static double hash01(String s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) {
      h ^= s.codeUnitAt(i);
      h = (h * 16777619) & 0xFFFFFFFF;
    }
    return ((h % 100000) / 100000);
  }

  void load(Map<String, dynamic> j) {
    final raw = (j['nodes'] as List?) ?? const [];
    nodes = [];
    for (final r in raw) {
      if (r is! Map) continue;
      final id = '${r['id'] ?? ''}';
      nodes.add(_N(
        id,
        '${r['c'] ?? ''}',
        '${r['t'] ?? 'fact'}',
        '${r['s'] ?? ''}',
        (r['a'] as num?)?.toDouble() ?? 0,
        (r['d'] as num?)?.toInt() ?? 0,
        (r['ts'] as num?)?.toInt() ?? 0,
      ));
    }
    edges = [];
    for (final e in ((j['edges'] as List?) ?? const [])) {
      if (e is! List || e.length < 3) continue;
      if (e[0] is! num || e[1] is! num || e[2] is! num) continue;
      edges.add([(e[0] as num), (e[1] as num), (e[2] as num)]);
    }
    var peak = 0.0;
    for (final e in edges) {
      final w = e[2].toDouble();
      if (w > peak) peak = w;
    }
    wMax = peak <= 0 ? 1.0 : peak;
    _layout();
  }

  double yOf(double r, String id) {
    // 薄盘：中心略厚（核球），外圈几乎贴平面
    final thick = 0.05 * (1 - math.min(1, r));
    return (hash01('${id}y') - 0.5) * thick * 2 * (0.5 + 0.5 * hash01('${id}yy'));
  }

  void _layout() {
    final n = nodes.length;
    if (n == 0) return;
    var maxD = 1;
    for (final e in nodes) {
      if (e.d > maxD) maxD = e.d;
    }
    for (final e in nodes) {
      e.impRaw = e.a * 0.62 + (e.d / maxD) * 0.38;
      if (!e.impRaw.isFinite) e.impRaw = 0;
    }
    final raw = nodes.map((e) => e.impRaw).toList()..sort();
    final lo = n > 1 ? raw[(raw.length * 0.05).floor()] : 0;
    final hi = n > 1 ? raw[(raw.length * 0.92).floor()] : 1;
    final span = math.max(1e-6, hi - lo);
    for (final e in nodes) {
      final t = math.max(0, (e.impRaw - lo) / span);
      e.imp = 1 - math.exp(-1.4 * t);
    }

    // 百分位排名：imp 分布极度偏斜，直接当半径会把 97% 的点挤到最外圈
    final order = List<int>.generate(n, (i) => i)
      ..sort((a, b) => nodes[a].imp.compareTo(nodes[b].imp));
    for (var i = 0; i < n; i++) {
      nodes[order[i]].rank = n > 1 ? i / (n - 1) : 0.5;
    }

    // 时间 → 角度：按天分桶，每天先给保底宽度，其余按点数分
    const day = 86400;
    const tau = 2 * math.pi;
    final dayCount = <int, int>{};
    var noTs = 0;
    for (final e in nodes) {
      if (e.ts > 0) {
        final dk = e.ts ~/ day;
        dayCount[dk] = (dayCount[dk] ?? 0) + 1;
      } else {
        noTs++;
      }
    }
    final dayList = dayCount.keys.toList()..sort();
    final days = dayList.isEmpty ? 1 : dayList.length;
    const floorRatio = 0.45;
    final baseW = tau * floorRatio / days;
    final restW = tau - baseW * days;
    final withTs = n - noTs;
    final angStart = <int, double>{};
    final angWidth = <int, double>{};
    var cum = 0.0;
    for (var i = dayList.length - 1; i >= 0; i--) {
      final dk = dayList[i];
      final w = baseW + restW * ((dayCount[dk] ?? 0) / math.max(1, withTs));
      angStart[dk] = cum;
      angWidth[dk] = w;
      cum += w;
    }
    final noStart = cum;
    final noWidth = baseW + restW * (noTs / math.max(1, withTs));

    for (final e in nodes) {
      final q = e.rank;
      var rT = 0.0;
      if (grid) {
        if (q >= 0.90) {
          rT = 0.24;
        } else if (q >= 0.55) {
          rT = 0.54;
        } else {
          rT = 0.90;
        }
        rT += (hash01('${e.id}gr') - 0.5) * 0.035;
      } else if (q >= 0.985) {
        rT = 0.02 + 0.09 * hash01('${e.id}core');
      } else {
        rT = 0.10 + 0.78 * math.pow(1 - q, 0.95);
        rT += (hash01('${e.id}r') - 0.5) * 0.06 * (0.35 + rT);
        if (rT < 0.07) rT = 0.07;
      }
      e.rT = rT.toDouble();

      final dk = e.ts > 0 ? (e.ts ~/ day) : -1;
      final aSt = dk >= 0 ? (angStart[dk] ?? 0) : noStart;
      final aWd = dk >= 0 ? (angWidth[dk] ?? tau / 4) : noWidth;
      final twist = 1.0 * math.log(0.20 + rT);
      if (q >= 0.985 && !grid) {
        e.angT = (hash01('${e.id}cap') - 0.5) * 0.9;
      } else {
        e.angT = aSt + aWd * hash01('${e.id}phi') + twist;
      }
      e.r = e.rT;
      e.ang = e.angT;
      e.x = math.cos(e.ang) * e.r;
      e.z = math.sin(e.ang) * e.r;
      e.y = yOf(e.r, e.id);
    }

    // 尘埃层：不承载语义，只让盘面有云的连续感
    dust = [];
    for (var i = 0; i < 900; i++) {
      final du = math.pow(hash01('dust$i') as num, 0.85).toDouble();
      final darm = (hash01('darm$i') > 0.5) ? 0.0 : math.pi;
      final dj = (hash01('dphi$i') - 0.5) * 1.6;
      final dtw = 2.15 * math.log(0.14 + du) * math.min(1, du * 3.2);
      final d = _Dust()
        ..x = math.cos(darm + dtw + dj) * du
        ..z = math.sin(darm + dtw + dj) * du
        ..y = (hash01('dy$i') - 0.5) * (0.10 + 0.30 * (1 - du)) * 2
        ..r = 0.30 + hash01('dr$i') * 0.55;
      dust.add(d);
    }

    adj = List<List<int>>.generate(n, (_) => <int>[]);
    for (final e in edges) {
      final u = e[0].toInt(), v = e[1].toInt();
      if (u >= 0 && u < n) adj[u].add(v);
      if (v >= 0 && v < n) adj[v].add(u);
    }
  }

  void regrid() {
    grid = !grid;
    final keepR = <String, double>{};
    for (final e in nodes) {
      keepR[e.id] = e.r;
    }
    _layout();
    for (final e in nodes) {
      final k = keepR[e.id];
      if (k != null) {
        e.r = k; // 切视图时从原位漂过去，不瞬跳
        e.x = math.cos(e.ang) * e.r;
        e.z = math.sin(e.ang) * e.r;
        e.y = yOf(e.r, e.id);
      }
    }
  }

  void spinStep() {
    if (spin && sel < 0) yaw += 0.0022 * k;
  }

  void resetCamera() {
    yaw = 0.55;
    pitch = -0.72;
    zoom = 1;
    px = 0;
    py = 0;
    focusX = 0;
    focusY = 0;
    focusZ = 0;
    sel = -1;
  }

  void focusTo(_N n) {
    focusX = n.x;
    focusY = n.y;
    focusZ = n.z;
  }

  // 手势基准：双指缩放从按下时的倍数起算
  double _startZoom = 1;

  void gestureStart(Offset p) {
    _startZoom = zoom;
  }

  void gestureUpdate(Offset focal, double scale, int pointers, Offset delta) {
    if (pointers >= 2) {
      // 捏合：锚点缩放 —— 捏住哪就放大哪
      final target = (_startZoom * scale).clamp(0.28, 9.0);
      px += delta.dx;
      py += delta.dy;
      final k = target / zoom;
      px = (focal.dx - (focal.dx - px) * k);
      py = (focal.dy - (focal.dy - py) * k);
      zoom = target;
      return;
    }
    yaw += delta.dx * 0.0062;
    pitch = (pitch + delta.dy * 0.0055).clamp(-1.45, 1.45);
  }

  void _relax() {
    final kl = grid ? 0.10 : 0.055;
    for (final e in nodes) {
      var da = e.angT - e.ang;
      if (da > math.pi) da -= 2 * math.pi;
      if (da < -math.pi) da += 2 * math.pi;
      final dr = e.rT - e.r;
      if (da.abs() < 2e-4 && dr.abs() < 2e-4) continue;
      e.ang += da * kl;
      e.r += dr * kl;
      e.x = math.cos(e.ang) * e.r;
      e.z = math.sin(e.ang) * e.r;
      e.y = yOf(e.r, e.id);
    }
  }

  /// 把 3D 位置投到屏幕。焦点偏移每帧插值，搜索跳过去时是滑过去的。
  void project(Size size) {
    final t = 0.14;
    _fx += (focusX - _fx) * t;
    _fy += (focusY - _fy) * t;
    _fz += (focusZ - _fz) * t;

    final cyw = math.cos(yaw), syw = math.sin(yaw);
    final cpt = math.cos(pitch), spt = math.sin(pitch);
    final cx = size.width / 2 + px;
    final cy = size.height / 2 + py;
    final r = math.min(size.width, size.height) * 0.88 * zoom / baseR;
    const focal = 6.0;

    for (final n in nodes) {
      final pxx = n.x - _fx, pyy = n.y - _fy, pzz = n.z - _fz;
      final x = pxx * cyw + pzz * syw;
      var z = -pxx * syw + pzz * cyw;
      final y = pyy * cpt - z * spt;
      z = pyy * spt + z * cpt;
      final persp = focal / (focal + z + 1.25);
      n.sx = cx + x * persp * r;
      n.sy = cy + y * persp * r;
      n.persp = persp;
      n.zr = z;
    }
    for (final d in dust) {
      final pxx = d.x - _fx, pyy = d.y - _fy, pzz = d.z - _fz;
      final x = pxx * cyw + pzz * syw;
      var z = -pxx * syw + pzz * cyw;
      final y = pyy * cpt - z * spt;
      z = pyy * spt + z * cpt;
      final persp = focal / (focal + z + 1.25);
      d.sx = cx + x * persp * r;
      d.sy = cy + y * persp * r;
      d.persp = persp;
      d.zr = z;
    }
  }

  double nodeRadius(_N n) {
    final core = math.pow(n.imp, 1.9).toDouble();
    return (0.75 + 3.0 * core) *
        n.persp *
        math.min(2.2, math.max(0.6, zoom * 0.85));
  }

  int pick(Offset p) {
    var best = -1;
    var bestD = 1e9;
    for (var i = 0; i < nodes.length; i++) {
      final n = nodes[i];
      var nc = nodeRadius(n);
      if (n.s == 'bot') nc *= 1.35;
      final rr = math.max(5.0, nc + 5);
      final dx = p.dx - n.sx, dy = p.dy - n.sy;
      final d2 = dx * dx + dy * dy;
      if (d2 < rr * rr && d2 < bestD) {
        bestD = d2;
        best = i;
      }
    }
    return best;
  }

  List<String> neighbours(_N n) {
    final i = nodes.indexOf(n);
    if (i < 0 || i >= adj.length) return const [];
    final out = <String>[];
    for (final j in adj[i].take(4)) {
      if (j < 0 || j >= nodes.length) continue;
      final label = nodes[j].c;
      if (label.isEmpty) continue;
      out.add(label.length > 18 ? '${label.substring(0, 18)}…' : label);
    }
    return out;
  }
}

// ---------------------------------------------------------------------------
// 绘制
// ---------------------------------------------------------------------------

class _NebulaPainter extends CustomPainter {
  _NebulaPainter(this.m, {required super.repaint});

  final _Nebula m;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    // 深空底：中心偏蓝、边缘压黑
    final bg = Paint()
      ..shader = ui.Gradient.radial(
        Offset(size.width / 2, size.height / 2),
        math.max(size.width, size.height) * 0.75,
        [
          const Color(0xFF121C36).withValues(alpha: 0.55),
          const Color(0xFF070B18).withValues(alpha: 0.50),
          const Color(0xFF020308).withValues(alpha: 0.92),
        ],
        const [0.0, 0.55, 1.0],
      );
    canvas.drawRect(rect, bg);

    // 星云雾：四团淡色，让黑底有层次
    _fog(canvas, size, 0.30, 0.46, 0.55, const Color(0xFF5A96FF), 0.055);
    _fog(canvas, size, 0.68, 0.56, 0.45, const Color(0xFF3CD2BE), 0.045);
    _fog(canvas, size, 0.52, 0.80, 0.40, const Color(0xFF966EDC), 0.040);
    _fog(canvas, size, 0.82, 0.30, 0.35, const Color(0xFFFFAA78), 0.035);

    m._relax();
    m.project(size);

    _drawEdges(canvas);
    _drawDust(canvas);
    _drawNodes(canvas, size);
  }

  void _fog(Canvas canvas, Size size, double fx, double fy, double fr,
      Color color, double alpha) {
    final c = Offset(fx * size.width, fy * size.height);
    final r = fr * math.max(size.width, size.height);
    canvas.drawCircle(
      c,
      r,
      Paint()
        ..shader = ui.Gradient.radial(c, r, [
          color.withValues(alpha: alpha),
          color.withValues(alpha: 0),
        ], const [0.0, 1.0]),
    );
  }

  void _drawEdges(Canvas canvas) {
    if (!m.showEdges || m.edges.isEmpty) {
      _drawSelectedEdges(canvas);
      return;
    }
    // 连线分三档：强联（被反复一起想起）、中联、弱联。
    // 以前一律 alpha 0.10 + 0.8px 单色，等于把整张网糊成一团雾；
    // 现在按「权重 × 透视远近」分成三段，各画各的亮度与线宽，
    // 近处的粗亮、远处的细暗，一层层退到星云深处，才看得出哪条连哪里。
    final strong = Path();
    final mid = Path();
    final faint = Path();
    // 权重是原始共现次数（0.25 起步、峰值 2.5），绝对阈值不能拍脑袋：
    // 按本图的峰值归一，取平方根拉开低段，再乘透视让远处的线自然变淡。
    final wMax = math.max(0.01, m.wMax);
    for (var i = 0; i < m.edges.length; i++) {
      final e = m.edges[i];
      final ai = e[0].toInt(), bi = e[1].toInt();
      if (ai < 0 || ai >= m.nodes.length || bi < 0 || bi >= m.nodes.length) {
        continue;
      }
      if (ai == m.sel || bi == m.sel) continue; // 选中点的连线单独画，避免被压暗
      final a = m.nodes[ai], b = m.nodes[bi];
      final t = math.sqrt((e[2].toDouble() / wMax).clamp(0.0, 1.0));
      final persp = (a.persp + b.persp) / 2;
      final lum = t * (0.30 + 0.70 * persp);
      if (lum < 0.06) continue;
      final path = lum > 0.52
          ? strong
          : (lum > 0.26 ? mid : faint);
      path.moveTo(a.sx, a.sy);
      path.lineTo(b.sx, b.sy);
    }
    // 弱联先铺底，强联压在最上面，视线自然落在有分量的关系上
    // 点选某个节点后，整张网主动退到背景：她要的那几条线才是主角
    final dim = m.sel >= 0 && m.sel < m.nodes.length ? 0.38 : 1.0;
    // 放大看的时候线也跟着变粗，不然捏到 3 倍还是 1px 的头发丝
    final zw = math.max(0.75, math.min(2.2, m.zoom * 0.9));
    void stroke(Path p, Color color, double alpha, double width) {
      canvas.drawPath(
        p,
        Paint()
          ..color = color.withValues(alpha: alpha * dim)
          ..strokeWidth = width * zw
          ..style = PaintingStyle.stroke,
      );
    }

    stroke(faint, const Color(0xFF6FA6F2), 0.09, 0.6);
    stroke(mid, const Color(0xFF7EB4FF), 0.20, 0.95);
    // 强联加一层极淡的晕，看起来是「发光的细丝」而不是铅笔道子
    stroke(strong, const Color(0xFF9CC8FF), 0.09, 3.2);
    stroke(strong, const Color(0xFFBFDFFF), 0.55, 1.3);
    _drawSelectedEdges(canvas);
  }

  void _drawSelectedEdges(Canvas canvas) {
    if (m.sel < 0 || m.sel >= m.adj.length) return;
    final n = m.nodes[m.sel];
    final path = Path();
    final path2 = Path();
    for (final j in m.adj[m.sel]) {
      if (j < 0 || j >= m.nodes.length) continue;
      final b = m.nodes[j];
      // 连到「她」那边的线用她的颜色，连通「事件」用事件色——一眼看出这条关系通向什么
      final target = (b.s == 'bot' || b.t == 'anchor') ? path2 : path;
      target.moveTo(n.sx, n.sy);
      target.lineTo(b.sx, b.sy);
    }
    canvas.drawPath(
      path,
      Paint()
        ..color = const Color(0xFF9CC8FF).withValues(alpha: 0.55)
        ..strokeWidth = 1.3
        ..style = PaintingStyle.stroke,
    );
    canvas.drawPath(
      path2,
      Paint()
        ..color = const Color(0xFF8CFFE0).withValues(alpha: 0.7)
        ..strokeWidth = 1.6
        ..style = PaintingStyle.stroke,
    );
  }

  void _drawDust(Canvas canvas) {
    // 全部尘埃同一个淡色：一次 fill 就够，逐点设色是自找卡顿
    final path = Path();
    for (final d in m.dust) {
      final rr = math.max(0.3, d.r * math.max(0.3, d.persp) *
          math.min(2.0, m.zoom * 0.8));
      path.addOval(Rect.fromCircle(center: Offset(d.sx, d.sy), radius: rr));
    }
    canvas.drawPath(
      path,
      Paint()..color = const Color(0xFF96BEFF).withValues(alpha: 0.10),
    );
  }

  void _drawNodes(Canvas canvas, Size size) {
    final ql = m.query.toLowerCase();
    final order = List<int>.generate(m.nodes.length, (i) => i)
      ..sort((a, b) => m.nodes[b].zr.compareTo(m.nodes[a].zr));

    final glow = Paint()..maskFilter = const MaskFilter.blur(BlurStyle.normal, 3);
    final dot = Paint();

    for (final i in order) {
      final n = m.nodes[i];
      final rgb = _rgb(n);
      final core = math.pow(n.imp, 1.9).toDouble();
      final far = math.min(1.0, (n.rT == 0 ? n.r : n.rT) / 0.88);
      final isDust = n.imp < 0.34;
      final hit = ql.isNotEmpty && n.c.toLowerCase().contains(ql);
      final isSel = i == m.sel;

      var lum = isDust
          ? (0.19 - 0.13 * far) * math.max(0.45, n.persp)
          : (0.30 + 0.70 * core) * math.max(0.34, n.persp);
      if (hit) lum = math.min(1.0, lum + 0.35);

      var r = m.nodeRadius(n);
      if (isDust) r = math.max(r, (1.0 + 1.7 * (1 - far)) * math.max(0.5, n.persp));
      if (n.s == 'bot') r *= 1.35;
      if (isSel) r *= 1.45;

      final off = Offset(n.sx, n.sy);
      if (off.dx < -40 || off.dy < -40 || off.dx > size.width + 40 ||
          off.dy > size.height + 40) {
        continue;
      }

      if (core > 0.55 || isSel || n.s == 'bot') {
        // 光晕收一点：2.6 倍半径 + 0.26 透明度会把旁边的连线整段吃掉，
        // 收成 2.2 倍 / 0.18 之后点还是亮的，线也留得住。
        glow.color = rgb.withValues(alpha: 0.18 * lum);
        canvas.drawCircle(off, r * 2.2, glow);
      }

      dot.color = rgb.withValues(alpha: (0.20 + 0.80 * lum).clamp(0.05, 1.0));
      canvas.drawCircle(off, math.max(0.8, r), dot);

      if (isSel) {
        canvas.drawCircle(
          off,
          r + 6,
          Paint()
            ..color = const Color(0xFFFFFFFF).withValues(alpha: 0.55)
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.2,
        );
      }
    }
  }

  Color _rgb(_N n) {
    if (n.s == 'bot') return const Color(0xFFECF8FF);
    if (n.s.isEmpty) return const Color(0xFF687694);
    switch (n.t) {
      case 'event':
        return const Color(0xFFFFD479);
      case 'anchor':
        return const Color(0xFFA8FFCF);
      case 'emotion':
        return const Color(0xFFFF9AA8);
      default:
        return const Color(0xFF7FD7FF);
    }
  }

  @override
  bool shouldRepaint(covariant _NebulaPainter old) => true;
}

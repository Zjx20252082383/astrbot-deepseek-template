import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show rootBundle;

/// 鲸鱼娘环视：36 张真画帧，一格 10°，**硬切**（不交叉淡化）。
///
/// 为什么不插值/不做淡入淡出：鑫鑫明确说糊和叠影都不能接受，
/// 逐格硬切 + 跟手拖动的手感才对（一帧 = 10° = 拖动 16px）。
class WhaleTurnAtlas {
  const WhaleTurnAtlas._();

  /// 0°、10°……350°，共 36 帧（200°–350° 为镜像补齐）。
  static const int frames = 36;
  static const double stepDeg = 10;

  /// 单帧比例：720 × 1080
  static const double frameAspect = 720 / 1080;

  /// 拖动多少像素走一帧
  static const double pxPerFrame = 16;

  static String path(int i) {
    final k = i % frames;
    final n = (k < 0 ? k + frames : k) + 1;
    return 'assets/turn/f${n.toString().padLeft(2, '0')}.webp';
  }
}

/// 小缓存：36 张全解码会吃掉几十 MB，这里只留最近 10 张。
class _FrameStore {
  _FrameStore._();

  static final Map<int, ui.Image> _cache = {};
  static final Map<int, Future<ui.Image?>> _pending = {};
  static const int _keep = 10;

  static ui.Image? peek(int i) => _cache[i % WhaleTurnAtlas.frames];

  static Future<ui.Image?> load(int i) {
    final k = i % WhaleTurnAtlas.frames;
    final hit = _cache[k];
    if (hit != null) return Future.value(hit);
    final pending = _pending[k];
    if (pending != null) return pending;
    final f = _decode(k);
    _pending[k] = f;
    return f;
  }

  static Future<ui.Image?> _decode(int k) async {
    try {
      final data = await rootBundle.load(WhaleTurnAtlas.path(k));
      final codec = await ui.instantiateImageCodec(data.buffer.asUint8List());
      final frame = await codec.getNextFrame();
      codec.dispose();
      _cache[k] = frame.image;
      _trim(k);
      return frame.image;
    } catch (_) {
      return null;
    } finally {
      _pending.remove(k);
    }
  }

  static int _dist(int a, int c) {
    final d = (a - c).abs();
    return d > WhaleTurnAtlas.frames ~/ 2 ? WhaleTurnAtlas.frames - d : d;
  }

  static void _trim(int center) {
    if (_cache.length <= _keep) return;
    final keys = _cache.keys.toList()
      ..sort((a, b) => _dist(a, center).compareTo(_dist(b, center)));
    for (final k in keys.skip(_keep)) {
      _cache.remove(k)?.dispose();
    }
  }
}

/// 36 帧硬切转盘。
class WhaleTurn extends StatefulWidget {
  const WhaleTurn({
    super.key,
    required this.size,
    this.autoSpin = true,
    this.onFrame,
    this.bob = true,
  });

  /// 宽度（高度按 [WhaleTurnAtlas.frameAspect] 换算）
  final double size;
  final bool autoSpin;
  final ValueChanged<int>? onFrame;
  final bool bob;

  @override
  State<WhaleTurn> createState() => _WhaleTurnState();
}

class _WhaleTurnState extends State<WhaleTurn>
    with SingleTickerProviderStateMixin {
  int _frame = 0;
  double _dragCarry = 0;
  bool _dragging = false;
  ui.Image? _image;
  Timer? _spinTimer;
  Timer? _resumeTimer;
  late final AnimationController _bob;

  @override
  void initState() {
    super.initState();
    _bob = AnimationController(
      vsync: this,
      duration: const Duration(seconds: 6),
    )..repeat();
    _image = _FrameStore.peek(0);
    _show(0);
    _syncSpin();
  }

  @override
  void didUpdateWidget(covariant WhaleTurn oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.autoSpin != widget.autoSpin) _syncSpin();
  }

  @override
  void dispose() {
    _spinTimer?.cancel();
    _resumeTimer?.cancel();
    _bob.dispose();
    super.dispose();
  }

  void _syncSpin() {
    _spinTimer?.cancel();
    _spinTimer = null;
    if (!widget.autoSpin) return;
    // 一格一站，慢速逐格转：36 帧一圈 ≈ 17 秒
    _spinTimer = Timer.periodic(const Duration(milliseconds: 470), (_) {
      if (!mounted || _dragging) return;
      _show(_frame + 1);
    });
  }

  void _show(int frame) {
    final k = frame % WhaleTurnAtlas.frames;
    final normalized = k < 0 ? k + WhaleTurnAtlas.frames : k;
    final cached = _FrameStore.peek(normalized);
    if (cached != null) {
      if (mounted) setState(() => _image = cached);
    }
    if (normalized != _frame || cached == null) {
      _FrameStore.load(normalized).then((img) {
        if (!mounted || img == null) return;
        // 加载回来时如果已经不是当前帧就别覆盖（拖动一快会有迟到的帧）
        if (normalized != _frame) return;
        setState(() => _image = img);
      });
    }
    if (normalized != _frame) {
      _frame = normalized;
      widget.onFrame?.call(_frame);
      if (mounted) setState(() {});
    }
    // 预取前后各两帧，保证跟手不卡
    for (final d in const [1, -1, 2, -2]) {
      _FrameStore.load(_frame + d);
    }
  }

  void _onDragStart(DragStartDetails _) {
    _dragging = true;
    _dragCarry = 0;
    _resumeTimer?.cancel();
  }

  void _onDragUpdate(DragUpdateDetails d) {
    _dragCarry += d.delta.dx;
    final step = (_dragCarry / WhaleTurnAtlas.pxPerFrame).truncate();
    if (step != 0) {
      _dragCarry -= step * WhaleTurnAtlas.pxPerFrame;
      _show(_frame - step); // 往右拖 = 往左转
    }
  }

  void _onDragEnd(DragEndDetails _) {
    _dragging = false;
    _dragCarry = 0;
    if (!widget.autoSpin) return;
    _resumeTimer?.cancel();
    _resumeTimer = Timer(const Duration(milliseconds: 900), () {
      if (mounted && !_dragging) _syncSpin();
    });
  }

  @override
  Widget build(BuildContext context) {
    final h = widget.size / WhaleTurnAtlas.frameAspect;
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onHorizontalDragStart: _onDragStart,
      onHorizontalDragUpdate: _onDragUpdate,
      onHorizontalDragEnd: _onDragEnd,
      child: SizedBox(
        width: widget.size,
        height: h,
        child: AnimatedBuilder(
          animation: _bob,
          builder: (context, _) {
            final dy = widget.bob
                ? math.sin(_bob.value * math.pi * 2) * 5.0
                : 0.0;
            return CustomPaint(
              painter: _TurnPainter(_image, dy),
              size: Size(widget.size, h),
            );
          },
        ),
      ),
    );
  }
}

class _TurnPainter extends CustomPainter {
  _TurnPainter(this.image, this.dy);

  final ui.Image? image;
  final double dy;

  @override
  void paint(Canvas canvas, Size size) {
    final img = image;
    if (img == null) return;
    final src = Rect.fromLTWH(
        0, 0, img.width.toDouble(), img.height.toDouble());
    final dst = Rect.fromLTWH(0, dy, size.width, size.height);
    canvas.drawImageRect(
      img,
      src,
      dst,
      Paint()
        ..filterQuality = FilterQuality.medium
        ..isAntiAlias = true,
    );
  }

  @override
  bool shouldRepaint(covariant _TurnPainter old) =>
      old.image != image || old.dy != dy;
}

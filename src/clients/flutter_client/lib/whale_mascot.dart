import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart' show Ticker;
import 'package:flutter/services.dart' show rootBundle;

/// 鲸鱼娘 3D 转盘素材：30 帧、6 列 × 5 行图集（WebP，带透明通道）。
///
/// 图集由一段 360° 环绕视频逐帧抠图后打包而成，单格 416×420。
class WhaleAtlas {
  const WhaleAtlas._();

  static const String asset = 'assets/whale/whale_atlas.webp';
  static const int cols = 6;
  static const int rows = 5;
  static const int frames = 30;

  /// 单格 416×420，宽高比约 0.99。
  static const double frameAspect = 416 / 420;

  /// 图集实际像素尺寸，用于解码时按比例缩放。
  static const int atlasWidth = 2496;
  static const int atlasHeight = 2100;

  /// 解码分辨率系数：0.6 时图集约 1498×1260，单格 250×252，手机上足够清晰。
  static const double decodeScale = 0.85;

  static Future<ui.Image> load() async {
    final data = await rootBundle.load(asset);
    final codec = await ui.instantiateImageCodec(
      data.buffer.asUint8List(),
      targetWidth: (atlasWidth * decodeScale).round(),
    );
    final frame = await codec.getNextFrame();
    return frame.image;
  }
}

/// 可拖拽 360° 旋转的「DeepSeek 鲸鱼娘」——3D 转盘序列帧 + 帧间交叉淡化 + 呼吸浮动。
class WhaleMascot extends StatefulWidget {
  const WhaleMascot({
    super.key,
    this.size = 300,
    this.autoSpin = true,
    this.spinSpeed = 1.0,
    this.onFrame,
  });

  final double size;
  final bool autoSpin;

  /// 自动旋转倍速，1.0 ≈ 24 秒转一圈。
  final double spinSpeed;

  /// 当前帧回调（0..frames-1），便于外部做字幕/提示联动。
  final ValueChanged<int>? onFrame;

  @override
  State<WhaleMascot> createState() => _WhaleMascotState();
}

class _WhaleMascotState extends State<WhaleMascot>
    with SingleTickerProviderStateMixin {
  ui.Image? _atlas;
  Object? _error;

  late final Ticker _ticker;
  Duration _last = Duration.zero;

  /// 归一化角度 0..1，1 表示一整圈。
  double _angle = 0.0;
  double _velocity = 0.0; // 每秒圈数（拖拽惯性）
  double _bob = 0.0;
  bool _dragging = false;
  double _idle = 0.0; // 松手后的计时，超过阈值恢复自转
  int _frame = 0;

  @override
  void initState() {
    super.initState();
    _load();
    _ticker = createTicker(_onTick)..start();
  }

  Future<void> _load() async {
    try {
      final img = await WhaleAtlas.load();
      if (!mounted) return;
      setState(() => _atlas = img);
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  @override
  void dispose() {
    _ticker.dispose();
    super.dispose();
  }

  double get _h => widget.size / WhaleAtlas.frameAspect;

  void _onTick(Duration elapsed) {
    final dt = (elapsed - _last).inMicroseconds / 1e6;
    _last = elapsed;
    if (dt <= 0 || dt > 0.25) return; // 后台回来时别跳帧

    var angle = _angle;
    var vel = _velocity;
    var bob = _bob;
    var idle = _idle;

    if (_dragging) {
      idle = 0;
    } else {
      idle += dt;
      // 惯性先衰减，再交还自动旋转
      vel *= math.pow(0.10, dt).toDouble();
      if (vel.abs() < 0.002) vel = 0;
      if (idle > 0.8 && widget.autoSpin) {
        final ease = math.min(1.0, (idle - 0.8) / 0.6);
        angle += (1 / 24.0) * widget.spinSpeed * dt * ease;
      }
    }
    angle += vel * dt;
    bob += dt;
    final frame = ((angle - angle.floor()) * WhaleAtlas.frames).floor() %
        WhaleAtlas.frames;

    _angle = angle - angle.floor();
    _velocity = vel;
    _bob = bob;
    _idle = idle;
    if (frame != _frame) {
      _frame = frame;
      widget.onFrame?.call(frame);
    }
    if (mounted) setState(() {});
  }

  void _onPanStart(DragStartDetails d) {
    setState(() {
      _dragging = true;
      _velocity = 0;
    });
  }

  void _onPanUpdate(DragUpdateDetails d) {
    // 横向拖过 1.2 个自身宽度 ≈ 转一圈
    final w = widget.size <= 0 ? 300.0 : widget.size;
    setState(() {
      _angle = _angle - d.delta.dx / (w * 1.2);
      _angle -= _angle.floor();
      _velocity = -d.delta.dx / (w * 1.2) * 30;
    });
  }

  void _onPanEnd(DragEndDetails d) {
    setState(() => _dragging = false);
  }

  @override
  Widget build(BuildContext context) {
    Widget child;
    if (_atlas != null) {
      child = CustomPaint(
        size: Size(widget.size, _h),
        painter: _WhalePainter(
          atlas: _atlas!,
          pos: _angle * WhaleAtlas.frames,
          bob: _bob,
        ),
      );
    } else if (_error != null) {
      child = SizedBox(
        width: widget.size,
        height: _h,
        child: Center(
          child: Text(
            '立绘加载失败：$_error',
            style: const TextStyle(color: Colors.white70, fontSize: 12),
            textAlign: TextAlign.center,
          ),
        ),
      );
    } else {
      child = SizedBox(
        width: widget.size,
        height: _h,
        child: const Center(
          child: SizedBox(
            width: 22,
            height: 22,
            child: CircularProgressIndicator(strokeWidth: 2),
          ),
        ),
      );
    }

    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onPanStart: _onPanStart,
      onPanUpdate: _onPanUpdate,
      onPanEnd: _onPanEnd,
      child: child,
    );
  }
}

class _WhalePainter extends CustomPainter {
  _WhalePainter({required this.atlas, required this.pos, required this.bob});

  final ui.Image atlas;

  /// 连续帧位置 0..frames，整数部分是当前帧，小数部分用于交叉淡化。
  final double pos;
  final double bob;

  void _drawFrame(Canvas canvas, Size size, int index, double alpha) {
    final fw = atlas.width / WhaleAtlas.cols;
    final fh = atlas.height / WhaleAtlas.rows;
    final col = index % WhaleAtlas.cols;
    final row = index ~/ WhaleAtlas.cols;
    final src = Rect.fromLTWH(col * fw, row * fh, fw, fh);

    final scale = math.min(size.width / fw, size.height / fh);
    final w = fw * scale;
    final h = fh * scale;
    final lift = math.sin(bob * (math.pi / 4)) * (h * 0.012);
    final dst = Rect.fromLTWH(
      (size.width - w) / 2,
      (size.height - h) / 2 + lift,
      w,
      h,
    );

    canvas.drawImageRect(
      atlas,
      src,
      dst,
      Paint()
        ..filterQuality = FilterQuality.medium
        ..color = Color.fromRGBO(255, 255, 255, alpha),
    );
  }

  @override
  void paint(Canvas canvas, Size size) {
    const n = WhaleAtlas.frames;
    final base = pos.floor();
    final t = pos - base;
    final i0 = base % n;
    final i1 = (base + 1) % n;
    if (t < 0.02) {
      _drawFrame(canvas, size, i0, 1.0);
    } else {
      // 两帧等权叠加，靠 30 帧 × 交叉淡化把 12° 的步进抹平
      _drawFrame(canvas, size, i0, 1.0);
      _drawFrame(canvas, size, i1, t.clamp(0.0, 1.0));
    }
  }

  @override
  bool shouldRepaint(covariant _WhalePainter old) =>
      old.pos != pos || old.bob != bob || old.atlas != atlas;
}

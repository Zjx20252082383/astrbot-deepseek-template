import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'whale_turn.dart';

/// 「鲸鱼娘」3D 展示页：36 帧真画转盘（一格 10°，硬切）+ 拖拽跟手 + 空闲逐格自转。
class Whale3DPage extends StatefulWidget {
  const Whale3DPage({super.key});

  @override
  State<Whale3DPage> createState() => _Whale3DPageState();
}

class _Whale3DPageState extends State<Whale3DPage> {
  bool _autoSpin = true;
  int _frame = 0;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF050B1A),
      appBar: AppBar(
        title: const Text('鲸鱼娘 · 3D'),
        backgroundColor: const Color(0xFF0A1430),
        foregroundColor: const Color(0xFFCFE3FF),
        elevation: 0,
        actions: [
          IconButton(
            tooltip: _autoSpin ? '停止自转' : '开始自转',
            onPressed: () => setState(() => _autoSpin = !_autoSpin),
            icon: Icon(
              _autoSpin ? Icons.pause_circle_outline : Icons.play_circle_outline,
              color: const Color(0xFF7FB2FF),
            ),
          ),
        ],
      ),
      body: LayoutBuilder(
        builder: (context, box) {
          final h = math.min(
              box.maxWidth / WhaleTurnAtlas.frameAspect, box.maxHeight * 0.72);
          final w = h * WhaleTurnAtlas.frameAspect;
          return Stack(
            fit: StackFit.expand,
            children: [
              const _OceanBackdrop(),
              Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  WhaleTurn(
                    size: w,
                    autoSpin: _autoSpin,
                    onFrame: (f) {
                      if (f != _frame) setState(() => _frame = f);
                    },
                  ),
                  const SizedBox(height: 18),
                  Text(
                    '按住左右拖动 · 转一圈看背面',
                    style: TextStyle(
                      color: Colors.white.withValues(alpha: 0.55),
                      fontSize: 12.5,
                      letterSpacing: 0.6,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    '${(_frame * WhaleTurnAtlas.stepDeg).round()}° · 第 ${_frame + 1} / ${WhaleTurnAtlas.frames} 帧',
                    style: TextStyle(
                      color: const Color(0xFF6E9BE0).withValues(alpha: 0.8),
                      fontSize: 11,
                    ),
                  ),
                ],
              ),
            ],
          );
        },
      ),
    );
  }
}

/// 深蓝海面背景：径向光晕 + 底部水波弧线。
class _OceanBackdrop extends StatelessWidget {
  const _OceanBackdrop();

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: const BoxDecoration(
        gradient: RadialGradient(
          center: Alignment(0, -0.15),
          radius: 0.95,
          colors: [
            Color(0xFF183C7A),
            Color(0xFF0B1B3C),
            Color(0xFF050B1A),
          ],
          stops: [0.0, 0.55, 1.0],
        ),
      ),
      child: CustomPaint(painter: _WavePainter()),
    );
  }
}

class _WavePainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final p = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2;
    for (var i = 0; i < 3; i++) {
      p.color = const Color(0xFF4F8BD8).withValues(alpha: 0.10 - i * 0.025);
      final path = Path();
      final baseY = size.height * (0.82 + i * 0.05);
      for (var x = 0.0; x <= size.width; x += 8) {
        final y = baseY + math.sin(x / size.width * math.pi * 3 + i) * (7 + i * 4);
        if (x == 0) {
          path.moveTo(x, y);
        } else {
          path.lineTo(x, y);
        }
      }
      canvas.drawPath(path, p);
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

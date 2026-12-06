import 'dart:async';

import 'package:flutter/material.dart';

/// 原生开屏：全屏立绘 + 淡入上浮，约 1.2 秒后让出主界面。
///
/// 为什么要有这一层：原来那张开屏图是网页版「识海心智观测台」自带的
/// `#splash`，观测台改成全原生页之后 App 不再加载那个 HTML，图就跟着没了；
/// 安卓原生启动背景又是 Flutter 模板的白底。这里把它接回来。
class SplashGate extends StatefulWidget {
  const SplashGate({super.key, required this.child});

  final Widget child;

  @override
  State<SplashGate> createState() => _SplashGateState();
}

class _SplashGateState extends State<SplashGate>
    with SingleTickerProviderStateMixin {
  late final AnimationController _fade = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 320),
    value: 1,
  );
  Timer? _hold;
  bool _gone = false;

  @override
  void initState() {
    super.initState();
    // 立绘自己有 1.1 秒的入场上浮，等它站稳再淡出，总时长约 1.5 秒。
    _hold = Timer(const Duration(milliseconds: 1150), () {
      if (!mounted) return;
      _fade.reverse().whenComplete(() {
        if (mounted) setState(() => _gone = true);
      });
    });
  }

  @override
  void dispose() {
    _hold?.cancel();
    _fade.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Stack(
      children: [
        widget.child,
        if (!_gone)
          FadeTransition(
            opacity: _fade,
            child: const _SplashArt(),
          ),
      ],
    );
  }
}

class _SplashArt extends StatelessWidget {
  const _SplashArt();

  @override
  Widget build(BuildContext context) {
    return SizedBox.expand(
      child: ColoredBox(
        color: const Color(0xFFF4F6FD),
        child: Stack(
          fit: StackFit.expand,
          children: [
            // 背景一层很淡的冰蓝光，免得纯白底上立绘浮着发飘
            const DecoratedBox(
              decoration: BoxDecoration(
                gradient: RadialGradient(
                  center: Alignment(0, -0.35),
                  radius: 0.95,
                  colors: [Color(0xFFE7EEFF), Color(0xFFF4F6FD)],
                ),
              ),
            ),
            TweenAnimationBuilder<double>(
              tween: Tween(begin: 0, end: 1),
              duration: const Duration(milliseconds: 1100),
              curve: Curves.easeOutCubic,
              builder: (context, t, child) => Opacity(
                opacity: t,
                child: Transform.translate(
                  offset: Offset(0, 26 * (1 - t)),
                  child: Transform.scale(scale: 0.95 + 0.05 * t, child: child),
                ),
              ),
              child: Image.asset(
                'assets/ocean_maiden.jpg',
                fit: BoxFit.contain,
                alignment: Alignment.center,
              ),
            ),
            const Positioned(
              left: 0,
              right: 0,
              bottom: 42,
              child: Text(
                '识 海',
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 13,
                  letterSpacing: 8,
                  color: Color(0xFF7D93C6),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'ui.dart';

/// 观测台顶上那块「现在」。
///
/// 原来的观测台只有一串入口标题，点进去才知道她此刻什么样；这一块把
/// 最关键的四样直接摆在明面上：表达意愿 u 与门槛 θ、过没过闸、眼下在憋
/// 什么、主导情绪是哪一维、上一次主动开口是什么时候。数字来自 /api/state，
/// 和「心智总览」同一份。
class NowCard extends StatefulWidget {
  const NowCard({super.key, required this.base, this.onOpen});

  final String base;
  final VoidCallback? onOpen;

  @override
  State<NowCard> createState() => _NowCardState();
}

class _NowCardState extends State<NowCard> {
  Map<String, dynamic> _st = const {};
  String? _err;
  bool _ok = false;
  Timer? _timer;

  static const _moods = {
    'happy': '开心',
    'sad': '难过',
    'angry': '生气',
    'fear': '害怕',
    'love': '依恋',
    'surprise': '惊讶',
  };

  @override
  void initState() {
    super.initState();
    _pull();
    _timer = Timer.periodic(const Duration(seconds: 5), (_) => _pull());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  static Map<String, dynamic> _map(Object? v) =>
      (v as Map?)?.map((k, x) => MapEntry('$k', x)) ?? const {};

  static double _num(Object? v, [double fallback = 0]) {
    if (v is num) return v.toDouble();
    return double.tryParse('${v ?? ''}') ?? fallback;
  }

  Future<void> _pull() async {
    try {
      final j = await apiGet(
        widget.base,
        '/api/state',
        timeout: const Duration(seconds: 8),
      );
      final st = _map(_map(j['payload'])['state']);
      if (!mounted) return;
      setState(() {
        _st = st;
        _ok = st.isNotEmpty;
        _err = _ok ? null : '插件没给状态（payload.state 是空的）';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _err = '$e');
    }
  }

  String _clock(double ts) {
    if (ts <= 0) return '';
    final t = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round())
        .toLocal();
    String p(int n) => n < 10 ? '0$n' : '$n';
    return '${p(t.month)}-${p(t.day)} ${p(t.hour)}:${p(t.minute)}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final u = _num(_st['urge']);
    final th = _map(_st['theta']);
    final gate = _map(_st['gate']);
    final line = _num(
      gate['line'],
      _num(_st['threshold_effective'], _num(th['fire_threshold'], 2.1)),
    );
    final over = u >= line && line > 0;

    final pending = _map(_st['fire_pending']);
    final reason = '${pending['reason'] ?? ''}'.trim();
    final now = DateTime.now().millisecondsSinceEpoch / 1000;
    final suppressLeft = _num(_st['suppress_until']) - now;

    final e = _map(_st['e']);
    final moods = _moods.keys.map((k) => MapEntry(k, _num(e[k]))).toList()
      ..sort((a, b) => b.value.compareTo(a.value));
    final top = moods.where((m) => m.value > 0.01).take(3).toList();
    final dom = moods.isEmpty ? '' : (_moods[moods.first.key] ?? '');

    final ego = _map(_st['last_ego']);
    final egoTs = _num(ego['ts']);
    final egoBranch = '${ego['branch'] ?? ''}'.trim();

    return Container(
      padding: const EdgeInsets.fromLTRB(14, 10, 10, 14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFDCE5F7)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Text(
                '现在',
                style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
              ),
              const SizedBox(width: 8),
              if (_ok)
                _chip(
                  over ? '已过闸' : '还憋着',
                  over ? const Color(0xFF3E9E6A) : const Color(0xFFD9822B),
                ),
              const Spacer(),
              if (widget.onOpen != null)
                TextButton(onPressed: widget.onOpen, child: const Text('看全貌')),
            ],
          ),
          if (_err != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                _err!,
                style: TextStyle(fontSize: 12.5, color: theme.hintColor),
              ),
            )
          else ...[
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '表达意愿 u = ${u.toStringAsFixed(2)}　门槛 θ = ${line.toStringAsFixed(2)}',
                style: const TextStyle(
                  fontSize: 14.5,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(
                over
                    ? '够线了，下一个开口窗口就会主动说话'
                    : '差 ${(line - u).toStringAsFixed(2)}，没到线就先憋着',
                style: TextStyle(fontSize: 12, color: theme.hintColor),
              ),
            ),
            if (reason.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '眼前卡在：$reason',
                  style: const TextStyle(
                    fontSize: 12,
                    color: Color(0xFFD9822B),
                  ),
                ),
              ),
            if (suppressLeft > 0)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '刚被她自己按住，还有 ${(suppressLeft / 60).ceil()} 分钟',
                  style: const TextStyle(
                    fontSize: 12,
                    color: Color(0xFFD9822B),
                  ),
                ),
              ),
            if (top.isNotEmpty) ...[
              const SizedBox(height: 10),
              Row(
                children: [
                  Text(
                    '主导情绪 ${dom.isEmpty ? '—' : dom}',
                    style: const TextStyle(fontSize: 12.5, color: kDim),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: top
                          .map(
                            (m) => _chip(
                              '${_moods[m.key]} ${m.value.toStringAsFixed(2)}',
                              kIce,
                            ),
                          )
                          .toList(),
                    ),
                  ),
                ],
              ),
            ],
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                egoTs > 0
                    ? '上一次主动开口：${_clock(egoTs)}${egoBranch.isEmpty ? '' : '（$egoBranch）'}'
                    : '还没有主动开口的记录',
                style: const TextStyle(fontSize: 11.5, color: kDim),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _chip(String text, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(7),
      ),
      child: Text(text, style: TextStyle(fontSize: 11.5, color: color)),
    );
  }
}

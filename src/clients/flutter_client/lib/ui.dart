import 'package:flutter/material.dart';

/// 原生页共用的小零件：白卡片分区 + 只读说明行 + 小徽标。
/// 视觉和观测台、聊天页保持一致：浅底、冰蓝、圆角 16。
const kIce = Color(0xFF4F7FD6);
const kCyan = Color(0xFF2FA89E);
const kWarn = Color(0xFFD9843F);
const kDim = Color(0xFF7D8DB8);

Widget sectionCard(String title, List<Widget> children, {String? trailing}) {
  final label = trailing;
  return Card(
    elevation: 0,
    margin: const EdgeInsets.only(bottom: 12),
    color: Colors.white,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(16),
      side: BorderSide(color: Colors.black.withValues(alpha: 0.06)),
    ),
    child: Padding(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  title.toUpperCase(),
                  style: const TextStyle(
                    fontSize: 11,
                    letterSpacing: 1.4,
                    fontWeight: FontWeight.w600,
                    color: kIce,
                  ),
                ),
              ),
              if (label != null) badge(label),
            ],
          ),
          const SizedBox(height: 10),
          ...children,
        ],
      ),
    ),
  );
}

Widget badge(String text, {Color color = kIce}) {
  return Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
    decoration: BoxDecoration(
      color: color.withValues(alpha: 0.12),
      borderRadius: BorderRadius.circular(999),
      border: Border.all(color: color.withValues(alpha: 0.32)),
    ),
    child: Text(text, style: TextStyle(fontSize: 11, color: color)),
  );
}

/// 只读的一行：左边标题+说明，右边状态徽标。
Widget infoRow(String title, String desc, {String? value, Color? valueColor}) {
  return Padding(
    padding: const EdgeInsets.only(bottom: 10),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: const TextStyle(fontSize: 13.5)),
              const SizedBox(height: 2),
              Text(desc,
                  style: const TextStyle(fontSize: 11.5, height: 1.45, color: kDim)),
            ],
          ),
        ),
        if (value != null) ...[
          const SizedBox(width: 8),
          badge(value, color: valueColor ?? kCyan),
        ],
      ],
    ),
  );
}

/// 带说明的滑杆行：名字、说明、当前值。
class ParamSlider extends StatelessWidget {
  const ParamSlider({
    super.key,
    required this.title,
    required this.desc,
    required this.value,
    required this.min,
    required this.max,
    this.divisions,
    this.enabled = true,
    required this.onChanged,
    required this.onDone,
  });

  final String title;
  final String desc;
  final double value;
  final double min;
  final double max;
  final int? divisions;
  final bool enabled;
  final ValueChanged<double> onChanged;
  final ValueChanged<double> onDone;

  @override
  Widget build(BuildContext context) {
    final v = value.clamp(min, max);
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(child: Text(title, style: const TextStyle(fontSize: 13.5))),
              Text(v.toStringAsFixed(2),
                  style: const TextStyle(
                      fontFamily: 'monospace', fontSize: 12.5, color: kIce)),
            ],
          ),
          if (desc.isNotEmpty)
            Text(desc,
                style: const TextStyle(fontSize: 11, height: 1.4, color: kDim)),
          Slider(
            value: v,
            min: min,
            max: max,
            divisions: divisions,
            activeColor: kIce,
            onChanged: enabled ? onChanged : null,
            onChangeEnd: enabled ? onDone : null,
          ),
        ],
      ),
    );
  }
}

String prettyTime(String? iso) {
  if (iso == null || iso.isEmpty) return '—';
  final d = DateTime.tryParse(iso);
  if (d == null) return iso;
  final l = d.toLocal();
  String p(int n) => n < 10 ? '0$n' : '$n';
  final now = DateTime.now();
  final sameYear = l.year == now.year;
  final head = sameYear ? '${p(l.month)}-${p(l.day)}' : '${l.year}-${p(l.month)}-${p(l.day)}';
  return '$head ${p(l.hour)}:${p(l.minute)}';
}

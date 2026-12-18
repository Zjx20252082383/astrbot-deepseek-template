import '../analysis/engine.dart';
import '../ledger.dart';

enum Voice {
  friendly('默认陪伴'),
  calm('少调侃'),
  numbers('只看数字');

  const Voice(this.label);
  final String label;
}

enum MemoryKind {
  preference('消费偏好'),
  habit('消费习惯'),
  background('生活背景'),
  goal('省钱目标'),
  monthly('月度消费汇总'),
  transaction('具体交易明细');

  const MemoryKind(this.label);
  final String label;
}

class MemoryPolicy {
  final Set<MemoryKind> selected;
  MemoryPolicy([Iterable<String>? names])
    : selected = names == null
          ? MemoryKind.values.take(4).toSet()
          : MemoryKind.values
                .where(
                  (k) => k != MemoryKind.transaction && names.contains(k.name),
                )
                .toSet();
  bool allows(
    MemoryKind kind, {
    required bool owner,
    required bool private,
    required bool authorized,
    required bool verified,
  }) =>
      verified &&
      authorized &&
      owner &&
      private &&
      kind != MemoryKind.transaction &&
      selected.contains(kind);
  String preview(MemoryKind kind, String fact) =>
      kind == MemoryKind.transaction ? '禁止写入' : '${kind.label} · $fact';
}

enum PurposeOfRequest {
  brief,
  deep,
  followUp,
  queryIntent;

  String get wire => switch (this) {
    followUp => 'follow_up',
    queryIntent => 'query_intent',
    _ => name,
  };
}

/// Outbound data is constructed exclusively from fixed codes and computed numbers.
/// Free text, account aliases, user-defined labels and raw IDs have no serialization path.
const topics = [
  'all',
  '外卖',
  '食堂',
  '奶茶',
  '聚餐',
  '购物',
  '生活缴费',
  '餐饮美食',
  '购物消费',
  '交通出行',
  '学习教育',
  '休闲娱乐',
  '日常生活',
  '人情社交',
  '其他',
];
String safeTopic(String topic) => topics.contains(topic) ? topic : 'all';

class Consent {
  Consent({
    this.recipient = '',
    this.enabled = false,
    this.voice = Voice.friendly,
    this.limit = 2000,
    this.minimum = 5,
    MemoryPolicy? memory,
  }) : memory = memory ?? MemoryPolicy();
  factory Consent.load(Map m, String destination) => Consent(
    recipient: destination,
    enabled:
        destination.isNotEmpty &&
        m['recipient'] == destination &&
        m['enabled'] == true,
    voice: Voice.values.byName(m['voice'] ?? 'friendly'),
    limit: m['limit'] ?? 2000,
    minimum: m['minimum'] ?? 5,
    memory: MemoryPolicy((m['memory'] as List?)?.cast<String>()),
  );
  final String recipient;
  bool enabled;
  Voice voice;
  int limit, minimum;
  MemoryPolicy memory;
  Map<String, dynamic> toMap(int version) => {
    'version': version,
    'recipient': recipient,
    'enabled': enabled,
    'voice': voice.name,
    'limit': limit,
    'minimum': minimum,
    'memory': memory.selected.map((k) => k.name).toList(),
  };
}

List<Map<String, Object>> redacted(Group group) {
  return [
    for (final e in group.rows.take(10))
      {
        'category': e.decision.category!.name,
        'period': e.at.hour ~/ 6,
        'band': group.report.netCents[e.id]! ~/ 1000,
      },
  ];
}

String scopeName(Platform? p) => p?.name ?? 'combined';

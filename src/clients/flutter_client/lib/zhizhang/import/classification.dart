part of 'repository.dart';

/// 只在同一平台和账号精确匹配，不从历史拼接描述猜测商家。
typedef RuleKey = ({
  Platform platform,
  String account,
  String merchant,
  String product,
});

RuleKey _decodeKey(Map m) => (
  platform: Platform.values.byName(m['platform']),
  account: m['account'] as String,
  merchant: m['merchant'] as String,
  product: m['product'] as String,
);

extension RuleFields on RuleKey {
  Map<String, String> toMap() => {
    'platform': platform.name,
    'account': account,
    'merchant': merchant,
    'product': product,
  };
}

extension LocalClassification on BillRepository {
  Map<RuleKey, Decision> get rules => Map.unmodifiable(_book.rules);
  RuleKey keyOf(String id) {
    final saved = _book.rows[id]!, batch = _book.batches[saved.batch]!;
    return (
      platform: batch.platform,
      account: batch.account,
      merchant: saved.source.merchant,
      product: saved.source.product,
    );
  }

  Decision? suggestion(BillFile file, SourceRow row) {
    if (row.status != Status.settled ||
        row.ledgerDirection != Direction.outgoing) {
      return null;
    }
    return _book.rules[(
      platform: file.platform,
      account: file.account,
      merchant: row.merchant,
      product: row.product,
    )];
  }

  Set<String> detailsFor(Category category) => {
    ...?_book.details[category],
    for (final d in [
      ..._book.rows.values.map((r) => r.decision),
      ..._book.rules.values,
    ])
      if (d.category == category && d.detail != null) d.detail!,
  };

  Future<void> changeRule(RuleKey key, Decision? value) async {
    if (!_book.rules.containsKey(key)) throw StateError('规则已失效');
    final next = _book.copy();
    if (value == null) {
      next.rules.remove(key);
    } else {
      if (value.purpose != Purpose.expense ||
          value.category == null ||
          value.oneOff) {
        throw ArgumentError('只能保存消费分类');
      }
      next.rules[key] = value;
    }
    await _commit(next);
  }

  /// 统一迁移已使用的名称，包括历史人工分类和将来的分类规则。
  Future<void> changeDetail(
    Category category, {
    String? from,
    required String to,
  }) async {
    to = to.trim();
    if (to.isEmpty || (from != null && !detailsFor(category).contains(from))) {
      throw ArgumentError('需要有效的分类名称');
    }
    final next = _book.copy();
    (next.details[category] ??= {})
      ..remove(from)
      ..add(to);
    if (from != null) {
      Decision migrate(Decision d) => d.category == category && d.detail == from
          ? Decision(
              d.purpose,
              category: category,
              detail: to,
              oneOff: d.oneOff,
            )
          : d;
      next.rows.updateAll(
        (_, r) => SavedRow._(
          r.batch,
          r.source,
          migrate(r.decision),
          r.note,
          r.manual,
        ),
      );
      next.rules.updateAll((_, d) => migrate(d));
    }
    await _commit(next);
  }

  Future<void> deleteUnusedDetail(Category category, String name) async {
    if ([
      ..._book.rows.values.map((r) => r.decision),
      ..._book.rules.values,
    ].any((d) => d.category == category && d.detail == name)) {
      throw StateError('已使用的分类必须先迁移');
    }
    final next = _book.copy();
    next.details[category]?.remove(name);
    await _commit(next);
  }
}

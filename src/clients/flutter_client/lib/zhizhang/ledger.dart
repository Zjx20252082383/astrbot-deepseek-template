/// 知帐本地核算。每个实例代表一个内存账本，无文件、网络或界面依赖。
library;

part 'ledger/models.dart';
part 'ledger/report.dart';

class Ledger {
  Ledger();

  /// 重建时仍逐批检查来源范围和分配上限，版本沿用数据库的提交序号。
  factory Ledger.restore({
    required int version,
    required Iterable<Entry> entries,
    required Iterable<
      ({
        DateTime month,
        Platform platform,
        String account,
        int? firstDay,
        int? lastDay,
      })
    >
    coverage,
    required Iterable<Link> links,
  }) {
    final ledger = Ledger();
    final scopes = <(DateTime, Platform), Map<String, Set<int>>>{};
    for (final range in coverage) {
      ledger.addMonth(
        range.month,
        range.platform,
        const [],
        firstDay: range.firstDay,
        lastDay: range.lastDay,
      );
      final key = (_month(range.month), range.platform);
      final accounts = scopes[key] ??= {};
      final days = accounts[range.account] ??= {};
      if (range.firstDay != null) {
        for (var day = range.firstDay!; day <= range.lastDay!; day++) {
          days.add(day);
        }
      }
    }
    // 同账号多次补导取并集，不同账号只能以共同覆盖日期判断完整性。
    scopes.forEach((key, accounts) {
      ledger._accounts[key] = accounts.keys.toSet();
      for (final days in accounts.values) {
        ledger._coverage[key]!.retainAll(days);
      }
    });
    final groups = <(DateTime, Platform), List<Entry>>{};
    for (final entry in entries) {
      final key = (_month(entry.at), entry.platform);
      if (!ledger._coverage.containsKey(key)) throw StateError('缺少导入批次');
      (groups[key] ??= []).add(entry);
    }
    groups.forEach((key, rows) => ledger.addMonth(key.$1, key.$2, rows));
    for (final item in links) {
      ledger.link(item.creditId, item.paymentId, item.cents);
    }
    ledger._version = version;
    return ledger;
  }

  final _entries = <String, Entry>{};
  final _links = <(String, String), Link>{};
  final _coverage = <(DateTime, Platform), Set<int>>{};
  final _accounts = <(DateTime, Platform), Set<String>>{};
  int _version = 0;

  /// 仅接收已规范化的单月流水。日期覆盖由来源声明，不从首末笔推断。
  /// 提交前整批校验。重复本地 ID 一律拒绝，来源去重交给后续导入层。
  void addMonth(
    DateTime month,
    Platform platform,
    Iterable<Entry> rows, {
    int? firstDay,
    int? lastDay,
  }) {
    final key = _month(month);
    if ((firstDay == null) != (lastDay == null) ||
        (firstDay != null &&
            (firstDay < 1 || lastDay! < firstDay || lastDay > _days(key)))) {
      throw ArgumentError('覆盖区间须在同一自然月内');
    }
    final batch = <String, Entry>{};
    for (final row in rows) {
      if (row.platform != platform ||
          _month(row.at) != key ||
          (firstDay != null &&
              (row.at.day < firstDay || row.at.day > lastDay!))) {
        throw ArgumentError('流水超出声明的平台或日期范围');
      }
      if (row.id.trim().isEmpty ||
          batch.containsKey(row.id) ||
          _entries.containsKey(row.id)) {
        throw ArgumentError('本地流水 ID 缺失或重复');
      }
      if (row.cents < 0 ||
          row.cents > _maxExact ||
          (row.cents == 0 && row.direction != Direction.neutral)) {
        throw ArgumentError('收付款须为精确范围内的正整数分，仅中性记录可为零');
      }
      row.decision._validate(row.direction);
      batch[row.id] = row;
    }
    final days = _coverage.putIfAbsent((key, platform), () => <int>{});
    if (firstDay != null) {
      for (var day = firstDay; day <= lastDay!; day++) {
        days.add(day);
      }
    }
    _entries.addAll(batch);
    _version++;
  }

  Entry _get(String id) => _entries[id] ?? (throw ArgumentError('找不到对应流水'));

  /// 返回本批次更正前的归属，调用方可用同一接口撤销。
  Map<String, Decision> review(Map<String, Decision> changes) {
    final previous = <String, Decision>{};
    final updated = <String, Entry>{};
    for (final MapEntry(key: id, value: next) in changes.entries) {
      final row = _get(id);
      next._validate(row.direction);
      if (row.decision.purpose != next.purpose &&
          _links.values.any(
            (link) => link.creditId == id || link.paymentId == id,
          )) {
        throw StateError('改变用途前请先解除关联');
      }
      previous[id] = row.decision;
      updated[id] = row._reviewed(next);
    }
    _entries.addAll(updated);
    if (updated.isNotEmpty) {
      _version++;
    }
    return previous;
  }

  /// 用户确认后调用。只提交有效分配，超额时不自动裁剪金额。
  void link(String creditId, String paymentId, int cents) {
    final credit = _get(creditId);
    final payment = _get(paymentId);
    if (cents <= 0 ||
        credit.status != Status.settled ||
        payment.status != Status.settled ||
        !credit.decision.purpose.isCredit ||
        payment.decision.purpose != Purpose.expense ||
        (credit.decision.purpose == Purpose.refund &&
            credit.at.isBefore(payment.at))) {
      throw ArgumentError('需选择有效回款、对应的消费原单和正金额，退款不能早于原单');
    }
    final key = (creditId, paymentId);
    if (_links.containsKey(key)) {
      throw StateError('该关联已存在');
    }
    var available = credit.cents;
    var outstanding = payment.cents;
    for (final item in _links.values) {
      if (item.creditId == creditId) {
        available -= item.cents;
      }
      if (item.paymentId == paymentId) {
        outstanding -= item.cents;
      }
    }
    if (cents > available || cents > outstanding) {
      throw StateError('超过回款余额或本人承担金额，请核对分配');
    }
    _links[key] = (creditId: creditId, paymentId: paymentId, cents: cents);
    _version++;
  }

  void unlink(String creditId, String paymentId) {
    if (_links.remove((creditId, paymentId)) == null) {
      throw StateError('关联不存在');
    }
    _version++;
  }

  /// 先在全账本查关联，再按原单月份、平台核算。收款流水仍在到账月。
  MonthReport report(DateTime month, {Platform? platform}) {
    final key = _month(month);
    final platforms = platform == null ? Platform.values : [platform];
    final coverage = <Platform, Set<int>>{};
    for (final source in platforms) {
      final days = _coverage[(key, source)];
      if (days != null) {
        coverage[source] = Set.unmodifiable(days);
      }
    }
    final rows = <String, Entry>{
      for (final row in _entries.values)
        if (platforms.contains(row.platform) && _month(row.at) == key)
          row.id: row,
    };
    final links = <Link>[];
    final remaining = <String, int>{
      for (final row in rows.values) row.id: row.cents,
    };
    for (final link in _links.values) {
      if (!rows.containsKey(link.creditId) &&
          !rows.containsKey(link.paymentId)) {
        continue;
      }
      links.add(link);
      for (final id in [link.creditId, link.paymentId]) {
        if (rows.containsKey(id)) {
          remaining[id] = remaining[id]! - link.cents;
        }
      }
    }
    final net = <String, int>{};
    final pending = <String, int>{};
    final ignored = <String, int>{};
    final unsettled = <String, int>{};
    var income = 0;
    for (final row in rows.values) {
      final id = row.id;
      if (row.status == Status.processing) {
        unsettled[id] = row.cents;
      }
      if (row.status != Status.settled) {
        continue;
      }
      switch (row.decision.purpose) {
        case Purpose.expense:
          net[id] = remaining[id]!;
        case Purpose.income:
          income = _sum(income, row.cents);
        case Purpose.share:
        case Purpose.refund:
        case Purpose.pending:
          if (remaining[id]! > 0) {
            pending[id] = remaining[id]!;
          }
        case Purpose.ignored:
          ignored[id] = row.cents;
        case Purpose.loan:
        case Purpose.neutral:
        case Purpose.transfer:
          break;
      }
    }
    return MonthReport._(
      month: key,
      version: _version,
      missingPlatforms: Set.unmodifiable(
        platforms.toSet().difference(coverage.keys.toSet()),
      ),
      coverage: Map.unmodifiable(coverage),
      accounts: Set.unmodifiable({
        for (final source in coverage.keys)
          for (final account in _accounts[(key, source)] ?? const <String>{})
            (source, account),
      }),
      entries: List.unmodifiable(rows.values),
      links: List.unmodifiable(links),
      netCents: Map.unmodifiable(net),
      pending: Map.unmodifiable(pending),
      ignored: Map.unmodifiable(ignored),
      unsettled: Map.unmodifiable(unsettled),
      incomeCents: income,
    );
  }

  /// 仅比较相邻自然月的同平台范围，固定金额目标采用日常口径。
  MonthComparison compare(
    DateTime month, {
    Platform? platform,
    required int goalCents,
  }) {
    if (goalCents < 0) {
      throw ArgumentError('目标金额不能为负');
    }
    return MonthComparison._(
      report(DateTime.utc(month.year, month.month - 1), platform: platform),
      report(month, platform: platform),
      goalCents,
    );
  }
}

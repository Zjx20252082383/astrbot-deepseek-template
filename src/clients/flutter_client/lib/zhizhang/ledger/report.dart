part of '../ledger.dart';

// 保持 Android 和 Web 的整数结果一致，拒绝溢出或丢失分位精度。
const _maxExact = 9007199254740991;
int _sum(int a, int b) {
  if (b > _maxExact - a) {
    throw RangeError('金额合计超出精确整数范围');
  }
  return a + b;
}

/// 1 基点 = 0.01%。只在展示比例时四舍五入，达标判断直接比较分。
int? _bps(int amount, int base) {
  if (base <= 0) {
    return null;
  }
  final denominator = BigInt.from(base);
  final numerator = BigInt.from(amount.abs()) * BigInt.from(10000);
  final rounded = (numerator + (denominator >> 1)) ~/ denominator;
  if (rounded > BigInt.from(_maxExact)) {
    throw RangeError('比例超出精确整数范围');
  }
  return amount.sign * rounded.toInt();
}

/// 一个版本的只读快照。entries 是当月原始流水，netCents 按原单 ID 归属。
class MonthReport {
  MonthReport._({
    required this.month,
    required this.version,
    required this.missingPlatforms,
    required this.coverage,
    required this._accounts,
    required this.entries,
    required this.links,
    required this.netCents,
    required this.pending,
    required this.ignored,
    required this.unsettled,
    required this.incomeCents,
  });
  final Set<(Platform, String)> _accounts;
  final DateTime month;
  final int version;
  final Set<Platform> missingPlatforms;

  /// 平台已声明覆盖的日号。空集合表示来源已提供、覆盖未知。
  final Map<Platform, Set<int>> coverage;
  final List<Entry> entries;
  final List<Link> links;
  final Map<String, int> netCents;
  final Map<String, int> pending;
  final Map<String, int> ignored;
  final Map<String, int> unsettled;
  final int incomeCents;

  late final Set<Platform> partialPlatforms = Set.unmodifiable(
    coverage.keys.where((source) => coverage[source]!.length != _days(month)),
  );
  bool get complete => missingPlatforms.isEmpty && partialPlatforms.isEmpty;
  bool get ready =>
      complete && pending.isEmpty && unsettled.isEmpty && ignored.isEmpty;
  late final int totalCents = netCents.values.fold(0, _sum);
  late final int oneOffCents = entries
      .where((row) => row.decision.oneOff)
      .fold(0, (sum, row) => _sum(sum, netCents[row.id] ?? 0));
  int get dailyCents => totalCents - oneOffCents;
  int get balanceCents => incomeCents - totalCents;
  String get spendingRatioText {
    if (!complete) return '无法计算（范围不全）';
    final bp = spendingBps;
    if (bp == null) return '无法计算（收入为零）';
    final value = '${bp ~/ 100}.${(bp % 100).toString().padLeft(2, '0')}%';
    return ready ? value : '$value（暂算）';
  }

  int? get spendingBps => complete ? _bps(totalCents, incomeCents) : null;

  int dailyFor(Category category, {String? detail}) => entries
      .where(
        (row) =>
            !row.decision.oneOff &&
            row.decision.category == category &&
            (detail == null || row.decision.detail == detail),
      )
      .fold(0, (sum, row) => _sum(sum, netCents[row.id] ?? 0));
}

class MonthComparison {
  MonthComparison._(this.previous, this.current, this.goalCents);
  final MonthReport previous;
  final MonthReport current;
  final int goalCents;

  // 月份覆盖不齐时可查看各月暂算额。禁止把不同平台的合计相减。
  bool get _sameSources =>
      previous.coverage.isNotEmpty &&
      previous._accounts.length == current._accounts.length &&
      previous._accounts.containsAll(current._accounts) &&
      previous.coverage.length == current.coverage.length &&
      previous.coverage.keys.every(current.coverage.containsKey);
  bool get comparable => _sameSources && previous.ready && current.ready;
  int? get totalSavedCents =>
      _sameSources ? previous.totalCents - current.totalCents : null;
  int? get dailySavedCents =>
      _sameSources ? previous.dailyCents - current.dailyCents : null;
  int? get dailyChangeBps =>
      comparable ? _bps(-dailySavedCents!, previous.dailyCents) : null;
  int? get completionBps =>
      comparable ? _bps(dailySavedCents!, goalCents) : null;
  bool? get met =>
      comparable && goalCents > 0 ? dailySavedCents! >= goalCents : null;
}

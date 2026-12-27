import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

import '../ledger.dart';
import 'tables.dart';

typedef ImportIssue = ({int line, String reason});
typedef FlowTotal = ({int count, int cents});

class SourceRow {
  const SourceRow({
    required this.line,
    required this.at,
    required this.cents,
    required this.direction,
    required this.status,
    required this.rawStatus,
    required this.description,
    required this.reference,
    required this.refund,
    this.kind = '',
    this.merchant = '',
    this.product = '',
  });
  final int line;
  final DateTime at;
  final int cents;
  final Direction direction;
  final Status status;
  final String rawStatus, description;
  final String kind, merchant, product;
  final String? reference;
  final bool refund;
  // 有的平台把退款放在“不计收支”。原始方向用于对账，核算时才视作回款。
  Direction get ledgerDirection => refund ? Direction.incoming : direction;
  Decision get initial {
    if (refund) return const Decision(Purpose.refund);
    if (direction == Direction.neutral) return const Decision(Purpose.neutral);
    return const Decision(Purpose.pending);
  }
}

String accountId(String scope) {
  final saved = RegExp(r'^saved:([a-f0-9]{64})$').firstMatch(scope);
  return saved?.group(1) ?? sha256.convert(utf8.encode(scope)).toString();
}

class BillFile {
  BillFile._(
    this.platform,
    this.account,
    this.digest,
    this.month,
    this.firstDay,
    this.lastDay,
    List<SourceRow> rows,
    List<ImportIssue> issues,
  ) : rows = List.unmodifiable(rows),
      issues = List.unmodifiable(issues);
  final Platform platform;
  final String account, digest;
  final DateTime? month;
  final int? firstDay, lastDay;
  final List<SourceRow> rows;
  final List<ImportIssue> issues;
  FlowTotal total(Direction direction) => _total(rows, direction);

  /// 账号使用用户指定的稳定别名，避免用昵称充当身份。
  factory BillFile.parse(Uint8List bytes, {required String accountScope}) {
    final scope = accountScope.trim();
    if (scope.isEmpty) throw ArgumentError('请指定本地账号范围');
    final table = readTable(bytes);
    final header = table.indexWhere((r) => r.cells.contains('交易时间'));
    if (header < 0) throw const FormatException('未找到交易时间表头或文件为空');
    final columns = table[header].cells;
    int column(List<String> names, {bool optional = false}) {
      final matches = [
        for (var i = 0; i < columns.length; i++)
          if (names.contains(columns[i])) i,
      ];
      if (matches.isEmpty && optional) return -1;
      if (matches.length != 1) throw FormatException('缺少或重复列 ${names.first}');
      return matches.single;
    }

    final wx = columns.contains('当前状态');
    if (wx == columns.contains('交易状态')) {
      throw const FormatException('无法识别唯一的账单平台和状态列');
    }
    final platform = wx ? Platform.wechat : Platform.alipay;
    final time = column(['交易时间']);
    final kind = column([wx ? '交易类型' : '交易分类']);
    final money = column(['金额(元)', '金额（元）', '金额']);
    final flow = column(['收/支', '收支类型']);
    final state = column([wx ? '当前状态' : '交易状态']);
    final trade = column(['交易单号', '交易订单号', '交易号'], optional: true);
    final other = column(['交易对方'], optional: true);
    final goods = column(['商品', '商品说明', '商品名称'], optional: true);
    final note = column(['备注'], optional: true);
    final preamble = table
        .take(header)
        .map((r) => r.cells.join(' '))
        .join('\n');
    final issues = <ImportIssue>[];
    void issue(String reason, [int line = 0]) =>
        issues.add((line: line, reason: reason));
    DateTime? month, start, end;
    int? firstDay, lastDay;
    try {
      DateTime? bound(String label, String fallback) {
        final match = RegExp(
          label + r'时间\s*[:：]\s*\[?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}(?: \d\d:\d\d:\d\d)?)',
        ).firstMatch(preamble);
        if (match == null) return null;
        final s = match[1]!;
        return _date(s.contains(':') ? s : '$s $fallback');
      }

      start = bound('起始', '00:00:00');
      end = bound('终止', '23:59:59');
      if (start != null && end != null) {
        month = _month(start);
        if (_month(end) != month || start.isAfter(end)) {
          issue('导出区间必须是单个自然月内的有效区间');
        } else {
          final first =
              start.day +
              (start.hour + start.minute + start.second == 0 ? 0 : 1);
          final last =
              end.day -
              (end.hour == 23 && end.minute == 59 && end.second == 59 ? 0 : 1);
          if (first <= last) {
            firstDay = first;
            lastDay = last;
          }
        }
      }
    } on FormatException {
      issue('导出日期无效');
    }

    final rows = <SourceRow>[];
    for (final record in table.skip(header + 1)) {
      final fields = record.cells;
      if (fields.every((s) => s.isEmpty)) continue;
      String get(int i) => i < 0 || i >= fields.length ? '' : fields[i];
      try {
        final at = _date(get(time));
        month ??= _month(at);
        if (_month(at) != month) throw const FormatException('含跨月流水，请选择单月文件');
        if ((start != null && at.isBefore(start)) ||
            (end != null && at.isAfter(end))) {
          throw const FormatException('流水超出导出区间');
        }
        final raw = get(state);
        final isRefund = get(kind).contains('退款') || raw == '退款成功';
        final direction = switch (get(flow)) {
          '支出' => Direction.outgoing,
          '收入' => Direction.incoming,
          '/' || '不计收支' || '中性交易' => Direction.neutral,
          _ => throw const FormatException('无法识别收支方向'),
        };
        final cents = _cents(
          get(money),
          zero:
              direction == Direction.neutral &&
              {'芝麻免押下单成功', '解冻成功'}.contains(raw),
        );
        final id = get(trade);
        final valid =
            !record.numericColumns.contains(trade) &&
            RegExp(r'^[A-Za-z0-9_-]+$').hasMatch(id) &&
            !RegExp(r'^[-_0]+$|^\d+[eE][+-]?\d+$').hasMatch(id);
        rows.add(
          SourceRow(
            line: record.line,
            at: at,
            cents: cents,
            direction: direction,
            status: _status(raw),
            rawStatus: raw,
            reference: valid ? id : null,
            kind: get(kind).trim(),
            merchant: get(other) == '/' ? '' : get(other).trim(),
            product: get(goods) == '/' ? '' : get(goods).trim(),
            description: [
              kind,
              other,
              goods,
              note,
            ].map(get).where((s) => s.isNotEmpty && s != '/').join(' · '),
            refund:
                direction != Direction.outgoing &&
                (isRefund || raw.contains('退款')),
          ),
        );
      } on FormatException catch (e) {
        issue(e.message, record.line);
      }
    }
    if (rows.isEmpty) issue('没有可导入的交易');
    final count = RegExp(r'共\s*(\d+)\s*笔').firstMatch(preamble);
    if (count != null && int.tryParse(count[1]!) != rows.length) {
      issue('有效行数与来源总笔数不符');
    }
    for (final pair in {
      '收入': Direction.incoming,
      '支出': Direction.outgoing,
      '中性交易': Direction.neutral,
      '不计收支': Direction.neutral,
    }.entries) {
      final match = RegExp(
        r'(?:^|\n)' + pair.key + r'[:：]\s*(\d+)\s*笔\s*([0-9.]+)元',
      ).firstMatch(preamble);
      if (match != null) {
        final sum = _total(rows, pair.value);
        if (int.tryParse(match[1]!) != sum.count ||
            _cents(match[2]!, zero: true) != sum.cents) {
          issue('${pair.key}笔数或金额与来源汇总不符');
        }
      }
    }
    return BillFile._(
      platform,
      accountId(scope),
      sha256.convert(bytes).toString(),
      month,
      firstDay,
      lastDay,
      rows,
      issues,
    );
  }
}

DateTime _month(DateTime d) => DateTime.utc(d.year, d.month);

DateTime _date(String text) {
  if (RegExp(r'^\d{5}(?:\.\d+)?$').hasMatch(text)) {
    return DateTime.utc(
      1899,
      12,
      30,
    ).add(Duration(seconds: (double.parse(text) * 86400).round()));
  }
  final m = RegExp(
    r'^(\d{4})[-/](\d{1,2})[-/](\d{1,2})[ T](\d{1,2}):(\d\d):(\d\d)$',
  ).firstMatch(text);
  if (m != null) {
    final [y, mo, d, h, mi, s] = [
      for (var i = 1; i <= 6; i++) int.parse(m[i]!),
    ];
    final date = DateTime.utc(y, mo, d, h, mi, s);
    if (date.year == y &&
        date.month == mo &&
        date.day == d &&
        h < 24 &&
        mi < 60 &&
        s < 60) {
      return date;
    }
  }
  throw const FormatException('交易日期或时间无效');
}

int _cents(String text, {bool zero = false}) {
  final m = RegExp(
    r'^[¥￥]?\s*(\d{1,14}|\d{1,3}(?:,\d{3}){1,3})(?:\.(\d{1,2}))?$',
  ).firstMatch(text);
  if (m != null) {
    final value =
        int.parse(m[1]!.replaceAll(',', '')) * 100 +
        int.parse((m[2] ?? '').padRight(2, '0'));
    if (value <= 9007199254740991 && (zero || value > 0)) return value;
  }
  throw const FormatException('非正金额、单位或小数位无效');
}

FlowTotal _total(List<SourceRow> rows, Direction flow) {
  var cents = 0, count = 0;
  for (final row in rows.where((r) => r.direction == flow)) {
    cents += row.cents;
    count++;
    if (cents > 9007199254740991) throw const FormatException('金额合计超出范围');
  }
  return (count: count, cents: cents);
}

// 原单始终按实付录入，退款只通过用户确认的回款分配冲减一次。
Status _status(String raw) => switch (raw) {
  '芝麻免押下单成功' || '解冻成功' || '还款成功' => Status.settled,
  '交易完成' ||
  '交易成功' ||
  '支付成功' ||
  '已转账' ||
  '对方已收钱' ||
  '已收钱' ||
  '已到账' ||
  '已存入零钱' ||
  '已转入零钱通' ||
  '已全额退款' ||
  '对方已退还' ||
  '退款成功' ||
  '已收款' => Status.settled,
  '交易失败' || '支付失败' || '退款失败' => Status.failed,
  '已关闭' || '交易关闭' || '已取消' => Status.closed,
  '处理中' || '等待付款' || '待收款' || '退款中' => Status.processing,
  _ when RegExp(r'^已退款(?:\(?[¥￥]?\d+(?:\.\d{1,2})?\)?)?$').hasMatch(raw) =>
    Status.settled,
  _ => throw const FormatException('交易状态待核实'),
};

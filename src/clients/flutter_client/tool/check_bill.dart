import 'dart:io';

import 'package:shihai_client/zhizhang/import/bill.dart';
import 'package:shihai_client/zhizhang/import/tables.dart';
import 'package:shihai_client/zhizhang/ledger.dart' as ledger;

/// dart run tool/check_bill.dart <本地账单路径>。仅输出校验统计，不写入账本。
void main(List<String> args) {
  try {
    final file = File(args.single);
    if (file.lengthSync() > maxFileBytes) throw const FormatException('文件过大');
    final bill = BillFile.parse(file.readAsBytesSync(), accountScope: 'check');
    stdout.writeln([
      bill.platform.name,
      bill.month,
      bill.firstDay,
      bill.lastDay,
      bill.rows.length,
    ]);
    for (final d in ledger.Direction.values) {
      stdout.writeln([d.name, bill.total(d)]);
    }
    for (final issue in bill.issues.take(10)) {
      stdout.writeln([issue.line, issue.reason]);
    }
    if (bill.issues.isNotEmpty) exitCode = 1;
  } on FormatException catch (e) {
    stderr.writeln(e.message);
    exitCode = 1;
  } catch (_) {
    stderr.writeln('请指定单个可读的账单文件');
    exitCode = 1;
  }
}

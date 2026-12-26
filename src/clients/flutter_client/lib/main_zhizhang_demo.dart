import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'zhizhang/conversation/client.dart';
import 'zhizhang/import/android.dart';
import 'zhizhang/import/bill.dart';
import 'zhizhang/import/repository.dart';
import 'zhizhang/ledger.dart';
import 'zhizhang/ui/zhizhang_page.dart';

/// November as known before December's refund. Run the real import, review
/// and AA allocation code. No file picker, model account or real ledger.
Future<void> seedNovember(BillRepository book) async {
  if (book.version != 0) return;
  var serial = 0;
  Future<void> load(String header, List<(String, int, int)> groups) async {
    final csv = StringBuffer(
      '起始时间：[2026-11-01 00:00:00] 终止时间：[2026-11-30 23:59:59]\n$header\n',
    );
    for (final (name, count, price) in groups) {
      for (var i = 0; i < count; i++) {
        final day = (1 + serial % 30).toString().padLeft(2, '0');
        final flow = price > 0 ? '支出' : '收入';
        csv.writeln(
          '2026-11-$day 12:30:00,模拟交易,$flow,${price.abs()}.00,交易成功,${900000 + serial++},$name',
        );
      }
    }
    final file = BillFile.parse(
      Uint8List.fromList(utf8.encode(csv.toString())),
      accountScope: '合成演示',
    );
    await book.confirm(book.preview(file));
  }

  await load('交易时间,交易类型,收/支,金额(元),当前状态,交易单号,商品', [
    ('外卖', 20, 24),
    ('聚餐', 1, 240),
    ('AA回款', 3, -60),
    ('耳机', 1, 300),
  ]);
  await load('交易时间,交易分类,收/支,金额,交易状态,交易订单号,商品说明', [
    ('食堂', 10, 12),
    ('奶茶', 4, 15),
    ('生活缴费', 1, 300),
    ('购物', 1, 420),
    ('生活费', 1, -2000),
  ]);
  Decision classify(String item) => switch (item) {
    'AA回款' => const Decision(Purpose.share),
    '生活费' => const Decision(Purpose.income),
    '生活缴费' => Decision(
      Purpose.expense,
      category: Category.living,
      detail: item,
    ),
    '购物' || '耳机' => Decision(
      Purpose.expense,
      category: Category.shopping,
      detail: item,
      oneOff: item == '耳机',
    ),
    _ => Decision(Purpose.expense, category: Category.food, detail: item),
  };
  final rows = book.rows.entries;
  await book.review({
    for (final r in rows) r.key: classify(r.value.source.product),
  });
  final dinner = rows.singleWhere((r) => r.value.source.product == '聚餐');
  for (final credit in rows.where((r) => r.value.source.product == 'AA回款')) {
    await book.link(credit.key, dinner.key, credit.value.source.cents);
  }
}

Future<BillRepository> openDemo() async {
  final book = await openDemoBills();
  try {
    await seedNovember(book);
    return book;
  } catch (_) {
    await book.close();
    rethrow;
  }
}

Future<void> main() async {
  const certificate = String.fromEnvironment('ZHIZHANG_CERT');
  ProtectedClient? client;
  if (certificate.isNotEmpty) {
    WidgetsFlutterBinding.ensureInitialized();
    const channel = MethodChannel('shihai/demo');
    final token = await channel.invokeMethod<String>('takeSession');
    if (token != null && RegExp(r'^[A-Za-z0-9_-]{43}$').hasMatch(token)) {
      client = ProtectedClient(
        endpoint: Uri.parse('https://127.0.0.1:6192/api/zhizhang/analysis'),
        provider: Uri.parse('https://api.deepseek.com'),
        model: 'deepseek-v4-pro',
        retention: '服务商保留期未核实，仅限合成账单',
        trustedCertificate: base64Decode(certificate),
        credential: () async => token,
      );
    }
  }
  runApp(
    MaterialApp(
      title: '知帐合成演示',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xff465bbc)),
      ),
      home: ZhizhangPage(open: openDemo, demo: true, analysisClient: client),
    ),
  );
}

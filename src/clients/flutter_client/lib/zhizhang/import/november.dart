import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

import '../ledger.dart';
import 'repository.dart';

/// The built-in example and the two picker files use identical bytes.
List<Uint8List> novemberFiles() {
  var serial = 0;
  Uint8List build(String header, List<(String, int, int)> groups) {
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
    return utf8.encode(csv.toString());
  }

  return [
    build('交易时间,交易类型,收/支,金额(元),当前状态,交易单号,商品', [
      ('外卖', 20, 24),
      ('聚餐', 1, 240),
      ('AA回款', 3, -60),
      ('耳机', 1, 300),
    ]),
    build('交易时间,交易分类,收/支,金额,交易状态,交易订单号,商品说明', [
      ('食堂', 10, 12),
      ('奶茶', 4, 15),
      ('生活缴费', 1, 300),
      ('购物', 1, 420),
      ('生活费', 1, -2000),
    ]),
  ];
}

final _digests = novemberFiles()
    .map((bytes) => sha256.convert(bytes).toString())
    .toSet();
bool isNovemberSample(String digest) => _digests.contains(digest);

Future<void> reviewNovember(BillRepository book) async {
  final files = book.batches.values.map((b) => b.digest).toSet();
  if (files.length != _digests.length || !files.containsAll(_digests)) {
    throw StateError('请先导入两份合成账单');
  }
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
  await book.review({
    for (final r in book.rows.entries)
      if (!r.value.manual) r.key: classify(r.value.source.product),
  });
  final rows = book.rows.entries;
  final dinner = rows.singleWhere((r) => r.value.source.product == '聚餐');
  for (final credit in rows.where((r) => r.value.source.product == 'AA回款')) {
    if (book.links.any((link) => link.creditId == credit.key)) continue;
    if (credit.value.decision.purpose != Purpose.share ||
        dinner.value.decision.purpose != Purpose.expense)
      continue;
    await book.link(credit.key, dinner.key, credit.value.source.cents);
  }
}

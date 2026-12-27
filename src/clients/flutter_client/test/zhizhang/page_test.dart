import 'dart:convert';
import 'dart:io' as io;

import 'package:cryptography/cryptography.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shihai_client/zhizhang/import/bill.dart';
import 'package:shihai_client/zhizhang/import/repository.dart';
import 'package:shihai_client/zhizhang/ledger.dart';
import 'package:shihai_client/zhizhang/ui/zhizhang_page.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

import 'import_test.dart'
    show file, paid, aliPaid, ali, wx, nov, dec, expense, refund;
import 'monthly_test.dart' show sample;

Future<void> tap(WidgetTester t, String label) async {
  final f = find.text(label).first;
  await t.ensureVisible(f);
  await t.pumpAndSettle();
  await t.tap(f);
  await t.pumpAndSettle();
}

Future<void> back(WidgetTester t) async {
  await t.binding.handlePopRoute();
  await t.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  sqfliteFfiInit();
  late BillRepository book;
  late io.Directory dir;
  late SecretKey key;
  Future<BillRepository> open() => BillRepository.open(
    path: '${dir.path}/page.db',
    key: key,
    factory: databaseFactoryFfiNoIsolate,
  );
  Future<void> add(BillFile f) => book.confirm(book.preview(f));
  setUp(() async {
    dir = await io.Directory.systemTemp.createTemp('zhizhang-page-');
    key = await AesGcm.with256bits().newSecretKey();
    book = await open();
  });
  tearDown(() async {
    await book.close();
    await dir.delete(recursive: true);
  });
  Future<void> mount(
    WidgetTester t, {
    List<BillFile?>? files,
    bool fail = false,
    double height = 860,
  }) async {
    await t.binding.setSurfaceSize(Size(390, height));
    addTearDown(() => t.binding.setSurfaceSize(null));
    await t.pumpWidget(
      MaterialApp(
        home: ZhizhangPage(
          open: () async {
            if (fail) {
              fail = false;
              throw StateError('sensitive');
            }
            return book;
          },
          pick: (b, {required accountScope}) async {
            final f = files!.removeAt(0);
            return f == null ? null : b.preview(f);
          },
        ),
      ),
    );
    await t.pumpAndSettle();
  }

  Future<void> select(WidgetTester t) async {
    await t.tap(find.byTooltip('导入账单'));
    await t.pumpAndSettle();
    await tap(t, '选择单月文件');
  }

  testWidgets('T02/T03/T23 打开失败可重试，取消、异常、半月、重放均不损坏旧账', (t) async {
    final half = file(paid, days: 15);
    await mount(t, fail: true, files: [null, file(''), half, half, half]);
    expect(find.textContaining('sensitive'), findsNothing);
    await tap(t, '重试');
    expect(find.text('选择账单文件'), findsOneWidget);
    await select(t);
    await select(t);
    expect(find.textContaining('没有可导入'), findsOneWidget);
    await tap(t, '取消导入');
    await select(t);
    await back(t);
    expect(book.version, 0);
    await select(t);
    await tap(t, '确认合并');
    expect(book.version, 1);
    expect(find.textContaining('1–15 日'), findsOneWidget);
    expect(find.textContaining('暂算 · 仅汇总已确认的收支'), findsOneWidget);
    expect(find.text('灰点表示覆盖不足，已有金额为暂算。'), findsOneWidget);
    expect(find.textContaining('环比'), findsNothing);
    await select(t);
    await tap(t, '确认合并');
    expect(book.version, 1);
    expect(find.textContaining('未重复记账'), findsOneWidget);
  });
  testWidgets('T01/T05/T08/T10 微信与支付宝切换、待核对、批量分类与撤销', (t) async {
    await add(file(paid.replaceFirst('商户消费', '转账')));
    await add(file(aliPaid.replaceFirst('餐饮美食', '转账'), header: ali));
    await mount(t, height: 1100);
    await tap(t, '微信');
    expect(find.text('全部明细 · 1'), findsOneWidget);
    expect(find.textContaining('收入为零'), findsOneWidget);
    await tap(t, '支付宝');
    await tap(t, '合并');
    await tap(t, '待核对 · 2 笔');
    await tap(t, '全选已结算');
    await tap(t, '批量核对 2 笔');
    await tap(t, '消费');
    await tap(t, '餐饮美食');
    await tap(t, '保存 2 笔');
    expect(book.report(nov).totalCents, 4802);
    expect(find.text('没有符合条件的流水'), findsOneWidget);
    await back(t);
    expect(find.text('¥48.02'), findsWidgets);
    await tap(t, '餐饮美食');
    await t.enterText(find.byType(TextField), '饮料');
    await t.pumpAndSettle();
    expect(find.textContaining('餐饮美食 · 1 笔'), findsOneWidget);
    await t.tap(find.byTooltip('撤销上次核对'));
    await t.pumpAndSettle();
    expect(book.report(nov).pending.length, 2);
    expect(book.rows.values.any((r) => r.manual), false);
  });
  testWidgets('T04 缺单号须选择，重复与新增分开', (t) async {
    await add(file(paid));
    await mount(t, files: [file(paid.replaceFirst('00001', ''))]);
    await select(t);
    expect(find.text('还有 1 笔待匹配'), findsOneWidget);
    await t.tap(find.textContaining('匹配 e'));
    await t.pumpAndSettle();
    await tap(t, '确认合并');
    expect(book.rows.length, 1);
  });
  testWidgets('T22 删除前预览可取消，确认后返回空账本', (t) async {
    await add(file(paid));
    await mount(t);
    await tap(t, '全部明细 · 1');
    await tap(t, '商户消费 · 午饭,饮料');
    await tap(t, '删除交易');
    await tap(t, '取消');
    expect(book.rows.length, 1);
    await tap(t, '删除交易');
    await tap(t, '确认删除');
    expect(book.rows, isEmpty);
    expect(find.text('选择账单文件'), findsOneWidget);
  });
  testWidgets('T01/T06/T07/T17 81 笔双平台导入、跨月退款关联、日常环比、解绑与重开', (t) async {
    final source = sample();
    final files = <BillFile>[];
    final ids = <String, String>{};
    final decisions = <String, Decision>{};
    for (final m in [nov, dec]) {
      for (final p in Platform.values) {
        final n = m.month;
        final csv = StringBuffer(
          '起始时间：[2026-$n-01 00:00:00] 终止时间：[2026-$n-${n == 11 ? 30 : 31} 23:59:59]\n',
        );
        csv.writeln(p == Platform.wechat ? wx : ali);
        for (final e in source.report(m, platform: p).entries) {
          final ref = 'order-${ids.length + 1}';
          ids[e.id] = ref;
          decisions[ref] = e.decision;
          csv.writeln(
            '${e.at.toIso8601String().substring(0, 19)},测试,${e.direction == Direction.incoming ? "收入" : "支出"},${e.cents ~/ 100},交易成功,$ref,${e.id}',
          );
        }
        files.add(
          BillFile.parse(utf8.encode(csv.toString()), accountScope: '常用账号'),
        );
      }
    }
    await mount(t, files: files, height: 1150);
    for (int i = 0; i < 4; i++) {
      await select(t);
      await tap(t, '确认合并');
    }
    expect(book.rows.length, 81);
    final local = {
      for (final e in book.rows.entries) e.value.source.reference!: e.key,
    };
    await book.review({
      for (final e in decisions.entries) local[e.key]!: e.value,
    });
    for (final l in source.report(nov).links) {
      await book.link(
        local[ids[l.creditId]]!,
        local[ids[l.paymentId]]!,
        l.cents,
      );
    }
    await t.pumpWidget(const SizedBox.shrink());
    await t.pumpAndSettle();
    book = (await t.runAsync(open))!;
    await mount(t, height: 1150);
    expect(book.report(nov).totalCents, 174000);
    await tap(t, '待核对 · 1 笔');
    await tap(t, '测试 · 12-退款-1');
    await tap(t, '关联 AA 或退款');
    await t.enterText(find.byType(TextField), '耳机');
    await t.pumpAndSettle();
    await tap(t, '测试 · 11-耳机-1');
    expect(find.textContaining('¥300.00 → ¥200.00'), findsOneWidget);
    await t.enterText(find.byType(TextField).last, '100.01');
    await t.pumpAndSettle();
    expect(find.textContaining('最多 ¥100.00'), findsOneWidget);
    await t.enterText(find.byType(TextField).last, '100');
    await t.pumpAndSettle();
    await tap(t, '确认关联');
    await back(t);
    expect(find.textContaining('较上月减少 ¥102.00'), findsOneWidget);
    expect(book.report(nov).totalCents, 164000);
    expect(book.report(dec).incomeCents, 200000);
    expect(book.report(dec).dailyCents, 133800);
    await tap(t, '11月 ¥1440.00');
    expect(find.textContaining('日常消费 · 37 笔'), findsOneWidget);
    await back(t);
    expect(find.text('¥1640.00'), findsOneWidget);
    await tap(t, '一次性消费');
    await tap(t, '测试 · 11-耳机-1');
    await tap(t, '解除关联');
    await tap(t, '确认');
    expect(book.report(nov).totalCents, 174000);
    expect(book.report(dec).pending.values.single, 10000);
  });
  testWidgets('重开后选择已有别名重导同一账单，只保留一份', (t) async {
    await add(file(paid, scope: '测试别名'));
    await t.runAsync(() async {
      await book.close();
      book = await open();
    });
    String? received;
    await t.pumpWidget(
      MaterialApp(
        home: ZhizhangPage(
          open: () async => book,
          pick: (b, {required accountScope}) async {
            received = accountScope;
            return b.preview(file(paid, scope: accountScope));
          },
        ),
      ),
    );
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('导入账单'));
    await t.pumpAndSettle();
    await tap(t, '本地账号 1');
    await tap(t, '选择单月文件');
    expect(received, 'saved:${accountId("测试别名")}');
    await tap(t, '确认合并');
    expect(find.textContaining('未重复记账'), findsOneWidget);
    expect(book.rows, hasLength(1));
  });
  testWidgets('批量标为 AA 回款后显示仍需关联的笔数及入口', (t) async {
    final credit = aliPaid.replaceFirst('支出', '收入');
    await add(
      file(
        [for (int i = 1; i <= 3; i++) credit.replaceFirst('00001', '0000$i')]
            .join('\n'),
        header: ali,
      ),
    );
    await mount(t, height: 1100);
    await tap(t, '全部明细 · 3');
    await tap(t, '全选已结算');
    await tap(t, '批量核对 3 笔');
    await tap(t, 'AA 回款');
    await tap(t, '保存 3 笔');
    expect(find.textContaining('3 笔回款或退款待关联'), findsOneWidget);
    expect(find.textContaining('点「关联 AA 或退款」'), findsOneWidget);
    expect(book.links, isEmpty);
    expect(book.report(nov).pending, hasLength(3));
  });
  testWidgets('T06 跨平台 AA 选择原单并拆分，解绑恢复待分配', (t) async {
    await add(file(paid));
    await add(file(aliPaid.replaceFirst('支出', '收入'), header: ali));
    final ids = book.rows.keys.toList();
    await book.review({
      ids.first: expense,
      ids.last: const Decision(Purpose.share),
    });
    await mount(t);
    await tap(t, '实际总消费');
    await tap(t, '商户消费 · 午饭,饮料');
    await tap(t, '关联 AA 或退款');
    await tap(t, '餐饮美食 · 午饭');
    await t.enterText(find.byType(TextField).last, '12.34');
    await t.pumpAndSettle();
    await tap(t, '确认关联');
    expect(book.report(nov).totalCents, 1167);
    expect(book.report(nov).pending.values.single, 1167);
    expect(book.report(nov).incomeCents, 0);
    await tap(t, '解除关联');
    await tap(t, '确认');
    expect(book.report(nov).totalCents, 2401);
  });
  testWidgets('T08 单笔分类、备注、一次性与保存规则，迁移二级分类后重开', (t) async {
    final f = file('$paid,商店', header: '$wx,交易对方');
    await add(f);
    await mount(t, height: 1400);
    await tap(t, '全部明细 · 1');
    await tap(t, '商户消费 · 商店 · 午饭,饮料');
    await tap(t, '核对与编辑');
    expect(find.text('餐饮美食'), findsOneWidget);
    await t.enterText(find.byType(TextField).first, '早餐');
    await t.enterText(find.byType(TextField).last, '自定义备注');
    await tap(t, '本笔为一次性消费');
    await tap(t, '记住分类供以后导入使用');
    await tap(t, '保存 1 笔');
    expect(book.report(nov).oneOffCents, 2401);
    expect(book.rules.length, 1);
    await back(t);
    await t.tap(find.byType(PopupMenuButton<String>));
    await t.pumpAndSettle();
    await tap(t, '分类与规则');
    await tap(t, '早餐');
    await t.enterText(find.byType(TextFormField), '早午餐');
    await t.pumpAndSettle();
    await tap(t, '确认保存');
    await t.pumpWidget(const SizedBox.shrink());
    await t.pumpAndSettle();
    book = (await t.runAsync(open))!;
    expect(book.detailsFor(Category.food), {'早午餐'});
    expect(book.rows.values.single.note, '自定义备注');
    expect(book.rules.values.single.detail, '早午餐');
    await add(
      file('${paid.replaceFirst("00001", "00002")},商店', header: '$wx,交易对方'),
    );
    expect(book.report(nov).totalCents, 4802);
    expect(book.report(nov).dailyCents, 2401);
    await book.changeRule(book.rules.keys.single, null);
    expect(book.report(nov).totalCents, 4802);
  });
  testWidgets('T03/T23 写入中断页面提示，回滚到旧账本', (t) async {
    await add(file(paid));
    final db = await t.runAsync(
      () => databaseFactoryFfiNoIsolate.openDatabase(
        '${dir.path}/page.db',
        options: OpenDatabaseOptions(singleInstance: false),
      ),
    );
    await db!.execute(
      "CREATE TRIGGER block_insert BEFORE INSERT ON records BEGIN SELECT RAISE(ABORT,'test'); END",
    );
    await db.close();
    await mount(t, files: [file(aliPaid, header: ali)]);
    await select(t);
    await tap(t, '确认合并');
    expect(find.textContaining('操作未完成'), findsOneWidget);
    expect(book.rows.length, 1);
    expect(book.version, 1);
  });
  testWidgets('T23 长列表延迟构建与搜索，空结果不误删', (t) async {
    await add(
      file(
        List.generate(
          800,
          (i) => paid.replaceFirst('00001', 'order-$i'),
        ).join('\n'),
      ),
    );
    await mount(t);
    await tap(t, '全部明细 · 800');
    expect(find.byType(ExpansionTile).evaluate().length, lessThan(20));
    await t.enterText(find.byType(TextField), 'order-799');
    await t.pumpAndSettle();
    expect(find.textContaining('全部流水 · 1 笔'), findsOneWidget);
    await t.enterText(find.byType(TextField), 'no-match');
    await t.pumpAndSettle();
    expect(find.text('没有符合条件的流水'), findsOneWidget);
  });
  testWidgets('T08 本月和历史同商家更正保留人工归属，撤销还原旧值', (t) async {
    BillFile group(String data) => file(data, header: '$wx,交易对方', days: null);
    await add(group('$paid,小店\n${paid.replaceFirst("00001", "00002")},小店'));
    await add(
      group(
        '${paid.replaceFirst("11-02", "12-02").replaceFirst("00001", "00003")},小店',
      ),
    );
    final id = book.rows.keys.first;
    await book.review({id: expense}, notes: {id: '保留'});
    await mount(t, height: 1400);
    await tap(t, '全部明细 · 1');
    await tap(t, '商户消费 · 小店 · 午饭,饮料');
    await tap(t, '核对与编辑');
    await tap(t, '购物消费');
    await tap(t, '本月同商家');
    expect(find.text('保存 1 笔'), findsOneWidget);
    await tap(t, '历史同商家');
    expect(find.text('同时覆盖 1 笔已有人工更正'), findsOneWidget);
    await tap(t, '保存 2 笔');
    expect(book.report(nov).totalCents, 4802);
    expect(book.rows[id]!.decision.detail, '外卖');
    await t.tap(find.byTooltip('撤销上次核对'));
    await t.pumpAndSettle();
    expect(book.rows[id]!.note, '保留');
    expect(book.report(dec).dailyFor(Category.food), 2401);
    expect(book.report(nov).dailyFor(Category.food), 4802);
    expect(book.rows.values.where((r) => r.manual).length, 1);
  });
  testWidgets('T10 趋势图按原单日期下钻，跨月部分退款后的金额可回查', (t) async {
    await add(file(paid));
    await add(file(refund, days: null));
    final ids = book.rows.keys.toList();
    await book.review({ids.first: expense});
    await book.link(ids.last, ids.first, 1000);
    await mount(t, height: 1400);
    await tap(t, '2026年12月');
    await tap(t, '2026年11月');
    await tap(t, '2日 · ¥14.01 · 最高');
    expect(find.textContaining('11月2日 · 1 笔'), findsOneWidget);
    expect(find.textContaining('本人承担 ¥14.01'), findsOneWidget);
  });
  testWidgets('T03 同号冲突及过期预览无法覆盖已核对的记录', (t) async {
    await add(file(paid));
    await mount(
      t,
      files: [
        file(paid.replaceFirst('24.01', '30.00')),
        file(aliPaid, header: ali),
      ],
    );
    await select(t);
    expect(find.text('请核对来源后重选'), findsOneWidget);
    await tap(t, '取消导入');
    await select(t);
    await book.review({book.rows.keys.single: expense});
    await tap(t, '确认合并');
    expect(find.textContaining('操作未完成'), findsOneWidget);
    expect(book.report(nov).totalCents, 2401);
    expect(book.rows.length, 1);
  });
  testWidgets('T05 转账只作提示，忽略和未结算单列，零收入不计算比例', (t) async {
    await add(
      file(
        '${paid.replaceFirst("商户消费", "转账")}\n${paid.replaceFirst("00001", "00002").replaceFirst("支付成功", "处理中")}',
      ),
    );
    await mount(t, height: 1250);
    await tap(t, '微信');
    expect(find.text('未结算 · 1 笔'), findsOneWidget);
    await tap(t, '待核对 · 1 笔');
    await tap(t, '转账 · 午饭,饮料');
    await tap(t, '核对与编辑');
    expect(find.textContaining('请核对是否为分摊'), findsOneWidget);
    await tap(t, '暂时忽略');
    await tap(t, '保存 1 笔');
    await back(t);
    expect(find.text('已忽略 · 1 笔'), findsOneWidget);
    expect(find.textContaining('收入为零'), findsOneWidget);
    expect(book.report(nov).totalCents, 0);
  });
  testWidgets('T22 整月删除提示跨月关联，清空后重开无残留', (t) async {
    await add(file(paid));
    await add(file(refund, days: null));
    final ids = book.rows.keys.toList();
    await book.review({ids.first: expense});
    await book.link(ids.last, ids.first, 1000);
    await mount(t);
    await t.tap(find.byType(PopupMenuButton<String>));
    await t.pumpAndSettle();
    await tap(t, '删除整月账单');
    expect(find.textContaining('解除 1 个关联'), findsOneWidget);
    await tap(t, '确认删除');
    expect(book.report(nov).totalCents, 2401);
    await t.tap(find.byType(PopupMenuButton<String>));
    await t.pumpAndSettle();
    await tap(t, '清空本地账本');
    await tap(t, '确认删除');
    await t.pumpWidget(const SizedBox.shrink());
    await t.pumpAndSettle();
    book = (await t.runAsync(open))!;
    expect(book.rows, isEmpty);
    expect(book.links, isEmpty);
    expect(book.batches, isEmpty);
  });
  test('T08 分类规则按账户与商品隔离，重命名后迁移，删除不改旧账', () async {
    BillFile product(String ref, String item, {String scope = 'a'}) => file(
      '${paid.replaceFirst("00001", ref).replaceFirst("午饭,饮料", item)},店铺',
      header: '$wx,交易对方',
      scope: scope,
    );
    await add(product('001', '书'));
    final id = book.rows.keys.single;
    final k = book.keyOf(id);
    await book.review({id: expense}, remember: k);
    await book.changeRule(
      k,
      const Decision(
        Purpose.expense,
        category: Category.education,
        detail: '参考书',
      ),
    );
    await add(product('002', '书'));
    await add(product('003', '其他'));
    await add(product('004', '书', scope: 'b'));
    expect(book.report(nov).pending, isEmpty);
    expect(book.report(nov).dailyFor(Category.other, detail: '待分类'), 4802);
    await expectLater(
      book.deleteUnusedDetail(Category.education, '参考书'),
      throwsStateError,
    );
    await book.changeDetail(Category.education, from: '参考书', to: '教材');
    expect(book.rules[k]!.detail, '教材');
    await book.changeRule(k, null);
    expect(book.report(nov).dailyFor(Category.education, detail: '教材'), 2401);
    await book.changeDetail(Category.food, to: '夜宵');
    await book.deleteUnusedDetail(Category.food, '夜宵');
    expect(book.detailsFor(Category.food), {'外卖'});
    await book.confirmRemoval(book.previewClearLedger());
    expect(book.detailsFor(Category.food), isEmpty);
    expect(book.canUndoReview, false);
  });
}

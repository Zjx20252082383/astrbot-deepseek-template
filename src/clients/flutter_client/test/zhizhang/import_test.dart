import 'dart:convert';
import 'dart:io' as io;
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:cryptography/cryptography.dart';
import 'package:flutter/services.dart' show MethodChannel;
import 'package:flutter_test/flutter_test.dart';
import 'package:gbk_codec/gbk_codec.dart';
import 'package:shihai_client/zhizhang/import/android.dart';
import 'package:shihai_client/zhizhang/import/bill.dart';
import 'package:shihai_client/zhizhang/import/repository.dart';
import 'package:shihai_client/zhizhang/ledger.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

import 'monthly_test.dart' show sample;

const wx = '交易时间,交易类型,收/支,金额(元),当前状态,交易单号,商品';
const ali = '交易时间,交易分类,收/支,金额,交易状态,交易订单号,商品说明';
const paid = '2026-11-02 12:00:00,商户消费,支出,24.01,支付成功,00001,"午饭,饮料"';
const aliPaid = '2026-11-02 12:00:00,餐饮美食,支出,24.01,交易成功,00001,午饭';
const refund = '2026-12-02 12:00:00,商户退款,收入,10.00,已退款¥10.00,00003,退款';
const expense = Decision(
  Purpose.expense,
  category: Category.food,
  detail: '外卖',
);
final nov = DateTime.utc(2026, 11), dec = DateTime.utc(2026, 12);

BillFile file(
  String data, {
  String header = wx,
  int? days = 30,
  String scope = 'account',
  bool gbk = false,
}) {
  final coverage = days == null
      ? ''
      : '起始时间：[2026-11-01 00:00:00] 终止时间：[2026-11-$days 23:59:59]\n';
  final text = '$coverage$header\n$data\n';
  return BillFile.parse(
    Uint8List.fromList(gbk ? gbk_bytes.encode(text) : utf8.encode(text)),
    accountScope: scope,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  sqfliteFfiInit();
  final factory = databaseFactoryFfi;
  late io.Directory dir;
  late String path;
  late SecretKey key;
  late BillRepository book;
  Future<BillRepository> open() =>
      BillRepository.open(path: path, key: key, factory: factory);
  Future<void> reopen() async {
    await book.close();
    book = await open();
  }

  Future<void> import(BillFile file) => book.confirm(book.preview(file));

  setUp(() async {
    dir = await io.Directory.systemTemp.createTemp('zhizhang-test-');
    path = '${dir.path}/book.db';
    key = await AesGcm.with256bits().newSecretKey();
    book = await open();
  });
  tearDown(() async {
    await book.close();
    await dir.delete(recursive: true);
  });

  test('T01 合成 XLSX 共享字符串、稀疏列、序列日期、分位与前导零', () async {
    final labels = wx.split(',');
    final header = [
      for (var i = 0; i < labels.length; i++)
        '<c r="${String.fromCharCode(65 + i)}2" t="s"><v>$i</v></c>',
    ].join();
    final day = nov.difference(DateTime.utc(1899, 12, 30)).inDays;
    final archive = Archive()
      ..addFile(
        ArchiveFile.string(
          'xl/sharedStrings.xml',
          '<sst>${labels.map((s) => '<si><t>$s</t></si>').join()}</sst>',
        ),
      )
      ..addFile(
        ArchiveFile.string(
          'xl/worksheets/sheet1.xml',
          '<worksheet><sheetData><row r="2">$header</row><row r="3">'
              '<c r="A3"><v>$day.5</v></c>'
              '<c r="C3" t="inlineStr"><is><t>支出</t></is></c>'
              '<c r="D3"><v>0.01</v></c>'
              '<c r="E3" t="inlineStr"><is><t>支付成功</t></is></c>'
              '<c r="F3" t="inlineStr"><is><t>00012345678901234567890</t></is></c>'
              '</row></sheetData></worksheet>',
        ),
      );
    final bill = BillFile.parse(
      Uint8List.fromList(ZipEncoder().encode(archive)),
      accountScope: 'a',
    );
    expect(bill.issues, isEmpty);
    final row = bill.rows.single;
    expect(row.at, DateTime.utc(2026, 11, 1, 12));
    expect(row.reference, '00012345678901234567890');
    expect(row.cents, 1);
    await import(bill);
    expect(book.report(nov).partialPlatforms, {Platform.wechat});
  });

  test('T01 GBK 支付宝与微信单号及金额相同，分别计入并合并', () async {
    await import(file(paid));
    final before = book.report(nov);
    expect(before.missingPlatforms, {Platform.alipay});
    await import(file(aliPaid, header: ali, gbk: true));
    await book.review({for (final id in book.rows.keys) id: expense});
    await reopen();
    expect(book.report(nov).totalCents, 4802);
    expect(book.report(nov).ready, isTrue);
    for (final p in Platform.values) {
      expect(book.report(nov, platform: p).totalCents, 2401);
    }
    expect(before.entries.single.cents, 2401);
    expect(book.rows.values.first.source.reference, '00001');
    expect(book.rows.values.first.source.description, contains('午饭,饮料'));
  });

  test('T02 跨月、异常日期金额、未知状态、空表和汇总不符均拒绝提交', () async {
    expect(() => file('x', header: '交易时间,当前状态'), throwsFormatException);
    expect(
      () =>
          BillFile.parse(Uint8List.fromList([80, 75, 3, 4]), accountScope: 'a'),
      throwsFormatException,
    );
    for (final input in [
      file('$paid\n$refund', days: null),
      file(''),
      file(paid.replaceFirst('11-02', '11-31')),
      file(paid.replaceFirst('支付成功', '未知')),
      file(paid, header: '共2笔交易\n$wx'),
      file(paid, header: '支出：1笔 24.00元\n$wx'),
      for (final invalid in ['0', '-1', '1e2', '12.345', '1,2'])
        file(paid.replaceFirst('24.01', invalid)),
    ]) {
      expect(input.issues, isNotEmpty);
      await expectLater(import(input), throwsStateError);
    }
    expect(book.version, 0);
    expect(file(paid.replaceFirst('24.01', '-1')).issues.first.line, 3);
    await import(file(paid, days: null));
    expect(book.report(nov, platform: Platform.wechat).complete, isFalse);
    expect(book.compare(nov, goalCents: 100).met, isNull);
  });

  test('T02 中性免押、解冻保留零金额，不计入消费或收入', () async {
    final fileData = file(
      '2026-11-01 01:01:01,其他,不计收支,0.00,解冻成功,1,解冻\n'
      '2026-11-02 01:01:01,其他,不计收支,0.00,芝麻免押下单成功,2,免押',
      header: ali,
    );
    await import(fileData);
    final report = book.report(nov, platform: Platform.alipay);
    expect(report.entries.length, 2);
    expect(report.ready, isTrue);
    expect(report.totalCents, 0);
    expect(report.incomeCents, 0);
  });

  test('首次导入按用途计入，模糊转账跳过，纠错后重开保持一致', () async {
    await import(
      file(
        '2026-11-02 12:00:00,商户消费,支出,24,支付成功,11,美团外卖\n'
        '2026-11-02 12:01:00,商户消费,支出,5,支付成功,12,收银台\n'
        '2026-11-02 12:02:00,转账,支出,50,支付成功,13,晚餐\n'
        '2026-11-02 12:03:00,红包,收入,5,支付成功,14,红包\n'
        '2026-11-02 12:04:00,二维码付款,支出,10,支付成功,15,学校食堂\n'
        '2026-11-02 12:05:00,工资,收入,100,支付成功,16,工资',
      ),
    );
    await import(file(aliPaid, header: ali));
    await reopen();
    final r = book.report(nov);
    expect(r.totalCents, 6301);
    expect(r.dailyFor(Category.food, detail: '外卖'), 2400);
    expect(r.pending.length, 2);
    expect(r.spendingRatioText, '63.01%（暂算）');
    final guessed = r.entries.singleWhere((e) => e.decision.suggested);
    expect(guessed.decision.detail, '食堂');
    await book.review({guessed.id: const Decision(Purpose.transfer)});
    await reopen();
    expect(book.report(nov).totalCents, 5301);
    expect(book.rows[guessed.id]!.manual, true);
  });

  test('T03 半月补全、旧文件重放、状态变更、保留人工更正和备注', () async {
    final old = file(paid.replaceFirst('支付成功', '处理中'), days: 15);
    final full = file('$paid\n${paid.replaceFirst('00001', '00002')}');
    await import(old);
    final id = book.rows.keys.single;
    await book.review({id: expense}, notes: {id: '测试备注'});
    final plan = book.preview(full);
    expect(plan.count(ChangeKind.update), 1);
    expect(plan.count(ChangeKind.add), 1);
    expect(book.report(nov).unsettled[id], 2401);
    await book.confirm(plan);
    final version = book.version;
    await reopen();
    await import(old);
    await import(full);
    expect(book.version, version);
    expect(book.report(nov).totalCents, 4802);
    expect(book.rows[id]!.note, '测试备注');
    expect(book.rows[id]!.decision.detail, '外卖');
    expect(book.rows.length, 2);
    expect(book.report(nov, platform: Platform.wechat).complete, isTrue);
    await import(file(paid, days: 12));
    expect(book.rows.length, 2);
    expect(book.report(nov, platform: Platform.wechat).complete, isTrue);
  });

  test('T03 取消、过期预览、同单号金额冲突不写入', () async {
    final cancelled = book.preview(file(paid))..cancel();
    await expectLater(book.confirm(cancelled), throwsStateError);
    final stale = book.preview(file(paid));
    await import(file(paid));
    await expectLater(book.confirm(stale), throwsStateError);
    final conflict = book.preview(file(paid.replaceFirst('24.01', '50')));
    expect(conflict.count(ChangeKind.conflict), 1);
    await expectLater(book.confirm(conflict), throwsStateError);
    expect(book.version, 1);
  });

  test('T03 真实 SQLite 在写入记录后触发异常，整笔事务回滚', () async {
    await import(file(paid));
    final db = await factory.openDatabase(
      path,
      options: OpenDatabaseOptions(singleInstance: false),
    );
    try {
      await db.execute(
        "CREATE TRIGGER interrupt BEFORE INSERT ON records WHEN NEW.id='manifest' BEGIN SELECT RAISE(ABORT, 'test'); END",
      );
      await expectLater(
        import(file(aliPaid, header: ali)),
        throwsA(isA<DatabaseException>()),
      );
      expect(book.version, 1);
    } finally {
      await db.close();
    }
    await reopen();
    expect(book.version, 1);
    expect(book.rows.length, 1);
    expect(book.batches.length, 1);
  });

  test('T04 缺单号不自动合并，重导不增行，同价多笔及不同账号隔离', () async {
    final row = paid.replaceFirst('00001', '');
    await import(file('$row\n$row'));
    await import(file('$row\n$row'));
    expect(book.rows.length, 2);
    final p = book.preview(file(row, days: 15));
    expect(p.count(ChangeKind.uncertain), 1);
    await expectLater(book.confirm(p), throwsStateError);
    await book.confirm(
      p,
      resolve: {p.changes.single.source.line: book.rows.keys.first},
    );
    await import(file(row, days: 15));
    expect(book.rows.length, 2);
    await import(file(paid, scope: 'account2'));
    await import(file(paid, scope: 'account3'));
    expect(book.rows.length, 4);
  });

  test('T07 原单退款状态与单独回款不重复冲减，跨月关联、余额和解绑重启后正确', () async {
    await import(file(paid));
    final id = book.rows.keys.single;
    await book.review({id: expense});
    await import(file(paid.replaceFirst('支付成功', '已退款(¥10.00)')));
    await import(file(refund, days: null));
    final credit = book.rows.keys.firstWhere((key) => key != id);
    expect(book.report(nov).totalCents, 2401);
    await book.link(credit, id, 600);
    await reopen();
    expect(book.report(nov).totalCents, 1801);
    expect(book.report(dec).pending[credit], 400);
    expect(book.report(dec).incomeCents, 0);
    await expectLater(book.link(credit, id, 400), throwsStateError);
    await book.unlink(credit, id);
    await reopen();
    expect(book.report(nov).totalCents, 2401);
    expect(book.report(dec).pending[credit], 1000);
  });

  test('密文保存，错误密钥拒绝打开，旧会话不能覆盖新版本', () async {
    final second = await open();
    try {
      await import(file(paid));
      await expectLater(
        second.confirm(second.preview(file(aliPaid, header: ali))),
        throwsStateError,
      );
    } finally {
      await second.close();
    }
    await book.review({}, notes: {book.rows.keys.single: 'private-sentinel'});
    final bytes = await io.File(path).readAsBytes();
    expect(latin1.decode(bytes), isNot(contains('private-sentinel')));
    await expectLater(
      BillRepository.open(
        path: path,
        key: await AesGcm.with256bits().newSecretKey(),
        factory: factory,
      ),
      throwsStateError,
    );
    await reopen();
    expect(book.rows.values.single.note, 'private-sentinel');
  });

  test('退款原始方向保留不计收支，配对后冲减，删除跨月原单回款恢复待核对', () async {
    final pay = file(paid);
    await import(pay);
    final id = book.rows.keys.single;
    await book.review({id: expense});
    final returns = file(
      '2026-12-02 07:08:09,退款,不计收支,2.00,退款成功,9,退货',
      header: '不计收支：1笔 2.00元\n$ali',
      days: null,
    );
    expect(returns.total(Direction.neutral).cents, 200);
    await import(returns);
    final credit = book.rows.keys.firstWhere((item) => item != id);
    await book.link(credit, id, 200);
    final deletion = book.previewDeleteMonth(nov);
    expect(deletion.months, {nov, dec});
    expect(deletion.linkCount, 1);
    expect(book.report(nov).totalCents, 2201);
    await book.confirmRemoval(deletion);
    await reopen();
    expect(book.report(nov).coverage, isEmpty);
    expect(book.report(dec).pending[credit], 200);
    await book.confirmRemoval(book.previewClearLedger());
    await reopen();
    expect(book.rows, isEmpty);
    expect(book.batches, isEmpty);
  });

  test('删除单笔后重导仅补回该笔，旧预览失效', () async {
    final two = file('$paid\n${paid.replaceFirst('00001', '00002')}');
    await import(two);
    final stale = book.previewClearLedger();
    await book.confirmRemoval(book.previewDeleteEntry(book.rows.keys.first));
    await expectLater(book.confirmRemoval(stale), throwsStateError);
    await reopen();
    final plan = book.preview(two);
    expect(plan.count(ChangeKind.add), 1);
    expect(plan.count(ChangeKind.duplicate), 1);
    await book.confirm(plan);
    expect(book.rows.length, 2);
  });

  test('T17 指南 81 笔从文件经人工确认、AA 与退款到重启后相邻月复盘', () async {
    final original = sample()..link('12-退款-1', '11-耳机-1', 10000);
    final ids = <String, String>{};
    final decisions = <String, Decision>{};
    final links = <Link>{};
    for (final month in [nov, dec]) {
      for (final platform in Platform.values) {
        final report = original.report(month, platform: platform);
        links.addAll(report.links);
        final m = month.month;
        final end = m == 11 ? 30 : 31;
        final csv = StringBuffer(
          '起始时间：[2026-$m-01 00:00:00] 终止时间：[2026-$m-$end 23:59:59]\n',
        );
        csv.writeln(platform == Platform.wechat ? wx : ali);
        for (final row in report.entries) {
          final at = row.at.toIso8601String().substring(0, 19);
          final flow = row.direction == Direction.incoming ? '收入' : '支出';
          final n = ids.length + 1;
          final ref = 'order-$n';
          ids[row.id] = ref;
          decisions[ref] = row.decision;
          final yuan = row.cents ~/ 100;
          csv.writeln('$at,测试,$flow,$yuan,交易成功,$ref,测试商品');
        }
        await import(
          BillFile.parse(utf8.encode(csv.toString()), accountScope: 'test'),
        );
      }
    }
    final local = {
      for (final row in book.rows.entries) row.value.source.reference!: row.key,
    };
    await book.review({
      for (final item in decisions.entries) local[item.key]!: item.value,
    });
    for (final link in links) {
      await book.link(
        local[ids[link.creditId]]!,
        local[ids[link.paymentId]]!,
        link.cents,
      );
    }
    await reopen();
    expect(book.rows.length, 81);
    final result = book.compare(dec, goalCents: 10000);
    expect(result.previous.totalCents, 164000);
    expect(result.previous.dailyCents, 144000);
    expect(result.current.dailyCents, 133800);
    expect(result.dailySavedCents, 10200);
    expect(result.completionBps, 10200);
    expect(result.met, isTrue);
  });

  test('同平台不同账号不拼凑完整月份，比较时核对账号集合', () async {
    await import(file(paid));
    await import(file(paid, scope: 'another', days: 15));
    expect(book.report(nov, platform: Platform.wechat).complete, isFalse);
    await import(file(paid, scope: 'another'));
    await import(
      file(
        paid.replaceFirst('11-02', '12-02').replaceFirst('00001', '00003'),
        header: '起始时间：[2026-12-01 00:00:00] 终止时间：[2026-12-31 23:59:59]\n$wx',
        days: null,
      ),
    );
    await book.review({for (final id in book.rows.keys) id: expense});
    expect(book.report(nov, platform: Platform.wechat).ready, isTrue);
    expect(book.report(dec, platform: Platform.wechat).ready, isTrue);
    final result = book.compare(dec, goalCents: 10, platform: Platform.wechat);
    expect(result.dailySavedCents, isNull);
    expect(result.met, isNull);
  });

  test('Android 通道返回只读密钥缓冲区时能打开并重读加密账本', () async {
    const channel = MethodChannel('shihai/zhizhang');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    final previous = databaseFactoryOrNull;
    databaseFactoryOrNull = factory;
    addTearDown(() {
      messenger.setMockMessageHandler(channel.name, null);
      databaseFactoryOrNull = previous;
    });
    final bytes = Uint8List.fromList(await key.extractBytes());
    messenger.setMockMessageHandler(channel.name, (message) async {
      expect(channel.codec.decodeMethodCall(message!).method, 'storage');
      return channel.codec.encodeSuccessEnvelope({
        'path': path,
        'key': bytes,
      }).asUnmodifiableView();
    });
    await book.close();
    book = await openLocalBills();
    await import(file(paid));
    await book.close();
    book = await openLocalBills();
    expect(book.rows.values.single.source.cents, 2401);
  });

  test('Android 通道模拟取消及返回文件，确认前不入账', () async {
    const channel = MethodChannel('shihai/zhizhang');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    Uint8List? bytes;
    messenger.setMockMethodCallHandler(channel, (call) async {
      expect(call.method, 'select');
      return bytes;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    expect(await selectBill(book, accountScope: 'a'), isNull);
    bytes = utf8.encode('$wx\n$paid\n');
    final preview = await selectBill(book, accountScope: 'a');
    expect(preview!.count(ChangeKind.add), 1);
    expect(book.rows, isEmpty);
    await book.confirm(preview);
    expect(book.rows.length, 1);
  });

  test('数据库记录缺失时拒绝把残缺数据当成完整账本', () async {
    await import(file(paid));
    final db = await factory.openDatabase(
      path,
      options: OpenDatabaseOptions(singleInstance: false),
    );
    try {
      await db.delete(
        'records',
        where: 'id=?',
        whereArgs: [book.rows.keys.single],
      );
    } finally {
      await db.close();
    }
    await expectLater(open(), throwsStateError);
  });

  // 仅在本机显式传入两个文件路径时运行，不打印任何账单字段或路径。
  final wxPath = io.Platform.environment['ZHIZHANG_WX'];
  final aliPath = io.Platform.environment['ZHIZHANG_ALI'];
  if (wxPath != null && aliPath != null) {
    test('本机许可样本：双平台文件汇总、重导及加密库重启一致', () async {
      final files = [
        for (final path in [wxPath, aliPath])
          BillFile.parse(
            await io.File(path).readAsBytes(),
            accountScope: 'local-validation',
          ),
      ];
      for (final bill in files) {
        expect(bill.issues, isEmpty);
        await import(bill);
        final report = book.report(bill.month!, platform: bill.platform);
        expect(report.complete, isTrue);
        expect(report.entries.length, bill.rows.length);
        for (final d in Direction.values) {
          final entries = report.entries.where((e) => e.direction == d);
          expect(entries.length == bill.total(d).count, isTrue);
          expect(
            entries.fold<int>(0, (n, e) => n + e.cents) == bill.total(d).cents,
            isTrue,
          );
        }
      }
      await reopen();
      for (final bill in files) {
        final plan = book.preview(bill);
        expect(plan.count(ChangeKind.duplicate), bill.rows.length);
        await book.confirm(plan);
      }
      expect(book.version, 2);
      expect(
        book.report(files.first.month!).entries.length,
        files.first.rows.length + files.last.rows.length,
      );
      expect(book.report(files.first.month!).complete, isTrue);
    });
  }
}

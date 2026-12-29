import 'package:flutter_test/flutter_test.dart';
import 'package:shihai_client/zhizhang/ledger.dart';

const wx = Platform.wechat;
const ali = Platform.alipay;
final nov = DateTime.utc(2026, 11);
final dec = DateTime.utc(2026, 12);

// 指南 11.1，日期仅用于合成样本，覆盖范围另行声明。
Ledger sample({bool secondPlatform = true, bool halfMonth = false}) {
  final book = Ledger();
  void batch(DateTime month, Platform source, List<Entry> rows) {
    book.addMonth(
      month,
      source,
      rows,
      firstDay: 1,
      lastDay: halfMonth && month == dec
          ? 15
          : DateTime.utc(2026, month.month + 1, 0).day,
    );
  }

  List<Entry> repeat(
    DateTime month,
    Platform source,
    String name,
    int count,
    int yuan, {
    Purpose purpose = Purpose.expense,
    Category category = Category.food,
    bool oneOff = false,
  }) => [
    for (var i = 1; i <= count; i++)
      Entry(
        id: '${month.month}-$name-$i',
        at: month.add(Duration(hours: i)),
        platform: source,
        cents: yuan * 100,
        direction: purpose == Purpose.expense
            ? Direction.outgoing
            : Direction.incoming,
        decision: Decision(
          purpose,
          category: purpose == Purpose.expense ? category : null,
          detail: purpose == Purpose.expense ? name : null,
          oneOff: oneOff,
        ),
      ),
  ];
  batch(nov, wx, [
    ...repeat(nov, wx, '外卖', 20, 24),
    ...repeat(nov, wx, '聚餐', 1, 240),
    ...repeat(nov, wx, '回款', 3, 60, purpose: Purpose.share),
    ...repeat(nov, wx, '耳机', 1, 300, category: Category.shopping, oneOff: true),
  ]);
  for (var i = 1; i <= 3; i++) {
    book.link('11-回款-$i', '11-聚餐-1', 6000);
  }
  void alipay(DateTime month, int meals, int shopping) {
    batch(month, ali, [
      ...repeat(month, ali, '食堂', meals, 12),
      ...repeat(month, ali, '奶茶', 4, 15),
      ...repeat(month, ali, '生活缴费', 1, 300, category: Category.living),
      ...repeat(month, ali, '购物', 1, shopping, category: Category.shopping),
      ...repeat(month, ali, '生活费', 1, 2000, purpose: Purpose.income),
    ]);
  }

  alipay(nov, 10, 420);
  batch(dec, wx, [
    ...repeat(dec, wx, '退款', 1, 100, purpose: Purpose.refund),
    ...repeat(dec, wx, '外卖', 14, 24),
    ...repeat(dec, wx, '聚餐', 1, 60),
  ]);
  if (secondPlatform) alipay(dec, 16, 390);
  return book;
}

void main() {
  late Ledger book;
  setUp(() {
    book = sample();
  });
  test('T01 分平台与合并，T07 一次性退款修正原月，保留到账月流水', () {
    final before = book.report(nov);
    expect(before.entries.length, 42);
    expect(book.report(nov, platform: wx).totalCents, 84000);
    expect(book.report(nov, platform: ali).totalCents, 90000);
    expect(
      (
        before.totalCents,
        before.oneOffCents,
        before.dailyCents,
        before.incomeCents,
        before.balanceCents,
        before.spendingBps,
      ),
      (174000, 30000, 144000, 200000, 26000, 8700),
    );
    expect(book.report(dec).pending, {'12-退款-1': 10000});
    book.link('12-退款-1', '11-耳机-1', 10000);
    final after = book.report(nov);
    final current = book.report(dec);
    expect(book.report(nov, platform: wx).totalCents, 74000);
    expect(book.report(nov, platform: ali).totalCents, 90000);
    expect(book.report(dec, platform: wx).totalCents, 39600);
    expect(book.report(dec, platform: ali).totalCents, 94200);
    expect(
      (
        after.totalCents,
        after.oneOffCents,
        after.dailyCents,
        after.incomeCents,
        after.balanceCents,
        after.spendingBps,
      ),
      (164000, 20000, 144000, 200000, 36000, 8200),
    );
    expect(
      (
        current.totalCents,
        current.oneOffCents,
        current.dailyCents,
        current.incomeCents,
        current.balanceCents,
        current.spendingBps,
      ),
      (133800, 0, 133800, 200000, 66200, 6690),
    );
    expect(current.entries.length, 39);
    expect(current.entries.first.cents, 10000);
    expect(current.entries.first.at.month, 12);
    expect(after.netCents['11-耳机-1'], 20000);
    expect(before.totalCents, 174000);
    expect(after.version, greaterThan(before.version));
    book.unlink('12-退款-1', '11-耳机-1');
    expect(book.report(nov).totalCents, 174000);
    expect(book.report(dec).pending, {'12-退款-1': 10000});
  });
  test('T17 总额降 302 元，日常省 102 元，其中餐饮 72 元、购物 30 元', () {
    expect(book.compare(dec, goalCents: 10000).met, isNull);
    book.link('12-退款-1', '11-耳机-1', 10000);
    final result = book.compare(dec, goalCents: 10000);
    expect(result.totalSavedCents, 30200);
    expect(result.dailySavedCents, 10200);
    expect(result.completionBps, 10200);
    expect(result.met, isTrue);
    expect(
      result.previous.dailyFor(Category.food) -
          result.current.dailyFor(Category.food),
      7200,
    );
    expect(
      result.previous.dailyFor(Category.shopping) -
          result.current.dailyFor(Category.shopping),
      3000,
    );
    expect(result.previous.dailyFor(Category.food, detail: '奶茶'), 6000);
    expect(result.current.dailyFor(Category.food, detail: '奶茶'), 6000);
    expect(book.compare(dec, goalCents: 10201).met, isFalse);
  });
  test('T17 缺平台不能宣布合并达标，可选择共同平台', () {
    final partial = sample(secondPlatform: false)
      ..link('12-退款-1', '11-耳机-1', 10000);
    final both = partial.compare(dec, goalCents: 10000);
    expect(both.current.missingPlatforms, {ali});
    expect(both.totalSavedCents, isNull);
    expect(both.dailySavedCents, isNull);
    expect(both.completionBps, isNull);
    expect(both.met, isNull);
    final wechat = partial.compare(dec, goalCents: 10000, platform: wx);
    expect(wechat.dailySavedCents, 14400);
    expect(wechat.met, isTrue);
    expect(wechat.current.spendingBps, isNull);
  });
  test('T17 半月只能暂算，首月无对照，零目标无完成率', () {
    final half = sample(halfMonth: true)..link('12-退款-1', '11-耳机-1', 10000);
    expect(half.compare(dec, goalCents: 10000).met, isNull);
    expect(half.report(dec).partialPlatforms, {wx, ali});
    expect(half.report(dec).spendingBps, isNull);
    expect(book.compare(nov, goalCents: 10000).dailySavedCents, isNull);
    book.link('12-退款-1', '11-耳机-1', 10000);
    expect(book.compare(dec, goalCents: 0).completionBps, isNull);
  });
}

import 'package:flutter_test/flutter_test.dart';
import 'package:shihai_client/zhizhang/ledger.dart';

const wx = Platform.wechat;
const ali = Platform.alipay;
final jan = DateTime.utc(2027, 1);
final dec = DateTime.utc(2026, 12);
const food = Decision(Purpose.expense, category: Category.food);
Entry row(
  String id,
  int cents, {
  Decision decision = food,
  Platform platform = wx,
  Direction direction = Direction.outgoing,
  Status status = Status.settled,
  DateTime? at,
}) => Entry(
  id: id,
  at: at ?? jan,
  platform: platform,
  cents: cents,
  direction: direction,
  status: status,
  decision: decision,
);
Entry credit(String id, int cents, Purpose purpose, {Platform platform = wx}) =>
    row(
      id,
      cents,
      direction: Direction.incoming,
      decision: Decision(purpose),
      platform: platform,
    );

void main() {
  late Ledger book;
  setUp(() {
    book = Ledger();
  });
  MonthReport report() => book.report(jan, platform: wx);
  void add(List<Entry> rows) =>
      book.addMonth(jan, wx, rows, firstDay: 1, lastDay: 31);

  test('T05 待确认、跳过、未结算单列，失败关闭不入账，批量核对及撤销', () {
    const unknown = Decision(Purpose.pending);
    add([
      row('红包', 105, decision: unknown),
      credit('转账', 2001, Purpose.pending),
      credit('借款', 1100, Purpose.loan),
      row('自转', 800, decision: const Decision(Purpose.transfer)),
      row('忽略', 99, decision: const Decision(Purpose.ignored)),
      row('处理中', 110, status: Status.processing),
      row('失败', 100, status: Status.failed),
      row('关闭', 100, status: Status.closed),
    ]);
    expect(report().pending, {'红包': 105, '转账': 2001});
    expect(report().ignored, {'忽略': 99});
    expect(report().unsettled, {'处理中': 110});
    expect(report().totalCents, 0);
    expect(report().incomeCents, 0);
    expect(report().spendingBps, isNull);
    final undo = book.review({
      '红包': const Decision(Purpose.expense, category: Category.social),
      '转账': const Decision(Purpose.income),
    });
    expect(report().pending, isEmpty);
    expect(report().totalCents, 105);
    expect(report().incomeCents, 2001);
    expect(report().balanceCents, 1896);
    book.review(undo);
    expect(report().pending.length, 2);
    expect(report().incomeCents, 0);
  });
  test('T05 批量核对校验方向，失败时整批不变，确认一次性后仅扣日常', () {
    add([row('a', 199), row('b', 10)]);
    const once = Decision(
      Purpose.expense,
      category: Category.food,
      oneOff: true,
    );
    expect(
      () => book.review({'a': once, 'b': const Decision(Purpose.income)}),
      throwsArgumentError,
    );
    expect(report().dailyCents, 209);
    book.review({'a': once});
    expect(report().dailyCents, 10);
    expect(report().totalCents, 209);
    expect(Category.values.length, 8);
  });
  test('T06 AA 240 - 3×60，解绑一笔，不能重复抵扣或改成收入', () {
    add([
      row('dinner', 24000),
      row('other', 6000),
      for (var i = 0; i < 3; i++) credit('s$i', 6000, Purpose.share),
    ]);
    for (var i = 0; i < 3; i++) {
      book.link('s$i', 'dinner', 6000);
    }
    expect(report().netCents['dinner'], 6000);
    expect(report().incomeCents, 0);
    expect(() => book.link('s0', 'other', 6000), throwsStateError);
    expect(() => book.link('s0', 'dinner', 6000), throwsStateError);
    expect(
      () => book.review({'s0': const Decision(Purpose.income)}),
      throwsStateError,
    );
    book.unlink('s0', 'dinner');
    expect(report().netCents['dinner'], 12000);
    expect(report().pending, {'s0': 6000});
    expect(report().incomeCents, 0);
  });
  test('T06 跨平台拆分，剩余分单列，承担额归原单平台', () {
    add([row('x', 201), row('y', 103)]);
    book.addMonth(
      jan,
      ali,
      [credit('s', 301, Purpose.share, platform: ali)],
      firstDay: 1,
      lastDay: 31,
    );
    book.link('s', 'x', 200);
    expect(book.report(jan, platform: ali).pending, {'s': 101});
    expect(() => book.link('s', 'y', 102), throwsStateError);
    book.link('s', 'y', 101);
    expect(report().totalCents, 3);
    expect(book.report(jan).totalCents, 3);
    expect(book.report(jan, platform: ali).incomeCents, 0);
    expect(report().links.length, 2);
    expect(book.report(jan).pending, isEmpty);
  });
  test('T07 多笔部分退款至全退，未匹配退款留待核对', () {
    add([
      row('x', 1001),
      credit('a', 999, Purpose.refund),
      credit('b', 2, Purpose.refund),
      credit('unknown', 1, Purpose.refund),
    ]);
    book.link('a', 'x', 999);
    expect(report().totalCents, 2);
    book.link('b', 'x', 2);
    expect(report().totalCents, 0);
    expect(report().incomeCents, 0);
    expect(report().pending, {'unknown': 1});
    expect(() => book.link('unknown', 'x', 1), throwsStateError);
    expect(() => book.link('unknown', 'missing', 1), throwsArgumentError);
  });
  test('T07 退款与分摊共享原单上限，冲突不自动扣成负数', () {
    add([
      row('x', 100),
      credit('a', 80, Purpose.share),
      credit('b', 40, Purpose.refund),
    ]);
    book.link('a', 'x', 80);
    expect(() => book.link('b', 'x', 40), throwsStateError);
    expect(report().totalCents, 20);
    expect(report().pending, {'b': 40});
    book.unlink('a', 'x');
    book.link('b', 'x', 40);
    book.link('a', 'x', 60);
    expect(report().pending, {'a': 20});
    expect(report().totalCents, 0);
  });
  test('T07 无效关联和非正金额不会改变账本', () {
    add([
      row('x', 100),
      credit('income', 90, Purpose.income),
      credit('r', 50, Purpose.refund),
      row('failed', 100, status: Status.failed),
      row('later', 100, at: DateTime.utc(2027, 1, 2)),
    ]);
    final v = report().version;
    for (final target in ['failed', 'later', 'income']) {
      expect(() => book.link('r', target, 10), throwsArgumentError);
    }
    expect(() => book.link('r', 'x', 0), throwsArgumentError);
    expect(() => book.link('income', 'x', 10), throwsArgumentError);
    expect(report().version, v);
  });
  test('同价不同 ID 保留，重复本地 ID、错月、错平台、无效金额整批拒绝', () {
    add([row('a', 100), row('b', 100)]);
    for (final bad in [
      row('a', 100),
      row('c', 10, at: dec),
      row('p', 5, platform: ali),
      row('z', -5),
    ]) {
      expect(() => add([row('new', 5), bad]), throwsArgumentError);
    }
    expect(report().totalCents, 200);
    expect(report().entries.length, 2);
  });
  test('T01 后补同月支付宝，旧快照不变，明细与覆盖日期均只读', () {
    add([row('x', 333)]);
    final original = book.report(jan);
    expect(original.missingPlatforms, {ali});
    expect(original.totalCents, 333);
    book.addMonth(
      jan,
      ali,
      [row('y', 333, platform: ali)],
      firstDay: 1,
      lastDay: 31,
    );
    expect(book.report(jan).totalCents, 666);
    expect(book.report(jan).complete, isTrue);
    expect(original.missingPlatforms, {ali});
    expect(() => original.entries.clear(), throwsUnsupportedError);
    expect(() => original.coverage[wx]!.clear(), throwsUnsupportedError);
    expect(() => original.netCents.clear(), throwsUnsupportedError);
  });
  test('T17 覆盖中间缺一天不可判定，补齐后再判断，拒绝非法日期范围', () {
    book.addMonth(dec, wx, [row('x', 500, at: dec)], firstDay: 1, lastDay: 31);
    book.addMonth(jan, wx, [], firstDay: 1, lastDay: 14);
    book.addMonth(jan, wx, [], firstDay: 16, lastDay: 31);
    expect(book.compare(jan, platform: wx, goalCents: 500).met, isNull);
    expect(
      () => book.addMonth(jan, wx, [], firstDay: 15, lastDay: 32),
      throwsArgumentError,
    );
    expect(() => book.addMonth(jan, wx, [], firstDay: 15), throwsArgumentError);
    expect(report().coverage[wx], hasLength(30));
    book.addMonth(jan, wx, [], firstDay: 15, lastDay: 15);
    final result = book.compare(jan, platform: wx, goalCents: 500);
    expect(result.met, isTrue);
    expect(result.dailyChangeBps, -10000);
  });
  test('T17 还差一分时即便显示比例四舍五入到 100% 也不算达标', () {
    book.addMonth(
      dec,
      wx,
      [row('x', 30000, at: dec)],
      firstDay: 1,
      lastDay: 31,
    );
    add([row('y', 1)]);
    final result = book.compare(jan, platform: wx, goalCents: 30000);
    expect(result.dailySavedCents, 29999);
    expect(result.completionBps, 10000);
    expect(result.met, isFalse);
  });
  test('T07 跨年退款改动日常基准，原单重分类后重算，旧结果保留', () {
    book.addMonth(dec, wx, [row('x', 205, at: dec)], firstDay: 1, lastDay: 31);
    add([credit('r', 5, Purpose.refund), row('y', 100)]);
    book.link('r', 'x', 5);
    final before = book.compare(jan, platform: wx, goalCents: 100);
    expect(before.met, isTrue);
    expect(before.previous.links.single.creditId, 'r');
    expect(before.current.links.single.paymentId, 'x');
    book.review({
      'x': const Decision(
        Purpose.expense,
        category: Category.shopping,
        oneOff: true,
      ),
    });
    final after = book.compare(jan, platform: wx, goalCents: 100);
    expect(after.previous.oneOffCents, 200);
    expect(after.current.incomeCents, 0);
    expect(after.dailySavedCents, -100);
    expect(after.met, isFalse);
    expect(before.dailySavedCents, 100);
  });
  test('T17 跨年相邻月，已知空月与未知范围不同，收支比例按基点四舍五入', () {
    book.addMonth(dec, wx, [], firstDay: 1, lastDay: 31);
    add([row('x', 1), credit('y', 3, Purpose.income)]);
    final result = book.compare(jan, platform: wx, goalCents: 1);
    expect(result.dailySavedCents, -1);
    expect(result.dailyChangeBps, isNull);
    expect(result.met, isFalse);
    expect(report().spendingBps, 3333);
    book.addMonth(jan, ali, []);
    expect(book.report(jan).partialPlatforms, {ali});
  });
}

part of '../ledger.dart';

enum Platform { wechat, alipay }

enum Direction { incoming, outgoing, neutral }

enum Status { settled, processing, failed, closed }

enum Purpose {
  pending,
  neutral,
  expense,
  income,
  loan,
  transfer,
  ignored,
  share,
  refund;

  bool get isCredit => this == share || this == refund;
}

enum Category {
  food('餐饮美食'),
  shopping('购物消费'),
  transport('交通出行'),
  education('学习教育'),
  entertainment('休闲娱乐'),
  living('日常生活'),
  social('人情社交'),
  other('其他');

  const Category(this.label);
  final String label;
}

/// 用户确认的归属与原始流水分开保存。未判明的用途不归入“其他”。
class Decision {
  const Decision(
    this.purpose, {
    this.category,
    this.detail,
    this.oneOff = false,
    this.suggested = false,
  });
  final Purpose purpose;
  final Category? category;
  final String? detail;
  final bool oneOff;
  final bool suggested;
  bool get unclassified => category == Category.other && detail == '待分类';

  void _validate(Direction direction) {
    if (purpose == Purpose.neutral && direction != Direction.neutral) {
      throw ArgumentError('仅中性交易可标为不计收支');
    }
    if (purpose == Purpose.expense) {
      if (direction != Direction.outgoing || category == null) {
        throw ArgumentError('消费必须是已分类的付款');
      }
    } else if (category != null || detail != null || oneOff) {
      throw ArgumentError('只有消费可指定分类和一次性标记');
    }
    if ((purpose == Purpose.income || purpose.isCredit) &&
        direction != Direction.incoming) {
      throw ArgumentError('收入、退款和分摊回款必须是收款');
    }
  }
}

/// 规范化流水。id 是账本内唯一的本地 ID，at 保留来源日历时间。
/// 退款原单仍按实付全额录入，仅通过已确认关联冲减。
class Entry {
  const Entry({
    required this.id,
    required this.at,
    required this.platform,
    required this.cents,
    required this.direction,
    this.status = Status.settled,
    this.decision = const Decision(Purpose.pending),
  });
  final String id;
  final DateTime at;
  final Platform platform;
  final int cents;
  final Direction direction;
  final Status status;
  final Decision decision;

  Entry _reviewed(Decision next) => Entry(
    id: id,
    at: at,
    platform: platform,
    cents: cents,
    direction: direction,
    status: status,
    decision: next,
  );
}

/// 同一收款可拆给不同原单，同一对只保存一笔确认分配。
typedef Link = ({String creditId, String paymentId, int cents});

DateTime _month(DateTime date) => DateTime.utc(date.year, date.month);
int _days(DateTime month) => DateTime.utc(month.year, month.month + 1, 0).day;

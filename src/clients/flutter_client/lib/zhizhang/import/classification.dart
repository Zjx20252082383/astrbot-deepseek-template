part of 'repository.dart';

/// 只在同一平台和账号精确匹配，不从历史拼接描述猜测商家。
typedef RuleKey = ({
  Platform platform,
  String account,
  String merchant,
  String product,
});

RuleKey _decodeKey(Map m) => (
  platform: Platform.values.byName(m['platform']),
  account: m['account'] as String,
  merchant: m['merchant'] as String,
  product: m['product'] as String,
);

extension RuleFields on RuleKey {
  Map<String, String> toMap() => {
    'platform': platform.name,
    'account': account,
    'merchant': merchant,
    'product': product,
  };
}

extension LocalClassification on BillRepository {
  Map<RuleKey, Decision> get rules => Map.unmodifiable(_book.rules);
  RuleKey keyOf(String id) {
    final saved = _book.rows[id]!, batch = _book.batches[saved.batch]!;
    return (
      platform: batch.platform,
      account: batch.account,
      merchant: saved.source.merchant,
      product: saved.source.product,
    );
  }

  Decision? suggestion(BillFile file, SourceRow row) {
    if (row.status != Status.settled ||
        row.refund ||
        row.direction == Direction.neutral) {
      return null;
    }
    if (row.direction == Direction.incoming) {
      if (_income.hasMatch(row.kind) || _income.hasMatch(row.product)) {
        if (!_ambiguous.hasMatch(row.kind)) {
          return const Decision(Purpose.income);
        }
      }
      return null;
    }
    if (_ambiguous.hasMatch(row.kind) || _ambiguous.hasMatch(row.product)) {
      return null;
    }
    return _book.rules[(
          platform: file.platform,
          account: file.account,
          merchant: row.merchant,
          product: row.product,
        )] ??
        _classifyPayment(row);
  }

  Set<String> detailsFor(Category category) => {
    ...?_book.details[category],
    for (final d in [
      ..._book.rows.values.map((r) => r.decision),
      ..._book.rules.values,
    ])
      if (d.category == category && d.detail != null) d.detail!,
  };

  Future<void> changeRule(RuleKey key, Decision? value) async {
    if (!_book.rules.containsKey(key)) throw StateError('规则已失效');
    final next = _book.copy();
    if (value == null) {
      next.rules.remove(key);
    } else {
      if (value.purpose != Purpose.expense ||
          value.category == null ||
          value.oneOff) {
        throw ArgumentError('只能保存消费分类');
      }
      next.rules[key] = value;
    }
    await _commit(next);
  }

  /// 统一迁移已使用的名称，包括历史人工分类和将来的分类规则。
  Future<void> changeDetail(
    Category category, {
    String? from,
    required String to,
  }) async {
    to = to.trim();
    if (to.isEmpty || (from != null && !detailsFor(category).contains(from))) {
      throw ArgumentError('需要有效的分类名称');
    }
    final next = _book.copy();
    (next.details[category] ??= {})
      ..remove(from)
      ..add(to);
    if (from != null) {
      Decision migrate(Decision d) => d.category == category && d.detail == from
          ? Decision(
              d.purpose,
              category: category,
              detail: to,
              oneOff: d.oneOff,
              suggested: d.suggested,
            )
          : d;
      next.rows.updateAll(
        (_, r) => SavedRow._(
          r.batch,
          r.source,
          migrate(r.decision),
          r.note,
          r.manual,
        ),
      );
      next.rules.updateAll((_, d) => migrate(d));
    }
    await _commit(next);
  }

  Future<void> deleteUnusedDetail(Category category, String name) async {
    if ([
      ..._book.rows.values.map((r) => r.decision),
      ..._book.rules.values,
    ].any((d) => d.category == category && d.detail == name)) {
      throw StateError('已使用的分类必须先迁移');
    }
    final next = _book.copy();
    next.details[category]?.remove(name);
    await _commit(next);
  }
}

// 先看交易类型，再看商品。备注中的用途、平台名称本身不能证明发生了消费。
final _ambiguous = RegExp(
  '转账|转帐|红包|借款|借还|还款|提现|理财|转入|转出|基金|余额宝|零钱通|退款|代付|分摊|亲属卡|信用卡还|充值到零钱|AA收款|群收款|投资|保险理赔',
);
final _income = RegExp(r'^(工资|薪资|工资薪金|工资收入|工资发放|代发工资|奖金|奖学金|劳务报酬|兼职收入)$');
final _payment = RegExp(
  '商户消费|商家消费|商家收款码|商户收款码|商户付款|商家付款|线上消费|线下消费|扫码消费|消费支出|购物消费',
);
const _platformKinds = {
  '餐饮美食': Category.food,
  '美食': Category.food,
  '餐饮': Category.food,
  '交通出行': Category.transport,
  '出行交通': Category.transport,
  '教育培训': Category.education,
  '学习教育': Category.education,
  '文化教育': Category.education,
  '休闲娱乐': Category.entertainment,
  '文化休闲': Category.entertainment,
  '生活服务': Category.living,
  '住房物业': Category.living,
  '生活缴费': Category.living,
  '医疗健康': Category.living,
  '通讯物流': Category.living,
  '日常生活': Category.living,
  '日用百货': Category.shopping,
  '服饰装扮': Category.shopping,
  '数码电器': Category.shopping,
  '美容美发': Category.shopping,
  '购物消费': Category.shopping,
  '家居家装': Category.shopping,
  '人情社交': Category.social,
};
final _signals = <(RegExp, Category, String?)>[
  (RegExp('奶茶|茶百道|蜜雪冰城|喜茶|霸王茶姬|沪上阿姨|茶颜悦色'), Category.food, '奶茶'),
  (RegExp('咖啡|瑞幸|星巴克'), Category.food, '咖啡'),
  (RegExp('食堂|学生餐厅|校园餐厅'), Category.food, '食堂'),
  (RegExp('外卖|饿了么送餐|餐饮配送'), Category.food, '外卖'),
  (
    RegExp('午饭|午餐|早餐|晚餐|晚饭|餐馆|餐厅|面馆|饭店|火锅|汉堡|小吃|肯德基|麦当劳|沙县|麻辣烫|饮料|便利餐'),
    Category.food,
    null,
  ),
  (
    RegExp('地铁|公交|打车|网约车|滴滴出行|铁路客票|火车票|骑行|停车费|共享单车|铁路12306'),
    Category.transport,
    null,
  ),
  (RegExp('教材|学费|书店|课程费|考试费|教辅|学习资料|参考书'), Category.education, null),
  (RegExp('电影票|影城|游戏充值|视频会员|音乐会员|电影院'), Category.entertainment, null),
  (RegExp('水电费|电费|水费|燃气费|房租|话费|宽带费|物业费|洗衣费|校园网|医院|药房'), Category.living, null),
  (RegExp('超市|便利店|耳机|服装|文具|洗衣液|日用品|百货'), Category.shopping, null),
];

Decision? _classifyPayment(SourceRow row) {
  final category = _platformKinds[row.kind];
  final evidence = [row.product, row.merchant, row.kind];
  for (final text in evidence) {
    for (final (pattern, group, detail) in _signals) {
      if (!pattern.hasMatch(text)) continue;
      if (category != null && category != group) {
        return Decision(Purpose.expense, category: category, suggested: true);
      }
      // 纯商家线索或不明扫码付款需要复核，仍计入已识别的消费。
      return Decision(
        Purpose.expense,
        category: group,
        detail: detail,
        suggested:
            category == null &&
            (text != row.product || !_payment.hasMatch(row.kind)),
      );
    }
  }
  if (category != null) return Decision(Purpose.expense, category: category);
  if (_payment.hasMatch(row.kind)) {
    return const Decision(
      Purpose.expense,
      category: Category.other,
      detail: '待分类',
    );
  }
  return null;
}

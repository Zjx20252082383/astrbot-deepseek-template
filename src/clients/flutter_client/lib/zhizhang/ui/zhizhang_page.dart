import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter/foundation.dart'
    show defaultTargetPlatform, TargetPlatform, kIsWeb, ValueListenable;

import '../analysis/engine.dart';
import '../conversation/client.dart';
import '../conversation/controller.dart';
import '../privacy/consent.dart';

import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../import/android.dart';
import '../import/bill.dart';
import '../import/november.dart';
import '../import/repository.dart';
import '../ledger.dart';

part 'overview.dart';
part 'analysis.dart';
part 'savings.dart';
part 'import_preview.dart';
part 'details.dart';
part 'review.dart';
part 'allocation.dart';
part 'settings.dart';

typedef BillPicker = Future<ImportPreview?> Function(
  BillRepository book, {
  required String accountScope,
});

/// 独立路由拥有本次账本会话。测试可以替换打开方式和文件选择器。
class ZhizhangPage extends StatefulWidget {
  const ZhizhangPage({
    super.key,
    this.open = openLocalBills,
    this.demo = false,
    this.analysisClient,
    this.clientListenable,
    this.onConnectAi,
    this.pick = selectBill,
  }) : sampleFiles = false;

  const ZhizhangPage.sampleFiles({
    super.key,
    this.open = openSampleFiles,
    this.pick = selectBill,
    this.analysisClient,
    this.clientListenable,
    this.onConnectAi,
  }) : demo = true,
       sampleFiles = true;

  final bool sampleFiles;
  final Future<BillRepository> Function() open;
  final BillPicker pick;
  final bool demo;

  /// 测试或独立入口直接给好的电脑端客户端。
  final AnalysisClient? analysisClient;

  /// 正式入口在后台恢复配对时，客户端可能晚于账本打开到达，用它热更新对话。
  final ValueListenable<AnalysisClient?>? clientListenable;

  /// 「分析与隐私」里打开可选的电脑配对页；为空则不显示该入口（测试/离线包）。
  final Future<void> Function()? onConnectAi;
  @override
  State<ZhizhangPage> createState() => _PageState();
}

const _ink = Color(0xff192e58),
    _sea = Color(0xff146e73),
    _blue = Color(0xff465bbc);
String _money(int n) =>
    '${n < 0 ? "−" : ""}¥${n.abs() ~/ 100}.${(n.abs() % 100).toString().padLeft(2, "0")}';
String _percent(int bp) =>
    '${bp < 0 ? "−" : ""}${bp.abs() ~/ 100}.${(bp.abs() % 100).toString().padLeft(2, "0")}%';
String _month(DateTime m) => '${m.year}年${m.month}月';
String _time(DateTime t) =>
    t.toIso8601String().substring(0, 19).replaceFirst('T', ' ');
String _platform(Platform? p) => switch (p) {
  Platform.wechat => '微信',
  Platform.alipay => '支付宝',
  null => '合并',
};
String _direction(Direction d) => ['原始收款', '原始付款', '不计收支'][d.index];
String _purpose(Purpose p) => [
  '待核对',
  '不计收支',
  '消费',
  '收入',
  '借还款',
  '自有资金转移',
  '暂时忽略',
  'AA 回款',
  '退款',
][p.index];
String _label(Decision d) => [
  d.category?.label ?? _purpose(d.purpose),
  ?d.detail,
  if (d.oneOff) '一次性',
].join(' · ');
String _description(SourceRow s) =>
    s.description.isEmpty ? s.rawStatus : s.description;
int _sum(Iterable<int> amounts) => amounts.fold(0, (a, b) => a + b);

Future<bool> _ask(
  BuildContext context,
  String title,
  String message, {
  String action = '确认',
}) async =>
    await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        scrollable: true,
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(action),
          ),
        ],
      ),
    ) ??
    false;

typedef _Filter = ({String title, bool Function(MonthReport, Entry) includes});

class _PageState extends State<ZhizhangPage> {
  BillRepository? _book;
  BillRepository get book => _book!;
  AnalysisClient? _client;
  late Map<String, SavedRow> rows;
  late Map<String, ImportBatch> batches;
  late List<DateTime> months;
  DateTime? month;
  Platform? platform;
  _Filter? filter;
  bool busy = false, failed = false;
  String? notice;
  String account = '常用账号';
  late Conversation dialog;
  bool analyzing = false, chat = false, daily = false;
  DateTime? origin;
  int? lastVersion;
  Analysis? snapshot;
  int visibleTurns = 12;
  final input = TextEditingController();
  static const privacy = MethodChannel('shihai/zhizhang');
  bool get sampleFiles => widget.sampleFiles;
  bool get android =>
      !kIsWeb &&
      defaultTargetPlatform == TargetPlatform.android &&
      (widget.open == openLocalBills || widget.demo);
  bool protected = false;
  Analysis get analysis {
    final old = snapshot;
    if (old != null &&
        old.now.version == book.version &&
        old.now.month == month &&
        old.daily == daily &&
        old.platform == platform) {
      return old;
    }
    return snapshot = dialog.analyze(month!, platform, daily);
  }

  @override
  void initState() {
    super.initState();
    _client = widget.analysisClient ?? widget.clientListenable?.value;
    widget.clientListenable?.addListener(_onClientChanged);
    _open();
  }

  /// 后台配对/重连成功后换上新的对话客户端；账本不动，只重建会话与授权状态。
  void _onClientChanged() {
    final next = widget.clientListenable?.value;
    if (!mounted || identical(next, _client)) return;
    setState(() {
      _client = next;
      final opened = _book;
      if (opened != null) {
        dialog.invalidate();
        snapshot = null;
        dialog = Conversation(opened, _client, syntheticDemo: widget.demo);
      }
    });
  }

  Future<void> _open() async {
    try {
      if (android && !protected) {
        await privacy.invokeMethod<void>('protect', true);
        protected = true;
        if (!mounted) {
          await privacy.invokeMethod<void>('protect', false);
          return;
        }
      }
      final opened = await widget.open();
      if (!mounted) {
        await opened.close();
        return;
      }
      _book = opened;
      dialog = Conversation(
        book,
        _client,
        syntheticDemo: widget.demo,
      );
      if (widget.demo) {
        daily = true;
        analyzing = chat = !sampleFiles;
      }
      setState(_refresh);
    } catch (_) {
      if (mounted) setState(() => failed = true);
    }
  }

  void _refresh() {
    if (lastVersion != null && lastVersion != book.version) {
      dialog.invalidate();
      snapshot = null;
      if (analyzing && filter != null) {
        filter = null;
        month = origin ?? month;
        origin = null;
      }
    }
    lastVersion = book.version;
    if (!book.archiveReady) notice = '分析存储暂不可用，历史记录已隐藏。请重新打开以完成清理。';
    rows = book.rows;
    batches = book.batches;
    months = batches.values.map((b) => b.month).toSet().toList()
      ..sort((a, b) => b.compareTo(a));
    if (!months.contains(month)) {
      month = months.firstOrNull;
      if (month == null) {
        analyzing = false;
        chat = false;
      }
      origin = null;
      filter = null;
      platform = null;
    }
  }

  @override
  void dispose() {
    widget.clientListenable?.removeListener(_onClientChanged);
    input.dispose();
    if (_book != null) dialog.invalidate();
    if (protected) unawaited(privacy.invokeMethod<void>('protect', false));
    unawaited(_book?.close());
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    if (busy) return;
    setState(() {
      busy = true;
      notice = null;
    });
    try {
      await action();
    } on FormatException {
      notice = '无法解析文件，请检查表头、格式和单月导出范围。';
    } catch (_) {
      notice = '操作未完成。请核对关联、候选及账本版本，重新打开并预览。';
    } finally {
      if (mounted) {
        setState(() {
          busy = false;
          _refresh();
        });
      }
    }
  }

  void _update(VoidCallback fn) => setState(fn);
  void _show(String title, bool Function(MonthReport, Entry) includes) {
    setState(() {
      filter = (title: title, includes: includes);
      notice = null;
    });
  }

  void _back() => setState(() {
    if (filter != null) {
      month = origin ?? month;
      origin = null;
    } else if (chat) {
      chat = false;
    } else {
      analyzing = false;
      dialog.invalidate();
    }
    filter = null;
    notice = null;
  });
  void _scope(DateTime? m, Platform? p) => setState(() {
    dialog.invalidate();
    input.clear();
    month = m;
    platform = p;
    notice = null;
  });
  Future<T?> _route<T>(Widget child) =>
      Navigator.push<T>(context, MaterialPageRoute(builder: (_) => child));
  Future<void> _import() async {
    if (widget.demo && !sampleFiles) return;
    final name = sampleFiles
        ? '合成演示'
        : await _route<String>(
            _Account(account, batches.values.map((b) => b.account).toSet()),
          );
    if (name == null || !mounted) return;
    await _run(() async {
      final p = await widget.pick(book, accountScope: name);
      if (p == null) return;
      try {
        if (!mounted) return;
        if (sampleFiles && !isNovemberSample(p.file.digest)) {
          notice = '此处仅接受配套的两份 11 月合成 CSV，请选择原始样例文件。';
          return;
        }
        final resolve = await _route<Map<int, String?>>(
          _Preview(p, rows, book, sampleFiles: sampleFiles),
        );
        if (resolve == null || !mounted) return;
        await book.confirm(p, resolve: resolve);
        analyzing = false;
        chat = false;
        daily = sampleFiles;
        input.clear();
        month = p.file.month;
        platform = null;
        filter = null;
        account = name;
        notice = p.replayed
            ? '文件已导入，未重复记账'
            : '已合并到${_month(month!)}，已自动统计，可直接查看分析。';
      } finally {
        p.cancel();
      }
    });
  }

  Future<void> _remove(RemovalPreview p, String title) async {
    if (!await _ask(
          context,
          title,
          '${p.months.map(_month).join("、")} · 全部涉及的平台\n将删除 ${p.rowCount} 笔流水，解除 ${p.linkCount} 个关联，重新计算受影响月份。未分配的回款将待核对。\n${title.startsWith("清空") ? "同时删除分类、规则、分析记录、省钱方案和授权。" : "同时清理相关报告、对话和省钱方案，保留分类和规则。"}原始文件和独立备份不会删除，重新导入可能恢复交易。',
          action: '确认删除',
        ) ||
        !mounted) {
      return;
    }
    await _run(() async {
      dialog.invalidate();
      input.clear();
      await book.confirmRemoval(p);
      if (title.startsWith('清空')) {
        dialog = Conversation(
          book,
          _client,
          syntheticDemo: widget.demo,
        );
      }
      notice = '已删除并更新本地账本';
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_book == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('识海·知帐')),
        body: Center(
          child: failed
              ? Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const Text('账本打开失败，已保留原库'),
                    FilledButton(
                      onPressed: () {
                        setState(() => failed = false);
                        _open();
                      },
                      child: const Text('重试'),
                    ),
                  ],
                )
              : const CircularProgressIndicator(),
        ),
      );
    }
    final report = month == null
        ? null
        : book.report(month!, platform: platform);
    return PopScope(
      canPop: !busy && filter == null && !analyzing,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && !busy && (filter != null || analyzing)) _back();
      },
      child: Scaffold(
        appBar: AppBar(
          leading: filter == null && !analyzing
              ? null
              : BackButton(onPressed: busy ? null : _back),
          title: Text(
            filter != null
                ? '账单明细'
                : chat
                ? '问${dialog.name}'
                : analyzing
                ? '智能分析'
                : '识海·知帐',
          ),
          actions: [
            if (book.canUndoReview)
              IconButton(
                tooltip: '撤销上次核对',
                onPressed: busy
                    ? null
                    : () => _run(() async {
                        await book.undoReview();
                        notice = '已撤销上次核对';
                      }),
                icon: const Icon(Icons.undo_rounded),
              ),
            if (filter == null && month != null && !analyzing)
              IconButton(
                tooltip: '智能分析',
                onPressed: busy
                    ? null
                    : () => setState(() {
                        analyzing = true;
                      }),
                icon: const Icon(Icons.insights_rounded),
              ),
            if (filter == null && (analyzing || month == null))
              IconButton(
                tooltip: '分析与隐私',
                onPressed: busy ? null : _preferences,
                icon: const Icon(Icons.shield_outlined),
              ),
            if (filter == null &&
                !analyzing &&
                (!widget.demo || sampleFiles)) ...[
              IconButton(
                tooltip: '导入账单',
                onPressed: busy ? null : _import,
                icon: const Icon(Icons.file_upload_outlined),
              ),
              PopupMenuButton<String>(
                enabled: !busy,
                onSelected: (v) async {
                  switch (v) {
                    case '分类与规则':
                      await _route<void>(_Settings(book));
                      if (mounted) setState(_refresh);
                    case '删除整月账单':
                      await _remove(book.previewDeleteMonth(month!), '删除整月账单');
                    case '清空示例账本':
                    case '清空本地账本':
                      await _remove(book.previewClearLedger(), v);
                  }
                },
                itemBuilder: (_) => [
                  for (final v in [
                    '分类与规则',
                    if (month != null) '删除整月账单',
                    if (sampleFiles) '清空示例账本' else '清空本地账本',
                  ])
                    PopupMenuItem(value: v, child: Text(v)),
                ],
              ),
            ],
          ],
        ),
        body: SafeArea(
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 720),
              child: Column(
                children: [
                  if (busy) const LinearProgressIndicator(),
                  if (sampleFiles)
                    const Text('示例账本 · 合成数据', style: TextStyle(color: _sea))
                  else if (widget.demo)
                    Text(
                      _client == null
                          ? const bool.hasEnvironment('ZHIZHANG_CERT')
                                ? '合成账本 · 当前离线'
                                : '合成账本 · 离线演示'
                          : '合成账本 · ${dialog.name}专属对话',
                      style: const TextStyle(color: _sea),
                    ),
                  if (notice != null)
                    Material(
                      color: const Color(0xffe2eafa),
                      child: Row(
                        children: [
                          const SizedBox(width: 16),
                          Expanded(child: Text(notice!)),
                          IconButton(
                            onPressed: () => setState(() => notice = null),
                            icon: const Icon(Icons.close),
                          ),
                        ],
                      ),
                    ),
                  Expanded(
                    child: IgnorePointer(
                      ignoring: busy,
                      child: report == null
                          ? Center(
                              child: SingleChildScrollView(
                                padding: const EdgeInsets.all(28),
                                child: Column(
                                  children: [
                                    const Icon(
                                      Icons.wallet_outlined,
                                      size: 68,
                                      color: _blue,
                                    ),
                                    const SizedBox(height: 24),
                                    const Text(
                                      '从一份月账单开始',
                                      style: TextStyle(
                                        fontSize: 22,
                                        fontWeight: FontWeight.w700,
                                        color: _ink,
                                      ),
                                    ),
                                    Padding(
                                      padding: const EdgeInsets.symmetric(
                                        vertical: 16,
                                      ),
                                      child: Text(
                                        sampleFiles
                                            ? '请选择配套的微信和支付宝合成 CSV，分两次导入。'
                                            : '选择微信或支付宝的单月账单。\n先在本机预览，确认后才会保存。',
                                        textAlign: TextAlign.center,
                                      ),
                                    ),
                                    FilledButton.icon(
                                      onPressed: _import,
                                      icon: const Icon(Icons.add),
                                      label: const Text('选择账单文件'),
                                    ),
                                  ],
                                ),
                              ),
                            )
                          : filter == null
                          ? analyzing
                                ? _analysisBody(analysis)
                                : _overview(report)
                          : _Details(this, report, filter!),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

import 'dart:convert';

import 'package:cryptography/cryptography.dart';
import 'package:sqflite/sqflite.dart';

import '../ledger.dart';
import '../analysis/archive.dart';
import 'bill.dart';
import 'storage.dart';

part 'preview.dart';
part 'removal.dart';
part 'classification.dart';

class ImportBatch {
  ImportBatch._(
    this.platform,
    this.account,
    this.digest,
    this.month,
    this.firstDay,
    this.lastDay,
    this.count,
    this.added,
    this.updated,
  );
  final Platform platform;
  final String account, digest;
  final DateTime month;
  final int? firstDay, lastDay;
  final int count, added, updated;

  String _encode() => jsonEncode({
    'parser': 1,
    'platform': platform.name,
    'account': account,
    'digest': digest,
    'month': month.toIso8601String(),
    'first': firstDay,
    'last': lastDay,
    'count': count,
    'added': added,
    'updated': updated,
  });
  factory ImportBatch._decode(Map m) => ImportBatch._(
    Platform.values.byName(m['platform']),
    m['account'],
    m['digest'],
    DateTime.parse(m['month']),
    m['first'],
    m['last'],
    m['count'],
    m['added'],
    m['updated'],
  );
}

class SavedRow {
  SavedRow._(this.batch, this.source, this.decision, this.note, this.manual);
  final String batch;
  final SourceRow source;
  final Decision decision;
  final String note;
  final bool manual;

  String _encode() => jsonEncode({
    'batch': batch,
    'line': source.line,
    'at': source.at.toIso8601String(),
    'cents': source.cents,
    'direction': source.direction.name,
    'status': source.status.name,
    'raw': source.rawStatus,
    'description': source.description,
    'kind': source.kind,
    'merchant': source.merchant,
    if (decision.suggested) 'suggested': true,
    'product': source.product,
    'reference': source.reference,
    'refund': source.refund,
    'purpose': decision.purpose.name,
    'category': decision.category?.name,
    'detail': decision.detail,
    'oneOff': decision.oneOff,
    'note': note,
    'manual': manual,
  });
  factory SavedRow._decode(Map m) => SavedRow._(
    m['batch'],
    SourceRow(
      line: m['line'],
      at: DateTime.parse(m['at']),
      cents: m['cents'],
      direction: Direction.values.byName(m['direction']),
      status: Status.values.byName(m['status']),
      rawStatus: m['raw'],
      description: m['description'],
      kind: m['kind'] ?? '',
      merchant: m['merchant'] ?? '',
      product: m['product'] ?? '',
      reference: m['reference'],
      refund: m['refund'],
    ),
    Decision(
      Purpose.values.byName(m['purpose']),
      category: m['category'] == null
          ? null
          : Category.values.byName(m['category']),
      detail: m['detail'],
      oneOff: m['oneOff'],
      suggested: m['suggested'] ?? false,
    ),
    m['note'],
    m['manual'],
  );
}

class _Book {
  _Book();
  final removed = <String, int>{};
  final batches = <String, ImportBatch>{};
  final rows = <String, SavedRow>{};
  final links = <String, Link>{};
  final rules = <RuleKey, Decision>{};
  final details = <Category, Set<String>>{};
  _Book copy() => _Book()
    ..removed.addAll(removed)
    ..rules.addAll(rules)
    ..details.addAll(details.map((c, names) => MapEntry(c, {...names})))
    ..batches.addAll(batches)
    ..rows.addAll(rows)
    ..links.addAll(links);
  factory _Book.decode(Map<String, String> records) {
    final data = _Book();
    records.forEach((id, value) {
      final m = jsonDecode(value) as Map;
      switch (id[0]) {
        case 'x':
          data.removed.addAll(Map<String, int>.from(m));
        case 'r':
          data.rules[_decodeKey(m)] = Decision(
            Purpose.expense,
            category: Category.values.byName(m['category']),
            detail: m['detail'],
          );
        case 'd':
          data.details[Category.values.byName(m['category'])] =
              Set<String>.from(m['names']);
        case 'b':
          data.batches[id] = ImportBatch._decode(m);
        case 'e':
          data.rows[id] = SavedRow._decode(m);
        case 'l':
          data.links[id] = (
            creditId: m['credit'] as String,
            paymentId: m['payment'] as String,
            cents: m['cents'] as int,
          );
        default:
          throw StateError('未知账本数据类型');
      }
    });
    return data;
  }

  Map<String, String> encode() => {
    if (removed.isNotEmpty) 'x': jsonEncode(removed),
    for (final item in details.entries)
      'd-${item.key.name}': jsonEncode({
        'category': item.key.name,
        'names': item.value.toList(),
      }),
    for (final (i, item) in rules.entries.indexed)
      'r-$i': jsonEncode({
        ...item.key.toMap(),
        'category': item.value.category!.name,
        'detail': item.value.detail,
      }),
    for (final item in batches.entries) item.key: item.value._encode(),
    for (final item in rows.entries) item.key: item.value._encode(),
    for (final item in links.entries)
      item.key: jsonEncode({
        'credit': item.value.creditId,
        'payment': item.value.paymentId,
        'cents': item.value.cents,
      }),
  };

  Ledger restore(int version) => Ledger.restore(
    version: version,
    coverage: batches.values.map(
      (b) => (
        month: b.month,
        platform: b.platform,
        account: b.account,
        firstDay: b.firstDay,
        lastDay: b.lastDay,
      ),
    ),
    entries: rows.entries.map((item) {
      final row = item.value, src = row.source;
      return Entry(
        id: item.key,
        at: src.at,
        platform: batches[row.batch]!.platform,
        cents: src.cents,
        direction: src.ledgerDirection,
        status: src.status,
        decision: row.decision,
      );
    }),
    links: links.values,
  );
}

/// 单账本会话。预览和查询不写库，写入成功后才替换内存账本。
class BillRepository {
  BillRepository._(this._store, this._book, this._ledger, this.archive);
  final AnalysisArchive archive;
  bool archiveReady = false;
  Future<void> syncArchive() async {
    archiveReady = false;
    try {
      await archive.sync(_book.removed);
      archiveReady = true;
    } catch (_) {
      /* Keep ledger available; do not expose unverified history. */
    }
  }

  final EncryptedStore _store;
  _Book _book;
  Ledger _ledger;
  int get version => _store.revision;
  Map<String, ImportBatch> get batches => Map.unmodifiable(_book.batches);
  Map<String, SavedRow> get rows => Map.unmodifiable(_book.rows);
  List<Link> get links => List.unmodifiable(_book.links.values);
  static Future<BillRepository> open({
    required String path,
    required SecretKey key,
    required DatabaseFactory factory,
  }) async {
    final store = await EncryptedStore.open(factory, path, key);
    try {
      final book = _Book.decode(store.records);
      final repo = BillRepository._(
        store,
        book,
        book.restore(store.revision),
        AnalysisArchive.local(factory, path, key),
      );
      await repo.syncArchive();
      return repo;
    } catch (_) {
      await store.close();
      throw StateError('无法恢复账本及其关联');
    }
  }

  MonthReport report(DateTime month, {Platform? platform}) =>
      _ledger.report(month, platform: platform);
  MonthComparison compare(
    DateTime month, {
    Platform? platform,
    required int goalCents,
  }) => _ledger.compare(month, platform: platform, goalCents: goalCents);

  ImportPreview preview(BillFile file) => _preview(this, file);

  /// 缺失单号的候选须逐行选择已有 ID 或明确作为新交易（null）。
  Future<void> confirm(
    ImportPreview preview, {
    Map<int, String?> resolve = const {},
  }) async {
    if (!identical(preview._owner, this) ||
        preview._version != version ||
        preview._closed) {
      throw StateError('预览已失效');
    }
    final file = preview.file;
    if (file.issues.isNotEmpty) throw StateError('请先处理文件异常');
    final next = _book.copy();
    final batch = 'b$version';
    var added = 0, updated = 0;
    final matched = {
      for (final change in preview.changes)
        if (change.localId != null) change.localId!,
    };
    for (final change in preview.changes) {
      final source = change.source;
      final id = change.localId;
      switch (change.kind) {
        case ChangeKind.duplicate:
          continue;
        case ChangeKind.conflict:
          throw StateError('来源冲突，请先核对原单和已有分配');
        case ChangeKind.uncertain:
          if (!resolve.containsKey(source.line)) {
            throw StateError('请核对缺少可靠单号的交易');
          }
          final chosen = resolve[source.line];
          if (chosen != null) {
            if (!change.candidates.contains(chosen) || !matched.add(chosen)) {
              throw StateError('无效或重复的候选');
            }
            final old = next.rows[chosen]!;
            if (old.source.status != source.status ||
                old.source.refund != source.refund) {
              throw StateError('无可靠单号且状态不一致，请先核对');
            }
            if (old.source.reference == null && source.reference != null) {
              next.rows[chosen] = SavedRow._(
                batch,
                source,
                old.decision,
                old.note,
                old.manual,
              );
              updated++;
            }
            continue;
          }
        case ChangeKind.add:
          break;
        case ChangeKind.update:
          final old = next.rows[id]!;
          next.rows[id!] = SavedRow._(
            batch,
            source,
            old.manual || old.decision.purpose == Purpose.expense
                ? old.decision
                : suggestion(file, source) ?? source.initial,
            old.note,
            old.manual,
          );
          updated++;
          continue;
      }
      next.rows['e$version-${source.line}'] = SavedRow._(
        batch,
        source,
        suggestion(file, source) ?? source.initial,
        '',
        false,
      );
      added++;
    }
    preview._closed = true;
    if (preview.replayed) return;
    next.batches[batch] = ImportBatch._(
      file.platform,
      file.account,
      file.digest,
      file.month!,
      file.firstDay,
      file.lastDay,
      file.rows.length,
      added,
      updated,
    );
    await _commit(next);
  }

  Future<void> review(
    Map<String, Decision> changes, {
    Map<String, String> notes = const {},
    RuleKey? remember,
  }) async {
    if (changes.isEmpty && notes.isEmpty) return;
    final next = _book.copy();
    if (remember != null) {
      final decision = changes.entries
          .where((e) => keyOf(e.key) == remember)
          .firstOrNull
          ?.value;
      if (decision == null ||
          decision.category == null ||
          remember.merchant.isEmpty ||
          remember.product.isEmpty) {
        throw ArgumentError('需要完整商家、商品及分类');
      }
      next.rules[remember] = Decision(
        Purpose.expense,
        category: decision.category,
        detail: decision.detail,
      );
    }
    for (final id in {...changes.keys, ...notes.keys}) {
      final row = next.rows[id] ?? (throw ArgumentError('本地流水不存在'));
      if (changes.containsKey(id) &&
          changes[id]!.purpose != row.decision.purpose &&
          next.links.values.any(
            (item) => item.creditId == id || item.paymentId == id,
          )) {
        throw StateError('改变用途前请先解除关联');
      }
      next.rows[id] = SavedRow._(
        row.batch,
        row.source,
        changes[id] ?? row.decision,
        notes[id] ?? row.note,
        row.manual || changes.containsKey(id),
      );
    }
    final previous = _book;
    await _commit(next);
    _beforeReview = previous;
  }

  // 只保留最近一次核对前的不可变账本快照，恢复备注、人工标志与本次新增规则。
  _Book? _beforeReview;
  bool get canUndoReview => _beforeReview != null;
  Future<void> undoReview() async {
    final before = _beforeReview;
    if (before == null) throw StateError('已有后续修改，不能撤销');
    await _commit(before);
  }

  Future<void> link(String credit, String payment, int cents) async {
    final next = _book.copy();
    next.links['l$version'] = (
      creditId: credit,
      paymentId: payment,
      cents: cents,
    );
    await _commit(next);
  }

  Future<void> unlink(String credit, String payment) async {
    final next = _book.copy();
    next.links.removeWhere(
      (_, link) => link.creditId == credit && link.paymentId == payment,
    );
    if (next.links.length == _book.links.length) throw StateError('关联不存在');
    await _commit(next);
  }

  Future<void> _commit(_Book next) async {
    final expected = version;
    final ledger = next.restore(expected + 1);
    await _store.write(next.encode(), expected);
    _beforeReview = null;
    _book = next;
    _ledger = ledger;
  }

  Future<void> close() async {
    await Future.wait([archive.close(), _store.close()]);
  }
}

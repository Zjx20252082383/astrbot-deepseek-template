part of 'repository.dart';

enum ChangeKind { add, duplicate, update, uncertain, conflict }

class ImportChange {
  ImportChange._(
    this.source,
    this.kind, {
    this.localId,
    this.reason = '',
    this.candidates = const [],
  });
  final SourceRow source;
  final ChangeKind kind;
  final String? localId;
  final String reason;
  final List<String> candidates;
}

class ImportPreview {
  ImportPreview._(
    this._owner,
    this._version,
    this.file,
    this.replayed,
    List<ImportChange> changes,
  ) : changes = List.unmodifiable(changes);
  final BillRepository _owner;
  final int _version;
  final BillFile file;
  final bool replayed;
  final List<ImportChange> changes;
  bool _closed = false;
  void cancel() {
    _closed = true;
  }

  int count(ChangeKind kind) => changes.where((c) => c.kind == kind).length;
}

typedef _Match = (DateTime, int, Direction);
_Match _signature(SourceRow s) => (s.at, s.cents, s.direction);

ImportPreview _preview(BillRepository repository, BillFile file) {
  final book = repository._book;
  bool sameScope(ImportBatch b) =>
      b.account == file.account && b.platform == file.platform;
  final replayed = book.batches.values.any(
    (b) => sameScope(b) && b.digest == file.digest,
  );
  final changes = <ImportChange>[];
  final references = <String, String>{};
  final similar = <_Match, List<String>>{};
  final linked = {
    for (final link in book.links.values) ...[link.paymentId, link.creditId],
  };
  for (final item in book.rows.entries) {
    if (!sameScope(book.batches[item.value.batch]!)) continue;
    final src = item.value.source;
    if (src.reference != null) references[src.reference!] = item.key;
    (similar[_signature(src)] ??= []).add(item.key);
  }
  final seen = <String, SourceRow>{};
  for (final source in file.rows) {
    final ref = source.reference;
    final id = references[ref];
    void change(ChangeKind kind, [String reason = '']) =>
        changes.add(ImportChange._(source, kind, localId: id, reason: reason));
    if (replayed) {
      change(ChangeKind.duplicate);
      continue;
    }
    if (ref != null) {
      final previous = seen[ref];
      if (previous != null) {
        if (_signature(previous) == _signature(source) &&
            previous.rawStatus == source.rawStatus &&
            previous.description == source.description) {
          change(ChangeKind.duplicate);
        } else {
          change(ChangeKind.conflict, '同一文件的交易号对应不同内容');
        }
        continue;
      }
      seen[ref] = source;
    }
    if (id == null) {
      final candidates = (similar[_signature(source)] ?? const <String>[])
          .where(
            (key) => ref == null || book.rows[key]!.source.reference == null,
          )
          .toList();
      if (candidates.isEmpty) {
        change(ChangeKind.add);
      } else {
        changes.add(
          ImportChange._(
            source,
            ChangeKind.uncertain,
            candidates: List.unmodifiable(candidates),
            reason: '缺少可靠交易号，请逐笔核对',
          ),
        );
      }
      continue;
    }
    final saved = book.rows[id]!;
    final previous = saved.source;
    if (_signature(previous) != _signature(source)) {
      change(ChangeKind.conflict, '交易号相同，时间、金额或方向不同');
    } else if (previous.rawStatus == source.rawStatus &&
        previous.description == source.description) {
      change(ChangeKind.duplicate);
    } else if (source.status != Status.settled && linked.contains(id)) {
      change(ChangeKind.conflict, '状态变化与现有关联冲突');
    } else if (saved.manual &&
        previous.refund != source.refund &&
        saved.decision.purpose != Purpose.refund) {
      change(ChangeKind.conflict, '退款标识与人工归属冲突');
    } else if (previous.status != Status.processing &&
        previous.status != source.status) {
      change(ChangeKind.conflict, '已结束的交易状态发生变化，请核对来源');
    } else {
      change(ChangeKind.update);
    }
  }
  return ImportPreview._(
    repository,
    repository.version,
    file,
    replayed,
    changes,
  );
}

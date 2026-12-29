part of 'repository.dart';

/// 只覆盖本阶段实际保存的账本数据。确认前展示受影响月份和关联。
class RemovalPreview {
  RemovalPreview._(
    this._owner,
    this._version,
    this._next,
    this.rowCount,
    this.linkCount,
    this.months,
  );
  final BillRepository _owner;
  final int _version;
  final _Book _next;
  final int rowCount, linkCount;
  final Set<DateTime> months;
}

extension LedgerRemoval on BillRepository {
  RemovalPreview previewDeleteEntry(String id) {
    if (!_book.rows.containsKey(id)) throw ArgumentError('找不到流水');
    return _removal({id}, single: true);
  }

  RemovalPreview previewDeleteMonth(DateTime month) => _removal({
    for (final item in _book.rows.entries)
      if (item.value.source.at.year == month.year &&
          item.value.source.at.month == month.month)
        item.key,
  }, single: false);

  RemovalPreview previewClearLedger() {
    final preview = _removal(_book.rows.keys.toSet(), single: false);
    preview._next.removed
      ..clear()
      ..['*'] = version + 1;
    preview._next.rules.clear();
    preview._next.details.clear();
    return preview;
  }

  RemovalPreview _removal(Set<String> ids, {required bool single}) {
    final next = _book.copy();
    final affected = <DateTime>{};
    ImportBatch batch(String id) => _book.batches[_book.rows[id]!.batch]!;
    final scopes = {
      for (final id in ids)
        (batch(id).month, batch(id).platform, batch(id).account),
    };
    for (final id in ids) {
      affected.add(batch(id).month);
      next.rows.remove(id);
    }
    next.links.removeWhere((_, link) {
      if (!ids.contains(link.creditId) && !ids.contains(link.paymentId)) {
        return false;
      }
      affected.addAll([
        batch(link.creditId).month,
        batch(link.paymentId).month,
      ]);
      return true;
    });
    for (final item in _book.batches.entries) {
      final b = item.value;
      if (!scopes.contains((b.month, b.platform, b.account))) continue;
      if (single && next.rows.values.any((row) => row.batch == item.key)) {
        // 失效旧文件去重凭据和覆盖声明，后续重导可恢复删除的行。
        next.batches[item.key] = ImportBatch._(
          b.platform,
          b.account,
          '',
          b.month,
          null,
          null,
          next.rows.values.where((row) => row.batch == item.key).length,
          0,
          0,
        );
      } else {
        next.batches.remove(item.key);
      }
    }
    for (final m in affected) {
      next.removed[m.toIso8601String()] = version + 1;
    }
    return RemovalPreview._(
      this,
      version,
      next,
      ids.length,
      _book.links.length - next.links.length,
      Set.unmodifiable(affected),
    );
  }

  Future<void> confirmRemoval(RemovalPreview preview) async {
    if (!identical(this, preview._owner) || preview._version != version) {
      throw StateError('请重新预览删除范围');
    }
    if (preview._next.removed['*'] == version + 1 ||
        preview.rowCount != 0 ||
        preview._next.rules.length != _book.rules.length ||
        preview._next.details.length != _book.details.length) {
      await _commit(preview._next);
      await syncArchive();
    }
  }
}

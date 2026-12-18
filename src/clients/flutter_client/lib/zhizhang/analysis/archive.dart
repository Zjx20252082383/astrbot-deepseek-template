import 'dart:convert';
import 'dart:math';

import 'package:cryptography/cryptography.dart';
import 'package:sqflite/sqflite.dart';

import '../import/storage.dart';

/// Separate revision and derived key. A ledger deletion watermark survives
/// interruption between the ledger commit and the archive cleanup.
class AnalysisArchive {
  AnalysisArchive._(this._open);
  final Future<EncryptedStore> Function() _open;
  EncryptedStore? _db;
  Future<void>? _tail;
  bool _closed = false;
  factory AnalysisArchive.local(
    DatabaseFactory factory,
    String path,
    SecretKey key,
  ) {
    return AnalysisArchive._(() async {
      final derived = await Hkdf(hmac: Hmac.sha256(), outputLength: 32)
          .deriveKey(
            secretKey: key,
            info: utf8.encode('shihai/zhizhang/analysis/v1'),
          );
      return EncryptedStore.open(factory, '$path.analysis', derived);
    });
  }
  Future<void> _serial(Future<void> Function(EncryptedStore db) task) {
    if (_closed) throw StateError('会话已关闭');
    final previous = _tail;
    Future<void> invoke() async {
      if (previous != null) await previous;
      await task(_db ??= await _open());
    }

    final next = invoke();
    final barrier = next.catchError((Object _) {});
    _tail = barrier;
    barrier.then((_) {
      if (identical(_tail, barrier)) _tail = null;
    });
    return next;
  }

  Map<String, dynamic> settings = {};
  List<Map<String, dynamic>> history = [];
  static String id() =>
      base64Url.encode(List.generate(16, (_) => Random.secure().nextInt(256)));
  void _load(Map<String, String> data) {
    settings = jsonDecode(data['settings'] ?? '{}');
    history = [
      for (final entry in data.entries)
        if (entry.key != 'settings')
          jsonDecode(entry.value) as Map<String, dynamic>,
    ]..sort((a, b) => (a['time'] as int).compareTo(b['time']));
  }

  Future<void> sync(Map<String, int> removed) => _serial((db) async {
    final data = Map.of(db.records);
    data.removeWhere((id, value) {
      final record = jsonDecode(value);
      final version = record['version'] as int;
      if ((removed['*'] ?? 0) > version) return true;
      if (id == 'settings') return false;
      return (record['months'] as List).any((m) => (removed[m] ?? 0) > version);
    });
    if (data.length != db.records.length) await db.write(data, db.revision);
    _load(data);
  });
  Future<void> save(
    Map<String, dynamic> record,
    bool Function() valid, {
    bool preferences = false,
  }) => _serial((db) async {
    if (!valid()) return;
    final key = preferences ? 'settings' : id();
    final data = {
      ...db.records,
      key: jsonEncode({
        ...record,
        'time': DateTime.now().microsecondsSinceEpoch,
      }),
    };
    await db.write(data, db.revision);
    if (!preferences && !valid()) {
      data.remove(key);
      await db.write(data, db.revision);
    }
    _load(data);
  });
  Future<void> clear() => _serial((db) async {
    final data = {
      if (db.records.containsKey('settings'))
        'settings': db.records['settings']!,
    };
    await db.write(data, db.revision);
    _load(data);
  });
  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    if (_tail != null) await _tail;
    await _db?.close();
    history.clear();
    settings.clear();
  }
}

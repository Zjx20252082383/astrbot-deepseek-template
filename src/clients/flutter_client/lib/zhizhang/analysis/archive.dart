import 'dart:convert';
import 'dart:math';

import 'package:cryptography/cryptography.dart';
import 'package:sqflite/sqflite.dart';

import '../import/storage.dart';

/// Separate revision and derived key. A ledger deletion watermark survives
/// interruption between the ledger commit and the archive cleanup.
class AnalysisArchive {
  AnalysisArchive._(this._open, this._path);
  final String _path;
  bool sameLedger(AnalysisArchive? other) => other?._path == _path;
  int _generation = 0;
  int get generation => _generation;
  bool get open => !_closed;
  int beginTurn() => ++_generation;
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
    }, path);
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

  // This record lives in the per-owner, no-backup database. It is neither a
  // conversation nor an exportable preference. Missing on all legacy installs.
  String? _permission;
  bool permits(String scope) => _permission == scope;
  Future<void> authorize(String? scope, int version, bool Function() valid) =>
      _serial((db) async {
        if (!valid()) return;
        final data = Map.of(db.records)..remove('consult_permission');
        if (scope != null) {
          data['consult_permission'] = jsonEncode({
            'scope': scope,
            'version': version,
            'book': _path,
          });
        }
        await db.write(data, db.revision);
        if (scope != null && !valid()) {
          data.remove('consult_permission');
          await db.write(data, db.revision);
        }
        _load(data);
      });

  Map<String, dynamic> settings = {};
  List<Map<String, dynamic>> history = [];
  // Plans survive clearing chat history, but share the ledger deletion watermark.
  List<Map<String, dynamic>> plans = [];
  static String id() =>
      base64Url.encode(List.generate(16, (_) => Random.secure().nextInt(256)));
  void _load(Map<String, String> data) {
    final grant = jsonDecode(data['consult_permission'] ?? '{}');
    _permission = grant['book'] == _path ? grant['scope'] : null;
    settings = jsonDecode(data['settings'] ?? '{}');
    final records = [
      for (final entry in data.entries)
        if (entry.key != 'settings' && entry.key != 'consult_permission')
          jsonDecode(entry.value) as Map<String, dynamic>,
    ]..sort((a, b) => (a['time'] as int).compareTo(b['time']));
    plans = records.where((r) => r['type'] == 'saving_plan').toList();
    history = records.where((r) => r['type'] != 'saving_plan').toList();
  }

  Future<void> sync(Map<String, int> removed) => _serial((db) async {
    final data = Map.of(db.records);
    data.removeWhere((id, value) {
      if (id == 'consult_permission') {
        return (removed['*'] ?? 0) > jsonDecode(value)['version'];
      }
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
      for (final e in db.records.entries)
        if (jsonDecode(e.value)['type'] == 'saving_plan') e.key: e.value,
      if (db.records.containsKey('consult_permission'))
        'consult_permission': db.records['consult_permission']!,
      if (db.records.containsKey('settings'))
        'settings': db.records['settings']!,
    };
    await db.write(data, db.revision);
    _load(data);
  });
  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    _generation++;
    _permission = null;
    if (_tail != null) await _tail;
    await _db?.close();
    history.clear();
    plans.clear();
    settings.clear();
  }
}

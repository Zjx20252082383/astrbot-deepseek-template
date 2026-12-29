import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart' as crypto;
import 'package:cryptography/cryptography.dart';
import 'package:sqflite/sqflite.dart';

/// 每个账本独立文件和密钥。SQLite 只见本地编号、修订号和密文。
/// 数据按实体加密，以免 Android CursorWindow 需要一次读取整个账本。
class EncryptedStore {
  EncryptedStore._(this._db, this._key);
  final Database _db;
  final SecretKey _key;
  final _cipher = AesGcm.with256bits();
  final _cache = <String, String>{};
  int _revision = 0;
  int get revision => _revision;
  Map<String, String> get records => Map.unmodifiable(_cache);

  static Future<EncryptedStore> open(
    DatabaseFactory factory,
    String path,
    SecretKey key,
  ) async {
    final db = await factory.openDatabase(
      path,
      options: OpenDatabaseOptions(
        singleInstance: false,
        version: 1,
        onConfigure: (db) async {
          await db.rawQuery('PRAGMA secure_delete=ON');
        },
        onCreate: (db, _) async {
          await db.execute(
            'CREATE TABLE revision (id INTEGER PRIMARY KEY CHECK(id=1), value INTEGER NOT NULL)',
          );
          await db.execute('INSERT INTO revision VALUES (1,0)');
          await db.execute(
            'CREATE TABLE records (id TEXT PRIMARY KEY, version INTEGER NOT NULL, data BLOB NOT NULL)',
          );
        },
      ),
    );
    try {
      final store = EncryptedStore._(db, key);
      await db.transaction((txn) async {
        store._revision = (await txn.query('revision')).single['value'] as int;
        final versions = <String, int>{};
        for (final row in await txn.query('records')) {
          final id = row['id'] as String;
          final v = row['version'] as int;
          final plain = await store._cipher.decrypt(
            SecretBox.fromConcatenation(
              row['data'] as Uint8List,
              nonceLength: 12,
              macLength: 16,
            ),
            secretKey: key,
            aad: utf8.encode('zhizhang/1/$id/$v'),
          );
          store._cache[id] = utf8.decode(plain);
          if (id != 'manifest') versions[id] = v;
        }
        final manifest = store._cache.remove('manifest');
        if (store.revision == 0 && manifest == null && versions.isEmpty) return;
        if (manifest == null) throw StateError('缺少账本索引');
        if (manifest != _manifest(store.revision, versions)) {
          throw StateError('账本版本或完整性校验失败');
        }
        store._versions.addAll(versions);
      });
      return store;
    } catch (_) {
      await db.close();
      throw StateError('账本解密或完整性校验失败，原文件未覆盖');
    }
  }

  final _versions = <String, int>{};

  // 加密的定长摘要校验整套记录是否齐全，避免索引本身超过单行读取限制。
  static String _manifest(int revision, Map<String, int> versions) {
    final ids = versions.keys.toList()..sort();
    final encoded = jsonEncode([
      revision,
      for (final id in ids) [id, versions[id]],
    ]);
    return crypto.sha256.convert(utf8.encode(encoded)).toString();
  }

  Future<void> write(Map<String, String> records, int expected) async {
    final next = expected + 1;
    if (_revision != expected) throw StateError('账本已变化，请重新预览');
    final versions = <String, int>{};
    final changes = <String, String>{};
    for (final item in records.entries) {
      if (_cache[item.key] == item.value) {
        versions[item.key] = _versions[item.key]!;
      } else {
        changes[item.key] = item.value;
        versions[item.key] = next;
      }
    }
    changes['manifest'] = _manifest(next, versions);
    final encrypted = <String, Uint8List>{};
    for (final item in changes.entries) {
      final bytes = utf8.encode(item.value);
      if (bytes.length > 512 * 1024) throw StateError('单条记录过长，请核对文件或备注');
      final box = await _cipher.encrypt(
        bytes,
        secretKey: _key,
        aad: utf8.encode('zhizhang/1/${item.key}/$next'),
      );
      encrypted[item.key] = box.concatenation();
    }
    await _db.transaction((txn) async {
      final updated = await txn.rawUpdate(
        'UPDATE revision SET value=? WHERE id=1 AND value=?',
        [next, expected],
      );
      if (updated != 1) throw StateError('账本已变化，请重新打开并预览');
      final batch = txn.batch();
      for (final id in _cache.keys.where((id) => !records.containsKey(id))) {
        batch.delete('records', where: 'id=?', whereArgs: [id]);
      }
      encrypted.forEach(
        (id, data) => batch.insert('records', {
          'id': id,
          'version': next,
          'data': data,
        }, conflictAlgorithm: ConflictAlgorithm.replace),
      );
      await batch.commit(noResult: true);
    });
    _revision = next;
    _cache
      ..clear()
      ..addAll(records);
    _versions
      ..clear()
      ..addAll(versions);
  }

  Future<void> close() async {
    _cache.clear();
    _versions.clear();
    await _db.close();
  }
}

import 'package:cryptography/cryptography.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:sqflite/sqflite.dart';

import 'bill.dart';
import 'repository.dart';
import 'storage.dart';

const _channel = MethodChannel('shihai/zhizhang');

Future<BillRepository> openLocalBills() => _open('');
Future<BillRepository> openSampleFiles() => _open('.sample-files');
Future<BillRepository> openDemoBills() => _open('.synthetic');

Future<(String, SecretKey)> _localKey() async {
  final config = (await _channel.invokeMapMethod<String, dynamic>('storage'))!;
  final bytes = config['key'] as Uint8List;
  final key = SecretKey(Uint8List.fromList(bytes));
  try {
    bytes.fillRange(0, bytes.length, 0);
  } on UnsupportedError {
    // Android 引擎可能返回只读视图，仅可写的通道缓冲区能就地清零。
  }
  return (config['path'] as String, key);
}

Future<EncryptedStore> openDeviceStore() async {
  final (path, key) = await _localKey();
  return EncryptedStore.open(databaseFactory, '$path.device', key);
}

Future<BillRepository> _open(String suffix) async {
  final (path, key) = await _localKey();
  return BillRepository.open(
    path: path + suffix,
    key: key,
    factory: databaseFactory,
  );
}

/// 用户取消返回 null。预览之后仍须显式调用 confirm。
Future<ImportPreview?> selectBill(
  BillRepository book, {
  required String accountScope,
}) async {
  final bytes = await _channel.invokeMethod<Uint8List>('select');
  if (bytes == null) return null;
  final file = await compute(_parse, (bytes, accountScope));
  return book.preview(file);
}

BillFile _parse((Uint8List, String) input) =>
    BillFile.parse(input.$1, accountScope: input.$2);

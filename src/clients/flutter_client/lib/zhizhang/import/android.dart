import 'package:cryptography/cryptography.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:sqflite/sqflite.dart';

import 'bill.dart';
import 'repository.dart';

const _channel = MethodChannel('shihai/zhizhang');

Future<BillRepository> openLocalBills() async {
  final config = (await _channel.invokeMapMethod<String, dynamic>('storage'))!;
  final key = config['key'] as Uint8List;
  try {
    return await BillRepository.open(
      path: config['path'] as String,
      key: SecretKey(Uint8List.fromList(key)),
      factory: databaseFactory,
    );
  } finally {
    key.fillRange(0, key.length, 0);
  }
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

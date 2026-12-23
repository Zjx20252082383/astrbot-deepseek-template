import 'package:cryptography/cryptography.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:sqflite/sqflite.dart';

import 'bill.dart';
import 'repository.dart';

const _channel = MethodChannel('shihai/zhizhang');

Future<BillRepository> openLocalBills() => _open('');
Future<BillRepository> openDemoBills() => _open('.synthetic');

Future<BillRepository> _open(String suffix) async {
  final config = (await _channel.invokeMapMethod<String, dynamic>('storage'))!;
  final bytes = config['key'] as Uint8List;
  final key = SecretKey(Uint8List.fromList(bytes));
  try {
    bytes.fillRange(0, bytes.length, 0);
  } on UnsupportedError {
    // Android 引擎可能返回只读视图，仅可写的通道缓冲区能就地清零。
  }
  return BillRepository.open(
    path: (config['path'] as String) + suffix,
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

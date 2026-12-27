import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'zhizhang/conversation/client.dart';
import 'zhizhang/import/android.dart';
import 'zhizhang/import/bill.dart';
import 'zhizhang/import/repository.dart';
import 'zhizhang/import/november.dart';
import 'zhizhang/ui/zhizhang_page.dart';

Future<void> seedNovember(BillRepository book) async {
  if (book.version != 0) return;
  for (final bytes in novemberFiles()) {
    final file = BillFile.parse(bytes, accountScope: '合成演示');
    await book.confirm(book.preview(file));
  }
  await reviewNovember(book);
}

Future<BillRepository> openDemo() async {
  final book = await openDemoBills();
  try {
    await seedNovember(book);
    return book;
  } catch (_) {
    await book.close();
    rethrow;
  }
}

Future<void> main() async {
  const certificate = String.fromEnvironment('ZHIZHANG_CERT');
  ProtectedClient? client;
  if (certificate.isNotEmpty) {
    WidgetsFlutterBinding.ensureInitialized();
    const channel = MethodChannel('shihai/demo');
    final token = await channel.invokeMethod<String>('takeSession');
    if (token != null && RegExp(r'^[A-Za-z0-9_-]{43}$').hasMatch(token)) {
      client = ProtectedClient(
        endpoint: Uri.parse('https://127.0.0.1:6192/api/zhizhang/analysis'),
        provider: Uri.parse('https://api.deepseek.com'),
        model: 'deepseek-v4-pro',
        retention: '服务商保留期未核实，仅限合成账单',
        trustedCertificate: base64Decode(certificate),
        credential: () async => token,
      );
    }
  }
  runApp(
    MaterialApp(
      title: '知帐合成演示',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xff465bbc)),
      ),
      home: ZhizhangPage(open: openDemo, demo: true, analysisClient: client),
    ),
  );
}

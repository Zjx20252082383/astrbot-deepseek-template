import 'dart:convert';
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import '../import/android.dart';
import '../conversation/client.dart';
import 'zhizhang_page.dart';

const _certificate = String.fromEnvironment('ZHIZHANG_CERT');
const _sampleOnly = bool.fromEnvironment('ZHIZHANG_SAMPLE_ONLY');

void openZhizhang(BuildContext context, String base) {
  Navigator.push<void>(
    context,
    MaterialPageRoute(builder: (_) => _Plugin(base)),
  );
}

InternetAddress? ledgerHost(String input) {
  final text = input.trim();
  final uri = Uri.tryParse(text.contains('://') ? text : 'https://$text');
  final address = InternetAddress.tryParse(uri?.host ?? '');
  if (address == null || address.type != InternetAddressType.IPv4) return null;
  final bytes = address.rawAddress;
  if (bytes.first == 10 ||
      (bytes.first == 192 && bytes[1] == 168) ||
      (bytes.first == 172 && bytes[1] >= 16 && bytes[1] <= 31)) {
    return address;
  }
  return null;
}

class _Plugin extends StatefulWidget {
  const _Plugin(this.base);
  final String base;
  @override
  State<_Plugin> createState() => _PluginState();
}

class _PluginState extends State<_Plugin> {
  final host = TextEditingController();
  final pin = TextEditingController();
  ProtectedClient? client;
  String? error;
  bool busy = false;
  String? token;
  List<int> get certificate => base64Decode(_certificate);

  @override
  void initState() {
    super.initState();
    host.text = ledgerHost(widget.base)?.address ?? '';
    if (defaultTargetPlatform == TargetPlatform.android) {
      unawaited(_privacy.invokeMethod<void>("protect", true));
    }
    if (_certificate.isNotEmpty) _connect(restore: true);
  }

  static const _privacy = MethodChannel('shihai/zhizhang');
  @override
  void dispose() {
    if (defaultTargetPlatform == TargetPlatform.android) {
      unawaited(_privacy.invokeMethod<void>('protect', false));
    }
    host.dispose();
    pin.dispose();
    super.dispose();
  }

  Future<void> _connect({bool restore = false, bool revoke = false}) async {
    final address = ledgerHost(host.text);
    if (restore && address == null) return;
    if (address == null ||
        (!restore && token == null && pin.text.length != 8)) {
      setState(() => error = '请填写电脑局域网 IP 和 8 位配对码。');
      return;
    }
    setState(() {
      busy = true;
      error = null;
      client = null;
    });
    try {
      final store = await openDeviceStore();
      try {
        token = store.records['token'];
        if (token == null && restore) return;
        if (!mounted) return;
        if (token == null) {
          token = await ProtectedClient.pair(
            address,
            6192,
            pin.text,
            certificate,
          );
          await store.write({'token': token!}, store.revision);
          if (mounted) pin.clear();
        }
        final info = await ProtectedClient.device(
          address,
          certificate,
          token!,
          revoke: revoke,
        );
        if (revoke) {
          if (info['revoked'] != true) throw StateError('撤销未确认');
          await store.write({}, store.revision);
          token = null;
          return;
        }
        final credential = token!;
        client = ProtectedClient(
          endpoint: Uri.https('127.0.0.1:6192', '/api/zhizhang/analysis'),
          provider: Uri.parse(info['provider']),
          model: info['model'],
          retention: info['retention'],
          name: info['name'],
          trustedCertificate: certificate,
          phoneAddress: address,
          credential: () async => credential,
        );
      } on FormatException {
        if (token != null) await store.write({}, store.revision);
        token = null;
        error = '配对码无效或设备授权已失效，请核对电脑上的新配对码。';
      } finally {
        await store.close();
      }
    } catch (_) {
      error = '连接失败，请检查电脑地址、知帐服务和证书。';
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text(_sampleOnly ? '识海 · 知帐 V0.1.1' : '识海 · 知帐'),
    ),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          if (_certificate.isNotEmpty) ...[
            if (client == null) ...[
              TextField(
                controller: host,
                enabled: !busy,
                decoration: const InputDecoration(labelText: '电脑局域网 IP'),
              ),
              if (token == null)
                TextField(
                  controller: pin,
                  enabled: !busy,
                  inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                  keyboardType: TextInputType.number,
                  maxLength: 8,
                  decoration: const InputDecoration(labelText: '电脑端一次性配对码'),
                ),
              FilledButton(
                onPressed: busy ? null : () => _connect(),
                child: Text(
                  busy
                      ? '正在连接…'
                      : token == null
                      ? '授权这台手机'
                      : '重新连接',
                ),
              ),
            ] else ...[
              Text('已连接 · ${client!.name}'),
              Text(client!.recipient),
            ],
            if (error != null) Text(error!),
            if (token != null)
              TextButton(
                onPressed: busy ? null : () => _connect(revoke: true),
                child: const Text('撤销设备授权'),
              ),
            const Text('设备授权后可自动重连。发送账单须另行授权。'),
            const Divider(height: 32),
          ],
          FilledButton.icon(
            icon: const Icon(Icons.account_balance_wallet_outlined),
            onPressed: busy
                ? null
                : () => Navigator.push<void>(
                    context,
                    MaterialPageRoute(
                      builder: (_) => ZhizhangPage(
                        analysisClient: _sampleOnly ? null : client,
                      ),
                    ),
                  ),
            label: const Text('打开本地账本'),
          ),
          TextButton(
            onPressed: busy
                ? null
                : () => Navigator.push<void>(
                    context,
                    MaterialPageRoute(
                      builder: (_) =>
                          ZhizhangPage.sampleFiles(analysisClient: client),
                    ),
                  ),
            child: const Text('示例账本'),
          ),
        ],
      ),
    ),
  );
}

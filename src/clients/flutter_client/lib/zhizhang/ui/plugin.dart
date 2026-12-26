import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../main_zhizhang_demo.dart' show openDemo;
import '../conversation/client.dart';
import 'zhizhang_page.dart';

const _certificate = String.fromEnvironment('ZHIZHANG_CERT');
const _hostKey = 'zhizhang_lan_address';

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
  @override
  void initState() {
    super.initState();
    host.text = ledgerHost(widget.base)?.address ?? '';
    if (host.text.isEmpty) {
      SharedPreferences.getInstance().then((prefs) {
        if (mounted && host.text.isEmpty) {
          host.text = prefs.getString(_hostKey) ?? '';
        }
      });
    }
  }

  @override
  void dispose() {
    host.dispose();
    pin.dispose();
    super.dispose();
  }

  void _demo() {
    Navigator.push<void>(
      context,
      MaterialPageRoute(
        builder: (_) =>
            ZhizhangPage(open: openDemo, demo: true, analysisClient: client),
      ),
    );
  }

  Future<void> _connect() async {
    final address = ledgerHost(host.text);
    if (address == null || pin.text.length != 8) {
      setState(() => error = '请填写电脑局域网 IP 和 8 位配对码。');
      return;
    }
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final cert = base64Decode(_certificate);
      final token = await ProtectedClient.pair(address, 6192, pin.text, cert);
      if (!mounted) return;
      pin.clear();
      client = ProtectedClient(
        endpoint: Uri.https('127.0.0.1:6192', '/api/zhizhang/analysis'),
        provider: Uri.https('api.deepseek.com'),
        model: 'deepseek-v4-pro',
        retention: '服务商保留期未核实',
        trustedCertificate: cert,
        phoneAddress: address,
        credential: () async => token,
      );
      try {
        final prefs = await SharedPreferences.getInstance();
        await prefs.setString(_hostKey, address.address);
      } catch (_) {
        /* Saving a shortcut is optional. */
      }
    } on FormatException {
      if (mounted) setState(() => error = '请核对配对码。配对码用过或过期时，请重启电脑端知帐服务。');
    } catch (_) {
      if (mounted) setState(() => error = '连接失败，请检查两端是否在同一 Wi-Fi、电脑服务和地址是否正确。');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('识海 · 知帐')),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          Text('我的账单', style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 8),
          const Text('账单保存在手机。配对后，在账本的「分析与隐私」中开启 AI，即可向大肥鱼提问。'),
          const SizedBox(height: 12),
          FilledButton.icon(
            icon: const Icon(Icons.account_balance_wallet_outlined),
            onPressed: busy
                ? null
                : () => Navigator.push<void>(
                    context,
                    MaterialPageRoute(
                      builder: (_) => ZhizhangPage(analysisClient: client),
                    ),
                  ),
            label: const Text('打开本地账本'),
          ),
          const Divider(height: 42),
          Text('和大肥鱼聊账单', style: Theme.of(context).textTheme.titleLarge),
          const SizedBox(height: 8),
          const Text('配对后可打开上方的个人账本，也可以用下方的独立示例体验对话。'),
          const SizedBox(height: 14),
          if (_certificate.isNotEmpty && client == null) ...[
            const Text('电脑运行「启动知帐手机端」，手机连同一 Wi-Fi，填入电脑显示的地址和配对码。'),
            const SizedBox(height: 14),
            TextField(
              controller: host,
              enabled: !busy,
              keyboardType: const TextInputType.numberWithOptions(
                decimal: true,
              ),
              decoration: const InputDecoration(
                labelText: '电脑局域网 IP',
                hintText: '192.168.1.10',
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: pin,
              enabled: !busy,
              obscureText: true,
              enableSuggestions: false,
              enableIMEPersonalizedLearning: false,
              inputFormatters: [
                FilteringTextInputFormatter.digitsOnly,
                LengthLimitingTextInputFormatter(8),
              ],
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(labelText: '一次性配对码'),
            ),
            if (error != null)
              Text(
                error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            const SizedBox(height: 8),
            FilledButton(
              onPressed: busy ? null : _connect,
              child: Text(busy ? '正在连接…' : '连接知帐服务'),
            ),
          ],
          OutlinedButton(
            onPressed: busy ? null : _demo,
            child: Text(client == null ? '离线体验示例' : '打开合成示例'),
          ),
          if (client != null)
            TextButton(
              onPressed: () => setState(() => client = null),
              child: const Text('断开并重新配对'),
            ),
        ],
      ),
    ),
  );
}

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../conversation/client.dart';
import '../import/android.dart';
import 'zhizhang_page.dart';

// 证书在打包时通过 --dart-define=ZHIZHANG_CERT 内置；没有证书的包不提供电脑配对。
const String _certificate = String.fromEnvironment('ZHIZHANG_CERT');

/// 工具箱入口：直接打开本地账本，和棋盘、承诺账簿一致。
/// 电脑 AI 配对是可选的二级页，不再挡在账本前面。
void openZhizhang(BuildContext context, String base) {
  Navigator.push<void>(
    context,
    MaterialPageRoute<void>(
      builder: (_) => _ZhizhangRoute(base: base),
    ),
  );
}

/// 允许直连的主机：局域网私网地址，以及 Tailscale 使用的 CGNAT 段 100.64.0.0/10。
/// 传输仍靠内置证书锁定和一次性配对令牌，不因为是 overlay 地址就放宽校验。
InternetAddress? ledgerHost(String input) {
  final text = input.trim();
  final uri = Uri.tryParse(text.contains('://') ? text : 'https://$text');
  final address = InternetAddress.tryParse(uri?.host ?? '');
  if (address == null || address.type != InternetAddressType.IPv4) return null;
  final b = address.rawAddress;
  final lan = b.first == 10 ||
      (b.first == 192 && b[1] == 168) ||
      (b.first == 172 && b[1] >= 16 && b[1] <= 31);
  final tailscale = b.first == 100 && b[1] >= 64 && b[1] <= 127;
  return (lan || tailscale) ? address : null;
}

String? _hostFromBase(String base) => ledgerHost(base)?.address;

/// 已授权设备的连接状态。账本页监听 [client]，后台连上后热替换对话客户端。
class ZhizhangConnector {
  ZhizhangConnector(this.base);

  final String base;
  final ValueNotifier<AnalysisClient?> client =
      ValueNotifier<AnalysisClient?>(null);

  String? token;
  String? host;
  String? deviceName;

  bool get connected => client.value != null;
  bool get pairingSupported => _certificate.isNotEmpty;

  List<int> get _cert => base64Decode(_certificate);

  Future<InternetAddress?> _address([String? hostInput]) async {
    final candidate = (hostInput ?? host ?? _hostFromBase(base) ?? '').trim();
    return ledgerHost(candidate);
  }

  /// 用上次的令牌静默重连。失败就保持纯本地模式，不弹窗、不挡记账。
  Future<void> restore() async {
    if (!pairingSupported) return;
    try {
      final store = await openDeviceStore();
      try {
        token = store.records['token'] as String?;
        host = store.records['host'] as String?;
        if (token == null || token!.isEmpty) return;
        final address = await _address();
        if (address == null) return;
        final info = await ProtectedClient.device(address, _cert, token!);
        deviceName = info['name'] as String?;
        _build(address, info);
      } finally {
        await store.close();
      }
    } catch (_) {
      // 电脑没开、换网或授权失效都留给用户在二级页手动处理。
      client.value = null;
    }
  }

  Future<void> pair(String hostInput, String pin) async {
    if (!pairingSupported) {
      throw const FormatException('这个安装包没有内置电脑证书，不能配对 AI 服务。');
    }
    final address = ledgerHost(hostInput);
    if (address == null) {
      throw const FormatException('请填写电脑局域网或 Tailscale 的 IPv4 地址。');
    }
    if (pin.length != 8) {
      throw const FormatException('请填写电脑上显示的 8 位配对码。');
    }
    final newToken =
        await ProtectedClient.pair(address, 6192, pin, _cert);
    final info =
        await ProtectedClient.device(address, _cert, newToken);
    final store = await openDeviceStore();
    try {
      await store.write(
        {'token': newToken, 'host': address.address},
        store.revision,
      );
    } finally {
      await store.close();
    }
    token = newToken;
    host = address.address;
    deviceName = info['name'] as String?;
    _build(address, info);
  }

  Future<void> revoke() async {
    final oldToken = token;
    final address = await _address();
    if (oldToken != null && address != null) {
      try {
        await ProtectedClient.device(
          address,
          _cert,
          oldToken,
          revoke: true,
        );
      } catch (_) {
        // 本地令牌无论如何都清掉，服务端撤销失败可在电脑端再删设备。
      }
    }
    final store = await openDeviceStore();
    try {
      await store.write({}, store.revision);
    } finally {
      await store.close();
    }
    token = null;
    host = null;
    deviceName = null;
    client.value = null;
  }

  void _build(InternetAddress address, Map<String, dynamic> info) {
    final credential = token!;
    client.value = ProtectedClient(
      endpoint: Uri.https('127.0.0.1:6192', '/api/zhizhang/analysis'),
      provider: Uri.parse(info['provider'] as String),
      model: info['model'] as String,
      retention: info['retention'] as String,
      name: (info['name'] as String?) ?? '小满',
      trustedCertificate: _cert,
      phoneAddress: address,
      credential: () async => credential,
    );
  }

  void dispose() => client.dispose();
}

class _ZhizhangRoute extends StatefulWidget {
  const _ZhizhangRoute({required this.base});

  final String base;

  @override
  State<_ZhizhangRoute> createState() => _ZhizhangRouteState();
}

class _ZhizhangRouteState extends State<_ZhizhangRoute> {
  late final ZhizhangConnector _device = ZhizhangConnector(widget.base);

  @override
  void initState() {
    super.initState();
    unawaited(_device.restore());
  }

  @override
  void dispose() {
    _device.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ZhizhangPage(
      clientListenable: _device.client,
      onConnectAi: () async {
        await Navigator.push<void>(
          context,
          MaterialPageRoute<void>(
            builder: (_) => _ConnectPage(device: _device),
          ),
        );
      },
    );
  }
}

/// 可选的电脑 AI 配对/管理页。从「分析与隐私」进入，不挡本地账本。
class _ConnectPage extends StatefulWidget {
  const _ConnectPage({required this.device});

  final ZhizhangConnector device;

  @override
  State<_ConnectPage> createState() => _ConnectPageState();
}

class _ConnectPageState extends State<_ConnectPage> {
  late final TextEditingController host =
      TextEditingController(text: widget.device.host ?? _hostFromBase(widget.device.base) ?? '');
  final TextEditingController pin = TextEditingController();
  bool busy = false;
  String? error;

  @override
  void dispose() {
    host.dispose();
    pin.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() task) async {
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await task();
      if (mounted && widget.device.connected) pin.clear();
    } on FormatException catch (e) {
      setState(() => error = e.message);
    } catch (_) {
      setState(() => error = '连接失败，请检查电脑地址、知帐服务（6192）和证书。');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final d = widget.device;
    return Scaffold(
      appBar: AppBar(title: const Text('电脑 AI 解读')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            if (!d.pairingSupported)
              const Text('这个安装包没有内置电脑证书，只能使用本地账本与离线分析。')
            else if (d.connected) ...[
              const Icon(Icons.verified_user_outlined, size: 40),
              const SizedBox(height: 12),
              Text("已连接 · ${d.deviceName ?? '小满'}"),
              const SizedBox(height: 4),
              const Text('设备授权后会在同一地址下自动重连。发送账单明细仍会逐次征求同意。'),
              const SizedBox(height: 20),
              FilledButton(
                onPressed: busy ? null : () => Navigator.pop(context),
                child: const Text('返回账本'),
              ),
              TextButton(
                onPressed: busy ? null : () => _run(d.revoke),
                child: const Text('撤销这台手机的授权'),
              ),
            ] else ...[
              const Text(
                '可选：连接电脑上的知帐服务，让小满做深度解读。\n'
                '不连接也不影响记账、导入和本地统计。',
              ),
              const SizedBox(height: 16),
              TextField(
                controller: host,
                enabled: !busy,
                keyboardType: TextInputType.url,
                decoration: const InputDecoration(
                  labelText: '电脑局域网或 Tailscale IP',
                  hintText: '例如 192.168.x.x 或 100.x.x.x',
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: pin,
                enabled: !busy,
                inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                keyboardType: TextInputType.number,
                maxLength: 8,
                decoration: const InputDecoration(labelText: '电脑端一次性配对码'),
              ),
              if (error != null) ...[
                Text(error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
                const SizedBox(height: 8),
              ],
              FilledButton(
                onPressed: busy
                    ? null
                    : () => _run(() => d.pair(host.text, pin.text.trim())),
                child: Text(busy ? '正在连接…' : '授权这台手机'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

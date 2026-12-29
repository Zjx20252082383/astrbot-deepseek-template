import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_inappwebview/flutter_inappwebview.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'chat_page.dart';
import 'floating.dart';
import 'platform_storage_stub.dart'
    if (dart.library.io) 'platform_storage_io.dart';
import 'server_address.dart';
import 'settings_page.dart';
import 'splash_page.dart';
import 'toolbox_page.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  FloatingBridge.install();
  runApp(const ShihaiApp());
}

class ShihaiApp extends StatelessWidget {
  const ShihaiApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
    title: '识海控制台',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF5266BC)),
      scaffoldBackgroundColor: const Color(0xFFF4F6FD),
      useMaterial3: true,
      inputDecorationTheme: const InputDecorationTheme(
        border: OutlineInputBorder(),
      ),
    ),
    home: const SplashGate(child: ConnectionPage()),
  );
}

class ConnectionPage extends StatefulWidget {
  const ConnectionPage({super.key});
  @override
  State<ConnectionPage> createState() => _ConnectionPageState();
}

class _ConnectionPageState extends State<ConnectionPage> {
  // 默认留空：首次打开让用户填自己的电脑地址，不把开发机内网 IP 打进安装包
  final _address = TextEditingController(text: '');
  final _form = GlobalKey<FormState>();
  bool _busy = true;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _restore();
    _maybeOpenFromBubble();
    _maybeOpenSettings();
    FloatingBridge.setOpenChatHandler(() {
      if (!mounted) return;
      if (!(ModalRoute.of(context)?.isCurrent ?? false)) return;
      _maybeOpenFromBubble();
    });
    FloatingBridge.setOpenSettingsHandler(_maybeOpenSettings);
  }

  /// 悬浮球连不上时点「改地址」：不管当时停在哪一页，都回到连接页。
  Future<void> _maybeOpenSettings() async {
    if (!FloatingBridge.supported || !mounted) return;
    if (!(await FloatingBridge.consumeOpenSettings())) return;
    if (!mounted) return;
    Navigator.of(context).popUntil((route) => route.isFirst);
  }

  /// 用户从悬浮卡片点「打开聊天」时，带着已保存地址直接进聊天页。
  Future<void> _maybeOpenFromBubble() async {
    if (!FloatingBridge.supported) return;
    final open = await FloatingBridge.consumeOpenChat();
    if (!open || !mounted) return;
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString('server_address');
      if (saved == null || saved.isEmpty || !mounted) return;
      final address = normalizeServerAddress(saved);
      await Navigator.of(context).push(
        MaterialPageRoute<void>(builder: (_) => ConsolePage(address: address)),
      );
    } catch (_) {
      /* 地址坏了就留在连接页，让用户手动改。 */
    }
  }

  Future<void> _restore() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString('server_address');
      if (mounted && saved != null) _address.text = saved;
    } catch (_) {
      if (mounted) _notice = '无法读取上次的地址，可以手动输入。';
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _open() async {
    if (!_form.currentState!.validate()) return;
    final address = normalizeServerAddress(_address.text);
    FocusScope.of(context).unfocus();
    setState(() {
      _busy = true;
      _notice = null;
    });
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server_address', address);
    } catch (_) {
      if (mounted) setState(() => _notice = '地址未能保存，本次仍可打开。');
    }
    if (!mounted) return;
    setState(() => _busy = false);
    await Navigator.of(context).push(
      MaterialPageRoute<void>(builder: (_) => ConsolePage(address: address)),
    );
  }

  @override
  void dispose() {
    FloatingBridge.setOpenChatHandler(null);
    FloatingBridge.setOpenSettingsHandler(null);
    _address.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('识海控制台')),
    body: SafeArea(
      child: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 580),
            child: Card(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Form(
                  key: _form,
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Icon(
                        Icons.dashboard_outlined,
                        size: 48,
                        color: Color(0xFF5266BC),
                      ),
                      const SizedBox(height: 16),
                      Text(
                        '连接你的识海',
                        style: Theme.of(context).textTheme.headlineSmall,
                      ),
                      const SizedBox(height: 8),
                      const Text('填写已启动的 Web 控制台地址。电脑上的后端服务需要保持运行。'),
                      const SizedBox(height: 24),
                      TextFormField(
                        controller: _address,
                        enabled: !_busy,
                        keyboardType: TextInputType.url,
                        autocorrect: false,
                        enableSuggestions: false,
                        decoration: const InputDecoration(
                          labelText: '服务地址',
                          hintText: 'http://<电脑IP>:6191/chat',
                        ),
                        validator: (value) {
                          try {
                            normalizeServerAddress(value ?? '');
                            return null;
                          } on FormatException catch (error) {
                            return error.message;
                          }
                        },
                        onFieldSubmitted: (_) {
                          if (!_busy) _open();
                        },
                      ),
                      const SizedBox(height: 16),
                      FilledButton.icon(
                        onPressed: _busy ? null : _open,
                        icon: const Icon(Icons.open_in_new),
                        label: Text(_busy ? '准备中…' : '进入识海'),
                      ),
                      if (_notice != null)
                        Padding(
                          padding: const EdgeInsets.only(top: 12),
                          child: Text(_notice!),
                        ),
                      const SizedBox(height: 20),
                      const Text(
                        '填电脑的局域网地址：http://<电脑IP>:6191/chat\n电脑走 Wi-Fi，IP 会随网络变，换网就改这里\n观测台在同一地址下把 /chat 去掉',
                      ),
                      const SizedBox(height: 12),
                      const Text(
                        '手机上的 127.0.0.1 指手机自身。远程服务地址请使用 HTTPS；不要把模型密钥填在这里。',
                        style: TextStyle(fontSize: 12, color: Colors.black54),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    ),
  );
}

class ConsolePage extends StatefulWidget {
  const ConsolePage({super.key, required this.address});
  final String address;
  @override
  State<ConsolePage> createState() => _ConsolePageState();
}

class _ConsolePageState extends State<ConsolePage> {
  InAppWebViewController? _controller;
  WebViewEnvironment? _environment;
  bool _ready = false;
  double _progress = 0;
  String? _error;
  Timer? _timer;
  int _generation = 0;
  // 聊天先走原生页（chat_page.dart）；留一个开关随时切回网页版（要录音时用）
  bool _nativeChat = true;
  // 0 = 聊天（原生 / 可切回 WebView），1 = 观测台（全原生）
  int _tab = 0;
  bool _floatingOn = false;
  bool _floatingBusy = false;
  final ValueNotifier<int> _settingsRefresh = ValueNotifier<int>(0);

  /// 去掉地址尾部的 /chat、/nebula 之类，拿到纯净的服务根
  String get _base {
    var a = widget.address.trim();
    a = a.replaceAll(RegExp(r'/+$'), '');
    for (final seg in ['/chat', '/nebula', '/index.html']) {
      if (a.toLowerCase().endsWith(seg)) {
        a = a.substring(0, a.length - seg.length);
        break;
      }
    }
    return a.replaceAll(RegExp(r'/+$'), '');
  }

  String get _tabUrl => '$_base/chat';

  @override
  void initState() {
    super.initState();
    _prepare();
    _syncFloating();
  }

  /// 服务已在跑时顺手把新地址同步过去；没跑就只更新按钮状态。
  Future<void> _syncFloating() async {
    if (!FloatingBridge.supported) return;
    final current = await FloatingBridge.status();
    if (!mounted || current == null) return;
    if (current.running) await FloatingBridge.start(_base);
    if (mounted) setState(() => _floatingOn = current.running);
  }

  /// 只是把悬浮球开关的实际状态捞回来，用于设置页展示。
  Future<void> _refreshFloating() async {
    if (!FloatingBridge.supported) return;
    final current = await FloatingBridge.status();
    if (!mounted || current == null) return;
    setState(() => _floatingOn = current.running);
  }

  Future<void> _toggleFloating() async {
    if (!FloatingBridge.supported || _floatingBusy) return;
    setState(() => _floatingBusy = true);
    try {
      if (_floatingOn) {
        await FloatingBridge.stop();
        if (!mounted) return;
        setState(() => _floatingOn = false);
        _snack('悬浮球已关闭');
        return;
      }
      await FloatingBridge.requestNotifications();
      var granted = await FloatingBridge.overlayGranted();
      if (!granted) {
        if (!mounted) return;
        final go = await showDialog<bool>(
          context: context,
          builder: (ctx) => AlertDialog(
            title: const Text('开启悬浮球'),
            content: const Text(
              '需要「显示在其他应用上层」权限，大肥鱼才能常驻在桌面和别的应用上。\n\n'
              '系统设置里找到「识海」，打开这个开关再返回即可。\n\n'
              '第一次点它截屏时，系统还会弹一次「开始录制或投放」的授权——'
              '这是安卓的限制，重启手机后需要重新确认，不是应用在偷偷录屏。',
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.of(ctx).pop(false),
                child: const Text('取消'),
              ),
              FilledButton(
                onPressed: () => Navigator.of(ctx).pop(true),
                child: const Text('去授权'),
              ),
            ],
          ),
        );
        if (go != true) return;
        await FloatingBridge.requestOverlay();
        for (var i = 0; i < 24 && mounted; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 500));
          granted = await FloatingBridge.overlayGranted();
          if (granted) break;
        }
      }
      if (!granted) {
        _snack('还没拿到悬浮窗权限，可以稍后再试');
        return;
      }
      final ok = await FloatingBridge.start(_base);
      if (!mounted) return;
      setState(() => _floatingOn = ok);
      _snack(ok ? '悬浮球已开启：回桌面就能看到，点一下大肥鱼截屏问 AI' : '悬浮球没能启动，请稍后再试');
    } finally {
      if (mounted) setState(() => _floatingBusy = false);
    }
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  void _switchTab(int index) {
    if (index == _tab) return;
    setState(() => _tab = index);
    if (index == 2) {
      _refreshFloating();
      _settingsRefresh.value++;
    }
  }

  Future<void> _prepare() async {
    try {
      if (!kIsWeb && defaultTargetPlatform == TargetPlatform.windows) {
        final version = await WebViewEnvironment.getAvailableVersion();
        if (version == null) {
          throw StateError('未找到 Microsoft Edge WebView2 Runtime，请安装后重新打开客户端。');
        }
        final folder = await webViewDataDirectory();
        _environment = await WebViewEnvironment.create(
          settings: WebViewEnvironmentSettings(userDataFolder: folder),
        );
      }
      if (!mounted) return;
      setState(() => _ready = true);
      // 原生聊天页不用等网页加载，只有切到 WebView 才计时
      if (!_nativeChat) _watchLoad();
    } catch (error) {
      if (mounted) setState(() => _error = '网页组件初始化失败：$error');
    }
  }

  void _watchLoad() {
    _timer?.cancel();
    _timer = Timer(const Duration(seconds: 30), () {
      if (mounted) setState(() => _error = '页面长时间未完成加载。请确认后端已启动、地址正确且网络可达。');
    });
  }

  void _retry() {
    if (_tab == 2) {
      _settingsRefresh.value++;
      return;
    }
    _controller = null;
    setState(() {
      _error = null;
      _progress = 0;
      _generation++;
    });
    if (!_ready) {
      _prepare();
    } else {
      _watchLoad();
    }
  }

  Future<void> _back() async {
    try {
      if (!kIsWeb && _controller != null && await _controller!.canGoBack()) {
        await _controller!.goBack();
        return;
      }
    } catch (_) {
      /* Returning to the connection page remains available. */
    }
    if (mounted) Navigator.of(context).pop();
  }

  @override
  void dispose() {
    _timer?.cancel();
    _settingsRefresh.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: false,
    onPopInvokedWithResult: (didPop, result) {
      if (!didPop) _back();
    },
    child: Scaffold(
      appBar: AppBar(
        automaticallyImplyLeading: false,
        leading: IconButton(
          onPressed: _back,
          tooltip: '返回',
          icon: const Icon(Icons.arrow_back),
        ),
        title: const Text('识海'),
        actions: [
          if (FloatingBridge.supported)
            IconButton(
              onPressed: _floatingBusy ? null : _toggleFloating,
              tooltip: _floatingOn ? '关闭悬浮球' : '开启悬浮球',
              icon: Icon(
                _floatingOn ? Icons.smart_toy : Icons.smart_toy_outlined,
                color: _floatingOn ? const Color(0xFF5266BC) : null,
              ),
            ),
          // 原生/网页聊天切换只管聊天页：放在观测台会点了没反应，
          // 2026-11-23 鑫鑫圈着问过一次，所以按 tab 显示。
          if (_tab == 0)
            IconButton(
              onPressed: () {
                final toWeb = _nativeChat;
                setState(() {
                  _nativeChat = !_nativeChat;
                  _error = null;
                });
                if (toWeb) {
                  _prepare();
                } else {
                  _timer?.cancel();
                }
              },
              tooltip: _nativeChat ? '切到网页聊天（能录音）' : '切回原生聊天',
              icon: Icon(_nativeChat ? Icons.public : Icons.phone_android),
            ),
          IconButton(
            onPressed: _retry,
            tooltip: '重新加载',
            icon: const Icon(Icons.refresh),
          ),
          IconButton(
            onPressed: () => Navigator.of(context).pop(),
            tooltip: '更换地址',
            icon: const Icon(Icons.swap_horiz),
          ),
        ],
      ),
      body: SafeArea(
        child: IndexedStack(
          index: _tab,
          children: [
            _nativeChat
                ? ChatPage(key: ValueKey('chat$_base'), base: _base)
                : Column(
                    children: [
                      Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 16,
                          vertical: 2,
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                _tabUrl,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                            if (FloatingBridge.supported)
                              TextButton.icon(
                                onPressed: _floatingBusy
                                    ? null
                                    : _toggleFloating,
                                icon: Icon(
                                  _floatingOn
                                      ? Icons.smart_toy
                                      : Icons.smart_toy_outlined,
                                  size: 18,
                                ),
                                label: Text(_floatingOn ? '悬浮球已开' : '开启悬浮球'),
                              ),
                          ],
                        ),
                      ),
                      if (_error == null && _progress < 1)
                        LinearProgressIndicator(
                          value: _progress == 0 ? null : _progress,
                        ),
                      Expanded(
                        child: _error != null
                            ? Center(
                                child: SingleChildScrollView(
                                  padding: const EdgeInsets.all(24),
                                  child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      const Icon(
                                        Icons.cloud_off_outlined,
                                        size: 48,
                                      ),
                                      const SizedBox(height: 16),
                                      Text(
                                        _error!,
                                        textAlign: TextAlign.center,
                                      ),
                                      if (kIsWeb)
                                        const Padding(
                                          padding: EdgeInsets.only(top: 12),
                                          child: Text(
                                            '浏览器端还需允许 iframe 嵌入；HTTPS 页面不能嵌入 HTTP 服务。',
                                            textAlign: TextAlign.center,
                                          ),
                                        ),
                                      const SizedBox(height: 16),
                                      FilledButton(
                                        onPressed: _retry,
                                        child: const Text('重试'),
                                      ),
                                      TextButton(
                                        onPressed: () =>
                                            Navigator.of(context).pop(),
                                        child: const Text('更换地址'),
                                      ),
                                    ],
                                  ),
                                ),
                              )
                            : !_ready
                            ? const Center(child: CircularProgressIndicator())
                            : InAppWebView(
                                key: ValueKey(_generation),
                                webViewEnvironment: _environment,
                                initialUrlRequest: URLRequest(
                                  url: WebUri(_tabUrl),
                                ),
                                initialSettings: InAppWebViewSettings(
                                  javaScriptEnabled: true,
                                  useShouldOverrideUrlLoading: true,
                                  // 聊天页要自己播语音，不能被"必须先点一下"挡住
                                  mediaPlaybackRequiresUserGesture: false,
                                  // 麦克风录音在 WebView 里要用 getUserMedia
                                  allowsInlineMediaPlayback: true,
                                ),
                                onPermissionRequest:
                                    (controller, request) async {
                                      // WebView 拿到录音请求时直接放行（系统层权限另有弹窗）
                                      return PermissionResponse(
                                        resources: request.resources,
                                        action: PermissionResponseAction.GRANT,
                                      );
                                    },
                                onWebViewCreated: (controller) {
                                  _controller = controller;
                                  // 聊天页每回一条就报一次表情，悬浮球立刻同步换脸
                                  controller.addJavaScriptHandler(
                                    handlerName: 'shihaiExpr',
                                    callback: (args) {
                                      if (args.isNotEmpty) {
                                        FloatingBridge.setExpression(
                                          '${args.first}',
                                        );
                                      }
                                      return null;
                                    },
                                  );
                                },
                                shouldOverrideUrlLoading:
                                    (controller, action) async {
                                      final scheme = action.request.url?.scheme;
                                      return scheme == 'http' ||
                                              scheme == 'https' ||
                                              scheme == 'about'
                                          ? NavigationActionPolicy.ALLOW
                                          : NavigationActionPolicy.CANCEL;
                                    },
                                onLoadStart: (controller, url) {
                                  if (!mounted) return;
                                  setState(() {
                                    _progress = 0;
                                  });
                                  _watchLoad();
                                },
                                onProgressChanged: (controller, progress) {
                                  if (mounted)
                                    setState(() => _progress = progress / 100);
                                },
                                onLoadStop: (controller, url) {
                                  _timer?.cancel();
                                  if (mounted) setState(() => _progress = 1);
                                },
                                onReceivedError: (controller, request, error) {
                                  if (request.isForMainFrame != true) return;
                                  _timer?.cancel();
                                  if (mounted) {
                                    setState(
                                      () => _error =
                                          '无法打开控制台：${error.description}\n请检查服务地址和电脑后端。',
                                    );
                                  }
                                },
                                onReceivedHttpError:
                                    (controller, request, response) {
                                      if (request.isForMainFrame != true)
                                        return;
                                      _timer?.cancel();
                                      if (mounted) {
                                        setState(
                                          () => _error =
                                              '服务返回 HTTP ${response.statusCode}。请检查地址或访问权限。',
                                        );
                                      }
                                    },
                              ),
                      ),
                    ],
                  ),
            // 2026-12-18：工具箱单独成一页——棋盘、快递通知、定时任务都在这儿，
            // 观测台那边只留「看」的部分。
            ToolboxPage(key: ValueKey('toolbox$_base'), base: _base),
            SettingsPage(
              base: _base,
              floatingSupported: FloatingBridge.supported,
              floatingOn: _floatingOn,
              floatingBusy: _floatingBusy,
              onToggleFloating: _toggleFloating,
              onChangeAddress: () => Navigator.of(context).pop(),
              onOpenChat: () => _switchTab(0),
              refreshSignal: _settingsRefresh,
            ),
          ],
        ),
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: _switchTab,
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.chat_bubble_outline),
            selectedIcon: Icon(Icons.chat_bubble),
            label: '聊天',
          ),
          NavigationDestination(
            icon: Icon(Icons.widgets_outlined),
            selectedIcon: Icon(Icons.widgets),
            label: '工具箱',
          ),
          NavigationDestination(
            icon: Icon(Icons.monitor_heart_outlined),
            selectedIcon: Icon(Icons.monitor_heart),
            label: '观测台',
          ),
        ],
      ),
    ),
  );
}

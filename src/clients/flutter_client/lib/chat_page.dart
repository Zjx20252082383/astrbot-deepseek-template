import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';

import 'api.dart';
import 'avatar_picker.dart';
import 'floating.dart';
import 'voice.dart';

/// 原生聊天页：跟 chat.html 一个后端、一套行为。
///
/// 期一：历史、多条气泡、流式上屏、表情头像。
/// 期二：按住说话（AudioRecord 录 wav → /api/voice/stt 转文字）＋她的语音条原生播放。
/// 两样都走 VoiceBridge.kt 那个 shihai/audio 通道，不引 record / just_audio。
class ChatPage extends StatefulWidget {
  const ChatPage({super.key, required this.base});

  final String base;

  @override
  State<ChatPage> createState() => _ChatPageState();
}

class _Msg {
  _Msg({
    required this.me,
    required this.text,
    required this.ts,
    this.expr,
    this.image,
    this.audio,
    this.bubbles = const [],
    this.error = false,
    this.spoken = false,
  });

  final bool me;
  final String text;
  final double ts;
  final String? expr;
  final String? image;
  final String? audio;
  final List<String> bubbles;
  final bool error;
  final bool spoken;     // 这条是自己按住说的
}

class _ChatPageState extends State<ChatPage> {
  final List<_Msg> _msgs = [];
  final TextEditingController _input = TextEditingController();
  final ScrollController _scroll = ScrollController();
  final FocusNode _focus = FocusNode();

  Timer? _pollTimer;
  double _lastTs = 0;
  bool _polling = false;
  bool _awaiting = false;
  DateTime? _waitFrom;
  bool _loading = true;
  String? _error;
  String _mood = '';

  bool _recording = false;
  DateTime? _recFrom;
  String? _playing;      // 正在放的那条语音的源地址，用来高亮 + 再点一下停
  String? _saying;       // 正在合成的那句话
  bool _transcribing = false;
  // 换过头像之后要绕开图片缓存，跟设置页一样带一个 ?v=时间戳
  int _avatarTs = 0;

  @override
  void initState() {
    super.initState();
    _loadHistory();
    // 放完/放失败都要把「正在放」的态收回来
    NativeVoice.onFinished(() {
      if (mounted) setState(() => _playing = null);
    });
    // 跟网页版同一条节奏：1.2 秒翻一次，有新内容才动界面
    _pollTimer = Timer.periodic(const Duration(milliseconds: 1200), (_) {
      _pollNew();
    });
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    // 页面没了就别留个录音线程和播放器在后台
    if (_recording) NativeVoice.stop(cancel: true);
    unawaited(NativeVoice.stopPlay());
    _input.dispose();
    _scroll.dispose();
    _focus.dispose();
    super.dispose();
  }

  String get _base => widget.base;

  Future<void> _loadHistory() async {
    try {
      final j = await apiGet(_base, '/api/chat/history',
          timeout: const Duration(seconds: 10));
      final items = (j['items'] as List?) ?? const [];
      final list = <_Msg>[];
      for (final raw in items) {
        if (raw is! Map) continue;
        final role = '${raw['role'] ?? ''}';
        final text = '${raw['text'] ?? ''}'.trim();
        final image = raw['image'] == null ? null : '${raw['image']}';
        final audio = raw['audio'] == null ? null : '${raw['audio']}';
        if (text.isEmpty && image == null && audio == null) continue;
        list.add(_Msg(
          me: role == 'user',
          text: text,
          ts: _num(raw['ts']),
          expr: raw['expr'] == null ? null : '${raw['expr']}',
          image: image,
          audio: audio,
          bubbles: role == 'user' || image != null || audio != null
              ? const []
              : _splitBubbles(text),
        ));
      }
      if (!mounted) return;
      setState(() {
        _msgs
          ..clear()
          ..addAll(list);
        _mood = '${j['mood'] ?? ''}';
        _loading = false;
        _error = null;
      });
      for (final m in list) {
        if (m.ts > _lastTs) _lastTs = m.ts;
      }
      _jumpToBottom();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = '$e';
      });
    }
  }

  Future<void> _pollNew() async {
    if (_polling || !mounted) return;
    _polling = true;
    try {
      final j = await apiGet(
        _base,
        '/api/chat/history?since=${Uri.encodeComponent('$_lastTs')}',
        timeout: const Duration(seconds: 6),
      );
      final items = (j['items'] as List?) ?? const [];
      final fresh = items
          .whereType<Map>()
          .where((m) => '${m['role'] ?? ''}' != 'user')
          .where((m) => '${m['text'] ?? ''}'.trim().isNotEmpty ||
              m['image'] != null ||
              m['audio'] != null)
          .toList();
      if (fresh.isEmpty) {
        if (_awaiting &&
            _waitFrom != null &&
            DateTime.now().difference(_waitFrom!).inSeconds > 90) {
          if (mounted) {
            setState(() {
              _awaiting = false;
              _waitFrom = null;
            });
          }
        }
        return;
      }
      for (final m in fresh) {
        final text = '${m['text'] ?? ''}'.trim();
        final image = m['image'] == null ? null : '${m['image']}';
        final audio = m['audio'] == null ? null : '${m['audio']}';
        final expr = m['expr'] == null ? null : '${m['expr']}';
        final ts = _num(m['ts']);
        if (ts > _lastTs) _lastTs = ts;
        // 语音、表情包不拆；纯文字才按换行/句末标点摊成几条，跟网页版一致
        final bubbles = (image != null || audio != null)
            ? const <String>[]
            : _splitBubbles(text);
        if (bubbles.length > 1) {
          for (var b = 0; b < bubbles.length; b++) {
            final part = bubbles[b];
            Future.delayed(Duration(milliseconds: 220 * b), () {
              if (!mounted) return;
              setState(() {
                _msgs.add(_Msg(
                  me: false,
                  text: part,
                  ts: ts,
                  expr: expr,
                  bubbles: [part],
                ));
              });
              _jumpToBottom();
            });
          }
        } else {
          if (mounted) {
            setState(() {
              _msgs.add(_Msg(
                me: false,
                text: text,
                ts: ts,
                expr: expr,
                image: image,
                audio: audio,
                bubbles: bubbles,
              ));
              _awaiting = false;
              _waitFrom = null;
            });
          }
          _jumpToBottom();
        }
        if (expr != null && expr.isNotEmpty) {
          // 聊天页换脸，悬浮球那边跟着一起换
          unawaited(FloatingBridge.setExpression(expr));
        }
      }
      if (fresh.isNotEmpty && mounted) {
        setState(() {
          _awaiting = false;
          _waitFrom = null;
        });
      }
      final mood = j['mood'] == null ? '' : '${j['mood']}'.trim();
      if (mood.isNotEmpty && mounted && mood != _mood) {
        setState(() => _mood = mood);
      }
    } catch (_) {
      // 连不上就等下一轮，不弹卡
    } finally {
      _polling = false;
    }
  }

  Future<void> _send({bool spoken = false}) async {
    final text = _input.text.trim();
    if (text.isEmpty) return;
    _input.clear();
    setState(() {
      _msgs.add(_Msg(
        me: true,
        text: text,
        ts: DateTime.now().microsecondsSinceEpoch / 1000000.0,
        spoken: spoken,
      ));
      _awaiting = true;
      _waitFrom = DateTime.now();
    });
    _jumpToBottom();
    try {
      // wait:0 = 只把话塞给她，回话经 /api/chat/history 一条条捡回来
      final j = await apiPost(
        _base,
        '/api/chat',
        {'text': text, 'voice': false, 'wait': 0},
        timeout: const Duration(seconds: 25),
      );
      if ('${j['status']}' != 'ok') {
        throw ApiException('${j['message'] ?? '没连上'}');
      }
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _awaiting = false;
        _waitFrom = null;
        _msgs.add(_Msg(
          me: false,
          text: '没连上电脑那边：$e',
          ts: DateTime.now().microsecondsSinceEpoch / 1000000.0,
          error: true,
        ));
      });
      _jumpToBottom();
    }
  }

  void _toast(String msg, {bool keep = false}) {
    final scaf = ScaffoldMessenger.maybeOf(context);
    if (scaf == null) return;
    scaf.hideCurrentSnackBar();
    if (msg.isEmpty) return;
    scaf.showSnackBar(SnackBar(
      content: Text(msg),
      behavior: SnackBarBehavior.floating,
      duration: Duration(milliseconds: keep ? 60000 : 2200),
      margin: const EdgeInsets.fromLTRB(16, 0, 16, 76),
    ));
  }

  Future<void> _recDown() async {
    if (_recording || _transcribing) return;
    final ok = await NativeVoice.start();
    if (!ok) {
      _toast('麦克风没开权限，去系统设置里把「录音」给它');
      return;
    }
    if (!mounted) return;
    setState(() {
      _recording = true;
      _recFrom = DateTime.now();
    });
    _toast('正在听…松手就发出去', keep: true);
  }

  Future<void> _recUp() async {
    if (!_recording) return;
    final held = DateTime.now().difference(_recFrom ?? DateTime.now());
    setState(() => _recording = false);
    if (held.inMilliseconds < 700) {
      await NativeVoice.stop(cancel: true);
      _toast('太短了，按住多说一会儿');
      return;
    }
    final r = await NativeVoice.stop();
    final path = '${r['path'] ?? ''}';
    final ms = (r['ms'] as num?)?.toInt() ?? 0;
    if (path.isEmpty) {
      _toast(ms < 700 ? '太短了，按住多说一会儿' : '这段没录上，再来一次');
      return;
    }
    if (!mounted) return;
    setState(() => _transcribing = true);
    _toast('听着…', keep: true);
    try {
      final j = await uploadStt(_base, path);
      final text = '${j['text'] ?? ''}'.trim();
      if (text.isEmpty) {
        throw ApiException('转写接口没给文字');
      }
      _toast('');
      if (!mounted) return;
      _input.text = text;
      setState(() => _transcribing = false);
      await _send(spoken: true);
    } catch (e) {
      if (!mounted) return;
      setState(() => _transcribing = false);
      _toast('没听清：$e');
    }
  }

  /// 历史里的 audio 是 `/assets/voice/xxx.wav`；正在回的这条可能是 data URI，
  /// 两种都要能放，所以判断一下再决定交给原生放哪个。
  Future<void> _playVoice(String src) async {
    if (_playing == src) {
      await NativeVoice.stopPlay();
      if (mounted) setState(() => _playing = null);
      return;
    }
    bool ok = false;
    if (src.startsWith('data:')) {
      final i = src.indexOf(',');
      ok = await NativeVoice.playBase64(i > 0 ? src.substring(i + 1) : '');
    } else if (src.startsWith('http')) {
      ok = await NativeVoice.playUrl(src);
    } else {
      final path = src.startsWith('/') ? '$_base$src' : '$_base/assets/voice/$src';
      ok = await NativeVoice.playUrl(path);
    }
    if (!mounted) return;
    setState(() => _playing = ok ? src : null);
    if (!ok) _toast('这条语音放不出来');
  }

  /// 点她这句话的喇叭：现合成现放，用的是她那把嗓子。
  Future<void> _speakText(String text) async {
    final tag = 'say:$text';
    if (_playing == tag) {
      await NativeVoice.stopPlay();
      if (mounted) setState(() => _playing = null);
      return;
    }
    if (_saying != null) return;
    setState(() => _saying = text);
    try {
      final j = await apiPost(
        _base,
        '/api/voice/speak',
        {'text': text},
        timeout: const Duration(seconds: 90),
      );
      final uri = '${j['audio'] ?? ''}';
      if (uri.isEmpty) throw ApiException('${j['message'] ?? '没合出来'}');
      final i = uri.indexOf(',');
      final ok = await NativeVoice.playBase64(i > 0 ? uri.substring(i + 1) : uri);
      if (!mounted) return;
      setState(() {
        _saying = null;
        _playing = ok ? tag : null;
      });
      if (!ok) _toast('这条放不出来');
    } catch (e) {
      if (!mounted) return;
      setState(() => _saying = null);
      _toast('这句我一时说不出来：$e');
    }
  }

  void _jumpToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_scroll.hasClients) return;
      _scroll.jumpTo(_scroll.position.maxScrollExtent);
    });
  }

  static double _num(Object? v) {
    if (v == null) return 0;
    final d = v is num ? v.toDouble() : double.tryParse('$v') ?? 0;
    return d;
  }

  /// 她的话常常是几条短气泡连着发；按换行、再按句末标点摊开，最多 4 条。
  static List<String> _splitBubbles(String t) {
    final s = t.trim();
    if (s.isEmpty) return const [''];
    if (s.length > 220) return [s];
    var parts = s
        .split(RegExp(r'\n+'))
        .map((e) => e.trim())
        .where((e) => e.isNotEmpty)
        .toList();
    if (parts.length == 1) {
      parts = RegExp(r'[^。！？!?…]+[。！？!?…]+|[^。！？!?…]+$')
          .allMatches(s)
          .map((m) => m.group(0)!.trim())
          .where((e) => e.isNotEmpty)
          .toList();
    }
    if (parts.length > 4) {
      final head = parts.take(3).toList();
      head.add(parts.skip(3).join());
      return head;
    }
    return parts.isEmpty ? [s] : parts;
  }

  String _fmtTs(double ts) {
    if (ts <= 0) return '';
    final dt = DateTime.fromMillisecondsSinceEpoch(
        ts > 1e12 ? ts.toInt() : (ts * 1000).toInt());
    final now = DateTime.now();
    String two(int x) => x < 10 ? '0$x' : '$x';
    final hm = '${two(dt.hour)}:${two(dt.minute)}';
    final today = DateTime(now.year, now.month, now.day);
    final that = DateTime(dt.year, dt.month, dt.day);
    if (that == today) return hm;
    if (today.difference(that).inDays == 1) return '昨天 $hm';
    return '${two(dt.month)}-${two(dt.day)} $hm';
  }

  /// 长按头像换图：系统相选一张 → base64 直传 /api/avatar。
  /// 2026-11-23 之前原生聊天页根本没有这个入口，只有网页版能换，
  /// 所以鑫鑫在 App 里怎么点都改不了。
  Future<void> _pickAvatar({required bool me}) async {
    final path = await AvatarPicker.pickImage();
    if (!mounted) return;
    if (path == null || path.isEmpty) {
      _toast('没选图，头像没动');
      return;
    }
    try {
      final bytes = await File(path).readAsBytes();
      if (bytes.isEmpty) {
        _toast('这张图读出来是空的');
        return;
      }
      final mime = path.toLowerCase().endsWith('.png') ? 'image/png' : 'image/jpeg';
      final b64 = base64Encode(bytes);
      final r = await apiPost(_base, '/api/avatar', {
        'who': me ? 'me' : 'bot',
        'image': 'data:$mime;base64,$b64',
      }, timeout: const Duration(seconds: 30));
      if (_base.isEmpty || '${r['status']}' != 'ok') {
        _toast('头像没换上：${r['message'] ?? r['status']}');
        return;
      }
      setState(() => _avatarTs = DateTime.now().millisecondsSinceEpoch);
      _toast(me ? '你的头像换好了' : '她的头像换好了');
    } catch (e) {
      _toast('头像没换上：$e');
    }
  }

  Widget _avatar({String? expr, required bool me}) {
    final url = me
        ? '$_base/assets/avatars/me.png?v=$_avatarTs'
        : (expr == null || expr.isEmpty
            ? '$_base/assets/avatars/bot.png?v=$_avatarTs'
            : '$_base/expressions/$expr.png');
    return GestureDetector(
      onLongPress: () => _pickAvatar(me: me),
      child: ClipOval(
      child: Image.network(
        url,
        width: 34,
        height: 34,
        fit: BoxFit.cover,
        errorBuilder: (_, __, ___) => Container(
          width: 34,
          height: 34,
          color: const Color(0xFFDDE5FB),
          alignment: Alignment.center,
          child: Icon(
            me ? Icons.person_outline : Icons.auto_awesome,
            size: 18,
            color: const Color(0xFF5266BC),
          ),
        ),
      ),
      ),
    );
  }

  Widget _bubbleText(String text, bool me, bool error, {bool spoken = false}) => Container(
        margin: const EdgeInsets.symmetric(vertical: 3),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
        constraints: const BoxConstraints(maxWidth: 300),
        decoration: BoxDecoration(
          color: me
              ? const Color(0xFF3D6BF3)
              : (error ? const Color(0xFFFFF1F0) : Colors.white),
          borderRadius: BorderRadius.circular(14),
          border: error
              ? Border.all(color: const Color(0xFFFFC9C4))
              : Border.all(color: const Color(0xFFE6ECF8)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            if (spoken) ...[
              const Icon(Icons.graphic_eq_rounded, size: 16, color: Colors.white70),
              const SizedBox(width: 6),
            ],
            Flexible(
              child: Text(
                text,
                style: TextStyle(
                  fontSize: 14.5,
                  height: 1.45,
                  color: me
                      ? Colors.white
                      : (error
                          ? const Color(0xFFB4433A)
                          : const Color(0xFF20283A)),
                ),
              ),
            ),
            if (!me && !error && text.trim().isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(left: 8),
                child: InkWell(
                  onTap: () => _speakText(text),
                  child: Icon(
                    _saying == text
                        ? Icons.hourglass_top_rounded
                        : Icons.volume_up_outlined,
                    size: 17,
                    color: const Color(0xFF8FA3C8),
                  ),
                ),
              ),
          ],
        ),
      );

  /// 她的语音条：点一下放，再点一下停。
  Widget _voiceBubble(String src) {
    final active = _playing == src;
    const bars = [10, 16, 22, 16, 10];
    return GestureDetector(
      onTap: () => _playVoice(src),
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 3),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
        constraints: const BoxConstraints(maxWidth: 300),
        decoration: BoxDecoration(
          color: active ? const Color(0xFFEFF4FF) : Colors.white,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: const Color(0xFFE6ECF8)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              active
                  ? Icons.pause_circle_filled_rounded
                  : Icons.play_circle_fill_rounded,
              size: 22,
              color: const Color(0xFF3D6BF3),
            ),
            const SizedBox(width: 8),
            for (var i = 0; i < bars.length; i++)
              Container(
                margin: const EdgeInsets.symmetric(horizontal: 1.5),
                width: 2.5,
                height: (bars[i] * (active ? 1.35 : 1.0)).toDouble(),
                decoration: BoxDecoration(
                  color: active
                      ? const Color(0xFF3D6BF3)
                      : const Color(0xFFB9C8F0),
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
            const SizedBox(width: 8),
            Text(
              active ? '播放中…' : '语音',
              style: const TextStyle(fontSize: 13, color: Color(0xFF5266BC)),
            ),
          ],
        ),
      ),
    );
  }

  Widget _row(_Msg m) {
    final side = m.me ? MainAxisAlignment.end : MainAxisAlignment.start;
    final bubbles = m.bubbles.isNotEmpty
        ? m.bubbles
        : (m.text.isEmpty ? const [''] : [m.text]);
    final body = Column(
      crossAxisAlignment:
          m.me ? CrossAxisAlignment.end : CrossAxisAlignment.start,
      children: [
        if (m.ts > 0)
          Padding(
            padding: const EdgeInsets.only(bottom: 2),
            child: Text(
              _fmtTs(m.ts),
              style: const TextStyle(fontSize: 11, color: Color(0xFF9AA7BE)),
            ),
          ),
        if (m.image != null)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 3),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(12),
              child: Image.network(
                m.image!.startsWith('http') ? m.image! : '$_base${m.image}',
                width: 190,
                fit: BoxFit.cover,
                errorBuilder: (_, __, ___) => const SizedBox.shrink(),
              ),
            ),
          ),
        for (final b in bubbles)
          if (b.isNotEmpty) _bubbleText(b, m.me, m.error, spoken: m.spoken),
        if (m.audio != null) _voiceBubble(m.audio!),
      ],
    );
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      child: Row(
        mainAxisAlignment: side,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (!m.me) ...[_avatar(expr: m.expr, me: false), const SizedBox(width: 8)],
          Flexible(child: body),
          if (m.me) ...[const SizedBox(width: 8), _avatar(me: true)],
        ],
      ),
    );
  }

  Widget _typing() => Padding(
        padding: const EdgeInsets.only(left: 12, right: 12, top: 4, bottom: 8),
        child: Row(
          children: [
            _avatar(me: false),
            const SizedBox(width: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: const Color(0xFFE6ECF8)),
              ),
              child: const Text('…',
                  style: TextStyle(color: Color(0xFF8A96AA), fontSize: 15)),
            ),
          ],
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        if (_mood.isNotEmpty)
          Container(
            width: double.infinity,
            padding: const EdgeInsets.fromLTRB(14, 6, 14, 6),
            color: const Color(0xFFF3F6FD),
            child: Text(
              _mood,
              style: const TextStyle(fontSize: 12, color: Color(0xFF6C7C9C)),
            ),
          ),
        Expanded(
          child: Container(
            color: const Color(0xFFF7F9FE),
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _error != null
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            const Icon(Icons.cloud_off_outlined, size: 42),
                            const SizedBox(height: 12),
                            Padding(
                              padding: const EdgeInsets.symmetric(horizontal: 28),
                              child: Text('$_error', textAlign: TextAlign.center),
                            ),
                            const SizedBox(height: 12),
                            FilledButton(
                              onPressed: () {
                                setState(() {
                                  _loading = true;
                                  _error = null;
                                });
                                _loadHistory();
                              },
                              child: const Text('重试'),
                            ),
                          ],
                        ),
                      )
                    : ListView(
                        controller: _scroll,
                        padding: const EdgeInsets.symmetric(vertical: 10),
                        children: [
                          if (_msgs.isEmpty)
                            const Padding(
                              padding: EdgeInsets.all(40),
                              child: Center(
                                child: Text('还没聊过，说一句试试',
                                    style: TextStyle(color: Color(0xFF9AA7BE))),
                              ),
                            ),
                          for (final m in _msgs) _row(m),
                          if (_awaiting) _typing(),
                        ],
                      ),
          ),
        ),
        Container(
          padding: const EdgeInsets.fromLTRB(10, 8, 10, 10),
          decoration: const BoxDecoration(
            color: Colors.white,
            border: Border(top: BorderSide(color: Color(0xFFE6ECF8))),
          ),
          child: SafeArea(
            top: false,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: TextField(
                    controller: _input,
                    focusNode: _focus,
                    minLines: 1,
                    maxLines: 4,
                    textInputAction: TextInputAction.newline,
                    decoration: InputDecoration(
                      hintText: '跟她说点什么…',
                      isDense: true,
                      filled: true,
                      fillColor: const Color(0xFFF4F7FD),
                      contentPadding: const EdgeInsets.symmetric(
                          horizontal: 14, vertical: 12),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(18),
                        borderSide: BorderSide.none,
                      ),
                    ),
                    onSubmitted: (_) => _send(),
                  ),
                ),
                const SizedBox(width: 8),
                // 按住说话：按下就开始录，松手就转文字发出去
                Listener(
                  onPointerDown: (_) => _recDown(),
                  onPointerUp: (_) => _recUp(),
                  onPointerCancel: (_) => _recUp(),
                  child: Container(
                    width: 42,
                    height: 42,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: _recording
                          ? const Color(0xFFF16363)
                          : const Color(0xFFF0F4FE),
                    ),
                    child: Icon(
                      _transcribing
                          ? Icons.hourglass_top_rounded
                          : Icons.mic_none_rounded,
                      size: 22,
                      color: _recording ? Colors.white : const Color(0xFF5266BC),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Material(
                  color: const Color(0xFF3D6BF3),
                  shape: const CircleBorder(),
                  child: InkWell(
                    customBorder: const CircleBorder(),
                    onTap: () => _send(),
                    child: const Padding(
                      padding: EdgeInsets.all(11),
                      child: Icon(Icons.send_rounded, color: Colors.white, size: 20),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

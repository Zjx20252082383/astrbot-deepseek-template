import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'api.dart';

/// 棋盘页：只负责「摆子、点点、把这一步交给服务端」。
///
/// 为什么算度不放在这儿（2026-12-04 鑫鑫定：棋盘长在手机上）：
/// 规则和 Pikafish 都在电脑上的 chess.py，手机端算一步要烧电也烧不出好棋。
/// 所以这里只存两样东西：盘面（服务端给的）和自己选中的那一格。
///
/// 2026-12-26 补：这一页现在是从工具箱点进来的独立全屏页，得自带 Scaffold。
/// 先前它只作为 tab 里的一段被摆着，外层的 Scaffold 替它撑起了 Material 与
/// 默认文字样式；单独 push 之后没人兜这两样，正文会掉到调试用的红色 48 px
/// 下划线字体上——看着就像布局炸了。
class ChessPage extends StatefulWidget {
  const ChessPage({super.key, required this.base});
  final String base;

  @override
  State<ChessPage> createState() => _ChessPageState();
}

class _ChessPageState extends State<ChessPage> {
  List<List<String>> _board = const [];
  List<List<int>> _legal = const [];
  List<Map<String, dynamic>> _history = const [];
  int? _selRank;
  int? _selFile;
  String _gameStatus = 'playing';
  String _winner = '';
  String _say = '';
  bool _check = false;
  bool _engineReady = true;
  bool _loading = true;
  bool _busy = false;
  String? _error;

  static const _glyph = {
    'K': '帅',
    'A': '仕',
    'B': '相',
    'N': '马',
    'R': '车',
    'C': '炮',
    'P': '兵',
    'k': '将',
    'a': '士',
    'b': '象',
    'n': '马',
    'r': '车',
    'c': '炮',
    'p': '卒',
  };

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    try {
      // 45 秒：第一次打开时 serve.py 那边可能还在冷启动插件模块（实测 9.5 秒），
      // 用默认 6 秒会直接报「连不上：TimeoutException after 0:00:06」。
      final data = await apiGet(
        widget.base,
        '/api/chess/state',
        timeout: const Duration(seconds: 45),
      );
      if (!mounted) return;
      if (data['status'] != 'ok') {
        setState(() {
          _loading = false;
          _error = '${data['message'] ?? '棋局读不出来'}';
        });
        return;
      }
      setState(() {
        _apply(data);
        _loading = false;
        _error = null;
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = '$e';
        });
      }
    }
  }

  void _apply(Map<String, dynamic> data) {
    _board = (data['board'] as List? ?? [])
        .map((row) => (row as List).map((c) => '$c').toList())
        .toList();
    _legal = (data['legal'] as List? ?? [])
        .map((mv) => (mv as List).map((n) => n as int).toList())
        .toList();
    _history = (data['history'] as List? ?? [])
        .map((h) => (h as Map).map((k, v) => MapEntry('$k', v)))
        .toList();
    _gameStatus = '${data['game_status'] ?? 'playing'}';
    _winner = '${data['winner'] ?? ''}';
    _say = '${data['say'] ?? ''}';
    _check = data['check'] == true;
    _engineReady = data['has_engine'] != false;
  }

  Future<void> _move(int r1, int f1, int r2, int f2) async {
    setState(() => _busy = true);
    try {
      final data = await apiPost(widget.base, '/api/chess/move', {
        'from': [r1, f1],
        'to': [r2, f2],
      }, timeout: const Duration(seconds: 45));
      if (!mounted) return;
      setState(() {
        _busy = false;
        _selRank = null;
        _selFile = null;
        if (data['status'] != 'ok') {
          _error = '${data['message'] ?? '这一步没走成'}';
        } else {
          _apply(data);
          _error = null;
        }
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = '$e';
        });
      }
    }
  }

  Future<void> _newGame() async {
    setState(() => _busy = true);
    try {
      final data = await apiPost(
        widget.base,
        '/api/chess/new',
        const <String, dynamic>{},
      );
      if (!mounted) return;
      setState(() {
        _busy = false;
        _selRank = null;
        _selFile = null;
        if (data['status'] == 'ok') {
          _apply(data);
          _error = null;
        }
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = '$e';
        });
      }
    }
  }

  bool _targetsFrom(int rank, int file) =>
      _legal.any((mv) => mv[0] == rank && mv[1] == file);

  void _onBoardTap(int rank, int file) {
    if (_busy || _gameStatus != 'playing') return;
    final selR = _selRank;
    final selF = _selFile;
    if (selR != null && selF != null) {
      final hit = _legal.any(
        (mv) =>
            mv[0] == selR && mv[1] == selF && mv[2] == rank && mv[3] == file,
      );
      if (hit) {
        _move(selR, selF, rank, file);
        return;
      }
    }
    final piece = _board[rank][file];
    if (piece != '.' &&
        piece.toUpperCase() == piece &&
        _targetsFrom(rank, file)) {
      setState(() {
        _selRank = rank;
        _selFile = file;
      });
    } else {
      setState(() {
        _selRank = null;
        _selFile = null;
      });
    }
  }

  String get _statusLine {
    if (_gameStatus == 'over') {
      return switch (_winner) {
        'w' => '这局你赢了',
        'b' => '这局她赢了',
        _ => '棋局结束',
      };
    }
    if (_busy) return '她在想…';
    if (_check) return '你被将军了，先应将';
    return '轮到你走（红先）';
  }

  /// 三种状态（加载、出错、正常）都套同一层壳：标题栏 + 底色 + 返回。
  Widget _shell(Widget body) {
    return Scaffold(
      backgroundColor: const Color(0xFFF7F4EC),
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        title: const Text('棋局'),
      ),
      body: body,
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return _shell(const Center(child: CircularProgressIndicator()));
    }
    if (_error != null && _board.isEmpty) {
      return _shell(
        Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(Icons.grid_off_outlined, size: 44),
                const SizedBox(height: 12),
                Text('棋局暂时打不开：$_error', textAlign: TextAlign.center),
                const SizedBox(height: 12),
                FilledButton(onPressed: _refresh, child: const Text('重试')),
              ],
            ),
          ),
        ),
      );
    }
    final recent = _history.length >= 2
        ? '${_history[_history.length - 2]['text']} · ${_history.last['text']}'
        : (_history.isEmpty ? '还没开走' : '${_history.last['text']}');

    return _shell(
      SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
          child: Column(
            children: [
              _sayBubble(),
              const SizedBox(height: 8),
              Expanded(
                child: Center(
                  child: AspectRatio(
                    aspectRatio: 9 / 10,
                    child: LayoutBuilder(
                      builder: (context, box) {
                        final cell = math.min(
                          box.maxWidth / 9,
                          box.maxHeight / 10,
                        );
                        return GestureDetector(
                          behavior: HitTestBehavior.opaque,
                          onTapDown: (d) {
                            final f = (d.localPosition.dx / cell).floor();
                            final dRow = (d.localPosition.dy / cell).floor();
                            if (f < 0 || f > 8 || dRow < 0 || dRow > 9) return;
                            _onBoardTap(9 - dRow, f);
                          },
                          child: CustomPaint(
                            size: Size(cell * 9, cell * 10),
                            painter: _BoardPainter(
                              board: _board,
                              cell: cell,
                              glyph: _glyph,
                              selRank: _selRank,
                              selFile: _selFile,
                              targets: _legal
                                  .where(
                                    (mv) =>
                                        _selRank != null &&
                                        mv[0] == _selRank &&
                                        mv[1] == _selFile,
                                  )
                                  .map((mv) => [mv[2], mv[3]])
                                  .toList(),
                            ),
                          ),
                        );
                      },
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  _statusLine,
                  style: TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: _check ? Colors.red.shade700 : null,
                  ),
                ),
              ),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  TextButton.icon(
                    onPressed: _busy ? null : _refresh,
                    icon: const Icon(Icons.refresh, size: 18),
                    label: const Text('刷新'),
                  ),
                  TextButton.icon(
                    onPressed: _busy ? null : _newGame,
                    icon: const Icon(Icons.replay, size: 18),
                    label: const Text('再来一盘'),
                  ),
                ],
              ),
              Text(
                _engineReady
                    ? '对手：小满（本地引擎）· 最近：$recent'
                    : '对手：小满（兜底算法，Pikafish 不在）· 最近：$recent',
                style: Theme.of(context).textTheme.bodySmall,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
              if (_error != null && _board.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    _error!,
                    style: TextStyle(color: Colors.red.shade700, fontSize: 12),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _sayBubble() {
    final text = _say.isEmpty
        ? (_gameStatus == 'over' ? '这局结束了，再来一盘？' : '你先走，我看着。')
        : _say;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: const Color(0xFFF6F1E7),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFE0D5C0)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const CircleAvatar(
            radius: 14,
            backgroundColor: Color(0xFFB23A2E),
            child: Text(
              '满',
              style: TextStyle(color: Colors.white, fontSize: 12),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: const TextStyle(height: 1.4))),
        ],
      ),
    );
  }
}

class _BoardPainter extends CustomPainter {
  _BoardPainter({
    required this.board,
    required this.cell,
    required this.glyph,
    required this.selRank,
    required this.selFile,
    required this.targets,
  });

  final List<List<String>> board;
  final double cell;
  final Map<String, String> glyph;
  final int? selRank;
  final int? selFile;
  final List<List<int>> targets;

  static const _wood = Color(0xFFF3D9A6);
  static const _edge = Color(0xFFC79A5B);
  static const _line = Color(0xFF8A5A2B);
  static const _red = Color(0xFFB23A2E);
  static const _black = Color(0xFF2B2B2B);

  Offset _center(int rank, int file) =>
      Offset(file * cell + cell / 2, (9 - rank) * cell + cell / 2);

  @override
  void paint(Canvas canvas, Size size) {
    final bg = Paint()..color = _wood;
    canvas.drawRect(Offset.zero & size, bg);

    final border = Paint()
      ..color = _edge
      ..style = PaintingStyle.stroke
      ..strokeWidth = cell * 0.16;
    canvas.drawRect(
      Rect.fromLTWH(cell * 0.08, cell * 0.08, cell * 8.84, cell * 9.84),
      border,
    );

    final line = Paint()
      ..color = _line
      ..strokeWidth = 1.1;

    // 竖线：两侧贯通，中间 7 条在楚河处断开
    for (var f = 0; f < 9; f++) {
      final x = f * cell + cell / 2;
      if (f == 0 || f == 8) {
        canvas.drawLine(Offset(x, cell / 2), Offset(x, cell * 9.5), line);
      } else {
        canvas.drawLine(Offset(x, cell / 2), Offset(x, cell * 4.5), line);
        canvas.drawLine(Offset(x, cell * 5.5), Offset(x, cell * 9.5), line);
      }
    }
    // 横线
    for (var r = 0; r < 10; r++) {
      final y = r * cell + cell / 2;
      canvas.drawLine(Offset(cell / 2, y), Offset(cell * 8.5, y), line);
    }
    // 九宫斜线
    for (final top in [0.0, 7.0]) {
      canvas.drawLine(
        Offset(cell * 3.5, cell * (top + 0.5)),
        Offset(cell * 5.5, cell * (top + 2.5)),
        line,
      );
      canvas.drawLine(
        Offset(cell * 5.5, cell * (top + 0.5)),
        Offset(cell * 3.5, cell * (top + 2.5)),
        line,
      );
    }

    // 楚河汉界
    final tp = TextPainter(
      text: const TextSpan(
        text: '楚 河          汉 界',
        style: TextStyle(
          color: _line,
          fontSize: 13,
          letterSpacing: 2,
          fontWeight: FontWeight.w600,
        ),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    tp.paint(
      canvas,
      Offset((cell * 9 - tp.width) / 2, cell * 5 - tp.height / 2),
    );

    // 可走点
    final dot = Paint()..color = _red.withValues(alpha: 0.55);
    for (final t in targets) {
      canvas.drawCircle(_center(t[0], t[1]), cell * 0.13, dot);
    }

    // 棋子
    for (var rank = 0; rank < 10; rank++) {
      for (var file = 0; file < 9; file++) {
        final ch = board[rank][file];
        if (ch == '.' || ch.isEmpty) continue;
        _drawPiece(canvas, rank, file, ch);
      }
    }
  }

  void _drawPiece(Canvas canvas, int rank, int file, String ch) {
    final c = _center(rank, file);
    final r = cell * 0.44;
    final isRed = ch == ch.toUpperCase();
    final color = isRed ? _red : _black;

    final shadow = Paint()..color = Colors.black.withValues(alpha: 0.12);
    canvas.drawCircle(c.translate(0, cell * 0.04), r, shadow);
    canvas.drawCircle(c, r, Paint()..color = const Color(0xFFFFF3D9));
    canvas.drawCircle(
      c,
      r,
      Paint()
        ..color = color.withValues(alpha: 0.85)
        ..style = PaintingStyle.stroke
        ..strokeWidth = cell * 0.05,
    );
    if (selRank == rank && selFile == file) {
      canvas.drawCircle(
        c,
        r + cell * 0.06,
        Paint()
          ..color = _red
          ..style = PaintingStyle.stroke
          ..strokeWidth = cell * 0.06,
      );
    }

    final tp = TextPainter(
      text: TextSpan(
        text: glyph[ch] ?? ch,
        style: TextStyle(
          color: color,
          fontSize: cell * 0.5,
          fontWeight: FontWeight.w700,
        ),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    tp.paint(canvas, c - Offset(tp.width / 2, tp.height / 2));
  }

  @override
  bool shouldRepaint(covariant _BoardPainter old) => true;
}

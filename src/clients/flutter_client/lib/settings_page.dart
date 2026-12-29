import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'audit_page.dart';
import 'curve_page.dart';
import 'fleet_page.dart';
// 2026-12-18：未来管理（定时提醒/短信任务/调度配置）整体搬去工具箱页，
// 观测台不再挂这个入口，所以这里也不再 import future_page。
import 'guardian_page.dart';
import 'logs_page.dart';
import 'nebula_page.dart';
import 'now_card.dart';
import 'overview_page.dart';
import 'params_page.dart';
import 'persona_page.dart';
import 'ui.dart';

/// 观测台（原「设置」）：手机侧唯一的管理 hub。
/// 上半是实时观测（心智总览 / 日志，原生页直连 /api/state 与 /api/logs），
/// 下半是各处管理面板（曲线、星云、人设、未来、编队、监护、参数）。
/// 全原生，不再有 WebView 那一屏。
class SettingsPage extends StatefulWidget {
  const SettingsPage({
    super.key,
    required this.base,
    required this.floatingSupported,
    required this.floatingOn,
    required this.floatingBusy,
    required this.onToggleFloating,
    required this.onChangeAddress,
    required this.onOpenChat,
    this.refreshSignal,
  });

  final String base;
  final bool floatingSupported;
  final bool floatingOn;
  final bool floatingBusy;
  final Future<void> Function() onToggleFloating;
  final VoidCallback onChangeAddress;
  final VoidCallback onOpenChat;
  final Listenable? refreshSignal;

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  bool _pinging = false;
  bool? _pingOk;
  int? _pingMs;
  String? _pingMsg;

  int _botTs = 0;
  int _meTs = 0;
  Timer? _pingTimer;

  @override
  void initState() {
    super.initState();
    _ping();
    _pingTimer = Timer.periodic(const Duration(seconds: 8), (_) {
      if (!_pinging) _ping();
    });
    widget.refreshSignal?.addListener(_ping);
    _loadAvatars();
  }

  @override
  void dispose() {
    widget.refreshSignal?.removeListener(_ping);
    _pingTimer?.cancel();
    super.dispose();
  }

  Future<void> _ping() async {
    if (_pinging) return;
    setState(() {
      _pinging = true;
      _pingMsg = null;
    });
    final sw = Stopwatch()..start();
    try {
      // 8 秒 + 失败再试一次：serve.py 冷启动/被一个慢请求（棋盘首次 import 约 9.5 秒）
      // 占住时，5 秒就判「离线」是误报。两次都失败才算真离线。
      var j = await apiGet(
        widget.base,
        '/api/ping',
        timeout: const Duration(seconds: 8),
      );
      if (j['status'] != 'ok') {
        j = await apiGet(
          widget.base,
          '/api/ping',
          timeout: const Duration(seconds: 8),
        );
      }
      sw.stop();
      if (!mounted) return;
      setState(() {
        _pingOk = j['status'] == 'ok';
        _pingMs = sw.elapsedMilliseconds;
        _pingMsg = _pingOk == true ? '后端在线' : '返回异常：${j['message'] ?? '未知'}';
      });
    } catch (e) {
      sw.stop();
      if (!mounted) return;
      // 第一次抛异常也再试一次：真的断网/地址错了两次都会失败，慢≠离线。
      try {
        final j2 = await apiGet(
          widget.base,
          '/api/ping',
          timeout: const Duration(seconds: 8),
        );
        if (!mounted) return;
        setState(() {
          _pingOk = j2['status'] == 'ok';
          _pingMs = sw.elapsedMilliseconds;
          _pingMsg = _pingOk == true ? '后端在线' : '返回异常：${j2['message'] ?? '未知'}';
        });
        return;
      } catch (_) {}
      if (!mounted) return;
      setState(() {
        _pingOk = false;
        _pingMs = null;
        _pingMsg = '$e';
      });
    } finally {
      if (mounted) setState(() => _pinging = false);
    }
  }

  Future<void> _loadAvatars() async {
    try {
      final j = await apiGet(
        widget.base,
        '/api/avatar',
        timeout: const Duration(seconds: 6),
      );
      if (!mounted) return;
      setState(() {
        _botTs = (j['bot'] is Map) ? (j['bot']['ts'] as num?)?.toInt() ?? 0 : 0;
        _meTs = (j['me'] is Map) ? (j['me']['ts'] as num?)?.toInt() ?? 0 : 0;
      });
    } catch (_) {
      // 头像只是摆设，拿不到就不显示
    }
  }

  void _open(Widget page) {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => page));
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(14, 8, 14, 28),
      children: [
        _heading(),
        NowCard(
          base: widget.base,
          onOpen: () => _open(OverviewPage(base: widget.base)),
        ),
        const SizedBox(height: 12),
        _section('实时观测', [
          _navTile(
            Icons.monitor_heart_outlined,
            '心智总览',
            '表达意愿度（u − θ）· 开口闸四道 · 六维情绪 · 最近一次主动决定（2 秒一刷）',
            OverviewPage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.receipt_long_outlined,
            '日志',
            'astrbot.log 实时跟读，按级别筛选、按关键词过滤，长按复制一行',
            LogsPage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.assignment_outlined,
            '审计看板',
            '念头流（system 全文）· 开口漏斗 · 日常格栅 · 题材热力 · SNF 双栏 · 三本账对账 · Q 表与隐私闸',
            AuditPage(base: widget.base),
          ),
        ]),
        _section('管理', [
          _navTile(
            Icons.show_chart,
            '时间曲线',
            '脑状态随时间变化 · 六维情绪当前值（服务端聚合，不拉 29 MB 历史）',
            CurvePage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.blur_on,
            '记忆星云',
            '原生星盘：半径=重要性、绕一圈=时间轴，能转能捏能点开一条',
            NebulaPage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.person_outline,
            '人物设定',
            '文字人设 + 数值人格（ψ 与目标共九根滑杆）',
            PersonaPage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.widgets_outlined,
            '插件编队',
            '六件套清单 · 链路自检 I1–I4 · 平台连接',
            FleetPage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.shield_outlined,
            '监护设置',
            '开口闸、自我调节、安静时段（真实参数写回）',
            GuardianPage(base: widget.base),
          ),
          _divider(),
          _navTile(
            Icons.tune,
            '全部参数',
            '60 项脑参数一次列出，能读也能改（搜名字或说明）',
            ParamsPage(base: widget.base),
          ),
        ]),
        _section('悬浮球', [
          if (!widget.floatingSupported)
            Text(
              '当前平台不支持悬浮球（仅 Android 原生端有）。',
              style: TextStyle(fontSize: 12.5, color: theme.hintColor),
            )
          else
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              dense: true,
              title: Text(widget.floatingOn ? '悬浮球已开启' : '悬浮球未开启'),
              subtitle: Text(
                widget.floatingOn
                    ? '点一下开聊天小窗（带输入框），连点两下截屏，长按打开识海'
                    : '开启后她会常驻在桌面和其他应用之上',
                style: const TextStyle(fontSize: 11.5),
              ),
              value: widget.floatingOn,
              onChanged: widget.floatingBusy
                  ? null
                  : (_) => widget.onToggleFloating(),
            ),
        ]),
        _section('连接', [
          Row(
            children: [
              Expanded(
                child: SelectableText(
                  widget.base,
                  style: const TextStyle(
                    fontFamily: 'monospace',
                    fontSize: 12.5,
                    height: 1.4,
                  ),
                ),
              ),
              const SizedBox(width: 6),
              _statusChip(),
            ],
          ),
          if (_pingMsg != null) ...[
            const SizedBox(height: 6),
            Text(
              _pingMsg!,
              style: TextStyle(fontSize: 12, color: theme.hintColor),
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: _pinging ? null : _ping,
                icon: const Icon(Icons.network_check, size: 18),
                label: Text(_pinging ? '测试中…' : '测试连接'),
              ),
              OutlinedButton.icon(
                onPressed: widget.onChangeAddress,
                icon: const Icon(Icons.swap_horiz, size: 18),
                label: const Text('换地址'),
              ),
              FilledButton.tonalIcon(
                onPressed: widget.onOpenChat,
                icon: const Icon(Icons.chat_bubble_outline, size: 18),
                label: const Text('去聊天'),
              ),
            ],
          ),
        ]),
        _section('关于', [
          Row(
            children: [
              _avatarCircle('bot', _botTs, '她'),
              const SizedBox(width: 14),
              _avatarCircle('me', _meTs, '我'),
              const SizedBox(width: 14),
              Expanded(
                child: Text(
                  '长按聊天页里她的头像（或你自己的头像）就能换，这里只做预览。',
                  style: TextStyle(fontSize: 11.5, color: theme.hintColor),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            '识海 · 原生壳 + 原生观测台\n'
            '每张面板都直连 ${widget.base} 的同一份状态：'
            '状态走 /api/state，日志走 /api/logs，参数写回 /api/control。',
            style: TextStyle(
              fontSize: 11.5,
              height: 1.6,
              color: theme.hintColor,
            ),
          ),
        ]),
      ],
    );
  }

  Widget _heading() {
    final ok = _pingOk;
    final color = ok == null ? kDim : (ok ? kCyan : const Color(0xFFD95757));
    final failed = ok == false && !_pinging && _pingMsg != null;
    return Padding(
      padding: const EdgeInsets.fromLTRB(2, 4, 2, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              const Text(
                '观测台',
                style: TextStyle(
                  fontSize: 24,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 1.0,
                ),
              ),
              const SizedBox(width: 8),
              Padding(
                padding: const EdgeInsets.only(bottom: 3),
                child: badge(
                  _pinging ? '连接中' : (ok == null ? '未测' : (ok ? '在线' : '离线')),
                  color: color,
                ),
              ),
            ],
          ),
          if (failed) ...[
            const SizedBox(height: 6),
            Text(
              _pingMsg!,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 12, color: Color(0xFFD95757)),
            ),
          ],
        ],
      ),
    );
  }

  Widget _navTile(IconData icon, String title, String sub, Widget page) {
    return ListTile(
      contentPadding: EdgeInsets.zero,
      dense: true,
      leading: Container(
        width: 36,
        height: 36,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: kIce.withValues(alpha: 0.10),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Icon(icon, size: 19, color: kIce),
      ),
      title: Text(title, style: const TextStyle(fontSize: 14)),
      subtitle: Text(
        sub,
        style: const TextStyle(fontSize: 11.5, height: 1.4, color: kDim),
      ),
      trailing: const Icon(Icons.chevron_right, size: 20, color: kDim),
      onTap: () => _open(page),
    );
  }

  Widget _divider() => Divider(
    height: 1,
    thickness: 1,
    color: Colors.black.withValues(alpha: 0.05),
  );

  Widget _statusChip() {
    final ok = _pingOk;
    final color = ok == null
        ? Colors.blueGrey
        : (ok ? kCyan : const Color(0xFFD95757));
    final label = _pinging
        ? '测…'
        : ok == null
        ? '未测'
        : (ok ? '${_pingMs ?? 0}ms' : '离线');
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: color.withValues(alpha: 0.35)),
      ),
      child: Text(label, style: TextStyle(fontSize: 11.5, color: color)),
    );
  }

  Widget _avatarCircle(String who, int ts, String cap) {
    final url = '${widget.base}/assets/avatars/$who.png?v=$ts';
    return Column(
      children: [
        Container(
          width: 56,
          height: 56,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: const Color(0xFFE8F0FB),
            boxShadow: [
              BoxShadow(
                color: kIce.withValues(alpha: 0.18),
                blurRadius: 9,
                offset: const Offset(0, 2),
              ),
            ],
          ),
          clipBehavior: Clip.antiAlias,
          child: ts > 0
              ? Image.network(
                  url,
                  fit: BoxFit.cover,
                  errorBuilder: (_, __, ___) =>
                      const Icon(Icons.person_outline),
                )
              : const Icon(Icons.person_outline),
        ),
        const SizedBox(height: 4),
        Text(cap, style: const TextStyle(fontSize: 11.5)),
      ],
    );
  }

  Widget _section(String title, List<Widget> children) {
    return Card(
      elevation: 0,
      margin: const EdgeInsets.only(bottom: 12),
      color: Colors.white,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: Colors.black.withValues(alpha: 0.06)),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              title.toUpperCase(),
              style: const TextStyle(
                fontSize: 11,
                letterSpacing: 1.4,
                fontWeight: FontWeight.w600,
                color: kIce,
              ),
            ),
            const SizedBox(height: 10),
            ...children,
          ],
        ),
      ),
    );
  }
}

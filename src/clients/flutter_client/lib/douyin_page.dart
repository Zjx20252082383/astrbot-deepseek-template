import 'package:flutter/material.dart';

import 'api.dart';
import 'douyin_detail_page.dart';
import 'ui.dart';

/// 她在抖音那边的痕迹：刷过什么、回过谁、发过什么。
///
/// 数据全在电脑上（浏览台账 douyin_watch.json、回过的评论、发布记录），
/// 这一页只读，取一次铺三块，不在这里做任何写操作。
class DouyinPage extends StatefulWidget {
  const DouyinPage({super.key, required this.base});
  final String base;

  @override
  State<DouyinPage> createState() => _DouyinPageState();
}

class _DouyinPageState extends State<DouyinPage> {
  bool _loading = true;
  String? _error;
  List<Map<String, dynamic>> _watched = [];
  List<Map<String, dynamic>> _replied = [];
  List<Map<String, dynamic>> _posts = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final r = await apiGet(
        widget.base,
        '/api/douyin/board?limit=30',
        timeout: const Duration(seconds: 12),
      );
      if (r['status'] != 'ok') {
        throw ApiException('${r['message'] ?? '服务端没给数据'}');
      }
      List<Map<String, dynamic>> rows(Object? v) => (((v as List?) ?? const [])
          .whereType<Map>()
          .map((m) => m.map((k, x) => MapEntry('$k', x)))
          .toList());
      if (!mounted) return;
      setState(() {
        _watched = rows(r['watched']).reversed.toList();
        _replied = rows(r['replied']).reversed.toList();
        _posts = rows(r['posts']);
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = '$e';
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        title: const Text('她的抖音'),
        actions: [
          IconButton(
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh),
            tooltip: '刷新',
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : ListView(
                padding: const EdgeInsets.fromLTRB(12, 10, 12, 28),
                children: [
                  if (_error != null) ...[
                    Text(
                      _error!,
                      style: TextStyle(
                        color: theme.colorScheme.error,
                        fontSize: 12.5,
                      ),
                    ),
                    const SizedBox(height: 10),
                  ],
                  _section(
                    theme,
                    title: '刷到的',
                    hint: _watched.isEmpty
                        ? '台账里还没有浏览记录'
                        : '最近 ${_watched.length} 次',
                    empty: _watched.isEmpty,
                    child: Column(
                      children: _watched
                          .map((w) => _watchTile(w, theme))
                          .toList(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  _section(
                    theme,
                    title: '回过的评论',
                    hint: _replied.isEmpty
                        ? '还没回过谁'
                        : '最近 ${_replied.length} 条',
                    empty: _replied.isEmpty,
                    child: Column(
                      children: _replied
                          .map((r) => _replyTile(r, theme))
                          .toList(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  _section(
                    theme,
                    title: '发出去的',
                    hint: _posts.isEmpty ? '还没发过作品' : '${_posts.length} 条记录',
                    empty: _posts.isEmpty,
                    child: Column(
                      children: _posts.map((p) => _postTile(p, theme)).toList(),
                    ),
                  ),
                ],
              ),
      ),
    );
  }

  Widget _section(
    ThemeData theme, {
    required String title,
    required String hint,
    required bool empty,
    required Widget child,
  }) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: const Color(0xFFDCE5F7)),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 10),
            child: Row(
              children: [
                Text(
                  title,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    hint,
                    style: const TextStyle(fontSize: 11.5, color: kDim),
                  ),
                ),
              ],
            ),
          ),
          const Divider(height: 1),
          if (empty)
            const Padding(
              padding: EdgeInsets.symmetric(horizontal: 14, vertical: 16),
              child: Text('空着', style: TextStyle(fontSize: 12.5, color: kDim)),
            )
          else
            child,
        ],
      ),
    );
  }

  Widget _watchTile(Map<String, dynamic> w, ThemeData theme) {
    final tags = (w['tags'] as List?) ?? const [];
    final briefs = (w['briefs'] as List?) ?? const [];
    final shot = '${w['shot'] ?? ''}';
    final off = w['off_target'] == true;
    return InkWell(
      onTap: () => Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) =>
              DouyinDetailPage(base: widget.base, type: 'watch', data: w),
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Text(
                  '${w['t'] ?? ''}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontFamily: 'monospace',
                    color: kDim,
                  ),
                ),
                const SizedBox(width: 8),
                Text(
                  '${w['kind'] ?? ''}',
                  style: const TextStyle(fontSize: 11, color: kCyan),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '${w['keyword'] ?? ''}'.isEmpty
                        ? '（没指定关键词）'
                        : '「${w['keyword']}」',
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                if (off)
                  const Text(
                    '跑偏',
                    style: TextStyle(fontSize: 11, color: Color(0xFFD9822B)),
                  ),
              ],
            ),
            if (tags.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  children: tags
                      .map(
                        (t) => Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 7,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            color: const Color(0xFFEAF1FF),
                            borderRadius: BorderRadius.circular(6),
                          ),
                          child: Text(
                            '$t',
                            style: const TextStyle(fontSize: 11, color: kIce),
                          ),
                        ),
                      )
                      .toList(),
                ),
              ),
            for (final b in briefs.take(3))
              Padding(
                padding: const EdgeInsets.only(top: 5),
                child: Text(
                  '· $b',
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.45,
                    color: theme.hintColor,
                  ),
                ),
              ),
            if (shot.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(8),
                  child: Image.network(
                    '${widget.base}/douyin_shot/${Uri.encodeComponent(shot)}?w=720',
                    height: 150,
                    fit: BoxFit.cover,
                    cacheWidth: 720,
                    loadingBuilder: (context, child, progress) {
                      if (progress == null) return child;
                      return const SizedBox(
                        height: 150,
                        child: Center(
                          child: SizedBox(
                            width: 22,
                            height: 22,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          ),
                        ),
                      );
                    },
                    errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _replyTile(Map<String, dynamic> r, ThemeData theme) {
    return InkWell(
      onTap: () => Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) =>
              DouyinDetailPage(base: widget.base, type: 'reply', data: r),
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Text(
                  '${r['t'] ?? ''}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontFamily: 'monospace',
                    color: kDim,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '${r['name'] ?? ''}',
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 5),
            Text(
              '对方：${r['orig'] ?? ''}',
              style: TextStyle(
                fontSize: 12,
                height: 1.45,
                color: theme.hintColor,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              '她回：${r['reply'] ?? ''}',
              style: const TextStyle(fontSize: 12.5, height: 1.45),
            ),
          ],
        ),
      ),
    );
  }

  Widget _postTile(Map<String, dynamic> p, ThemeData theme) {
    final file = '${p['file'] ?? ''}';
    final title = '${p['title'] ?? ''}';
    final caption = '${p['caption'] ?? ''}';
    return InkWell(
      onTap: () => Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) =>
              DouyinDetailPage(base: widget.base, type: 'post', data: p),
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Text(
                  '${p['t'] ?? ''}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontFamily: 'monospace',
                    color: kDim,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    title.isEmpty ? '（最近发布）' : title,
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
              ],
            ),
            if (caption.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 5),
                child: Text(
                  caption,
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.45,
                    color: theme.hintColor,
                  ),
                ),
              ),
            if (file.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(8),
                  child: Image.network(
                    '${widget.base}/douyin_post/${Uri.encodeComponent(file)}?w=720',
                    height: 160,
                    fit: BoxFit.cover,
                    cacheWidth: 720,
                    loadingBuilder: (context, child, progress) {
                      if (progress == null) return child;
                      return const SizedBox(
                        height: 160,
                        child: Center(
                          child: SizedBox(
                            width: 22,
                            height: 22,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          ),
                        ),
                      );
                    },
                    errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

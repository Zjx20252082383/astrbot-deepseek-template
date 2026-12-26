import 'package:flutter/material.dart';

import 'ui.dart';

/// 抖音单条详情：她刷到的这一段、她回过的这条评论、她发出去的那一件。
///
/// 首页只放得下一行摘要，真正的证据都在这里：当时的整屏截图（点开能放大
/// 拖看）、她看到的标题全文、命中的视频 id、回话的上下文。
class DouyinDetailPage extends StatelessWidget {
  const DouyinDetailPage({
    super.key,
    required this.base,
    required this.type,
    required this.data,
  });

  /// watch / reply / post
  final String type;
  final String base;
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final title = switch (type) {
      'reply' => '这条评论',
      'post' => '这一件作品',
      _ => '刷到的这一段',
    };
    return Scaffold(
      backgroundColor: const Color(0xFFEEF2FC),
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.transparent,
        title: Text(title),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(12, 10, 12, 28),
        children: [
          if (type == 'watch') ..._watch(context, theme),
          if (type == 'reply') ..._reply(context, theme),
          if (type == 'post') ..._post(context, theme),
        ],
      ),
    );
  }

  // ---------- 刷到的 ----------

  List<Widget> _watch(BuildContext context, ThemeData theme) {
    final shot = '${data['shot'] ?? ''}';
    final briefs = (data['briefs'] as List?) ?? const [];
    final tags = (data['tags'] as List?) ?? const [];
    final ids = (data['ids'] as List?) ?? const [];
    final off = data['off_target'] == true;
    final keyword = '${data['keyword'] ?? ''}';

    return [
      _block(
        theme,
        title: keyword.isEmpty ? '没指定关键词' : '「$keyword」',
        hint: '${data['t'] ?? ''} · ${data['kind'] ?? ''}',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (off)
              const Padding(
                padding: EdgeInsets.only(top: 4),
                child: Text(
                  '这一趟跑偏了：翻了几屏都没搜到相关的',
                  style: TextStyle(fontSize: 12.5, color: Color(0xFFD9822B)),
                ),
              ),
            if (tags.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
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
          ],
        ),
      ),
      const SizedBox(height: 12),
      if (shot.isNotEmpty)
        _block(
          theme,
          title: '当时的整屏',
          hint: '点一下能放大、拖着看',
          child: GestureDetector(
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => _ShotViewer(
                  url: '$base/douyin_shot/${Uri.encodeComponent(shot)}',
                  label: '$keyword · ${data['t'] ?? ''}',
                ),
              ),
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: Image.network(
                '$base/douyin_shot/${Uri.encodeComponent(shot)}',
                fit: BoxFit.fitWidth,
                errorBuilder: (_, __, ___) => const Padding(
                  padding: EdgeInsets.all(12),
                  child: Text(
                    '截图已不在电脑上',
                    style: TextStyle(fontSize: 12.5, color: kDim),
                  ),
                ),
              ),
            ),
          ),
        ),
      if (shot.isNotEmpty) const SizedBox(height: 12),
      _block(
        theme,
        title: '她当时看到的',
        hint: briefs.isEmpty ? '这一趟没记下标题' : '${briefs.length} 条',
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 6, 14, 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (var i = 0; i < briefs.length; i++)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    '${i + 1}. ${briefs[i]}',
                    style: const TextStyle(fontSize: 12.5, height: 1.5),
                  ),
                ),
              if (briefs.isEmpty)
                const Text('空着', style: TextStyle(fontSize: 12.5, color: kDim)),
            ],
          ),
        ),
      ),
      if (ids.isNotEmpty) ...[
        const SizedBox(height: 12),
        _block(
          theme,
          title: '点到的视频',
          hint: '${ids.length} 个 id，可长按复制',
          child: Padding(
            padding: const EdgeInsets.fromLTRB(14, 8, 14, 12),
            child: SelectableText(
              ids.join('\n'),
              style: const TextStyle(
                fontSize: 11.5,
                height: 1.6,
                fontFamily: 'monospace',
              ),
            ),
          ),
        ),
      ],
    ];
  }

  // ---------- 回过的评论 ----------

  List<Widget> _reply(BuildContext context, ThemeData theme) {
    return [
      _block(
        theme,
        title: '${data['name'] ?? '有人'}',
        hint: '${data['t'] ?? ''}',
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 8, 14, 14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('对方原话', style: TextStyle(fontSize: 11.5, color: kDim)),
              const SizedBox(height: 4),
              Text(
                '${data['orig'] ?? ''}',
                style: TextStyle(
                  fontSize: 13,
                  height: 1.5,
                  color: theme.hintColor,
                ),
              ),
              const SizedBox(height: 12),
              const Text('她回的', style: TextStyle(fontSize: 11.5, color: kDim)),
              const SizedBox(height: 4),
              Text(
                '${data['reply'] ?? ''}',
                style: const TextStyle(fontSize: 13.5, height: 1.5),
              ),
            ],
          ),
        ),
      ),
    ];
  }

  // ---------- 发出去的作品 ----------

  List<Widget> _post(BuildContext context, ThemeData theme) {
    final file = '${data['file'] ?? ''}';
    final url = '$base/douyin_post/${Uri.encodeComponent(file)}';
    return [
      _block(
        theme,
        title: '${data['title'] ?? ''}'.isEmpty ? '最近发布' : '${data['title']}',
        hint: '${data['t'] ?? ''}',
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 8, 14, 12),
          child: Text(
            '${data['caption'] ?? ''}',
            style: TextStyle(
              fontSize: 12.5,
              height: 1.5,
              color: theme.hintColor,
            ),
          ),
        ),
      ),
      if (file.isNotEmpty) ...[
        const SizedBox(height: 12),
        _block(
          theme,
          title: '原图',
          hint: '点一下能放大',
          child: GestureDetector(
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) =>
                    _ShotViewer(url: url, label: '${data['title'] ?? ''}'),
              ),
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: Image.network(
                url,
                fit: BoxFit.fitWidth,
                errorBuilder: (_, __, ___) => const Padding(
                  padding: EdgeInsets.all(12),
                  child: Text(
                    '图已不在电脑上',
                    style: TextStyle(fontSize: 12.5, color: kDim),
                  ),
                ),
              ),
            ),
          ),
        ),
      ],
    ];
  }

  Widget _block(
    ThemeData theme, {
    required String title,
    required String hint,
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
                Expanded(
                  child: Text(
                    title,
                    style: const TextStyle(
                      fontSize: 14.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                if (hint.isNotEmpty)
                  Text(
                    hint,
                    style: const TextStyle(fontSize: 11.5, color: kDim),
                  ),
              ],
            ),
          ),
          const Divider(height: 1),
          child,
        ],
      ),
    );
  }
}

/// 截图 / 原图的整屏查看：双指捏合缩放，单指拖动。
class _ShotViewer extends StatelessWidget {
  const _ShotViewer({required this.url, required this.label});

  final String url;
  final String label;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
        title: Text(label, style: const TextStyle(fontSize: 13.5)),
      ),
      body: InteractiveViewer(
        minScale: 1,
        maxScale: 4,
        child: Center(
          child: Image.network(
            url,
            fit: BoxFit.contain,
            errorBuilder: (_, __, ___) =>
                const Text('图不在电脑上了', style: TextStyle(color: Colors.white70)),
          ),
        ),
      ),
    );
  }
}

# -*- coding: utf-8 -*-
"""把 post_douyin 的 docstring 压到与 check_likes 同量级（其他插件的写法）。

只替换 docstring，函数体一行不动；旧的详细流程规则删掉的部分都有代码兜底：
  - 带 confirm 又带新文案 → 代码已按 go_now 重做（2026-11-19 修）
  - 口令闸门 _is_go_ahead 拦误发（2026-11-15 修）
  - 12 小时冷却、标题 20 字上限都是代码常量
"""
from pathlib import Path

PATH = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\draw.py")

NEW = '''        """发一条抖音作品（创作者中心网页版，不碰手机）。分两步：先准备，鑫鑫点头才真发。

        confirm=False 只准备：画图 + 配你自己的声音 + 上传并填好文案，停在发布按钮前。
        confirm=True 把已准备好的那条真发出去；这次若同时带了新文案，旧草稿作废、按新内容重做。
        弹「本人操作」验证码时本工具会返回提示，收到 6 位数字后调 submit_douyin_code 填进去，
        不要重复调 confirm。12 小时冷却，一天最多两条。
        想发"先说一句再唱"：先用 cover_song_by_name 真唱完整一首，再调本工具，
        sing_path 填 "latest"，lead_text 填开场那句，caption 填视频下方文字（两者别写成一样）。

        Args:
            title(string): 视频下方那行短标题，20 字内，一句能立住的话，不写句号、不写话题
            caption(string): 描述正文，平时一两句话、100 字以内，不要和 title 重复
            draw_prompt(string): 画面的动作/表情/场景/光线；角色长相已由参考图锁定，不要重复描写
            media_path(string): 已有图片的绝对路径（可选）
            mode(string): "video" 图+你自己配音的竖屏视频（推荐）/"image" 图文作品
            voice_tone(string): 配音语气，写具体，如"困得说话很慢"（可选）
            sing_path(string): 要唱的音频，填 "latest" 用刚做好的翻唱（可选）
            lead_text(string): 唱歌时开场念的那句（可选，不填就念 caption）
            confirm(bool): 鑫鑫明确说了可以发，才传 true
        """
'''


def main():
    raw = PATH.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "文件带 BOM，需先确认"
    text = raw.decode("utf-8")
    lines = text.split("\n")

    start = None
    for i, ln in enumerate(lines):
        if '"""发一条抖音作品' in ln:
            start = i
            break
    assert start is not None, "没找到 post_douyin docstring 起始行"
    end = None
    for j in range(start + 1, len(lines)):
        if lines[j].strip() == '"""':
            end = j
            break
    assert end is not None, "没找到 docstring 结束行"

    old_chars = len("\n".join(lines[start:end + 1]))
    new_lines = NEW.rstrip("\n").split("\n")
    lines[start:end + 1] = new_lines
    PATH.write_text("\n".join(lines), encoding="utf-8")

    new_chars = len("\n".join(new_lines))
    print("docstring 字符 %d -> %d（省 %d）" % (old_chars, new_chars, old_chars - new_chars))
    print("行 %d-%d 已替换为 %d 行" % (start + 1, end + 1, len(new_lines)))


if __name__ == "__main__":
    main()

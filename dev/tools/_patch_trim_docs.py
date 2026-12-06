"""四个工具描述瘦身：只删解释、保留触发条件与参数语义。

按 AST 定位 docstring 的行号整段替换，不做字符串猜匹配。
"""

import ast
import os
import py_compile
import shutil
import time

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
PB = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior")

NEW = {
    "post_douyin": '''发一条抖音作品，调一次就真发（网页版，不碰手机）。
给齐参数就画图+配音+上传+发布一次走完，中间不停不问。12 小时冷却，一天最多两条。
弹验证码会返回提示，拿到 6 位数字后调 submit_douyin_code 填进去。
要"先说一句再唱"：先用 cover_song_by_name 唱完整首，再把 sing_path 填 "latest"。

Args:
    title(string): 视频下方短标题，20 字内，不写句号、不写话题
    caption(string): 描述正文，一两句、100 字内，不与 title 重复；留空则重发上次草稿
    draw_prompt(string): 画面的动作/表情/场景/光线；长相已由参考图锁定，别重复描写
    media_path(string): 已有图片绝对路径（可选）
    mode(string): "video" 竖屏视频（推荐）/"image" 图文
    voice_tone(string): 配音语气，写具体，如"困得说话很慢"（可选）
    sing_path(string): 要唱的音频，填 "latest"（可选）
    lead_text(string): 唱歌开场念的那句（可选，不填就念 caption）''',

    "douyin_gap": '''拿一个"我还不确定的事"去抖音找材料，不是搜已知关键词。

    douyin_search(词)     → 输入是想到的词，只是换个入口的茧房
    douyin_gap(一个说法)  → 输入是待验证的说法，搜回材料，成立与否由你判断

用在：脑子里有"可能是这样，但我不确定"的时候。定向查找请用 douyin_search。
验完对照材料说清：支持、推翻、仍不确定；不确定的留着，下次换说法再验。

Args:
    hypothesis(string): 待验证的说法，一句完整的话，不是关键词
    query(string): 从假设里抠出的搜索词，2-4 字；不传则用假设开头，效果差些
    rounds(int): 翻几屏，1-4，默认 2''',

    "douyin_ask": '''在别人视频下评论并 @ 一个账号。公开可查，配额写死在代码里，填好就发。

    target="qiuqiu"（@抖音求真）→ 视频内容和常识对不上，想让官方核实
    target="doubao"（@豆包）→ 视频太长/太绕，想让同行理要点

只想吐槽或"有点意思"，用 douyin_comment，不要占这个配额。

Args:
    video_id(string): 视频 id，douyin_feed / douyin_gap 返回的那串数字
    target(string): doubao 或 qiuqiu
    question(string): 要说的话，一两句，60 字内''',

    "revise_course": '''改某门课的时间/地点/周次，只改传了的字段，其余保持。

Args:
    name (str): 课程名或简称，如 模电、马原
    weekday (str): 周几 1-7，可空
    start_section (str): 开始节次，可空
    end_section (str): 结束节次，可空
    location (str): 教室，可空
    parity (str): all/even/odd，可空
    week_range (str): 周次范围如 1-12，可空''',
}

TARGETS = [(os.path.join(PB, "draw.py"), ("post_douyin", "douyin_gap", "douyin_ask")),
           (os.path.join(PB, "main.py"), ("revise_course",))]

STAMP = time.strftime("%Y%m%d_%H%M%S")
report = []
for path, names in TARGETS:
    src = open(path, encoding="utf-8").read()
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)
    edits = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) or n.name not in names:
            continue
        body = n.body
        if not body:
            continue
        first = body[0]
        if not (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            print("跳过（无 docstring）", n.name)
            continue
        old_len = len(first.value.value)
        new_text = NEW[n.name]
        indent = " " * (first.col_offset)
        new_block = indent + '"""' + new_text.replace("\n", "\n" + indent) + '"""\n'
        edits.append((first.lineno - 1, first.end_lineno, new_block, n.name, old_len))
    if not edits:
        continue
    edits.sort(reverse=True)
    for start, end, block, name, old_len in edits:
        lines[start:end] = [block]
        report.append((name, old_len, len(NEW[name])))
    shutil.copy2(path, path + ".bak_tri_" + STAMP)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    py_compile.compile(tmp, doraise=True)
    os.replace(tmp, path)
    print("已落盘", os.path.basename(path))

for name, old, new in report:
    print("%-16s %4d → %4d 字符（%+d，约 %+d token）"
          % (name, old, new, new - old, int((new - old) * 0.55)))

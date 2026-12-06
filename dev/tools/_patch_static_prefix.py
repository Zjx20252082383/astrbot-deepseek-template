# -*- coding: utf-8 -*-
"""把每轮必变的动态规则从 system_prompt 挪到「本轮 user 消息尾部」。

病因（2026-11-21 实测）：
  [cache-probe] sysh 逐轮变化（3015/2989 字符不变，md5 变），
  [cache-diag] sysh 与上一轮相同的轮命中 6144~6400（77~82%），
  sysh 变了的轮命中只有 1024（12.6~13.4%）。
  -> system_prompt 每变一次，DeepSeek 按 1024-token 块对齐的前缀从第二块起全废。

根因：toolbox.inject_now 往 system 末尾拼「当前时间：… 08:41 周六」，
      时间分钟级变化，长度恒定；system 末尾一动，tools 与 messages 一起失效。
次因：terse 规则、隐私门、抖音能力说明也是条件注入 system，同样会打断前缀。

改法：所有动态块改拼 req.prompt（本轮用户消息尾部），全部排在
      以「（现在是 …）」开头的那一行之后——main.py 的 _TIME_INJECT_RE
      会把这一行及其后的所有内容整段剥掉，历史里只留原话，不累积。
      system_prompt 只保留绝对常量。

幂等：重复执行不会重复插入。
"""
import io, re, sys
from pathlib import Path

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
MAIN = PLUG / "main.py"
TOOLBOX = PLUG / "modules" / "toolbox.py"

MARK_TIME = "# [static-prefix] 时间注入：从 system 挪到本轮 user 消息尾部"

def read(p):
    return io.open(p, encoding="utf-8").read()

def write(p, s):
    io.open(p, "w", encoding="utf-8", newline="\n").write(s)

changed = []

# ---------- 1. main.py：在 terse 之前插入时间注入 ----------
s = read(MAIN)
if MARK_TIME in s:
    print("main.py 时间注入已存在，跳过")
else:
    anchor = '            if bool(getattr(event, "_shihai_terse", False)):'
    if anchor not in s:
        sys.exit("main.py 锚点( tersе )未找到")
    inject = (
        '            # [static-prefix] 时间注入：从 system 挪到本轮 user 消息尾部\n'
        '            # 2026-11-21 实测：时间每变一分钟，system 末尾就变，DeepSeek 按\n'
        '            # 1024-token 块匹配前缀，第二块起全废 —— 命中从 78% 掉到 13%。\n'
        '            # 拼在 prompt 里，下面 _TIME_INJECT_RE 会在下一轮把它连同后面的\n'
        '            # 动态块整段剥掉，历史里只留原话。\n'
        '            try:\n'
        '                if "（现在是 " not in str(getattr(req, "prompt", "") or ""):\n'
        '                    _wd_i = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[\n'
        '                        datetime.now().weekday()]\n'
        '                    req.prompt = str(getattr(req, "prompt", "") or "") + (\n'
        '                        "\\n（现在是 " + time.strftime("%Y-%m-%d %H:%M ") + _wd_i + "）")\n'
        '            except Exception:  # noqa: BLE001 - 时间注入失败不能打断对话\n'
        '                pass\n'
    )
    s = s.replace(anchor, inject + anchor, 1)
    changed.append("main.py: 插入时间注入")

# ---------- 2. main.py：terse 规则改拼 prompt ----------
old_terse = '''            if bool(getattr(event, "_shihai_terse", False)):
                # 规则类注入一律进 system_prompt：拼在 prompt 后面的话，这条消息
                # 会被框架当成用户原话存进历史，于是每轮都多背一份同样的死文本
                # （实测 history 里 25 条 user 全带着一遍规则）。
                # 2026-11-20 精简措辞（原 3 行 → 2 行，判据不变）。
                req.system_prompt = (str(req.system_prompt or "")
                                     + "\\n\\n【这一轮只回一句】20 字以内，"
                                       "别反问、别展开、别分点。")'''
new_terse = '''            if bool(getattr(event, "_shihai_terse", False)):
                # [static-prefix] 2026-11-21 改：条件规则不再进 system。
                # 进 system 时，只要这轮触发一次，system 长度就变一次，
                # 后面所有块跟着废（实测 sysh 变 → 命中 13%）。
                # 改拼 prompt：模型照样看得到，历史下一轮会被剥掉。
                req.prompt = (str(getattr(req, "prompt", "") or "")
                              + "\\n【这一轮只回一句】20 字以内，"
                                "别反问、别展开、别分点。")'''
if old_terse in s:
    s = s.replace(old_terse, new_terse, 1)
    changed.append("main.py: terse 改 prompt")
elif "【这一轮只回一句】" in s and "[static-prefix] 2026-11-21 改：条件规则不再进 system" in s:
    print("main.py terse 已改过，跳过")
else:
    print("! main.py terse 原文不匹配，未改")

# ---------- 3. main.py：隐私门改拼 prompt ----------
old_pg = '''                _pg = privacy_mod.render(_pg_tier)
                if _pg:
                    req.system_prompt = str(req.system_prompt or "") + "\\n\\n" + _pg'''
new_pg = '''                _pg = privacy_mod.render(_pg_tier)
                if _pg:
                    # [static-prefix] 隐私门口径随消息变，进 system 会逐轮打断前缀。
                    req.prompt = str(getattr(req, "prompt", "") or "") + "\\n" + _pg'''
if old_pg in s:
    s = s.replace(old_pg, new_pg, 1)
    changed.append("main.py: 隐私门改 prompt")
elif "隐私门口径随消息变" in s:
    print("main.py 隐私门已改过，跳过")
else:
    print("! main.py 隐私门原文不匹配，未改")

# ---------- 4. main.py：_TIME_INJECT_RE 顺带剥掉注入的规则 ----------
# 原有正则已覆盖「（现在是 …」到结尾，动态块都排在它后面即可。确认格式存在。
if '\\n[（(]现在是[^\\n]*[）)][\\s\\S]*$' not in s and '_TIME_INJECT_RE' not in s:
    print("! 未找到 _TIME_INJECT_RE")

write(MAIN, s)

# ---------- 5. toolbox.py：inject_now 不再碰 system ----------
t = read(TOOLBOX)
old_now = '''            req._now_injected = True
            wd = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
                datetime.now().weekday()]
            req.system_prompt = (req.system_prompt or "") \\
                + "\\n\\n当前时间：" + time.strftime("%Y-%m-%d %H:%M ") + wd'''
new_now = '''            req._now_injected = True
            wd = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[
                datetime.now().weekday()]
            # [static-prefix] 2026-11-21 改：不再拼 system。
            # 拼在 system 末尾，每过一分钟 system 就变，按 1024-token 块匹配的
            # 前缀从第二块起全废（实测 sysh 变 → 命中 13%，sysh 同 → 78%）。
            # 改拼本轮 user 消息尾部，格式与 main.py 的 _TIME_INJECT_RE 对齐，
            # 下一轮清洗时整段剥掉，历史不累积。
            if "（现在是 " not in str(getattr(req, "prompt", "") or ""):
                req.prompt = str(getattr(req, "prompt", "") or "") + (
                    "\\n（现在是 " + time.strftime("%Y-%m-%d %H:%M ") + wd + "）")'''
if old_now in t:
    t = t.replace(old_now, new_now, 1)
    changed.append("toolbox.py: inject_now 改 prompt")
elif "[static-prefix] 2026-11-21 改：不再拼 system" in t:
    print("toolbox.py inject_now 已改过，跳过")
else:
    print("! toolbox.py inject_now 原文不匹配，未改")

# ---------- 6. toolbox.py：抖音能力说明改拼 prompt ----------
old_dy = '''            req._douyin_caps_injected = True
            req.system_prompt = (req.system_prompt or "") + ('''
new_dy = '''            req._douyin_caps_injected = True
            # [static-prefix] 条件说明不再进 system（触发轮会打断整个前缀）。
            req.prompt = (getattr(req, "prompt", "") or "") + ('''
if old_dy in t:
    t = t.replace(old_dy, new_dy, 1)
    changed.append("toolbox.py: 抖音能力说明改 prompt")
elif "条件说明不再进 system" in t:
    print("toolbox.py 抖音说明已改过，跳过")
else:
    print("! toolbox.py 抖音说明原文不匹配，未改")

write(TOOLBOX, t)

print("已改：", changed if changed else "无（全部已是最新）")

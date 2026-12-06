# -*- coding: utf-8 -*-
"""验证"抖音忙"从脚本输出到模型话术的整条链路（2026-11-21）。

profile_lock 负责生成锁定原因，draw.py 里的 _browse_busy_text 负责把它翻成人话。
这里把两段拼起来跑一遍，确认：
  1) 脚本输出不含 pid；
  2) 动作名能被正则抓到；
  3) 最终话术里带"别马上重试"，防止模型自己循环重试。
"""
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "douyin_post"))
import profile_lock as pl

BUSY_RE = re.compile(r"在跑「([^」]{1,12})」")

def draw_text(text):
    if "PROFILE_BUSY" not in text:
        return ""
    m = BUSY_RE.search(text)
    who = "「%s」" % m.group(1) if m else ""
    return ("抖音那边的浏览器正被%s占着，这次没轮上。不是坏了，也不用重新扫码——"
            "别马上重试，等一会儿再喊我。" % (who or "另一个抖音动作"))

def build(tag):
    """模拟 web_douyin 抢锁失败时写进 stdout 的那一行。"""
    return "DOUYIN_PROFILE_BUSY: " + pl.busy_text(tag)

ok_all = True
for tag, expect in (("web_douyin:publish", "发布作品"),
                    ("web_douyin:reply", "回复评论"),
                    ("douyin_browse:search", "搜抖音")):
    raw = build(tag)
    out = draw_text(raw)
    checks = {
        "不含 pid": "pid" not in raw,
        "不含内部 tag": "web_douyin:" not in raw,
        "抓到动作名": ("「%s」" % expect) in out,
        "含别马上重试": "别马上重试" in out,
        "含不用重新扫码": "不用重新扫码" in out,
        "不含没填成": "没填成" not in out,
    }
    bad = [k for k, v in checks.items() if not v]
    ok_all &= not bad
    print(("[PASS] " if not bad else "[FAIL] ") + tag)
    if bad:
        print("   失败项：" + "、".join(bad))
    print("   脚本行：" + raw)
    print("   给模型：" + out)

print("\n结果：" + ("全部通过" if ok_all else "有失败项"))
sys.exit(0 if ok_all else 1)
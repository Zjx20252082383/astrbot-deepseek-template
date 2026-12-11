"""读赞：QQ 空间（走 SnowLuma 的 OneBot 扩展 API）+ 抖音（走 adb 读手机通知栏）。

设计原则（跟鑫鑫约定的一致）：
- 只读"赞"，不读私信、不读评论正文、不回任何东西。
- 抖音侧只能读系统通知栏，且必须严格按关键词过滤，
  因为抖音的私信推送也会出现在通知栏里。

用法：
    python likes_watch.py --qzone          # 只读 QQ 空间
    python likes_watch.py --douyin         # 只读抖音通知
    python likes_watch.py --all            # 都读
    python likes_watch.py --all --json     # 机器可读
"""

import glob
import io
import os
import argparse
import json
import re
import subprocess
import sys

ONEBOT_BASE = os.environ.get("SHIHAI_ONEBOT_BASE", "http://127.0.0.1:3000/")


def _load_onebot_token() -> str:
    """OneBot 的 HTTP token 不进版本库：优先环境变量，其次本机协议端配置。"""
    tok = (os.environ.get("SHIHAI_ONEBOT_TOKEN") or "").strip()
    if tok:
        return tok
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    cfg_dir = os.path.join(root, "src", "clients", "snowluma", "config")
    for p in sorted(glob.glob(os.path.join(cfg_dir, "onebot_*.json"))):
        try:
            with io.open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:  # noqa: BLE001
            continue
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for k, v in cur.items():
                    if str(k).lower() == "token" and isinstance(v, str) and v:
                        return v
                    stack.append(v)
            elif isinstance(cur, list):
                stack.extend(cur)
    return ""


ONEBOT_TOKEN = _load_onebot_token()
if not ONEBOT_TOKEN:
    print("缺少 OneBot token：设置 SHIHAI_ONEBOT_TOKEN 环境变量，或确认本机协议端配置存在", file=sys.stderr)

ADB = r"E:\platform-tools\adb.exe"
SERIAL = "<手机IP>:44535"

# 抖音通知里只收这些信号；出现私信/评论/关注等词的整条丢弃
DOUYIN_KEEP = ("赞", "点赞", "喜欢")
DOUYIN_DROP = ("私信", "消息", "评论", "回复", "关注了你", "直播", "转发", "求关注")


# ---------------------------------------------------------------- QQ 空间

def qzone_feeds(count=10):
    """调 SnowLuma 的 get_qzone_feeds，返回原始 feed 列表。"""
    import requests

    r = requests.post(
        ONEBOT_BASE + "get_qzone_feeds",
        headers={"Authorization": "Bearer " + ONEBOT_TOKEN},
        json={"count": count},
        timeout=25,
    )
    payload = r.json()
    if payload.get("status") != "ok":
        raise RuntimeError(f"get_qzone_feeds 失败: {payload}")
    return (payload.get("data") or {}).get("feeds") or []


def _strip_html(html):
    text = re.sub(r"<[^>]+>", " ", html or "")
    text = text.replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", text).strip()


def parse_qzone_feed(feed):
    """从一条 feed 的 html 里抽出：内容、赞数、点赞人昵称。"""
    html = feed.get("html") or ""

    like_cnt = 0
    m = re.search(r'data-likecnt="(\d+)"', html)
    if m:
        like_cnt = int(m.group(1))
    else:
        m = re.search(r'f-like-cnt">(\d+)<', html)
        if m:
            like_cnt = int(m.group(1))

    # 点赞人：只在 f-like-list 区段里找 namecard，避免把评论区的人也抓进来
    likers = []
    start = html.find("f-like-list")
    if start >= 0:
        end = html.find("mod-comments", start)
        scope = html[start:(end if end > start else start + 2000)]
        for name in re.findall(r'q_namecard[^>]*>(.*?)</a>', scope, re.S):
            clean = _strip_html(name)
            if clean and clean not in likers:
                likers.append(clean)

    # 内容：纯文本里说说正文后面会跟"浏览N次 / +N / 共N人觉得很赞 / 评论"，
    # 在"浏览"处分一刀最干净
    plain = _strip_html(html)
    plain = re.split(r"浏览\s*\d+\s*次", plain)[0]
    plain = re.sub(r"共\s*\d+\s*人觉得很赞", "", plain)
    plain = re.sub(r"\s*[+]?\d*\s*$", "", plain)
    plain = re.sub(r"\b评论\b.*$", "", plain).strip()

    return {
        "tid": feed.get("key") or "",
        "uin": feed.get("uin"),
        "nickname": feed.get("nickname"),
        "time": feed.get("time"),
        "content": plain[:200],
        "like_cnt": like_cnt,
        "likers": likers,
        "has_like": like_cnt > 0,
    }


def scan_qzone(count=10):
    feeds = qzone_feeds(count)
    items = [parse_qzone_feed(f) for f in feeds]
    liked = [it for it in items if it["has_like"]]
    return {
        "source": "qzone",
        "total_feeds": len(items),
        "liked_feeds": len(liked),
        "total_likes": sum(it["like_cnt"] for it in items),
        "items": items,
    }


# ---------------------------------------------------------------- 抖音

def adb_shell(cmd, timeout=25):
    out = subprocess.run(
        [ADB, "-s", SERIAL, "shell", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        timeout=timeout,
    )
    return out.stdout or ""


def _notification_blocks():
    """把 dumpsys notification 的输出按 NotificationRecord 切块。"""
    raw = adb_shell("dumpsys notification --noredact")
    blocks = re.split(r"(?=NotificationRecord\{)", raw)
    return [b for b in blocks if "com.ss.android.ugc.aweme" in b]


def _field(block, key):
    m = re.search(rf"{key}=String \((.*?)\)\s*$", block, re.M)
    if m:
        return m.group(1).strip()
    m = re.search(rf"{key}=String \((.*?)\)", block, re.S)
    return m.group(1).strip() if m else ""


def scan_douyin():
    """只读通知栏里的"赞"，出现私信/评论类词直接丢弃。"""
    blocks = _notification_blocks()
    hits = []
    for b in blocks:
        title = _field(b, "android.title")
        text = _field(b, "android.text")
        blob = f"{title} {text}"
        if not blob.strip():
            continue
        if any(w in blob for w in DOUYIN_DROP):
            continue
        if not any(w in blob for w in DOUYIN_KEEP):
            continue
        hits.append({"title": title, "text": text})
    return {
        "source": "douyin",
        "blocks": len(blocks),
        "likes": hits,
        "count": len(hits),
    }


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qzone", action="store_true")
    ap.add_argument("--douyin", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if not (args.qzone or args.douyin or args.all):
        args.all = True

    result = {}
    if args.qzone or args.all:
        try:
            result["qzone"] = scan_qzone(args.count)
        except Exception as e:
            result["qzone"] = {"error": str(e)}
    if args.douyin or args.all:
        try:
            result["douyin"] = scan_douyin()
        except Exception as e:
            result["douyin"] = {"error": str(e)}

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    qz = result.get("qzone") or {}
    if qz.get("error"):
        print(f"[空间] 读失败: {qz['error']}")
    elif qz:
        print(f"[空间] {qz['total_feeds']} 条说说，其中 {qz['liked_feeds']} 条被赞过，合计 {qz['total_likes']} 个赞")
        for it in qz["items"]:
            if it["has_like"]:
                who = "、".join(it["likers"]) or "（没抓到昵称）"
                print(f"   · {it['content'][:36]}…  ← {it['like_cnt']} 赞  [{who}]")

    dy = result.get("douyin") or {}
    if dy.get("error"):
        print(f"[抖音] 读失败: {dy['error']}")
    elif dy:
        print(f"[抖音] 通知栏里 {dy['blocks']} 条抖音通知，命中点赞 {dy['count']} 条")
        for h in dy["likes"]:
            print(f"   · {h['title']} / {h['text']}")


if __name__ == "__main__":
    sys.exit(main())

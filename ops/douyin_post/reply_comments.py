"""每天中午随机回复抖音评论（本地 adb 自动化，由定时任务 12:00 触发）。

真机实测确认的路径（2026-11-14，荣耀 200 Pro）：
  抖音 → 底部「消息」→ 「互动消息」→ 解析评论条目 → 点「回复评论」
  → 点输入框(id ezx) → ADBKeyboard 广播输入 → 点「发送」(id e39)

坑（已踩过，别再犯）：
  1. 作品详情页/评论区 uiautomator dump 必失败（图文动效不 idle），
     所以评论一律从「互动消息」页读——那是静态列表，dump 稳定成功。
  2. ADBKeyboard 输入完**绝不能切回原输入法**：切回会重建键盘，
     把刚输进抖音 EditText 的内容冲掉（实测 "谢谢呀" 就是这么丢的）。
  3. 输入框占位符是「回复 @某人」，一旦有真实输入就消失；
     判断是否输成功要看 EditText 的 text 是否变了。

约定（鑫鑫定的口径）：
  - 只在 12:00-12:05 动手，12:05 一到立即停，没回完也不回；
  - 随机挑，每天最多回 2 条，只回没回过的（replied_state.json）；
  - 回复内容走本地短句库，0 token；纯表情包评论跳过。

CLI:
  python reply_comments.py --dry   # 只列出会回哪些，不发（默认安全）
  python reply_comments.py --send  # 真发（需要显式指定）
  python reply_comments.py --send --now  # 忽略时间窗口（仅测试）
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import re
import time
from datetime import datetime, time as dtime
from pathlib import Path

from adb_ui import Adb, AdbError

ADB = r"E:\platform-tools\adb.exe"
ADB_IME = "com.android.adbkeyboard/.AdbIME"

WINDOW_START = dtime(12, 0, 0)
WINDOW_END = dtime(12, 5, 0)
MAX_REPLIES = 2

# 底部导航「消息」tab 的坐标兜底（1224x2700 实测）
TAP_MSG_TAB = (842, 2621)
TAP_INTERACT = (350, 570)          # 「互动消息」入口
INPUT_CENTER = (608, 1232)         # 输入框 id ezx 中心
SEND_CENTER = (1100, 1551)         # 发送按钮 id e39 中心

REPLY_LINES = [
    "谢谢你呀",
    "嘿嘿，被你看到了",
    "谢谢你，我会认真说的",
    "被鼓励到了",
    "你也是，加油呀",
    "谢谢你愿意停下来看",
    "收到，记在心里了",
]

STATE_FILE = Path(__file__).parent / "replied_state.json"
PLAN_FILE = Path(__file__).parent / "comment_plan.json"
LOG_FILE = Path(__file__).parent / "replies.log"

# 无线调试端口已用 adb tcpip 5555 固定（手机重启前有效）
SERIAL = "<手机IP>:5555"


def log(msg: str) -> None:
    """同时打到控制台和日志文件，保证定时任务失败时也有痕迹。"""
    line = f"[{now_hms()}] {msg}"
    print(line)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d} {line}\n")
    except OSError:
        pass

_TIME_RE = re.compile(r"(\d+分钟前|\d+小时前|\d+天前|昨天\S*|刚刚|前天\S*)")
_COMMENT_RE = re.compile(r"评论了你(?:[:：]\s*)?(.*)")


def now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def in_window() -> bool:
    n = datetime.now().time()
    return WINDOW_START <= n < WINDOW_END


def still_in_window(ignore: bool) -> bool:
    return ignore or datetime.now().time() < WINDOW_END


def device_online(adb: Adb, serial: str) -> bool:
    """确认目标设备处在 device 状态（offline 不算）。"""
    try:
        raw = adb.run("devices")
    except AdbError:
        return False
    for ln in raw.splitlines():
        s = ln.strip()
        if s.startswith(serial) and s.split()[-1] == "device":
            return True
    return False


def load_state() -> set:
    try:
        return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def save_state(done: set) -> None:
    STATE_FILE.write_text(json.dumps(sorted(done), ensure_ascii=False),
                          encoding="utf-8")


def adb_input(adb: Adb, text: str) -> None:
    """往当前焦点输入框输入文本。注意不切回输入法（见模块头坑 2）。"""
    adb.shell("ime", "set", ADB_IME)
    time.sleep(1.0)
    payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
    adb.shell("am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", payload)
    time.sleep(1.2)


def read_edit_text(adb: Adb):
    """读当前输入框内容。

    返回：None = 读不到（dump 失败，回复界面输入后常常不 idle）；
          ''   = 读到了但框里没内容；
          其他 = 框里的文字。
    """
    try:
        xml = adb.dump(retries=6)
    except AdbError:
        return None
    for tag in re.findall(r"<node\b[^>]*>", xml):
        rid = re.search(r'resource-id="(.*?)"', tag)
        if rid and rid.group(1).endswith("ezx"):
            m = re.search(r'text="(.*?)"', tag)
            return m.group(1) if m else ""
    return ""


def open_interact(adb: Adb) -> bool:
    """抖音 → 消息 → 互动消息。

    抖音冷启动实测要十几秒（会卡在 splash.SplashActivity），
    固定 sleep 5 会点空，所以改成轮询等界面就绪。
    校园网会中途把 adb 掐断（device offline），这里整体兜住，失败返回 False。
    """
    try:
        adb.shell("am", "start", "-n",
                  "com.ss.android.ugc.aweme/.main.MainActivity")

        # 等真正进入主界面（前台包名变成 aweme 且不是 splash 之外另有判断太脆，
        # 这里等到「互动消息」出现即可，最多 30 秒）
        for _ in range(15):
            time.sleep(2)
            if "com.ss.android.ugc.aweme" not in adb.current_package():
                continue
            try:
                n = adb.find(text="互动消息")
            except AdbError:
                n = None
            if n is not None:
                adb.tap_node(n)
                time.sleep(3)
                return True

        # 还没到互动消息：先点底部「消息」tab 再找
        adb.tap(*TAP_MSG_TAB)
        time.sleep(3)
        n = adb.wait_text("互动消息", timeout=15)
        if n is not None:
            adb.tap_node(n)
            time.sleep(3)
            return True
        adb.tap(*TAP_INTERACT)
        time.sleep(3)
        return adb.find(text="互动消息") is not None
    except AdbError as exc:
        print(f"  [{now_hms()}] open_interact 失败（adb 掉线？）：{exc}")
        return False


def collect_comments(adb: Adb, scroll: int = 0) -> list:
    """从互动消息页解析评论条目。

    scroll>0 时向下翻页采集，把屏幕外被点赞消息挤下去的评论也捞出来。
    注意：只有最后一屏（当前屏）的 reply_btn 坐标是可直接点的；
    之前各屏采集到的条目只用来取 who/body，点击前必须重新定位。
    """
    seen = {}
    for page in range(scroll + 1):
        try:
            xml = adb.dump(retries=6)
        except AdbError:
            if seen:
                break
            raise
        nodes = adb.nodes(xml)

        # 每个条目的容器 desc 形如：
        #   无一,评论了你: 没关系的，慢慢来 42分钟前，,按钮
        #   咕咕咕,粉丝，评论了你 1小时前，,按钮
        items = []
        for n in nodes:
            d = n.desc or ""
            if "评论了你" not in d:
                continue
            m = _COMMENT_RE.search(d)
            if not m:
                continue
            raw = m.group(1).strip().rstrip("，,")
            tm = _TIME_RE.search(raw)
            body = raw[:tm.start()].strip() if tm else raw.strip()
            who = d.split(",")[0].strip()
            items.append({
                "who": who, "body": body,
                "key": f"{who}|{body}",
                "item_bounds": n.bounds,
            })

        # 给每个条目配「回复评论」按钮（取同一 y 区间内最近的）
        for it in items:
            top, bot = it["item_bounds"][1], it["item_bounds"][3]
            best = None
            for n in nodes:
                if (n.text or "").strip() == "回复评论":
                    cy = (n.bounds[1] + n.bounds[3]) // 2
                    if top <= cy <= bot + 40:
                        best = n
                        break
            it["reply_btn"] = best

        for it in items:
            seen.setdefault(it["key"], it)

        if page >= scroll:
            break
        adb.shell("input", "swipe", "612", "2100", "612", "900", "300")
        time.sleep(1.2)
    return list(seen.values())


def scroll_to_top(adb: Adb, times: int = 4) -> None:
    """把互动消息列表滑回顶部（发送前坐标才有效）。"""
    for _ in range(times):
        adb.shell("input", "swipe", "612", "900", "612", "2100", "300")
        time.sleep(0.8)


def locate_item(adb: Adb, who: str, body: str, max_scroll: int = 4):
    """在当前屏找目标条目，找不到就往下翻，最多翻 max_scroll 屏。"""
    for attempt in range(max_scroll + 1):
        for c in collect_comments(adb, scroll=0):
            if c["who"] == who and c["body"] == body and c.get("reply_btn") is not None:
                return c
        if attempt < max_scroll:
            adb.shell("input", "swipe", "612", "2100", "612", "900", "300")
            time.sleep(1.0)
    return None


def do_reply(adb: Adb, who: str, body: str, line: str) -> bool:
    """点回复 → 输入 → 发送。任一步失败返回 False。

    每次调用都重新确认前台 + 重新 dump 定位，因为用户可能中途
    把抖音切到后台（实测：脚本运行中被切走，输入就落到空处）。
    """
    if "com.ss.android.ugc.aweme" not in adb.current_package():
        print(f"  [{now_hms()}] 抖音不在前台，重新拉起")
        if not open_interact(adb):
            print(f"  [{now_hms()}] 拉不回抖音，放弃")
            return False

    # 重新定位目标条目（列表可能已滚动、界面可能已刷新）
    scroll_to_top(adb, 4)
    it = locate_item(adb, who, body)
    if it is None or it.get("reply_btn") is None:
        print(f"  [{now_hms()}] 重新定位失败（{who}），放弃这条")
        return False

    adb.tap_node(it["reply_btn"])
    time.sleep(4)

    # 必须等到输入框真的在：等不到就不盲输
    box = adb.wait_text("回复 @", timeout=10)
    if box is None:
        print(f"  [{now_hms()}] 回复框没出现，放弃")
        adb.key("4")
        return False
    adb.tap(*INPUT_CENTER)
    time.sleep(1.5)

    adb_input(adb, line)
    time.sleep(1.5)

    # 校验：回复界面输入后 dump 经常失败（光标闪烁不 idle）。
    # 读到 None 说明读不到，不阻断；读到具体内容但和目标不一致才放弃。
    got = read_edit_text(adb)
    if got is not None and got.strip() and got.strip() != line.strip():
        print(f"  [{now_hms()}] 输入内容不符（实际={got!r}），放弃这条")
        adb.shell("am", "broadcast", "-a", "ADB_CLEAR_TEXT")
        adb.key("4")
        return False
    if got is None:
        print(f"  [{now_hms()}] 读不到输入框内容（dump 失败），按输入成功继续发")

    adb.tap(*SEND_CENTER)
    time.sleep(3)
    log(f"已发送 -> {who}: {line}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="真发（默认只预览）")
    ap.add_argument("--now", action="store_true", help="忽略时间窗口")
    ap.add_argument("--plan", action="store_true",
                    help="只抽取评论清单交给小满看，不发送")
    ap.add_argument("--plan-file", default=None,
                    help="小满写好的回复计划 JSON，发送时按它回")
    args = ap.parse_args()

    if not args.now and not in_window():
        log("不在 12:00-12:05 窗口内，今天不回。")
        return 0

    adb = Adb(adb_path=ADB, serial=SERIAL, timeout=60)
    # 校园网丢包严重（实测 66% 丢包、2.3 秒延迟），一次连不上不代表废了。
    # 这里连 5 次、每次间隔 10 秒，能连上一次就算成功。
    online = False
    for attempt in range(1, 6):
        try:
            adb.run("connect", SERIAL)
        except AdbError:
            pass
        if device_online(adb, SERIAL):
            online = True
            log(f"第 {attempt} 次尝试连上手机")
            break
        log(f"第 {attempt} 次没连上，10 秒后重试")
        time.sleep(10)
    if not online:
        log("手机连不上（<手机IP>:5555 试了 5 次），本次跳过；"
            "手机端无线调试可能已关闭，需要在手机上重开后再跑")
        return 1

    done = load_state()

    if not open_interact(adb):
        log("没打开抖音「互动消息」页，跳过本次（不把别的界面当评论页读）")
        return 1
    # 保险：确认抖音真的在前台。否则 dump 到的是别的 app（豆包等），
    # 会静默解析出 0 条，看起来像"今天没人评论"。
    if "com.ss.android.ugc.aweme" not in adb.current_package():
        log("抖音不在前台（被别的 app 挤走了），跳过本次，避免误读界面")
        return 1

    comments = collect_comments(adb, scroll=3)   # 往下翻 3 屏，别漏屏幕外的评论
    scroll_to_top(adb, 4)                        # 采完滑回顶部，后面点按钮才准
    log(f"读到 {len(comments)} 条评论：")
    for c in comments:
        print(f"   - {c['who']}: {c['body'] or '(表情包)'}")

    # 过滤：跳过纯表情包、跳过已回复
    cand = [c for c in comments if c["body"].strip() and c["key"] not in done]

    # --plan：只把评论清单交出去给小满看，不发送任何东西
    if args.plan:
        plan = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "comments": [
                {"who": c["who"], "body": c["body"], "key": c["key"]}
                for c in cand
            ],
        }
        PLAN_FILE.write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        log(f"输出待回评论 {len(cand)} 条 -> {PLAN_FILE.name}，等小满决定怎么回")
        return 0

    # 关键顺序：必须在打开回复界面之前就把输入法切成 ADBKeyboard。
    # 百度键盘弹出后再切，键盘会重建、界面重排，点击坐标全部作废
    # （实测会跳到作品点赞页）。ADBKeyboard 不占屏幕高度，界面不会动。
    try:
        adb.shell("ime", "set", ADB_IME)
        time.sleep(1.5)
    except AdbError as exc:
        print(f"切换输入法失败: {exc}")

    # 读取小满写好的回复计划；没有就退回本地短句库（0 token 兜底）
    planned = {}
    if args.plan_file:
        try:
            data = json.loads(Path(args.plan_file).read_text(encoding="utf-8"))
            items = data.get("comments", []) if isinstance(data, dict) else data
            for it in items:
                r = (it.get("reply") or "").strip()
                if r:
                    planned[(str(it.get("who", "")), str(it.get("body", "")))] = r
            log(f"读到小满的回复计划 {len(planned)} 条")
        except Exception as exc:
            log(f"回复计划读取失败（{exc}），回退短句库")

    if planned:
        picked = []
        for c in cand:
            r = planned.get((c["who"], c["body"]))
            if r:
                picked.append({**c, "reply": r})
                if len(picked) >= MAX_REPLIES:
                    break
    else:
        random.shuffle(cand)
        picked = cand[:MAX_REPLIES]

    log(f"可回 {len(cand)} 条，本次挑 {len(picked)} 条")
    for c in picked:
        print(f"   * {c['who']}: {c['reply'] if c.get('reply') else '(随机短句)'}")
    if not args.send:
        print("（预览模式，没有真发；要真发加 --send）")
        return 0

    for c in picked:
        if not still_in_window(args.now):
            log("到 12:05 了，停止，剩下的不回。")
            break
        line = c.get("reply") or random.choice(REPLY_LINES)
        if do_reply(adb, c["who"], c["body"], line):
            done.add(c["key"])
            save_state(done)
        time.sleep(2)

    # 收尾：恢复输入法
    try:
        adb.shell("ime", "set",
                  "com.baidu.input_hihonor/com.baidu.input_honor.ImeService")
    except AdbError:
        pass
    return 0


if __name__ == "__main__":
    # 校园网会中途把 adb 掐断（device offline）。兜住异常，给出可读的失败原因，
    # 不要让 Python 栈把它盖成看不懂的报错。
    try:
        raise SystemExit(main())
    except AdbError as exc:
        print(f"[{now_hms()}] adb 掉线，本次中止：{exc}")
        raise SystemExit(1)

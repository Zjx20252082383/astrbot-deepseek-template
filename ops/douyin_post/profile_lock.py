# -*- coding: utf-8 -*-
"""抖音浏览器 profile 独占锁（2026-11-21 凌晨新增，踩坑 #20261121-03）。

为什么要有这个文件
------------------
`douyin_browse.py`（搜索 / 浏览 / 巡逻 / 刷推荐）一直有锁：抢
`data/plugin_data/shihai/.douyin_watch.lock`，抢不到等 25 秒后报 PROFILE_BUSY。
但 `web_douyin.py`（发布作品 / 读评论 / 点赞 / 回复 / 改签名）的 `_launch()`
是**直接** `launch_persistent_context`——没锁、没重试、不清 Singleton。

两边吃的是同一个 `data/douyin_web_profile`，于是：
- 发布在跑 → 巡逻另起一个 Chrome → 后者被系统踢掉（"已在另一个浏览器会话中打开"），
  表现成"打开一个页面，其他的就打不开"；
- 巡逻抢先时发布也不排队，照样撞。

所以把锁抽成这一个模块，两个脚本共用同一个锁文件。顺带补两件原来没有的事：

1. **pid 探活**。锁里写 pid + tag，抢锁前先看那个 pid 还活着没。进程崩了立刻清锁，
   不用像原来那样按 `STALE_LOCK_SECONDS=600` 干等十分钟。
2. **排队语义**。默认等待 150 秒（原来 25 秒远远不够一次发布），抢不到才报忙。

不引入常驻队列进程：每次操作本来就是独立子进程，多一个管理器只多一个会崩的环节。
"出队"= 释放锁文件，"注销"= pid 探活确认上一个真的死了。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
LOCK_FILE = PROJ / "data" / "plugin_data" / "shihai" / ".douyin_watch.lock"

STALE_LOCK_SECONDS = 600   # 完全没有 pid 信息时，按时间判僵尸（兜底，正常走 pid 探活）
DEFAULT_WAIT = 90.0        # 默认排队上限。各链路还要按自己的外层超时再收窄，见调用处注释
POLL_SECONDS = 0.6

# 本进程是否已经持有这把锁。同一进程内二次调用直接放行——
# 文件锁的重入永远是 FileExistsError，如果当成"别人在用"就会自己把自己卡死。
_HELD_BY_THIS_PROCESS = False


def _lock_age() -> float:
    try:
        return time.time() - LOCK_FILE.stat().st_mtime
    except Exception:  # noqa: BLE001 - 读不到就当刚写的，宁可多等一秒
        return 0.0


def _read_lock() -> dict | None:
    """读锁内容。文件不存在返回 None；内容坏了返回 {}（当作"有锁但没说谁"）。"""
    try:
        raw = LOCK_FILE.read_text(encoding="utf-8", errors="ignore").strip()
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001
        return {}
    if not raw:
        return {}
    try:
        info = json.loads(raw)
        return info if isinstance(info, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _pid_alive(pid: int) -> bool:
    """进程还活着没。Windows 用 OpenProcess + GetExitCodeProcess（259 = 仍在运行）。

    不能用 os.kill(pid, 0) 一把梭：Windows 上它会对已退出但句柄未回收的进程给出误判。
    """
    if pid <= 0:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = k32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - 非 Windows 或 ctypes 不可用
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False


def _drop(reason: str) -> None:
    try:
        LOCK_FILE.unlink(missing_ok=True)
        print("PROFILE_LOCK_STALE_DROPPED:%s" % reason, flush=True)
    except Exception:  # noqa: BLE001
        pass


def _stale_reason() -> str | None:
    """判断现存的锁是不是僵尸。是则返回原因（调用方负责删），否则 None。"""
    info = _read_lock()
    if info is None:
        return None
    pid = int(info.get("pid") or 0)
    if pid:
        if not _pid_alive(pid):
            return "dead-pid:%d" % pid
    else:
        # 没写 pid 的老格式（纯时间戳）或写坏了：按年龄兜底
        if _lock_age() >= STALE_LOCK_SECONDS:
            return "too-old"
        if _lock_age() >= 60:
            return "no-pid"
        return None
    if _lock_age() >= STALE_LOCK_SECONDS:
        return "too-old"
    return None


def acquire(timeout: float = DEFAULT_WAIT, tag: str = "") -> bool:
    """排队抢 profile 锁。拿到返回 True；等满 timeout 仍被占返回 False。

    `SHIHAI_PROFILE_LOCK_HELD=1` 表示"同一个进程族里已经有人占着这把锁"，
    这种情况下直接放行——文件锁对同一进程重入永远是 FileExistsError，
    不能把它误判成"别人在用"（这是原实现里最容易踩的一个坑）。
    """
    if os.environ.get("SHIHAI_PROFILE_LOCK_HELD") == "1":
        return True
    global _HELD_BY_THIS_PROCESS
    if _HELD_BY_THIS_PROCESS:
        return True
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001 - 锁机制坏了不该拦住干活
        return True

    t0 = time.time()
    while True:
        reason = _stale_reason()
        if reason:
            _drop(reason)
        elif _read_lock() is not None:
            # 真被占着 → 排队
            if time.time() - t0 >= timeout:
                return False
            time.sleep(POLL_SECONDS)
            continue
        try:
            fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.time() - t0 >= timeout:
                return False
            time.sleep(POLL_SECONDS)
            continue
        except Exception:  # noqa: BLE001
            return True
        try:
            os.write(fd, json.dumps({
                "pid": os.getpid(),
                "tag": tag or "unknown",
                "ts": int(time.time()),
            }, ensure_ascii=False).encode("utf-8"))
        finally:
            os.close(fd)
        _HELD_BY_THIS_PROCESS = True
        return True


def release() -> None:
    """释放锁。只删自己的（pid 对不上说明已被别人接管，不动）。"""
    global _HELD_BY_THIS_PROCESS
    try:
        info = _read_lock() or {}
        if int(info.get("pid") or 0) not in (0, os.getpid()):
            return
        LOCK_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    finally:
        _HELD_BY_THIS_PROCESS = False


def current() -> dict:
    """当前锁信息，供探针和日志用。没有任何锁返回 {}。"""
    return _read_lock() or {}


def clear_stale() -> str | None:
    """手动清僵尸锁（探针/运维用）。返回清掉的原因，没有则 None。"""
    reason = _stale_reason()
    if reason:
        _drop(reason)
        return reason
    return None


_TAG_HUMAN = {
    "publish": "发布作品",
    "reply": "回复评论",
    "comment": "评论互动",
    "comments": "读评论",
    "comment_scan": "扫评论",
    "scan": "扫作品",
    "likes": "读点赞名单",
    "stickers": "读表情评论",
    "check": "查登录态",
    "login": "扫码登录",
    "feed": "刷推荐",
    "search": "搜抖音",
    "shot": "截页面",
    "peek": "看评论区",
    "ask": "问评论区",
}


def _human_tag(tag: str) -> str:
    """把 `web_douyin:publish` 这种内部标记变成人话（2026-11-21）。

    这行字会进模型上下文再转给鑫鑫，pid 对用户毫无意义，
    只留"现在在跑什么"。原始 tag 与 pid 仍写在锁文件里，排查时读得到。
    """
    t = (tag or "").strip()
    for pref in ("web_douyin:", "douyin_browse:"):
        if t.startswith(pref):
            t = t.split(":", 1)[1]
            break
    if not t:
        return "抖音操作"
    return _TAG_HUMAN.get(t, t)


def busy_text(tag: str = "") -> str:
    """抢锁失败时给用户/模型看的一句话，别让它到上层变成一串乱码栈。"""
    info = current()
    holder = _human_tag(info.get("tag") or tag or "")
    return ("抖音那边正忙着：现在在跑「%s」，等它做完这轮我再接着来。"
            "不是登录失效，不用重新扫码，也别立刻重试。" % holder)

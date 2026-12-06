# -*- coding: utf-8 -*-
"""修 profile 锁格式冲突（2026-11-21 12:00）。

问题：draw.py 的 _take_profile_lock 写裸时间戳（1795232902），
profile_lock.py 只认 JSON（{"pid":...}），于是发布子进程把本进程刚写的锁
读成「有锁但不知持有者」，排满 40 秒必失败，发布永远进不了编辑页。
2026-11-21 10:41 / 11:48 两次发布卡死即此因。

三处改动：
1. _take_profile_lock 改写 JSON + pid 探活
2. 起子进程时带 SHIHAI_PROFILE_LOCK_HELD=1（profile_lock 认这个变量）
3. 等待结果段包 try/finally，取消/异常时也释放锁（11:48 的脏锁就是被打断留下的）
"""
from pathlib import Path
import shutil
import time
import py_compile

DRAW = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\draw.py")
src = DRAW.read_text(encoding="utf-8")

if "LOCKFMT_V1" in src:
    print("已打过 LOCKFMT_V1，跳过")
    raise SystemExit(0)

bak = DRAW.with_name(DRAW.name + "_bak_lockfmt_" + time.strftime("%Y%m%d_%H%M%S"))
shutil.copy2(DRAW, bak)
print("备份 ->", bak.name)

# ---------- 1. 顶部补 import os ----------
if "\nimport os\n" not in src.split("import asyncio")[0] and "\nimport os\n" not in src:
    src = src.replace("import asyncio\n", "import asyncio\nimport os\n", 1)
    print("已加 import os")

# ---------- 2. 替换 _take_profile_lock ----------
lines = src.split("\n")
i0 = next(i for i, l in enumerate(lines) if l.startswith("def _take_profile_lock"))
i1 = next(i for i, l in enumerate(lines) if l.startswith("class DrawMixin:"))
print("替换区间行号", i0 + 1, "->", i1)

NEW_TAKE = '''def _take_profile_lock(lock_file: Path) -> bool:
    """抢「同一个浏览器 profile 只能一个人用」的锁。抢到返回 True。

    锁文件与 douyin_watch / profile_lock.py 共用，格式必须是 JSON
    （{"pid":..,"tag":..,"ts":..}）。2026-11-21 的坑：这里原来写裸时间戳，
    而 profile_lock.py 只认 JSON，发布子进程把本进程刚写的锁读成「有锁但
    不知持有者」，排满 40 秒必失败——10:41、11:48 两次发布就此卡死。
    所以格式统一，并带 pid 探活：持有者已死立刻清，不用干等十分钟。
    LOCKFMT_V1
    """
    import json as _j
    import time as _t

    def _alive(pid: int) -> bool:
        """持有者进程还活着没（Windows：259 = STILL_ACTIVE）。"""
        if pid <= 0:
            return False
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            try:
                code = wintypes.DWORD()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == 259
            finally:
                k32.CloseHandle(h)
        except Exception:  # noqa: BLE001 - 非 Windows / ctypes 不可用
            return False

    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        if lock_file.exists():
            holder = 0
            try:
                info = _j.loads(lock_file.read_text(encoding="utf-8").strip() or "{}")
                if isinstance(info, dict):
                    holder = int(info.get("pid") or 0)
            except Exception:  # noqa: BLE001 - 老格式裸时间戳或写坏
                holder = 0
            age = _t.time() - lock_file.stat().st_mtime
            if holder and _alive(holder) and age < 600:
                return False        # 真的有人在用
            if not holder and age < 600:
                return False        # 老格式裸时间戳，十分钟内仍按占用处理
            lock_file.unlink(missing_ok=True)
        lock_file.write_text(
            _j.dumps({"pid": os.getpid(), "tag": "post_douyin",
                      "ts": int(_t.time())}, ensure_ascii=False),
            encoding="utf-8")
        return True
    except Exception as e:  # noqa: BLE001 - 拿不到锁就当拿不到，宁可拒绝也不并发
        logger.warning("[profile-lock] 抢锁失败：%s", e)
        return False
'''
lines[i0:i1] = NEW_TAKE.split("\n") + [""]
src = "\n".join(lines)

# ---------- 3. 子进程带环境变量 ----------
OLD_POPEN = '''        try:
            subprocess.Popen(cmd, cwd=str(proj), creationflags=flags,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)'''
NEW_POPEN = '''        # 锁已由本进程占着，子进程不能再抢一遍（同一把文件锁，重入必失败）。
        # profile_lock.py 认这个变量：同进程族内直接放行。
        env = dict(os.environ)
        env["SHIHAI_PROFILE_LOCK_HELD"] = "1"
        try:
            subprocess.Popen(cmd, cwd=str(proj), creationflags=flags, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)'''
if OLD_POPEN not in src:
    print("!! 没找到 Popen 锚点")
else:
    src = src.replace(OLD_POPEN, NEW_POPEN, 1)
    print("已给子进程加 SHIHAI_PROFILE_LOCK_HELD=1")

# ---------- 4. 等待结果段包 try/finally ----------
OLD_WAIT = '''        st = await self._wait_publish_stage(
            media_dir, ("waiting_code", "ok", "failed"), 280)
        stage = st.get("stage")

        if stage == "waiting_code":
            # 锁故意不释放：那个进程还挂在发布页等短信验证码（--hold 600 秒），
            # 它还在用 profile。由 submit_douyin_code 收尾时再放开。
            return ("抖音这次要本人验证。短信验证码已经发到手机上，"
                    "把 6 位数字发我，我填进去就发完了——这一步只有你能做。")
        _release_profile_lock(profile_lock)
        if stage == "ok":
            self._mark_published(pending_file, state_file, caption, now, title)
            preview = caption if len(caption) <= 60 else caption[:58] + "…"
            return f"发出去了。\\n标题：{title}\\n描述：{preview}"
        if stage == "failed":
            return f"发布没成：{st.get('reason') or '未知原因'}"
        return (f"发布进程没按预期推进（stage={stage}），"
                f"看日志 {media_dir / '.douyin_publish_hold.log'}。")'''
NEW_WAIT = '''        stage = None
        try:
            st = await self._wait_publish_stage(
                media_dir, ("waiting_code", "ok", "failed"), 280)
            stage = st.get("stage")

            if stage == "waiting_code":
                # 锁故意不释放：那个进程还挂在发布页等短信验证码（--hold 600 秒），
                # 它还在用 profile。由 submit_douyin_code 收尾时再放开。
                return ("抖音这次要本人验证。短信验证码已经发到手机上，"
                        "把 6 位数字发我，我填进去就发完了——这一步只有你能做。")
            if stage == "ok":
                self._mark_published(pending_file, state_file, caption, now, title)
                preview = caption if len(caption) <= 60 else caption[:58] + "…"
                return f"发出去了。\\n标题：{title}\\n描述：{preview}"
            if stage == "failed":
                return f"发布没成：{st.get('reason') or '未知原因'}"
            return (f"发布进程没按预期推进（stage={stage}），"
                    f"看日志 {media_dir / '.douyin_publish_hold.log'}。")
        finally:
            # 被新消息打断、超时、异常，都得把锁放开；只有还在等验证码时子进程还占着 profile
            if stage != "waiting_code":
                _release_profile_lock(profile_lock)'''
if OLD_WAIT not in src:
    print("!! 没找到等待段锚点")
else:
    src = src.replace(OLD_WAIT, NEW_WAIT, 1)
    print("已给等待段加 try/finally 释放锁")

DRAW.write_text(src, encoding="utf-8", newline="\n")
py_compile.compile(str(DRAW), doraise=True)
print("语法检查通过")
print("LOCKFMT_V1 计数:", DRAW.read_text(encoding="utf-8").count("LOCKFMT_V1"))
print("SHIHAI_PROFILE_LOCK_HELD 计数:", DRAW.read_text(encoding="utf-8").count("SHIHAI_PROFILE_LOCK_HELD"))

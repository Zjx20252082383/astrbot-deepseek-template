"""ADB + uiautomator 的最小封装。

抖音没有对个人开放的消息/内容接口，本地自动化的唯一稳路径是：
模拟器里跑抖音 App，用 adb 读界面树、点控件、输入文本。

这里刻意不硬编码坐标：所有定位都走 text / content-desc / resource-id，
抖音改版时只需要改 douyin_post.py 里的选择器，不用重新量屏幕。
"""

from __future__ import annotations

import base64
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Iterable, Optional

_BOUNDS_RE = re.compile(r'bounds="\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]"')
_NODE_RE = re.compile(r"<node\b[^>]*?/?>", re.S)


def _attr(tag: str, name: str) -> str:
    m = re.search(name + r'="(.*?)"', tag, re.S)
    return m.group(1) if m else ""


@dataclass
class Node:
    text: str
    desc: str
    resource_id: str
    cls: str
    bounds: tuple

    @property
    def center(self) -> tuple:
        l, t, r, b = self.bounds
        return ((l + r) // 2, (t + b) // 2)

    def __str__(self) -> str:
        return f"<{self.cls} text={self.text!r} desc={self.desc!r} {self.bounds}>"


class AdbError(RuntimeError):
    pass


class Adb:
    """一台设备的 adb 会话。serial 为空时用唯一在线设备。"""

    def __init__(self, adb_path: str = "adb", serial: Optional[str] = None,
                 timeout: int = 25):
        self.adb_path = adb_path
        self.serial = serial
        self.timeout = timeout

    def _base(self):
        args = [self.adb_path]
        if self.serial:
            args += ["-s", self.serial]
        return args

    def run(self, *args, timeout: Optional[int] = None) -> str:
        try:
            out = subprocess.run(
                self._base() + list(args),
                capture_output=True, timeout=timeout or self.timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb {' '.join(args)} 超时") from exc
        if out.returncode != 0:
            err = (out.stderr or b"").decode("utf-8", "replace").strip()
            raise AdbError(f"adb {' '.join(args)} 失败: {err}")
        return (out.stdout or b"").decode("utf-8", "replace")

    def shell(self, *args, timeout: Optional[int] = None) -> str:
        return self.run("shell", *args, timeout=timeout)

    def devices(self) -> list:
        raw = self.run("devices")
        out = []
        for ln in raw.splitlines():
            s = ln.strip()
            if not s or s.startswith("*") or s.startswith("List of devices"):
                continue
            out.append(s.split()[0])
        return out

    def wm_size(self) -> tuple:
        raw = self.shell("wm", "size")
        m = re.search(r"(\d+)x(\d+)", raw)
        if not m:
            raise AdbError(f"读不到分辨率: {raw!r}")
        return int(m.group(1)), int(m.group(2))

    def dump(self, retries: int = 3) -> str:
        """拉一次界面树。

        uiautomator dump 偶尔会失败（界面正在动），所以带重试；
        始终失败说明当前窗口拿不到无障碍信息（例如视频全屏）。
        """
        last = ""
        for _ in range(retries):
            try:
                out = self.shell("uiautomator", "dump", "/sdcard/_ui.xml")
                if "dumped to" in out or "UI hierchary dumped" in out:
                    xml = self.shell("cat", "/sdcard/_ui.xml")
                    if xml.strip().startswith("<?xml"):
                        return xml
                last = out
            except AdbError as exc:
                last = str(exc)
            time.sleep(0.6)
        raise AdbError(f"uiautomator dump 失败: {last}")

    def nodes(self, xml: Optional[str] = None) -> list:
        xml = xml if xml is not None else self.dump()
        out = []
        for tag in _NODE_RE.findall(xml):
            m = _BOUNDS_RE.search(tag)
            if not m:
                continue
            bounds = tuple(int(x) for x in m.groups())
            out.append(Node(
                text=_attr(tag, "text"),
                desc=_attr(tag, "content-desc"),
                resource_id=_attr(tag, "resource-id"),
                cls=_attr(tag, "class"),
                bounds=bounds,
            ))
        return out

    def find(self, text: Optional[str] = None, desc: Optional[str] = None,
             rid: Optional[str] = None, contains: bool = True,
             xml: Optional[str] = None) -> Optional[Node]:
        """按文本/描述/资源 id 找第一个匹配节点。"""
        for n in self.nodes(xml):
            if text is not None:
                if (text in n.text) if contains else (n.text == text):
                    return n
            if desc is not None:
                if (desc in n.desc) if contains else (n.desc == desc):
                    return n
            if rid is not None and n.resource_id.endswith(rid):
                return n
        return None

    def find_all(self, text: str) -> list:
        return [n for n in self.nodes() if text in n.text]

    def tap(self, x: int, y: int) -> None:
        self.shell("input", "tap", str(int(x)), str(int(y)))

    def tap_node(self, node: Node) -> None:
        self.tap(*node.center)

    def tap_text(self, *candidates: str, timeout: float = 8.0) -> bool:
        """依次尝试多个文案，出现哪个点哪个。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for c in candidates:
                n = self.find(text=c)
                if n is not None:
                    self.tap_node(n)
                    return True
            time.sleep(0.5)
        return False

    def swipe(self, x1, y1, x2, y2, ms: int = 300) -> None:
        self.shell("input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms))

    def key(self, code: str) -> None:
        self.shell("input", "keyevent", code)

    def current_package(self) -> str:
        raw = self.shell("dumpsys", "window", timeout=8)
        m = re.search(r"mCurrentFocus=Window\{[^}]*?([\w.]+)/", raw)
        if m:
            return m.group(1)
        raw = self.shell("dumpsys", "activity", "activities", timeout=8)
        m = re.search(r"mResumedActivity.*?([\w.]+)/", raw)
        return m.group(1) if m else ""

    def wait_text(self, *candidates: str, timeout: float = 12.0,
                  interval: float = 0.8) -> Optional[Node]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for c in candidates:
                n = self.find(text=c)
                if n is not None:
                    return n
            time.sleep(interval)
        return None

    def type_text(self, text: str, adb_keyboard: str = "com.android.adbkeyboard") -> None:
        """输入文本（含中文）。

        `input text` 只认 ASCII，遇到中文会直接抛 NullPointerException，
        所以统一走 ADBKeyboard 的广播。参数用 base64 传，避免中文经过
        adb shell 那一层时被重新编码成乱码——实测 ADB_INPUT_TEXT 的
        `--es` 传中文不可靠，ADB_INPUT_B64 稳。

        自动处理输入法切换：输入前切到 ADB Keyboard，输完切回原来的，
        不影响用户日常打字。
        """
        if not text:
            return
        if adb_keyboard not in self.shell("pm", "list", "packages"):
            raise AdbError(
                "没有 ADBKeyboard。中文输入要先装 ADBKeyboard.apk 并执行 "
                "`adb shell ime enable com.android.adbkeyboard/.AdbIME`。")

        # 记住当前输入法，输完切回
        old_ime = self.shell("settings", "get", "secure", "default_input_method").strip()
        adb_ime = "com.android.adbkeyboard/.AdbIME"

        try:
            if old_ime != adb_ime:
                self.shell("ime", "set", adb_ime)
                time.sleep(0.6)  # 等输入法切换生效
            payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
            self.shell("am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", payload)
            time.sleep(0.3)
        finally:
            if old_ime and old_ime != adb_ime:
                self.shell("ime", "set", old_ime)
                time.sleep(0.3)

    def clear_text(self) -> None:
        """清空当前输入框（同样依赖 ADBKeyboard）。"""
        self.shell("am", "broadcast", "-a", "ADB_CLEAR_TEXT")

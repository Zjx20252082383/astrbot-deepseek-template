# -*- coding: utf-8 -*-
"""大肥鱼桌宠 v1（Windows 分层窗口版）

单窗口：角色 + 气泡都在同一张逐像素 alpha 位图里，用 UpdateLayeredWindow 推送。
表情来自 assets/expr/*.png，台词来自 lines.txt（格式「表情|台词」）。

对话：走本机 AstrBot 的 webchat 接口（astrbot_client.py），默认「只在被点开时才说话」；
开聊天框时可以勾「带上屏幕截图」，截图先存本地，再由 AstrBot 交给视觉模型看。

交互：
    左键按住角色 ≥0.3 秒 = 按住说话（松手转写并发送，跟手机端同一套 /api/voice/stt）
    左键拖动 = 挪位置
    左键单击 = 打开聊天框（点气泡则收起气泡）
    拖一张图片放到角色身上 = 发给她看（等同「看看这张图」）
    Ctrl+Alt+空格 = 全局热键，按一下开始录音、再按一下发送（不用摸鼠标）
    右键     = 菜单（说话 / 看屏幕 / 让她说一句 / 只被唤醒时才说话 / 大小 / 换表情 / 回右下角 / 退出）
"""
import ctypes
import ctypes.wintypes as wt
import http.server
import json
import os
import random
import struct
import sys
import threading
import time
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PyQt6 import QtCore, QtGui, QtWidgets

try:
    import sounddevice as sd
except Exception:  # 没装也能跑，只是按住说话不可用
    sd = None

try:
    from astrbot_client import AstrBotClient, AstrBotError, grab_screen, stt_transcribe
except Exception:  # 依赖缺失时仍能当个哑巴桌宠
    AstrBotClient = None

    class AstrBotError(RuntimeError):
        pass

    def grab_screen(path, max_w=1280):
        raise AstrBotError("截图组件不可用")

    def stt_transcribe(wav_path, base=None, timeout=60):
        raise AstrBotError("astrbot_client 没加载上")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
EXPR_DIR = os.path.join(APP_DIR, "assets", "expr")
CFG_PATH = os.path.join(APP_DIR, "pet_config.json")
LINES_PATH = os.path.join(APP_DIR, "lines.txt")
SHOT_DIR = os.path.join(APP_DIR, ".cache")
CHAT_LOG = os.path.join(APP_DIR, "chat_log.jsonl")
SESSION_DEFAULT = "desktop_pet_10000001"

BASE_HEIGHT = 210
BUBBLE_MAX_W = 300
BUBBLE_CHAT_W = 360
BUBBLE_FONT = 22
BUBBLE_MAX_LINES = 12

# 按住说话：录音参数与手势阈值（跟手机端 AudioRecord 同一套 16k mono s16）
REC_SR = 16000
REC_MIN_SEC = 0.45      # 短于这个算没说话
HOLD_MS = 300           # 按住超过这么久进入录音；快点一下仍是打开聊天框
IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}

# 全局热键 Ctrl+Alt+空格（注册在后台线程的线程消息队列上）
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
VK_SPACE = 0x20

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

user32.GetDC.restype = ctypes.c_void_p
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, ctypes.c_void_p]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.SetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.restype = ctypes.c_long
gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
gdi32.CreateDIBSection.restype = ctypes.c_void_p
gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                   ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.POINTER(wt.POINT),
                                       ctypes.POINTER(wt.SIZE), ctypes.c_void_p, ctypes.POINTER(wt.POINT),
                                       wt.DWORD, ctypes.POINTER(ctypes.c_uint), wt.DWORD]
user32.UpdateLayeredWindow.restype = ctypes.c_int

WS_EX_LAYERED = 0x00080000

MOODS = ["calm", "happy", "love", "sulk", "sleepy", "confused",
         "surprised", "stare", "proud", "excited", "drool", "sad"]
MOOD_LABELS = {
    "calm": "平静", "happy": "开心", "love": "喜欢", "sulk": "嘟嘴",
    "sleepy": "困", "confused": "茫然", "surprised": "惊讶", "stare": "盯",
    "proud": "得意", "excited": "兴奋", "drool": "馋", "sad": "失落",
}
DEFAULT_LINES = ["calm|鑫鑫，我在呢。", "happy|这一把稳住，别上头。"]

# 按回复里的字眼挑表情（先命中先用），够用又不至于乱猜
MOOD_HINTS = [
    (("爱你", "喜欢", "想你", "心动", "抱抱", "贴贴", "亲亲", "mua"), "love"),
    (("哈哈", "嘿嘿", "笑死", "好耶", "太棒", "厉害", "漂亮", "赢了"), "happy"),
    (("好棒", "当然", "我早说", "轻松", "小事"), "proud"),
    (("冲", "走起", "开干", "起飞", "太爽", "爽"), "excited"),
    (("不懂", "没看懂", "看不懂", "啥意思", "不确定", "可能是", "咦"), "confused"),
    (("哇", "天啊", "真的假的", "！", "!"), "surprised"),
    (("抱歉", "对不起", "可惜", "难过", "算了", "没事吧", "唉"), "sad"),
    (("哼", "才不", "不理", "讨厌", "生气", "略略"), "sulk"),
    (("困", "睡", "累", "打哈欠", "歇"), "sleepy"),
    (("吃", "馋", "饿", "香"), "drool"),
    (("盯着", "看着", "盯"), "stare"),
]


def mood_for(text):
    for keys, mood in MOOD_HINTS:
        if any(k in text for k in keys):
            return mood
    return "calm"


# 手机后端（serve.py）地址：手动换表情时通知它，悬浮球的下一次轮询就能跟上。
SHIHAI_BASE = (os.environ.get("SHIHAI_BASE") or "http://127.0.0.1:6191").rstrip("/")


def publish_mood(mood):
    """把「手动换的表情」写回后端。失败就算了，不耽误桌面这边换脸。"""
    try:
        import urllib.request
        req = urllib.request.Request(
            SHIHAI_BASE + "/api/expr",
            data=json.dumps({"expr": mood}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2) as r:
            r.read()
    except Exception as e:  # noqa: BLE001
        log(f"publish_mood 失败：{e}")

FONT_PATH = next((p for p in [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
                              r"C:\Windows\Fonts\simsun.ttc"] if os.path.exists(p)), None)


def log(msg):
    try:
        with open(os.path.join(APP_DIR, "logs.txt"), "a", encoding="utf-8") as f:
            f.write(str(msg) + "\n")
    except Exception:
        pass


def make_font(px):
    try:
        return ImageFont.truetype(FONT_PATH, px)
    except Exception:
        return ImageFont.load_default()


def push_layered(hwnd, img):
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        return False
    if img.size != (w, h):
        img = img.resize((w, h), Image.LANCZOS)

    a = np.array(img.convert("RGBA"))
    alpha = a[:, :, 3:4].astype(np.float32) / 255.0
    bgr = (a[:, :, [2, 1, 0]].astype(np.float32) * alpha).astype(np.uint8)
    bgra = np.dstack([bgr, a[:, :, 3]]).astype(np.uint8)

    hdc_screen = user32.GetDC(None)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    bmi = ctypes.create_string_buffer(
        struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0), 40)
    bits = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(hdc_screen, bmi, 0, ctypes.byref(bits), None, 0)
    ctypes.memmove(bits, bgra.tobytes(), w * h * 4)
    gdi32.SelectObject(hdc_mem, hbmp)

    dst = wt.POINT(r.left, r.top)
    src = wt.POINT(0, 0)
    size = wt.SIZE(w, h)
    blend = ctypes.c_uint(0x01FF0001)
    ok = user32.UpdateLayeredWindow(hwnd, hdc_screen, ctypes.byref(dst), ctypes.byref(size),
                                    hdc_mem, ctypes.byref(src), 0, ctypes.byref(blend), 2)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(None, hdc_screen)
    return bool(ok)


def enable_layered(widget):
    hwnd = int(widget.winId())
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | WS_EX_LAYERED)
    return hwnd


def load_cfg():
    cfg = {"cx": None, "by": None, "scale": 1.0, "muted": True, "mood": "calm",
           "wake_only": True, "attach_screen": True, "session_id": SESSION_DEFAULT,
           "bridge": True, "reply_port": 8791, "owner_qid": "10000001",
           "platform_id": "qq", "nickname": "鑫鑫", "bridge_timeout": 150}
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            cfg.update(d)
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def load_lines():
    try:
        with open(LINES_PATH, "r", encoding="utf-8") as f:
            raw = [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
    except Exception:
        raw = []
    out = []
    for ln in raw or DEFAULT_LINES:
        if "|" in ln:
            mood, text = ln.split("|", 1)
            mood = mood.strip()
            if mood not in MOODS:
                mood, text = "calm", ln
        else:
            mood, text = "calm", ln
        if text.strip():
            out.append((mood, text.strip()))
    return out


def sprite(name):
    p = os.path.join(EXPR_DIR, name + ".png")
    if not os.path.exists(p):
        p = os.path.join(EXPR_DIR, "calm.png")
    return Image.open(p).convert("RGBA")


def render_bubble(text, max_w=BUBBLE_MAX_W, max_lines=BUBBLE_MAX_LINES):
    font = make_font(BUBBLE_FONT)
    pad_x, pad_y, lh = 14, 11, 29
    max_text_w = max_w - pad_x * 2
    lines = []
    for seg in str(text).replace("\r", "").split("\n"):
        cur = ""
        for ch in seg:
            cand = cur + ch
            if font.getlength(cand) > max_text_w and cur:
                lines.append(cur)
                cur = ch
            else:
                cur = cand
        lines.append(cur)
    lines = [l for l in lines if l.strip()] or [""]
    if len(lines) > max_lines:  # 太长就收尾，别把屏幕顶穿
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…"
    tw = int(max([font.getlength(l) for l in lines] or [1])) + pad_x * 2
    th = lh * len(lines) + pad_y * 2
    img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1, 1, tw - 2, th - 2], radius=15,
                        fill=(255, 251, 246, 246), outline=(255, 138, 76, 220), width=2)
    for i, line in enumerate(lines):
        d.text((pad_x, pad_y + i * lh), line, font=font, fill=(58, 43, 34, 255))
    # 小尾巴
    tail = Image.new("RGBA", (14, 10), (0, 0, 0, 0))
    dt = ImageDraw.Draw(tail)
    dt.polygon([(0, 0), (13, 0), (6, 9)], fill=(255, 251, 246, 246))
    img.alpha_composite(tail, ((tw - 34) // 2, th - 6))
    return img


class ReplyHandler(http.server.BaseHTTPRequestHandler):
    """桌宠本机接口（127.0.0.1:8791）

    POST /reply  {text, mood}        —— 桥插件把她的回复送回桌面
    POST /mood   {mood}              —— 她说「换个表情」，桌面立刻换成那个表情
    POST /shot   {}                  —— 她说「帮你看看屏幕」，抓一张当前桌面回给她看
    GET  /ping                       —— 探活
    """

    pet = None

    def _send(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        try:
            self.wfile.flush()
        except Exception:
            pass

    def _path(self):
        import urllib.parse
        return (urllib.parse.urlparse(self.path).path or "/").rstrip("/") or "/"

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return {}

    def do_GET(self):
        if self._path() == "/ping":
            self._send({"status": "ok", "mood": getattr(self.pet, "mood", None)})
            return
        self._send({"status": "error", "message": "use POST"})

    def do_POST(self):
        path = self._path()
        data = self._body()
        if path == "/mood":
            mood = str((data or {}).get("mood") or "").strip().lower()
            if mood not in MOODS:
                self._send({"status": "error", "message": f"不认识的表达：{mood}",
                            "moods": MOODS})
                return
            if self.pet is None:
                self._send({"status": "error", "message": "桌宠还没启动"})
                return
            # Qt 控件只能在主线程改，塞进 inbox 让 poll_inbox 去换
            self.pet.inbox.append(("mood", mood))
            publish_mood(mood)
            self._send({"status": "ok", "mood": mood})
            return
        if path == "/shot":
            if self.pet is None:
                self._send({"status": "error", "message": "桌宠还没启动"})
                return
            try:
                import base64
                stamp = time.strftime("%H%M%S")
                fp = os.path.join(SHOT_DIR, f"shot_{stamp}.png")
                grab_screen(fp, max_w=int((data or {}).get("max_w") or 1280))
                with open(fp, "rb") as fh:
                    b64 = base64.b64encode(fh.read()).decode("ascii")
                self._send({"status": "ok", "path": fp, "image_base64": b64,
                            "w": self.pet.width(), "h": self.pet.height()})
            except Exception as e:  # noqa: BLE001
                self._send({"status": "error", "message": f"抓屏失败：{e}"})
            return
        if isinstance(data, dict) and data.get("text") and self.pet is not None:
            self.pet.inbox.append(("bridge", data))
            self._send({"status": "ok"})
        else:
            self._send({"status": "error", "message": "empty text"})

    def log_message(self, *_a):
        pass


class Pet(QtWidgets.QWidget):
    def __init__(self, cfg):
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowStaysOnTopHint,
        )
        self.cfg = cfg
        self.scale = float(cfg.get("scale") or 1.0)
        self.muted = bool(cfg.get("muted"))
        self.mood = cfg.get("mood") or "calm"
        self.hwnd = None
        self.cur = sprite(self.mood)
        self.bubble = None  # PIL 图
        self.bubble_job = None
        self.wake_only = bool(cfg.get("wake_only", True))
        self.inbox = []  # 后台线程回来的结果
        self.pending = False
        self.pending_deadline = 0.0
        self.chat = None  # ChatBox
        self.client = None
        self.reply_server = None
        self.start_reply_server()

        self.bob = 0.0
        self.phase = 0.0
        self._press_g = None
        self._press_w = None
        self._moved = False

        # 按住说话：rec 非空表示正在录音
        self.rec = None
        self._hold = QtCore.QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._hold_fire)
        self.setAcceptDrops(True)
        if self.cfg.get("hotkey", True):
            threading.Thread(target=self._hotkey_worker, daemon=True).start()

        self.apply_geometry(first=True)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(70)

        self.poll_timer = QtCore.QTimer(self)
        self.poll_timer.timeout.connect(self.poll_inbox)
        self.poll_timer.start(120)

        self.idle_timer = QtCore.QTimer(self)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.timeout.connect(self.idle_say)
        self.schedule_idle()

    # ---------- 几何 ----------
    def sprite_size(self):
        h = int(BASE_HEIGHT * self.scale)
        w = int(self.cur.width * h / self.cur.height)
        return w, h

    def apply_geometry(self, first=False):
        pw, ph = self.sprite_size()
        bw = self.bubble.width if self.bubble else 0
        bh = self.bubble.height if self.bubble else 0
        w = max(pw, bw)
        h = ph + bh
        cx, by = self.cfg.get("cx"), self.cfg.get("by")
        screen = QtWidgets.QApplication.primaryScreen().availableGeometry()
        if first and (cx is None or by is None):
            cx = screen.right() - pw // 2 - 24
            by = screen.bottom() - 24
        cx = int(min(max(int(cx), screen.left() + w // 2), screen.right() - w // 2))
        by = int(min(max(int(by), screen.top() + h), screen.bottom()))
        self.cfg["cx"], self.cfg["by"] = cx, by
        self.setFixedSize(w, h)
        self.move(cx - w // 2, by - h)
        self.render()

    def center_right(self):
        pw, _ = self.sprite_size()
        screen = QtWidgets.QApplication.primaryScreen().availableGeometry()
        self.cfg["cx"] = screen.right() - pw // 2 - 24
        self.cfg["by"] = screen.bottom() - 24
        self.apply_geometry()
        self.persist()

    def persist(self):
        self.cfg.update({"scale": self.scale, "muted": self.muted, "mood": self.mood})
        save_cfg(self.cfg)

    # ---------- 渲染 ----------
    def showEvent(self, e):
        super().showEvent(e)
        if self.hwnd is None:
            self.hwnd = enable_layered(self)
        self.render()

    def paintEvent(self, _e):
        return

    def render(self):
        if self.hwnd is None:
            return
        w, h = self.width(), self.height()
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        pw, ph = self.sprite_size()
        spr = self.cur.resize((pw, ph), Image.LANCZOS)
        off = int(round(self.bob))
        sx = (w - pw) // 2
        sy = h - ph + off
        canvas.paste(spr, (sx, sy), spr)
        if self.bubble is not None:
            bx = (w - self.bubble.width) // 2
            canvas.alpha_composite(self.bubble, (max(0, bx), 0))
        push_layered(self.hwnd, canvas)

    def tick(self):
        self.phase += 0.15
        self.bob = -abs(np.sin(self.phase)) * 3.0
        self.render()

    # ---------- 说话 ----------
    def say(self, item=None, hold_ms=6500, chat=False):
        if item is None:
            item = random.choice(load_lines())
        mood, text = item
        self.set_mood(mood)
        self.bubble = render_bubble(text, BUBBLE_CHAT_W if chat else BUBBLE_MAX_W)
        self.apply_geometry()
        if self.bubble_job:
            try:
                self.bubble_job.stop()
            except Exception:
                pass
        self.bubble_job = QtCore.QTimer(self)
        self.bubble_job.setSingleShot(True)
        self.bubble_job.timeout.connect(self.hide_bubble)
        self.bubble_job.start(hold_ms)

    def hide_bubble(self):
        self.bubble = None
        self.apply_geometry()

    def set_mood(self, mood):
        if mood == self.mood:
            return
        try:
            self.cur = sprite(mood)
        except Exception:
            return
        self.mood = mood
        self.persist()

    def idle_say(self):
        # 默认「只在被唤醒时说话」：wake_only 开着就不主动开口；录音中也不插话
        if (not self.muted and not self.wake_only and self._press_g is None
                and self.rec is None):
            self.say()
        self.schedule_idle()

    def schedule_idle(self):
        self.idle_timer.start(random.randint(100, 260) * 1000)

    # ---------- 跟 AstrBot 说话 ----------
    def start_reply_server(self):
        try:
            port = int(self.cfg.get("reply_port") or 8791)
            handler = type("_ReplyHandler", (ReplyHandler,), {"pet": self})
            self.reply_server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
            self.reply_server.daemon_threads = True
            threading.Thread(target=self.reply_server.serve_forever, daemon=True).start()
            log("reply server on 127.0.0.1:%d" % port)
        except Exception as e:
            self.reply_server = None
            log("reply server fail: %s" % e)

    def reply_url(self):
        port = int(self.cfg.get("reply_port") or 8791)
        return "http://127.0.0.1:%d/reply" % port

    def get_client(self):
        if AstrBotClient is None:
            return None
        sid = self.cfg.get("session_id") or SESSION_DEFAULT
        if self.client is None:
            self.client = AstrBotClient(sid, qid=str(self.cfg.get("owner_qid") or ""),
                                        platform_id=str(self.cfg.get("platform_id") or "qq"))
        return self.client

    def open_chat(self):
        if self.chat is not None:
            self.chat.show()
            self.place_chat()   # 只在它跑到屏幕外时把它拉回来，位置不动
            self.chat.raise_()
            self.chat.activateWindow()
            self.chat.input.setFocus()
            return
        self.chat = ChatBox(self)
        self.chat.show()
        self.place_chat(force=True)
        self.chat.raise_()
        self.chat.input.setFocus()

    def place_chat(self, force=False):
        """把聊天框安置好。

        force=True 才贴到她头顶居中（第一次打开时）；平时只做一件事：别让窗口
        跑到屏幕外。以前每收到一句回复都调一次贴脸定位，于是你把它拖到哪儿都
        没用，她一说话就跳回原位 —— 现在位置归你自己管。
        """
        if self.chat is None:
            return
        g = self.geometry()
        w = self.chat.width()
        h = self.chat.height()
        scr = QtWidgets.QApplication.primaryScreen().availableGeometry()
        if force:
            x = g.center().x() - w // 2
            y = g.top() - h - 14
            if y < scr.top() + 8:
                y = g.bottom() + 14
        else:
            x = self.chat.x()
            y = self.chat.y()
        x = max(scr.left() + 8, min(x, scr.right() - w - 8))
        y = max(scr.top() + 8, min(y, scr.bottom() - h - 8))
        self.chat.move(x, y)

    _AUTO = object()

    def wake_send(self, text, with_screen=False, placeholder=_AUTO, silent=False,
                  image_path=None):
        """唤醒：发一句话（可选带当前屏幕截图，或直接指定一张本地图片）。

        placeholder 传 None 表示不先冒占位气泡；silent=True 表示这句只是内部
        指令（比如「你自己起个话头」），不进 chat_log，免得打开聊天窗时看到一串
        括号提示词。image_path 用于拖图进来的场景：不抓屏，直接把那张图交上去。
        """
        text = (text or "").strip()
        if not text and not with_screen and not image_path:
            return
        if self.pending:
            self.say(("stare", "等我这句说完啊…"), hold_ms=2500)
            return
        cli = self.get_client()
        if cli is None:
            self.say(("sad", "astrbot_client 没加载上，先看依赖装没装。"), hold_ms=7000)
            return
        shot = None
        if image_path:
            shot = image_path
        elif with_screen:
            shot = os.path.join(SHOT_DIR, "screen.png")
            try:
                grab_screen(shot)
            except Exception as e:
                log("grab fail: %s" % e)
                shot = None
        self.pending = True
        self.pending_deadline = time.time() + float(self.cfg.get("bridge_timeout") or 150)
        if placeholder is self._AUTO:
            placeholder = ("stare", "嗯，我看看…") if shot else ("stare", "嗯，我在听…")
        if placeholder:
            self.say(placeholder, hold_ms=30000)
        if not silent:
            self.append_log("user", text, bool(shot))
        threading.Thread(target=self._talk_worker, args=(cli, text, shot), daemon=True).start()

    def _talk_worker(self, cli, text, shot):
        """只走桌宠桥：桥不通就直说，不再偷偷切到另一条 webchat 线。

        以前桥失败会回退到 webchat 会话，那条线是另开的上下文 —— 记忆还在（长期
        记忆是全局的），但眼前聊到哪儿断了，听起来就像「记忆有、情境不搭」。
        真要回退，得在 pet_config.json 里显式写 "webchat_fallback": true。
        """
        try:
            cli.bridge_chat(text, shot, self.reply_url(),
                            nickname=str(self.cfg.get("nickname") or "鑫鑫"))
            return  # 回复稍后由 ReplyHandler 推进 inbox
        except Exception as e:
            log("bridge fail: %s" % e)
            if self.cfg.get("webchat_fallback"):
                try:
                    self.inbox.append(("ok", cli.chat(text, shot)))
                except Exception as e2:
                    self.inbox.append(("err", "桥：%s｜回退：%s" % (e, e2)))
                return
            self.inbox.append(("err", "桥没通：%s" % e))

    # ---------- 按住说话 / 全局热键 / 拖图 ----------
    def _hold_fire(self):
        """按住 0.3 秒还没挪动 → 进入录音；快速点一下则仍然走单击开聊天框。"""
        if self._press_g is not None and not self._moved and self.rec is None:
            self._rec_start()

    def _rec_start(self):
        if self.rec is not None:
            return
        if self.pending:
            self.say(("stare", "等我这句说完啊…"), hold_ms=2500)
            return
        if sd is None:
            self.say(("sad", "sounddevice 没装：pip install sounddevice 后重启桌宠。"),
                     hold_ms=8000)
            return
        frames = []
        try:
            stream = sd.InputStream(
                samplerate=REC_SR, channels=1, dtype="int16",
                callback=lambda indata, n, t, status: frames.append(indata.copy()))
            stream.start()
        except Exception as e:
            log("rec start fail: %s" % e)
            self.say(("sad", "麦克风开不了：%s" % str(e)[:60]), hold_ms=7000)
            return
        self.rec = {"stream": stream, "frames": frames}
        self.set_mood("stare")
        self.say(("stare", "听着呢…松手就发"), hold_ms=60000)

    def _rec_finish(self, send=True):
        """松手：停录音 → 存 wav → 后台转写 → 回来走 wake_send。

        send=False 只收尾不发送（热键关闭时不会用到，留作取消口子）。
        """
        rec, self.rec = self.rec, None
        if rec is None:
            return
        try:
            rec["stream"].stop()
            rec["stream"].close()
        except Exception:
            pass
        frames = rec["frames"]
        dur = sum(f.shape[0] for f in frames) / float(REC_SR)
        self.hide_bubble()
        if not send:
            return
        if dur < REC_MIN_SEC:
            self.say(("confused", "太短了，没听清。"), hold_ms=3500)
            return
        fp = os.path.join(SHOT_DIR, "voice_%s.wav" % time.strftime("%Y%m%d_%H%M%S"))
        try:
            with wave.open(fp, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(REC_SR)
                w.writeframes(np.concatenate(frames).tobytes())
        except Exception as e:
            log("wav save fail: %s" % e)
            self.say(("sad", "录音存不下：%s" % str(e)[:50]), hold_ms=6000)
            return
        self.say(("stare", "嗯，我在听…"), hold_ms=30000)
        threading.Thread(target=self._stt_worker, args=(fp,), daemon=True).start()

    def _stt_worker(self, fp):
        try:
            text = stt_transcribe(fp)
            self.inbox.append(("stt", text))
        except Exception as e:
            self.inbox.append(("stt_err", str(e)))

    def _hotkey_worker(self):
        """Ctrl+Alt+空格：按一下开始录音，再按一下发送。

        RegisterHotKey 挂在本线程的消息队列上（hwnd=None），WM_HOTKEY 从这儿收；
        线程是 daemon，进程退出时系统自动注销热键。
        """
        if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT, VK_SPACE):
            self.inbox.append(("hotkey_fail", "RegisterHotKey 失败，可能被别的程序占了"))
            return
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                self.inbox.append(("hotkey", None))

    def _drop_image(self, path):
        if self.pending:
            self.say(("stare", "等我这句说完啊…"), hold_ms=2500)
            return
        if self.chat is not None:
            self.chat.add_line("你：[图片] " + os.path.basename(path))
        self.wake_send("看看这张图，简短说一句你看到什么。", image_path=path)

    def dragEnterEvent(self, e):
        urls = e.mimeData().urls() if e.mimeData() else []
        for u in urls:
            ext = os.path.splitext(u.toLocalFile() or "")[1].lower()
            if ext in IMG_EXTS:
                e.acceptProposedAction()
                return

    def dropEvent(self, e):
        urls = e.mimeData().urls() if e.mimeData() else []
        for u in urls:
            p = u.toLocalFile() or ""
            if (os.path.splitext(p)[1].lower() in IMG_EXTS
                    and os.path.isfile(p)):
                e.acceptProposedAction()
                self._drop_image(p)
                return

    def poll_inbox(self):
        if self.pending and self.pending_deadline and time.time() > self.pending_deadline:
            self.pending = False
            log("reply timeout")
            self.say(("sad", "这句没等到回复，等下再试。"), hold_ms=7000)
        while self.inbox:
            kind, payload = self.inbox.pop(0)
            self.pending = False
            if kind == "ok":
                self.enter_reply(payload)
            elif kind == "bridge":
                self.enter_reply(payload.get("text"), payload.get("mood"))
            elif kind == "stt":
                # 语音转写回来：进聊天窗、走同一条 wake_send，后面桥/气泡/表情不用改
                text = str(payload or "").strip()
                if not text:
                    self.say(("confused", "没听清，再说一遍？"), hold_ms=4000)
                    continue
                if self.chat is not None:
                    self.chat.add_line("你：" + text)
                self.wake_send(text)
            elif kind == "stt_err":
                self.say(("sad", "转写失败：%s" % str(payload)[:60]), hold_ms=8000)
            elif kind == "hotkey":
                # 全局热键：录音中=松手发送；没在录=开始录音
                if self.rec is not None:
                    self._rec_finish()
                else:
                    self._rec_start()
            elif kind == "hotkey_fail":
                self.say(("sad", "全局热键没注册上（可能被占用）：%s" % str(payload)[:40]),
                         hold_ms=8000)
            elif kind == "mood":
                # 她说「换个表情」→ 桌宠立即换成她挑的那张，聊天窗头像同步
                self.set_mood(payload)
                if self.chat is not None:
                    self.chat.refresh_avatar()
            else:
                log("chat err: %s" % payload)
                msg = "连不上：%s" % str(payload)[:60]
                self.append_log("error", str(payload), False)
                if self.chat is not None:
                    self.chat.add_line("小满：" + msg)
                self.say(("sad", msg), hold_ms=8000)
                self.place_chat()

    def enter_reply(self, text, mood=None):
        text = (text or "").strip()
        if not text:
            return
        if not (isinstance(mood, str) and mood in MOODS):
            # 2026-11-23 鑫鑫要两端统一：桥插件没给 mood 时就沿用她上一张脸，
            # 不再用本地关键词去猜（猜出来和手机上的球对不上）。
            mood = self.mood if self.mood in MOODS else "calm"
        self.append_log("assistant", text, False, mood)
        if self.chat is not None:
            self.chat.add_line("小满：" + text, mood)
            self.place_chat()
        hold = max(6500, min(20000, 110 * len(text)))
        self.say((mood, text), hold_ms=hold, chat=True)

    def append_log(self, role, text, has_image, mood=None):
        try:
            import datetime
            rec = {"t": datetime.datetime.now().isoformat(timespec="seconds"),
                   "role": role, "text": text, "image": has_image,
                   "session": self.cfg.get("session_id"),
                   "bridge": bool(self.cfg.get("bridge", True))}
            if mood:
                rec["mood"] = mood
            with open(CHAT_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def say_something(self):
        """让她自己起个话头。

        以前这里从 lines.txt 随机抽固定台词，和当下的上下文、情绪、时间全不相干，
        听着就是背台词。现在把话头交回给她本人。

        发出去的内容只有「（自言自语）」四个字，并且 silent=True 不写进聊天记录：
        这句是给她的暗号，不是一句要对你说的话。以前这里塞的是一整条括号指令，
        结果它作为「你说的」进了上下文，聊天窗打开还看得到那行提示词。
        """
        self.wake_send("（自言自语）", placeholder=("calm", "嗯…"), silent=True)

    # ---------- 鼠标 ----------
    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_g = e.globalPosition().toPoint()
            self._press_w = self.pos()
            self._moved = False
            self._hold.start(HOLD_MS)

    def mouseMoveEvent(self, e):
        if self._press_g is None or self.rec is not None:
            return  # 录音中不拖动，松手即发送
        delta = e.globalPosition().toPoint() - self._press_g
        if not self._moved and delta.manhattanLength() > 4:
            self._moved = True
            self._hold.stop()  # 挪了就是在拖位置，不进录音
        if self._moved:
            self.move(self._press_w + delta)
            self.render()

    def mouseReleaseEvent(self, e):
        if e.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        self._hold.stop()
        if self.rec is not None:
            self._rec_finish()
            self._press_g = None
            return
        moved = self._moved
        self._press_g = None
        self._moved = False
        if moved:
            self.cfg["cx"] = self.x() + self.width() // 2
            self.cfg["by"] = self.y() + self.height()
            self.persist()
        else:
            # 点在气泡上 = 收起；点在角色上 = 唤醒聊天框
            if self.bubble is not None and self.bubble.height > 4:
                self.hide_bubble()
            else:
                self.open_chat()

    def contextMenuEvent(self, e):
        menu = QtWidgets.QMenu(self)
        menu.addAction("说话（聊天框）", self.open_chat)
        menu.addAction("看屏幕（带截图问一句）", self.look_screen)
        menu.addAction("让她说一句", self.say_something)

        w = menu.addAction("只在唤醒时说话")
        w.setCheckable(True)
        w.setChecked(self.wake_only)
        w.triggered.connect(self.toggle_wake_only)

        m = menu.addAction("安静模式（不主动说话）")
        m.setCheckable(True)
        m.setChecked(self.muted)
        m.triggered.connect(self.toggle_mute)

        sm = menu.addMenu("大小")
        for label, s in (("小", 0.75), ("中", 1.0), ("大", 1.3)):
            a = sm.addAction(label)
            a.setCheckable(True)
            a.setChecked(abs(self.scale - s) < 0.01)
            a.triggered.connect(lambda _c=False, s=s: self.set_scale(s))

        em = menu.addMenu("换表情")
        for mood in MOODS:
            a = em.addAction(MOOD_LABELS.get(mood, mood))
            a.setCheckable(True)
            a.setChecked(self.mood == mood)
            a.triggered.connect(lambda _c=False, mood=mood: self.switch_mood(mood))

        menu.addAction("回到右下角", self.center_right)
        menu.addSeparator()
        menu.addAction("退出", self.quit)
        menu.exec(e.globalPos())

    def toggle_mute(self):
        self.muted = not self.muted
        self.persist()

    def toggle_wake_only(self):
        self.wake_only = not self.wake_only
        self.cfg["wake_only"] = self.wake_only
        self.persist()

    def look_screen(self):
        self.wake_send("看看我屏幕上是什么，简短说一句你看到的。", True)
        if self.chat is not None:
            self.chat.add_line("你：[看屏幕]")

    def set_scale(self, s):
        self.scale = s
        self.apply_geometry()
        self.persist()

    def switch_mood(self, mood):
        self.cur = sprite(mood)
        self.mood = mood
        self.persist()
        self.render()
        publish_mood(mood)   # 手动换的脸也报给后端，手机上的球下一次轮询跟上

    def quit(self):
        self.persist()
        QtWidgets.QApplication.quit()


class ChatBox(QtWidgets.QDialog):
    """聊天框：视觉跟手机端 chat.html 同一套（浅底 #eef2fc、白卡气泡、冰蓝己方）。

    聊天记录不再只活在这一屏：打开时从 chat_log.jsonl 回放最近几十条，
    桌面说的、QQ 里说的都在里面。
    """

    QQ_TIP = "在线 · 与 QQ 私聊同一条上下文"

    def __init__(self, pet):
        super().__init__(None)
        self.pet = pet
        self.setWindowTitle("小满 · 识海")
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
        self.setStyleSheet("""
            QDialog { background:#eef2fc; }
            QScrollArea { background:#eef2fc; border:none; }
            QScrollArea > QWidget > QWidget { background:#eef2fc; }
            QScrollBar:vertical { background:transparent; width:6px; margin:0; }
            QScrollBar::handle:vertical { background:rgba(79,127,214,66); border-radius:3px; min-height:24px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
            QLineEdit { background:#f6f9ff; color:#2f4070; border:1px solid rgba(90,120,200,56);
                        border-radius:18px; padding:10px 14px; font-size:13px; }
            QLineEdit:focus { border:1px solid #4f7fd6; }
            QPushButton { background:#4f7fd6; color:#ffffff; border:none; border-radius:20px;
                          font-size:15px; padding:0; }
            QPushButton:hover { background:#5f8ddf; }
            QPushButton#ghost { background:#ffffff; color:#4a5f92; border:1px solid rgba(90,120,200,56);
                                border-radius:13px; padding:7px 12px; font-size:12px; }
            QPushButton#ghost:hover { background:#f0f5ff; }
            QCheckBox { color:#4a5f92; font-size:12px; spacing:6px; }
            QCheckBox::indicator { width:14px; height:14px; border-radius:7px;
                                   border:1px solid rgba(90,120,200,90); background:#ffffff; }
            QCheckBox::indicator:checked { background:#2fa89e; border-color:#2fa89e; }
        """)
        self.setFixedWidth(430)
        self.setMinimumHeight(560)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())
        root.addWidget(self._build_list(), 1)
        root.addWidget(self._build_bar())

        self.load_history()

    # ---------- 视觉小件 ----------
    def _avatar(self, mood, size=30, radius=10):
        path = os.path.join(EXPR_DIR, "%s.png" % (mood or "calm"))
        pm = QtGui.QPixmap(path)
        if pm.isNull():
            pm = QtGui.QPixmap(os.path.join(EXPR_DIR, "calm.png"))
        if pm.isNull():
            out = QtGui.QPixmap(size, size)
            out.fill(QtGui.QColor("#cfe3ff"))
            return out
        pm = pm.scaled(size, size, QtCore.Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                       QtCore.Qt.TransformationMode.SmoothTransformation)
        out = QtGui.QPixmap(size, size)
        out.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(out)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        path_r = QtGui.QPainterPath()
        path_r.addRoundedRect(QtCore.QRectF(0, 0, size, size), radius, radius)
        painter.setClipPath(path_r)
        painter.drawPixmap(0, 0, pm)
        painter.end()
        return out

    def _build_header(self):
        head = QtWidgets.QWidget()
        head.setObjectName("hdr")
        head.setStyleSheet(
            "QWidget#hdr { background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "stop:0 #ffffff, stop:1 #f4f8ff);"
            "border-bottom:1px solid rgba(90,120,200,56); }")
        h = QtWidgets.QHBoxLayout(head)
        h.setContentsMargins(14, 11, 14, 11)
        h.setSpacing(10)

        self.head_avatar = QtWidgets.QLabel()
        self.head_avatar.setFixedSize(38, 38)
        self.head_avatar.setPixmap(self._avatar(self.pet.mood, 38, 12))
        h.addWidget(self.head_avatar)

        col = QtWidgets.QVBoxLayout()
        col.setSpacing(1)
        name = QtWidgets.QLabel("小满")
        name.setStyleSheet("color:#2f4070; font-size:16px; font-weight:600; letter-spacing:1px;")
        sub = QtWidgets.QLabel(self.QQ_TIP)
        sub.setStyleSheet("color:#7d8db8; font-size:11px;")
        col.addWidget(name)
        col.addWidget(sub)
        h.addLayout(col)
        h.addStretch(1)

        dot = QtWidgets.QLabel("●")
        dot.setStyleSheet("color:#2fa89e; font-size:11px;")
        h.addWidget(dot)
        return head

    def _build_list(self):
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        body = QtWidgets.QWidget()
        body.setStyleSheet("background:#eef2fc;")
        self.list_layout = QtWidgets.QVBoxLayout(body)
        self.list_layout.setContentsMargins(12, 12, 12, 8)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch(1)
        area.setWidget(body)
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area = area
        return area

    def _build_bar(self):
        bar = QtWidgets.QWidget()
        bar.setObjectName("bar")
        bar.setStyleSheet("QWidget#bar { background:#ffffff; border-top:1px solid rgba(90,120,200,56); }")
        v = QtWidgets.QVBoxLayout(bar)
        v.setContentsMargins(12, 8, 12, 12)
        v.setSpacing(7)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        self.screen_box = QtWidgets.QCheckBox("带上屏幕截图")
        self.screen_box.setChecked(bool(self.pet.cfg.get("attach_screen", True)))
        self.screen_box.toggled.connect(self.on_screen_toggle)
        top.addWidget(self.screen_box)
        top.addStretch(1)
        look = QtWidgets.QPushButton("看屏幕")
        look.setObjectName("ghost")
        # QDialog 会把第一个按钮当成回车默认按钮，于是按回车会顺手点它
        # （输入框的 returnPressed 也照常触发，两句一起发出去）。这里关掉。
        look.setAutoDefault(False)
        look.clicked.connect(self.look)
        top.addWidget(look)
        v.addLayout(top)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.input = QtWidgets.QLineEdit()
        self.input.setPlaceholderText("说点什么…")
        self.input.returnPressed.connect(self.send)
        row.addWidget(self.input, 1)
        send_btn = QtWidgets.QPushButton("→")
        send_btn.setFixedSize(40, 40)
        send_btn.setToolTip("发送")
        send_btn.setAutoDefault(False)
        send_btn.clicked.connect(self.send)
        row.addWidget(send_btn)
        v.addLayout(row)
        return bar

    # ---------- 记录 ----------
    def load_history(self, limit=40):
        rows = []
        try:
            if os.path.exists(CHAT_LOG):
                with open(CHAT_LOG, "r", encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        role = obj.get("role")
                        text = str(obj.get("text") or "").strip()
                        if role in ("user", "assistant") and text:
                            rows.append((role, text, obj.get("t"), obj.get("mood")))
        except Exception:
            rows = []
        if not rows:
            self.add_bubble("assistant", "醒了就说，我在。", None)
            return
        for role, text, ts, mood in rows[-limit:]:
            self.add_bubble(role, text, ts, mood)
        self.scroll_to_bottom()

    def add_bubble(self, role, text, ts=None, mood=None):
        text = str(text or "").strip()
        if not text:
            return
        row = QtWidgets.QWidget()
        row.setStyleSheet("background:transparent;")
        h = QtWidgets.QHBoxLayout(row)
        h.setContentsMargins(0, 5, 0, 5)
        h.setSpacing(8)

        time_txt = self._fmt_time(ts)
        bub = QtWidgets.QLabel(text)
        bub.setWordWrap(True)
        bub.setMaximumWidth(292)
        bub.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        bub.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)

        col = QtWidgets.QVBoxLayout()
        col.setSpacing(4)
        stamp = QtWidgets.QLabel(time_txt)
        stamp.setStyleSheet("color:#7d8db8; font-size:10px; font-family:'Cascadia Mono','Consolas',monospace;")

        if role == "user":
            bub.setStyleSheet(
                "background:#4f7fd6; color:#ffffff; border-radius:14px;"
                "padding:9px 13px; font-size:13px;")
            col.addWidget(stamp, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            col.addWidget(bub, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            h.addStretch(1)
            h.addLayout(col)
        else:
            bub.setStyleSheet(
                "background:#ffffff; color:#2f4070; border:1px solid rgba(90,120,200,56);"
                "border-radius:14px; padding:9px 13px; font-size:13px;")
            av = QtWidgets.QLabel()
            av.setFixedSize(30, 30)
            # 每条她的话用她当时挑的那个表情（聊天记录里存了 mood），
            # 手机聊天页读的是同一个 mood → 两端看到同一张脸。
            show = mood if (isinstance(mood, str) and mood in MOODS) else self.pet.mood
            av.setPixmap(self._avatar(show, 30, 10))
            h.addWidget(av, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            col.addWidget(stamp, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
            col.addWidget(bub, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
            h.addLayout(col)
            h.addStretch(1)

        self.list_layout.insertWidget(self.list_layout.count() - 1, row)
        self.scroll_to_bottom()

    @staticmethod
    def _fmt_time(ts):
        if not ts:
            return time.strftime("%H:%M")
        try:
            return str(ts)[11:16] if len(str(ts)) >= 16 else str(ts)
        except Exception:
            return time.strftime("%H:%M")

    def scroll_to_bottom(self):
        QtCore.QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(
            self.area.verticalScrollBar().maximum()))

    def add_line(self, text, mood=None):
        """兼容旧调用：'你：xxx' 走己方气泡，'小满：xxx' 走对方气泡。"""
        text = str(text or "")
        if text.startswith("你："):
            self.add_bubble("user", text[2:])
        elif text.startswith("小满："):
            self.add_bubble("assistant", text[3:], None, mood)
        else:
            self.add_bubble("assistant", text, None, mood)

    def refresh_avatar(self):
        try:
            self.head_avatar.setPixmap(self._avatar(self.pet.mood, 38, 12))
        except Exception:
            pass

    # ---------- 交互 ----------
    def on_screen_toggle(self, on):
        self.pet.cfg["attach_screen"] = bool(on)
        self.pet.persist()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_avatar()
        QtCore.QTimer.singleShot(0, self.pet.place_chat)
        QtCore.QTimer.singleShot(0, self.input.setFocus)

    def send(self):
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self.add_line("你：" + text)
        self.pet.wake_send(text, self.screen_box.isChecked())

    def look(self):
        self.add_line("你：[看屏幕]")
        self.pet.wake_send("看看我屏幕上是什么，简短说一句你看到的。", True)

    def closeEvent(self, e):
        e.ignore()
        self.hide()


def main():
    k32 = ctypes.windll.kernel32
    mutex = k32.CreateMutexW(None, False, "DafeiyuPet_SingleInstance")
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        sys.exit(0)
    globals()["_MUTEX"] = mutex
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    os.environ["QT_SCALE_FACTOR"] = "1"
    os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "0"
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    pet = Pet(load_cfg())
    pet.show()
    pet.say(("calm", "醒了。点我一下就能说话。"), hold_ms=4000)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

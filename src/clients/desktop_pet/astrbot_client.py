# -*- coding: utf-8 -*-
"""桌面端 → AstrBot 的最小客户端。

流程（全部走 AstrBot 自己的 WebUI 接口，不碰 QQ 链路）：
    1. POST /api/auth/login           拿 JWT（账号密码直接读 AstrBot 的 data/cmd_config.json）
    2. POST /api/chat/post_file       上传截图，拿 attachment_id
    3. POST /api/chat/send            SSE 流式拿回复（parts 列表里可带 image）

凭据不写第二份：默认读 <项目根>/data/cmd_config.json 的 dashboard 段；
需要换端口/账号时，在 desktop_pet/ 下放 astrbot_client.json：
    {"base": "http://127.0.0.1:6185", "username": "...", "password": "..."}
"""
import json
import os

import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(APP_DIR)

# 手机后端（serve.py）地址：语音转文字走它，不动 AstrBot 的 WebUI。
SHIHAI_BASE = (os.environ.get("SHIHAI_BASE") or "http://127.0.0.1:6191").rstrip("/")


def _find_ab_cfg():
    """向上逐级找工作目录下的 data/cmd_config.json。

    AstrBot 的 data 可能落在 src/ 下，也可能落在仓库根，写死一层会读空。
    """
    d = APP_DIR
    while True:
        p = os.path.join(d, "data", "cmd_config.json")
        if os.path.exists(p):
            return p
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


AB_CFG = _find_ab_cfg() or os.path.join(PROJECT_DIR, "data", "cmd_config.json")
OVERRIDE = os.path.join(APP_DIR, "astrbot_client.json")

DEFAULT_BASE = "http://127.0.0.1:6185"


class AstrBotError(RuntimeError):
    pass


def load_conn():
    """返回 (base, username, password)。"""
    base, user, pwd = DEFAULT_BASE, None, None
    if os.path.exists(OVERRIDE):
        try:
            with open(OVERRIDE, "r", encoding="utf-8") as f:
                d = json.load(f)
            base = d.get("base") or base
            user = d.get("username") or None
            pwd = d.get("password") or None
        except Exception:
            pass
    if os.path.exists(AB_CFG):
        try:
            with open(AB_CFG, "r", encoding="utf-8-sig") as f:
                c = json.load(f)
            db = c.get("dashboard", {}) or {}
            port = db.get("port") or 6185
            base = "http://127.0.0.1:%s" % port
            user = user or db.get("username")
            pwd = pwd or db.get("password")
        except Exception:
            pass
    return base.rstrip("/"), user, pwd


def grab_screen(path, max_w=1280):
    """整屏抓一张图，缩到 max_w 宽（够模型看清，又不至于太肥）。"""
    from PIL import ImageGrab

    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = ImageGrab.grab(all_screens=True).convert("RGB")
    if img.width > max_w:
        img = img.resize((max_w, max(1, int(img.height * max_w / img.width))), 1)
    img.save(path, "PNG", optimize=True)
    return path


def stt_transcribe(wav_path, base=None, timeout=60):
    """wav → 文字：POST <serve.py>/api/voice/stt。

    serve.py 把整包原样转给 AstrBot 插件，插件那边只认字段名 `file`，
    所以必须自己拼 multipart，不能发 JSON（网页版那段死代码就是发 JSON）。
    返回识别文本；失败抛 AstrBotError，message 已经是人话。
    """
    with open(wav_path, "rb") as f:
        data = f.read()
    if len(data) < 4000:
        raise AstrBotError("太短了，没听清")
    url = (base or SHIHAI_BASE) + "/api/voice/stt"
    r = requests.post(url, files={"file": ("voice.wav", data, "audio/wav")},
                      timeout=timeout)
    try:
        d = r.json()
    except Exception:
        raise AstrBotError("转写接口回了看不懂的东西：%s" % r.status_code)
    text = str(d.get("text") or "").strip()
    if text:
        return text
    raise AstrBotError(str(d.get("message") or "转写失败（HTTP %s）" % r.status_code))


class AstrBotClient:
    def __init__(self, session_id, base=None, timeout=12, qid=None, platform_id="qq"):
        self.base, self.user, self.pwd = load_conn()
        if base:
            self.base = base.rstrip("/")
        self.session_id = session_id
        self.qid = qid
        self.platform_id = platform_id
        self.timeout = timeout
        self.s = requests.Session()
        self._token = None

    # ---------- 鉴权 ----------
    def login(self):
        if not (self.user and self.pwd):
            raise AstrBotError("没读到 AstrBot 的 dashboard 账号密码（data/cmd_config.json）")
        r = self.s.post(self.base + "/api/auth/login",
                        json={"username": self.user, "password": self.pwd},
                        timeout=self.timeout)
        d = r.json()
        if d.get("status") != "ok":
            raise AstrBotError("登录失败：%s" % (d.get("message") or r.status_code))
        self._token = d["data"]["token"]

    def _h(self):
        if not self._token:
            self.login()
        return {"Authorization": "Bearer " + self._token}

    # ---------- 附件 ----------
    def upload_image(self, path):
        with open(path, "rb") as f:
            r = self.s.post(self.base + "/api/chat/post_file", headers=self._h(),
                            files={"file": (os.path.basename(path), f, "image/png")},
                            timeout=30)
        d = r.json()
        if d.get("status") != "ok":
            raise AstrBotError("截图上传失败：%s" % (d.get("message") or r.status_code))
        return d["data"]["attachment_id"]

    # ---------- 对话 ----------
    def chat(self, text, image_path=None, timeout=150):
        """发一条（可选带截图），返回回复文本。SSE 里取 complete 事件。"""
        for attempt in (0, 1):
            try:
                return self._chat_once(text, image_path, timeout)
            except requests.HTTPError as e:
                code = getattr(e.response, "status_code", None)
                if attempt == 0 and code in (401, 403):
                    self._token = None
                    continue
                raise
        raise AstrBotError("请求失败")

    def _chat_once(self, text, image_path, timeout):
        parts = []
        if text:
            parts.append({"type": "plain", "text": text})
        if image_path:
            parts.append({"type": "image", "attachment_id": self.upload_image(image_path)})
        if not parts:
            raise AstrBotError("消息是空的")
        r = self.s.post(self.base + "/api/chat/send",
                        json={"message": parts, "session_id": self.session_id,
                              "enable_streaming": True},
                        headers=self._h(), timeout=timeout, stream=True)
        if r.status_code != 200:
            raise AstrBotError("chat/send 返回 %s" % r.status_code)
        r.encoding = "utf-8"
        final, accum = None, ""
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data: "):
                continue
            try:
                d = json.loads(line[6:])
            except Exception:
                continue
            t = d.get("type")
            if t == "complete":
                final = d.get("data") or ""
            elif t == "plain" and not d.get("chain_type") and d.get("streaming"):
                accum += d.get("data") or ""
            elif t in ("end", "error"):
                break
        out = (final if final is not None else accum).strip()
        if not out:
            raise AstrBotError("没收到回复内容")
        return out

    # ---------- 桥模式：注入 QQ 私聊同一条上下文 ----------
    def bridge_chat(self, text, image_path=None, reply_url=None, nickname="鑫鑫"):
        if not self.qid:
            raise AstrBotError("没配 owner_qid，桥模式不可用")
        payload = {"text": text or "", "qid": self.qid,
                   "platform_id": self.platform_id, "nickname": nickname}
        if image_path:
            payload["image_path"] = image_path
        if reply_url:
            payload["reply_url"] = reply_url
        for attempt in (0, 1):
            try:
                r = self.s.post(self.base + "/api/plug/astrbot_plugin_desk_bridge/chat",
                                json=payload, headers=self._h(), timeout=20)
            except requests.RequestException:
                raise
            if r.status_code in (401, 403) and attempt == 0:
                self._token = None
                continue
            if r.status_code == 404:
                raise AstrBotError("桌宠桥插件没加载（/api/plug/astrbot_plugin_desk_bridge/chat 404）")
            try:
                d = r.json()
            except Exception:
                raise AstrBotError("桥接口返回非 JSON：%s" % r.status_code)
            if d.get("status") != "ok":
                raise AstrBotError(d.get("message") or "桥接口返回失败")
            return d
        raise AstrBotError("桥接口鉴权失败")

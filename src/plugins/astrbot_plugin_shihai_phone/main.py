"""小满的手：把「点屏幕 / 滑动 / 返回 / 开应用 / 看一眼」下发给鑫鑫的手机执行。

链路：模型调 phone_control → 本插件 POST serve.py 的 /api/phone/action →
手机端悬浮球（FloatingService）每 2 秒来拉一次 → 无障碍服务执行 → 回执原路返回。

只有 look 这一个动作被叫到时读一次控件文字，读完就停，不截图。
不做替考/自动答题，不绕过任何确认动作 —— 他说「点哪就点哪」，报错照原文交回去。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import aiohttp

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register


def _record(action: str, args: dict, ok: bool, detail: str) -> None:
    """把每次真下发的动作记进账本：出口那道「她说定了」的核对靠它取证。
"""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path
        d = Path(get_astrbot_plugin_data_path()) / "shihai_phone"
        d.mkdir(parents=True, exist_ok=True)
        with (d / "actions.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "action": action, "args": args,
                                "ok": bool(ok), "detail": str(detail)[:200],
                                "from": "phone_control"}, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - 记账失败不能影响动作本身
        pass


def _nums(args: str, count: int, defaults: list[float]) -> list[float] | str:
    """把 "0.5,0.8" 这种逗号串拆成定长浮点；缺的位用默认值补，多的丢掉。
"""
    raw = [p.strip() for p in (args or "").replace("，", ",").split(",") if p.strip()]
    out: list[float] = []
    for i in range(count):
        if i < len(raw):
            try:
                out.append(float(raw[i]))
            except ValueError:
                return f"第 {i + 1} 个数「{raw[i]}」不是数字"
        else:
            out.append(defaults[i])
    return out


def _parse_action(action: str, args: str) -> dict | str:
    """把模型给的短串解析成 serve.py 要的 args 字典；解析失败返回错误文本。
"""
    a = (action or "").strip().lower()
    if a in ("tap", "long_press"):
        v = _nums(args, 2, [0.5, 0.5])
        if isinstance(v, str):
            return v
        spec = {"x": v[0], "y": v[1]}
        if a == "long_press":
            extra = _nums(args, 3, [0.5, 0.5, 600])
            spec["ms"] = int(extra[2]) if not isinstance(extra, str) else 600
        return spec
    if a == "swipe":
        v = _nums(args, 5, [0.5, 0.8, 0.5, 0.3, 320])
        if isinstance(v, str):
            return v
        return {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3], "ms": int(v[4])}
    if a == "open":
        name = (args or "").strip().strip('"').strip("「").strip("」")
        return {"app": name} if name else "open 需要应用名，比如「抖音」"
    if a == "open_url":
        url = (args or "").strip().strip('"').strip("「").strip("」").strip()
        return {"url": url} if url else "open_url 需要地址，比如 douyin://… 或 https://…"
    if a == "set_alarm":
        # 支持 "7,30,起床" / "7:30,起床" / "7,30"
        text = (args or "").replace("：", ":").replace("，", ",")
        head, _, tail = text.partition(",")
        head = head.strip()
        spec: dict = {}
        if ":" in head:
            hh, _, mm = head.partition(":")
            spec["hour"], spec["minute"] = hh, mm
        else:
            spec["hour"] = head
            if tail:
                mm, _, rest = tail.partition(",")
                spec["minute"] = mm.strip()
                tail = rest
            else:
                tail = ""
        spec["label"] = tail.strip().strip('"').strip("「").strip("」")
        try:
            spec["hour"] = int(spec["hour"])
        except (TypeError, ValueError):
            return "set_alarm 第一个数是小时（0~23），比如「7,30,起床」"
        try:
            spec["minute"] = int(spec.get("minute") or 0)
        except (TypeError, ValueError):
            return "set_alarm 第二个数是分钟（0~59）"
        return spec
    if a == "key":
        key = (args or "").strip().lower()
        return {"key": key} if key else "key 需要 back/home/recents/notifications"
    if a in ("back", "home"):
        return {}
    if a in ("look", "peek", "read_screen", "看", "看一眼"):
        n = (args or "").strip()
        try:
            return {"n": int(n)} if n else {}
        except ValueError:
            return {}
    return (f"不认识的动作「{action}」，只支持 tap/long_press/swipe/back/home/"
            f"open/open_url/set_alarm/key/look")


@register("astrbot_plugin_shihai_phone", "鑫鑫", "让小满操作鑫鑫的手机", "0.1.0")
class ShihaiPhonePlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig = None):
        super().__init__(context)
        cfg = config or {}
        self.base = str(cfg.get("base_url") or "http://127.0.0.1:6191").rstrip("/")
        self.wait = float(cfg.get("wait_seconds") or 45)
        self.owner_qid = str(cfg.get("owner_qid") or "").strip()

    def _is_owner(self, event: AstrMessageEvent) -> bool:
        if not self.owner_qid:
            return True
        return str(event.get_sender_id() or "") == self.owner_qid

    async def _request(self, method: str, path: str, payload: dict | None, timeout: float) -> dict | str:
        try:
            async with aiohttp.ClientSession() as session:
                kwargs = {"timeout": aiohttp.ClientTimeout(total=timeout)}
                if payload is not None:
                    kwargs["json"] = payload
                async with session.request(method, f"{self.base}{path}", **kwargs) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        return f"电脑那边回了 {resp.status}：{text[:200]}"
                    return json.loads(text)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[shihai_phone] {path} 失败: {type(e).__name__} {e}")
            return f"连不上电脑上的指令队列（{type(e).__name__}: {e}）"

    async def _post(self, path: str, payload: dict, timeout: float) -> dict | str:
        return await self._request("POST", path, payload, timeout)

    async def _get(self, path: str, timeout: float) -> dict | str:
        return await self._request("GET", path, None, timeout)

    @filter.llm_tool("phone_control")
    async def phone_control(self, event: AstrMessageEvent,
                            action: str, args: str = "", note: str = ""):
        """在鑫鑫的安卓手机上动手：设闹钟、开应用、点按、滑动、返回、拉通知栏。

    这只手已经接在系统上了，不要说「系统里的钟跟我没有接口 / 我够不着」——
    要设闹钟就直接调本工具，别退回去让他自己拨，也别拿「到点我喊你」顶替。
    · 设闹钟：action="set_alarm"，args="7,30,起床"（小时 0~23，分钟 0~59，备注可省）
    · 开应用：action="open"，args="抖音"
    · 打开网页或 deeplink：action="open_url"，args="https://…" 或 "douyin://…"
    · 点屏幕：action="tap"，args="0.5,0.8"（0~1 比例，左上 0,0，右下 1,1）
    · 看一眼：action="look"（读一次当前界面的控件文字，带可点坐标；不截图、不常开）
    · 别的：swipe / back / home / key(recents|notifications)

    什么时候该 look：点完不确定界面变没变、要找框里写了什么、他问你「现在屏幕上是啥」。
    读回来的每条后面带 @x,y 的，就是可点的位置，直接拿去做 tap 的 args。
    别每步都读（那是常驻读屏，费钱）；一两步关键的地方读一次就够。
    纯视频/图片页读不到文字，这时要看画面得让鑫鑫开「一起看」，别硬读。

    手机没在线时本工具会直接回「手机没来取这条指令」，照原文告诉他，不要说成
    做不到。没回执就是没成，不许当成已经成功。

    Args:
    action(string): tap（点一下）/ long_press（长按）/ swipe（滑动）/ back（返回）/ home（回桌面）/ open（按名字开应用）/ open_url（开 deeplink 或网页）/ set_alarm（设闹钟）/ key（recents 或 notifications）/ look（看一眼当前界面文字）
    args(string): tap 填 "x,y"；long_press 填 "x,y,毫秒"；swipe 填 "x1,y1,x2,y2,毫秒"；open 填应用名如「抖音」；open_url 填完整地址如 douyin:// 或 https://…；set_alarm 填 "小时,分钟,备注" 如 "7,30,起床"；key 填 recents/notifications；back、home、look 留空
    note(string): 一句话说明这步在干嘛（可选，方便排查，如「点开抖音搜索框」）

"""
        spec = _parse_action(action, args)
        if isinstance(spec, str):
            return f"参数没解析成：{spec}"
        data = await self._post("/api/phone/action", {
            "action": (action or "").strip().lower(),
            "args": spec, "note": note, "wait": self.wait,
        }, timeout=self.wait + 12)
        if isinstance(data, str):
            _record((action or "").strip().lower(), spec, False, data)
            return data
        if data.get("status") == "ok":
            detail = data.get('detail') or '完成'
            _record((action or "").strip().lower(), spec, True, detail)
            return f"执行成功：{detail}"
        msg = str(data.get("message") or data.get("detail")
                  or data.get("status") or data)
        _record((action or "").strip().lower(), spec, False, msg)
        return "没成功：" + msg

    @filter.llm_tool("phone_status")
    async def phone_status(self, event: AstrMessageEvent):
        """查一下手机现在能不能被操作：在线吗、有没有积压的指令。

    用户问「手机连上了吗」「你摸得到我手机吗」时调用，不要凭空猜。

"""
        data = await self._get("/api/phone/status", timeout=8)
        if isinstance(data, str):
            return data
        if data.get("phone_online"):
            return (f"手机在线，{data.get('ago', 0)} 秒前刚来拉过指令；"
                    f"队列里还有 {data.get('pending', 0)} 条")
        ago = data.get("ago", -1)
        if isinstance(ago, int) and ago >= 0:
            return f"手机没在拉指令，最后一次是 {ago} 秒前（超过 30 秒就算失联）"
        return "手机从来没来过：要么悬浮球没开，要么 Tailscale 没连"

    # ── 指令通道：不靠模型判断，鑫鑫自己敲一句就能驱动这只手 ──────────────
    # llm_tool 只有模型能调，敲 "/手机状态" 会被当成未知指令；
    # 这里补两个真指令，便于他自己验收，也免得她说「没这个工具」。
    @filter.command("手机状态")
    async def cmd_phone_status(self, event: AstrMessageEvent):
        if not self._is_owner(event):
            yield event.plain_result("这个只有鑫鑫能问。")
            return
        yield event.plain_result(await self.phone_status(event))

    @filter.command("手机")
    async def cmd_phone(self, event: AstrMessageEvent):
        if not self._is_owner(event):
            yield event.plain_result("这个只有鑫鑫能按。")
            return
        raw = str(event.message_str or "")
        for lead in ("/手机", "手机"):
            if raw.startswith(lead):
                raw = raw[len(lead):]
                break
        parts = raw.strip().split(None, 1)
        if not parts:
            yield event.plain_result(
                "用法：/手机 动作 [参数]\n"
                "动作：点 x,y ｜ 长按 x,y[,毫秒] ｜ 滑 x1,y1,x2,y2[,毫秒] ｜ 返回 ｜ 主页 ｜ "
                "最近 ｜ 通知 ｜ 开 应用名 ｜ 链接 deeplink ｜ 闹钟 小时,分钟[,备注] ｜ 看一眼")
            return
        action = parts[0]
        arg_text = parts[1] if len(parts) > 1 else ""
        if action in ("状态", "status"):
            yield event.plain_result(await self.phone_status(event))
            return
        aliases = {"点": "tap", "点击": "tap", "长按": "long_press", "滑": "swipe",
                   "滑动": "swipe", "返回": "back", "主页": "home", "桌面": "home",
                   "最近": "key", "通知": "key", "开": "open", "打开": "open",
                   "链接": "open_url", "闹钟": "set_alarm",
                   "看一眼": "look", "看": "look", "看屏": "look"}
        action = aliases.get(action, action)
        if action == "key" and arg_text:
            arg_text = {"最近": "recents", "通知": "notifications"}.get(arg_text, arg_text)
        elif action == "key":
            arg_text = "recents"
        yield event.plain_result(await self.phone_control(event, action, arg_text, ""))

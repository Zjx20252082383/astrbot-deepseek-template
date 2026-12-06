# -*- coding: utf-8 -*-
"""群发与出口三修（GROUP_MSG_V2 / STAMP_STRIP_V1）。

问题（2026-11-21 12:20-12:26，截图与日志）：
1. 她要去场景2，却两次填成「场景1」，还把真名「（家人B）」「（家人A）」发进了场景1队员群；
2. 12:22:46 发了场景1 后，12:23:35 想去场景2 被全局冷却拦住 → 她以为"发不了"；
3. 12:25:36 自动语音开头带出上下文时间戳「〔11-21 12:25〕」。

修法：
- 目的地严格解析（场景1/2/3、1/2/3、十位群号、群名全称），去掉模糊匹配；
- 冷却改成「按群独立」，30 秒；
- 群消息出现真名直接拒发；
- 出口（文本 + 语音 + 自动语音）统一剥掉〔月-日 时:分〕。
"""
from pathlib import Path
import shutil
import time
import py_compile

PLUG = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior")
TS = time.strftime("%Y%m%d_%H%M%S")

# ============ 1. main.py：常量 + send_group_msg ============
MAIN = PLUG / "main.py"
src = MAIN.read_text(encoding="utf-8")
if "GROUP_MSG_V2" in src:
    print("main.py 已打过 GROUP_MSG_V2")
else:
    shutil.copy2(MAIN, MAIN.with_name(MAIN.name + "_bak_gmsg_" + TS))

    old_cool = "GROUP_MSG_COOLDOWN_S = 90"
    new_cool = ("# 按群独立计时，30 秒：12:22 发过场景1 后，12:23 想去场景2 不该被拦。\n"
                "    GROUP_MSG_COOLDOWN_S = 30  # GROUP_MSG_V2")
    assert old_cool in src, "冷却常量没找到"
    src = src.replace(old_cool, new_cool, 1)

    OLD_BODY = '''        text = (text or "").strip()
        if not text:
            return "要说什么？"
        if len(text) > 300:
            text = text[:300]
        g = (group or "").strip()
        gid = ""
        if g in self.GROUP_MSG_WHITELIST:
            gid = g
        else:
            for k, v in self.GROUP_MSG_WHITELIST.items():
                if g and (g == v or g in v or v in g or ("场景" in g and g[-1:] in v)):
                    gid = k
                    break
        if not gid:
            return ("只能发到「软创赛实验场景1/2/3」这三个群，"
                    f"「{g or '空'}」不在名单里。")
        state = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                 / "shihai" / "group_msg_state.json")
        try:
            last = float(json.loads(state.read_text(encoding="utf-8")).get("last_ts", 0))
        except Exception:  # noqa: BLE001
            last = 0.0
        now_ts = datetime.now().timestamp()
        if last and now_ts - last < self.GROUP_MSG_COOLDOWN_S:
            left = int(self.GROUP_MSG_COOLDOWN_S - (now_ts - last))
            return f"刚发过一条，{left} 秒后再说，别连着刷。"
        bot = getattr(event, "bot", None)
        if bot is None or not hasattr(bot, "call_action"):
            return "这个环境下拿不到发群消息的通道（适配器不支持 call_action）。"
        try:
            await bot.call_action("send_group_msg", group_id=gid, message=text)
        except Exception as e:  # noqa: BLE001
            return f"发群消息失败了：{type(e).__name__}: {e}"
        try:
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps({"last_ts": now_ts, "gid": gid}, ensure_ascii=False),
                             encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        return f"发到「{self.GROUP_MSG_WHITELIST[gid]}」了。"'''

    NEW_BODY = '''        from .dafeiyu_core import sanitize_meta_lines
        text = sanitize_meta_lines((text or "").strip())
        if not text:
            return "要说什么？"
        if len(text) > 300:
            text = text[:300]
        # 群消息里不许出现真名：12:22 那条把「（家人B）」「（家人A）」直接发进了场景1的队员群。
        # 拦的不是"姐姐弟弟"这种关系词（群里就是他们本人），是具体姓名。
        _BAN_NAMES = ("（本人）", "（家人A）", "（家人B）", "燏", "Echo")
        if any(n in text for n in _BAN_NAMES):
            return "群消息里别写真名，换一句只说给大家听的话再发。"
        # 目的地严格解析：场景1/2/3、1/2/3、十位群号、群名全称。
        # 原来的模糊匹配（g[-1:] in v）会让填错也"发成功"，她 12:24 两次都填了场景1。
        raw = re.sub(r"\\s+", "", str(group or ""))
        gid = ""
        _SCENE = {"1": "900000002", "2": "900000001", "3": "900000003"}
        if raw in self.GROUP_MSG_WHITELIST:
            gid = raw
        else:
            d = re.sub(r"\\D", "", raw)
            if d in _SCENE and len(d) <= 2:
                gid = _SCENE[d]
            else:
                for k, v in self.GROUP_MSG_WHITELIST.items():
                    if raw and (raw == v or v in raw):
                        gid = k
                        break
        if not gid:
            return ("只能发到「软创赛实验场景1/2/3」这三个群，"
                    f"「{group or '空'}」不在名单里。")
        # 冷却按群算：12:23 她要去场景2，却被 12:22 发场景1 的记录拦住，
        # 于是以为"发不了"，转头又往场景1发——错就是这么叠起来的。
        state = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                 / "shihai" / "group_msg_state.json")
        try:
            data = json.loads(state.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
        last = float(((data.get("by_group") or {}).get(gid)) or 0)
        now_ts = datetime.now().timestamp()
        if last and now_ts - last < self.GROUP_MSG_COOLDOWN_S:
            left = int(self.GROUP_MSG_COOLDOWN_S - (now_ts - last))
            return f"这个群刚发过，{left} 秒后再说；另外两个群不受影响。"
        bot = getattr(event, "bot", None)
        if bot is None or not hasattr(bot, "call_action"):
            return "这个环境下拿不到发群消息的通道（适配器不支持 call_action）。"
        try:
            await bot.call_action("send_group_msg", group_id=gid, message=text)
        except Exception as e:  # noqa: BLE001
            return f"发群消息失败了：{type(e).__name__}: {e}"
        try:
            byg = dict(data.get("by_group") or {})
            byg[gid] = now_ts
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps({"by_group": byg}, ensure_ascii=False),
                             encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        return f"发到「{self.GROUP_MSG_WHITELIST[gid]}」了。"'''

    assert OLD_BODY in src, "send_group_msg 主体没找到"
    src = src.replace(OLD_BODY, NEW_BODY, 1)
    MAIN.write_text(src, encoding="utf-8", newline="\n")
    py_compile.compile(str(MAIN), doraise=True)
    print("main.py 改完，语法通过")

# ============ 2. dafeiyu_core.py：时间戳剥离 + 自动语音 ============
CORE = PLUG / "dafeiyu_core.py"
csrc = CORE.read_text(encoding="utf-8")
if "STAMP_STRIP_V1" in csrc:
    print("dafeiyu_core.py 已打过 STAMP_STRIP_V1")
else:
    shutil.copy2(CORE, CORE.with_name(CORE.name + "_bak_stamp_" + TS))

    OLD_SAN = '''    text = text.replace("[Conversa主动发起对话]", "")'''
    NEW_SAN = '''    text = text.replace("[Conversa主动发起对话]", "")
    # 2026-11-21：上下文里每条消息开头的〔月-日 时:分〕是给模型算间隔用的，
    # 不是话。她 12:25 的语音开头就带了「〔11-21 12:25〕」，12:24 还单独发过一条只有时间戳。
    text = re.sub(r"(?m)^[ \\t]*〔\\d{1,2}-\\d{1,2} \\d{1,2}:\\d{1,2}〕[ \\t]*", "", text)
    text = re.sub(r"〔\\d{1,2}-\\d{1,2} \\d{1,2}:\\d{1,2}〕", "", text)  # STAMP_STRIP_V1'''
    assert OLD_SAN in csrc, "sanitize 锚点没找到"
    csrc = csrc.replace(OLD_SAN, NEW_SAN, 1)

    OLD_V = '''            text = sanitize_meta_lines(text) or text'''
    NEW_V = '''            text = sanitize_meta_lines(text)
            if not text.strip():
                return "这话里只有个时间戳，没有内容，我不发。"'''
    assert OLD_V in csrc, "send_voice 锚点没找到"
    csrc = csrc.replace(OLD_V, NEW_V, 1)

    OLD_AV = '''        first = chain[0] if chain else None
        if len(chain) != 1 or not isinstance(first, Plain) or not first.text or len(first.text) > self._AUTO_VOICE_MAXLEN:
            return'''
    NEW_AV = '''        first = chain[0] if chain else None
        if len(chain) != 1 or not isinstance(first, Plain) or not first.text or len(first.text) > self._AUTO_VOICE_MAXLEN:
            return
        # 自动语音那条没走清洗，时间戳会原样念出来（12:25:36 就是）
        first.text = sanitize_meta_lines(first.text)'''
    assert OLD_AV in csrc, "自动语音锚点没找到"
    csrc = csrc.replace(OLD_AV, NEW_AV, 1)

    CORE.write_text(csrc, encoding="utf-8", newline="\n")
    py_compile.compile(str(CORE), doraise=True)
    print("dafeiyu_core.py 改完，语法通过")

# ---------- 自检 ----------
m2 = MAIN.read_text(encoding="utf-8")
c2 = CORE.read_text(encoding="utf-8")
print("GROUP_MSG_V2:", "GROUP_MSG_V2" in m2)
print("cooldown 30:", "GROUP_MSG_COOLDOWN_S = 30" in m2)
print("旧模糊匹配已移除:", "g[-1:] in v" not in m2)
print("真名拦截:", "_BAN_NAMES" in m2)
print("STAMP_STRIP_V1:", "STAMP_STRIP_V1" in c2)
print("自动语音清洗:", "first.text = sanitize_meta_lines(first.text)" in c2)

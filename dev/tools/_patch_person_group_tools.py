# -*- coding: utf-8 -*-
"""PERSON_AND_GROUP_TOOLS：新增 remember_person 与 send_group_msg 两个工具。

1) 她自己在对话里把鑫鑫介绍的人记下来（只认鑫鑫本人私聊，群里一律不记）
2) 她能往三个固定群里发一句话（白名单 + 90 秒冷却）
另外把两个工具名加进 tool_retriever 常驻名单，否则会被裁掉。
"""
import io
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
PLUG = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
MAIN = PLUG / "main.py"
CORE = PLUG / "dafeiyu_core.py"
TRIEVE = PLUG / "modules" / "tool_retriever.py"
PERSONA = ROOT / "data" / "config" / "shihai_persona.local.json"
MARK = "PERSON_AND_GROUP_TOOLS"

fails = []
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

# ---------------- 1) dafeiyu_core：基线 + 学习层合并 -------------
MERGE_FN = '''

def merge_known_people(base: dict | None) -> dict:
    """配置基线 + 她自己在对话里加的人（known_people_learned.json）。

    2026-11-21：鑫鑫说“我给她介绍人，让她自己加”。基线走配置，新增走学习层，
    两边不混写——手改配置不会把她自己记的人冲掉，她记错了也能单独删。"""
    out: dict = {}
    for q, v in dict(base or {}).items():
        if isinstance(v, (list, tuple)) and len(v) >= 2:
            out[str(q)] = [str(v[0]), str(v[1])]
    try:
        path = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                / "shihai" / "known_people_learned.json")
        learned = json.loads(path.read_text(encoding="utf-8"))
        for q, v in dict(learned or {}).items():
            if isinstance(v, (list, tuple)) and len(v) >= 2 and str(v[0]).strip():
                out[str(q)] = [str(v[0]), str(v[1])]
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001 - 学习层坏了不影响基线
        logger.warning("[known-people] 学习层读取失败：%s", e)
    return out


'''

text = CORE.read_text(encoding="utf-8")
if MARK in text:
    print("[skip] dafeiyu_core 已打过补丁")
else:
    anchor = "class DafeiyuCoreMixin:"
    if text.count(anchor) != 1:
        fails.append("core 类锚点不唯一")
    else:
        text = text.replace(anchor, MERGE_FN.lstrip("\n") + "\n" + anchor)
        old_call = "                known_people=cfg.get(\"known_people\") or {},"
        new_call = "                known_people=merge_known_people(cfg.get(\"known_people\") or {}),"
        if text.count(old_call) != 1:
            fails.append("core configure_identity 调用锚点不唯一")
        else:
            text = text.replace(old_call, new_call)
            shutil.copy2(CORE, CORE.with_name(f"dafeiyu_core.py_bak_tools_{stamp}"))
            CORE.write_text(text, encoding="utf-8")
            print("[ok] dafeiyu_core 学习层合并已加")

# ---------------- 2) main.py：两个工具 -------------
TOOLS = '''    # ---------------------------- 2026-11-21 她自己记人 / 她自己去群里说话
    GROUP_MSG_WHITELIST = {
        "900000002": "软创赛实验场景1",
        "900000001": "软创赛实验场景2",
        "900000003": "软创赛实验场景3",
    }
    GROUP_MSG_COOLDOWN_S = 90

    def _learned_people_file(self) -> Path:
        return (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                / "shihai" / "known_people_learned.json")

    def _reload_identity(self) -> None:
        """写完人后热更新内存里的熟人表，不用重启也认识。"""
        from .dafeiyu_core import configure_identity, merge_known_people
        cfg = getattr(self, "config", None) or {}
        try:
            configure_identity(
                owner_qid=cfg.get("owner_qid", ""),
                self_qid=cfg.get("bot_qid", ""),
                known_people=merge_known_people(cfg.get("known_people") or {}),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("[known-people] 热更新失败：%s", e)

    @filter.llm_tool("remember_person")
    async def remember_person(self, event: AstrMessageEvent, name: str = "",
                              relation: str = "", who: str = ""):
        """鑫鑫介绍一个人时，把“这个人叫什么、是鑫鑫的谁”记下来。

        只在鑫鑫本人私聊时有效；群里说的一律不记（否则群里任何人自称是谁都能被记）。
        不传 who 就记当前说话人的号——所以最好的时机是对方在场、你指着他说的时候。
        记完必须回一句“记住了：X＝Y”，让鑫鑫一眼看出记错没。

        Args:
            name(string): 这个人叫什么，比如 Echo、燏
            relation(string): 跟鑫鑫的关系，比如 双胞胎弟弟、姐姐、大学同学
            who(string): 可留空。要记的人不在场时，填他的 QQ 号
        """
        owner = str(getattr(self, "owner_qid", "") or "")
        try:
            sender = str(event.get_sender_id() or "")
        except Exception:  # noqa: BLE001
            sender = ""
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        if "Group" in origin:
            return "群里不记人。要记的话，你来私聊跟我说一句就行。"
        if not owner or sender != owner:
            return "这个只有鑫鑫本人在私聊里说才算数，别人说的我不记。"
        name = (name or "").strip()
        relation = (relation or "").strip()
        if not name or not relation:
            return "得知道两件事：他叫什么、他是你的谁（比如「Echo」「双胞胎弟弟」）。"
        qid = (who or "").strip() or sender
        if not re.fullmatch(r"\d{5,12}", qid):
            return f"「{qid}」不像 QQ 号。要记的人不在场的话，给我 5-12 位号码。"
        path = self._learned_people_file()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            if not isinstance(data, dict):
                data = {}
        except Exception:  # noqa: BLE001
            data = {}
        old = data.get(qid)
        data[qid] = [name, relation]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            return f"写不进去：{type(e).__name__}: {e}"
        self._reload_identity()
        if old and list(old)[:2] != [name, relation]:
            return f"改过来了：{name}＝{relation}（原来记的是 {old[0]}＝{old[1]}）。"
        return f"记住了：{name}＝{relation}。"

    @filter.llm_tool("send_group_msg")
    async def send_group_msg(self, event: AstrMessageEvent, group: str = "",
                             text: str = ""):
        """往你也在的那三个群里发一句话（名单外一律不发）。

        什么时候用：想主动去群里冒个泡、接一句群里刚才的话，或者鑫鑫让你去说一声。
        名单之外的群不归你管，别去。

        Args:
            group(string): 场景1 / 场景2 / 场景3，或直接填十位群号
            text(string): 要说的话，一两句，别像发公告
        """
        text = (text or "").strip()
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
        return f"发到「{self.GROUP_MSG_WHITELIST[gid]}」了。"

'''

text = MAIN.read_text(encoding="utf-8")
if MARK in text:
    print("[skip] main.py 已打过补丁")
else:
    anchor = '    @filter.llm_tool("recall_transcript")'
    if text.count(anchor) != 1:
        fails.append("main 插入点不唯一")
    else:
        text = text.replace(anchor, TOOLS + "# " + MARK + " 以上两个工具\n" + anchor)
        shutil.copy2(MAIN, MAIN.with_name(f"main.py_bak_tools_{stamp}"))
        MAIN.write_text(text, encoding="utf-8")
        print("[ok] main.py 两个工具已插入")

# ---------------- 3) tool_retriever 常驻名单 -------------
text = TRIEVE.read_text(encoding="utf-8")
if "\"remember_person\"" in text:
    print("[skip] 名单已有")
else:
    anchor = '    "send_message_to_user",'
    if text.count(anchor) != 1:
        fails.append("名单锚点不唯一")
    else:
        text = text.replace(anchor, anchor + '\n    "send_group_msg",           # 2026-11-21 她自己能去群里说话\n    "remember_person",           # 2026-11-21 介绍人时她自己记')
        shutil.copy2(TRIEVE, TRIEVE.with_name(f"tool_retriever.py_bak_tools_{stamp}"))
        TRIEVE.write_text(text, encoding="utf-8")
        print("[ok] 常驻名单已加两项")

# ---------------- 4) 人设追加一句 -------------
if not PERSONA.exists():
    fails.append(f"人设文件不存在：{PERSONA}")
else:
    raw = io.open(PERSONA, encoding="utf-8-sig").read()
    obj = json.loads(raw)
    base = str(obj.get("persona_base") or "")
    line = ("鑫鑫介绍谁的时候（比如「这是我姐」「这是 Echo，我弟弟」），"
            "你调 remember_person 把这个号叫什么、是他的谁记下来，"
            "然后回一句「记住了：X＝Y」。别只应一声就过去。")
    if line in base:
        print("[skip] 人设已有这句")
    else:
        shutil.copy2(PERSONA, PERSONA.with_name(f"shihai_persona.local.json_bak_{stamp}"))
        obj["persona_base"] = (base.rstrip() + "\n\n" + line).strip()
        io.open(PERSONA, "w", encoding="utf-8-sig").write(
            json.dumps(obj, ensure_ascii=False, indent=2))
        print("[ok] 人设已追加一句")

if fails:
    print("[fail]")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("[done]")

"""SBP 接线补丁 D5+D6（只落文件，不重启）。

改动点：
1. 顶部引入 SBP 模块（注册表 / 解析 / 闸门）
2. _group_label 优先读注册表（真名），旧缓存降为兜底
3. send_group_msg 的 docstring 去掉硬编码群名表
4. send_group_msg 主体：单义寻址 → 受话人闸门 → 动态真名黑名单 → 审计流
5. 冷却文案改成点名当前群，不再写死"场景1、场景3"

纪律：每处替换必须恰好命中一次，否则整体不落盘。
"""

import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGET = os.path.join(ROOT, "data", "plugins", "astrbot_plugin_shihai_behavior", "main.py")
BAK = TARGET + ".bak_sbp_d5d6_" + "20261121_1430"

IMPORTS = '''# SBP_D5：场景注册表与纯函数模块（第 5/7/8 章）
from .scene_registry import load_registry, new_registry, render_label  # noqa: E402
from .scene_registry import render_list as sbp_render_list, resolve as sbp_resolve  # noqa: E402
from .audience_gate import gate as sbp_gate  # noqa: E402

'''

R_LABEL_OLD = '''        g = str(gid or "")
        name = (self._load_group_names().get(g)
                or (getattr(self, "GROUP_MSG_WHITELIST", {}) or {}).get(g, ""))
        return f"{name}（{g}）" if name else g'''

R_LABEL_NEW = '''        g = str(gid or "")
        # SBP_D5：优先读场景注册表（真名的来源），旧缓存与白名单降为兜底
        try:
            R = self._sbp_registry()
            S = (R.get("scenes") or {}).get(g)
            if S and S.get("name"):
                return render_label(R, g)
        except Exception:  # noqa: BLE001
            pass
        name = (self._load_group_names().get(g)
                or (getattr(self, "GROUP_MSG_WHITELIST", {}) or {}).get(g, ""))
        return f"{name}（{g}）" if name else g'''

DOC_OLD = '''        三个群的群名和群号（界面上显示的是群名，你上下文里记到的是群号，对不上就照这张表查）：
        软创赛实验场景1 = 900000002，队员群，只有和鑫鑫一起做软创赛的队友，不谈家事、不叫别人名字；
        软创赛实验场景2 = 900000001，家里人，鑫鑫的姐姐和弟弟 Echo 在，他们不参与软创赛，别提比赛；
        软创赛实验场景3 = 900000003，第三个实验群，成员没说明，只说场面话。
        什么时候用：想主动去群里冒个泡、接一句群里刚才的话，或者鑫鑫让你去说一声。
        名单之外的群不归你管，别去。拿不准该发哪个群，就先问鑫鑫，不要猜。

        Args:
            group(string): 群名或群号，照抄就行：软创赛实验场景1 / 软创赛实验场景2 / 场景3，或者对应的 900000002 / 900000001 / 900000003。'''

DOC_NEW = '''        不知道群名和群号，就先调 list_my_groups 看一眼，照那边的名字原样抄，不要凭印象写。
        只能发你确实在的群；名单之外的群不归你管，别去。拿不准就先把清单摆给鑫鑫看。

        Args:
            group(string): 群名（照上下文里那个名字原样抄）或者群号。'''

BODY_OLD = '''        from .dafeiyu_core import sanitize_meta_lines
        text = sanitize_meta_lines((text or "").strip())
        if not text:
            return "内容是空的，没发。"
        # GROUP_MSG_V5：听众闸。先问一句"这话是说给谁听的"再发。
        if self._PRIVATE_AUDIENCE_RE.search(text):
            return ("这句是跟鑫鑫说的话，不是给群里的人听的——里面是对着他一个人讲的口吻。"
                    "要回他就在私聊里直接说，别用这个工具往群里转；"
                    "真要在群里公开说，换成对着大家的一句。")
        if not text:
            return "要说什么？"
        if len(text) > 300:
            text = text[:300]
        # 群消息里不许出现真名：12:22 那条把「（家人B）」「（家人A）」直接发进了场景1的队员群。
        # 拦的不是"姐姐弟弟"这种关系词（群里就是他们本人），是具体姓名。
        _BAN_NAMES = ("（本人）", "（家人A）", "（家人B）", "燏", "Echo")
        if any(n in text for n in _BAN_NAMES):
            return "群消息里别写真名，换一句只说给大家听的话再发。"
        # 目的地只认十位群号（GROUP_MSG_V6）。编号、群名、语义标签一律不猜。
        gid, _gerr = resolve_group_target(
            group, self.GROUP_MSG_WHITELIST, self._load_group_names())
        if not gid:
            return _gerr'''

BODY_NEW = '''        from .dafeiyu_core import sanitize_meta_lines
        text = sanitize_meta_lines((text or "").strip())
        if not text:
            return "内容是空的，没发。"
        if len(text) > 300:
            text = text[:300]

        # SBP_D6：先定目的地，再判内容。查表失败就弃权并贴清单，不猜（I5）。
        R = self._sbp_registry()
        _res = sbp_resolve(group, R)
        if not _res.get("ok"):
            self._sbp_audit(group, None, None, False, _res.get("reason"))
            return sbp_render_list(R)
        gid = _res["id"]
        _size = int(((R.get("scenes") or {}).get(gid) or {}).get("size") or 0)

        # SBP_D6：受话人闸门（I6），替掉旧的单条正则。
        _gate = sbp_gate(text, "group", _size)
        if not _gate.get("ok"):
            self._sbp_audit(group, gid, _res.get("name"), False, _gate.get("code"))
            return _gate.get("hint") or "这句不适合发群里。"

        # 真名黑名单：安全常量 + 人物册里确认过的名字；群昵称本身是公开的，不拦。
        _hit = [n for n in self._sbp_ban_names() if n and n in text]
        if _hit:
            self._sbp_audit(group, gid, _res.get("name"), False, "name-leak")
            return "群消息里别写真名，换一句只说给大家听的话再发。"'''

COOL_OLD = '''            return (f"「{self.GROUP_MSG_WHITELIST[gid]}」刚发过，{left} 秒后再说；"
                    f"另外两个群（场景1、场景3）不受影响。")'''

COOL_NEW = '''            return (f"「{render_label(R, gid)}」刚发过，{left} 秒后再说；"
                    f"别的群不受影响，那边想发直接发。")'''

RET_OLD = '''        return f"发到「{self._group_label(gid)}」了。"'''

RET_NEW = '''        self._sbp_audit(group, gid, _res.get("name"), True, None, _res.get("via"))
        return f"发到「{self._group_label(gid)}」了。"'''

METHODS = '''    def _sbp_registry(self):
        """SBP_D5：场景注册表，按 mtime 缓存，改了就重读。"""
        try:
            p = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                 / "shihai" / "group_scenes.json")
            m = p.stat().st_mtime if p.exists() else 0
            cache = getattr(self, "_sbp_cache", None)
            if cache and cache[0] == m:
                return cache[1]
            R = load_registry(str(p))
            self._sbp_cache = (m, R)
            return R
        except Exception as e:  # noqa: BLE001
            logger.warning("[sbp] 注册表读取失败：%s", e)
            return new_registry()

    def _sbp_audit(self, raw, gid, name, ok, reason=None, via=None):
        """SBP_D6：出口审计。不记明文，只记出处与结果。"""
        try:
            p = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                 / "shihai" / "group_audit.jsonl")
            p.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                "raw": str(raw or "")[:40],
                "via": via,
                "id": gid,
                "name": name,
                "verified_by": "roster-lookup" if gid else "unverified",
                "ok": bool(ok),
                "reason": reason,
            }
            with open(p, "a", encoding="utf-8", newline="\\n") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\\n")
        except Exception:  # noqa: BLE001
            pass

    def _sbp_ban_names(self):
        """SBP_D6：群发禁用名单。安全常量打底，人物册追认真名；群昵称算公开，不拦。"""
        base = list(getattr(self, "SBP_BAN_SEED", ("（本人）", "（家人A）", "（家人B）")))
        try:
            p = (Path(__file__).resolve().parents[3] / "data" / "plugin_data"
                 / "shihai" / "known_people_learned.json")
            P = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            nick = set()
            for S in (self._sbp_registry().get("scenes") or {}).values():
                for v in (S.get("member_names") or {}).values():
                    nick.add(str(v))
            for _qid, v in (P or {}).items():
                if isinstance(v, dict):
                    for n in (v.get("names") or []):
                        if n and n not in nick:
                            base.append(n)
        except Exception:  # noqa: BLE001
            pass
        return [n for n in base if n]

'''


def replace_once(src, old, new, tag):
    n = src.count(old)
    if n != 1:
        print("  ABORT %s：命中 %d 次（要求 1）" % (tag, n))
        sys.exit(1)
    print("  ok   %s" % tag)
    return src.replace(old, new, 1)


def main():
    with open(TARGET, "r", encoding="utf-8") as f:
        src = f.read()
    print("原文件 %d 字节" % len(src))

    anchor = "# GROUP_MSG_V6：群目标只认十位群号。"
    src = replace_once(src, anchor, IMPORTS + anchor, "引入 SBP 模块")
    src = replace_once(src, R_LABEL_OLD, R_LABEL_NEW, "_group_label 读注册表")
    src = replace_once(src, DOC_OLD, DOC_NEW, "docstring 去硬编码群名")
    src = replace_once(src, BODY_OLD, BODY_NEW, "send_group_msg 主体")
    src = replace_once(src, COOL_OLD, COOL_NEW, "冷却文案")
    src = replace_once(src, RET_OLD, RET_NEW, "成功回执前写审计")
    src = replace_once(src, "    def _group_label(self, gid) -> str:",
                      METHODS + "    def _group_label(self, gid) -> str:", "新增三个方法")

    shutil.copy2(TARGET, BAK)
    if os.path.getsize(BAK) != os.path.getsize(TARGET):
        print("ABORT 备份大小不符")
        sys.exit(1)

    tmp = TARGET + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    import py_compile
    try:
        py_compile.compile(tmp, doraise=True)
    except Exception as e:
        print("ABORT 语法检查失败：%s" % e)
        os.remove(tmp)
        sys.exit(1)
    os.replace(tmp, TARGET)
    print("已落盘 %d 字节，备份 %s" % (os.path.getsize(TARGET), os.path.basename(BAK)))
    print("标记：SBP_D5 / SBP_D6")


if __name__ == "__main__":
    main()

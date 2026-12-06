"""补丁：旧编号就地纠正 + 同参数去重 + 探针挂到 pinned 分支（第二轮，锚点修过）。"""

import io
import py_compile
import shutil
import time

PLUG = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
        r"\astrbot_plugin_shihai_behavior")
MAIN = PLUG + r"\main.py"
TB = PLUG + r"\modules\toolbox.py"
TS = time.strftime("%Y%m%d_%H%M")

OLD_IMP = "from .modules import privacy_gate as privacy_mod"
NEW_IMP = ("from .modules import privacy_gate as privacy_mod\n"
           "from .modules import nav_guard as nav_mod")

OLD_DOC = '''        """看你所在的群：群名、群号、多少人。填 scene 就只看那一个群，并列出成员和关系。
        拿不准该发哪个群、或要判断"这话当着谁的面能说"时先调这个，别猜。

        Args:'''

NEW_DOC = '''        """看你所在的群：群名、群号、多少人。填 scene 就只看那一个群，并列出成员和关系。
        拿不准该发哪个群、或要判断"这话当着谁的面能说"时先调这个。

        规矩：群名只照返回的原文抄，或者用群号。
        「场景1/场景2/场景3」这类编号已经作废，别再拿它当参数一个个试——
        一轮里反复换编号去猜，既慢，又多付几次上下文的钱。

        Args:'''

OLD_HEAD = '''        sc = str(scene or "").strip()
        if sc:
            return self._roster_of(sc)'''

NEW_HEAD = '''        sc = str(scene or "").strip()
        # 同参数重复调用：这一轮已经给过，就不再吐一遍（省上下文，不是省礼貌）
        if nav_mod.repeat_args(event, keyword, sc):
            return nav_mod.REPEAT_HINT
        if sc:
            return self._roster_of(sc)'''

OLD_ROSTER_TAIL = '''        out.append("（这些只在这一次回答里用得上，不用背下来。）")
        return "\\n".join(out)'''

NEW_ROSTER_TAIL = '''        out.append("（这些只在这一次回答里用得上，不用背下来。）")
        # 用了作废编号：答案照给，但顺手把正确名字塞进去，下一轮她就不会再猜
        _t = nav_mod.teach(nav_mod.stale_number(scene), res.get("name") or "")
        if _t:
            out.insert(0, _t)
        return "\\n".join(out)'''

OLD_SEND_RET = '''        self._sbp_audit(group, gid, _res.get("name"), True, None, _res.get("via"))
        return f"发到「{self._group_label(gid)}」了。"'''

NEW_SEND_RET = '''        self._sbp_audit(group, gid, _res.get("name"), True, None, _res.get("via"))
        _t = nav_mod.teach(nav_mod.stale_number(group), _res.get("name") or "")
        return f"发到「{self._group_label(gid)}」了。{_t}"'''

src = io.open(MAIN, encoding="utf-8").read()
for old in (OLD_IMP, OLD_DOC, OLD_HEAD, OLD_ROSTER_TAIL, OLD_SEND_RET):
    assert src.count(old) == 1, "锚点异常 %d 次：%r" % (src.count(old), old[:34])
src = (src.replace(OLD_IMP, NEW_IMP)
          .replace(OLD_DOC, NEW_DOC)
          .replace(OLD_HEAD, NEW_HEAD)
          .replace(OLD_ROSTER_TAIL, NEW_ROSTER_TAIL)
          .replace(OLD_SEND_RET, NEW_SEND_RET))
shutil.copy2(MAIN, MAIN + ".bak_navguard_%s" % TS)
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(MAIN, doraise=True)
print("OK main.py：旧编号纠正 + 同参数去重，编译通过")

OLD_PIN_END = '''                    _book_p[_sid_p] = _now_p
                except Exception:  # noqa: BLE001
                    pass
                return'''

NEW_PIN_END = '''                    _book_p[_sid_p] = _now_p
                except Exception:  # noqa: BLE001
                    pass
                # 探针：pinned 提前 return，原来只在 active 里打的 cache-probe /
                # sysdump 在这里补一份，否则固定集上线后看不见前缀稳不稳。
                self._emit_probe(req, ts, tools, chars - saved)
                return'''

HELPER = '''    def _emit_probe(self, req, ts, tools, now_chars: int) -> None:
        """打一条 [cache-probe]，并给每个新 sysh 落一份 system 全文。

        两条路径共用；只读，只在变化时写盘。
        """
        try:
            import hashlib as _hl
            _sys_now = str(getattr(req, "system_prompt", "") or "")
            _tj = json.dumps(
                [{"n": getattr(t, "name", ""),
                  "d": str(getattr(t, "description", "") or ""),
                  "p": getattr(t, "parameters", {}) or {}}
                 for t in getattr(ts, "tools", [])],
                ensure_ascii=False, sort_keys=True, default=str)
            _cx = getattr(req, "contexts", None) or []
            _cx_head = json.dumps(_cx[:3], ensure_ascii=False,
                                  sort_keys=True, default=str)
            _sysh = _hl.md5(_sys_now.encode()).hexdigest()[:10]
            logger.info("[cache-probe] sysh=%s syslen=%d toolsh=%s tooln=%d "
                        "ctxheadh=%s ctxn=%d schema=%d",
                        _sysh, len(_sys_now),
                        _hl.md5(_tj.encode()).hexdigest()[:10],
                        len(getattr(ts, "tools", []) or []),
                        _hl.md5(_cx_head.encode()).hexdigest()[:10],
                        len(_cx), now_chars)
            _seen = getattr(self, "_sys_dumped", None)
            if _seen is None:
                _seen = set()
                self._sys_dumped = _seen
            if _sysh not in _seen and len(_seen) < 40:
                from astrbot.core.utils.astrbot_path import (
                    get_astrbot_plugin_data_path as _gp)
                import pathlib as _pl
                _dir = _pl.Path(_gp()) / "shihai" / "sys_dump"
                _dir.mkdir(parents=True, exist_ok=True)
                _f = _dir / ("%s_%04d.txt" % (_sysh, len(_sys_now)))
                _f.write_text(_sys_now, encoding="utf-8")
                _seen.add(_sysh)
                logger.info("[sysdump] 已落 %s（%d 字符）", _f.name, len(_sys_now))
        except Exception as _e:  # noqa: BLE001
            logger.warning("[sysdump] 探针失败：%s", _e)

'''

tb = io.open(TB, encoding="utf-8").read()
assert tb.count(OLD_PIN_END) == 1, "pinned 尾部锚点异常"
assert "_emit_probe" not in tb, "已经加过探针"
anchor = "    def _toolrag_mode(self) -> str:"
assert tb.count(anchor) == 1
tb = tb.replace(OLD_PIN_END, NEW_PIN_END).replace(anchor, HELPER + anchor, 1)
shutil.copy2(TB, TB[:-3] + ".bak_probe_%s" % TS)
io.open(TB, "w", encoding="utf-8", newline="\n").write(tb)
py_compile.compile(TB, doraise=True)
print("OK toolbox.py：pinned 分支已挂探针，编译通过")

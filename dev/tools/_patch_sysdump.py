"""sysh 变化落盘：system 一变就把全文存一份，供事后 diff 定位那几百字符。"""

import io
import py_compile
import shutil
import time

TB = (r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins"
      r"\astrbot_plugin_shihai_behavior\modules\toolbox.py")
TS = time.strftime("%Y%m%d_%H%M")

OLD = '''                    logger.info("[cache-probe] sysh=%s syslen=%d toolsh=%s tooln=%d "
                                "ctxheadh=%s ctxn=%d",
                                _hl.md5(_sys_now.encode()).hexdigest()[:10],
                                len(_sys_now),
                                _hl.md5(_tj.encode()).hexdigest()[:10],
                                len(getattr(ts, "tools", []) or []),
                                _hl.md5(_cx_head.encode()).hexdigest()[:10],
                                len(_cx))'''

NEW = '''                    _sysh = _hl.md5(_sys_now.encode()).hexdigest()[:10]
                    logger.info("[cache-probe] sysh=%s syslen=%d toolsh=%s tooln=%d "
                                "ctxheadh=%s ctxn=%d",
                                _sysh, len(_sys_now),
                                _hl.md5(_tj.encode()).hexdigest()[:10],
                                len(getattr(ts, "tools", []) or []),
                                _hl.md5(_cx_head.encode()).hexdigest()[:10],
                                len(_cx))
                    # sysdump（2026-11-21）：system 每换一个版本就落一份全文。
                    # 目的不是留档好看，是让"那 283 字符到底差在哪"能用 diff 一次答完，
                    # 别再靠猜。只在变化时写，稳定时零 IO。
                    try:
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
                            logger.info("[sysdump] 已落 %s（%d 字符）",
                                        _f.name, len(_sys_now))
                    except Exception as _e:  # noqa: BLE001
                        logger.warning("[sysdump] 落盘失败：%s", _e)'''

src = io.open(TB, encoding="utf-8").read()
assert src.count(OLD) == 1, "探针锚点异常"
src = src.replace(OLD, NEW)
shutil.copy2(TB, TB[:-3] + ".bak_sysdump_%s" % TS)
io.open(TB, "w", encoding="utf-8", newline="\n").write(src)
py_compile.compile(TB, doraise=True)
print("OK sysdump 已加，编译通过")

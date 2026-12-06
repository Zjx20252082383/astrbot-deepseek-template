# -*- coding: utf-8 -*-
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_patch_no_confirm_v3.py")
t = f.read_text(encoding="utf-8")
old = "# NO_CONFIRM_V3：口令闸门（整句白名单 / _is_go_ahead / _GO_REFUSAL）整块删除。"
new = "# NO_CONFIRM_V3：口令闸门（整句白名单判定）整块删除。"
print("命中", t.count(old))
t = t.replace(old, new)
f.write_text(t, encoding="utf-8")
print("ok")

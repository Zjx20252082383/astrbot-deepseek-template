# -*- coding: utf-8 -*-
from pathlib import Path

f = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_test_no_confirm_e2e.py")
t = f.read_text(encoding="utf-8")

pairs = [
    ("def _run(me, confirm, auto_send=True, **kw):\n    tmp = Path(tempfile.mkdtemp())",
     "def _run(me, confirm, auto_send=True, tmp=None, **kw):\n    tmp = tmp or Path(tempfile.mkdtemp())"),
    ('    out = _run(me, confirm=True)\n    assert "还差" in out',
     '    out = _run(me, confirm=True, tmp=tmp)\n    assert "还差" in out'),
]

for old, new in pairs:
    n = t.count(old)
    print(f"命中 {n} 次")
    if n == 1:
        t = t.replace(old, new)

f.write_text(t, encoding="utf-8")
print("done")

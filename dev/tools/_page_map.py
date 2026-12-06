import re
from pathlib import Path

p = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\tools\_paper_text.md")
lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
marks = [(i + 1, int(re.search(r"PAGE (\d+)", s).group(1))) for i, s in enumerate(lines) if s.startswith("===== PAGE")]


def page_of(line_no):
    cur = None
    for ln, pg in marks:
        if ln <= line_no:
            cur = pg
    return cur


targets = [442, 492, 564, 616, 671, 689, 745, 757, 775, 859, 892, 1011, 1024, 1141, 1222, 1236, 1275, 1347, 1508, 1589, 1770, 1833, 2180, 2276, 2381, 2385, 2402, 2418, 2493, 2512, 2573, 2644, 2678, 2785, 2946, 2983]
for t in targets:
    print(t, "-> p", page_of(t), lines[t - 1][:60])
print("total_pages", max(pg for _, pg in marks))

import os

ROOT = r"E:\Users\zjx\Desktop\deepseek接QQ小号"
NAMES = ["web_search_bocha", "web_search_tavily", "post_douyin", "send_message_to_user",
         "create_future_task", "cover_song_by_name", "tune_cover_params", "clone_tts",
         "qq_set_signature", "travel_plan", "shihai_tune", "douyin_gap", "douyin_ask",
         "cover_audio", "revise_course", "send_group_msg", "list_my_groups"]

roots = [os.path.join(ROOT, "data", "plugins"),
         r"C:\Users\zjx\AppData\Local\Programs\Python\Python311\Lib\site-packages\astrbot"]
found = {}
for root in roots:
    for dp, dn, fn in os.walk(root):
        if "_retired" in dp or ".bak" in dp:
            continue
        for f in fn:
            if not f.endswith(".py") or ".bak" in f:
                continue
            p = os.path.join(dp, f)
            try:
                t = open(p, encoding="utf-8", errors="ignore").read()
            except Exception:
                continue
            for n in NAMES:
                if 'llm_tool("%s")' % n in t or 'llm_tool("%s")' % n in t:
                    found.setdefault(n, p)
for n in NAMES:
    print("%-24s %s" % (n, found.get(n, "<未找到>")))

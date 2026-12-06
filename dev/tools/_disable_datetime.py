# -*- coding: utf-8 -*-
"""关闭 AstrBot 框架自带的 datetime_system_prompt。

2026-11-21：实测 sysh 逐轮变化是命中从 78% 掉到 13% 的直接原因。
除了插件 toolbox.inject_now 往 system 末尾拼时间外，框架自身在
provider_settings.datetime_system_prompt=true 时也会把当前时间拼进 system，
两处叠加导致 system 每分钟都变。时间统一改由插件注入到本轮 user 消息，
框架那一路关掉。
"""
import json

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\cmd_config.json"
s = open(P, encoding="utf-8-sig").read()
if '"datetime_system_prompt": false' in s:
    print("已是 false，跳过")
else:
    n = s.replace('"datetime_system_prompt": true', '"datetime_system_prompt": false')
    if n == s:
        raise SystemExit("未找到 datetime_system_prompt: true")
    open(P, "w", encoding="utf-8-sig", newline="\n").write(n)
d = json.load(open(P, encoding="utf-8-sig"))
print("datetime_system_prompt =", d["provider_settings"]["datetime_system_prompt"])
print("键数", len(d), "｜max_context_length =", d.get("max_context_length"))

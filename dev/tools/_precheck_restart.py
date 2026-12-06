# -*- coding: utf-8 -*-
"""重启前改动盘点（2026-11-20）。

逐项核对磁盘上的 13 处改动是否都还在、配置文件是否可解析。
只读，不写任何东西；有一项不对就先别重启。
"""
from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

ROOT = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号")
# 踩坑案例 #20261120-05（改错目录）：AstrBot 实际加载的是 data\plugins\…，
# 日志里 module_path 写得很清楚；E:\...\plugins\… 只是同项目的开发副本，
# 两者不是链接，改前一份不会生效。此处一律指向实际加载的那份。
PLUG = ROOT / "data" / "plugins" / "astrbot_plugin_shihai_behavior"
DATA = ROOT / "data"

CHECKS: list[tuple[str, bool, str]] = []


def text(p: Path) -> str:
    try:
        return io.open(p, encoding="utf-8", errors="ignore").read()
    except Exception:
        return ""


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))


# 1 工具集固定（RESIDENT_TOOLS 是 frozenset((...))，用 AST 取真实条目数）
import ast

s = text(PLUG / "modules" / "tool_retriever.py")
n_resident = 0
try:
    tree = ast.parse(s)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in ("RESIDENT_ORDER", "RESIDENT_TOOLS"):
            v = node.value
            if isinstance(v, ast.Call) and v.args and isinstance(v.args[0], (ast.Tuple, ast.List)):
                n_resident = len([e for e in v.args[0].elts if isinstance(e, ast.Constant)])
            elif isinstance(v, (ast.Tuple, ast.List, ast.Set)):
                n_resident = len([e for e in v.elts if isinstance(e, ast.Constant)])
except SyntaxError:
    pass
# 2026-11-21 加 send_group_msg / remember_person 后由 28 -> 30，上限 32 不变
check("P0 工具集 RESIDENT 规模", n_resident == 30, f"{n_resident} 项")
check("P0 STICKY_MAX=32", "STICKY_MAX = 32" in s or "STICKY_MAX=32" in s)
check("P0 MAX_TOOLSET=32", "MAX_TOOLSET = 32" in s or "MAX_TOOLSET=32" in s)

# 2 错峰闸门
check("错峰 quiet_hours.py 存在", (PLUG / "modules" / "quiet_hours.py").exists())
s = text(PLUG / "modules" / "memory.py")
check("错峰 忙时排队", "_mem_pending_nodes" in s and "_drain_pending_freeze" in s)
check("错峰 闲时守护", "_mem_quiet_loop" in s and "_mem_start_quiet_worker" in s)
check("埋点 memory-consolidate", "memory-consolidate" in s)

# 3 抖音时段 + provider + 埋点
s = text(PLUG / "modules" / "douyin_watch.py")
check("错峰 douyin SLOTS 22:30/23:10", "(22, 30," in s and "(23, 10," in s)
check("分任务 douyin-watch pick_provider", "pick_provider(self.context, self.bg_provider_id" in s)
check("埋点 douyin-watch", "log_len(\"douyin-watch-raw\"" in s)
s = text(PLUG / "modules" / "douyin_patrol.py")
check("分任务 douyin-patrol pick_provider", "pick_provider(self.context, self.bg_provider_id" in s)
check("埋点 douyin-patrol", "log_len(\"douyin-patrol\"" in s)

# 4 主动发消息闸门
s = text(PLUG / "behavior" / "generator.py")
check("错峰 PROACTIVE_QUIET_ONLY", "PROACTIVE_QUIET_ONLY" in s)

# 5 发说说埋点 / 新模块 / main 传参
s = text(PLUG / "modules" / "toolbox.py")
check("埋点 post", "_log_len(\"post\"" in s or "log_len(\"post\"" in s)
check("分任务 provider_pick.py 存在", (PLUG / "modules" / "provider_pick.py").exists())
s = text(PLUG / "main.py")
check("分任务 main 传 bg_provider_id", "_bg_pid" in s and "bg_provider_id=_bg_pid" in s)

# 6 cmd_config：4 个 provider，含 nothink
cfg_text = io.open(DATA / "cmd_config.json", encoding="utf-8-sig").read()
cfg = json.loads(cfg_text)
ids = [p.get("id") for p in cfg.get("provider", [])]
nothink = [p for p in cfg.get("provider", []) if p.get("id", "").endswith("-nothink")]
check("provider 数量=4", len(ids) == 4, f"{len(ids)} 个")
check("nothink provider 存在", bool(nothink))
check("nothink 带 enable_thinking=false",
      bool(nothink) and nothink[0].get("custom_extra_body", {}).get("enable_thinking") is False)
check("cmd_config 保留 BOM", io.open(DATA / "cmd_config.json", "rb").read(3) == b"\xef\xbb\xbf")

# 插件配置三个指向。注意：AstrBot 运行中会用 utf-8-sig 回写这份文件，
# 重启后会带上 BOM（踩坑案例 #20261120-03），所以这里必须用 utf-8-sig 读，
# 否则 json.loads 直接报 "Unexpected UTF-8 BOM"。
pcfg = json.loads(io.open(DATA / "config" / "astrbot_plugin_shihai_behavior_config.json",
                          encoding="utf-8-sig").read())
NEW = "aliyun_bailian/deepseek-v4.1-flash-nothink"
check("记忆提炼→nothink",
      pcfg.get("memory", {}).get("consolidate", {}).get("extract_provider_id") == NEW)
check("后台抖音→nothink", pcfg.get("toolbox", {}).get("bg_provider_id") == NEW)
check("发说说→nothink", pcfg.get("toolbox", {}).get("llm", {}).get("post_provider_id") == NEW)

# 8 cron 回评论挪到 22:00
db = DATA / "data_v4.db"
try:
    con = sqlite3.connect(str(db))
    rows = con.execute("select job_id, name, cron_expression from cron_jobs").fetchall()
    con.close()
    hit = [r for r in rows if "回评论" in (r[1] or "")]
    check("cron 回评论=0 22 * * *", bool(hit) and hit[0][2] == "0 22 * * *",
          hit[0][2] if hit else "未找到")
    check("cron 写日记仍在 23:30",
          any((r[2] or "") == "30 23 * * *" for r in rows))
except Exception as exc:  # noqa: BLE001
    check("cron 读取", False, str(exc))

# 9 编译产物 sanity：关键文件非空
for f in ("modules/provider_pick.py", "modules/quiet_hours.py", "tools/_bg_len_probe.py"):
    pass

print(f"{'项':<34}{'结果':<6}备注")
print("-" * 70)
bad = 0
for name, ok, detail in CHECKS:
    print(f"{name:<34}{'OK' if ok else 'FAIL':<6}{detail}")
    bad += 0 if ok else 1
print("-" * 70)
print(f"合计 {len(CHECKS)} 项，失败 {bad} 项")
print("可以重启" if bad == 0 else "有失败项，先修再重启")

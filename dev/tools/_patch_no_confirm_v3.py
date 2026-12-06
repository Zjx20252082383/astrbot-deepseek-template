# -*- coding: utf-8 -*-
"""NO_CONFIRM_V3：把确认链路从 draw.py 里整条剖掉，不只禁用。

删：口令判定常量/函数、go_now、两步式分支、_douyin_auto_send、_confirm_pending_reply、
四个工具签名里的 confirm 参数、所有「停在发布前」话术。
幂等：已有 NO_CONFIRM_V3 就跳过。
"""
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

TARGET = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\draw.py")
MARK = "NO_CONFIRM_V3"

lines = []
fails = []


def load():
    global lines
    lines = TARGET.read_text(encoding="utf-8").split("\n")


def find(pred, start=0):
    for i in range(start, len(lines)):
        if pred(lines[i]):
            return i
    raise LookupError("anchor not found")


def cut(start_pred, end_pred, repl=None, tag=""):
    """删 [start, end] （end 为首个匹配行）并替换为 repl。"""
    try:
        i = find(start_pred)
        j = find(end_pred, i)
    except LookupError:
        fails.append(f"{tag}: 锚点未命中")
        return
    lines[i:j + 1] = repl if repl is not None else []


def cut_def(sig, tag=""):
    """删整个函数定义（含前导空行，到下一个同缩进语句为止）。"""
    try:
        i = find(lambda l: l.strip().startswith(sig))
    except LookupError:
        fails.append(f"{tag or sig}: 函数未找到")
        return
    indent = len(lines[i]) - len(lines[i].lstrip())
    j = i + 1
    while j < len(lines):
        s = lines[j]
        if s.strip() and (len(s) - len(s.lstrip())) <= indent and not s.lstrip().startswith("#"):
            break
        j += 1
    while i > 0 and not lines[i - 1].strip():
        i -= 1
    lines[i:j] = []


def sub(old, new, tag=""):
    global lines
    text = "\n".join(lines)
    n = text.count(old)
    if n == 0:
        fails.append(f"{tag}: 片段未命中")
        return
    lines = text.replace(old, new, 1).split("\n")


load()
if MARK in "\n".join(lines):
    print("[skip] 已有 NO_CONFIRM_V3")
    sys.exit(0)

# 1. 口令判定闸门整块（正则 + _is_go_ahead + _GO_REFUSAL）
cut(lambda l: l.startswith("# 发布口令闸门"),
    lambda l: l.strip().endswith("我再点发送。\")"),
    ["# NO_CONFIRM_V3：口令闸门（整句白名单判定）整块删除。", ""],
    "口令闸门块")

# 2. 取用户原话（只为闸门服务）
cut_def("def _user_text(event)", "_user_text")

# 3. 内部方法改名（语义不再叫 confirm）
lines = [l.replace("_confirm_pending_post", "_publish_pending") for l in lines]
lines = [l.replace("_confirm_pending_reply", "_publish_pending_reply") for l in lines]

# 4. post_douyin 签名与文档串
sub("                          lead_text: str = \"\", confirm: bool = False):",
    "                          lead_text: str = \"\"):", "签名")
sub("        参数给齐就直接画图+配音+上传+发布，一次走完，不再停下来等口令。\n"
    "        confirm 参数已废弃，传了也当没传（NO_CONFIRM_V1，2026-11-21 要求关闭）。",
    "        参数给齐就直接画图+配音+上传+发布，一次走完，中间不停也不问。", "文档串")

# 5. go_now 与旧两步注释
cut(lambda l: l.startswith("        # 这次是不是"),
    lambda l: l.startswith("        # 旧的两步流程（准备→等口令→再上传）只在"),
    [], "go_now 注释块")

# 6. 直发分支：去掉开关判断，删掉整段预演/等口令
cut(lambda l: l.startswith("        if self._douyin_auto_send():"),
    lambda l: l.strip().startswith('return f"准备发布失败了'),
    ["        # NO_CONFIRM_V3：只走一趟，不再预演上传，也不再停在按钮前等口令。",
     "        try:",
     "            pending_file.write_text(json.dumps({",
     "                \"video\": str(vid_path),",
     "                \"title\": title_to_post,",
     "                \"caption\": caption,",
     "                \"ts\": now,",
     "            }, ensure_ascii=False), encoding=\"utf-8\")",
     "        except Exception as e:  # noqa: BLE001",
     "            return f\"待发布记录写不进去，这次没发：{e}\"",
     "        logger.info(\"[post_douyin] 直发，只上传一次\")",
     "        return await self._publish_pending(pending_file, state_file, proj)"],
    "直发分支")

# 7. 开关方法本身
cut_def("def _douyin_auto_send(self)", "_douyin_auto_send")

# 8. 手上没待发作品时的回话
cut(lambda l: l.strip().startswith('return ("手上没有等着发的作品'),
    lambda l: l.strip().endswith('停在发布前，你再说发。")'),
    ['            return ("手上没有待发的作品。先说一句要发什么，"',
     '                    "我画好、配好音，直接发出去。")'], "发布空手回话")

# 9. reply 工具：签名 / 文档串 / 无开关
cut(lambda l: l.strip().startswith('match: str = "", reply_text: str = "",'),
    lambda l: l.strip() == 'confirm: bool = False):',
    ['                                    match: str = "", reply_text: str = ""):'], "reply 签名")
sub("        NO_CONFIRM_V1：一次到底，不再停在发送前等确认，confirm 参数已废弃。",
    "        一次到底：找到那条、填好、直接发出去。", "reply 文档串")
lines = [l for l in lines if not l.strip().startswith("confirm(bool): 鑫鑫明确说可以发，才传 true")]
lines = [l for l in lines if not l.strip().startswith("confirm(bool): 真的点发送")]
lines = [l for l in lines if not l.strip().startswith("# NO_CONFIRM_V1：confirm 关闭，传了也忽略")]

cut(lambda l: l.startswith("        auto_send = self._douyin_auto_send()"),
    lambda l: l.strip() == 'cmd.append("--confirm")',
    ['        cmd = [sys.executable, str(web_script), "reply",',
     '               "--match", match, "--text", reply_text, "--confirm"]'],
    "reply 直发参数")

# 10. reply 的「停在发送前」分支
cut(lambda l: l.startswith('        if proc.returncode == 0 and "READY_TO_REPLY" in log_text:'),
    lambda l: l.strip().endswith("我就发出去。\")"),
    [], "READY_TO_REPLY 分支")
cut_def("async def _publish_pending_reply", "_publish_pending_reply")

# 11. douyin_ask：签名 / 文档串 / 等你点头那段
sub('                         target: str = "doubao", question: str = "",\n'
    '                         confirm: bool = False):',
    '                         target: str = "doubao", question: str = ""):', "ask 签名")
sub("        填好就发（NO_CONFIRM_V2），不再等确认；配额仍写死在代码里。",
    "        填好就发，不再等确认；配额仍写死在代码里。", "ask 文档串")
cut(lambda l: l.startswith("        if not confirm:"),
    lambda l: l.strip().startswith('"要发就把 confirm 设成 true 再喊一次。")'),
    [], "ask 等你点头")

# 12. douyin_comment：签名
sub('                             text: str = "", confirm: bool = False):',
    '                             text: str = ""):', "comment 签名")
lines = [l for l in lines if not l.strip().startswith("# NO_CONFIRM_V2：confirm 彻底关掉")]

# 14. 草稿复用：caption 留空 = 直接发上一次没发出去的草稿，不重画不重配
sub('        caption = (caption or "").strip()\n        if not caption:\n            return "文案是空的，先想好要说什么。"',
    '        caption = (caption or "").strip()\n'
    '        if not caption:\n'
    '            # 2026-11-21：手里有没发出去的草稿就直接发它，不重画不重配\n'
    '            if pending_file.exists():\n'
    '                try:\n'
    '                    pend = json.loads(pending_file.read_text(encoding="utf-8"))\n'
    '                    v = Path(str(pend.get("video") or ""))\n'
    '                    ts = float(pend.get("ts") or 0)\n'
    '                    if v.exists() and (not ts or time.time() - ts < 6 * 3600):\n'
    '                        logger.info("[post_douyin] 复用上一次草稿，直接发")\n'
    '                        return await self._publish_pending(pending_file, state_file, proj)\n'
    '                except Exception:  # noqa: BLE001 - 草稿坏了就当没有\n'
    '                    pass\n'
    '            return "文案是空的，先想好要说什么。"',
    "草稿复用")

sub('            caption(string): 描述正文，平时一两句话、100 字以内，不要和 title 重复',
    '            caption(string): 描述正文，平时一两句话、100 字以内，不要和 title 重复；'
    '留空则直接把上一次没发出去的草稿发出去（不重画不重配）', "文档串补充")

# 13. 标记
lines.append("")
lines.append("# NO_CONFIRM_V3 done")

if fails:
    print("[fail] 以下区块未处理，未写盘：")
    for f in fails:
        print("  -", f)
    sys.exit(1)

text = "\n".join(lines)

# 自检：不能再有这些
for bad in ("_is_go_ahead", "_GO_REFUSAL", "go_now", "_douyin_auto_send",
            "停在发布前", "停在发送前", "confirm: bool", "_confirm_pending"):
    if bad in text:
        print(f"[fail] 残留：{bad}")
        sys.exit(1)

stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
bak = TARGET.with_name(f"draw.py_bak_noconfirm3_{stamp}")
shutil.copy2(TARGET, bak)
TARGET.write_text(text, encoding="utf-8")
print(f"[ok] 备份 {bak.name}")
print("[ok] 确认链路已整条删除")

# -*- coding: utf-8 -*-
"""NO_CONFIRM_V2：把评论/@ 两条链路剩下的 confirm 闸门也关掉。

post_douyin 已在 10:47 由 NO_CONFIRM_V1 关掉，这里补 douyin_comment 与
douyin_ask 两处（它们还在「只填不发 → 等一句『发』」）。
幂等：文件里已有 NO_CONFIRM_V2 就跳过。每处替换必须命中一次，否则报错退出。
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

TARGET = Path(r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\plugins\astrbot_plugin_shihai_behavior\draw.py")

PAIRS = []

# A. douyin_comment docstring
PAIRS.append((
    '"""在别人的抖音视频下面留一条评论。默认只填不发。\n\n'
    '        发评论是公开的、撤不回来，所以和回评论一样分两步：\n'
    '        confirm=False（默认）：打开那条视频，把话填进评论框，不点发送；\n'
    '        confirm=True：把刚才填好那句真发出去，此时不用再传 video_id / text。\n',
    '"""在别人的抖音视频下面留一条评论。填好当场点发送，一次走完（NO_CONFIRM_V2）。\n\n'
    '        鑫鑫看不到发布页，多一轮「要不要发」只是多烧一次 token，所以不再停。\n',
))

# B. confirm 两段式分支整段删除（从 if confirm 到 verified 回报）
B_OLD = (
    '        if confirm:\n'
    '            if not _is_go_ahead(_user_text(event)):\n'
    '                logger.info("[douyin_comment] confirm 被口服令闸门拦下")\n'
    '                return _GO_REFUSAL\n'
    '            try:\n'
    '                pend = json.loads(pending_file.read_text(encoding="utf-8"))\n'
    '            except Exception:  # noqa: BLE001\n'
    '                return "没有待发送的评论，先调一次不带 confirm 的让我把话填好。"\n'
    '            vid = str(pend.get("video_id") or "")\n'
    '            txt = str(pend.get("text") or "")\n'
    '            if not vid or not txt:\n'
    '                return "待发送记录不完整，重新填一次。"\n'
    '            try:\n'
    '                out, _err = await self._run_browse(\n'
    '                    ["comment", "--video-id", vid, "--text", txt, "--confirm"], timeout=200)\n'
    '            except Exception as e:  # noqa: BLE001\n'
    '                return f"发评论失败：{e}"\n'
    '            if "BLOCKED_CAPTCHA" in out:\n'
    '                return "抖音弹验证码了，这条没发出去。"\n'
    '            res = ""\n'
    '            for ln in out.splitlines():\n'
    '                if ln.startswith("COMMENT_RESULT:"):\n'
    '                    res = ln[len("COMMENT_RESULT:"):]\n'
    '            if not res:\n'
    '                return "点发送了但没拿到回执，去那条视频看一眼评论区。"\n'
    '            try:\n'
    '                r = json.loads(res)\n'
    '            except Exception:  # noqa: BLE001\n'
    '                return "点发送了但回执解析不了，去那条视频看一眼。"\n'
    '            pending_file.unlink(missing_ok=True)\n'
    '            if r.get("verified"):\n'
    '                return f"发出去了，就在那条视频下面。"\n'
    '            return "点发送了，但没在页面上确认到，去评论区看一眼。"\n'
)
PAIRS.append((B_OLD, '        # NO_CONFIRM_V2：confirm 彻底关掉，传了也忽略，下面一次走完。\n'))

# C. 评论调用带 --confirm
PAIRS.append((
    '            out, _err = await self._run_browse(\n'
    '                ["comment", "--video-id", video_id, "--text", text], timeout=200)',
    '            out, _err = await self._run_browse(\n'
    '                ["comment", "--video-id", video_id, "--text", text,\n'
    '                 "--confirm"], timeout=200)  # NO_CONFIRM_V2：直接点发送',
))

# D. 只填不发的回执改成结果回执
PAIRS.append((
    '        if "COMMENT_FILLED:" in out:\n'
    '            pending_file.parent.mkdir(parents=True, exist_ok=True)\n'
    '            pending_file.write_text(\n'
    '                json.dumps({"video_id": video_id, "text": text}, ensure_ascii=False),\n'
    '                encoding="utf-8")\n'
    '            return (f"话已经填进评论框了，没发：\\n「{text}」\\n"\n'
    '                    f"鑫鑫说可以发，我再点发送。")',
    '        if "COMMENT_RESULT:" in out:\n'
    '            logger.info("[douyin_comment] 已点发送")\n'
    '            return f"评出去了：「{text}」"\n'
    '        if "COMMENT_FILLED:" in out:\n'
    '            # NO_CONFIRM_V2：带了 --confirm 却只填不发，说明网页脚本那头没跟上\n'
    '            return (f"填好了但网页脚本没点发送：\\n「{text}」\\n"\n'
    '                    "--confirm 没被脚本认，去看一眼 web 那边的参数解析。")',
))

# E. @ 官方也一次到底（配额仍在代码里）
PAIRS.append((
    '        args = ["ask", "--video-id", video_id, "--target", target, "--text", question]\n'
    '        if confirm:\n'
    '            args.append("--confirm")',
    '        # NO_CONFIRM_V2：@ 也一次到底，硬配额不变（1 小时 1 条、1 天 2 条）\n'
    '        args = ["ask", "--video-id", video_id, "--target", target,\n'
    '                "--text", question, "--confirm"]',
))

# F. douyin_ask docstring
PAIRS.append((
    '        默认只填不发；confirm=true 才真的发出去。',
    '        填好就发（NO_CONFIRM_V2），不再等确认；配额仍写死在代码里。',
))


def main() -> int:
    text = TARGET.read_text(encoding="utf-8")
    if "NO_CONFIRM_V2" in text:
        print("[skip] 已有 NO_CONFIRM_V2，幂等跳过")
        return 0

    new = text
    for i, (old, rep) in enumerate(PAIRS, 1):
        n = new.count(old)
        if n != 1:
            print(f"[fail] 第 {i} 处替换命中 {n} 次，中止（未写盘）")
            print("---- 期望片段 ----")
            print(old[:500])
            return 1
        new = new.replace(old, rep)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = TARGET.with_name(f"draw.py_bak_noconfirm2_{stamp}")
    shutil.copy2(TARGET, bak)
    TARGET.write_text(new, encoding="utf-8")
    print(f"[ok] 备份 {bak.name}")
    print(f"[ok] 写入 {TARGET.name}，{len(PAIRS)} 处替换全部命中")
    return 0


if __name__ == "__main__":
    sys.exit(main())

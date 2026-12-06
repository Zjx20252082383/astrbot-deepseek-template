# -*- coding: utf-8 -*-
"""2026-11-21 requery 轻量化：指令后置 + 只带尾部几轮。

背景：skills_like 模式下，主请求发的是 light schema（工具只有名字+描述），
模型决定调工具后再 requery 一次、换成 param-only schema。原实现把
"你已经决定调用 X" 追加到 **system 尾部**，于是 system 前缀从第一个字符后就
分叉，整条 request 全 miss；而且带的是完整 messages（几千到上万 token）。
实测每天约 81 次 requery，全 miss ≈ 0.8–1.0 元/天。

改法（不动工具集，那样模型拿不到参数）：
  1. instruction 改成**末尾新增一条 user 消息**，system 一字不改 → system 段可命中
  2. 只带"最近一个 user 之后的几轮"，而不是全部历史 → miss 的 token 大幅变少
  3. 截断保证第一条不是孤立的 tool 结果（否则上游会 400）

注意：本补丁改的是 site-packages，重装 AstrBot 会被覆盖。
重装后重跑本脚本即可（幂等）。
"""
import sys
from pathlib import Path

SP = Path(r"C:\Users\zjx\AppData\Local\Programs\Python\Python311\Lib\site-packages\astrbot")
RUNNER = SP / "core" / "agent" / "runners" / "tool_loop_agent_runner.py"

OLD = '''    def _build_tool_requery_context(
        self, tool_names: list[str]
    ) -> list[dict[str, T.Any]]:
        """Build contexts for re-querying LLM with param-only tool schemas."""
        contexts: list[dict[str, T.Any]] = []
        for msg in self.run_context.messages:
            if hasattr(msg, "model_dump"):
                contexts.append(msg.model_dump())  # type: ignore[call-arg]
            elif isinstance(msg, dict):
                contexts.append(copy.deepcopy(msg))
        instruction = (
            "You have decided to call tool(s): "
            + ", ".join(tool_names)
            + ". Now call the tool(s) with required arguments using the tool schema, "
            "and follow the existing tool-use rules."
        )
        if contexts and contexts[0].get("role") == "system":
            content = contexts[0].get("content") or ""
            contexts[0]["content"] = f"{content}\\n{instruction}"
        else:
            contexts.insert(0, {"role": "system", "content": instruction})
        return contexts'''

NEW = '''    REQUERY_KEEP = 4  # 最多带最近几轮（2026-11-21 实测：requery 只用于填参数）

    def _build_tool_requery_context(
        self, tool_names: list[str]
    ) -> list[dict[str, T.Any]]:
        """Build contexts for re-querying LLM with param-only tool schemas.

        shihai patch 2026-11-21：原实现把指令拼进 system 尾部，system 前缀从
        这里就分叉，整条请求全 miss；而且带上全部历史，一次要好几千 token。
        现在：
          · system 原样保留（前缀可命中）
          · 只带最近一个 user 之后的几轮（填参数够用）
          · 指令作为**末尾新增的 user 消息**，按"动态内容后置"的原则不破坏前缀
        """
        contexts: list[dict[str, T.Any]] = []
        for msg in self.run_context.messages:
            if hasattr(msg, "model_dump"):
                contexts.append(msg.model_dump())  # type: ignore[call-arg]
            elif isinstance(msg, dict):
                contexts.append(copy.deepcopy(msg))
        instruction = (
            "You have decided to call tool(s): "
            + ", ".join(tool_names)
            + ". Now call the tool(s) with required arguments using the tool schema, "
            "and follow the existing tool-use rules."
        )
        head = contexts[0] if contexts and contexts[0].get("role") == "system" else None
        tail = contexts[1:] if head else list(contexts)
        # 从一个 user 消息开始截：否则可能留下"孤立 tool 结果"，上游会报
        # Empty tool_calls / missing tool result。
        idx = -1
        for j in range(len(tail) - 1, -1, -1):
            if tail[j].get("role") == "user":
                idx = j
                break
        keep = tail[idx:] if idx >= 0 else list(tail)
        while keep and keep[0].get("role") == "tool":
            keep.pop(0)
        keep = keep[-self.REQUERY_KEEP:]
        out: list[dict[str, T.Any]] = []
        if head:
            out.append(head)          # 一字不改，保住缓存前缀
        out.extend(keep)
        out.append({"role": "user", "content": instruction})
        return out'''


def main():
    b = RUNNER.read_bytes()
    bom = b.startswith(b"\xef\xbb\xbf")
    text = b.decode("utf-8-sig").replace("\r\n", "\n")
    if "shihai patch 2026-11-21" in text:
        print("[skip] 已是轻量版")
        return 0
    if text.count(OLD) != 1:
        print(f"[FAIL] 原文命中 {text.count(OLD)}，可能是版本不一致，先看文件")
        return 1
    RUNNER.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.replace(OLD, NEW).encode("utf-8"))
    print("[ok] requery 已改为指令后置 + 尾部截断")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""实测「深度思考」档位对成本的影响：high / low / 关闭，同一 prompt 各跑一次。

只量 token，不做任何业务判断。密钥从 cmd_config 读，**全程不打印**。
预计花费 < 0.01 元（3 次调用，短 prompt）。

跑法：
  python tools/_thinking_probe.py
"""
from __future__ import annotations

import io
import json
import sys

CFG = r"E:\Users\zjx\Desktop\deepseek接QQ小号\data\cmd_config.json"

# 贴近真实形态、但不含人格设定与隐私的样本：一个需要"判断要不要动手"的短请求。
PROMPT = (
    "用户刚发来一条消息：「明天早上八点有课，帮我记一下，别忘了提醒我。」\n"
    "你要决定：是直接回一句话，还是调用提醒类工具。给出你的决定和一句话回复。"
)
SYSTEM = "你是一个聊天助手，语气自然，一句话说完。"


def load_provider():
    d = json.loads(io.open(CFG, encoding="utf-8-sig").read())
    prov = next((p for p in (d.get("provider") or [])
                 if "flash" in str(p.get("id", "")).lower()), None)
    if not prov:
        raise SystemExit("没找到 flash provider")
    src = next((s for s in (d.get("provider_sources") or [])
                if s.get("id") == prov.get("provider_source_id")), None)
    if not src:
        raise SystemExit("没找到 provider_source")
    key = src.get("key")
    # AstrBot 的 key 字段可能是数组（多 key 轮询），取第一个
    if isinstance(key, list):
        key = next((k for k in key if isinstance(k, str) and k.strip()), "")
    return prov["model"], src["api_base"], str(key).strip()


def usage_of(resp):
    u = getattr(resp, "usage", None)
    if not u:
        return {}
    out = {"prompt": getattr(u, "prompt_tokens", None),
           "completion": getattr(u, "completion_tokens", None)}
    det = getattr(u, "completion_tokens_details", None)
    if det is not None:
        out["reasoning"] = getattr(det, "reasoning_tokens", None)
    return out


def main() -> int:
    try:
        from openai import OpenAI
    except Exception as exc:  # noqa: BLE001
        print("缺 openai SDK:", exc)
        return 2
    model, base, key = load_provider()
    client = OpenAI(api_key=key, base_url=base, timeout=120)

    cases = [
        ("默认（high）", {}),
        ("low", {"reasoning_effort": "low"}),
        ("关闭思考", {"enable_thinking": False}),
    ]
    rows = []
    for label, extra in cases:
        try:
            body = {"model": model,
                    "messages": [{"role": "system", "content": SYSTEM},
                                 {"role": "user", "content": PROMPT}]}
            resp = client.chat.completions.create(**body, extra_body=extra)
            u = usage_of(resp)
            txt = (resp.choices[0].message.content or "").strip()
            think = getattr(resp.choices[0].message, "reasoning_content", None)
            rows.append((label, u, len(txt), len(think or "")))
            print(f"[{label}] usage={u} 正文{len(txt)}字 思考{len(think or '')}字")
            print(f"        回复摘录：{txt[:40]}")
        except Exception as exc:  # noqa: BLE001
            print(f"[{label}] 调用失败：{type(exc).__name__}: {str(exc)[:160]}")

    # 成本换算（忙时：输入 2.0 / 输出 8.0 元每百万）
    print("\n按忙时单价折算单次成本（输入 2.0、输出 8.0 元/百万）：")
    for label, u, _, _ in rows:
        p = u.get("prompt") or 0
        c = u.get("completion") or 0
        cost = (p * 2.0 + c * 8.0) / 1e6
        r = u.get("reasoning")
        print(f"  {label:8s} in={p:5d} out={c:5d} reasoning={r} 成本={cost:.6f} 元")
    return 0


if __name__ == "__main__":
    sys.exit(main())

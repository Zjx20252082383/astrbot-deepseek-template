"""流水线：一个人生成，另一个人复查，通过才定稿发出去。

为什么值得做：单次生成不可靠，但“两次独立判断 + 机器验收”可靠得多。
审核只看草稿，不看生成过程，也不看用户是谁——避免它跟着讨好。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import collector, ledger, service, workorder as wo

PASS_MARKS = ("结论：通过", "结论: 通过", "PASS", "通过")
FAIL_MARKS = ("结论：不通过", "结论: 不通过", "FAIL", "不通过", "需重做")


DEFAULT_REVIEW_SPEC = (
    "复核上一稿。只输出三行：\n"
    "结论：通过 / 不通过\n"
    "问题：最多三条，每条一句\n"
    "建议：一句话\n"
    "判定标准：事实可核、无禁忌内容、交付物符合要求。拿不准就判不通过。"
)


def _verdict(text: str) -> tuple[bool, str]:
    """保守判定：说不出“通过”就是不通过。"""
    t = text.strip()
    if any(m in t for m in FAIL_MARKS):
        return False, _clip(t)
    if any(m in t for m in PASS_MARKS):
        return True, _clip(t)
    return False, "审核未给出明确结论：" + _clip(t, 60)


def _clip(t: str, n: int = 160) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n] + "…"


def run_pipeline(
    goal: str,
    deliver: str = "text",
    maker_executor: str = "handoff",
    reviewer_executor: str = "handoff",
    output_spec: str = "",
    review_spec: str = "",
    why: str = "",
    ref_images: list[str] | None = None,
    max_wait_s: int = 900,
    base_id: str | None = None,
) -> dict:
    """两段流水线：生成 → 审核 → 定稿。

    返回 {ok, task_id, path, verdict, review, reason}
    ok=True 才代表“复核通过且产物验收通过”，可以直接发给用户。
    """
    base = base_id or wo.make_task_id()
    t0 = time.time()

    # ---- 第一段：生成（产物落在 s1 子目录，不直接给用户）
    stage1_id = f"{base}-s1"
    r1 = service.dispatch(
        goal=goal, deliver=deliver, executor=maker_executor, output_spec=output_spec,
        why=why, ref_images=ref_images, task_id=stage1_id, max_wait_s=max_wait_s,
    )
    if not r1.get("ok"):
        return {"ok": False, "task_id": base, "stage": "generate",
                "reason": r1.get("reason", ""), "path": r1.get("path")}

    draft = Path(r1["path"])

    # 第一段跑完、第二段还没开始时被撤回：别再白跑一遍审核。
    from . import queue as _q
    if _q.is_cancelled():
        return {"ok": False, "task_id": base, "stage": "generate", "cancelled": True,
                "draft": str(draft), "reason": "这一单已经撤回"}

    # ---- 第二段：审核（只看草稿）
    stage2_id = f"{base}-s2"
    r2 = service.dispatch(
        goal=f"复核这份草稿，判断能不能交付。草稿：{draft.name}。{goal}",
        deliver="text", executor=reviewer_executor,
        output_spec=review_spec or DEFAULT_REVIEW_SPEC,
        why=f"主稿完成后复核；原目标：{goal}",
        input_files=[str(draft)], task_id=stage2_id, max_wait_s=max_wait_s, min_bytes=20,
    )
    if not r2.get("ok"):
        # 审核没产出时按“不通过”处理，绝不默认放行
        return {"ok": False, "task_id": base, "stage": "review", "draft": str(draft),
                "reason": "审核未完成：" + r2.get("reason", "")}

    review_text = Path(r2["path"]).read_text(encoding="utf-8", errors="ignore")
    passed, verdict = _verdict(review_text)

    if not passed:
        ledger.emit("delegation", {"executor": reviewer_executor, "task_id": base,
                                   "deliver": deliver, "status": "rejected_by_review",
                                   "reason": verdict, "elapsed_s": round(time.time() - t0, 1),
                                   "why": why})
        return {"ok": False, "task_id": base, "stage": "review", "draft": str(draft),
                "review": verdict, "reason": "复核未通过：" + verdict}

    # ---- 定稿：只有过了复核才落进父目录
    parent = wo.task_dir(base)
    parent.mkdir(parents=True, exist_ok=True)
    final = parent / draft.name
    shutil.copy2(draft, final)
    v = collector.validate(final, deliver)
    if not v["ok"]:
        return {"ok": False, "task_id": base, "stage": "accept",
                "path": str(final), "reason": "定稿验收未过：" + v["reason"]}

    ledger.emit("delegation", {"executor": f"{maker_executor}+{reviewer_executor}",
                               "task_id": base, "deliver": deliver, "status": "accepted",
                               "path": str(final), "review": verdict,
                               "elapsed_s": round(time.time() - t0, 1), "why": why})
    return {"ok": True, "task_id": base, "path": str(final), "verdict": verdict,
            "review": verdict, "reason": "", "meta": v["meta"]}


def submit(**kwargs) -> str:
    """异步入队，立刻返回 job_id；产物好了再查。这就是“不占聊天进程”。"""
    from . import queue
    return queue.enqueue("pipeline", kwargs)

"""编排：派单 → 执行 → 收集 → 验收 → 记账，一条链。

宿主只需调 dispatch，拿到结果后自己决定怎么转述给用户。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import collector, ledger, providers, workorder as wo


def dispatch(
    goal: str,
    deliver: str = "text",
    executor: str = "local",
    via: str = "",
    output_spec: str = "",
    why: str = "",
    forbidden: list[str] | None = None,
    input_files: list[str] | None = None,
    ref_images: list[str] | None = None,
    max_wait_s: int = 900,
    task_id: str | None = None,
    min_bytes: int = 200,
    async_run: bool = False,
) -> dict:
    """受理并执行一张工单。返回 {ok, task_id, path, reason, meta, executor}。
"""
    # 已被撤回的单一律不再开工。worker 线程里 current_jid 就是本单，
    # 非后台场景（CLI/serve）没有 current_jid，这里恒为 False，不影响。
    from . import queue as _q
    if _q.is_cancelled():
        return {"ok": False, "task_id": task_id, "reason": "这一单已经撤回",
                "meta": {"status": "cancelled"}, "executor": executor}

    if ledger.quota_left(deliver) <= 0:
        ledger.emit("delegation", {"executor": executor, "deliver": deliver,
                                   "status": "quota_exhausted", "why": why})
        return {"ok": False, "task_id": None, "reason": f"今天的 {deliver} 配额已用完",
                "meta": {"quota": 0}, "executor": executor}

    try:
        order = wo.new_order(goal=goal, deliver=deliver, executor=executor, via=via,
                             output_spec=output_spec, why=why, forbidden=forbidden,
                             input_files=input_files, ref_images=ref_images,
                             max_wait_s=max_wait_s, task_id=task_id)
    except wo.OrderRejected as e:
        ledger.emit("delegation", {"executor": executor, "deliver": deliver,
                                   "status": "rejected", "guard_code": e.code, "reason": e.detail})
        return {"ok": False, "task_id": None, "reason": f"{e.code}：{e.detail}",
                "meta": {}, "executor": executor}

    ledger.take_quota(deliver)
    t0 = time.time()
    runner = providers.RUNNERS[executor]
    res = runner(order)

    if res.get("status") in ("unconfigured", "error", "cancelled"):
        # cancelled 必须在这里就返回：否则会继续走进 collector，白等 max_wait_s。
        ledger.emit("delegation", {"executor": executor, "task_id": order.task_id,
                                   "deliver": deliver, "status": res["status"],
                                   "reason": res.get("reason", "")})
        return {"ok": False, "task_id": order.task_id, "reason": res.get("reason", ""),
                "meta": {"status": res["status"]}, "executor": executor}

    def _wait_and_log():
        got = collector.collect(order.task_id, deliver, timeout=max_wait_s, min_bytes=min_bytes)
        ledger.emit("delegation", {
            "executor": executor, "task_id": order.task_id, "deliver": deliver,
            "status": "accepted" if got["ok"] else "failed",
            "path": got.get("path"), "reason": got.get("reason", ""),
            "meta": got.get("meta", {}), "elapsed_s": round(time.time() - t0, 1),
            "why": why,
        })
        return got

    if async_run:
        threading.Thread(target=_wait_and_log, daemon=True).start()
        return {"ok": True, "task_id": order.task_id, "path": None,
                "reason": "已派单，产物稍后回传", "meta": {"async": True}, "executor": executor}

    got = _wait_and_log()
    return {"ok": got["ok"], "task_id": order.task_id, "path": got.get("path"),
            "reason": got.get("reason", ""), "meta": got.get("meta", {}), "executor": executor}


def status(task_id: str) -> dict:
    d = wo.task_dir(task_id)
    if not d.exists():
        return {"ok": False, "reason": "工单不存在"}
    order = wo.load_order(task_id)
    files = [p.name for p in d.iterdir() if p.is_file()]
    return {"ok": True, "order": json.loads(order.to_json()), "files": files,
            "ready": (d / "READY").exists()}


def selfcheck() -> dict:
    import os
    report = {"out_dir": str(wo.out_root()), "out_writable": False,
              "state_dir": str(wo.state_dir()),
              "backends": {}}
    try:
        root = wo.out_root()
        root.mkdir(parents=True, exist_ok=True)
        (root / ".probe").write_text("ok", encoding="utf-8")
        (root / ".probe").unlink()
        report["out_writable"] = True
    except OSError as e:
        report["out_error"] = str(e)
    report["backends"]["local"] = "ok" if providers.LLM_FN else "需注入 LLM（register_llm）"
    report["backends"]["handoff"] = "ok（落盘移交）"
    report["backends"]["manual"] = "ok（人工投放）"
    report["backends"]["http_image"] = "ok" if os.environ.get("SHIHAI_IMG_BASE") else "未配置 SHIHAI_IMG_BASE"
    report["backends"]["comfy_image"] = "ok" if os.environ.get("SHIHAI_COMFY") else "未配置 SHIHAI_COMFY"
    script = wo.home() / "ops" / "delegation" / "trae_handoff.ps1"
    report["backends"]["trae"] = "ok（GUI 自动化，跑时抢前台）" if script.exists() \
        else "缺 ops/delegation/trae_handoff.ps1"
    report["backends"]["pipeline"] = "可用（生成→复核→定稿，复核固定走 trae）" \
        if script.exists() else "缺 trae 脚本，复核段无法执行"
    rvc = os.environ.get("SHIHAI_RVC", "http://127.0.0.1:18888").rstrip("/")
    try:
        import urllib.request
        urllib.request.urlopen(rvc + "/", timeout=3).read(1)
        report["backends"]["rvc"] = "ok（" + rvc + "）"
    except Exception as e:
        report["backends"]["rvc"] = f"未连上 {rvc}：{str(e)[:60]}"
    try:
        from PIL import Image  # noqa: F401
        report["pillow"] = "ok"
    except ImportError:
        report["pillow"] = "缺失（图像验收不可用）"
    report["quota_left"] = {k: ledger.quota_left(k) for k in ("text", "file", "image", "audio")}
    return report


def handle_http(path: str, params: dict) -> tuple[int, dict]:
    """极简路由，宿主 serve.py 里 if path.startswith('/delegation') 调它即可。
"""
    if path.endswith("/dispatch"):
        r = dispatch(**params)
        return (200 if r["ok"] else 200), r
    if path.endswith("/status"):
        return 200, status(params.get("task_id", ""))
    if path.endswith("/selfcheck"):
        return 200, selfcheck()
    return 404, {"ok": False, "reason": "unknown endpoint"}

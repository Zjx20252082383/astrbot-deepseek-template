"""执行器后端。

统一约定：每个后端只负责“把产物落到 out/<task_id>/ 里”，不负责验收。
验收在 collector。这样换后端不用改验收，换验收不用改后端。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

from .workorder import WorkOrder, home, task_dir

LLM_FN = None  # 由宿主注入：fn(system, user, max_tokens) -> str


def register_llm(fn) -> None:
    global LLM_FN
    LLM_FN = fn


def _read_inputs(order: WorkOrder) -> str:
    parts = []
    for p in order.input_files:
        try:
            parts.append(f"--- {Path(p).name} ---\n" + Path(p).read_text(encoding="utf-8", errors="ignore"))
        except OSError as e:
            parts.append(f"--- {Path(p).name} 读取失败：{e} ---")
    return "\n\n".join(parts)


# ---------------- 文字：本地或任何 LLM ----------------
def run_local(order: WorkOrder) -> dict:
    if LLM_FN is None:
        return {"status": "unconfigured", "reason": "未注册 LLM，无法执行文字工单"}
    system = f"{order.goal}\n\n【输出】{order.output_spec}\n【禁止】\n- " + "\n- ".join(order.forbidden)
    text = LLM_FN(system, _read_inputs(order), 2000)
    out = task_dir(order.task_id) / "result.md"
    out.write_text(text, encoding="utf-8")
    return {"status": "done", "path": str(out)}


# ---------------- 移交：交给外部 Agent（Trae/WorkBuddy）或人 ----------------
def run_handoff(order: WorkOrder) -> dict:
    """只落盘与打标记。外部 Agent 读 prompt.md 自己干；产物回目录即被收集。"""
    d = task_dir(order.task_id)
    (d / "READY").write_text(
        json.dumps({"task_id": order.task_id, "hint": "读 prompt.md 并执行，产物写回本目录"},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    return {"status": "handoff", "dir": str(d)}


# ---------------- 外包：Trae（GUI 自动化，真实跑起来过） ----------------
def run_trae(order: WorkOrder) -> dict:
    """把工单交给 Trae。

    Trae 个人版没有 CLI，只能走 GUI：ops/delegation/trae_handoff.ps1 负责
    启动/自愈、点信任弹窗、把一句英文指令粘进输入框、轮询产物。
    这里只做三件事：把 prompt.md 送到 ASCII 工作区、调脚本、把产物收回工单目录。
    """
    repo = home()
    script = repo / "ops" / "delegation" / "trae_handoff.ps1"
    if not script.exists():
        return {"status": "unconfigured", "reason": f"缺少外派脚本：{script}"}

    run_script = script
    if any(ord(c) > 127 for c in str(script)):
        # 仓库名带中文，powershell -File 传非 ASCII 路径不稳，先挪到纯 ASCII 位置
        run_script = Path("C:/temp/trae_handoff_runtime.ps1")
        try:
            shutil.copy2(script, run_script)
        except OSError as e:
            return {"status": "error", "reason": f"脚本转存失败：{e}"}

    # 一个会话：所有派单共用 _session 这个固定工作区，Trae 的上下文能接着用，
    # 也不必每单重新打开工作区、重新点信任。prompt 与产物按任务编号命名，互不覆盖。
    work = Path(os.environ.get("SHIHAI_TRAE_WORK", "C:/temp/traework"))
    sess = work / "_session"
    sess.mkdir(parents=True, exist_ok=True)
    tid = order.task_id
    prompt_name = f"prompt-{tid}.md"
    artifact_name = f"result-{tid}.md"
    # 同一编号重派时旧产物必须先清掉，否则它一存在就被当成这一轮的结果
    try:
        (sess / artifact_name).unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        return {"status": "error", "reason": f"旧产物删不掉：{e}"}

    try:
        prompt = (task_dir(tid) / "prompt.md").read_text(encoding="utf-8")
        # 输入文件也搬进工作区：Trae 只认 ASCII 目录，仓库里的中文路径它读起来会卡
        extra = []
        for i, src in enumerate(order.input_files, 1):
            p = Path(src)
            if not p.is_file():
                continue
            dst = sess / f"input_{i}{p.suffix or '.txt'}"
            shutil.copy2(p, dst)
            extra.append(f"- 本目录 {dst.name}（原文：{src}）")
        if extra:
            prompt += "\n# 本目录内的副本\n" + "\n".join(extra) + "\n"
        (sess / prompt_name).write_text(prompt, encoding="utf-8")
    except OSError as e:
        return {"status": "error", "reason": f"prompt 送不进会话目录：{e}"}

    wait_s = int(os.environ.get("SHIHAI_TRAE_WAIT",
                                str(max(60, min(int(order.max_wait_s), 300)))))
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(run_script),
           "-TaskId", tid, "-WorkRoot", str(work), "-SessionDir", str(sess),
           "-PromptFile", prompt_name, "-Artifact", artifact_name,
           "-WaitSec", str(wait_s)]

    # 用 Popen 而不是 run：要能在中途被 cancel 打断。run 只能整段阻塞到超时。
    from . import queue as _q

    jid = _q.current_jid()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except Exception as e:
        return {"status": "error", "reason": f"外派脚本启动失败：{e}"}
    if jid:
        _q.register_proc(jid, proc)

    out = b""
    deadline = time.time() + wait_s + 150
    try:
        while True:
            if jid and _q.is_cancelled(jid):
                try:
                    proc.terminate()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    proc.wait(timeout=4)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                return {"status": "cancelled",
                        "reason": "这一单撤了：等待脚本已停；Trae 会话里那句指令撤不回来，"
                                  "它之后写出的产物不认"}
            if proc.poll() is not None:
                try:
                    out = proc.stdout.read() or b""
                except Exception:  # noqa: BLE001
                    out = b""
                break
            if time.time() >= deadline:
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
                return {"status": "error",
                        "reason": f"外派脚本 {wait_s + 150}s 没返回"}
            time.sleep(0.5)
    finally:
        if jid:
            _q.unregister_proc(jid)

    art = sess / artifact_name
    if not art.exists() or art.stat().st_size == 0:
        tail = out.decode("utf-8", "ignore").strip().splitlines()[-3:]
        return {"status": "error",
                "reason": f"Trae 未产出结果 rc={proc.returncode} " + " / ".join(tail)}

    dst = task_dir(tid) / "result.md"
    try:
        shutil.copy2(art, dst)
    except OSError as e:
        return {"status": "error", "reason": f"产物回收失败：{e}"}
    return {"status": "done", "path": str(dst)}


# ---------------- 生图：OpenAI 兼容接口（支持参考图） ----------------
def _multipart(fields: dict, files: list[tuple[str, Path]]) -> tuple[bytes, str]:
    boundary = "----shihai" + uuid.uuid4().hex
    body = b""
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    for name, path in files:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                 f"filename=\"{path.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
        body += path.read_bytes() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _get(url: str, timeout: int = 30) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, data: bytes | None, headers: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def run_http_image(order: WorkOrder) -> dict:
    base = os.environ.get("SHIHAI_IMG_BASE", "").rstrip("/")
    key = os.environ.get("SHIHAI_IMG_KEY", "")
    model = os.environ.get("SHIHAI_IMG_MODEL", "")
    if not base:
        return {"status": "unconfigured", "reason": "未设置 SHIHAI_IMG_BASE"}

    d = task_dir(order.task_id)
    size = os.environ.get("SHIHAI_IMG_SIZE", "1024x1024")
    n = int(os.environ.get("SHIHAI_IMG_N", "1"))
    auth = {"Authorization": f"Bearer {key}"} if key else {}

    try:
        if order.ref_images:
            fields = {"model": model, "prompt": order.goal, "size": size, "n": str(n),
                      "response_format": "b64_json"}
            body, ctype = _multipart(fields, [("image[]", Path(p)) for p in order.ref_images])
            resp = _post(f"{base}/images/edits", body, {**auth, "Content-Type": ctype})
        else:
            resp = _post(f"{base}/images/generations",
                         json.dumps({"model": model, "prompt": order.goal, "size": size,
                                     "n": n, "response_format": "b64_json"}).encode(),
                         {**auth, "Content-Type": "application/json"})
    except Exception as e:
        return {"status": "error", "reason": f"接口调用失败：{e}"}

    items = resp.get("data") or []
    if not items:
        return {"status": "error", "reason": f"接口无图：{str(resp)[:120]}"}

    out = d / "result.png"
    item = items[0]
    if item.get("b64_json"):
        out.write_bytes(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=120) as r:
            out.write_bytes(r.read())
    else:
        return {"status": "error", "reason": "返回里既无 b64 也无 url"}
    return {"status": "done", "path": str(out)}


# ---------------- 生图：ComfyUI 本地（支持参考图） ----------------
def _comfy_load_ref(base: str, path: Path) -> str:
    """把参考图上传到 ComfyUI 的 input 目录，返回它认得的文件名。"""
    body, ctype = _multipart({"overwrite": "true"}, [("image", path)])
    resp = _post(f"{base}/upload/image", body, {"Content-Type": ctype}, timeout=60)
    return resp.get("name") or path.name


def run_comfy_image(order: WorkOrder) -> dict:
    base = os.environ.get("SHIHAI_COMFY", "").rstrip("/")
    tpl_path = os.environ.get("SHIHAI_COMFY_WORKFLOW", "")
    if not base or not tpl_path:
        return {"status": "unconfigured", "reason": "未设置 SHIHAI_COMFY / SHIHAI_COMFY_WORKFLOW"}
    tpl = Path(tpl_path).read_text(encoding="utf-8")
    seed = int(time.time()) % (2**31)

    img_name = "-"
    if order.ref_images:
        try:
            img_name = _comfy_load_ref(base, Path(order.ref_images[0]))
        except Exception as e:
            return {"status": "error", "reason": f"参考图上传失败：{e}"}

    wf = tpl.replace("__PROMPT__", json.dumps(order.goal, ensure_ascii=False)[1:-1]) \
             .replace("__IMAGE__", img_name).replace("__SEED__", str(seed))
    try:
        resp = _post(f"{base}/prompt", json.dumps({"prompt": json.loads(wf)}).encode(),
                     {"Content-Type": "application/json"})
        pid = resp["prompt_id"]
        for _ in range(120):
            time.sleep(2)
            with urllib.request.urlopen(f"{base}/history/{pid}", timeout=30) as r:
                hist = json.loads(r.read().decode("utf-8"))
            if pid in hist:
                break
        else:
            return {"status": "error", "reason": "ComfyUI 2 分钟未出图"}
        outs = hist[pid]["outputs"]
        for node in outs.values():
            for im in node.get("images", []):
                q = urllib.request.urlencode({"filename": im["filename"],
                                              "subfolder": im.get("subfolder", ""),
                                              "type": im.get("type", "output")})
                with urllib.request.urlopen(f"{base}/view?{q}", timeout=60) as r:
                    (task_dir(order.task_id) / "result.png").write_bytes(r.read())
                return {"status": "done", "path": str(task_dir(order.task_id) / "result.png")}
    except Exception as e:
        return {"status": "error", "reason": f"ComfyUI 执行失败：{e}"}
    return {"status": "error", "reason": "ComfyUI 无输出节点"}


# ---------------- 长任务：RVC 翻唱（挂后台，逐次轮询） ----------------
def run_rvc(order: WorkOrder) -> dict:
    """提交后自己轮询，直到出音频。默认端口 18888，与现有 RVC 推理服务一致。

    接口约定（可用环境变量改路径）：
      提交 POST /submit  {text, ref_audio?, input_audio?}  -> {job_id}
      查询 GET  /status?job_id=...  -> {state: running|done|failed, url|audio|output_path}
    """
    base = os.environ.get("SHIHAI_RVC", "http://127.0.0.1:18888").rstrip("/")
    submit_path = os.environ.get("SHIHAI_RVC_SUBMIT", "/submit")
    status_path = os.environ.get("SHIHAI_RVC_STATUS", "/status")
    interval = int(os.environ.get("SHIHAI_RVC_POLL", "5"))
    deadline_s = int(os.environ.get("SHIHAI_RVC_DEADLINE", "1800"))

    payload = {"text": order.goal, "task_id": order.task_id}
    if order.ref_images:
        payload["ref_audio"] = order.ref_images[0]
    if order.input_files:
        payload["input_audio"] = order.input_files[0]

    try:
        resp = _post(f"{base}{submit_path}", json.dumps(payload, ensure_ascii=False).encode(),
                     {"Content-Type": "application/json"}, timeout=60)
    except Exception as e:
        return {"status": "unconfigured", "reason": f"RVC 未连上（{base}）：{e}"}

    jid = resp.get("job_id") or resp.get("id") or resp.get("task_id")
    if not jid:
        return {"status": "error", "reason": f"提交返回里没有 job id：{str(resp)[:120]}"}

    d = task_dir(order.task_id)
    t0 = time.time()
    while time.time() - t0 < deadline_s:
        time.sleep(interval)
        try:
            with urllib.request.urlopen(
                    f"{base}{status_path}?job_id={urllib.request.quote(str(jid))}", timeout=30) as r:
                st = json.loads(r.read().decode("utf-8"))
        except Exception:
            continue  # 一次查询失败不算失败，继续等
        state = str(st.get("state") or st.get("status") or "").lower()
        if state in ("failed", "error"):
            return {"status": "error", "reason": f"RVC 执行失败：{str(st)[:120]}"}
        if state in ("done", "success", "finished", "completed"):
            src = st.get("url") or st.get("audio") or st.get("output_path") or st.get("path")
            if not src:
                return {"status": "error", "reason": "完成但没给音频地址"}
            out = d / "result.wav"
            try:
                if str(src).startswith("http"):
                    with urllib.request.urlopen(src, timeout=120) as r:
                        out.write_bytes(r.read())
                else:
                    import shutil
                    shutil.copy2(src, out)
            except Exception as e:
                return {"status": "error", "reason": f"取音频失败：{e}"}
            return {"status": "done", "path": str(out)}
    return {"status": "error", "reason": f"RVC {deadline_s}s 未完成"}


# ---------------- 人工投放：保底通道 ----------------
def run_manual(order: WorkOrder) -> dict:
    d = task_dir(order.task_id)
    (d / "README_人看.txt").write_text(
        f"目标：{order.goal}\n输出：{order.output_spec}\n参考图：{order.ref_images or '无'}\n"
        f"把产物放回本目录，文件名以 result 开头。", encoding="utf-8")
    return {"status": "manual", "dir": str(d)}


RUNNERS = {
    "local": run_local,
    "handoff": run_handoff,
    "trae": run_trae,
    "http_image": run_http_image,
    "comfy_image": run_comfy_image,
    "rvc": run_rvc,
    "manual": run_manual,
}

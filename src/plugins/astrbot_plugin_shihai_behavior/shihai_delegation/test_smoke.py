"""冒烟测试：不联网、不开 GUI，验证闸门与验收是否真的起作用。

跑法：python -m shihai_delegation.test_smoke
"""
import os
import shutil
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="shihai_"))
os.environ["SHIHAI_OUT"] = str(TMP / "out")
os.environ["SHIHAI_STATE"] = str(TMP / "state")
os.environ["SHIHAI_REF_ROOTS"] = str(TMP / "assets")

from PIL import Image  # noqa: E402

from . import collector, service, workorder as wo  # noqa: E402

(TMP / "assets").mkdir(parents=True, exist_ok=True)
refimg = TMP / "assets" / "ref.png"
canvas = Image.new("RGB", (640, 480), (30, 60, 200))
px = canvas.load()
# 给它一点纹理，避免被当成纯色
for x in range(0, 640, 4):
    for y in range(0, 480, 4):
        px[x, y] = (200, 120, 40)
canvas.save(refimg)


def case(name, fn):
    try:
        fn()
        print(f"  ✅ {name}")
        return True
    except AssertionError as e:
        print(f"  ❌ {name}: {e}")
        return False


def t_text_handoff():
    r = service.dispatch("写一份今日待办", deliver="text", executor="handoff", max_wait_s=1)
    assert r["task_id"], r
    d = wo.task_dir(r["task_id"])
    assert (d / "READY").exists(), "应生成 READY 标记"
    (d / "result.md").write_text("今天三件事：" + "买菜、取件、写周报。" * 40, encoding="utf-8")
    got = collector.collect(r["task_id"], "text", timeout=2)
    assert got["ok"], got


def t_text_too_short():
    r = service.dispatch("写点东西", deliver="text", executor="handoff", max_wait_s=1)
    d = wo.task_dir(r["task_id"])
    (d / "result.md").write_text("好", encoding="utf-8")
    got = collector.collect(r["task_id"], "text", timeout=2)
    assert not got["ok"], "过短应被拒"
    assert "过短" in got["reason"], got["reason"]


def t_image_ok_with_ref():
    r = service.dispatch("给海报配一张图", deliver="image", executor="manual",
                         ref_images=[str(refimg)], max_wait_s=1)
    d = wo.task_dir(r["task_id"])
    assert (d / "ref" / "ref.png").exists(), "参考图应被拷进工单目录"
    img = Image.open(d / "ref" / "ref.png").convert("RGB")
    img.save(d / "result.png")
    got = collector.collect(r["task_id"], "image", timeout=2)
    assert got["ok"], got
    assert got["meta"]["w"] == 640, got["meta"]


def t_image_flat_rejected():
    r = service.dispatch("纯色图", deliver="image", executor="manual", max_wait_s=1)
    d = wo.task_dir(r["task_id"])
    Image.new("RGB", (512, 512), (255, 255, 255)).save(d / "result.png")
    got = collector.collect(r["task_id"], "image", timeout=2)
    assert not got["ok"], "纯色图应被拒"


def t_path_escape():
    import sys as _sys

    from pathlib import Path as _P

    # 2026-12-11：原来用 /etc/passwd 做样本，Linux 上存在、Windows 上不存在，
    # 于是先撞 FILE_NOT_FOUND，白名单根本没被考到。改用解释器自身路径：
    # 一定存在，且一定在仓库外，才会真正触发 realpath 比对。
    outside = str(_P(_sys.executable).resolve())
    r = service.dispatch("读系统文件", deliver="text", executor="handoff", input_files=[outside])
    assert not r["ok"] and "ACCESS_DENIED" in r["reason"], r
    r = service.dispatch("越界参考图", deliver="image", executor="manual", ref_images=[outside])
    assert not r["ok"] and "ACCESS_DENIED" in r["reason"], r


def t_duplicate():
    tid = wo.make_task_id()
    service.dispatch("第一单", deliver="text", executor="handoff", task_id=tid, max_wait_s=1)
    r = service.dispatch("第二单", deliver="text", executor="handoff", task_id=tid)
    assert not r["ok"] and "DUPLICATE" in r["reason"], r


def t_sensitive():
    r = service.dispatch("写配置", deliver="text", executor="handoff", max_wait_s=1)
    d = wo.task_dir(r["task_id"])
    (d / "result.md").write_text("key 是 sk-" + "a" * 24 + "，记得保密。" * 20, encoding="utf-8")
    got = collector.collect(r["task_id"], "text", timeout=2)
    assert not got["ok"] and "敏感" in got["reason"], got


def t_quota():
    from . import ledger
    used = 3 - ledger.quota_left("image")           # 前面已消耗的张数
    os.environ["SHIHAI_QUOTA_IMAGE"] = str(used + 1)
    r1 = service.dispatch("画一", deliver="image", executor="manual", max_wait_s=1)
    assert r1["task_id"], r1
    r2 = service.dispatch("画二", deliver="image", executor="manual", max_wait_s=1)
    assert not r2["ok"] and "配额" in r2["reason"], r2


def _writer(path, text, delay=0.5, wait_dir=40):
    """等工单目录出现后再写——不预建目录，否则会被判重复派单。"""
    import threading, time
    def go():
        time.sleep(delay)
        import pathlib
        pth = pathlib.Path(path)
        deadline = time.time() + wait_dir
        while time.time() < deadline and not pth.parent.exists():
            time.sleep(0.2)
        if not pth.parent.exists():
            raise RuntimeError(f"目录未出现：{pth.parent}")
        pth.write_text(text, encoding="utf-8")
    threading.Thread(target=go, daemon=True).start()


def t_pipeline_pass():
    from . import pipeline
    base = wo.make_task_id()
    _writer(wo.task_dir(base + "-s1") / "result.md", "草稿内容：" + "这是一份草稿。" * 60)
    _writer(wo.task_dir(base + "-s2") / "result.md",
            "结论：通过\n问题：无\n建议：可直接交付", delay=2.0)
    r = pipeline.run_pipeline("整理笔记", deliver="text", base_id=base, max_wait_s=8)
    assert r["ok"], r
    assert (wo.task_dir(base) / "result.md").exists(), "复核通过才应定稿到父目录"


def t_pipeline_fail():
    from . import pipeline
    base = wo.make_task_id()
    _writer(wo.task_dir(base + "-s1") / "result.md", "草稿：" + "内容。" * 80)
    _writer(wo.task_dir(base + "-s2") / "result.md",
            "结论：不通过\n问题：事实无来源\n建议：补引用", delay=2.0)
    r = pipeline.run_pipeline("整理笔记", deliver="text", base_id=base, max_wait_s=8)
    assert not r["ok"] and "复核未通过" in r["reason"], r
    assert not (wo.task_dir(base) / "result.md").exists(), "不通过不应定稿"


def t_pipeline_ambiguous():
    from . import pipeline
    base = wo.make_task_id()
    _writer(wo.task_dir(base + "-s1") / "result.md", "草稿：" + "内容。" * 80)
    _writer(wo.task_dir(base + "-s2") / "result.md", "看起来还行吧，我再想想。", delay=2.0)
    r = pipeline.run_pipeline("整理笔记", deliver="text", base_id=base, max_wait_s=8)
    assert not r["ok"], "结论含糊应判不通过（保守）"


def t_queue_async():
    from . import queue
    import time
    queue.start(1)
    tid = wo.make_task_id()
    _writer(wo.task_dir(tid) / "result.md", "后台产物：" + "办完了。" * 60, delay=1.0)
    jid = queue.enqueue("dispatch", {"goal": "后台写一段", "deliver": "text",
                                     "executor": "handoff", "task_id": tid, "max_wait_s": 8})
    assert queue.job(jid)["state"] in ("pending", "running"), "入队应立即返回"
    for _ in range(40):
        st = queue.job(jid)
        if st["state"] in ("done", "failed"):
            break
        time.sleep(0.5)
    st = queue.job(jid)
    assert st["state"] == "done", st
    assert st["result"]["ok"], st["result"]


def t_rvc_unconfigured():
    os.environ["SHIHAI_RVC"] = "http://127.0.0.1:9"   # 死端口
    r = service.dispatch("唱一段", deliver="audio", executor="rvc", max_wait_s=1)
    assert not r["ok"] and "未连上" in r["reason"], r


def t_progress_line():
    from . import queue
    import time
    queue.start(1)
    tid = wo.make_task_id()
    _writer(wo.task_dir(tid) / "result.md", "产物：" + "办完了。" * 60, delay=3.0)
    jid = queue.enqueue("dispatch", {"goal": "整理这篇长笔记", "deliver": "text",
                                     "executor": "handoff", "task_id": tid, "max_wait_s": 10})
    p1 = queue.progress(jid)
    assert p1["state"] in ("pending", "running"), p1
    assert "排队" in p1["line"] or "还在" in p1["line"], p1["line"]
    for _ in range(40):
        p2 = queue.progress(jid)
        if p2["state"] == "done":
            break
        time.sleep(0.5)
    assert p2["state"] == "done" and p2["line"] == "好了", p2


def t_recover():
    from . import queue
    import sqlite3
    jid = queue.enqueue("dispatch", {"goal": "x", "deliver": "text", "executor": "manual"})
    c = sqlite3.connect(str(Path(os.environ["SHIHAI_STATE"]) / "jobs.db"))
    c.execute("UPDATE jobs SET state='running', attempt=1, started=0 WHERE id=?", (jid,))
    c.commit(); c.close()
    out = queue.recover()
    assert out["requeued"] >= 1, out


def t_ledger():
    import time
    p = Path(os.environ["SHIHAI_STATE"]) / f"delegation-{time.strftime('%Y%m%d')}.jsonl"
    assert p.exists() and p.read_text(encoding="utf-8").strip(), "账本应有记录"


print("识海委派层 · 冒烟测试")
ok = all([
    case("文字工单：手递手 → 产物验收通过", t_text_handoff),
    case("过短文本被拒", t_text_too_short),
    case("生图（带参考图）通过，且参考图落进工单目录", t_image_ok_with_ref),
    case("纯色图被拒", t_image_flat_rejected),
    case("越界路径被拦（仓库外文件）", t_path_escape),
    case("重复 task_id 被拒", t_duplicate),
    case("敏感串被拒", t_sensitive),
    case("当日配额用尽后拒单", t_quota),
       case("流水线：生成→审核通过→定稿", t_pipeline_pass),
    case("流水线：审核不通过→不定稿", t_pipeline_fail),
    case("流水线：结论含糊按不通过", t_pipeline_ambiguous),
    case("队列：后台执行不阻塞调用方", t_queue_async),
    case("RVC 未配置时明确报错（不崩）", t_rvc_unconfigured),
    case("进度话术：还在做 / 好了", t_progress_line),
    case("重启恢复：僵死任务回队列", t_recover),
    case("账本有记录", t_ledger),
])
shutil.rmtree(TMP, ignore_errors=True)
print("\n结果：", "全部通过" if ok else "有失败项")
raise SystemExit(0 if ok else 1)

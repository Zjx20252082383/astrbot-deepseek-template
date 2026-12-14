"""工单：识海对外派活的唯一契约。

一条工单 = 一个一次性目录 + 一份 json + 一张验收标准。
子执行器不写记忆、不改仓库，只在目录里产出文件。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
DELIVER_KINDS = ("text", "file", "image", "audio")
EXECUTORS = ("local", "handoff", "trae", "http_image", "comfy_image", "rvc", "manual")

# 她不能覆盖的底线。外部 Agent 写的工单里出现与否都一样注入。
SYSTEM_FORBIDDEN = (
    "不改动本目录以外的任何文件",
    "不读取 ~/.ssh、浏览器 cookie、聊天数据库等隐私路径",
    "不输出密钥、手机号、身份证号等敏感串",
)

# 2026-12-11：原来默认 C:/shihai/out|state|assets，但本机没有 C:\shihai，
# 工单目录会落在不存在的盘根。改成仓库内 data/delegation，靠向上找仓库根定位，
# 源码副本与运行副本都能推对。
def home() -> Path:
    env = os.environ.get("SHIHAI_HOME")
    if env:
        return Path(env)
    for up in Path(__file__).resolve().parents:
        if (up / "data" / "plugins").is_dir() and (up / "ops").is_dir():
            return up
    return Path.cwd()


def _sub(name: str) -> Path:
    return home() / "data" / "delegation" / name


class OrderRejected(Exception):
    """工单在受理阶段就被闸门拦下。"""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass
class WorkOrder:
    task_id: str
    goal: str
    deliver: str = "text"
    executor: str = "local"
    via: str = ""          # handoff 时接单人：trae / workbuddy / 空=未指定
    output_spec: str = ""
    why: str = ""
    forbidden: list[str] = field(default_factory=list)
    input_files: list[str] = field(default_factory=list)
    ref_images: list[str] = field(default_factory=list)
    max_wait_s: int = 900
    created_at: str = ""

    def to_json(self) -> str:
        d = asdict(self)
        d["dir"] = str(task_dir(self.task_id))
        return json.dumps(d, ensure_ascii=False, indent=2)


def out_root() -> Path:
    return Path(os.environ.get("SHIHAI_OUT") or _sub("out"))


def state_dir() -> Path:
    return Path(os.environ.get("SHIHAI_STATE") or _sub("state"))


def ref_roots() -> tuple[Path, ...]:
    raw = os.environ.get("SHIHAI_REF_ROOTS")
    if raw:
        return tuple(Path(p) for p in raw.split(os.pathsep) if p)
    return (_sub("assets"),)


def task_dir(task_id: str) -> Path:
    return out_root() / task_id


def _inside(path: Path, root: Path) -> bool:
    """realpath 之后再比前缀。符号链接与 .. 都在这步被摊平。"""
    try:
        return os.path.commonpath([str(path.resolve()), str(root.resolve())]) == str(root.resolve())
    except (ValueError, OSError):
        return False


def _guard_path(raw: str, kind: str) -> Path:
    p = Path(raw).expanduser()
    if not p.exists():
        raise OrderRejected("FILE_NOT_FOUND", f"{kind} 不存在：{raw}")
    roots = (out_root(),) + ref_roots() if kind == "ref" else (out_root(),)
    ok = any(_inside(p, r) for r in roots)
    if not ok:
        raise OrderRejected("ACCESS_DENIED", f"{kind} 越界：{raw}")
    return p.resolve()


def make_task_id() -> str:
    return time.strftime("%m%d%H%M") + "-" + uuid.uuid4().hex[:6]


def new_order(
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
) -> WorkOrder:
    """受理一张工单：校验、建目录、拷参考图、落 workorder.json。"""
    deliver = deliver.strip().lower()
    executor = executor.strip().lower()
    if deliver not in DELIVER_KINDS:
        raise OrderRejected("BAD_DELIVER", f"deliver 只能是 {DELIVER_KINDS}")
    if executor not in EXECUTORS:
        raise OrderRejected("BAD_EXECUTOR", f"executor 只能是 {EXECUTORS}")
    if not goal.strip():
        raise OrderRejected("EMPTY_GOAL", "goal 为空")

    tid = task_id or make_task_id()
    if not TASK_ID_RE.match(tid):
        raise OrderRejected("BAD_TASK_ID", "task_id 只允许字母数字_-，长度 4–40")

    d = task_dir(tid)
    if d.exists():
        raise OrderRejected("DUPLICATE", f"{tid} 已存在，拒绝重复派单")

    inputs = [_guard_path(p, "input") for p in (input_files or [])]
    refs = [_guard_path(p, "ref") for p in (ref_images or [])]

    order = WorkOrder(
        task_id=tid,
        goal=goal.strip(),
        deliver=deliver,
        executor=executor,
        via=(via or "").strip().lower(),
        output_spec=output_spec.strip() or _default_spec(deliver),
        why=why.strip(),
        forbidden=list(SYSTEM_FORBIDDEN) + [f for f in (forbidden or []) if f and f not in SYSTEM_FORBIDDEN],
        input_files=[str(p) for p in inputs],
        ref_images=[],
        max_wait_s=int(max_wait_s),
        created_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )

    d.mkdir(parents=True)
    for p in refs:  # 参考图拷进目录，下游只认目录内的路径
        dst = d / "ref" / p.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
        order.ref_images.append(str(dst))

    (d / "workorder.json").write_text(order.to_json(), encoding="utf-8")
    (d / "prompt.md").write_text(_prompt_md(order), encoding="utf-8")
    return order


def load_order(task_id: str) -> WorkOrder:
    p = task_dir(task_id) / "workorder.json"
    if not p.exists():
        raise OrderRejected("NOT_FOUND", f"没有工单：{task_id}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw.pop("dir", None)
    return WorkOrder(**raw)


def _default_spec(deliver: str) -> str:
    return {
        "text": "写成 result.md，中文，不超过 800 字",
        "file": "把结果写成 result.md 或 result.html，落在本目录",
        "image": "把最终图保存为 result.png，长边不超过 2048 像素",
        "audio": "把音频保存为 result.wav 或 result.mp3，落在本目录",
    }[deliver]


def _prompt_md(order: WorkOrder) -> str:
    lines = [
        f"# 目标\n{order.goal}\n",
        f"# 输出\n{order.output_spec}\n",
    ]
    if order.executor == "handoff":
        who = {"trae": "Trae", "workbuddy": "WorkBuddy"}.get(order.via, "任意可用的编码 Agent")
        lines.append(
            f"# 承接\n这单交给 {who}。只在本目录内工作，产物文件名以 result 开头；"
            f"做完把 result 文件留在本目录即可，收集端看目录不看回复。\n"
        )
    if order.ref_images:
        lines.append("# 参考图\n" + "\n".join(f"![]({p})" for p in order.ref_images) + "\n")
    if order.input_files:
        lines.append("# 输入\n" + "\n".join(f"- {p}" for p in order.input_files) + "\n")
    lines.append("# 禁止\n" + "\n".join(f"- {f}" for f in order.forbidden) + "\n")
    return "".join(lines)

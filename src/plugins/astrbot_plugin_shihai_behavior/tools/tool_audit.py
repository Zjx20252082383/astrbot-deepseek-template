"""工具调用面全量审计：注册名、方法名、固定集、能不能被总机摸到。

为什么要有这个脚本（2026-12-01）：改签名连着栽了两次，两次都是"名字对不上"，
但两次的具体原因还不一样（第一次是按注册名 getattr 落空；第二次是"认本插件"
用了 __module__，而真实模块名是 `modules.toolbox`）。补丁式排查不可靠，所以把
整个工具调用面摊开一次性核对，让同类问题在装机之前就暴露。

只看源码与 AST，不 import 插件（避免拉起 astrbot、连网、读配置）。运行时那一步
交给 main.py 启动时的 `[工具网关] 别名 N 个` 日志去证。

跑法：
    & "<python>" "...\\tools\\tool_audit.py"
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
MAIN = PLUGIN / "main.py"
SKIP_PARTS = ("__pycache__", ".bak")

FAILS: list[str] = []
WARNS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  << {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def warn(name: str, detail: str = "") -> None:
    print("  [WARN] " + name + (f"  << {detail}" if detail else ""))
    WARNS.append(name)


def py_files() -> list[Path]:
    out = []
    for p in PLUGIN.rglob("*.py"):
        rel = p.relative_to(PLUGIN).as_posix()
        if any(s in rel for s in SKIP_PARTS) or rel.startswith("tools/"):
            continue
        out.append(p)
    return sorted(out)


def decorator_name(dec: ast.AST) -> str | None:
    """从 @filter.llm_tool("x") / @filter.llm_tool(name="x") 里取注册名。"""
    if not isinstance(dec, ast.Call):
        return None
    f = dec.func
    fname = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
    if fname != "llm_tool":
        return None
    if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
        return dec.args[0].value
    for kw in dec.keywords:
        if kw.arg == "name" and isinstance(kw.value, ast.Constant):
            return str(kw.value.value)
    return None  # 没写名字 = 用函数名，交给调用方补


def collect() -> tuple[list[dict], dict[str, list[str]]]:
    rows: list[dict] = []
    bases: dict[str, list[str]] = {}
    for path in py_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as e:
            FAILS.append(f"{path.name} 语法错误 {e}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases[node.name] = [ast.unparse(b).split(".")[-1] for b in node.bases]
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            reg = None
            for dec in node.decorator_list:
                reg = decorator_name(dec)
                if reg:
                    break
            if reg is None:
                continue
            rows.append({
                "file": path.relative_to(PLUGIN).as_posix(),
                "line": node.lineno,
                "class": _owning_class(tree, node) or "?",
                "method": node.name,
                "reg": reg,
                "async": isinstance(node, ast.AsyncFunctionDef),
            })
    return rows, bases


def _owning_class(tree: ast.AST, target: ast.AST) -> str | None:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                if child is target:
                    return node.name
    return None


def class_inherits(cls: str, base: str, bases: dict[str, list[str]],
                   seen: set[str] | None = None) -> bool:
    """cls 是否（直接或间接）继承自 base。"""
    if cls == base:
        return True
    seen = seen or set()
    if cls in seen:
        return False
    seen.add(cls)
    return any(class_inherits(b, base, bases, seen) for b in bases.get(cls, []))


def literal_frozensets(path: Path) -> dict[str, set[str]]:
    """从源码里静态抠出 NAME = frozenset(("a", "b")) 这类名单。"""
    out: dict[str, set[str]] = {}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        tgt = node.targets[0]
        if not isinstance(tgt, ast.Name) or not isinstance(node.value, ast.Call):
            continue
        fn = node.value.func
        if (getattr(fn, "id", "") or getattr(fn, "attr", "")) not in ("frozenset", "set", "tuple"):
            continue
        vals = set()
        for elt in ast.walk(node.value):
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                vals.add(elt.value)
        if vals:
            out[tgt.id] = vals
    return out


def _find_registration(root: Path, name: str) -> str | None:
    """在 data\\plugins 下找这个工具名是谁注册的（显式命名或函数同名）。"""
    for p in root.rglob("*.py"):
        rel = p.as_posix()
        if "/tools/" in rel or ".bak" in rel:
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if decorator_name(dec) == name:
                        return f"{p.relative_to(root).as_posix()}:{node.lineno}"
                # 没写名字的 @llm_tool 用函数名注册
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call):
                        f = dec.func
                        fn = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                        if fn == "llm_tool" and not dec.args and not any(
                                k.arg == "name" for k in dec.keywords):
                            if node.name == name:
                                return f"{p.relative_to(root).as_posix()}:{node.lineno}"
    return None


def _find_in_framework(name: str) -> str | None:
    """AstrBot 框架内建工具（web_search_bocha / send_message_to_user 这类）。"""
    try:
        import astrbot
        root = Path(astrbot.__file__).resolve().parent
    except Exception:  # noqa: BLE001
        return None
    for p in root.rglob("*.py"):
        try:
            txt = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if name in txt:
            for ln, line in enumerate(txt.splitlines(), 1):
                if name in line:
                    return f"astrbot/{p.relative_to(root).as_posix()}:{ln}"
    return None


def _call_tool_doc_names() -> set[str]:
    """从 call_tool 的说明文字里抠出它点名的工具（a=b / a/b=c 两种写法）。"""
    out: set[str] = set()
    try:
        tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    except SyntaxError:
        return out
    doc = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "call_tool":
            doc = ast.get_docstring(node) or ""
            break
    if not doc:
        return out
    skip = {"args", "arg", "json", "text", "name", "string", "event", "name="}
    for line in doc.splitlines():
        if "=" not in line:
            continue
        for chunk in line.split("；"):
            lhs = chunk.split("=", 1)[0]
            for tok in lhs.replace("/", " ").split():
                tok = tok.strip("，。、,()（）")
                if re.fullmatch(r"[a-z][a-z0-9_]{3,}", tok) and tok not in skip:
                    out.add(tok)
    return out


def main() -> int:
    rows, bases = collect()
    print(f"扫描插件目录：{PLUGIN}")
    print(f"注册的工具总数：{len(rows)}\n")

    print("A1 注册名是否唯一")
    regs = [r["reg"] for r in rows]
    dup = {x for x in regs if regs.count(x) > 1}
    check("没有重复注册名", not dup, "重复：" + "、".join(sorted(dup)))

    print("\nA2 注册名 ≠ 方法名 的清单（这批必须能被总机按注册名摸到）")
    mismatch = [r for r in rows if r["reg"] != r["method"]]
    print(f"  共 {len(mismatch)} 个（占 {len(mismatch) * 100 // max(1, len(rows))}%）：")
    for r in mismatch:
        print(f"    {r['reg']:<28} <- {r['class']}.{r['method']}  ({r['file']}:{r['line']})")
    check("清单已全量列出", True)

    print("\nA3 每个注册名都必须有个能被 self 调到的实现")
    main_cls = None
    try:
        tree = ast.parse(MAIN.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(
                isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef)) and c.name == "call_tool"
                for c in node.body
            ):
                main_cls = node.name
                break
    except SyntaxError:
        pass
    check("找到插件主类（带 call_tool 的那个）", bool(main_cls), str(main_cls))
    unreachable = [r for r in rows if main_cls and not class_inherits(main_cls, r["class"], bases)]
    check("全部注册工具都在主类继承链上", not unreachable,
          "、".join(f"{r['reg']}@{r['class']}" for r in unreachable))
    if unreachable:
        for r in unreachable:
            print(f"    × {r['reg']} 定义在 {r['class']}（{r['file']}:{r['line']}），self 摸不到")

    print("\nA4 固定集 / 按需集里有没有写错的名字")
    pin: set[str] = set()
    for f in py_files():
        for k, v in literal_frozensets(f).items():
            if "PINNED" in k or "SEARCH_ON_DEMAND" in k:
                pin |= v
                print(f"  {f.relative_to(PLUGIN).as_posix()} 的 {k}：{len(v)} 项")
    others = sorted(pin - set(regs))
    # 固定集允许放别的插件注册的工具（搜索、手机、记忆在别的插件里），
    # 也允许放 AstrBot 内建工具。所以「不在本插件」不算错，
    # 只有「插件树 + 框架里都找不到」才算拼错/死名。
    plugins_root = PLUGIN.parent
    nowhere, foreign = [], {}
    for n in others:
        hit = _find_registration(plugins_root, n) or _find_in_framework(n)
        if hit:
            foreign[n] = hit
        else:
            nowhere.append(n)
    check("固定集里没有全仓库都找不到的名字", not nowhere, "、".join(nowhere))
    if foreign:
        print(f"  属于别的插件/框架（合法，靠 call_tool 或它自己的下发）：{len(foreign)} 项")
        for n, where in sorted(foreign.items()):
            print(f"    {n} <- {where}")
    if nowhere:
        for d in nowhere:
            print(f"    × {d} 全仓库没有注册（拼错或改名残留）")
    not_pinned = sorted(set(regs) - pin)
    print(f"  未进固定集、只能走 call_tool 的：{len(not_pinned)} 个")
    print("    " + "、".join(not_pinned[:20]) + (" …" if len(not_pinned) > 20 else ""))

    print("\nA5 总机可达性推演（按新版「源文件 + 定义首行」身份键）")
    if main_cls:
        # 每个注册工具的源文件都必须在插件目录内，否则 _owned 会拒。
        outside = [r for r in rows if r["file"].startswith("..")]
        check("所有实现都在插件目录内", not outside, str(outside))
        # 身份键（文件, 行号）必须唯一，否则同名同键会被串掉。
        keys = [(r["file"], r["line"]) for r in rows]
        dupkey = {k for k in keys if keys.count(k) > 1}
        check("身份键（文件,首行）唯一", not dupkey, str(dupkey))

    print("\nA6 其它「按变量名取工具实现」的地方（不该存在第二套）")
    allowed = {"modules/tool_gateway.py", "modules/tool_registry.py"}
    gws = dispatch_like = 0
    for f in py_files():
        rel = f.relative_to(PLUGIN).as_posix()
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not re.search(r"tool|resolve|dispatch|exec", fn.name, re.I):
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                if (getattr(node.func, "id", "") or getattr(node.func, "attr", "")) != "getattr":
                    continue
                if len(node.args) < 2 or isinstance(node.args[1], ast.Constant):
                    continue  # getattr(x, "字段") 是读数据，不是找实现
                if rel in allowed:
                    gws += 1
                else:
                    dispatch_like += 1
                    warn(f"{rel}:{node.lineno} {fn.name} 自己在按变量取实现")
    check("按变量取实现的只有 gateway/registry 两家",
          gws > 0 and dispatch_like == 0, f"gateway+registry {gws} 处，别处 {dispatch_like} 处")

    print("\nA7 总机说明文字里点到的工具名，是否都真实存在")
    doc_names = _call_tool_doc_names()
    print(f"  说明里点到 {len(doc_names)} 个：" + "、".join(sorted(doc_names)[:12]) +
          (" …" if len(doc_names) > 12 else ""))
    bad = []
    for n in sorted(doc_names):
        if n in regs:
            continue
        if _find_registration(plugins_root, n) or _find_in_framework(n):
            continue
        bad.append(n)
    check("说明里没有过期的名字", not bad, "、".join(bad))
    if bad:
        for b in bad:
            print(f"    × {b} 已不存在，她照着写会得到「没有这个工具」")

    print("\nA8 说明文字 / 固定集里有没有点到「禁用集」里的名字")
    deny: set[str] = set()
    for f in py_files():
        for k, v in literal_frozensets(f).items():
            if "DENY" in k:
                deny |= v
    print(f"  禁用集 {len(deny)} 项（每轮请求前从工具表摘掉，她也调不到）")
    clash = sorted((doc_names | pin) & deny)
    check("没把禁用集里的名字当成可用工具", not clash, "、".join(clash))
    if clash:
        for c in clash:
            print(f"    × {c} 名字写着，但它已被摘掉，照写必然失败")

    print("\n" + "=" * 66)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：" + "；".join(FAILS))
        return 1
    print("全部通过。" + (f"（{len(WARNS)} 条提醒见上）" if WARNS else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

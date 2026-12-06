"""工具网关：让「没下发的工具」仍然可调。

为什么需要它（2026-11-21）：把工具集固定成一小把、才能让工具块进前缀缓存；
但固定之后，没下发的工具模型根本看不见，能力就真丢了。这里给一个固定的
「总机」工具，schema 只有几十个 token，按名字把调用转给真正的实现。

纪律：
  · 只转给本插件自己的实现（按函数 __module__ 判定），不碰框架/别的插件的私有实现；
  · 参数用 json 传，避免每个工具都配一套 schema；
  · 名字写错时把可用清单一起返回（宁可一次失败就拿到菜单，不要连续盲猜）；
  · 任何异常都转成一句话返回给模型，不许把栈抛进对话。
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Callable, Iterable

try:  # 正常作为包成员导入
    from . import tool_registry as registry
except ImportError:  # 自测脚本按文件路径单独加载时
    import tool_registry as registry

MENU_LIMIT = 46

# 兼容旧名：名字解析的真相源已挪到 tool_registry，网关只做转发。
_owned = registry.owned
registered_names = registry.registered_names
alias_map = registry.alias_map


def parse_args(raw: Any) -> dict:
    """把模型给的参数解析成 dict。空串/None/非法都当空参数。"""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    s = str(raw).strip()
    if not s:
        return {}
    try:
        v = json.loads(s)
    except Exception:  # noqa: BLE001
        return {}
    return dict(v) if isinstance(v, dict) else {}


def plugin_tools(obj: Any) -> dict[str, Callable]:
    """本插件所有可作为工具调用的方法（名字 → 绑定方法）。"""
    out: dict[str, Callable] = {}
    for name in dir(obj):
        if name.startswith("_"):
            continue
        try:
            fn = getattr(obj, name)
        except Exception:  # noqa: BLE001
            continue
        if callable(fn) and registry.owned(fn) and inspect.iscoroutinefunction(fn):
            out[name] = fn
    return out


def menu(obj: Any, exclude: Iterable[str] = ()) -> str:
    """可用工具清单：名字＋一句话（取自函数注释首句）。

    列的是"她那边的名字"（注册名），不是 python 方法名——否则菜单里写着
    tool_set_signature，她照着念照样找不到。
    """
    names = sorted(plugin_tools(obj))
    aliases = registered_names(obj)
    rows = []
    seen = set(exclude)
    for n in names:
        disp = aliases.get(n) or n
        if n in seen or disp in seen:
            continue
        fn = getattr(obj, n)
        doc = (getattr(fn, "__doc__", "") or "").strip().splitlines()
        first = doc[0].strip() if doc else ""
        rows.append("%s=%s" % (disp, first[:14]))
        if len(rows) >= MENU_LIMIT:
            break
    return "；".join(rows)


def _accepts(fn: Callable) -> tuple[set[str], bool]:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return set(), True
    names = set()
    has_kw = False
    for p in sig.parameters.values():
        if p.kind is p.VAR_KEYWORD:
            has_kw = True
        elif p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY):
            names.add(p.name)
    names.discard("event")
    return names, has_kw


def resolve(obj: Any, name: str, allow: frozenset[str] | None) -> Callable | None:
    """按名字找实现。先按属性名，再按"注册名 → 方法"的别名表。

    allow 给了就按名单（名单里可以是注册名，也可以是 python 名）；
    没给就只认本插件的。
    """
    if not name:
        return None
    fn = getattr(obj, name, None)
    if not callable(fn):
        fn = alias_map(obj).get(name)
    if not callable(fn):
        return None
    if allow is not None:
        py = getattr(getattr(fn, "__func__", fn), "__name__", "")
        if name not in allow and py not in allow:
            return None
    return fn if _owned(fn) else None


async def dispatch(obj: Any, name: str, args: dict, allow: frozenset[str] | None,
                   event: Any) -> str:
    """执行一次转发调用。name 为空时返回菜单。"""
    if not name:
        return "可用工具：%s" % menu(obj, exclude=("call_tool",))
    fn = resolve(obj, name, allow)
    if fn is None:
        return ("没有这个工具：%s。可用工具：%s"
                % (name, menu(obj, exclude=("call_tool",))))
    accepted, has_kw = _accepts(fn)
    kwargs: dict = {}
    dropped = []
    for k, v in (args or {}).items():
        if has_kw or k in accepted:
            kwargs[k] = v
        else:
            dropped.append(k)
    if dropped:
        return "参数名不认识：%s；这个工具要的是 %s。" % (
            ",".join(dropped), ",".join(sorted(accepted)) or "（无）")
    try:
        out = fn(event, **kwargs)
        if inspect.isasyncgen(out):
            chunks = []
            async for piece in out:
                if piece is not None:
                    chunks.append(str(piece))
            return "".join(chunks) or "（没有输出）"
        if inspect.isawaitable(out):
            out = await out
        return str(out) if out is not None else "（没有输出）"
    except Exception as exc:  # noqa: BLE001 - 网关不许把栈甩进对话
        return "调用失败：%s: %s" % (type(exc).__name__, exc)


def selfcheck(plugin, tag: str = "", log=None) -> None:
    """启动自检：别名表建没建起来、四个关键名字能不能解析、四份名单有无死条目。

    2026-12-03 为什么要能重复跑：init 阶段本插件先于 shihai_phone / web_searcher
    注册，名单里的 phone_control、web_search* 那时确实不存在，报「不存在」是
    时序假象。加载完成后再跑一遍（tag="全部加载后"）才是真结论。
    """
    import logging

    logger = log or logging.getLogger("astrbot")
    try:
        _aliases = registry.alias_map(plugin)
        _live = registry.live_names()
        _stale = {}
        # 2026-12-06：TOOL_DENY 不参与自检。deny 名单是"预置黑名单"——凭据空、
        # 工具日后才注册都正常，名字当前不存在是设计意图，不是腐化。每次启动都为
        # 它报三条 WARN，会让真正的名单腐化被噪音淹掉。
        for _n in ("PINNED_TOOLS", "CORE_TOOLS", "SEARCH_ON_DEMAND"):
            _stale[_n] = registry.unknown_names(getattr(plugin, _n, None) or ())
        logger.info("[工具网关](%s) 注册名 %d 个 / 需别名 %d 个：%s；源码声明 %d 对",
                    tag or "-", len(_live), len(_aliases),
                    "、".join(sorted(_aliases)[:8]) or "（空）",
                    len(registry.source_pairs()))
        for _n in ("qq_set_signature", "qq_post_feed", "qq_ai_post_feed",
                   "qq_list_feeds"):
            try:
                _fn_hit = resolve(plugin, _n, None)
            except Exception:  # noqa: BLE001
                _fn_hit = None
            _lbl = "-"
            if _fn_hit is not None:
                _py = getattr(_fn_hit, "__func__", _fn_hit)
                _lbl = "%s#%s" % (getattr(_py, "__name__", "?"),
                                  registry.src_label(_py) or "-")
            _in_live = _n in _live
            if _fn_hit is not None:
                logger.info("[工具网关](%s) 可解析：%s -> %s（在注册表里=%s）",
                            tag or "-", _n, _lbl, _in_live)
            else:
                logger.warning("[工具网关](%s) 解析不了 %s（注册表里=%s）"
                               " —— 她一喊这个就会回「没有这个工具」",
                               tag or "-", _n, _in_live)
        for _n, _miss in _stale.items():
            if _miss:
                logger.warning("[工具网关](%s) %s 里 %d 个名字当前不存在：%s",
                               tag or "-", _n, len(_miss), "、".join(_miss))
        if not any(_stale.values()):
            logger.info("[工具网关](%s) 四份名单与注册表一致", tag or "-")
    except Exception as e:  # noqa: BLE001 - 自检不许挡住启动
        logger.warning("[工具网关](%s) 自检失败: %s %s", tag or "-", type(e).__name__, e)

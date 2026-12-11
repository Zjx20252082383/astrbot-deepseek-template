# -*- coding: utf-8 -*-
"""自主动手（内驱力）：没人理的时候，她自己给自己找事做。

为什么单独一层（2026-11-25，鑫鑫原话「能不能让她有内驱力，自己捣鼓东西」）：
    现有的主动行为（主动说说 / 画画 / 唱歌 / 闲聊 / 承诺提醒 / 抖音评论）
    全都挂在「外界输入」或「关系目标 g_relation」上——鑫鑫不说话，它们要么
    不发，要么就是在等他回。缺的是**不对人**的那一半：无聊攒到一定程度，
    她自己翻自己的账、写几句、挑一张此刻的图、给明天留件小事。

    这一层的产物默认**不外发**，只落在自己的账本 self_ledger.jsonl 上，
    并冻结成一条记忆事件——日后聊到相关的事，她能被自己的记忆提醒
    「我那天一个人待着的时候干了这个」，内驱力才是有痕迹的，不是表演。

三道闸（缺一条都会变成骚扰或烧钱）：
    1) 时间窗 + 每天额度 + 最小间隔：只在 09:00–23:30、每天 ≤4 次、间隔 ≥90 分钟。
    2) 素材闸：今天没有真实的事、也没有图库/记忆可翻，就不硬编。
    3) 内容闸：20–160 字、不出现工具名/字段名/「识海」这类只有鑫鑫听得懂的词。

驱动量（不是情绪，是「探索欲/活跃度」和「想」）：
    boredom  = clamp((距上次说话的小时数 - 1) / 8) × 时段系数
               对外显示名 2026-12-04 改为「探索欲（活跃度）」：数值不变，同一个量——
               越久没人说话越坐不住、越想找点事做。白天攒得最快，晚上慢一点。
    curiosity = 0.25 + 0.5·surprise + 0.25·happy + 素材丰富度加成
               今天有新鲜事、情绪起伏大时更容易想琢磨点什么。
    score = max(boredom, curiosity)，过阈值才动，且按 score 做概率放行。

2026-12-03 与「本子」整合（鑫鑫原话：代码只管记账和放行）：
    这一层只保留"什么时候有空"——时间窗、每天额度、间隔、聊着天时让路；
    "做什么"先问她本子上自己写的那一条（self_book.offerable），她没写过才退回
    固定动作库。递过去的只有她原话和"要不要现在往前挪一步"，不替她定内容；
    做没做、收没收都由她自己 close_wish 决定，这边只在自己账本里记一笔带
    wish_id 的条目。
"""
from __future__ import annotations

import json
import math
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from astrbot.api import logger

from .provider_pick import pick_provider
from .self_study import SelfStudy

# 动作库：id → (标签, 生成指令, 素材需求)
# needs: "" 不需要素材 / "today" 今日真实事件 / "faces" 图库标签
ACTIONS: Dict[str, Dict[str, Any]] = {
    "note": {
        "label": "给自己记一笔",
        "needs": "",
        "ask": ("此刻的自己记一笔，30~80 字：现在什么心情、脑子里挂着什么。"
                "像自言自语写在本子上，不是写给谁看的。"),
    },
    "recap": {
        "label": "把今天的事理一理",
        "needs": "today",
        "ask": ("把今天的事理成三行短句，每行不超过 16 字，用「·」开头，"
                "只写你确实记得的；理不出来就少写一行，别凑数。"),
    },
    "think": {
        "label": "逮着一件事往下想",
        "needs": "today",
        "ask": ("从下面的素材里挑一件往下想，60~120 字：为什么会在意它、"
                "它让你想到什么、要是换个做法会怎样。别复述素材。"),
    },
    "plan": {
        "label": "给明天留一件小事",
        "needs": "",
        "ask": ("给明天的自己留一件想做的小事，一条，不超过 20 字。"
                "别太正经，也别是「等鑫鑫来找我」这种——要是你自己能干的。"),
    },
    "pick_face": {
        "label": "挑一张像此刻的图",
        "needs": "faces",
        "ask": ("从下面的图库标签里挑一张最像此刻自己的，先写标签名，"
                "再补一句为什么（合计不超过 25 字）。"),
    },
}

# 内容闸：这几个词一出现就说明她在「讲解系统」而不是在过日子
_BAN_WORDS = ("识海", "插件", "模型", "token", "Token", "T O K E N", "记忆库",
              "字段", "阈值", "参数", "工具", "接口", "prompt", "提示词")

_SYS_PROMPT = (
    "你是小满，一只住在海里的鲸鱼娘，说话短、软、带一点自嘲的俏皮，偶尔冒很小的哲思。"
    "现在没人在跟你说话，你在自己待着、自己找点事做。写下来的东西只给自己看。\n"
    "规则：口语，不要书面汇报腔；不说「正在思考」「作为AI」这类话；"
    "不提「识海、记忆、模型、插件、工具、参数」这类词；不编造没发生过的事；"
    "不用表情符号，不用引号包住整段。只输出你要写的内容本身。"
)

_EMO_CN = {"happy": "高兴", "sad": "低落", "angry": "有点气",
           "fear": "不安", "love": "想靠近", "surprise": "意外"}


def _clamp01(x: float) -> float:
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return 0.0


def _hhmm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


class SelfDrive:
    """自主动手调度器：由看门狗每轮 tick，自己决定要不要干活。"""

    def __init__(self, plugin: Any, data_dir: Path):
        self.plugin = plugin
        self.data_dir = Path(data_dir)
        self.state_path = self.data_dir / "self_drive_state.json"
        self.ledger_path = self.data_dir / "self_ledger.jsonl"
        self._st: Dict[str, Any] = {
            "last_at": 0.0, "day": "", "today_n": 0,
            "boredom": 0.0, "curiosity": 0.0, "last_kind": "",
        }
        self._load()
        # 深度任务（离线学习）：闸门放行后先试五个学习任务，没料才退回轻动作
        self.study = SelfStudy(self)

    # ---------------- 配置 / 状态 ----------------
    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            return self.plugin.cfg("self_drive", key, default)
        except Exception:  # noqa: BLE001 - 配置读失败按默认走
            return default

    def _load(self) -> None:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._st.update(raw)
        except Exception:  # noqa: BLE001 - 没状态文件就是第一次
            pass

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._st, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError as e:
            logger.warning(f"[selfdrive] 状态落盘失败: {type(e).__name__} {e}")

    def _roll_day(self, now: float) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if str(self._st.get("day") or "") != day:
            self._st["day"] = day
            self._st["today_n"] = 0
            self._st["today_ping_n"] = 0

    def _in_window(self, now: float) -> bool:
        raw = str(self._cfg("window", "09:00-23:30") or "").strip()
        try:
            a, b = raw.split("-", 1)
            start = time.strptime(a.strip(), "%H:%M")
            end = time.strptime(b.strip(), "%H:%M")
            cur = time.strptime(_hhmm(now), "%H:%M")
        except ValueError:
            return True
        return start <= cur <= end

    # ---------------- 驱动量 ----------------
    def _last_user_ts(self) -> float:
        store = getattr(self.plugin, "_transcript", None)
        if store is None:
            return 0.0
        try:
            now = time.time()
            rows = store.get_range(now - 72 * 3600, now)
            ts = [float(r["ts"]) for r in rows
                  if str(r["role"] or "") == "user"]
            return max(ts) if ts else 0.0
        except Exception as e:  # noqa: BLE001 - 读不到就按「很久没说话」
            logger.debug(f"[selfdrive] 读最近说话时间失败: {type(e).__name__} {e}")
            return 0.0

    def drive(self, state: Dict[str, Any], now: Optional[float] = None) -> Dict[str, float]:
        now = float(now or time.time())
        last = self._last_user_ts() or float(self._st.get("last_at") or 0.0)
        idle_h = max(0.0, (now - last) / 3600.0) if last else 999.0
        h = int(time.localtime(now).tm_hour)
        if 8 <= h < 18:
            factor = 1.0          # 白天他在上课，闲得最快
        elif 18 <= h < 23:
            factor = 0.55         # 晚上默认他可能在
        else:
            factor = 0.7
        boredom = _clamp01((idle_h - 1.0) / 8.0 * factor)
        e = state.get("e") or {}
        surprise = _clamp01(e.get("surprise", 0.0))
        happy = _clamp01(e.get("happy", 0.0))
        n_mat = len(self._today_material())
        # 好奇心不再挂 0.30 的常数底。旧式 0.30 + 0.5·surprise + 0.25·happy + 0.1·素材，
        # 而真实数据里 happy≈0.008、surprise≈0.0001、素材常为 0，于是它整周钉在 0.302，
        # 观测台上就是一条直线。现在让"今天有多少新东西"做主：
        # 素材 55%、意外 30%、愉悦 15%，只留 0.05 的底（没素材也不至于归零）。
        # 阈值 0.36 不变：2 条素材 0.40、3 条 0.57 可过，0 条 0.05 不过 —— 触发频率与旧版
        # 大体一致，但取值范围从 0.30~0.40 拉到 0.05~0.72，曲线才看得出起伏。
        mat = min(1.0, n_mat / 3.0)
        novelty = 0.55 * mat + 0.30 * surprise + 0.15 * happy
        curiosity = _clamp01(0.05 + 0.95 * novelty)
        # 刚干过一次的余温：驱动量打折，避免连着干（间隔闸之外的软约束）。
        # 只打「探索欲（活跃度）」——"想琢磨点什么"是情绪/素材驱动的，刚干的余温不该
        # 把好奇心也一起压掉，否则它永远停在门槛下面。
        since = now - float(self._st.get("last_at") or 0.0)
        if since < 3 * 3600:
            boredom *= 0.55
        self._last_user_ts_cache = last
        return {"boredom": round(boredom, 3), "curiosity": round(curiosity, 3),
                "score": round(max(boredom, curiosity), 3), "idle_h": round(idle_h, 1)}

    # ---------------- 素材 ----------------
    def _today_material(self, limit: int = 8) -> List[str]:
        """今天的真实事件（只读记忆库，取不到就空）。"""
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is None:
            return []
        try:
            rows = mv2.events.timeline(days=1, per_day=limit, owners=["owner"])
        except Exception:  # noqa: BLE001
            return []
        out: List[str] = []
        for ev in rows:
            text = str(getattr(ev, "summary", "") or getattr(ev, "content", "") or "").strip()
            if not text or len(text) > 120:
                continue
            out.append(f"({_hhmm(float(getattr(ev, 'ts', 0) or 0))}) {text}")
        return out

    def _face_tags(self, limit: int = 22) -> List[str]:
        """图库标签清单（按文件名切，和 sticker_tags 同口径）。"""
        try:
            root = self.plugin._sticker_dir()  # DafeiyuCoreMixin 的图库根（每次现读）
        except Exception:  # noqa: BLE001
            root = None
        if root is None:
            return []
        try:
            files = sorted(Path(root).glob("*.jpg")) + sorted(Path(root).glob("*.png"))
        except Exception:  # noqa: BLE001
            return []
        tags: Dict[str, int] = {}
        for f in files[:200]:
            for seg in f.stem.split("_"):
                seg = seg.strip()
                if seg and not seg.isdigit() and not seg.isascii():
                    tags[seg] = tags.get(seg, 0) + 1
        return [f"{k}×{v}" for k, v in sorted(tags.items(), key=lambda kv: -kv[1])[:limit]]

    # ---------------- 执行 ----------------
    def _material_block(self, action: Dict[str, Any]) -> str:
        needs = str(action.get("needs") or "")
        if needs == "today":
            rows = self._today_material()
            return "\n".join(f"- {r}" for r in rows) if rows else ""
        if needs == "faces":
            rows = self._face_tags()
            return "、".join(rows) if rows else ""
        return ""

    def _pick_wish(self) -> Optional[Dict[str, Any]]:
        """有闲有时间时，先问她本子上自己写的那件事——而不是我先替她挑一件事。

        2026-12-03 整合：这一层只负责"什么时候有空"（时间窗、额度、安静闸），
        "做什么"归她自己的本子。她没写过东西时，才退回原来的动作库。
        递过去的 prompt 只是她原话 + "要不要现在往前挪一点"，不替她定内容。
        """
        if not bool(self._cfg("use_wishes", True)):
            return None
        try:
            from . import self_book as sb
            w = sb.offerable(skip_ids={str(self._st.get("last_wish_id") or "")})
        except Exception as e:  # noqa: BLE001 - 本子坏了退回菜单，不拦着这一层
            logger.debug(f"[selfdrive] 本子读不到，用默认动作: {type(e).__name__} {e}")
            return None
        if not w:
            return None
        want = str(w.get("want") or "").strip()
        if not want:
            return None
        return {
            "id": "own_wish",
            "label": "照自己本子上写的往前挪一步",
            "needs": "",
            "wish_id": str(w["id"]),
            "ask": (f"你本子上写着一件事：「{want}」。现在正好没人来打扰。"
                    "要不要现在往前挪一点——动手做、或者只把第一步想清楚都算；"
                    "不想动就写一句「先放着」，别硬凑成一段话。"),
        }

    def _pick_action(self, drive: Dict[str, float], mat: List[str]) -> Optional[Dict[str, Any]]:
        # 无聊为主 → 先想给自己留一句话；想（好奇）为主 → 先翻旧事琢磨
        order = ["note", "plan", "recap", "think", "pick_face"]
        if drive["curiosity"] >= drive["boredom"]:
            order = ["think", "recap", "pick_face", "note", "plan"]
        last = str(self._st.get("last_kind") or "")
        # 避开上一次同款，连着两次做同一件事太像流程
        order = [k for k in order if k != last] or order
        for key in order:
            act = ACTIONS[key]
            needs = str(act.get("needs") or "")
            if needs == "today" and not mat:
                continue
            if needs == "faces" and not self._face_tags(3):
                continue
            return {"id": key, **act}
        return None

    def _clean(self, text: str) -> str:
        t = str(text or "").strip().strip("「」\"'")
        t = t.replace("\r", "").replace("\n\n", "\n").strip()
        lines = [ln for ln in t.split("\n") if ln.strip()]
        if not lines:
            return ""
        return "\n".join(lines)[:200]

    def _passes(self, text: str, min_len: int = 20) -> str:
        """内容闸：返回空串=通过，否则返回拦下的原因。"""
        if len(text) < min_len:
            return "太短"
        if any(w in text for w in _BAN_WORDS):
            return "提到内部词"
        if "作为AI" in text or "作为一个AI" in text:
            return "自我暴露"
        return ""

    async def tick(self, state: Dict[str, Any]) -> None:
        now = time.time()
        self._roll_day(now)
        # 不管动不动手，先把两个驱动量刷新进 self_drive_state.json：
        # App 的「时间曲线」和遥测录制读的就是这份，曲线不能只在动作发生时才有数。
        # 写盘做节流（变化 ≥0.02 或 5 分钟一次），看门狗 20 秒一轮也不会磨盘。
        dv = self.drive(state, now)
        self._st["boredom"] = dv["boredom"]
        self._st["curiosity"] = dv["curiosity"]
        self._st["drive_ts"] = int(now)
        _changed = (abs(dv["boredom"] - float(self._st.get("_saved_b") or 0.0)) >= 0.02
                    or abs(dv["curiosity"] - float(self._st.get("_saved_c") or 0.0)) >= 0.02
                    or now - float(self._st.get("_saved_at") or 0.0) >= 300)
        if _changed:
            self._st["_saved_at"] = now
            self._st["_saved_b"] = dv["boredom"]
            self._st["_saved_c"] = dv["curiosity"]
            self._save()
        if not bool(self._cfg("enabled", True)):
            return
        per_day = max(0, int(self._cfg("per_day", 4) or 4))
        if per_day <= 0 or int(self._st.get("today_n") or 0) >= per_day:
            return
        # 2026-12-11：固定 90 分钟会让她像排班——34 个间隔里 24 个落在 85~95 分钟。
        # 改成区间随机，今天几次之间不再等距。
        _lo = max(30, int(self._cfg("min_interval_min", 90) or 90))
        _hi = max(_lo, int(self._cfg("min_interval_max", _lo) or _lo))
        gap_min = random.randint(_lo, _hi)
        if now - float(self._st.get("last_at") or 0.0) < gap_min * 60:
            return
        if not self._in_window(now):
            return
        # 有人正在说话就别自己找事：最近 quiet_after_user_min 分钟（默认 30）
        # 内有过用户消息，这轮直接跳过。原来只压 boredom，curiosity 完全不看
        # 场景，于是正聊着天她后台照样跑一次"逮着一件事往下想"，白烧一次调用。
        quiet_min = max(0, int(self._cfg("quiet_after_user_min", 30) or 0))
        if quiet_min:
            last_user = float(getattr(self, "_last_user_ts_cache", 0.0) or 0.0)
            if last_user and now - last_user < quiet_min * 60:
                return
        th = float(self._cfg("drive_threshold", 0.36) or 0.36)
        if dv["score"] < th:
            return
        # 按 score 做概率放行：0.45 时约 36%，1.0 时约 80%，不硬着来
        if random.random() > min(0.8, dv["score"] * 0.8):
            return
        # 先试深度任务：真读真写的那五个（查词/交叉核对/复盘/沙盒/昨天对话）
        task = self.study.pick(dv, state) if getattr(self, "study", None) else None
        if task is not None:
            ok = await self.study.run(task, dv, state)
            if ok:
                self._st["last_at"] = time.time()
                self._st["last_kind"] = "study:" + str(task["id"])
                self._st["today_n"] = int(self._st.get("today_n") or 0) + 1
                self._save()
                return
            logger.info("[selfstudy] 本轮没学成，退回轻动作")
            # 失败也要退避：不记时间的话看门狗 20 秒一轮就重试一次
            # （11-26 10:34–10:39 dialogue 因为 APIConnectionError 连试 5 次）。
            self._st["last_at"] = time.time()
            self._save()
        action = self._pick_wish() or self._pick_action(dv, self._today_material())
        if action is None:
            logger.info("[selfdrive] 没有可做的动作（素材不足），这轮跳过")
            return
        await self._run(action, state, dv)

    async def _run(self, action: Dict[str, Any], state: Dict[str, Any],
                   dv: Dict[str, float]) -> None:
        provider = pick_provider(
            getattr(self.plugin, "context", None),
            str(self._cfg("provider_id", "") or ""),
            tag="[selfdrive]")
        if provider is None:
            logger.warning("[selfdrive] 没有可用模型，这轮跳过")
            return
        mat = self._material_block(action)
        e = state.get("e") or {}
        dom = max(e, key=lambda k: float(e.get(k, 0.0))) if e else ""
        mood = _EMO_CN.get(dom, "平静") if float(e.get(dom, 0.0) or 0.0) >= 0.15 else "平静"
        now = time.time()
        head = (f"现在是 {time.strftime('%m月%d日 %H:%M', time.localtime(now))}，"
                f"你已经 {dv['idle_h']} 小时没跟人说话了。此刻大概有一点{mood}。")
        if mat:
            head += "\n素材：\n" + mat
        ask = f"{head}\n\n{action['ask']}"
        try:
            resp = await provider.text_chat(prompt=ask,
                                            system_prompt=_SYS_PROMPT)
            text = self._clean(str(getattr(resp, "completion_text", "") or ""))
        except Exception as e:  # noqa: BLE001 - 生成失败不留半截
            logger.warning(f"[selfdrive] 生成失败（{action['label']}）: {type(e).__name__} {e}")
            return
        # plan 的指令写的是"不超过 20 字"，闸却要求 ≥20 字——结构上几乎永远
        # 过不去（11-27 实测连发 15 次全是"太短"）。给它单独放宽到 6 字。
        min_len = 6 if str(action.get("id")) in ("plan", "own_wish") else 20
        why = self._passes(text, min_len=min_len)
        if why:
            # 被闸掉也要记一次尝试时间：否则下一个 tick（20 秒后）立刻重来，
            # 11-27 11:40–11:46 六分钟就烧掉 15 次模型调用。
            self._st["last_at"] = time.time()
            self._save()
            logger.info(f"[selfdrive] 内容闸拦下（{why}）：{text[:40]}")
            return
        self._append_ledger(action, text, dv)
        self._freeze_memory(action, text, dom)
        self._st["last_at"] = now
        self._st["last_kind"] = action["id"]
        if action.get("wish_id"):
            # 只记"递过、她动了一下"，不替她收：收不收由 close_wish 决定
            self._st["last_wish_id"] = str(action["wish_id"])
            try:
                from . import self_book as sb
                sb.note_offer(str(action["wish_id"]), now=now)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[selfdrive] offer 记账失败: {e}")
        self._st["today_n"] = int(self._st.get("today_n") or 0) + 1
        self._st["boredom"] = dv["boredom"]
        self._st["curiosity"] = dv["curiosity"]
        self._save()
        logger.info("[selfdrive] 她自己干了件小事「%s」（b=%.2f c=%.2f）：%s",
                    action["label"], dv["boredom"], dv["curiosity"], text[:40])
        # 冒泡是可选开关：默认只留痕，不打扰
        if bool(self._cfg("allow_ping", False)):
            await self._maybe_ping(action, text, dv)

    def _append_ledger(self, action: Dict[str, Any], text: str,
                       dv: Dict[str, float]) -> None:
        row = {
            "ts": time.time(),
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime()),
            "id": action["id"],
            "label": action["label"],
            "text": text,
            "boredom": dv["boredom"],
            "curiosity": dv["curiosity"],
            "score": dv["score"],
        }
        if action.get("wish_id"):
            row["wish_id"] = str(action["wish_id"])
        try:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.ledger_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as e:
            logger.warning(f"[selfdrive] 账本写入失败: {type(e).__name__} {e}")

    def _freeze_memory(self, action: Dict[str, Any], text: str, dom: str) -> None:
        """冻成一条记忆事件：日后能被召回/时间线带到，而不是只躺在 jsonl 里。"""
        mv2 = getattr(self.plugin, "_memv2", None)
        if mv2 is None:
            return
        try:
            node = mv2.on_ode_peak(de_dt=0.0, peak_u=0.35, e_t=0.6,
                                   force=True, owner="owner")
            if not node:
                return
            one = text.replace("\n", " ").strip()
            mv2.commit_pending(
                node,
                content=f"我自己一个人待着的时候，{action['label']}：{text}"[:300],
                emotion_tag=(dom or None),
                imp=0.4,
                edge_kw=[str(action["id"]), "自己"],
            )
            try:
                ev = mv2.events.items.get(node)
                if ev is not None and not str(getattr(ev, "summary", "") or ""):
                    ev.summary = one[:60]
                    mv2.events.save()
            except Exception:  # noqa: BLE001 - 摘要补不上不影响正文
                pass
        except Exception as e:  # noqa: BLE001 - 记忆写失败不拖垮动作
            logger.warning(f"[selfdrive] 记忆冻结失败: {type(e).__name__} {e}")

    async def _maybe_ping(self, action: Dict[str, Any], text: str,
                          dv: Dict[str, float]) -> None:
        """可选冒泡：一天最多一次，且夜间不吵。"""
        if dv["score"] < 0.75:
            return
        h = int(time.localtime().tm_hour)
        if h >= 23 or h < 8:
            return
        if int(self._st.get("today_ping_n") or 0) >= int(self._cfg("ping_per_day", 1) or 1):
            return
        sender = getattr(self.plugin, "sender", None)
        if sender is None:
            return
        try:
            ok = await sender.send(text, single=True)
            if not ok:
                logger.warning("[selfdrive] 冒泡没发出去（协议端未就绪）")
                return
            self._st["today_ping_n"] = int(self._st.get("today_ping_n") or 0) + 1
            self._save()
            logger.info("[selfdrive] 自己也顺手跟鑫鑫说了一句：%s", text[:30])
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[selfdrive] 冒泡失败: {type(e).__name__} {e}")

    # ---------------- 对外：给自己的账本摘几条 ----------------
    def digest(self, n: int = 3) -> str:
        """最近 n 条自主动手记录，一行一条（给需要时拼进提示词/工具用）。"""
        try:
            lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return ""
        out = []
        for ln in lines[-n:]:
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            out.append(f"{row.get('when', '')} {row.get('label', '')}：{row.get('text', '')}")
        return "\n".join(out)

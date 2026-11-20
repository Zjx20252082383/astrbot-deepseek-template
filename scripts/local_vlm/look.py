"""本地看图：结构化描述一张图，替代把原图送进云端上下文。

云端直发图片 ≈ 1,420-1,529 token（实测），本地结构化转述 ≈ 40-80 token。

分工（见 docs/LOCAL_MODEL_SPEC.md）：
    文字  → rapidocr（专精、确定性、置信度可查）
    语义  → qwen2.5vl:3b（界面类型、异常、画面内容）
    VLM 不负责抄字 —— 3B 模型在文字密集界面上会退化循环（吐几十个 "0" 然后被截断）

用法：
    python scripts/local_vlm/look.py shot.png --schema --ocr     # 推荐：语义 + 文字
    python scripts/local_vlm/look.py shot.png --schema           # 只要语义
    python scripts/local_vlm/look.py shot.png --json             # 整包 JSON 给插件

服务：Ollama @ http://127.0.0.1:11434，开机自启（OllamaServe.vbs）

设计约定：
- 热启动 0.4s（1024 图）；冷启动首帧 89s 属正常
- 失败一律 ok=False，由调用方降级回云端，绝不静默当空结果
"""
import argparse
import base64
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINT = "http://127.0.0.1:11434/api/generate"
DEFAULT_MODEL = "qwen2.5vl:3b"
TIMEOUT = 300

DEFAULT_PROMPT = "用两三句话描述这张图：有哪些文字、界面是什么、关键数字是多少。只说事实，不要客套话。"

SCHEMA_PROMPT = """你是看图工具，只输出 JSON，不要解释，不要 markdown 代码块。

结构：
{"summary": "一句话，不超过20字",
 "ui": "作品管理|评论区|发布页|聊天|其他|无",
 "flags": ["影响判断的异常，如 加载未完成/封面是旧图/有验证码弹窗，正常给空数组"],
 "confidence": 0.0到1.0,
 "unknown": "没把握的地方，没有给空字符串"}

严格要求：
- 不要罗列图上的文字，文字由别的工具负责，你只判断画面和界面
- flags 只写真正影响判断的异常，没有就给 []
- 认不出界面填 "其他"
- 输出必须能被直接解析，不要多余内容
"""

_OCR = None


def ocr_rows(image_path):
    """本地 OCR，返回 (rows, seconds, error)。

    rows = [{"text":..., "box":[[x,y]*4], "score":...}]，保留坐标。
    为什么要坐标：抖音卡片标题一行放不下会折行，rapidocr 按行出结果，于是
    「甘肃省博物馆奇妙夜闭馆后，甘博里的文物运动会：谁」和「是最快的马#…」
    会被当成两条互不相干的文本。有坐标才能判断它们是同一张卡片里的上下半行。
    """
    global _OCR
    try:
        if _OCR is None:
            from rapidocr_onnxruntime import RapidOCR
            _OCR = RapidOCR()
    except ImportError:
        return None, 0.0, "rapidocr 未安装"
    t0 = time.time()
    try:
        result, _ = _OCR(str(image_path))
    except Exception as e:
        return None, 0.0, f"{type(e).__name__}: {e}"
    rows = []
    for box, text, score in (result or []):
        t = str(text).strip()
        if not t:
            continue
        rows.append({"text": t, "box": [[float(p[0]), float(p[1])] for p in box],
                     "score": round(float(score), 3)})
    return rows, round(time.time() - t0, 2), None


_CARD_NOISE = {
    "抖音精选", "抖音", "搜索", "搜索你感兴趣的内容", "充钻石", "客户端", "壁纸", "通知",
    "消息", "投稿", "精选", "全部", "公开课", "游戏", "二次元", "音乐", "影视",
    "美食", "知识", "小剧场", "直播", "直播中", "直播加载中", "放映厅", "短剧",
    "小游戏", "推荐", "关注", "朋友", "我的", "下载APP", "手机随时看更方便",
    "登录", "注册", "共创", "图文", "长按识别", "展开", "收起", "更多",
    # 抖音精选顶部的分类条，OCR 会连成「体育旅行」这样的串
    "生活vlog", "体育", "旅行", "亲子", "动物", "三农", "汽车", "美妆穿搭",
    "资讯", "同城", "团购", "商城", "赛事", "纪录片", "微短剧", "音乐", "舞蹈",
    "剧情", "搞笑", "情感", "文化", "教育", "职场", "房产", "装修", "母婴",
    "健身", "健康", "财经", "科技", "军事", "法律", "旅行vlog",
}


def merge_rows(rows):
    """把同一张卡片里被折行切断的文字拼回一句。

    判据（三条同时满足才拼）：
      1) 竖直方向紧邻：下一行的顶边离上一行的底边不超过 0.45 行高
      2) 水平方向同列：两行 x 区间重叠超过较窄一行的 50%
      3) 语义上没断：上一行不以句末标点结尾，下一行不以 @ / 数字 / 项目符号开头
    拼完超过 120 字就放弃拼接，避免把整段正文糊成一坨。
    """
    def box_of(r):
        xs = [p[0] for p in r["box"]]
        ys = [p[1] for p in r["box"]]
        return min(xs), max(xs), min(ys), max(ys)

    ends = "。！？…；;｜|]】」』）)、，,"
    starts = "@#·•◉◎①②③④⑤⑥⑦⑧⑨"

    ordered = []
    for r in rows:
        l, rr, t, b = box_of(r)
        ordered.append({"text": r["text"], "l": l, "r": rr, "t": t, "b": b,
                        "h": max(1.0, b - t), "parts": 1})
    ordered.sort(key=lambda x: (x["t"], x["l"]))

    def is_num(t: str) -> bool:
        """点赞数 / 时长 / 纯数字：这类块永远不参与拼接，否则会粘到标题前面。"""
        return bool(re.fullmatch(r"\d+(\.\d+)?\s*[万wW]?\s*[。]?", t)
                    or re.fullmatch(r"\d{1,2}:\d{2}", t))

    out = []
    for cur in ordered:
        # 和其它列的行会插到中间，所以不能只看紧挨着的上一条输出：
        # 候选要全量扫（一屏 90 来个块，O(n²) 也才几千次比较）。
        best, best_gap = None, 1e9
        if is_num(cur["text"]):
            out.append(dict(cur))
            continue
        for prev in out:
            if is_num(prev["text"]):
                continue
            gap = cur["t"] - prev["b"]
            overlap = min(prev["r"], cur["r"]) - max(prev["l"], cur["l"])
            narrow = max(1.0, min(prev["r"] - prev["l"], cur["r"] - cur["l"]))
            hmax = max(prev["h"], cur["h"])
            hmin = min(prev["h"], cur["h"])
            if overlap <= 0.5 * narrow:          # 不同列
                continue
            if gap < -0.6 * hmax or gap > 0.6 * hmax:  # 不是紧贴着的下一行
                continue
            if prev["parts"] >= 2:               # 最多拼两行：再往下就跨到别张卡片了
                continue
            if hmax / hmin > 2.0:                # 字号差太多，不是同一段
                continue
            if prev["text"][-1] in ends:         # 上一行已结束
                continue
            if cur["text"][0] in starts:         # 下一行是 @作者 / 列表符号
                continue
            if len(prev["text"]) + len(cur["text"]) > 120:
                continue
            if gap < best_gap:
                best, best_gap = prev, gap
        if best is not None:
            best["text"] = best["text"] + cur["text"]
            best["b"] = max(best["b"], cur["b"])
            best["r"] = max(best["r"], cur["r"])
            best["l"] = min(best["l"], cur["l"])
            best["h"] = min(best["h"], cur["h"])
            best["parts"] += 1
            continue
        out.append(dict(cur))
    return [x["text"] for x in out]


def _bare(t: str) -> str:
    # 全角空格、零宽字符都算空白：OCR 经常在图标和文字之间吐一个 U+3000
    return re.sub(r"[\s\u3000\u00a0\u200b\u200c\u200d\ufeff\|·•]+", "", t)


def _is_noise(t: str) -> bool:
    """是不是界面词。判定用「遮掉噪声词后还剩几个字」，比长度容差稳。

    '充钻石客户端  壁纸' → 遮掉「充钻石」「客户端」「壁纸」后剩 0 个字 → 噪声
    '大肥鱼有家了'      → 一个都没遮掉          → 不是噪声
    """
    b = _bare(t)
    if not b:
        return True
    words = sorted({_bare(w) for w in _CARD_NOISE}, key=len, reverse=True)
    if re.fullmatch(r"\d+(\.\d+)?\s*[万wW]?", t):
        return True
    rest = b
    for w in words:
        rest = rest.replace(w, "")
    if rest != b and len(rest) <= 4:      # 整条基本由界面词拼成
        return True
    if re.fullmatch(r"[A-Za-z0-9'\"·.,:!? -]{1,6}", t) and not any(
            "\u4e00" <= c <= "\u9fff" for c in t):
        return True                        # NEW / pH / 6'2" 这类英文碎块
    if "ICP备" in t or "抖音京ICP" in t:
        return True                        # 页面页脚，每屏都出现且无信息量
    return False


def ocr(image_path):
    """兼容旧签名：返回 (lines, seconds, error)。

    顺序很重要：先丢掉单字符碎片和界面词，再拼行。
    反过来的话「业」「馆」这类 OCR 碎片会先被拼到标题前面，滤都滤不干净。
    """
    rows, sec, err = ocr_rows(image_path)
    if err or not rows:
        return None, sec, err
    rows = [r for r in rows
            if len(r["text"]) >= 2 and not _is_noise(r["text"])]
    lines = merge_rows(rows)
    return [t for t in lines if not _is_noise(t)], sec, None


def _post(payload, timeout):
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _parse_json(text):
    text = (text or "").strip()
    try:
        return json.loads(text), 1
    except Exception:
        pass
    i, j = text.find("{"), text.rfind("}")
    if i != -1 and j > i:
        try:
            return json.loads(text[i:j + 1]), 2
        except Exception:
            pass
    fenced = re.sub(r"^\s*```(?:json)?|```\s*$", "", text, flags=re.MULTILINE).strip()
    try:
        return json.loads(fenced), 3
    except Exception:
        pass
    return None, 4


_UI_MAP = (
    ("评论区", ("评论", "回复")),
    ("发布页", ("上传", "封面", "添加话题", "发布视频", "作品描述")),
    ("作品管理", ("作品管理", "内容管理", "作品 (", "作品(", "数据", "播放")),
    ("聊天", ("聊天", "私信", "会话")),
    ("无", ("没有界面", "纯图片", "无界面")),
)


def _norm_ui(raw):
    """3B 常把枚举整串吐出来，这里按语义落到单一枚举值"""
    s = str(raw or "").strip()
    if not s:
        return "其他"
    for label, keys in _UI_MAP:
        if any(k in s for k in keys):
            return label
    if s in ("作品管理", "评论区", "发布页", "聊天", "其他", "无"):
        return s
    return "其他"


def _normalize(parsed):
    if not isinstance(parsed, dict):
        return None
    out = {
        "summary": str(parsed.get("summary") or "").strip()[:40],
        "ui": _norm_ui(parsed.get("ui")),
        "flags": parsed.get("flags") if isinstance(parsed.get("flags"), list) else [],
        "confidence": parsed.get("confidence", 0.0),
        "unknown": str(parsed.get("unknown") or "").strip(),
    }
    try:
        out["confidence"] = max(0.0, min(1.0, float(out["confidence"])))
    except Exception:
        out["confidence"] = 0.0
    out["flags"] = [str(f) for f in out["flags"] if str(f).strip() not in ("", "无", "None")][:5]
    if out["unknown"] in ("无", "None"):
        out["unknown"] = ""
    return out


def _degenerate(raw):
    """检测小模型退化循环：某个短值连续重复过多次"""
    tokens = re.findall(r'"([^"]{1,8})"', raw or "")
    run = 1
    for i in range(1, len(tokens)):
        run = run + 1 if tokens[i] == tokens[i - 1] else 1
        if run >= 8:
            return True
    return False


def look(image_path, prompt=DEFAULT_PROMPT, model=DEFAULT_MODEL, timeout=TIMEOUT,
         schema=False, max_tokens=200, want_ocr=False):
    """返回 dict: ok / source / parsed 或 text / seconds / prompt_eval / ocr"""
    p = Path(image_path)
    if not p.is_file():
        return {"ok": False, "error": f"图片不存在: {image_path}"}

    payload = {
        "model": model,
        "prompt": prompt,
        "images": [base64.b64encode(p.read_bytes()).decode()],
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": max_tokens},
    }
    if schema:
        payload["format"] = "json"

    t0 = time.time()
    vlm_ok = True
    try:
        out = _post(payload, timeout)
    except urllib.error.URLError as e:
        vlm_ok = False
        vlm_err = f"服务不可用（Ollama 没起？）: {e}"
        out = {}
    except Exception as e:  # noqa: BLE001
        vlm_ok = False
        vlm_err = f"{type(e).__name__}: {e}"
        out = {}

    res = {
        "ok": True,
        "source": "local",
        "seconds": round(time.time() - t0, 2),
        "prompt_eval": out.get("prompt_eval_count"),
        "eval": out.get("eval_count"),
        "vlm_ok": vlm_ok,
    }
    raw = (out.get("response") or "").strip()

    if want_ocr:
        lines, sec, err = ocr(image_path)
        res["ocr_seconds"] = sec
        res["ocr_error"] = err
        res["texts"] = lines if lines else []

    # VLM 这条不通时，只要 OCR 拿到了东西，就仍然算成功——
    # 抄字本来就是确定性任务，不该被一个没起的语义模型拖死。
    if not vlm_ok:
        if want_ocr and res.get("texts"):
            res["degraded"] = "vlm_unavailable"
            return res
        res["ok"] = False
        res["error"] = vlm_err
        return res

    if not schema:
        res["text"] = raw
        return res

    if _degenerate(raw):
        res["ok"] = False
        res["error"] = "模型输出发生重复退化，建议降级云端"
        res["raw"] = raw[:400]
        return res

    parsed, level = _parse_json(raw)
    norm = _normalize(parsed)
    res["parse_level"] = level
    res["raw"] = raw[:400]
    if norm is None:
        res["ok"] = False
        res["error"] = "JSON 解析失败（四级兜底都没过）"
        return res
    res["parsed"] = norm
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--prompt", default=None)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--schema", action="store_true", help="结构化输出（推荐）")
    ap.add_argument("--ocr", action="store_true", help="同时跑本地 OCR 补文字")
    ap.add_argument("--json", action="store_true", help="整包 JSON 输出")
    a = ap.parse_args()

    if a.schema:
        res = look(a.image, a.prompt or SCHEMA_PROMPT, a.model,
                   schema=True, max_tokens=200, want_ocr=a.ocr)
    else:
        res = look(a.image, a.prompt or DEFAULT_PROMPT, a.model, want_ocr=a.ocr)

    if a.json:
        print(json.dumps(res, ensure_ascii=False))
        sys.exit(0 if res["ok"] else 1)

    if not res["ok"]:
        print("失败:", res.get("error"))
        if res.get("raw"):
            print("原始输出:", res["raw"])
        sys.exit(1)

    if a.schema:
        print(f"VLM {res['seconds']}s | parse_level {res['parse_level']} "
              f"| prompt_eval {res['prompt_eval']}")
        if a.ocr:
            print(f"OCR {res.get('ocr_seconds')}s | {len(res.get('texts') or [])} 行")
        print(json.dumps(res["parsed"], ensure_ascii=False, indent=2))
        if a.ocr and res.get("texts"):
            print("文字:", " / ".join(res["texts"][:12]))
    else:
        print(f"耗时 {res['seconds']}s | prompt_eval {res['prompt_eval']} | eval {res['eval']}")
        print(res["text"])


if __name__ == "__main__":
    main()

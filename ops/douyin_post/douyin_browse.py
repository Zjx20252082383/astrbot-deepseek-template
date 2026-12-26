# -*- coding: utf-8 -*-
"""抖音消费端浏览驱动（www.douyin.com），给大肥鱼用。

与 web_douyin.py 的区别：
    web_douyin.py → 创作者中心（creator.douyin.com），管自己的作品、评论、发布
    douyin_browse.py → 消费端（www.douyin.com），刷推荐、搜索、看视频、评论别人

    可搜想看的 / 可刷推荐 / 截图后用本地图像识别 / 可评论

为什么整条链路以「截图 + 本地识别」为主而不是解析 DOM：
    而截图交 look.py（rapidocr 抄字 + qwen2.5vl 看画面）读出的标题/作者/点赞，
    反而稳定。DOM 只用来做「点哪个」这种必须精确定位的动作。

    headless=True → 直接「验证码中间页」，搜索页和推荐页都拿不到
    headless=False 移屏 → 推荐页正常
    搜索结果页 URL 直连 → 仍可能被拦，所以搜索走「点搜索框 + 输入」的真人路径

用法：
    python douyin_browse.py feed --rounds 3
    python douyin_browse.py search --keyword 猫咪 --rounds 2
    python douyin_browse.py shot --url <视频页> --wait 6
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
PROFILE_DIR = PROJ / "data" / "douyin_web_profile"
SHOT_DIR = PROJ / "ops" / "douyin_post" / "_browse"
# 和插件那边的巡逻/发布共用一个锁文件：同一个登录 profile 同一时刻只能一个人用。
LOCK_FILE = PROJ / "data" / "plugin_data" / "shihai" / ".douyin_watch.lock"
STALE_LOCK_SECONDS = 600          # 十分钟没动静的锁按僵尸处理
LOCK_WAIT_SECONDS = 75            # 等别人放开的秒数（外层 _run_browse 最短 150 秒，留出执行余量）


class ProfileBusy(RuntimeError):
    """profile 正被别人用着。单独拎出来，好在顶层打一个干净的标记。
"""


def _acquire_lock(timeout: float = LOCK_WAIT_SECONDS) -> bool:
    """抢 profile 锁。抢不到返回 False，由上层打 PROFILE_BUSY。

    第二个 Chrome 一启动就被系统踢掉（那句乱码其实是「已在另一个浏览器会话中打开」），
    Playwright 只留下一串 "temporary directories cleanup"，
    看着像「浏览器压根没起来」，实际是撞车。
"""

    # 进程崩了立刻清锁而不是干等 600 秒）。旧实现保留在下面做兜底。
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from profile_lock import acquire as _shared_acquire
        # 细分到具体动作（feed/search/shot...），忙时话术里才说得清是谁在占
        _tag = "douyin_browse:" + (sys.argv[1] if len(sys.argv) > 1 else "run")
        return _shared_acquire(timeout=timeout, tag=_tag)
    except Exception:  # noqa: BLE001 - 共享模块缺失就退回旧逻辑
        pass
    # 调用方（douyin_watch）已经在同一个进程族里占了这把锁，通过环境变量告知。
    # 同一个锁抢第二次永远是 FileExistsError —— 那不是「别人在用」，是自己在用。
    if os.environ.get("SHIHAI_PROFILE_LOCK_HELD") == "1":
        return True
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        return True
    t0 = time.time()
    while True:
        try:
            if LOCK_FILE.exists():
                age = time.time() - LOCK_FILE.stat().st_mtime
                if age >= STALE_LOCK_SECONDS:
                    LOCK_FILE.unlink(missing_ok=True)
                else:
                    if time.time() - t0 >= timeout:
                        return False
                    time.sleep(1.0)
                    continue
            fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(int(time.time())).encode())
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            if time.time() - t0 >= timeout:
                return False
            time.sleep(1.0)
        except Exception:  # noqa: BLE001 —— 锁机制本身坏了不该拦住干活
            return True


def _release_lock() -> None:

    try:
        from profile_lock import release as _shared_release
        _shared_release()
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        LOCK_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _clear_stale_singletons() -> int:
    """清 profile 里残留的 Singleton*（只在确认没人用时才调用）。
"""
    n = 0
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        p = PROFILE_DIR / name
        try:
            if p.exists() or p.is_symlink():
                p.unlink(missing_ok=True)
                n += 1
        except Exception:  # noqa: BLE001
            pass
    return n


def _profile_busy_error(exc: Exception) -> bool:
    """Playwright 抛的这堆东西里，有没有「profile 已被占用」的意思。
"""
    s = str(exc)
    keys = ("已在另一个", "另一个浏览器会话", "already in use", "ProcessSingleton",
            "SingletonLock", "user data directory is already in use")
    if any(k in s for k in keys):
        return True
    # Chrome 把中文按 GBK 输出、被 UTF-8 解码成乱码，那就认乱码本身
    return "\ufffd" in s and "cleanup" in s


FEED_URL = "https://www.douyin.com/?recommend=1"
# 说明：搜索结果页直连容易被风控，这里只作为 fallback
SEARCH_URL = "https://www.douyin.com/search/{kw}?type=video"
VIDEO_URL = "https://www.douyin.com/video/{vid}"


def _launch(headless: bool = False):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    args = ["--disable-blink-features=AutomationControlled"]
    if not headless:
        # 有头但移出屏幕：不进无头风控名单，用户也基本无感
        args.append("--window-position=-3200,0")

    def _open():
        return pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=headless,
            viewport={"width": 1440, "height": 900},
            args=args,
        )

    try:
        ctx = _open()
    except Exception as exc:  # noqa: BLE001
        # 启动失败有两种：真被占用（要报 ProfileBusy），或者上次崩掉留下的
        # Singleton* 僵尸锁。后者清掉再试一次就能起来。
        if not _profile_busy_error(exc):
            pw.stop()
            raise
        cleared = _clear_stale_singletons()
        try:
            ctx = _open()
        except Exception as exc2:  # noqa: BLE001
            pw.stop()
            raise ProfileBusy(
                "douyin profile 正被另一个进程使用（清了 %d 个残留锁仍失败）" % cleared
            ) from exc2
        print("RETRY_AFTER_SINGLETON_CLEAN:%d" % cleared, flush=True)

    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return pw, ctx, page


def _blocked(page) -> bool:
    try:
        t = page.title() or ""
        if "验证" in t:
            return True
        head = (page.inner_text("body") or "")[:200]
        return "验证码" in head
    except Exception:
        return False


def _shot(page, tag: str) -> Path:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    p = SHOT_DIR / ("%s_%s.png" % (tag, time.strftime("%H%M%S")))
    page.screenshot(path=str(p))
    return p


def _look(img: Path, schema: bool = True) -> dict:
    """本地识图：rapidocr 抄字 + qwen2.5vl 看画面。失败返回 ok=False。
"""
    look_py = PROJ / "ops" / "local_vlm" / "look.py"
    if not look_py.exists():
        return {"ok": False, "error": "look.py 不存在"}
    import subprocess
    cmd = [sys.executable, str(look_py), str(img), "--json", "--ocr"]
    if schema:
        cmd.append("--schema")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              timeout=180, cwd=str(PROJ))
        raw = (proc.stdout or "").strip()
        if not raw:
            return {"ok": False, "error": (proc.stderr or "")[-200:]}
        for ln in reversed(raw.splitlines()):
            ln = ln.strip()
            if ln.startswith("{") and ln.endswith("}"):
                return json.loads(ln)
        return {"ok": False, "error": "no json"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}


def _pick_texts(texts, limit: int = 60) -> list:
    """给模型的 OCR 文字：先滤界面词，再限量。

    顺序不能反。rapidocr 按阅读顺序输出，顶栏和左侧分类条排在最前面，
    于是模型只拿到「抖音精选 / Q搜索 / 充钻石 / 公开课 / 游戏」——看起来
    就像「屏幕上只有一堆按钮」。先滤掉界面词，标题自然浮上来。

"""
    out = []
    for t in (texts or []):
        t = str(t).strip()
        if not t or len(t) < 2:
            continue
        if re.fullmatch(r"\d+(\.\d+)?\s*[万wW]?[。]?", t) or re.fullmatch(r"\d{1,2}:\d{2}", t):
            continue
        out.append(t)
    return out[:limit]


def _wait_cards(page, timeout: float = 25.0, need: int = 6) -> bool:
    """等推荐/搜索结果真的渲染出卡片再截图。

    踩过的坑：goto 之后固定 sleep 6 秒，有时只截到顶部导航栏 + 分类标签，
    视频卡片还没挂上来，OCR 只能读到「抖音精选 / 公开课 / 游戏」这类界面元素。
    所以不能靠固定时长，要轮询 img 数量。

"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            n = page.evaluate("() => document.querySelectorAll('img').length")
            if n >= need:
                page.wait_for_timeout(1200)   # 让封面和标题都稳定下来
                return True
        except Exception:
            pass
        page.wait_for_timeout(700)
    return False


def _scroll_metrics(page) -> tuple:
    """返回 (当前滚动位置, 可滚动的最大值)。

    所以两边都量，取大的那个。

"""
    try:
        return tuple(page.evaluate("""() => {
          const sc=[...document.querySelectorAll('div')].filter(e=>e.scrollHeight>e.clientHeight+50);
          let y = window.scrollY || 0;
          let max = Math.max(0, (document.body ? document.body.scrollHeight : 0) - window.innerHeight);
          for (const e of sc) {
            if (e.scrollTop > y) y = e.scrollTop;
            const m = e.scrollHeight - e.clientHeight;
            if (m > max) max = m;
          }
          return [y, max];
        }""") or [0, 0])
    except Exception:
        return (0, 0)


def _scroll_once(page, px: int = 900) -> tuple:
    """往下滚一屏，返回滚动后的 (位置, 最大)。

    位置一直在 (0,0)——滚的是左侧导航栏，主体不动，于是「第 1 屏」和「第 2 屏」
    截出来像素级一样、视频 id 也一模一样。现在先用 JS 滚最大的滚动容器，
    JS 没滚成再退回滚轮（且先把鼠标移到内容区）。

"""
    before, _ = _scroll_metrics(page)
    try:
        page.evaluate("""(px) => {
          const d = [...document.querySelectorAll('div')]
            .filter(e => e.scrollHeight > e.clientHeight + 50)
            .sort((a, b) => (b.scrollHeight - b.clientHeight) - (a.scrollHeight - a.clientHeight))[0];
          if (d) d.scrollTop += px; else window.scrollBy(0, px);
        }""", px)
    except Exception:
        pass
    page.wait_for_timeout(1300)
    after, maxy = _scroll_metrics(page)
    if after <= before + 60:
        try:
            page.mouse.move(760, 520)      # 关键：先把鼠标挪到内容区
            page.mouse.wheel(0, px)
            page.wait_for_timeout(1300)
        except Exception:
            pass
        after, maxy = _scroll_metrics(page)
    return (after, maxy)


def _scroll(page, times: int, pause: float = 1.2) -> None:
    for _ in range(times):
        _scroll_once(page, 900)
        page.wait_for_timeout(int(pause * 1000))


def _collect(page, seen: dict) -> dict:
    """收一屏，产出「标题 + 视频 id」成对的卡片，并区分这一屏新增的部分。

    为什么要分「新增」：滚过之后旧卡片仍然留在 DOM 里，直接截前 10 个会让第 2 屏

"""
    cards = _cards(page)
    if cards:
        ids_all = [c["vid"] for c in cards]
        titles = [c["title"] for c in cards if c.get("title")]
    else:                       # 卡片结构变了就退回旧的两条腿，至少别空手
        ids_all = _video_ids(page)
        titles = _titles(page)
    new_ids = [x for x in ids_all if x not in seen["ids"]]
    new_titles = [t for t in titles if t not in seen["titles"]]
    seen["ids"].update(ids_all)
    seen["titles"].update(titles)

    shown = (new_ids or ids_all)[:10]
    shown_set = set(shown)
    cards_out = ([{"vid": c["vid"], "title": c.get("title", "")}
                  for c in cards if c["vid"] in shown_set] if cards else [])
    y, maxy = _scroll_metrics(page)
    return {
        "cards": cards_out,                  # 成对：哪个标题是哪个视频
        "ids": shown,
        "titles": (new_titles or titles)[:10],
        "ids_new_count": len(new_ids),
        "titles_new_count": len(new_titles),
        "card_total": len(ids_all),
        "paired": bool(cards),
        "scroll_y": round(y),
        "scroll_max": round(maxy),
    }


def _video_ids(page) -> list[str]:
    """从当前屏可见的链接里取视频 id。

    不能拿 page.content() 全文正则：隐藏的推荐流容器、预加载的下一屏都还在 HTML 里，
    抠出来的 id 属于别的屏，跟屏幕上真看到的那几个对不上。只认视口内、卡片区的链接。

"""
    try:
        ids = page.evaluate("""() => {
          const vh = window.innerHeight || 900;
          const vw = window.innerWidth || 1440;
          const out = [];
          document.querySelectorAll('a[href*="/video/"]').forEach(a => {
            const r = a.getBoundingClientRect();
            if (r.width < 40 || r.height < 40) return;
            if (r.bottom <= 0 || r.top >= vh) return;
            if (r.left < 0 || r.left > vw * 0.85) return;
            const m = (a.getAttribute('href') || '').match(/\\/video\\/(\\d{15,})/);
            if (m && !out.includes(m[1])) out.push(m[1]);
          });
          return out;
        }""") or []
    except Exception:  # noqa: BLE001
        return []
    return [str(x) for x in ids]


def _cards(page) -> list:
    """按卡片抓「视频 id + 标题」，一一对应。

    推荐页的卡片元素是 `div.discover-video-card-item`，自带 `data-aweme-id` 属性，
    得到的是「出现过 id 的集合」，既无序也可能混进预加载的下一屏，标题只能靠
    `_titles` 单独抓、顺序还对不上，等于「知道有什么、不知道哪个是哪个」。

    退一步取最长的非噪音文本。噪音 = 时长（01:23）、点赞数（72.8万）、「共创」。

"""
    JS = """() => {
      const noise = t => /^\\d{1,2}:\\d{2}$/.test(t) || /^[\\d.]+[万wW]?$/.test(t)
                        || t === '共创' || t === '广告';
      const pick = card => {
        let strong = '', longest = '';
        card.querySelectorAll('div,span,p').forEach(e => {
          if (e.children.length) return;
          const t = (e.innerText || '').trim().split('\\n').join(' ');
          if (!t || noise(t)) return;
          if (t.length >= 12 && t.length <= 80 && !strong
              && (t.includes('#') || t.includes('？') || t.includes('！'))) strong = t;
          if (t.length > longest.length) longest = t;
        });
        return strong || (longest.length >= 8 ? longest : '');
      };
      const vh = window.innerHeight || 1080;
      const vw = window.innerWidth || 1440;
      // 只收这一屏真看得见的卡片。整页扫会把预加载的下一屏、屏幕外的模块、
      // 隐藏着的推荐流容器一起算进来，抽出来的话题就属于别的卡片了。
      const inView = c => {
        const r = c.getBoundingClientRect();
        return r.width > 60 && r.height > 60 && r.bottom > 0 && r.top < vh * 1.25
               && r.left < vw * 0.85;      // 右侧「搜索」推荐栏不算卡片区
      };
      const out = [], seen = new Set();
      const add = (vid, node) => {
        if (!/^\\d{15,}$/.test(vid) || seen.has(vid)) return;
        seen.add(vid);
        out.push({vid: vid, title: node ? pick(node) : ''});
      };
      // 一：带 data-aweme-id 的卡片（推荐页、部分搜索页）。
      document.querySelectorAll('.discover-video-card-item, [data-aweme-id]').forEach(c => {
        if (!inView(c)) return;
        add(c.getAttribute('data-aweme-id') || '', c);
      });
      // 二：链接形式的卡片。精选搜索页的卡片只有 a[href*="/video/"]，
      // 没有 data-aweme-id，只认第一种就整屏抓不到、退回全页扫。
      document.querySelectorAll('a[href*="/video/"]').forEach(a => {
        const m = (a.getAttribute('href') || '').match(/\\/video\\/(\\d{15,})/);
        if (!m) return;
        let n = a, card = null;
        for (let i = 0; i < 6 && n.parentElement; i++) {
          n = n.parentElement;
          const r = n.getBoundingClientRect();
          if (r.width > 120 && r.height > 120) { card = n; break; }
        }
        if (!card || !inView(card)) return;
        add(m[1], card);
      });
      return out;
    }"""
    try:
        return page.evaluate(JS) or []
    except Exception:
        return []


def _titles(page) -> list:
    """从 DOM 抠视频标题。

    rapidocr 的阈值直接把它滤掉了 —— 一屏 9 个视频，OCR 只吐出 24 行导航文字，
    标题一个都没认出来。而 DOM 里这些标题是完整文本节点，一抓就有。

    （"全部/公开课/游戏"这种短词）和点赞数（纯数字）。

"""
    try:
        return page.evaluate("""() => {
          const out = [];
          const vh = window.innerHeight || 900;
          const vw = window.innerWidth || 1440;
          document.querySelectorAll('div,span,p').forEach(e => {
            if (e.children.length) return;
            const r = e.getBoundingClientRect();
            if (r.width < 60 || r.height < 8) return;       // 折叠或隐藏的容器
            if (r.bottom <= 0 || r.top >= vh) return;       // 不在视口里
            if (r.left < 0 || r.left > vw * 0.85) return;   // 右侧「搜索」推荐栏
            const t = (e.innerText || '').trim().replace(/\\n/g, ' ');
            if (t.length < 12 || t.length > 80) return;
            if (!(t.includes('#') || t.includes('？') || t.includes('！'))) return;
            if (t.includes('信息网络传播视听节目许可证')) return;
            out.push(t);
          });
          return Array.from(new Set(out)).slice(0, 120);
        }""") or []
    except Exception:
        return []


def _click_tab(page, name: str, top_max: float = 420) -> bool:
    """点搜索结果页顶部的 Tab（综合 / 视频 / 用户 / 直播）。

    搜索框回车后落在 `type=general` 的「综合」页 —— 那是**单列巨幕**，
    一条视频占满屏还在自动播放，不是卡片网格。综合页上既拿不到「这一屏
    有哪几个视频」，`_scroll` 滚的也是「下一条推荐」而不是翻列表（两屏截
    出来一模一样）。所以必须切到「视频」Tab 才有网格。

    定位方式：按文字精确匹配 + 只认页面顶部的（`rect.top` 在 0~top_max）。
    加 top 约束是因为「视频」两个字也可能出现在别的地方（筛选栏、标签页），
    底部那些不能点。

"""
    try:
        pos = page.evaluate("""(args) => {
          const [name, topMax] = args;
          const els = Array.from(document.querySelectorAll('div,span,a,li,button'));
          for (const e of els) {
            if (e.children.length) continue;
            const t = (e.innerText || '').trim();
            if (t !== name) continue;
            const r = e.getBoundingClientRect();
            if (r.width < 8 || r.height < 8) continue;
            if (r.top < 0 || r.top > topMax) continue;
            if (r.left < 0 || r.left > window.innerWidth) continue;
            return {x: r.x + r.width / 2, y: r.y + r.height / 2};
          }
          return null;
        }""", [name, top_max])
    except Exception:
        return False
    if not pos:
        return False
    try:
        page.mouse.click(pos["x"], pos["y"])
        return True
    except Exception:
        return False


def cmd_feed(rounds: int, do_look: bool) -> int:
    """刷推荐：每轮截一张图，可选本地识别。
"""
    pw, ctx, page = _launch(headless=False)
    out = []
    seen = {"ids": set(), "titles": set()}
    try:
        page.goto(FEED_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(4000)
        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3
        ok = _wait_cards(page)
        print("CARDS_READY:%s" % ok, flush=True)
        for i in range(rounds):
            img = _shot(page, "feed%d" % (i + 1))
            item = {"round": i + 1, "shot": str(img), "name": img.name}
            item.update(_collect(page, seen))
            if do_look:
                r = _look(img)
                item["look"] = {
                    "ok": r.get("ok"),
                    "parsed": r.get("parsed"),
                    "texts": _pick_texts(r.get("texts")),
                    "seconds": r.get("seconds"),
                    "error": r.get("error"),
                }
            out.append(item)
            print("FEED_ROUND:%s" % json.dumps(item, ensure_ascii=False), flush=True)
            if i + 1 < rounds:
                _scroll(page, 1, 2.0)
                page.wait_for_timeout(800)
        print("FEED_JSON:%s" % json.dumps(out, ensure_ascii=False))
        return 0
    finally:
        ctx.close()
        pw.stop()


def _reanchor(page, keyword: str) -> bool:
    """确认页面还停在搜索结果上，不在就重新拉回来。

    搜索页会自己退回首页推荐流：客户端路由切换、点完 Tab 被重定向都会触发。
    退回之后 DOM 仍是同一个推荐流实例，采到的视频 id 与上一轮刷推荐重合，
    标题跟关键词也就毫无关系。所以每轮采集前先看 URL 在不在 type=video。
    """
    try:
        if "type=video" in (page.url or ""):
            return True
    except Exception:
        pass
    try:
        page.goto(SEARCH_URL.format(kw=keyword), wait_until="domcontentloaded",
                  timeout=45000)
        page.wait_for_timeout(4000)
        if "type=video" not in (page.url or ""):
            _click_tab(page, "视频")
            page.wait_for_timeout(1800)
        _wait_cards(page, timeout=15.0, need=4)
        return "type=video" in (page.url or "")
    except Exception:  # noqa: BLE001
        return False


def cmd_search(keyword: str, rounds: int, do_look: bool) -> int:
    """搜索：走「推荐页 → 点搜索框 → 输入回车」的真人路径，避开直连 URL 的风控。

    searchbar-input / searchbar-button / im-entry 这几个，比按 placeholder 猜可靠。

"""
    pw, ctx, page = _launch(headless=False)
    out = []
    try:
        page.goto(FEED_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(5000)
        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3

        typed = False
        try:
            box = page.locator('[data-e2e="searchbar-input"]').first
            box.click(timeout=8000)
            page.wait_for_timeout(600)
            box.fill(keyword)
            page.wait_for_timeout(400)
            page.keyboard.press("Enter")
            page.wait_for_timeout(6000)
            typed = True
        except Exception as e:  # noqa: BLE001
            print("INPUT_PATH_FAIL: %s %s" % (type(e).__name__, str(e)[:100]), flush=True)

        if not typed:
            page.goto(SEARCH_URL.format(kw=keyword), wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(6000)

        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3

        # 搜索框回车默认落在「综合」Tab（type=general）：单列巨幕、一条视频占满屏，
        # 既拿不到列表也翻不动页。必须切到「视频」Tab 才有卡片网格。
        tabbed = False
        try:
            tabbed = _click_tab(page, "视频")
            if tabbed:
                page.wait_for_timeout(2000)
                tabbed = "type=video" in (page.url or "")
                if not tabbed:          # 点了但 url 没变，说明那一下没命中
                    _click_tab(page, "视频")
                    page.wait_for_timeout(1800)
                    tabbed = "type=video" in (page.url or "")
        except Exception as e:  # noqa: BLE001
            print("TAB_FAIL: %s %s" % (type(e).__name__, str(e)[:100]), flush=True)
        if not tabbed:
            print("TAB_MISS url=%s" % (page.url or ""), flush=True)

            # 兜底直接走搜索 URL（type=video），别再靠点击猜自己成没成。
            try:
                page.goto(SEARCH_URL.format(kw=keyword),
                          wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(6000)
                tabbed = "type=video" in (page.url or "")
                if not tabbed:
                    _click_tab(page, "视频")
                    page.wait_for_timeout(2000)
                    tabbed = "type=video" in (page.url or "")
            except Exception as e:  # noqa: BLE001
                print("TAB_FALLBACK_FAIL: %s %s" % (type(e).__name__, str(e)[:100]), flush=True)

        # 切完 Tab 要等网格真的挂上来，否则截到的是空白/骨架
        _wait_cards(page, timeout=20.0, need=4)

        seen = {"ids": set(), "titles": set()}
        for i in range(rounds):
            if i and not _reanchor(page, keyword):
                print("DRIFT_KEEP:%s" % (page.url or ""), flush=True)
            # 采集放在截图之前：截图要几百毫秒，这段里搜索页可能已经退回首页。
            # 先拍后采会得到「图是搜索结果、数据是推荐流」两份对不上的东西。
            snap = _collect(page, seen)
            img = _shot(page, "search%d" % (i + 1))
            item = {"round": i + 1, "shot": str(img), "name": img.name,
                    "by_input": typed, "by_tab": tabbed, "keyword": keyword,
                    "url": page.url, "on_search": "type=video" in (page.url or "")}
            item.update(snap)
            if do_look:
                r = _look(img)
                item["look"] = {
                    "ok": r.get("ok"),
                    "parsed": r.get("parsed"),
                    "texts": _pick_texts(r.get("texts")),
                    "seconds": r.get("seconds"),
                    "error": r.get("error"),
                }
            out.append(item)
            print("SEARCH_ROUND:%s" % json.dumps(item, ensure_ascii=False), flush=True)
            if i + 1 < rounds:
                _scroll(page, 1, 2.0)
                page.wait_for_timeout(800)
        print("SEARCH_JSON:%s" % json.dumps(out, ensure_ascii=False))
        return 0
    finally:
        ctx.close()
        pw.stop()


def cmd_shot(url: str, wait: int) -> int:
    pw, ctx, page = _launch(headless=False)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(wait * 1000)
        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3
        img = _shot(page, "single")
        r = _look(img)
        print("SHOT_JSON:%s" % json.dumps(
            {"shot": str(img), "look": {"ok": r.get("ok"), "parsed": r.get("parsed"),
                                        "texts": _pick_texts(r.get("texts")),
                                        "seconds": r.get("seconds"),
                                        "error": r.get("error")}},
            ensure_ascii=False))
        return 0
    finally:
        ctx.close()
        pw.stop()


def cmd_peek(video_id: str, do_look: bool = True) -> int:
    """打开一条视频，把这一条的材料取回来（标题/作者/描述/互动数据 + 截图识别）。

    为什么不用「点卡片」而是直连 video_id：推荐页里卡片不是 a 标签
    而消费端视频页 `https://www.douyin.com/video/<id>` 是正常可访问的页面，
    直连比猜点击坐标稳得多。id 从 feed / search 的 `ids` 里取。

    定位策略：优先 data-e2e 锚点（抖音自己给测试留的稳定标记），
    拿不到就留空，最后统一靠截图 OCR 兜一层。

"""
    url = VIDEO_URL.format(vid=video_id)
    pw, ctx, page = _launch(headless=False)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(5000)
        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3

        meta = {}
        try:
            meta = page.evaluate("""() => {
              const pick = (sel) => {
                const e = document.querySelector(sel);
                return e ? (e.innerText || '').trim().slice(0, 400) : '';
              };
              return {
                desc:   pick('[data-e2e="video-desc"]'),
                author: pick('[data-e2e="video-author"]'),
                like:   pick('[data-e2e="like-count"]'),
                comment: pick('[data-e2e="comment-count"]'),
                collect: pick('[data-e2e="collect-count"]'),
                share:   pick('[data-e2e="share-count"]'),
                title: (document.title || '').trim(),
              };
            }""") or {}
        except Exception as e:  # noqa: BLE001
            print("META_FAIL: %s %s" % (type(e).__name__, str(e)[:100]), flush=True)

        img = _shot(page, "peek")
        item = {
            "video_id": video_id,
            "url": page.url or url,
            "title": str(meta.get("title") or ""),
            "desc": str(meta.get("desc") or ""),
            "author": str(meta.get("author") or ""),
            "stats": {k: str(meta.get(k) or "") for k in
                      ("like", "comment", "collect", "share")},
            "shot": str(img),
            "name": img.name,
        }
        if do_look:
            r = _look(img)
            item["look"] = {
                "ok": r.get("ok"),
                "texts": _pick_texts(r.get("texts")),
                "seconds": r.get("seconds"),
                "error": r.get("error"),
            }
        print("PEEK_JSON:%s" % json.dumps(item, ensure_ascii=False))
        return 0
    finally:
        ctx.close()
        pw.stop()


def cmd_comment(video_id: str, text: str, confirm: bool) -> int:
    """在别人的视频下发一条评论。

    这是整条链路里唯一不可撤销的动作，所以默认只走到「填好但没点发送」，
    必须显式 --confirm 才真的发。填完会截一张图留证。

"""
    url = "https://www.douyin.com/video/%s" % video_id
    pw, ctx, page = _launch(headless=False)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(7000)
        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3


        # 外层 div.comment-input-inner-container（未激活时只显示灰色占位字）
        # → 点它之后才挂上 Draft.js 编辑器
        # → div.public-DraftEditor-content[contenteditable="true"][role="combobox"]
        # 所以必须先点容器、等编辑器挂载，再用 keyboard.type（fill 对 Draft.js 无效）。
        activated = False
        try:
            page.locator(".comment-input-inner-container").first.click(timeout=8000)
            page.wait_for_timeout(1200)
            activated = True
        except Exception as e:  # noqa: BLE001
            print("ACTIVATE_FAIL: %s %s" % (type(e).__name__, str(e)[:120]), flush=True)

        filled = False
        if activated:
            try:
                ed = page.locator('.public-DraftEditor-content[contenteditable="true"]').first
                ed.click(timeout=4000)
                page.wait_for_timeout(300)
                page.keyboard.type(text, delay=30)
                page.wait_for_timeout(600)
                filled = text[:8] in (page.inner_text("body") or "")
            except Exception as e:  # noqa: BLE001
                print("TYPE_FAIL: %s %s" % (type(e).__name__, str(e)[:120]), flush=True)

        if not filled:
            img0 = _shot(page, "comment_nofill")
            print("COMMENT_INPUT_NOT_FOUND shot=%s" % img0.name)
            return 4

        img = _shot(page, "comment_filled")
        print("COMMENT_FILLED:%s" % json.dumps(
            {"video_id": video_id, "text": text, "shot": img.name}, ensure_ascii=False), flush=True)

        if not confirm:
            print("NEED_CONFIRM：已填好但没有发送，加 --confirm 才发")
            return 0

        # 发送按钮：抖音文案是「发送」或带 comment 的关键节点
        sent = False
        for sel in ('button:has-text("发送")', 'span:has-text("发送")', 'div:has-text("发送")'):
            try:
                page.locator(sel).last.click(timeout=4000)
                sent = True
                break
            except Exception:
                continue
        page.wait_for_timeout(3000)

        body = page.inner_text("body") or ""
        ok = sent and (text[:12] in body)
        img2 = _shot(page, "comment_after")
        print("COMMENT_RESULT:%s" % json.dumps(
            {"sent": sent, "verified": ok, "shot": img2.name}, ensure_ascii=False))
        return 0 if ok else 5
    finally:
        ctx.close()
        pw.stop()


def cmd_ask(video_id: str, target: str, text: str, confirm: bool) -> int:
    """在别人的视频下评论并 @ 一个账号（豆包 / 抖音求真）。

    - 输入 `@豆包` 后弹下拉，候选里第一个就是「豆包」
    - 点候选之后编辑器里变成 <span class="douyin_mention_word">@豆包</span>
    - 这是真 mention 实体，不是纯文本，对方会收到 @ 通知

    和 cmd_comment 一样，默认只填不发，--confirm 才真的点发送。

"""
    name = {"doubao": "豆包", "qiuqiu": "抖音求真"}.get(target)
    if not name:
        print("BAD_TARGET:%s（只认 doubao / qiuqiu）" % target)
        return 2

    url = "https://www.douyin.com/video/%s" % video_id
    pw, ctx, page = _launch(headless=False)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(7000)
        if _blocked(page):
            print("BLOCKED_CAPTCHA")
            return 3

        try:
            page.locator(".comment-input-inner-container").first.click(timeout=8000)
            page.wait_for_timeout(1200)
            ed = page.locator('.public-DraftEditor-content[contenteditable="true"]').first
            ed.click(timeout=4000)
            page.wait_for_timeout(300)
        except Exception as e:  # noqa: BLE001
            print("ACTIVATE_FAIL: %s %s" % (type(e).__name__, str(e)[:120]), flush=True)
            print("COMMENT_INPUT_NOT_FOUND shot=%s" % _shot(page, "ask_nofill").name)
            return 4

        # 输入 @名字，模拟真人打字节奏
        page.keyboard.type("@" + name, delay=150)
        page.wait_for_timeout(1800)

        # 点下拉里第一个精确匹配的候选（用元素点击，不用屏幕坐标）
        picked = False
        try:
            cand = page.evaluate("""(nm) => {
              const hits = [];
              document.querySelectorAll('div,li').forEach(e => {
                const t = (e.innerText||'').trim();
                if (t === nm && e.children.length <= 2) {
                  const r = e.getBoundingClientRect();
                  if (r.y > 500 && r.width > 30) hits.push({x: r.x + r.width/2, y: r.y + r.height/2});
                }
              });
              return hits.slice(0, 3);
            }""", name)
            if cand:
                page.mouse.click(cand[0]["x"], cand[0]["y"])
                picked = True
        except Exception as e:  # noqa: BLE001
            print("PICK_FAIL: %s" % str(e)[:100], flush=True)

        if not picked:
            page.keyboard.press("Enter")
            picked = True
        page.wait_for_timeout(1200)

        # 确认真的变成了 mention 实体
        mention_ok = page.evaluate("""() => {
          const ed = document.querySelector('.public-DraftEditor-content');
          return !!(ed && ed.querySelector('.douyin_mention_word'));
        }""")

        # 继续输入正文
        if text:
            page.keyboard.type(" " + text, delay=40)
            page.wait_for_timeout(600)

        editor_text = page.evaluate("""() => {
          const ed = document.querySelector('.public-DraftEditor-content');
          return ed ? (ed.innerText || '').trim() : '';
        }""")
        img = _shot(page, "ask_filled")
        print("ASK_FILLED:%s" % json.dumps(
            {"video_id": video_id, "target": target, "mention_ok": bool(mention_ok),
             "editor_text": editor_text[:200], "shot": img.name}, ensure_ascii=False), flush=True)

        if not mention_ok:
            print("MENTION_NOT_ENTITY：@ 只是普通文字，对方不会收到通知，这轮不发送")
            return 6

        if not confirm:
            print("NEED_CONFIRM：已填好但没有发送，加 --confirm 才发")
            return 0

        sent = False
        for sel in ('button:has-text("发送")', 'span:has-text("发送")', 'div:has-text("发送")'):
            try:
                page.locator(sel).last.click(timeout=4000)
                sent = True
                break
            except Exception:
                continue
        page.wait_for_timeout(3000)
        body = page.inner_text("body") or ""
        ok = sent and (text[:10] in body or name in body)
        img2 = _shot(page, "ask_after")
        print("ASK_RESULT:%s" % json.dumps(
            {"sent": sent, "verified": ok, "shot": img2.name}, ensure_ascii=False))
        return 0 if ok else 5
    finally:
        ctx.close()
        pw.stop()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("feed", help="刷推荐")
    f.add_argument("--rounds", type=int, default=3)
    f.add_argument("--no-look", action="store_true", help="只截图不识别")

    s = sub.add_parser("search", help="搜索")
    s.add_argument("--keyword", required=True)
    s.add_argument("--rounds", type=int, default=2)
    s.add_argument("--no-look", action="store_true")

    o = sub.add_parser("shot", help="截一个指定页面并识别")
    o.add_argument("--url", required=True)
    o.add_argument("--wait", type=int, default=6)

    c = sub.add_parser("comment", help="给指定视频发评论（默认不真的发）")
    c.add_argument("--video-id", required=True)
    c.add_argument("--text", required=True)
    c.add_argument("--confirm", action="store_true", help="真的点发送")

    k = sub.add_parser("ask", help="评论里 @ 一个账号（默认不真的发）")
    k.add_argument("--video-id", required=True)
    k.add_argument("--target", required=True, choices=["doubao", "qiuqiu"])
    k.add_argument("--text", default="")
    k.add_argument("--confirm", action="store_true", help="真的点发送")

    p = sub.add_parser("peek", help="打开一条视频取材料")
    p.add_argument("--video-id", required=True)
    p.add_argument("--no-look", action="store_true", help="只截图不识别")

    a = ap.parse_args()
    # 整个浏览会话都占着 profile：抢不到就干净退出，别硬开
    if not _acquire_lock():
        print("PROFILE_BUSY: 另一个进程正在用这个抖音登录 profile")
        return 4
    try:
        if a.cmd == "feed":
            return cmd_feed(a.rounds, not a.no_look)
        if a.cmd == "search":
            return cmd_search(a.keyword, a.rounds, not a.no_look)
        if a.cmd == "shot":
            return cmd_shot(a.url, a.wait)
        if a.cmd == "peek":
            return cmd_peek(a.video_id, not a.no_look)
        if a.cmd == "comment":
            return cmd_comment(a.video_id, a.text, a.confirm)
        if a.cmd == "ask":
            return cmd_ask(a.video_id, a.target, a.text, a.confirm)
        return 1
    except ProfileBusy as e:
        print("PROFILE_BUSY: %s" % e)
        return 4
    finally:
        _release_lock()


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""网页版抖音创作者中心驱动（Playwright），替代 adb 手机端。

登录态保存在独立持久 profile（data/douyin_web_profile），不与日常浏览器混用。
  python web_douyin.py login      # 有头，扫码登录小满的抖音号，检测到登录自动收尾
  python web_douyin.py check      # 无头检查登录态
  python web_douyin.py comments   # 无头读评论（结构化）
  python web_douyin.py likes      # 有头读点赞名单（窗口移出屏幕，无感）
  python web_douyin.py publish --video <mp4> --title <标题> --caption <文案> [--confirm]
  python web_douyin.py reply --match <昵称或评论片段> --text <回复内容> [--confirm]
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
PROFILE_DIR = PROJ / "data" / "douyin_web_profile"
HOME_URL = "https://creator.douyin.com/creator-micro/home"
UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"
FALLBACK_WORK_ID = "7707944904252756723"  # 只在作品列表接口拿不到时兜底用
WORK_ID = FALLBACK_WORK_ID                # 兼容旧引用


def _comment_url(work_id: str) -> str:
    """某一条作品的评论管理页。

    旧版把它做成模块级常量、钉死一条作品 → 新作品的评论永远读不到
    （11-15 14:53 `小孩子没长大` 那条就是因此 NOT_FOUND）。
    现在按作品 ID 现拼 URL。
    """
    return ("https://creator.douyin.com/creator-micro/work-management/"
            f"work-detail/{work_id}?enter_from=content&tabKey=commentManagement")


COMMENT_URL = _comment_url(FALLBACK_WORK_ID)


_LOCK_READY = False


def _ensure_profile_lock() -> None:
    """开浏览器前先排队拿 profile 锁（2026-11-21 新增，踩坑 #20261121-03）。

    这条链路（发布 / 评论 / 点赞 / 回复 / 签名）原来直接 launch，不抢锁，
    和 douyin_browse 的巡逻抢同一个 Chrome profile，谁后起谁被系统踢掉。
    释放靠 atexit：每个命令都是独立子进程，正常结束或异常退出都会走到；
    真被强杀时，锁里的 pid 探活会让下一个进程立刻清掉，不用等 600 秒。
    """
    global _LOCK_READY
    if _LOCK_READY:
        return
    try:
        # 显式把脚本目录放进 path：被 import 调用时 sys.path 里可能没有它
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from profile_lock import acquire, release, busy_text
    except Exception:  # noqa: BLE001 - 模块缺失就退回原行为，不拦
        _LOCK_READY = True
        return
    import atexit
    tag = "web_douyin:" + ((sys.argv[1] if len(sys.argv) > 1 else "run"))
    # 只等 40 秒：draw.py 调这条链路的外层超时最小 90 秒（draw.py:966），
    # 等满了还得留出开浏览器和填表的时间。等不到就快速失败，让模型说"正忙，稍后再试"。
    if not acquire(timeout=40, tag=tag):
        raise RuntimeError("DOUYIN_PROFILE_BUSY: " + busy_text(tag))
    atexit.register(release)
    _LOCK_READY = True


def _launch(headless=False, offscreen=False):
    _ensure_profile_lock()
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    args = ["--disable-blink-features=AutomationControlled"]
    if offscreen:
        # 有头但把窗口移出屏幕：既不触发无头风控，又基本无感
        args.append("--window-position=-3200,0")
    context = pw.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE_DIR),
        headless=headless,
        viewport={"width": 1280, "height": 900},
        args=args,
    )
    page = context.pages[0] if context.pages else context.new_page()
    return pw, context, page


def _body_text(page):
    try:
        return page.inner_text("body")
    except Exception:
        return ""


def _looks_logged_in(body):
    return ("内容管理" in body) and ("扫码登录" not in body)


def _dismiss_popups(page):
    """关闭引导类弹窗（我知道了/知道了），最多尝试几个。"""
    for name in ("我知道了", "知道了"):
        for _ in range(3):
            btns = page.get_by_role("button", name=name).all()
            clicked = False
            for b in btns:
                try:
                    if b.is_visible():
                        b.click(timeout=1500)
                        clicked = True
                        page.wait_for_timeout(600)
                        break
                except Exception:
                    continue
            if not clicked:
                break


def _discard_old_draft(page):
    """上传页若提示「你还有上次未发布的视频，是否继续编辑？」，点「放弃」丢掉旧草稿。

    任务被中途掐断（比如上一轮对话把后台命令打断）会在服务端留一个未发布草稿，
    下次进上传页就弹这个提示，不清掉可能把这次的新视频顶掉。用 exact=True，
    否则「放弃」会子串命中别的按钮。
    """
    try:
        b = page.get_by_role("button", name="放弃", exact=True)
        for i in range(b.count()):
            x = b.nth(i)
            if x.is_visible():
                x.click(timeout=3000)
                print("已丢弃上一次未发布的草稿", flush=True)
                page.wait_for_timeout(1500)
                return True
    except Exception:
        pass
    return False


def _publish_succeeded(page):
    """判断这次到底发出去没有。返回 (bool, 证据说明)。

    判据只认两个硬信号，不看左侧导航词——「内容管理」是侧边栏的常驻项，
    编辑页同样有它，用它会**在点发布之前就误判成功**、连验证码都跳过：
      1. 页面出现「发布成功」；
      2. URL 从 /content/post/video 跳到了 /content/manage（作品管理页）。
         反过来，URL 还停在 /content/post/ 就是没发出去。

    11-17 11:45 那条「体育课下得早，食堂六块八的青椒肉丝…」就是被旧判据
    （只找「作品管理」一个词，而新版导航叫「内容管理」）误报成 failed 的：
    作品其实已"已发布"，小满以为没成又喊一次「发」，第二个进程在同一份
    persistent profile 上抢上传，才出现"上传卡死"。
    """
    body = _body_text(page)
    url = page.url or ""
    if "发布成功" in body:
        return True, "页面提示发布成功"
    if "/content/manage" in url and "/content/post/" not in url:
        return True, "URL 已跳到作品管理页"
    if "/content/post/" in url:
        return False, "还停在编辑页"
    return False, "页面没出现发布成功"


def _verify_in_work_list(page, expect_desc, within_s=180, prev_head_id=None):
    """拉作品列表硬核对：必须**这次真的多了一条新的**，且文案对得上。

    返回 (bool, 说明)。True 才算发出去；False 如实说没发；None 表示接口没拉通。

    2026-11-19 16:42 的教训：原来只看"最新一条的 desc 和这次的文案对得上"，
    可本次如果根本没发出去，列表最新一条就还是**上一条旧作品**——它当然
    "对得上"某个历史文案，于是一次没发的操作被判成 OK。小满据此说
    "发出去了"，用户再喊一次"发"，第二个进程又去抢同一个 profile，
    最后报出假的"登录失效"。

    所以加一条最硬的判据：发布前记下头条 id（prev_head_id），
    发布后头条 id 必须变了才算数。没变就是没新增，直接 False。
    """
    try:
        works = _recent_works(page, limit=3)
    except Exception as e:  # noqa: BLE001 - 接口边界
        return None, f"拉作品列表失败：{type(e).__name__}"
    if not works:
        return None, "作品列表为空，无法核对"

    top_id = str(works[0].get("id") or "")
    if prev_head_id and top_id and top_id == str(prev_head_id):
        return False, f"作品列表没新增（头条还是 id={top_id}，本次没发出去）"

    head = (expect_desc or "").strip()[:16]
    now_ts = int(time.time())
    for w in works[:2]:
        desc = (w.get("desc") or "").strip()
        fresh = now_ts - int(w.get("create_time") or 0) <= within_s
        # 标题和描述分开填之后，接口返回的 desc 是「标题 描述」拼接的，
        # 所以用包含判断，不用开头匹配（11-17 11:58 那条就是这么拼的）
        if head and desc and head in desc and fresh:
            return True, f"作品列表最新一条已入库 id={w['id']}"
    return False, f"作品列表最新一条对不上（{works[0].get('desc', '')[:30]}）"


def _fill_title_caption(page, title, caption):
    """填标题与作品描述，两个字段各自独立、各有自己的长度上限。

    标题（作品标题）上限 20 字，显示在视频下方那一行；
    描述（作品描述）上限 3000 字，是正文，可以带话题和换行。

    11-17 之前标题传的是 caption[:30]，既是描述的子串、又超了 20 字上限，
    旧逻辑"标题是描述子串就跳过填标题"导致标题框一次都没被填过，
    整段文案全挤在描述框（还截到 1000 字）。现在只有两者完全同文才跳过标题。
    """
    editor = None
    try:
        for e in page.locator("div[contenteditable='true']").all():
            if e.is_visible():
                editor = e
                break
    except Exception:
        editor = None

    title_is_editor = False
    # 只有当标题和描述完全一样时才留空标题，避免同一句在视频下方连着出现两遍。
    # 子串不再触发跳过——那会把"标题是描述前半句"这种正常写法误判成重复。
    same_text = bool(title and caption and title.strip() == caption.strip())
    if same_text:
        print("标题与描述完全同文，标题留空，只填描述。", flush=True)
    title = "" if same_text else title

    if title:
        try:
            tb = page.get_by_placeholder("填写作品标题，为作品获得更多流量").first
            if tb.count() and tb.is_visible():
                title_is_editor = bool(tb.evaluate("el => !!el.isContentEditable"))
                if not title_is_editor:
                    tb.click(timeout=5000)
                    tb.fill(title[:20], timeout=5000)
        except Exception as e:  # noqa: BLE001 - 页面结构变动，标题填不上不致命
            print(f"填标题失败（不影响发布）：{type(e).__name__} {e}", flush=True)

    if caption and editor is not None:
        try:
            editor.click(timeout=5000)
            page.wait_for_timeout(400)
            # 3000 字逐字输入太慢（delay=12 要 36 秒），长描述降到 delay=4；
            # 抖音描述框有输入监听，所以仍走逐字 type，不用 insert_text 一把塞
            body = caption[:3000]
            delay = 12 if len(body) <= 300 else 4
            page.keyboard.type(body, delay=delay)
        except Exception as e:  # noqa: BLE001
            print(f"填描述失败：{type(e).__name__} {e}", flush=True)
    return title_is_editor


def _wait_media_ready(page, timeout_s=240, poll_ms=3000):
    """等视频转码和内容检测跑完，再点发布。

    11-15 11:06 那次就失败在这里：文件刚选进去 6 秒就填文案、点发布，页面还停在
    「检测中 5%」「AI智能推荐封面生成中」，点下去什么也没发生，5 秒后读不到
    「发布成功」就报 UNCERTAIN，其实根本没发出去。

    判据必须用正则精确匹配真实进度，不能用关键词：页面上有一句固定提示
    「点击发布后，如作品还在上传中，请勿关闭页面」，「上传中」这三个字永远在，
    按关键词会一直判未就绪（11-15 11:37、11:44 两次 240 秒空等都是这个原因）。
    实测真实进度是「检测中1%」→「检测中35%」，约 45 秒消失；「转码中，请稍后」
    只在上传初期出现。另外不依赖按钮 is_enabled：发布按钮有时压根没渲染进 DOM。
    """
    busy_re = re.compile(r"检测中\s*\d+\s*%|转码中，请稍后")
    ready_words = ("作品描述", "#添加话题", "设置封面")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        body = _body_text(page)
        busy = bool(busy_re.search(body))
        entered = any(w in body for w in ready_words)
        if entered and not busy:
            page.wait_for_timeout(1500)  # 再稳一下，别在进度刚消失时抢跑
            return True
        page.wait_for_timeout(poll_ms)
    return False


def _wait_comment_items(page, tries=4):
    """等评论项渲染出来。

    评论管理页首屏异步渲染，关引导弹窗后 comment-item 还可能没出来；数到 0
    不能立刻认定“没有评论”。每轮先等待，再滚动窗口和内部可滚动容器触发懒加载/
    重渲染，然后重新 count；连续 tries 次都为 0 才认定真没有，避免把“暂时没读到”
    误报成 NO_COMMENTS。返回 (locator, count)。
    """
    items = page.locator("div[class*='comment-item-']")
    count = items.count()
    for _ in range(tries):
        if count > 0:
            return items, count
        page.wait_for_timeout(1500)
        try:
            page.evaluate(
                """() => {
                    window.scrollBy(0, 600);
                    document.querySelectorAll('div').forEach(d => {
                        if (d.clientHeight > 200 && d.scrollHeight > d.clientHeight) {
                            d.scrollTop += 600;
                        }
                    });
                }"""
            )
        except Exception:
            pass
        count = items.count()
    return items, count


_RE_CLOCK = re.compile(r"\d{1,2}:\d{2}")
# 2026-11-22 修：评论下面的「11月17日 17:49」这种**回复时间**以前不算时间，
# 被 _pick_orig 当成评论正文，台账 key 就变成「昵称|11月17日 17:49」，
# 跟 11-17 记的「昵称|👀」对不上 → 同一条评论被回了第二遍。
_RE_DATE_CN = re.compile(r"^\d{1,2}月\d{1,2}日(\s+\d{1,2}:\d{2})?$")
_RE_DATE_ISO = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}(\s+\d{1,2}:\d{2})?$")
_RE_AGO_PLACE = re.compile(r"^\d+\s*(秒|分钟|小时|天)前(·.+)?$")


def _is_timestamp(ln):
    """评论区的时间行：相对时间“8小时前/刚刚/6天前·广西”，
    或“昨天18:30/今天09:15”，或“11月17日 17:49”这种回复时间。"""
    ln = (ln or "").strip()
    if ln.endswith("前"):
        return True
    if ln.startswith(("昨天", "今天", "前天", "刚刚")):
        return True
    if _RE_AGO_PLACE.match(ln) or _RE_DATE_CN.match(ln) or _RE_DATE_ISO.match(ln):
        return True
    return bool(_RE_CLOCK.fullmatch(ln))


# 已回复台账：真发成功后记下“昵称|评论原文”，下次准备/发送前据此跳过已回的，
# 避免定时任务对同一条评论重复回复。
REPLY_LEDGER = PROJ / "data" / "douyin_media" / "replied_comments.json"
# 评论图片表情：创作者中心只给“[图片表情]”占位，真实图要到前台作品页截图。
STICKER_DIR = PROJ / "data" / "douyin_media" / "stickers"
FRONT_VIDEO_URL = f"https://www.douyin.com/video/{WORK_ID}"


def _reply_key(name, orig):
    """台账 key：昵称 + 归一化后的评论正文。

    正文一律压成单行、去多余空白；纯表情/纯空白的评论压完是空串，
    就退化成「昵称|」——这种 key 比「昵称|某天 17:49」稳定得多。
    """
    who = re.sub(r"\s+", " ", (name or "")).strip()
    body = re.sub(r"\s+", " ", (orig or "")).strip()
    return who + "|" + body


def _load_replied():
    """读已回复台账，返回 {key: record}。文件缺失/损坏按空处理，不阻塞主流程。"""
    try:
        data = json.loads(REPLY_LEDGER.read_text(encoding="utf-8"))
        return {r.get("key", ""): r for r in data if r.get("key")}
    except Exception:
        return {}


def _append_replied(name, orig, text):
    """真发成功后追加一条已回复记录，只保留最近 500 条防止无限膨胀。"""
    from datetime import datetime
    try:
        data = json.loads(REPLY_LEDGER.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            data = []
    except Exception:
        data = []
    key = _reply_key(name, orig)
    if not any(r.get("key") == key for r in data):
        data.append({"key": key, "name": name, "orig": orig,
                     "reply": text, "ts": datetime.now().timestamp()})
    REPLY_LEDGER.parent.mkdir(parents=True, exist_ok=True)
    REPLY_LEDGER.write_text(json.dumps(data[-500:], ensure_ascii=False, indent=2),
                            encoding="utf-8")


def _save_replied(replied: dict):
    """把 {key: record} 整表写回台账，只留最近 500 条。"""
    try:
        data = list(replied.values())[-500:]
        REPLY_LEDGER.parent.mkdir(parents=True, exist_ok=True)
        REPLY_LEDGER.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                encoding="utf-8")
    except Exception:  # noqa: BLE001 - 台账写失败不该挡住回复
        pass


def _open_comment_panel(page):
    """前台作品页默认显示“相关推荐”，点“评论(N)”标签才渲染可见评论。

    用 DOM click 而不是 Playwright click：标签在面板内，Playwright 的可见性
    检查在虚拟滚动下容易误判，el.click() 直接触发即可。
    """
    page.wait_for_selector("[data-e2e='feed-active-video']", timeout=20000)
    page.evaluate(
        """
        () => {
          const root = document.querySelector('[data-e2e="feed-active-video"]');
          [...root.querySelectorAll('*')].forEach(el => {
            const t = (el.textContent || '').trim();
            if (t.startsWith('评论') && el.getBoundingClientRect().width > 0 &&
                el.children.length <= 3) el.click();
          });
        }
        """
    )
    page.wait_for_timeout(2500)


def _scroll_comment_list(page, rounds=5):
    """滚动评论面板内部容器，把懒加载的评论都触发出来。"""
    for _ in range(rounds):
        page.evaluate(
            """
            () => {
              const root = document.querySelector('[data-e2e="feed-active-video"]');
              const sc = [...root.querySelectorAll('*')]
                .find(el => el.scrollHeight > el.clientHeight && el.clientHeight > 200);
              if (sc) sc.scrollTop = sc.scrollHeight;
            }
            """
        )
        page.wait_for_timeout(800)


def cmd_stickers():
    """读前台作品页评论，把图片表情逐张截图，输出含本地图路径的结构化 JSON。

    创作者中心评论管理页不渲染图片表情（只有 [图片表情] 占位、无 URL），所以
    改走前台作品页：点“评论”标签后，表情是可见 img（class duf1cdUE/Pin1wnva），
    直接对元素截图，绕开签名 URL 外部 403 与页面内 fetch 被安全 SDK 拦截。
    """
    pw, context, page = _launch(headless=True)
    try:
        page.goto(FRONT_VIDEO_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(6000)
        _dismiss_popups(page)
        page.wait_for_timeout(1000)
        _open_comment_panel(page)
        _scroll_comment_list(page)

        STICKER_DIR.mkdir(parents=True, exist_ok=True)
        items = page.locator(
            "[data-e2e='feed-active-video'] [data-e2e='comment-item']")
        result = []
        for i in range(items.count()):
            it = items.nth(i)
            box = it.bounding_box()
            if not box or box["width"] == 0 or box["height"] == 0:
                continue
            # 用户名（info-wrap 内第一个链接）、正文文字（用户名行的下一个兄弟，
            # 去掉表情 img 后的文本）、时间（正文再下一个兄弟）
            meta = it.evaluate(
                """
                el => {
                  // dIlRe7ZV 内固定四块：info（用户名）、正文、时间、操作
                  const info = el.querySelector('[class*="comment-item-info"]');
                  const nameA = info ? info.querySelector('a') : null;
                  let name = '';
                  if (nameA) {
                    const nc = nameA.cloneNode(true);
                    nc.querySelectorAll('[class*="semi-tag"]').forEach(t => t.remove());
                    name = nc.textContent.trim();
                  }
                  // 正文 = info 的下一个兄弟（FduGc_lz），去掉表情 img 后取文字
                  const bodyEl = info ? info.nextElementSibling : null;
                  let text = '';
                  if (bodyEl) {
                    const clone = bodyEl.cloneNode(true);
                    clone.querySelectorAll('img').forEach(im => im.remove());
                    text = clone.textContent.trim();
                  }
                  // 时间 = 正文的下一个兄弟（VAQA49VP）
                  const timeEl = bodyEl ? bodyEl.nextElementSibling : null;
                  const time = timeEl ? timeEl.textContent.trim() : '';
                  return {name, text, time};
                }
                """
            )
            # 表情元素截图（不经过网络请求，安全 SDK 拦不到）
            sticker = it.locator("img.duf1cdUE, img.Pin1wnva")
            sticker_path = ""
            if sticker.count() > 0:
                sb = sticker.first.bounding_box()
                if sb and sb["width"] > 0:
                    safe = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", meta["name"])[:20]
                    out = STICKER_DIR / f"sticker_{i}_{safe}.png"
                    sticker.first.scroll_into_view_if_needed()
                    page.wait_for_timeout(200)
                    sticker.first.screenshot(path=str(out), timeout=15000)
                    sticker_path = str(out)
            result.append({
                "name": meta["name"],
                "text": meta["text"],
                "time": meta["time"],
                "sticker": sticker_path,
            })
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        context.close()
        pw.stop()


def cmd_login():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    pw, context, page = _launch(headless=False)
    try:
        page.goto(HOME_URL, wait_until="domcontentloaded")
        print("浏览器已打开，请在弹出的窗口里扫码登录小满的抖音号...", flush=True)
        for i in range(180):
            page.wait_for_timeout(1000)
            if _looks_logged_in(_body_text(page)):
                page.wait_for_timeout(2000)
                print("LOGIN_OK", flush=True)
                return 0
            if i % 10 == 0:
                print(f"等待登录... {i}s", flush=True)
        print("LOGIN_TIMEOUT", flush=True)
        return 1
    finally:
        context.close()
        pw.stop()


def cmd_check():
    pw, context, page = _launch(headless=True)
    try:
        page.goto(HOME_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3500)
        ok = _looks_logged_in(_body_text(page))
        print("LOGGED_IN" if ok else "NOT_LOGGED_IN")
        return 0 if ok else 2
    finally:
        context.close()
        pw.stop()


WORK_LIST_API = ("/janus/douyin/creator/pc/work_list?status=0&count={n}"
                 "&max_cursor=0&scene=star_atlas&device_platform=android&aid=1128")
MANAGE_URL = "https://creator.douyin.com/creator-micro/content/manage"


def _recent_works(page, limit=8):
    """读作品管理列表，返回 [{id, desc, comment_count, create_time}]，新作品在前。

    走页面内 fetch 而不是点 DOM：作品卡片元素里**没有**作品 id（只有封面图
    和外层容器），id 只在列表接口的 JSON 里。DOM 一改就断，接口稳得多；
    登录态由 playwright 的持久 profile 自动带上。
    """
    try:
        raw = page.evaluate("""async (url) => {
            const r = await fetch(url, {credentials: "include"});
            return await r.text();
        }""", WORK_LIST_API.format(n=max(1, int(limit))))
        j = json.loads(raw)
    except Exception as e:  # noqa: BLE001 - 接口/解析边界
        print("WORK_LIST_FAIL " + type(e).__name__ + " " + str(e)[:80])
        return []
    out = []
    for it in (j.get("aweme_list") or []):
        wid = str(it.get("aweme_id") or "").strip()
        if not wid:
            continue
        st = it.get("statistics") or {}
        out.append({
            "id": wid,
            "desc": str(it.get("desc") or "")[:60],
            "comment_count": int(st.get("comment_count") or 0),
            "create_time": int(it.get("create_time") or 0),
        })
    return out[:limit]


def _resolve_work_ids(page, work_id=None, limit=3):
    """这轮要扫哪几条作品的评论区。

    显式给了 --work-id 就只用它；否则取最近几条「评论数 > 0」的作品。
    全部没评论才回落到 FALLBACK_WORK_ID。
    """
    if work_id:
        return [str(work_id).strip()]
    page.goto(MANAGE_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(4000)
    _dismiss_popups(page)
    page.wait_for_timeout(800)
    works = _recent_works(page, limit=8)
    ids = [w["id"] for w in works if w["comment_count"] > 0][:limit]
    return ids or [FALLBACK_WORK_ID]


def _open_comments(page, work_id):
    """打开某条作品的评论区，返回 (items, count)。"""
    page.goto(_comment_url(work_id), wait_until="domcontentloaded")
    page.wait_for_timeout(5500)
    _dismiss_popups(page)
    page.wait_for_timeout(1000)
    return _wait_comment_items(page)


def _pick_orig(ls):
    for ln in ls[1:]:
        if ln in ("回复", "删除", "举报", "取消", "发送"):
            continue
        if ln.isdigit() or _is_timestamp(ln):
            continue
        if ln.startswith("查看") and ln.endswith("回复"):
            continue
        return ln
    return ""


def _parse_item(item):
    """从一条评论元素里拆出 (昵称, 正文, 原始文本)。"""
    raw = item.inner_text()
    lines = [x.strip() for x in raw.split("\n") if x.strip()]
    name = lines[0] if lines else ""
    return name, _pick_orig(lines), raw


REPLY_AUTHOR = "小满"      # 我们自己在这条账号下的显示名
_AUTHOR_RE = re.compile(REPLY_AUTHOR + r"\s*\n\s*作者")


def _has_author_reply(item, page):
    """这条评论下面是不是已经有「小满 作者」的回复了。

    为什么不能只看本地台账：台账只记脚本自己发出去的那些。14:42 那条是
    鑫鑫在页面上手工发的，台账里没有，巡逻就当成新评论又回了一遍
    （18:24 重复回「童音才好…」就是这么来的）。所以以平台为准：
    展开回复串，看见「小满 / 作者」就认为已经回过。
    """
    try:
        text = item.inner_text()
        # 先看整块文本：「小满 / 作者」这种标记只要出现，就已经回过了。
        # 11-22 的重复就是「条回复」入口没展开（或没渲染出来）导致的漏判。
        if REPLY_AUTHOR in text and "作者" in text:
            return True
        if item.get_by_text("条回复").count() == 0:
            return False
        item.get_by_text("条回复").first.click(timeout=4000)
        page.wait_for_timeout(2200)
        return bool(_AUTHOR_RE.search(item.inner_text()))
    except Exception:  # noqa: BLE001 - 展开失败按「没回过」处理，宁可多问一次
        return False


def cmd_comments(work_id=None, limit_works=3):
    """读评论区（结构化）。不给 --work-id 就读最近几条有评论的作品。"""
    pw, context, page = _launch(headless=True)
    try:
        result = []
        for wid in _resolve_work_ids(page, work_id, limit=limit_works):
            items, n = _open_comments(page, wid)
            for i in range(n):
                try:
                    name, orig, _raw = _parse_item(items.nth(i))
                except Exception:  # noqa: BLE001 - 单条读失败不影响其他
                    continue
                result.append({"work_id": wid, "name": name, "text": orig})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        context.close()
        pw.stop()


def cmd_scan(limit_works=3, work_id=None):
    """只读扫描：把「还没回过」的评论吐成一行 JSON（前缀 SCAN_JSON:）。

    给自动巡逻用。不动任何按钮，纯读。
    """
    pw, context, page = _launch(headless=True)
    try:
        replied = _load_replied()
        out = []
        for wid in _resolve_work_ids(page, work_id, limit=limit_works):
            items, n = _open_comments(page, wid)
            for i in range(n):
                try:
                    name, orig, raw = _parse_item(items.nth(i))
                except Exception:  # noqa: BLE001
                    continue
                if not name or not orig:
                    continue
                key = _reply_key(name, orig)
                if key in replied:
                    continue
                # 台账之外再问一次平台：手工发过的那些台账没记
                if _has_author_reply(items.nth(i), page):
                    replied[key] = {"key": key, "name": name, "orig": orig,
                                    "reply": "(平台已有作者回复，跳过)", "ts": time.time()}
                    _save_replied(replied)
                    continue
                out.append({"work_id": wid, "name": name, "orig": orig,
                            "key": key, "raw": raw[:120]})
        print("SCAN_JSON:" + json.dumps(out, ensure_ascii=False))
        return 0
    finally:
        context.close()
        pw.stop()


def cmd_likes():
    pw, context, page = _launch(headless=False, offscreen=True)
    try:
        page.goto("https://www.douyin.com", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        if "验证" in page.title() or "验证" in _body_text(page)[:200]:
            print("BLOCKED_CAPTCHA")
            return 3
        # 点"通知"打开消息抽屉：这个元素在 DOM 重渲染里会被替换，
        # 单次点击常落空，必须重试并用面板内容判断是否真的打开了
        opened = False
        for _ in range(8):
            try:
                page.get_by_text("通知", exact=True).first.click(timeout=3000)
            except Exception:
                pass
            page.wait_for_timeout(1500)
            body_now = _body_text(page)
            if "赞了你的作品" in body_now or "推荐了你的" in body_now:
                opened = True
                break
        if not opened:
            print("NOTICE_NOT_OPENED")
            return 4
        page.wait_for_timeout(1000)
        data = page.evaluate(
            """
            () => {
              const all = Array.from(document.querySelectorAll('div,li'));
              const rows = all.filter(e => {
                const t = e.innerText || '';
                return (t.includes('赞了你的作品') || t.includes('推荐了你的'))
                  && t.length < 80
                  && e.querySelectorAll('a[href*="/user/"]').length >= 1;
              });
              const out = [];
              const seen = new Set();
              for (const it of rows) {
                const a = it.querySelector('a[href*="/user/"]');
                const name = a ? a.innerText.trim() : '';
                if (!name) continue;
                const lines = (it.innerText||'').split('\\n').map(s=>s.trim()).filter(Boolean);
                const key = name + '|' + lines.join('|');
                if (seen.has(key)) continue;
                seen.add(key);
                const action = lines.find(s => s.includes('赞了') || s.includes('推荐了')) || '';
                const time = lines[lines.length-1] || '';
                out.push({name, action, time});
              }
              return out;
            }
            """
        )
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    finally:
        context.close()
        pw.stop()


def cmd_publish(video, title, caption, confirm):
    video = Path(video)
    if not video.exists():
        print(f"视频文件不存在：{video}")
        return 1
    pw, context, page = _launch(headless=True)
    try:
        page.goto(UPLOAD_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3500)
        _discard_old_draft(page)
        page.set_input_files("input[type=file]", str(video))
        page.wait_for_url("**/content/post/video**", timeout=60000)
        print("进入编辑页，等视频转码和内容检测...", flush=True)
        page.wait_for_timeout(4000)
        _dismiss_popups(page)

        if not _wait_media_ready(page):
            print("WAIT_MEDIA_TIMEOUT：素材 240 秒还没处理完，这次没点发布。", flush=True)
            page.screenshot(path=str(PROJ / "ops" / "douyin_post" / "_publish_stuck.png"))
            return 1
        print("素材处理完成，填文案...", flush=True)

        print(f"填文案：标题 {len(title)} 字 / 描述 {len(caption)} 字", flush=True)
        if _fill_title_caption(page, title, caption):
            print("标题框就是描述框，只填描述，避免文案重复。", flush=True)

        page.wait_for_timeout(1500)
        if not confirm:
            shot = PROJ / "ops" / "douyin_post" / "_publish_preview.png"
            page.screenshot(path=str(shot))
            print("READY_TO_PUBLISH，未发布。预览截图：", shot)
            return 0

        # 点发布前后各截一张：失败时不用猜页面停在哪一步
        shot_dir = PROJ / "ops" / "douyin_post"
        page.screenshot(path=str(shot_dir / "_publish_before.png"))
        btn = None
        # 必须 exact=True：Playwright 的 get_by_role(name=) 默认是子串匹配，
        # name="发布" 会同时命中「发布暂存离开」（存草稿并退出编辑页），
        # 点到它页面会跳回上传页而不是发布成功页（11-15 12:1x 那次就是这么点的）。
        loc = page.get_by_role("button", name="发布", exact=True)
        for i in range(loc.count()):
            b = loc.nth(i)
            try:
                if b.is_visible():
                    btn = b
                    break
            except Exception:
                continue
        if btn is None:
            print("没找到精确匹配的「发布」按钮，放弃点击。", flush=True)
            page.screenshot(path=str(shot_dir / "_publish_nobtn.png"))
            return 1
        print(f"点「发布」按钮（共 {loc.count()} 个候选，取第一个可见的）", flush=True)
        btn.click(timeout=15000)
        page.wait_for_timeout(3000)
        for name in ("确认发布", "确认"):
            try:
                b = page.get_by_role("button", name=name).first
                if b.count() and b.is_visible():
                    b.click(timeout=3000)
                    print(f"点了二次确认「{name}」", flush=True)
                    page.wait_for_timeout(2000)
                    break
            except Exception:
                pass
        page.wait_for_timeout(4000)
        page.screenshot(path=str(shot_dir / "_publish_after.png"))
        ok, why = _publish_succeeded(page)
        if ok:
            print(f"PUBLISH_OK（{why}）")
            return 0
        print("PUBLISH_UNCERTAIN，需人工确认页面状态（已留 _publish_after.png）。")
        return 1
    finally:
        context.close()
        pw.stop()


REPLY_LOCK = PROJ / "data" / "douyin_media" / ".reply.lock"


def _acquire_reply_lock(max_age=600):
    """回评论串行化：cron 和手动可能同时跑，两条都读到空台账就会各发一遍。
    用 O_EXCL 建锁文件；超过 max_age 的旧锁当作崩溃残留直接清掉。"""
    try:
        REPLY_LOCK.parent.mkdir(parents=True, exist_ok=True)
        if REPLY_LOCK.exists() and time.time() - REPLY_LOCK.stat().st_mtime > max_age:
            REPLY_LOCK.unlink(missing_ok=True)
        fd = os.open(str(REPLY_LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except Exception:
        return True          # 建锁失败不阻塞主流程


def _release_reply_lock():
    try:
        REPLY_LOCK.unlink(missing_ok=True)
    except Exception:
        pass


def cmd_reply(match, text, confirm, work_id=None):
    """回复某条评论。默认只把字填好、停在发送前，带 --confirm 才点发送。

    不给 --work-id 时，会在最近几条有评论的作品里依次找 match，命中哪条就回哪条。
    """
    if not text.strip():
        print("EMPTY_TEXT")
        return 2
    if not _acquire_reply_lock():
        print("BUSY another reply is running")
        return 9
    try:
        pw, context, page = _launch(headless=True)
    except Exception:
        _release_reply_lock()
        raise
    try:
        replied = _load_replied()
        target = None
        who = ""
        orig = ""
        hit_work = ""
        candidates = []
        replied_names = []
        work_ids = _resolve_work_ids(page, work_id)
        for wid in work_ids:
            items, count = _open_comments(page, wid)
            if count == 0:
                continue
            for i in range(count):
                item = items.nth(i)
                try:
                    name, item_orig, raw = _parse_item(item)
                except Exception:  # noqa: BLE001
                    continue
                if name and name not in candidates:
                    candidates.append(name)
                if _reply_key(name, item_orig) in replied and name not in replied_names:
                    replied_names.append(name)
                if match and match in raw and target is None:
                    target = item
                    who = name
                    orig = item_orig
                    hit_work = wid
                    if _reply_key(name, orig) in replied:
                        print(f"ALREADY_REPLIED to={name} orig={orig}")
                        return 8
                    if _has_author_reply(item, page):
                        print(f"ALREADY_REPLIED_ON_PAGE to={name} orig={orig}")
                        return 8
            if target is not None:
                break

        if target is None:
            had = sum(1 for _ in work_ids)
            print("NOT_FOUND candidates=" + json.dumps(candidates, ensure_ascii=False)
                  + " replied=" + json.dumps(replied_names, ensure_ascii=False)
                  + " works=" + json.dumps(work_ids, ensure_ascii=False)
                  + " scanned=" + str(had))
            return 6

        target.get_by_role("button", name="回复").first.click(timeout=5000)
        page.wait_for_timeout(2000)
        box = target.locator("[contenteditable='true']").first
        box.click(timeout=4000)
        page.wait_for_timeout(500)
        page.keyboard.type(text, delay=40)
        page.wait_for_timeout(1200)
        typed = box.inner_text().strip()
        if text[:8] not in typed:
            print("TYPED_MISMATCH got=" + typed[:40])
            return 7

        if not confirm:
            shot = str(PROJ / "ops" / "douyin_post" / "_reply_preview.png")
            page.screenshot(path=shot)
            print(f"READY_TO_REPLY work={hit_work} to={who} orig={orig} text={text}")
            print("预览截图：" + shot)
            return 0

        target.get_by_role("button", name="发送").first.click(timeout=5000)
        page.wait_for_timeout(4000)
        body = _body_text(page)
        if "回复成功" in body or text[:10] in target.inner_text():
            print("REPLY_OK to=" + who)
            _append_replied(who, orig, text)
            return 0
        print("REPLY_UNCERTAIN")
        return 1
    finally:
        context.close()
        pw.stop()
        _release_reply_lock()


def main():
    ap = argparse.ArgumentParser(description="网页版抖音创作者中心驱动")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    sub.add_parser("check")
    sub.add_parser("comments")
    sub.add_parser("stickers")
    sub.add_parser("likes")
    sub.add_parser("comment_scan")  # 占位：实际用 scan
    scan = sub.add_parser("scan")
    scan.add_argument("--works", type=int, default=3, help="扫最近几条有评论的作品")
    scan.add_argument("--work-id", default="", help="只看这条作品")
    pub = sub.add_parser("publish")
    pub.add_argument("--video", required=True)
    pub.add_argument("--title", default="")
    pub.add_argument("--caption", default="")
    pub.add_argument("--confirm", action="store_true",
                     help="真发；不带则只准备、停在发布前")
    rep = sub.add_parser("reply")
    rep.add_argument("--match", required=True,
                     help="用昵称或评论里的片段定位要回的那条")
    rep.add_argument("--text", required=True)
    rep.add_argument("--work-id", default="",
                     help="只在指定作品里找；不给则跨最近几条作品找")
    rep.add_argument("--confirm", action="store_true",
                     help="真发；不带则只填好、停在发送前")
    args = ap.parse_args()

    if args.cmd == "login":
        sys.exit(cmd_login())
    if args.cmd == "check":
        sys.exit(cmd_check())
    if args.cmd == "comments":
        sys.exit(cmd_comments(getattr(args, "work_id", None)))
    if args.cmd == "scan":
        sys.exit(cmd_scan(args.works, args.work_id or None))
    if args.cmd == "stickers":
        sys.exit(cmd_stickers())
    if args.cmd == "likes":
        sys.exit(cmd_likes())
    if args.cmd == "publish":
        sys.exit(cmd_publish(args.video, args.title, args.caption, args.confirm))
    if args.cmd == "reply":
        sys.exit(cmd_reply(args.match, args.text, args.confirm, args.work_id or None))


if __name__ == "__main__":
    main()

"""带短信验证码接力的发布进程。

跑到「点发布 → 弹验证码框 → 点获取验证码」就挂住，把浏览器留在后台等；
插件那边把用户报的 6 位数字写进 .douyin_code.txt，这里读到就填进去点验证。
全程只上传一次、只触发一次短信，不重复走风控。

进度写在 .douyin_publish_status.json，供插件轮询：
  starting / waiting_media / waiting_code / verified / ok / failed
"""
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import web_douyin as wd  # noqa: E402


def _write_status(path: Path, **kw):
    kw["ts"] = time.time()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(kw, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _fill_code(page, code: str) -> bool:
    for sel in (lambda: page.get_by_placeholder("请输入验证码").first,
                lambda: page.locator("input[placeholder*='验证码']").first):
        try:
            inp = sel()
            if inp.count():
                inp.click(timeout=5000)
                inp.fill(code, timeout=5000)
                return True
        except Exception:
            continue
    return False


def _click_verify(page) -> bool:
    for sel in (lambda: page.get_by_role("button", name="验证", exact=True).first,
                lambda: page.get_by_text("验证", exact=True).last):
        try:
            b = sel()
            if b.count() and b.is_visible():
                b.click(timeout=5000)
                return True
        except Exception:
            continue
    return False


def _acquire_single_instance(lock_path: Path):
    """拿发布进程的单实例锁。拿到返回文件句柄，拿不到返回 None。

    为什么必须有这道锁：11-17 11:45 那条其实已经发布成功，但旧的成功判据
    （只找「作品管理」一词）把它误判成 failed，小满以为没发出去又喊了一次「发」，
    11:57 起了第二个进程。两个进程共用同一份 persistent profile（同一个
    user_data_dir），第二个的上传入口被抢、`set_input_files` 等 30 秒超时，
    于是报"上传卡死"；更糟的是它一旦成功就会重复发一条一模一样的作品。
    锁由操作系统持有，进程退出自动释放，不需要手工清残留。
    """
    fh = open(lock_path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _verify_work_list(page, caption, prev_head_id=None, tries=3, gap_s=30):
    """作品列表硬核对，允许入库延迟。

    抖音入库有延迟，刚点完发布马上去查可能还是旧的；所以 False 也要再等一会儿
    重查，只有查到了 True 才提前收。None 表示接口本身没拉通，也重试。

    prev_head_id 是发布前记下的头条 id，传进来才能识别"本次根本没新增"。
    """
    last = (None, "")
    for i in range(max(1, tries)):
        try:
            last = wd._verify_in_work_list(page, caption, prev_head_id=prev_head_id)
        except Exception as e:  # noqa: BLE001 - 核对边界
            last = (None, f"核对异常：{type(e).__name__}")
        if last[0] is True:
            return last
        if i < tries - 1:
            time.sleep(gap_s)
    return last


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--caption", required=True)
    ap.add_argument("--dir", required=True, help="状态文件目录（与插件共享）")
    ap.add_argument("--hold", type=int, default=600, help="等验证码的最长秒数")
    a = ap.parse_args()

    d = Path(a.dir)
    d.mkdir(parents=True, exist_ok=True)
    status = d / ".douyin_publish_status.json"
    codef = d / ".douyin_code.txt"
    logf = d / ".douyin_publish_hold.log"
    lockf = d / ".douyin_publish.lock"

    lock = _acquire_single_instance(lockf)
    if lock is None:
        # 已经有一个发布进程在跑：直接退出，绝不并发抢同一份浏览器 profile
        _write_status(status, stage="failed",
                      reason="上一条发布还在进行中，这次不重复发（避免发两条一样的）")
        with open(logf, "a", encoding="utf-8") as lg:
            print(time.strftime("%H:%M:%S ") + "另一个发布进程在跑，本次退出", file=lg, flush=True)
        return 2

    log = open(logf, "a", encoding="utf-8")
    print("=" * 60, file=log)
    print(time.strftime("%H:%M:%S ") + f"新进程 pid={__import__('os').getpid()} "
          f"title={len(a.title)}字 caption={len(a.caption)}字", file=log, flush=True)

    def say(m: str):
        print(time.strftime("%H:%M:%S ") + m, file=log, flush=True)

    codef.unlink(missing_ok=True)
    _write_status(status, stage="starting")

    pw, context, page = wd._launch(headless=True)
    prev_head_id = ""      # 发布前的头条 id，供"必须新增"的硬核对用；取不到就留空
    try:
        # 先摸一把当前作品列表的头条 id，作为"这次到底有没有新增"的基线。
        # 必须在进上传页之前摸：进了编辑页再跳走会丢编辑状态。
        try:
            page.goto(wd.MANAGE_URL, wait_until="domcontentloaded")
            page.wait_for_timeout(2500)
            works = wd._recent_works(page, limit=1)
            if works:
                prev_head_id = str(works[0].get("id") or "")
            say(f"发布前头条 id={prev_head_id or '(空)'}")
        except Exception as e:  # noqa: BLE001 - 摸不到就退回旧判据，不阻断发布
            say(f"摸头条失败（不影响发布）：{type(e).__name__}")

        page.goto(wd.UPLOAD_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(3500)
        wd._discard_old_draft(page)
        # 上传入口是懒挂载的，30 秒默认超时等不到就报"卡死"说不清原因。
        # 放宽到 90 秒，并且先把页面状态记下来，失败时能看出是登录失效还是改版。
        try:
            page.wait_for_selector("input[type=file]", timeout=90000, state="attached")
        except Exception:
            body = wd._body_text(page)
            page.screenshot(path=str(d / "_hold_noupload.png"))
            # 判"真的要重新登录"必须用明确的字样。原来只写 "登录" in body[:200]，
            # 页面里随便出现一次「退出登录」「登录后可见」就会命中，然后报一句
            # "登录态失效了"把人往扫码登录上带——2026-11-19 16:42 就是这么误报的，
            # 那次其实是两个发布进程抢同一个 profile，登录一直是好的。
            if "扫码登录" in body or "请登录" in body or "登录后可见" in body:
                raise RuntimeError("上传页要求重新登录，登录态失效了")
            raise RuntimeError("上传页 90 秒没有出现上传入口（可能是页面改版、被风控拦下，"
                               "或者有另一个抖音进程正在用同一个 profile），"
                               "已留 _hold_noupload.png")
        page.set_input_files("input[type=file]", a.video, timeout=120000)
        page.wait_for_url("**/content/post/video**", timeout=90000)
        say("进入编辑页")
        _write_status(status, stage="waiting_media")

        if not wd._wait_media_ready(page, timeout_s=300):
            say("素材处理超时")
            _write_status(status, stage="failed", reason="素材处理超时，没点发布")
            return 1

        wd._fill_title_caption(page, a.title, a.caption)
        page.wait_for_timeout(1500)

        loc = page.get_by_role("button", name="发布", exact=True)
        say(f"点发布（候选 {loc.count()}）")
        loc.last.click(timeout=15000)

        boxed = False
        for _ in range(10):
            page.wait_for_timeout(4000)
            body = wd._body_text(page)
            if "获取验证码" in body or "短信验证码" in body:
                boxed = True
                break
            if wd._publish_succeeded(page)[0]:
                break
        page.screenshot(path=str(d / "_hold_after_click.png"))

        if boxed:
            sent = False
            for sel in (lambda: page.get_by_text("获取验证码", exact=True).first,
                        lambda: page.get_by_text("获取验证码").first):
                try:
                    t = sel()
                    if t.count() and t.is_visible():
                        t.click(timeout=5000)
                        sent = True
                        break
                except Exception:
                    continue
            say(f"已触发短信={sent}")
            page.screenshot(path=str(d / "_hold_code_box.png"))
            _write_status(status, stage="waiting_code", sms_sent=sent)

            code = ""
            t0 = time.time()
            while time.time() - t0 < a.hold:
                if codef.exists():
                    try:
                        txt = codef.read_text(encoding="utf-8").strip()
                    except Exception:
                        txt = ""
                    if txt:
                        code = txt
                        break
                time.sleep(4)
            if not code:
                # 没等到码也可能已经发出去了（短验框有时是风控弹窗，码到了才生效，
                # 也有平台没等验证就把内容放行的情形）。先问列表再下结论。
                say("验证码等待超时，先核作品列表")
                verified, vwhy = _verify_work_list(page, a.caption, prev_head_id=prev_head_id)
                if verified is True:
                    say(f"验证码超时但列表已核对到，判成功 {vwhy}")
                    _write_status(status, stage="ok", url=page.url,
                                  evidence="验证码等待超时，但作品已入库",
                                  list_check=vwhy)
                    return 0
                say(f"验证码等待超时且列表没有：{vwhy}")
                _write_status(status, stage="failed",
                              reason=f"验证码等待超时，且作品列表未核对到（{vwhy}）")
                return 1

            say(f"收到验证码 {code}")
            filled = _fill_code(page, code)
            page.screenshot(path=str(d / "_hold_filled.png"))
            verified = _click_verify(page) if filled else False
            say(f"填码={filled} 点验证={verified}")
            if not filled or not verified:
                _write_status(status, stage="failed", reason="验证码框填不进去")
                return 1
            _write_status(status, stage="verified", code=code)
        else:
            say("没弹验证码，直接等结果")

        ok = False
        why = ""
        for i in range(40):
            page.wait_for_timeout(5000)
            ok, why = wd._publish_succeeded(page)
            if ok:
                break
            if i % 3 == 0:
                say(f"[{(i + 1) * 5}s] url={page.url[:70]}")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(d / "_hold_result.png"))

        # 页面文案会随改版变（11-16「作品管理」改叫「内容管理」就误报过一次失败），
        # 所以不管页面怎么说，都以作品列表接口为准：列表里查到 = 真发出去了。
        verified, vwhy = _verify_work_list(page, a.caption, prev_head_id=prev_head_id)
        if verified is True:
            if not ok:
                why = f"{why}；但列表已核对到，判成功" if why else "列表已核对到"
            ok = True
        elif verified is False:
            ok = False
            why = f"{why}，但{vwhy}" if why else vwhy
        say(f"判定={why} 列表核对={vwhy or '未核'}")
        _write_status(status, stage="ok" if ok else "failed", url=page.url,
                      evidence=why, list_check=vwhy,
                      reason="" if ok else (why or "页面没出现发布成功"))
        say(f"结果={'OK' if ok else 'FAILED'} url={page.url}")
        return 0 if ok else 1
    except Exception as e:  # noqa: BLE001 - 兜底把异常写进状态，别让插件干等
        say(f"异常 {type(e).__name__}: {e}")
        # 流程炸了不等于没发出去：11-17 11:58 那条就是页面早跳走了、脚本补上传超时，
        # 实际 11:58:21 已入库。异常路径同样先问一次作品列表再下结论。
        verified, vwhy = None, ""
        try:
            verified, vwhy = _verify_work_list(page, a.caption, prev_head_id=prev_head_id)
        except Exception as e2:  # noqa: BLE001
            vwhy = f"核对失败: {type(e2).__name__}"
        if verified is True:
            say(f"异常但列表已核对到，判成功 {vwhy}")
            _write_status(status, stage="ok", url=getattr(page, "url", ""),
                          evidence=f"流程异常（{type(e).__name__}: {e}），但{vwhy}",
                          list_check=vwhy)
            return 0
        _write_status(status, stage="failed", reason=f"{type(e).__name__}: {e}")
        return 1
    finally:
        try:
            context.close()
            pw.stop()
        except Exception:
            pass
        log.close()
        try:
            lock.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())

"""用抖音 App 发一条作品（真机 / 模拟器 + adb + uiautomator）。

为什么不用接口：抖音开放平台不向个人账号开放发布能力，协议逆向又会在风控
改版时整体失效。App + adb 是本地能长期跑的唯一路径，代价是选择器随版本漂移。

下面所有坐标和控件 id 都是在荣耀 200 Pro（ELP-AN00，1224x2700）上实测的，
不是猜的。换机型或抖音大改版后先跑 --inspect 重新量一遍。

用法：
    set ADB=E:\\platform-tools\\adb.exe
    python douyin_post.py --inspect              # 打印当前页面控件
    python douyin_post.py --caption "文案" --dry  # 走到发布页但停在"发作品"前
    python douyin_post.py --caption "文案"        # 真的发出去
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from adb_ui import Adb, AdbError

PACKAGE = "com.ss.android.ugc.aweme"
ACTIVITY = ".main.MainActivity"

# ---- 能 dump 到的静态页面：走控件定位 ----
SEL_ALBUM = ("相册",)            # 拍摄页右下，content-desc="相册"，id 尾 cnv
SEL_IMAGE_TAB = ("图片",)        # 相册页分类 tab
SEL_VIDEO_TAB = ("视频",)        # 相册页分类 tab（发视频时用）
SEL_NEXT = ("下一步",)           # 预览页底部 / 编辑页右上

# ---- 自绘按钮没有文本节点，只能按屏幕比例点 ----
RATIO_CREATE = (0.5000, 0.9707)          # 首页底部 ＋ / 拍摄（真机 611,2621 / 1224x2700）
RATIO_NEXT_FALLBACK = (0.7027, 0.9611)   # "下一步"找不到文本时兜底（图文/视频两页都落在这）
RATIO_PUBLISH = (0.8088, 0.9593)         # 发布页右下"发作品"

# 描述框（发布页可 dump：标题 id=imv，描述 id=h-i）
SEL_CAPTION_ID = "h-i"
SEL_CAPTION_TEXT = ("添加作品描述", "说点什么", "添加描述")


def log(msg: str) -> None:
    print(f"[douyin] {msg}", flush=True)


def dump_texts(adb: Adb, limit: int = 60) -> None:
    """打印当前页面的可点控件，用来更新选择器。"""
    xml = adb.dump()
    nodes = adb.nodes(xml)
    shown = 0
    for n in nodes:
        if not (n.text or n.desc or n.resource_id):
            continue
        print(f"  {n.cls.split('.')[-1]:<14} text={n.text!r:<26} desc={n.desc!r:<18} "
              f"id={n.resource_id.split('/')[-1]:<6} {n.bounds}")
        shown += 1
        if shown >= limit:
            break
    if shown == 0:
        log("这一页没有可识别控件（可能是视频流全屏，uiautomator 拿不到树）")


def ensure_foreground(adb: Adb, retries: int = 3) -> None:
    for i in range(retries):
        if adb.current_package() == PACKAGE:
            return
        log(f"抖音不在前台（当前 {adb.current_package() or '未知'}），拉起一次")
        adb.shell("am", "start", "-n", f"{PACKAGE}/{ACTIVITY}")
        time.sleep(4)
    if adb.current_package() != PACKAGE:
        raise AdbError("拉不起抖音：检查包名 / 是否登录 / 是否有开屏广告")


def tap_ratio(adb: Adb, ratio: tuple, note: str = "") -> None:
    w, h = adb.wm_size()
    adb.tap(int(w * ratio[0]), int(h * ratio[1]))
    if note:
        log(note)


def _has(adb: Adb, **kw) -> bool:
    """find 的布尔版：dump 不到就返回 False，不抛异常。"""
    try:
        return adb.find(**kw) is not None
    except AdbError:
        return False


def clear_draft(adb: Adb) -> bool:
    """抖音会把上次没发完的作品存成草稿，点 ＋ 直接恢复进发布页。

    2026-11-14 实测踩到：脚本点 ＋ 后落到草稿的发布页，dump 里没有"相册"，
    被误判成"这个版本入口换了"。这里返回并点「不保存返回」把它清掉。
    """
    for _ in range(4):
        adb.key("KEYCODE_BACK")
        time.sleep(1.2)
        if _has(adb, text="不保存返回"):
            n = adb.find(text="不保存返回")
            adb.tap_node(n)
            log("已清掉上次的草稿")
            time.sleep(1.5)
            return True
    return False


def step_create(adb: Adb, retries: int = 2) -> None:
    """首页点底部 ＋ 进拍摄页。

    首页是视频流，uiautomator 永远 idle 不了（`could not get idle state`），
    所以这里不 dump，直接按坐标点。点完再看落点：没看到"相册"就是落进了草稿，
    清掉草稿后重点一次。
    """
    for attempt in range(retries + 1):
        tap_ratio(adb, RATIO_CREATE, "已点底部 ＋")
        time.sleep(3.0)
        # 拍摄页的"相册"是 content-desc；给相机启动留点时间
        for _ in range(20):
            if _has(adb, desc="相册"):
                return
            time.sleep(0.5)
        if attempt < retries:
            log("没看到拍摄页的「相册」，可能落进了草稿，清理后重试")
            clear_draft(adb)
            time.sleep(2.0)
    raise AdbError("点 ＋ 之后进不了拍摄页"
                   "（可能有相机权限弹窗，或这个版本入口换了）")


def step_album(adb: Adb) -> None:
    """拍摄页 → 相册。"""
    n = None
    for _ in range(20):
        n = adb.find(desc="相册")
        if n is not None:
            break
        time.sleep(0.5)
    if n is None:
        raise AdbError("进不了相册：拍摄页上没找到 content-desc='相册'"
                       "（可能有相机权限弹窗，或这个版本入口换了）")
    adb.tap_node(n)
    log("已进相册")
    time.sleep(2.5)


def step_image_tab(adb: Adb) -> None:
    """相册页切到"图片"分类，保证第一格是图片而不是视频。"""
    for c in SEL_IMAGE_TAB:
        n = adb.find(text=c)
        if n is not None:
            adb.tap_node(n)
            log(f"已切到「{c}」分类")
            time.sleep(1.8)
            return
    log("没找到分类 tab，按默认（全部）继续")


def step_video_tab(adb: Adb) -> None:
    """相册页切到"视频"分类。

    实测相册页 tab 依次是「全部 / 视频 / 图片 / 动图 / 人像」，
    "视频" 是第二个，要比"图片"先被匹配到才不会点错。
    """
    for c in SEL_VIDEO_TAB:
        n = adb.find(text=c)
        if n is not None:
            adb.tap_node(n)
            log(f"已切到「{c}」分类")
            time.sleep(1.8)
            return
    raise AdbError("相册页没找到「视频」分类 tab，这个版本可能改了结构")


def step_pick_media(adb: Adb, index: int = 1) -> None:
    """选相册里第 index 个格子。

    图片格子在无障碍树里没有 text/desc，只能按位置。整块区域在 y>560 以下
    （上面是搜索框和分类 tab），格子是边长 >200 的 ImageView。
    真 dump 不到时退回按 3 列网格的比例坐标点。
    """
    try:
        nodes = [n for n in adb.nodes()
                 if n.cls.endswith("ImageView")
                 and (n.bounds[2] - n.bounds[0]) > 200
                 and n.bounds[1] > 560]
    except AdbError:
        nodes = []

    if len(nodes) >= index:
        adb.tap_node(nodes[index - 1])
        log(f"已选第 {index} 个格子（控件定位）")
    else:
        w, h = adb.wm_size()
        # 实测第一格中心 (168, 658) / 1224x2700，按比例兜底
        col = (index - 1) % 3
        row = (index - 1) // 3
        x = int(w * (0.1373 + 0.333 * col))
        y = int(h * (0.2437 + 0.151 * row))
        adb.tap(x, y)
        log(f"已选第 {index} 个格子（坐标兜底 {x},{y}）")
    time.sleep(1.8)


def step_next(adb: Adb, note: str) -> None:
    """点"下一步"（预览页 → 编辑页 → 发布页）。

    视频预览页在播片，uiautomator 永远 idle 不了、dump 直接抛错，
    所以 find 失败必须当成"没找到"继续走坐标兜底，不能让它中断流程。
    """
    for _ in range(20):
        try:
            n = adb.find(text="下一步")
        except AdbError:
            n = None
            break          # dump 已经失败，继续等也没用，直接兜底
        if n is not None:
            adb.tap_node(n)
            log(f"已点下一步（{note}）")
            time.sleep(2.0)
            return
        time.sleep(0.5)
    tap_ratio(adb, RATIO_NEXT_FALLBACK, f"没找到文本，坐标兜底点下一步（{note}）")
    time.sleep(2.0)


def step_caption(adb: Adb, caption: str) -> None:
    """把文案写进描述框。

    描述框是发布页唯一能稳定 dump 到的 EditText（id 尾 h-i），
    正文输入走 ADBKeyboard 的 base64 广播。
    """
    box = adb.find(rid=SEL_CAPTION_ID)
    if box is None:
        for c in SEL_CAPTION_TEXT:
            box = adb.find(text=c)
            if box is not None:
                break
    if box is None:
        raise AdbError("找不到描述输入框（用 --inspect 看发布页的 EditText）")
    adb.tap_node(box)
    time.sleep(1.2)
    adb.clear_text()
    time.sleep(0.6)
    adb.type_text(caption)
    time.sleep(1.0)
    adb.key("KEYCODE_BACK")   # 键盘开着时 back 只收键盘，不会退出页面
    time.sleep(0.8)

    check = adb.find(rid=SEL_CAPTION_ID)
    got = check.text if check else ""
    if caption[:6] and caption[:6] not in got:
        log(f"警告：描述框里读到 {got!r}，和输入的文案对不上")
    else:
        log(f"文案已落进描述框（{len(caption)} 字）")


def step_publish(adb: Adb, dry: bool) -> None:
    if dry:
        log("--dry：停在发布页，没有点「发作品」")
        dump_texts(adb, limit=30)
        return
    tap_ratio(adb, RATIO_PUBLISH, "已点「发作品」")
    time.sleep(4)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="抖音发作品（本地 adb 自动化）")
    ap.add_argument("--adb", default=os.environ.get("ADB", "adb"))
    ap.add_argument("--serial", default=os.environ.get("ADB_SERIAL") or None)
    ap.add_argument("--caption", default="")
    ap.add_argument("--media-index", type=int, default=1)
    ap.add_argument("--video", action="store_true",
                    help="发视频（走相册「视频」分类），默认发图文")
    ap.add_argument("--dry", action="store_true", help="不点最后的「发作品」")
    ap.add_argument("--inspect", action="store_true", help="只打印当前页面控件")
    args = ap.parse_args(argv)

    adb = Adb(args.adb, args.serial)
    try:
        if args.inspect:
            log(f"前台包名: {adb.current_package() or '未知'}")
            dump_texts(adb)
            return 0

        if not args.caption:
            log("必须给 --caption")
            return 2

        ensure_foreground(adb)
        step_create(adb)
        step_album(adb)
        if args.video:
            step_video_tab(adb)
        else:
            step_image_tab(adb)
        step_pick_media(adb, args.media_index)
        step_next(adb, "预览页")
        step_next(adb, "编辑页")
        step_caption(adb, args.caption)
        step_publish(adb, args.dry)
        log("完成")
        return 0
    except AdbError as exc:
        log(f"失败: {exc}")
        try:
            log("--- 当前页面控件 ---")
            dump_texts(adb, limit=40)
        except AdbError:
            log("当前页面也 dump 不到（首页视频流属于这种情况）")
        return 1


if __name__ == "__main__":
    sys.exit(main())

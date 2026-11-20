"""大肥鱼画图插件：通义万相文生图（阿里云百炼，代金券抵扣）"""

import asyncio
import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image
from astrbot.api.star import Context, Star, register
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path


def _find_ffmpeg() -> str:
    """定位 ffmpeg：PATH 优先，其次当前解释器自带的 ffmpeg_bin，最后 ASTRBOT_FFMPEG。

    不把开发机绝对路径写进源码（换机器/换用户目录就失效）。
    """
    import os
    import shutil

    cand = shutil.which("ffmpeg")
    if cand:
        return cand
    env = os.environ.get("ASTRBOT_FFMPEG") or os.environ.get("FFMPEG_BINARY")
    if env and Path(env).exists():
        return env
    local = Path(sys.executable).parent / "ffmpeg_bin" / "ffmpeg.exe"
    return str(local) if local.exists() else ""


# 原生多模态生成接口（标准 dashscope host，百炼 key 直接可用）。
# 注意：OpenAI 兼容的 /compatible-mode/v1/images/generations 在通用 host 上 404，
# 实测这个 endpoint 走 messages 格式稳定，文生图/图生图都用它。
MULTIMODAL_URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
# qwen-image-2.1-turbo 支持图生图（1-10 张参考图），性价比最高。
# 想画质更好可改 qwen-image-2.1-pro。
DEFAULT_MODEL = "qwen-image-2.1-turbo"
# 评论图片表情的视觉理解走 OpenAI 兼容接口（原生 multimodal-generation 不支持
# qwen-vl 系列，实测 404）；qwen3-vl-plus 能看图、读图上文字、判断情绪。
# 【已停用 2026-11-16】表情读图改走本地 qwen2.5vl:3b（见 _describe_sticker_local），
# 下面三个常量保留只为了回滚时少改一处，当前没有任何调用点。
VL_CHAT_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
VL_MODEL = "qwen3-vl-plus"
VL_PROMPT = (
    "这是抖音评论区里的一张图片表情。请用中文简要给出："
    "1)画面里有什么（角色、动作、场景）；2)图上的文字（没有就写“无”）；"
    "3)它在评论里想表达的情绪或意图（如鼓励、搞笑、捧场、宠溺、安慰）。"
    "整体控制在80字以内，不要分点标题，直接说。"
)
MAX_PROMPT_LEN = 400
# 生图尺寸：抖音是竖屏，9:16 直接对齐；qwen-image-2.1 计费与分辨率无关，
# 挑竖屏不吃亏。要改回方图就写 "1024*1024"，价格不变。
IMAGE_SIZE = "1080*1920"
# 一次最多喂几张角色参考图。官方支持 10 张，但堆同类图会互相干扰。
# 现在是四张分工：正面 / 侧脸 / 唱歌 / 全身，一张管一件事。
# （曾经写 3：按文件名排序只取到 03，04_full 那张全身图一直没生效，
#   所以她画全身构图老是飘。11-17 起改成 4。）
MAX_REF_IMAGES = 4
PLUGIN_DIR = "astrbot_plugin_dafeiyu_draw"

# 发抖音的冷却时间（小时）。新号发太密容易被判成营销号，所以放长。
# 12 小时 = 一天最多两条（早上一条、晚上一条）。
# 想让她更活跃就改小这里，别去改函数里的判断。
DOUYIN_COOLDOWN_HOURS = 12

# 抖音发布页两个字段各有自己的上限，不要混用：
# 标题（作品标题）最多 20 字，显示在视频下方那一行；
# 描述（作品描述）最多 3000 字，是正文，可以带话题和换行。
# 之前 title 是 caption[:30]，中文 30 字超过标题上限，且和描述同文，
# 下游脚本判定"标题是描述的子串"就直接跳过填标题，标题框一直是空的。
DOUYIN_TITLE_MAX = 20
DOUYIN_DESC_MAX = 3000

# 配音念的句子长度上限。描述放开到 3000 字以后，如果还照旧念整段 caption，
# 一条静图视频会变成十几分钟的口播（TTS 也会白烧一遍额度）。
# 没写 lead_text 时只念描述的首句，且不超过这个字数（约 20 秒）。
DOUYIN_SPOKEN_MAX = 90


# 发布口令闸门：只有鑫鑫这一句话本身是在下"发"的指令，才允许点发送。
# 为什么要有这道闸：2026-11-15 10:12 鑫鑫问的是"你能发抖音吗"（问能力），
# 模型把它当成授权，21 秒后把两小时前准备好的草稿 confirm=True 发了出去。
# 询问能力 ≠ 授权发布，所以判定放在这一层，不让模型自己解释上下文。
#
# 判定用整句白名单，不用"包含发字"：否则"你今天发了几条了""我看到了你发的抖音"
# 都会被当成授权。宁可误拒（用户再说一句"发"就能过），不可误放（发出去收不回）。
_GO_RE = re.compile(
    r"^(?:好|那|你|就|现在|现在就|马上|立刻|可以|行|嗯|好嘞|那你就|可以啊|赶紧|快点)?"
    r"(?:发|发出去|发一下|发吧|发了|发个|发布|发视频|发这条|传上去|上传|推上去|放出去)"
    r"(?:吧|了|呀|啊|哈|一下|去吧|吧你|试试|试一下|看看)?$"
)
_GO_STRIP = re.compile(r"[\s，。！？、,.!?~～…]+")


def _is_go_ahead(text: str) -> bool:
    """判断用户这一句是不是在明确让我发出去。"""
    t = _GO_STRIP.sub("", (text or "").strip())
    if not t or len(t) > 8:
        return False
    return bool(_GO_RE.match(t))


_GO_REFUSAL = ("这次没发。你刚那句不是在说「发」，我先停在发送前。"
               "真要发，就回我一个「发」字，我再点发送。")


def _take_profile_lock(lock_file: Path) -> bool:
    """抢「同一个浏览器 profile 只能一个人用」的锁。抢到返回 True。

    2026-11-19 16:42 的教训：两个发布进程只差 49 秒先后起来，都去开同一个
    douyin_web_profile，后来的把先来的会话挤坏，先来的在 _hold_noupload.png
    里报「上传页要求重新登录，登录态失效了」——**登录其实好好的**，只是被
    自己人撞掉了。事后单独探过：上传入口照样挂载、cookie 81 个、
    sessionid/sid_tt 全在、"登录"两个字在页面里出现 0 次。

    所以并发必须先拦住，而不是等到报错再解释。锁文件与 douyin_watch 共用，
    谁在用谁就先占着。
    """
    import time as _t
    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        if lock_file.exists():
            age = _t.time() - lock_file.stat().st_mtime
            if age < 600:          # 十分钟内算"有人还在用"（hold 最长 600 秒）
                return False
            lock_file.unlink(missing_ok=True)
        lock_file.write_text(str(int(_t.time())), encoding="utf-8")
        return True
    except Exception as e:  # noqa: BLE001 - 拿不到锁就当拿不到，宁可拒绝也不并发
        logger.warning("[profile-lock] 抢锁失败：%s", e)
        return False


def _release_profile_lock(lock_file: Path) -> None:
    try:
        lock_file.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _user_text(event) -> str:
    """取触发这一轮的**用户原话**。取不到就返回空串（按"没授权"处理）。

    必须先读 message_obj.message_str 而不是 event.message_str：
    语音识别那条链路会把 event.message_str 后面拼上
    「（下面是用户发的语音转成的文字）：…」，意图包也可能往里追加。拿这种
    被改写过的长串去判发布口令，用户明明只打了一个「发」，也会因为
    长度超过 8 个字被判成"不是在说发"——2026-11-19 一整天发不出去，
    直接原因就是这个。原始对象上的那一份才是他真正打的字。
    """
    try:
        obj = getattr(event, "message_obj", None)
        raw = getattr(obj, "message_str", None)
        if isinstance(raw, str) and raw.strip():
            return raw
    except Exception:  # noqa: BLE001 - 事件结构因适配器而异
        pass
    for attr in ("message_str", "message"):
        v = getattr(event, attr, None)
        if isinstance(v, str) and v.strip():
            return v
    try:
        obj = getattr(event, "message_obj", None)
        parts = getattr(obj, "message", None) or []
        return "".join(getattr(p, "text", "") or "" for p in parts)
    except Exception:  # noqa: BLE001 - 事件结构因适配器而异
        return ""


class DrawMixin:
    """画图模块（原 astrbot_plugin_dafeiyu_draw 整体迁入，无 @register）。"""

    def setup_draw(self):
        self.data_dir = Path(get_astrbot_plugin_data_path()) / PLUGIN_DIR / "outputs"
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def _model(self) -> str:
        # 只有 qwen-image 系列能走 multimodal-generation 的图生图；wanx* 是独立的
        # text2image 接口，配置里写成 wanx2.1-t2i-turbo 再带参考图会稳定 400
        # InvalidParameter / url error（11-15 10:20、11:05 两次都是这个原因）。
        try:
            model = str(self.config.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        except Exception:
            return DEFAULT_MODEL
        if not model.startswith("qwen-image"):
            logger.warning(
                f"[dafeiyu_draw] 配置的 model={model} 不是多模态图像模型"
                f"（需 qwen-image-*），本次回退 {DEFAULT_MODEL}")
            return DEFAULT_MODEL
        return model

    def _read_key(self) -> str:
        # 优先用插件配置里显式写的 key，留空则回退主配置的 aliyun_bailian_source
        try:
            cfg_key = str(self.config.get("api_key") or "").strip()
            if cfg_key:
                return cfg_key
        except Exception:
            pass
        try:
            data_root = Path(get_astrbot_plugin_data_path()).parent
            # AstrBot 4.x 的主配置在 data/cmd_config.json；旧版本可能在 data/config/
            p = data_root / "cmd_config.json"
            if not p.exists():
                p = data_root / "config" / "cmd_config.json"
            cfg = json.loads(p.read_text(encoding="utf-8-sig"))
            for src in cfg.get("provider_sources", []):
                if src.get("id") == "aliyun_bailian_source":
                    keys = src.get("key") or []
                    if keys:
                        return keys[0]
        except Exception as e:  # noqa: BLE001 - config boundary
            logger.warning(f"[dafeiyu_draw] 读 key 失败: {e}")
        return ""

    def _ref_images(self) -> list:
        # get_astrbot_plugin_data_path() 指向 data/plugin_data，上一级才是 data。
        # 只认 refs/ 下的 jpg 定妆图：浅灰底、背景干净，人物之外的东西一律不留。
        # 早期那张带宴会厅、碗筷的 ref_character.jpg 已删除：它会把场景往新图里
        # 泄漏，留着反而有害，所以不再做回退。
        # 11-20 整批换新：鑫鑫给了四张高精度图（正面/侧身/唱歌/全身），四张原图都带
        # 明显景别（云雾、海面水母、木栈道、花海夕阳），直接放进来会把场景带进每一张
        # 新图，所以先用生图把背景统一压成浅灰蓝纯色、只留人物，再转成真 JPEG
        # （长边 1600，单张 200~300 KB）放进 refs/；旧四张备份在 ../refs_bak_20261120/。
        # 上一轮（11-17）换掉 03/04 时抠的浅灰底图，已随这批归档到 refs_bak_20261117/。
        # 一张都没有时返回空列表，由调用方降级成纯文生图并打日志。
        base = Path(get_astrbot_plugin_data_path()).parent / "douyin_media"
        refs_dir = base / "refs"
        if not refs_dir.is_dir():
            return []
        imgs = sorted(
            p for p in refs_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".jpg"
        )
        return imgs[:MAX_REF_IMAGES]

    async def _generate_image(self, prompt: str) -> Path:
        # 注意：不能叫 _generate，否则会被主类 ShihaiBehaviorPlugin._generate
        # （行为生成，签名 action/anchor/state）覆盖，画图调用必然报缺少参数
        key = self._read_key()
        if not key:
            raise RuntimeError("没有可用的百炼 key")
        prompt = (prompt or "").strip()[:MAX_PROMPT_LEN]
        refs = self._ref_images()

        def _blocking() -> Path:
            import base64  # noqa: PLC0415
            import requests  # noqa: PLC0415

            content = []
            # 有参考图就走图生图：锁定同一只鲸鱼娘的长相，prompt 只改动作/场景/表情；
            # 参考图缺失时只发 text，回退成纯文生图，不直接报错中断。
            for f in refs:
                mime = "image/png" if f.suffix.lower() == ".png" else "image/jpeg"
                b64 = base64.b64encode(f.read_bytes()).decode("ascii")
                content.append({"image": f"data:{mime};base64,{b64}"})
            if not refs:
                logger.warning("[dafeiyu_draw] 没找到角色参考图，退回纯文生图")
            content.append({"text": prompt})
            body = {
                "model": self._model(),
                "input": {"messages": [{"role": "user", "content": content}]},
                "parameters": {"n": 1, "size": IMAGE_SIZE,
                               "prompt_extend": True},
            }
            r = requests.post(
                MULTIMODAL_URL,
                headers={"Authorization": f"Bearer {key}",
                         "Content-Type": "application/json"},
                json=body, timeout=180)
            if r.status_code != 200:
                # 保留足够诊断信息：status / request_id / 请求体积 / 服务端原文。
                # 2026-11-15 10:20 那次只截了 200 字符，事后既无法定位也无法复现，
                # 只能靠同参数重打三次来排除，代价高。这里一次留全。
                req_id = ""
                try:
                    req_id = (r.headers.get("x-request-id")
                              or str(r.json().get("request_id", "")))
                except Exception:  # noqa: BLE001 - 诊断信息尽力而为
                    pass
                n_img = sum(len(c["image"]) for c in content if "image" in c)
                raise RuntimeError(
                    f"生成请求失败 status={r.status_code} request_id={req_id} "
                    f"image_b64_chars={n_img} prompt_chars={len(prompt)} "
                    f"{r.text[:600]}")
            data = r.json()
            try:
                msg_content = data["output"]["choices"][0]["message"]["content"]
                img_url = next(c["image"] for c in msg_content if "image" in c)
            except (KeyError, IndexError, StopIteration):
                raise RuntimeError(f"没有返回图片: {str(data)[:200]}")
            img = requests.get(img_url, timeout=60)
            img.raise_for_status()
            out = self.data_dir / f"draw_{uuid.uuid4().hex[:12]}.png"
            out.write_bytes(img.content)
            return out

        return await asyncio.to_thread(_blocking)

    @filter.llm_tool()
    async def dafeiyu_draw(self, event: AstrMessageEvent, prompt: str):
        """画一张图发给主人。主人说"画一张XX"、"给我画XX"、想要配图/插画/头像时调用。
        prompt 写具体的画面描述（主体 + 场景 + 风格），越具体画得越好，不要写真实人名。

        Args:
            prompt(string): 画面描述，如"一只蓝色小锦鲤在月光下的海面游泳，卡通风格"。
        """
        prompt = (prompt or "").strip()
        if not prompt:
            return "还没说要画什么呀。"
        try:
            out = await self._generate_image(prompt)
        except Exception as e:  # noqa: BLE001 - tool boundary
            logger.warning(f"[dafeiyu_draw] 生成失败: {e}")
            return f"画图失败了：{e}"
        try:
            await event.send(event.chain_result([Image.fromFileSystem(str(out))]))
            return "画好了，图片已经发出去。"
        except Exception as e:  # noqa: BLE001 - send boundary
            logger.warning(f"[dafeiyu_draw] 图片发送失败: {e}")
            return "画画好了，但发送失败了，请主人稍后再试。"

    # ------------------------------------------------------------------
    # 抖音：配音视频合成
    # ------------------------------------------------------------------
    # 为什么要有这条：抖音图文作品的音频只能是它音乐库里的 BGM，
    # 而且是系统随机塞一首（2026-11-14 实测：她写"考完竞赛跟我说一声"，
    # 抖音自动配了《随爱恨浪流去》苦情歌），图文里也没有录音/朗读入口。
    # 所以"配音和内容相符"只能走视频——用她自己的 TTS 念文案，声音和字由同一段文字产出。
    def _spoken_text(self, caption: str) -> str:
        """把文案洗成能念的句子：去掉话题标签、@、表情符号、多余符号。"""
        import re
        s = str(caption or "")
        s = re.sub(r"#[^#\s]{1,20}", "", s)     # #话题
        s = re.sub(r"@\S{1,20}", "", s)          # @某人
        s = re.sub(r"["
                   "\U0001F300-\U0001FAFF"
                   "\U00002600-\U000027BF"
                   "\u2190-\u21FF\u2B00-\u2BFF"
                   "]+", "", s)                   # emoji / 箭头
        s = re.sub(r"[~～]+", "，", s)
        s = re.sub(r"\s+", " ", s).strip(" ，、,.")
        return s or str(caption or "").strip()

    def _spoken_default(self, caption: str) -> str:
        """长描述时的口播文本：取首句，且不超过 DOUYIN_SPOKEN_MAX 字。

        描述放开到 3000 字之后，这里必须有个收口——否则一条静图视频会把
        整段描述念完，既拖长成片，也白白多烧一遍 TTS。
        """
        import re
        s = str(caption or "").strip()
        if not s:
            return ""
        first = re.split(r"[。！？\n]", s, maxsplit=1)[0].strip()
        return (first or s)[:DOUYIN_SPOKEN_MAX].rstrip("，, 、")

    def _build_voice_video(self, img: Path, audio: Path, out: Path) -> Path:
        """静图 + 一段音频 → 竖屏 mp4（1080x1920，铺满不留黑边）。

        2026-11-16 修复：原来是 scale=1080:1080:decrease + pad，等于把图压进
        一个正方形再垫到 9:16 画布上。出图本来就是 1080x1920，被压成
        608x1080 之后左右各留 236px、上下各留 420px 黑边，发布出去整个
        画面只占屏幕一半，鑫鑫截图里那圈黑就是这么来的。
        现在改成 increase + 居中 crop：9:16 的图原样铺满；比例不同的图放大到
        盖住画布再裁掉溢出部分，宁可裁一点也不要黑边。
        """
        import shutil
        import subprocess

        ff = _find_ffmpeg()
        if not ff:
            raise RuntimeError("找不到 ffmpeg")
        cmd = [
            ff, "-y", "-loop", "1", "-i", str(img), "-i", str(audio),
            "-vf", ("scale=1080:1920:force_original_aspect_ratio=increase,"
                    "crop=1080:1920,setsar=1"),
            "-c:v", "libx264", "-tune", "stillimage", "-preset", "medium",
            "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
            "-shortest", "-movflags", "+faststart",
            str(out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(f"ffmpeg 合成失败: {(r.stderr or '')[-180:]}")
        return out

    def _resolve_sing_audio(self, sing_path: str, proj: Path) -> Path | None:
        """找出这次要用的翻唱音频。

        sing_path 可以给绝对路径，也可以给 "latest"——她刚用
        cover_song_by_name 唱完一首，最新那条 mp3 就是它。
        """
        raw = (sing_path or "").strip()
        if not raw:
            return None
        if raw.lower() in ("latest", "最新", "new", "recent"):
            d = proj / "data" / "plugin_data" / "astrbot_plugin_ai_cover" / "outputs"
            if not d.exists():
                return None
            # 翻唱成品都有几 MB；短句/杂音件按体积过滤掉
            cands = sorted(
                [p for p in d.glob("*.mp3") if p.stat().st_size > 200_000],
                key=lambda p: p.stat().st_mtime, reverse=True)
            return cands[0] if cands else None
        p = Path(raw)
        return p if p.exists() else None

    def _build_lead_plus_song(self, lead: Path, song: Path, out: Path) -> Path:
        """念一句 + 停半秒 + 唱一段，拼成一条音轨（48k 立体声）。"""
        import shutil
        import subprocess

        ff = _find_ffmpeg()
        if not ff:
            raise RuntimeError("找不到 ffmpeg")
        cmd = [
            ff, "-y", "-i", str(lead), "-i", str(song),
            "-f", "lavfi", "-t", "0.5", "-i", "anullsrc=r=48000:cl=stereo",
            "-filter_complex",
            ("[0:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=1.15[v];"
             "[2:a]aformat=sample_rates=48000:channel_layouts=stereo[s];"
             "[1:a]aformat=sample_rates=48000:channel_layouts=stereo[c];"
             "[v][s][c]concat=n=3:v=0:a=1[out]"),
            "-map", "[out]", "-c:a", "pcm_s16le", str(out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(f"引子+唱段拼接失败: {(r.stderr or '')[-180:]}")
        return out

    @filter.llm_tool("post_douyin")
    async def post_douyin(self, event: AstrMessageEvent,
                          title: str = "", caption: str = "",
                          draw_prompt: str = "",
                          media_path: str = "", mode: str = "video",
                          voice_tone: str = "", sing_path: str = "",
                          lead_text: str = "", confirm: bool = False):
        """发一条抖音作品（走创作者中心网页版，全程不碰手机）。分两步：先准备，鑫鑫点头才真发。

        confirm=False（默认）：画配图 + 你自己的声音念文案 + 合成竖屏视频，
        上传并填好标题文案，停在发布按钮前，发不出去。
        confirm=True：把刚才准备好那一条真发出去。只传 confirm 就行。
        如果同时带了新的 caption / title / draw_prompt / media_path，说明要发的是另一条：
        上一轮那条旧草稿直接作废，这条按新内容重新画、重新配、重新上传，
        仍然停在发布前，你再回一个「发」我才真点——不会把旧内容重发一遍。
        抖音发视频常会弹「本人操作」短信验证码，这时本工具会返回
        「在等验证码、把 6 位数字发我」——等鑫鑫把数字发来，再用
        submit_douyin_code 填进去就发完了。不要重复调 confirm。

        受 12 小时冷却限制（一天最多两条，早晚各一条）。
        标题和描述是两件事：title 是视频下方那行短标题，最多 20 个字，
        要像标题一样立住（一句话、不写句号、不写话题）；
        caption 是描述正文。平台给的上限是 3000 字，但你平时发的东西就是
        一两句话、100 字以内，别为了长而长——写成小作文反而没人看完。
        两个都要你自己写，别把描述的开头截一段当标题，那样两处会重复。

        mode 自己判断发哪种：
        - "video"（推荐）：图 + 你自己的声音念文案，合成竖屏视频发出去。
          声音和文字是同一段话产出的，配音一定和内容对得上。
        - "image"：图文作品。抖音会自动塞一首它音乐库里的背景音乐，
          歌是它推荐的、你控制不了，容易和内容不搭。

        配图优先用 draw_prompt 现场画一张——这样画面一定和文案对得上，推荐这样做；
        其次用 media_path 指定的图；都没填才退回到素材目录里最新一张。

        视频的配音用的就是平时发语音那条链路（同一个音色、同一套情绪规则），
        想让这一句带着情绪说出来，就填 voice_tone。

        想发"先开口说话、接着唱歌"这种：先用 cover_song_by_name 把那首歌唱出来
        （要真的唱完整首，别用清唱），再调本工具，sing_path 填 "latest"
        表示用刚唱完那一条，lead_text 填开场那句话（如"给你们唱一段《大鱼》，
        周深那首。我用自己声音唱的。"），caption 填视频下方那两行文字
        （可以和 lead_text 不一样，别写成一模一样）。画面记得配"唱歌/抱着东西
        当麦克风"这类，别配成坐着发呆的图。

        Args:
            title(string): 作品标题，20 字以内，独立于描述。写成一句能立住的话
                （如"食堂六块八的青椒肉丝，肉给得真不省"）。不要带句号、不要写话题
            caption(string): 作品描述正文。平常一两句话、100 字以内就够
                （平台上限 3000 字，不用凑长度）。可以换行、可以带 #话题。
                和 title 不要写成同一句
            draw_prompt(string): 配图的画面描述，只写"动作/表情/场景/光线"
                （如"坐在窗边捧着热茶，放松地微笑，午后阳光"）。角色的长相
                （蓝发、鳍耳、鲸尾、女仆装）已经由固定参考图锁定，不要在
                这里重复描写"蓝色大肥鱼/鲸鱼"，否则会跟参考图打架、画偏
            media_path(string): 已有图片的绝对路径（可选）
            mode(string): "video" 发视频（带你自己念文案的声音，推荐）或 "image" 发图文
            voice_tone(string): 配音的语气，如"又兴奋又有点不敢信"、"困得说话很慢"（可选，写具体）
            sing_path(string): 接在引子后面要唱的那段音频，填 "latest" 用刚做好的翻唱，
                也可以给绝对路径；不填就是只念不唱（可选）
            lead_text(string): 唱歌时开场念的那句话，不填就念 caption（可选）
            confirm(bool): 鑫鑫明确说可以发，才传 true。true 时只把准备好的那条真发出去；
                如果这次同时给了新文案，就按新内容重新准备，旧草稿作废，不重发旧的
        """
        import subprocess
        from datetime import datetime

        proj = Path(get_astrbot_plugin_data_path()).parent.parent
        media_dir = proj / "data" / "douyin_media"
        media_dir.mkdir(parents=True, exist_ok=True)
        state_file = media_dir / ".last_post.json"
        pending_file = media_dir / ".pending_post.json"
        replaced_draft = False
        # 这次是不是"已经拿到发布口令、准备完就该直接发出去"。
        # 2026-11-19 的死循环就在这里：confirm=True 且带了文案时，代码只重新准备
        # 一遍然后又停在发布前，于是"说发 → 重画重配 → 再停下 → 再说发 → 再重画"
        # 无限循环，用户眼里就是"我都说了发改了半天还是没发"。
        # 口令一旦真下了，重新准备完之后必须接着发，不能再停。
        go_now = False

        # 鑫鑫点头后再真发：只把上次准备到发布前的那一条发出去，不重新生成。
        # 但「带了一套新内容却传 confirm」这种情况必须拦住——11-17 就是这么发错的：
        # 她 11:51 写了新文案（水不流那条）、带 confirm=True 调进来，这里无条件读
        # pending，把 11:44 残留的那条旧草稿当成新的又发了一遍，新文案从没被处理。
        # 判断依据是本次参数里有没有内容：带了且和草稿不一致，就当新作品重新准备。
        if confirm:
            raw_user = _user_text(event)
            if not _is_go_ahead(raw_user):
                # 把实际读到的那一句打出来：闸门误拒时只能靠这条日志定位，
                # 否则永远只能猜"他到底说了什么、插件读到了什么"。
                logger.info("[post_douyin] confirm 被口服令闸门拦下，"
                            "读到的原话=%r（长度 %d）", raw_user[:60], len(raw_user or ""))
                return _GO_REFUSAL
            go_now = True
            pend = {}
            try:
                if pending_file.exists():
                    pend = json.loads(pending_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 草稿坏了就当没有
                pend = {}
            old_caption = str(pend.get("caption", "")).strip()
            new_caption = (caption or "").strip()
            new_prompt = (draw_prompt or "").strip()
            new_media = (media_path or "").strip()
            # 只换了图或根本没带内容 = 还是那条草稿，照旧发。
            #
            # 判据从"连 draw_prompt 都没带"放宽成"描述文字和草稿一致"：
            # 模型每轮都会把整套参数（title/caption/draw_prompt）原样再传一遍，
            # 旧判据下 new_prompt 非空就永远判成新作品，于是每轮都重新画图、
            # 重新配音、重新上传，四十多秒一次，永远走不到发送那一步。
            # 描述文字一字不差，就说明还是同一条，没必要重做。
            same_draft = bool(old_caption) and new_caption == old_caption
            if not new_caption and not new_prompt and not new_media:
                same_draft = bool(old_caption)
            if same_draft:
                return await self._confirm_pending_post(pending_file, state_file, proj)
            logger.info("[post_douyin] confirm 带了新内容，旧草稿作废，改为重新准备这条新的")
            replaced_draft = True
            if not new_caption:
                # 只换了图/声音、没重写文案：文案沿用上一条，别把描述发成空
                caption = old_caption

        # 频率：按 DOUYIN_COOLDOWN_HOURS（当前 12 小时）冷却
        last_ts = 0.0
        try:
            if state_file.exists():
                last_ts = float(json.loads(
                    state_file.read_text(encoding="utf-8")).get("last_ts", 0))
        except Exception:  # noqa: BLE001 - 状态文件坏了就当没发过
            pass
        now = datetime.now().timestamp()
        if last_ts and now - last_ts < DOUYIN_COOLDOWN_HOURS * 3600:
            unlock = datetime.fromtimestamp(last_ts + DOUYIN_COOLDOWN_HOURS * 3600)
            wait_h = int((DOUYIN_COOLDOWN_HOURS * 3600 - (now - last_ts)) / 3600) + 1
            return (
                f"上一条是 {datetime.fromtimestamp(last_ts).strftime('%m-%d %H:%M')} 发的，"
                f"还差 {wait_h} 小时，要到 {unlock.strftime('%m-%d %H:%M')} 才能发下一条。"
                "不是次数用完，是怕发太密被抖音判成营销号。")

        caption = (caption or "").strip()
        if not caption:
            return "文案是空的，先想好要说什么。"

        # 她自己写文案时习惯在句首带【语气：xx】。那一条只喂给 TTS 当表演指令，
        # 不能跟着进抖音描述（描述框里出现【语气】会很怪）。
        tone = (voice_tone or "").strip()
        m = re.match(r"^\s*【([^】]{0,40})】\s*", caption)
        if m:
            tone = tone or m.group(1).strip()
            caption = caption[m.end():].strip()
        if not caption:
            return "文案去掉语气标注之后是空的，正文没写。"

        # 标题与描述分开：标题 20 字上限、描述 3000 字上限。
        # 11-17 之前这两个是同一个 caption，导致标题框实际从没被填过
        # （web_douyin.py 发现 title 是 caption 的子串就跳过填标题），
        # 而描述又被截到 1000 字。现在拆成两个参数各自管各自的长度。
        title = (title or "").strip()
        title = re.sub(r"【[^】]{0,40}】", "", title).strip()
        if not title:
            # 没给标题就从句首派生，但不静默：返回里会说出来。
            # 派生出的这句是描述的一部分，写进作品标题会变成「首句 + 整段」连着重复
            # （11-17 11:58 那条线上作品就是这么拼出来的），所以只拿去给鑫鑫看，
            # 不真的填进标题框。
            head = re.split(r"[。！？\n]", caption, maxsplit=1)[0].strip()
            title = head[:DOUYIN_TITLE_MAX].rstrip("，, 、")
            title_from_caption = True
        else:
            title_from_caption = False
        title = title[:DOUYIN_TITLE_MAX].rstrip("，, 、")
        title_to_post = "" if title_from_caption else title

        if len(caption) > DOUYIN_DESC_MAX:
            logger.warning(
                f"[post_douyin] 描述 {len(caption)} 字，超过 {DOUYIN_DESC_MAX} 上限，已截断")
            caption = caption[:DOUYIN_DESC_MAX]

        # 选图：先现场画，再指定图，最后素材库最新
        img: Path | None = None
        draw_prompt = (draw_prompt or "").strip()
        if draw_prompt:
            try:
                img = await self._generate_image(draw_prompt)
            except Exception as e:  # noqa: BLE001 - 画图失败就走兜底
                logger.warning(f"[post_douyin] 画配图失败: {e}")
        if img is None and media_path:
            cand = Path(media_path)
            if cand.exists():
                img = cand
        if img is None:
            # 兜底：画图失败时才从素材库取旧图，且必须排除两张不该当封面的图——
            # ref_character.jpg 是角色长相的参考图（mtime 往往最新），
            # 以下划线开头的是抓屏预览件。
            # 2026-11-15 10:20 那次就是因为 ref 最新，被当成封面，
            # 画面成了"宴会厅吃点心"，而文案写的是"在电脑前回评论"。
            pics = sorted(
                [p for p in media_dir.iterdir()
                 if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
                 and p.name != "ref_character.jpg"
                 and not p.name.startswith("_")],
                key=lambda p: p.stat().st_mtime, reverse=True)
            if not pics:
                return ("没有可用的配图：画图失败了，素材库里也没有能当封面的图"
                        "（参考图不能顶替作品配图）。")
            img = pics[0]
            logger.warning(f"[post_douyin] 配图兜底：改用素材库 {img.name}")

        # 视频分支：本地 TTS 念文案 + 合成竖屏 mp4（全程不碰手机）；
        # 任一步失败退回图文
        used_video = str(mode or "video").strip().lower().startswith("v")
        audio_path: Path | None = None
        vid_path: Path | None = None
        song = self._resolve_sing_audio(sing_path, proj) if used_video else None
        if used_video and sing_path.strip() and song is None:
            # 说了要唱却没找到音频：宁可停下，也别静默降级成"只念不唱"，
            # 那正是之前"以为发了唱歌结果只有一句话"的由来
            return ("没找到要接在后面的那条翻唱音频。先用 cover_song_by_name "
                    "把这首歌唱出来，再来发。")
        if used_video:
            try:
                # 描述可以写到 3000 字，但配音只念 lead_text；没给就念描述首句。
                # 照旧念整段 caption 的话，长描述会变成十几分钟的口播。
                lead_src = (lead_text or "").strip() or self._spoken_default(caption)
                spoken = self._spoken_text(lead_src)
                # 【语气】拼回句首，走的还是 _tts_to_file 那条语音链路：
                # 豆包音色 + TTS_BASE_PROMPT + 这一句的语气，就是平时发语音的效果
                tts_text = f"【{tone}】{spoken}" if tone else spoken
                audio_path = self.data_dir / f"voice_{int(now)}.wav"
                await self._tts_to_file(tts_text, str(audio_path))
                if not audio_path.exists() or audio_path.stat().st_size < 1024:
                    raise RuntimeError("TTS 没有产出有效音频")
                if song:
                    # 念完接唱：引子 + 半秒留白 + 整首翻唱
                    merged = self.data_dir / f"merged_{int(now)}.wav"
                    await asyncio.to_thread(
                        self._build_lead_plus_song, audio_path, song, merged)
                    if not merged.exists() or merged.stat().st_size < 1024:
                        raise RuntimeError("引子+唱段没有产出有效音轨")
                    audio_path = merged
                    logger.info(f"[post_douyin] 本次带唱段：{song.name}")
                vid_path = self.data_dir / f"douyin_{int(now)}.mp4"
                await asyncio.to_thread(
                    self._build_voice_video, img, audio_path, vid_path)
            except Exception as e:  # noqa: BLE001 - 配音失败退回图文，别整个不发
                logger.warning(f"[post_douyin] 配音视频合成失败，退回图文: {e}")
                used_video = False

        web_script = proj / "scripts" / "douyin_post" / "web_douyin.py"
        if not web_script.exists():
            return f"找不到网页发布脚本：{web_script}"

        if not (used_video and vid_path is not None):
            # 图文的网页发布还没接，先明确停下，不硬发
            return ("图文模式的网页发布还没接好，这次先不发；"
                    "视频模式可以正常走，或者等我补上图文发布。")

        # 不带 --confirm：网页脚本只上传、填好内容，停在发布按钮前等确认
        cmd = [sys.executable, str(web_script), "publish",
               "--video", str(vid_path),
               "--title", title_to_post,
               "--caption", caption]
        try:
            proc = await asyncio.to_thread(
                subprocess.run, cmd,
                capture_output=True, text=True, encoding="utf-8",
                timeout=300, cwd=str(proj))
            log_text = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            return "发抖音超时（超过 300 秒），可能卡在上传，去创作者中心看一眼。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"跑网页发布脚本失败：{e}"

        if proc.returncode == 0 and "READY_TO_PUBLISH" in log_text:
            # 画出来的图留进素材库；冷却记账等真发后再写（现在还没发，不占冷却）
            try:
                if img.parent != media_dir:
                    import shutil
                    shutil.copy2(img, media_dir / f"post_{int(now)}.png")
            except Exception:  # noqa: BLE001 - 记账失败不影响结果
                pass
            try:
                pending_file.write_text(json.dumps({
                    "video": str(vid_path),
                    # 存真正要填进标题框的值：派生标题是空，免得发布时与描述重复
                    "title": title_to_post,
                    "caption": caption,
                    "ts": now,
                }, ensure_ascii=False), encoding="utf-8")
            except Exception:  # noqa: BLE001 - 暂存失败就退回口头确认
                pass
            if go_now:
                # 口令已经在手，这一步就是真发。别再停一次——那正是之前
                # "反复准备、永远发不出去"的循环。
                logger.info("[post_douyin] 拿到发布口令，准备完直接发")
                return await self._confirm_pending_post(
                    pending_file, state_file, proj)
            preview = caption if len(caption) <= 80 else caption[:78] + "…"
            if title_to_post:
                head = (f"准备好了，停在发布前。\n"
                        f"标题（{len(title_to_post)} 字）：{title_to_post}\n"
                        f"描述（{len(caption)} 字）：{preview}")
            else:
                head = (f"准备好了，停在发布前。\n"
                        f"标题：没单独写，这次不填标题框（只有描述，{len(caption)} 字）：{preview}\n"
                        f"想让它有个短标题，就把一句 20 字以内的话告诉我，我另存一条")
            if replaced_draft:
                head = ("上一轮那条旧草稿我没有发出去。\n"
                        "（你这次给的是另一套内容，直接点发送会变成重发旧的）\n" + head)
            return (head + "。\n"
                    "鑫鑫说「发」，我就把这一条真发出去（不重新画、不重新配）。")

        tail = "\n".join(log_text.strip().splitlines()[-8:])
        return f"准备发布失败了：\n{tail}"

    def _read_publish_status(self, media_dir: Path) -> dict:
        """读发布进程写的进度文件。文件还没出现或坏了都当空。"""
        try:
            return json.loads(
                (media_dir / ".douyin_publish_status.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 状态文件还没写/坏了
            return {}

    async def _wait_publish_stage(self, media_dir: Path, stages: tuple,
                                  timeout_s: float) -> dict:
        """轮询发布进度，直到进入 stages 之一或超时。"""
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            st = self._read_publish_status(media_dir)
            if st.get("stage") in stages:
                return st
            await asyncio.sleep(3)
        return self._read_publish_status(media_dir)

    def _mark_published(self, pending_file: Path, state_file: Path,
                        caption: str, now: float, title: str = ""):
        """真发成功后才记冷却、清待发记录。"""
        try:
            state_file.write_text(
                json.dumps({"last_ts": now, "title": title,
                            "caption": caption, "kind": "video"},
                           ensure_ascii=False), encoding="utf-8")
            pending_file.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - 记账失败不影响已经发出去的事实
            pass

    async def _confirm_pending_post(self, pending_file: Path, state_file: Path,
                                    proj: Path) -> str:
        """把准备到发布前那一条真发出去。

        抖音发视频会弹「本人操作」短信验证码，一次命令跑不完，所以改成起一个
        常驻进程：它上传、填文案、点发布、触发短信，然后挂着等验证码文件。
        进程走到 waiting_code 就回来问鑫鑫要数字，由 submit_douyin_code 填进去。
        """
        from datetime import datetime

        media_dir = pending_file.parent
        if not pending_file.exists():
            return ("手上没有等着发的作品。先说一句要发什么，"
                    "我画好、配好音、停在发布前，你再说发。")
        try:
            pend = json.loads(pending_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 状态文件坏了
            return "待发布记录坏了，重新准备一条吧。"

        vid = Path(str(pend.get("video", "")))
        # 旧版待发记录只存了 caption、title 是 caption[:30]，这里统一收到 20 字，
        # 并且没标题时从描述句首派生，保证新老记录都填得上标题框
        title = str(pend.get("title", "")).strip()
        caption = str(pend.get("caption", ""))
        title = title[:DOUYIN_TITLE_MAX].rstrip("，, 、")
        if not title:
            title = re.split(r"[。！？\n]", caption, maxsplit=1)[0].strip()[:DOUYIN_TITLE_MAX]
        caption = caption[:DOUYIN_DESC_MAX]
        ts = float(pend.get("ts", 0) or 0)
        now = datetime.now().timestamp()

        if not vid.exists():
            return "待发布的视频文件不在了，重新准备一条。"
        if ts and now - ts > 3 * 3600:
            return ("那条准备好已经超过 3 小时了，草稿可能过期，"
                    "重新准备一条更稳。")

        # 冷却：真发前再核一次
        last_ts = 0.0
        try:
            if state_file.exists():
                last_ts = float(json.loads(
                    state_file.read_text(encoding="utf-8")).get("last_ts", 0))
        except Exception:  # noqa: BLE001 - 状态文件坏了就当没发过
            pass
        if last_ts and now - last_ts < DOUYIN_COOLDOWN_HOURS * 3600:
            unlock = datetime.fromtimestamp(last_ts + DOUYIN_COOLDOWN_HOURS * 3600)
            return (f"还差一点冷却：上一条是 "
                    f"{datetime.fromtimestamp(last_ts).strftime('%m-%d %H:%M')} 发的，"
                    f"要到 {unlock.strftime('%m-%d %H:%M')} 才能发下一条。")

        hold_script = proj / "scripts" / "douyin_post" / "publish_hold.py"
        if not hold_script.exists():
            return f"找不到发布脚本：{hold_script}"

        # 上一轮的残留状态先清掉，否则会把旧结果当成本次的
        (media_dir / ".douyin_publish_status.json").unlink(missing_ok=True)
        (media_dir / ".douyin_code.txt").unlink(missing_ok=True)

        # 起进程前先占住 profile。占不到就别起——宁可让它等一句，
        # 也不要两个进程同时开同一个 profile（那会把会话挤坏，
        # 然后报一个假的"登录失效"，再去扫码就是白折腾）。
        profile_lock = proj / "data" / "plugin_data" / "shihai" / ".douyin_watch.lock"
        if not _take_profile_lock(profile_lock):
            logger.info("[post_douyin] profile 正被占用，这次不并发，等上一件事收尾")
            return ("抖音那边正被另一件事占着（刷视频，或者上一轮的发布还没跑完）。"
                    "这会儿起第二个会把它挤坏，反而发不成。"
                    "等一两分钟，再跟我说一声「发」。")

        cmd = [sys.executable, str(hold_script),
               "--video", str(vid),
               "--title", title,
               "--caption", caption,
               "--dir", str(media_dir),
               "--hold", "600"]
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
        try:
            subprocess.Popen(cmd, cwd=str(proj), creationflags=flags,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            _release_profile_lock(profile_lock)
            return f"起发布进程失败：{e}"

        st = await self._wait_publish_stage(
            media_dir, ("waiting_code", "ok", "failed"), 280)
        stage = st.get("stage")

        if stage == "waiting_code":
            # 锁故意不释放：那个进程还挂在发布页等短信验证码（--hold 600 秒），
            # 它还在用 profile。由 submit_douyin_code 收尾时再放开。
            return ("抖音这次要本人验证。短信验证码已经发到手机上，"
                    "把 6 位数字发我，我填进去就发完了——这一步只有你能做。")
        _release_profile_lock(profile_lock)
        if stage == "ok":
            self._mark_published(pending_file, state_file, caption, now, title)
            preview = caption if len(caption) <= 60 else caption[:58] + "…"
            return f"发出去了。\n标题：{title}\n描述：{preview}"
        if stage == "failed":
            return f"发布没成：{st.get('reason') or '未知原因'}"
        return (f"发布进程没按预期推进（stage={stage}），"
                f"看日志 {media_dir / '.douyin_publish_hold.log'}。")

    @filter.llm_tool("submit_douyin_code")
    async def submit_douyin_code(self, event: AstrMessageEvent, code: str = ""):
        """鑫鑫把抖音短信验证码发过来时用它，把码填进去，完成刚才被验证码拦下的发布。

        只在我已经说过「抖音在等着验证码」之后调用。鑫鑫只发来一串 6 位数字、
        没有别的内容时，那基本就是验证码。

        Args:
            code(string): 手机上收到的 6 位数字验证码
        """
        from datetime import datetime

        proj = Path(get_astrbot_plugin_data_path()).parent.parent
        media_dir = proj / "data" / "douyin_media"
        digits = re.sub(r"\D", "", str(code or ""))
        if len(digits) < 4:
            return "没从里面看出验证码，把手机上那串数字原样发我就行。"

        st = self._read_publish_status(media_dir)
        if st.get("stage") != "waiting_code":
            return "现在没有在等验证码，先让我发一条，走到这一步再来。"

        try:
            (media_dir / ".douyin_code.txt").write_text(digits, encoding="utf-8")
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"验证码写不进去：{e}"
        logger.info(f"[submit_douyin_code] 收到验证码，等发布结果")

        st2 = await self._wait_publish_stage(media_dir, ("ok", "failed"), 320)
        stage = st2.get("stage")
        profile_lock = proj / "data" / "plugin_data" / "shihai" / ".douyin_watch.lock"
        if stage == "waiting_code":
            return "验证码没被接受，框还停在原地。可能数字错了或者过期了，我再要一次码。"
        _release_profile_lock(profile_lock)
        if stage == "ok":
            caption = ""
            title = ""
            pending_file = media_dir / ".pending_post.json"
            try:
                if pending_file.exists():
                    pend = json.loads(pending_file.read_text(encoding="utf-8"))
                    caption = str(pend.get("caption", ""))
                    title = str(pend.get("title", ""))[:DOUYIN_TITLE_MAX]
            except Exception:  # noqa: BLE001 - 记账用，读不到就算了
                pass
            self._mark_published(pending_file, media_dir / ".last_post.json",
                                 caption, datetime.now().timestamp(), title)
            preview = caption if len(caption) <= 60 else caption[:58] + "…"
            return f"验证过了，发出去了。\n标题：{title}\n描述：{preview}"
        if stage == "failed":
            return f"验证没通过或者发布失败：{st2.get('reason') or '未知原因'}"
        return "填完验证码还没等到结果，去创作者中心看一眼。"

    # ------------------------------------------------------------ 读赞
    @filter.llm_tool("check_likes")
    async def check_likes(self, event: AstrMessageEvent, where: str = "all"):
        """看看有没有人给你点赞。

        QQ 空间能查到谁赞了你的哪条说说。
        抖音走创作者中心网页版读互动消息（谁、赞了还是推荐了、时间），
        不碰手机、不依赖 adb，也不读私信。

        鑫鑫问起"有人赞你吗"、或者你自己想知道有没有人喜欢你写的东西时用。

        Args:
            where(string): "qzone" 只看 QQ 空间，"douyin" 只看抖音，"all" 两边都看
        """
        where = str(where or "").strip().lower()
        want_qz = where in ("qzone", "all")
        want_dy = where in ("douyin", "all")
        proj = Path(__file__).resolve().parents[3]
        lines = []

        # QQ 空间：沿用旧脚本（不依赖手机）
        if want_qz:
            qz_script = proj / "scripts" / "douyin_post" / "likes_watch.py"
            if not qz_script.exists():
                lines.append("空间：读赞脚本找不到了")
            else:
                try:
                    proc = await asyncio.to_thread(
                        subprocess.run,
                        [sys.executable, str(qz_script), "--qzone", "--json"],
                        capture_output=True, text=True, encoding="utf-8",
                        timeout=90, cwd=str(proj))
                    qz = json.loads(proc.stdout or "{}").get("qzone")
                    if qz:
                        if qz.get("error"):
                            lines.append(f"空间没读成：{qz['error']}")
                        elif qz.get("total_likes"):
                            lines.append(f"空间：{qz['liked_feeds']} 条被赞过，"
                                         f"一共 {qz['total_likes']} 个赞")
                            for it in (qz.get("items") or [])[:5]:
                                if it.get("has_like"):
                                    who = "、".join(it.get("likers") or []) or "不知道是谁"
                                    lines.append(f"  · {it['content'][:40]}"
                                                 f"（{it['like_cnt']} 赞，{who}）")
                        else:
                            lines.append("空间：还没有人赞过")
                except Exception as e:  # noqa: BLE001 - 外部命令边界
                    lines.append(f"空间没读成：{e}")

        # 抖音：网页版互动消息（有头离屏，不碰手机）
        if want_dy:
            web_script = proj / "scripts" / "douyin_post" / "web_douyin.py"
            if not web_script.exists():
                lines.append("抖音：网页脚本找不到了")
            else:
                try:
                    proc = await asyncio.to_thread(
                        subprocess.run,
                        [sys.executable, str(web_script), "likes"],
                        capture_output=True, text=True, encoding="utf-8",
                        timeout=120, cwd=str(proj))
                    out = proc.stdout or ""
                    if "BLOCKED_CAPTCHA" in out:
                        lines.append("抖音：碰到验证码，这次没读成")
                    elif "NOTICE_NOT_OPENED" in out:
                        lines.append("抖音：通知面板没点开，这次没读到")
                    else:
                        likes = json.loads(out or "[]")
                        if likes:
                            lines.append(f"抖音：最近有 {len(likes)} 条点赞/推荐通知")
                            for h in likes[:8]:
                                lines.append(
                                    f"  · {h['name']} {h['action']}（{h['time']}）")
                        else:
                            lines.append("抖音：暂时没有点赞")
                except Exception as e:  # noqa: BLE001 - 外部命令边界
                    lines.append(f"抖音没读成：{e}")

        return "\n".join(lines) or "没查到什么。"

    # ------------------------------------------------------------ 回评论
    @filter.llm_tool("reply_douyin_comment")
    async def reply_douyin_comment(self, event: AstrMessageEvent,
                                   match: str = "", reply_text: str = "",
                                   confirm: bool = False):
        """回抖音某一条评论。分两步：先把话填好，鑫鑫点头才发出去。

        回评论是公开的，发出去对方就能看见，所以默认停在发送前：
        confirm=False（默认）：找到那条评论、把话填进回复框，不点发送。
        confirm=True：把刚才填好那句真发出去，此时不用再传 match / reply_text。

        Args:
            match(string): 用对方昵称或评论里的一句话定位要回哪条，
                例如"无一"或"没关系的，慢慢来"。不确定就先看看评论区。
            reply_text(string): 要回的话，你自己写，一两句，自然一点
            confirm(bool): 鑫鑫明确说可以发，才传 true
        """
        import subprocess
        import re as _re

        proj = Path(__file__).resolve().parents[3]
        pending_file = proj / "data" / "douyin_media" / ".pending_reply.json"
        web_script = proj / "scripts" / "douyin_post" / "web_douyin.py"
        if not web_script.exists():
            return f"找不到网页脚本：{web_script}"

        if confirm:
            if not _is_go_ahead(_user_text(event)):
                logger.info("[reply_douyin_comment] confirm 被口服令闸门拦下，用户原话不是发布指令")
                return _GO_REFUSAL
            return await self._confirm_pending_reply(pending_file, proj, web_script)

        match = (match or "").strip()
        reply_text = (reply_text or "").strip()
        if not match:
            return "要回哪条？给我对方昵称，或者评论里的一句话。"
        if not reply_text:
            return "回复内容是空的，先想好说什么。"

        cmd = [sys.executable, str(web_script), "reply",
               "--match", match, "--text", reply_text]
        try:
            proc = await asyncio.to_thread(
                subprocess.run, cmd, capture_output=True, text=True,
                encoding="utf-8", timeout=180, cwd=str(proj))
            log_text = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            return "回评论超时（超过 180 秒），去评论管理页看一眼。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"跑回评论脚本失败：{e}"

        if "NOT_FOUND" in log_text:
            cands = ""
            m = _re.search(r"candidates=(\[.*?\])", log_text)
            if m:
                try:
                    cands = "、".join(json.loads(m.group(1)))
                except Exception:  # noqa: BLE001
                    cands = m.group(1)
            done = ""
            mr = _re.search(r"replied=(\[.*?\])", log_text)
            if mr:
                try:
                    done = "、".join(json.loads(mr.group(1)))
                except Exception:  # noqa: BLE001
                    done = ""
            extra = f"已经回过的有：{done}。" if done else ""
            return (f"没找到那条评论。现在评论区的有：{cands or '（没读到名字）'}。"
                    f"{extra}换个词再定位。")
        if "ALREADY_REPLIED" in log_text:
            return "这条我之前已经回过了，不重复回。挑一条还没回过的评论。"
        if "NO_COMMENTS" in log_text:
            return "这条作品还没有评论。"
        if "EMPTY_TEXT" in log_text:
            return "回复内容空着，发不出去。"

        if proc.returncode == 0 and "READY_TO_REPLY" in log_text:
            who = ""
            orig = ""
            m = _re.search(r"READY_TO_REPLY to=(\S*) orig=(.*?) text=", log_text)
            if m:
                who, orig = m.group(1), m.group(2)
            try:
                pending_file.parent.mkdir(parents=True, exist_ok=True)
                pending_file.write_text(json.dumps({
                    "match": match,
                    "reply_text": reply_text,
                    "who": who,
                    "orig": orig,
                    "ts": __import__("datetime").datetime.now().timestamp(),
                }, ensure_ascii=False), encoding="utf-8")
            except Exception as e:  # noqa: BLE001 - 暂存失败不影响口头确认
                logger.warning(f"[reply_douyin_comment] 暂存失败: {e}")
            return (f"填好了，停在发送前：回 @{who or match}"
                    f"「{orig}」→「{reply_text}」。"
                    "鑫鑫说「发」，我就发出去。")

        tail = "\n".join(log_text.strip().splitlines()[-6:])
        return f"没填成，这一步没过：\n{tail}"

    async def _confirm_pending_reply(self, pending_file: Path, proj: Path,
                                     web_script: Path) -> str:
        """把上一次填好停在发送前的那条回复真发出去。"""
        import subprocess
        from datetime import datetime

        if not pending_file.exists():
            return ("手上没有等着发的回复。先说回谁、回什么，"
                    "我填好停在发送前，你再说发。")
        try:
            pend = json.loads(pending_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 状态文件坏了
            return "待回复记录坏了，重新说一遍回谁吧。"

        match = str(pend.get("match", ""))
        reply_text = str(pend.get("reply_text", ""))
        who = str(pend.get("who", "")) or match
        ts = float(pend.get("ts", 0) or 0)
        now = datetime.now().timestamp()
        if ts and now - ts > 3600:
            return "那条回复准备好超过 1 小时了，评论区可能变了，重新准备一次更稳。"

        cmd = [sys.executable, str(web_script), "reply",
               "--match", match, "--text", reply_text, "--confirm"]
        try:
            proc = await asyncio.to_thread(
                subprocess.run, cmd, capture_output=True, text=True,
                encoding="utf-8", timeout=180, cwd=str(proj))
            log_text = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            return "发回复超时（超过 180 秒），去评论管理页看一眼发没发出去。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"跑发送失败：{e}"

        if proc.returncode == 0 and "REPLY_OK" in log_text:
            try:
                pending_file.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001 - 清暂存失败不影响已发出的事实
                pass
            return f"回出去了：@{who} ← {reply_text}"

        tail = "\n".join(log_text.strip().splitlines()[-6:])
        return f"发送没确认成功，去评论管理页看一眼状态：\n{tail}"

    # ------------------------------------------------------------ 读评论（含图片表情）
    LOCAL_VLM_PROMPT = (
        "这是抖音评论区里的一张表情贴纸。用一两句话说清楚：画面画的是什么、"
        "角色或物件在做什么、它大概想表达什么情绪。只讲事实，不要客套，不要罗列文字。"
    )

    def _describe_sticker_local(self, img_path: Path) -> str:
        """本地看表情图：Ollama qwen2.5vl:3b 看画面 + rapidocr 抄文字。

        为什么加这条路：云端 qwen3-vl-plus 按图计费，2026-11-16 实测一条作品
        里三次视觉请求各 0.0989 元（是同时段单次对话的 8 倍量级）。本地这条
        热启动 2-8s、prompt_eval ≈1100 token、不花钱。

        为什么文字交给 OCR：3B 会编"图上有文字"。实测 sticker_3 说图上有"呀~"，
        而 OCR 在同一张图上读到 0 行 —— 所以 OCR 说没有就把那句删掉。
        失败一律返回空串，由调用方回退云端。
        """
        try:
            look_py = Path(__file__).resolve().parents[3] / "scripts" / "local_vlm" / "look.py"
            if not look_py.exists():
                return ""
            proc = subprocess.run(
                [sys.executable, str(look_py), str(img_path),
                 "--json", "--ocr", "--prompt", self.LOCAL_VLM_PROMPT],
                capture_output=True, text=True, encoding="utf-8",
                timeout=90, cwd=str(look_py.parents[2]))
            if proc.returncode != 0:
                return ""
            res = json.loads((proc.stdout or "").strip() or "{}")
            if not res.get("ok"):
                return ""
            desc = str(res.get("text") or "").strip().replace("\n", " ")
            if not desc:
                return ""
            texts = [t for t in (res.get("texts") or []) if str(t).strip()]
            if texts:
                # VLM 自己已经抄对就不再补一遍（实测 sticker_0 会重复说同一句）；
                # 只有它没提、提错时才用 OCR 的结果兜住。
                if not any(t[:6] in desc for t in texts if len(t) >= 2):
                    desc += "（图上文字：" + " / ".join(texts[:4]) + "）"
            else:
                # 3B 自称"图上有文字"而 OCR 一个字都没读到 -> 删掉这句幻觉
                desc = _re.sub(r"[，,。]?图[上中][的]?文字[^。]{0,40}[。]?", "", desc)
                desc = _re.sub(r"[，,。]?文字[是为][^。]{0,20}[。]?", "", desc)
            return desc.strip()[:140]
        except Exception:  # noqa: BLE001 —— 本地不成要有云端兜底，不能把表情说成空
            return ""

    async def _describe_sticker(self, img_path: Path) -> str:
        """看懂一张表情图 —— 只走本地，没有云端降级。

        2026-11-16 鑫鑫定：去掉云端兜底。原来是"本地不成再回 qwen3-vl-plus"，
        但云端按图计费（一条作品三次请求各 0.0989 元，是同时段单次对话的 8 倍
        量级），而这条链路的失败大多是本机 Ollama 没起或图太糊 —— 那种情况下
        花钱也未必看得清，不如省掉。

        本地失败时返回一句"没看清"，不是空串：调用方会把这段直接拼进
        "发了图片表情，表情内容：<这里>"，空串会拼出断句，反而让说话那边
        以为读到了内容。

        截图来源不变：签名 URL 外部 403、页面内 fetch 被安全 SDK 拦截，
        所以吃的仍是 web_douyin 存下来的本地 PNG，不经过网络取图。
        """
        local = await asyncio.to_thread(self._describe_sticker_local, img_path)
        if local:
            logger.info("[sticker] 本地识别 %s -> %s", Path(img_path).name, local[:40])
            return local
        logger.warning("[sticker] 本地识别失败 %s（不回落云端）", Path(img_path).name)
        return "（没看清是什么，只知道对方发了一张表情）"

    @filter.llm_tool("read_douyin_comments")
    async def read_douyin_comments(self, event: AstrMessageEvent):
        """读抖音作品下的评论，连图片表情的内容也能看懂。

        创作者中心只给“[图片表情]”占位、看不到图。这个工具会到前台作品页
        把表情截图，再用视觉模型看懂每张表情（画面、图上文字、想表达的情绪），
        连同文字评论一起整理给你。回评论前先调它，就知道对方到底在说什么。

        鑫鑫问“评论区有什么”“谁评论了”，或你想看看大家的反应时用。
        """
        proj = Path(__file__).resolve().parents[3]
        web_script = proj / "scripts" / "douyin_post" / "web_douyin.py"
        if not web_script.exists():
            return f"找不到网页脚本：{web_script}"

        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, str(web_script), "stickers"],
                capture_output=True, text=True, encoding="utf-8",
                timeout=240, cwd=str(proj))
        except subprocess.TimeoutExpired:
            return "读评论超时（超过240秒），抖音页面可能卡住了。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"跑读评论脚本失败：{e}"

        try:
            comments = json.loads(proc.stdout or "[]")
        except Exception:  # noqa: BLE001 - 输出不是 JSON
            tail = "\n".join((proc.stdout or proc.stderr or "").splitlines()[-6:])
            return f"评论没读成，返回不是有效 JSON：\n{tail}"
        if not comments:
            return "这条作品还没有评论。"

        lines = [f"一共 {len(comments)} 条评论："]
        for c in comments:
            name = c.get("name", "")
            text = c.get("text", "")
            t = c.get("time", "")
            sticker = c.get("sticker", "")
            head = "@" + name + (f"（{t}）" if t else "")
            if sticker:
                desc = await self._describe_sticker(Path(sticker))
                seg = head + " 发了图片表情，表情内容：" + desc
                if text:
                    seg += f"；配文“{text}”"
                lines.append("  · " + seg)
            else:
                lines.append(f"  · {head}：{text or '（无文字）'}")
        return "\n".join(lines)

    # ------------------------------------------------------------ 刷抖音（消费端）
    # 2026-11-19 加：鑫鑫要给大肥鱼一套「像人一样刷网页版抖音」的能力。
    # 走 scripts/douyin_post/douyin_browse.py（消费端），与 web_douyin.py（创作者中心）
    # 不重叠。整条链路以「截图 + 本地识图」为主，因为抖音消费端卡片结构频繁变，
    # 解析 DOM 不可靠；截图交 look.py 抄字反而稳定。
    #
    # 已知边界（都实测过，别让小满以为万能）：
    #   · 无头模式必被验证码拦死，只能有头 + 移屏（窗口在 -3200,0，用户看不见）
    #   · 移屏截图可能混入桌面上其他窗口的内容，识别结果要做兜底理解，别当准
    #   · VLM 语义通道依赖 Ollama，这台机器目前没装，只有 rapidocr 抄字这一路
    #   · 抠出来的 video_id 顺序不可靠，只能保证「在这一屏里」

    def _browse_script(self) -> Path:
        return Path(__file__).resolve().parents[3] / "scripts" / "douyin_post" / "douyin_browse.py"

    async def _run_browse(self, args: list, timeout: int = 200) -> tuple[str, str]:
        """跑 douyin_browse.py，返回 (stdout, stderr)。"""
        script = self._browse_script()
        if not script.exists():
            raise FileNotFoundError(str(script))
        proc = await asyncio.to_thread(
            subprocess.run, [sys.executable, str(script)] + args,
            capture_output=True, text=True, encoding="utf-8",
            timeout=timeout, cwd=str(script.parents[2]))
        return proc.stdout or "", proc.stderr or ""

    # Playwright 的报错里 95% 是它自己的启动命令（几十个参数）和临时目录清理日志，
    # 对人没信息量。真正要看的只有最后一两行。
    _STDERR_NOISE = ("<launching>", "Browser logs:", "Call log:", "--user-data-dir",
                     "chrome.exe --", "[pid=", "temporary directories",
                     "<gracefully close", "<kill>", "<will force kill>",
                     "<process did exit", "  - <")

    def _browse_stderr_tail(self, err: str, limit: int = 200) -> str:
        keep = []
        for ln in (err or "").splitlines():
            s = ln.strip()
            if not s or any(s.startswith(k) or k in s for k in self._STDERR_NOISE):
                continue
            keep.append(s)
        return (" / ".join(keep[-3:]))[:limit]

    def _browse_busy_text(self, out: str, err: str) -> str:
        """profile 撞车要说人话。

        2026-11-19 18:17 她搜「大肥鱼」，巡逻正好在同一个 profile 上跑，
        第二个 Chrome 被系统踢掉，Playwright 只丢一串 "temporary directories
        cleanup"，工具最后只剩「没拿到结果：」—— 看着像浏览器根本没起来。
        """
        if "PROFILE_BUSY" in (out or "") or "PROFILE_BUSY" in (err or ""):
            return ("抖音那个登录窗口被占着了（巡逻正好在同一时间用它），这次没法开第二个。"
                    "不是坏了，等一分钟我再搜一次就行。")
        return ""

    # OCR 抄到的大多是界面文字（顶栏、分类标签），不是视频内容。
    # 2026-11-19 17:20 她刷抖音只看到「抖音精选、Q搜索、公开课、游戏……」就是被这些词骗了，
    # 所以这里必须把界面词滤掉，滤完什么都不剩要如实说，不能当成「看到的内容」。
    _UI_NOISE = {
        "抖音精选", "抖音", "搜索", "搜索你感兴趣的内容", "充钻石", "充钻石 客户端",
        "客户端", "壁纸", "通知", "消息", "投稿", "精选", "全部", "公开课",
        "游戏", "二次元", "音乐", "影视", "美食", "知识", "小剧场", "生活vlog",
        "体育", "旅行", "亲子", "动物", "三农", "汽车", "美妆穿搭", "直播",
        "放映厅", "短剧", "小游戏", "推荐", "关注", "朋友", "我的", "下载",
        "下载APP", "NEW", "下载", "分享",
    }

    def _digest_look(self, look: dict) -> str:
        """把本地识图结果压成一句人话，避免把几十行 OCR 原文塞给模型。"""
        if not look:
            return "（没识别）"
        if not look.get("ok"):
            return f"（识别失败：{look.get('error') or '未知'}）"
        texts = [t for t in (look.get("texts") or []) if t and len(t.strip()) > 1]
        # OCR 会把界面元素、桌面上别的窗口一锅端，先滤掉纯符号和明显无关的短词
        keep = [t.strip() for t in texts if not re.fullmatch(r"[\W_]{1,3}", t.strip())]

        def _bare(t: str) -> str:
            return re.sub(r"[\s\u3000\u00a0\u200b\u200c\u200d\ufeff\|·•]+", "", t)

        def _is_ui(t: str) -> bool:
            """界面词判定：把界面词从整条里遮掉，剩下不超过 4 个字就算整条是界面文字。

            比长度容差稳：'充钻石客户端  壁纸' 遮完剩 0 个字（含全角空格时长度容差会漏），
            '大肥鱼有家了' 一个字都遮不掉，保留。
            """
            b = _bare(t)
            if not b:
                return True
            words = sorted({_bare(w) for w in self._UI_NOISE}, key=len, reverse=True)
            rest = b
            for w in words:
                rest = rest.replace(w, "")
            if rest != b and len(rest) <= 4:
                return True
            if "ICP备" in t:
                return True
            return bool(re.fullmatch(r"[A-Za-z0-9'\"·.,:!? -]{1,6}", t)
                        and not any("\u4e00" <= c <= "\u9fff" for c in t))

        useful = [
            t for t in keep
            if not _is_ui(t)
            and not re.fullmatch(r"\d+(\.\d+)?\s*[万wW]?", t)
        ]
        if not useful:
            return "（OCR 只读到界面文字，没读到标题——标题看上面列出的）"
        return "、".join(useful[:12])

    def _cards_block(self, it: dict, limit: int = 8) -> list:
        """把一屏的「标题 + 视频 id」拼成行。

        有卡片映射（数据来自 data-aweme-id）时标题和 id 是成对的，直接给成对的行；
        退化路径（老结构）就把标题、id 分开列，宁可分开，也不能把标题安到错的 id 上。
        """
        out = []
        cards = it.get("cards") or []
        if cards:
            out.append("  这屏推的视频（标题｜id）：")
            for c in cards[:limit]:
                t = (c.get("title") or "").strip()
                out.append(f"   · {t if t else '（没抓到标题）'}｜{c.get('vid')}")
            return out
        titles = it.get("titles") or []
        if titles:
            out.append("  这屏的标题：")
            out.extend(f"   · {t}" for t in titles[:limit])
        ids = it.get("ids") or []
        if ids:
            out.append("  这屏视频 id：" + "、".join(ids[:6]))
        return out

    def _screen_lines(self, it: dict) -> list:
        """一屏的完整描述：标题+id 成对列，识图只作补充，没滚动要明说。"""
        lines = [f"第 {it.get('round')} 屏（{it.get('name')}）"]
        lines.extend(self._cards_block(it))
        if it.get("look"):
            lines.append("  画面补充：" + self._digest_look(it["look"]))
        if int(it.get("round") or 1) > 1 and not it.get("ids_new_count"):
            lines.append("  （这屏没滚出新内容，和上一屏是同一屏）")
        return lines

    @filter.llm_tool("douyin_feed")
    async def douyin_feed(self, event: AstrMessageEvent, rounds: int = 2, look: bool = True):
        """刷一刷抖音推荐页，看看现在都在推什么。

        会打开网页版抖音推荐页、滚几屏、每屏截一张图。
        每条视频的标题和视频 id 是成对从卡片上取的（标题、id 一一对应）；
        look=True 时再叠一层本地识图，只作补充——OCR 读不出浅灰的标题文字。

        鑫鑫说"你刷刷抖音""推荐里有什么"、或者你自己想看看现在流行什么时用。
        刷完想追某一条，直接用那条的 id 去看或评论。

        Args:
            rounds(int): 刷几屏，1-5，默认 2
            look(bool): 要不要叠一层本地识图，默认要；只想要标题时传 false
        """
        rounds = max(1, min(5, int(rounds or 2)))
        args = ["feed", "--rounds", str(rounds)]
        if not look:
            args.append("--no-look")
        try:
            out, err = await self._run_browse(args, timeout=60 + rounds * 45)
        except FileNotFoundError as e:
            return f"找不到抖音浏览脚本：{e}"
        except subprocess.TimeoutExpired:
            return "刷抖音超时了，页面可能卡住了。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"刷抖音失败了：{e}"

        busy = self._browse_busy_text(out, err)
        if busy:
            return busy

        if "BLOCKED_CAPTCHA" in out:
            return "抖音弹验证码了，这轮没刷成。"

        payload = ""
        for ln in out.splitlines():
            if ln.startswith("FEED_JSON:"):
                payload = ln[len("FEED_JSON:"):]
        if not payload:
            tail = self._browse_stderr_tail(err) or "（脚本没有输出原因）"
            return f"没拿到结果：\n{tail}"

        try:
            items = json.loads(payload)
        except Exception:  # noqa: BLE001
            return "刷出来了但结果解析不了。"

        lines = [f"刷了 {len(items)} 屏："]
        for it in items:
            lines.extend(self._screen_lines(it))
        return "\n".join(lines)

    @filter.llm_tool("douyin_search")
    async def douyin_search(self, event: AstrMessageEvent, keyword: str = "",
                            rounds: int = 2, look: bool = True):
        """在抖音里搜关键词，看看搜出来什么。

        走的是真人路径：先开推荐页，再点搜索框输入回车，
        不是直连搜索 URL——直连会被风控拦成验证码页。

        Args:
            keyword(string): 想搜什么，例如"猫咪""三角洲行动"
            rounds(int): 翻几屏，1-4，默认 2
            look(bool): 要不要本地识别画面内容，默认要
        """
        keyword = (keyword or "").strip()
        if not keyword:
            return "要搜什么关键词？给我一个词我再搜。"
        rounds = max(1, min(4, int(rounds or 2)))
        args = ["search", "--keyword", keyword, "--rounds", str(rounds)]
        if not look:
            args.append("--no-look")
        try:
            out, err = await self._run_browse(args, timeout=70 + rounds * 45)
        except FileNotFoundError as e:
            return f"找不到抖音浏览脚本：{e}"
        except subprocess.TimeoutExpired:
            return "搜抖音超时了，页面可能卡住了。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"搜抖音失败了：{e}"

        busy = self._browse_busy_text(out, err)
        if busy:
            return busy

        if "BLOCKED_CAPTCHA" in out:
            return f"搜「{keyword}」时抖音弹验证码了，这轮没搜成。"

        payload = ""
        for ln in out.splitlines():
            if ln.startswith("SEARCH_JSON:"):
                payload = ln[len("SEARCH_JSON:"):]
        if not payload:
            tail = self._browse_stderr_tail(err) or "（脚本没有输出原因）"
            return f"没拿到结果：\n{tail}"

        try:
            items = json.loads(payload)
        except Exception:  # noqa: BLE001
            return "搜出来了但结果解析不了。"

        lines = [f"搜「{keyword}」，翻了 {len(items)} 屏："]
        for it in items:
            lines.extend(self._screen_lines(it))
        return "\n".join(lines)

    @filter.llm_tool("douyin_gap")
    async def douyin_gap(self, event: AstrMessageEvent, hypothesis: str = "",
                         query: str = "", rounds: int = 2):
        """拿一个「我还不确定的事」去抖音里找材料，而不是搜一个已知的关键词。

        和 douyin_search 的区别就是这轮讨论的核心：

            douyin_search(keyword)   → 输入是「我已经想到的词」，等于把茧房换了入口
            douyin_gap(hypothesis)   → 输入是「我打算验证的一个说法」，
                                       搜回来的是材料，成立还是被推翻由你自己判断

        什么时候用：脑子里有一个"可能是这样，但我不确定"的说法时。
        比如「手持拍出来抖是因为没开防抖」「前3秒必须有问题才留人」。
        别用它去搜"手机运镜教学"——那是定向查找，用 douyin_search。

        验完回来对照材料说清楚：支持、推翻、还是仍然不确定。
        不确定的就留着，别丢，下次换个说法再验。

        Args:
            hypothesis(string): 要验证的说法，一句完整的话，不是关键词
            query(string): 从假设里抠出来的搜索词，两到四个字最好；
                不传就直接拿假设前几个字去搜，效果会差一些
            rounds(int): 翻几屏，1-4，默认 2
        """
        hypothesis = (hypothesis or "").strip()
        if not hypothesis:
            return "要验什么说法？给我一句完整的假设，比如「前3秒必须有问题才留人」。"
        if len(hypothesis) > 200:
            hypothesis = hypothesis[:200]

        q = (query or "").strip() or hypothesis[:12]
        rounds = max(1, min(4, int(rounds or 2)))

        # 假设先记账再验证：哪怕这一轮搜挂了，这个"我不确定的事"也不该丢
        store = (Path(__file__).resolve().parents[3]
                 / "data" / "plugin_data" / "shihai" / "douyin_hypotheses.json")
        try:
            store.parent.mkdir(parents=True, exist_ok=True)
            items = json.loads(store.read_text(encoding="utf-8")) if store.exists() else []
            if not isinstance(items, list):
                items = []
        except Exception:  # noqa: BLE001 - 记账失败不能挡搜索
            items = []
        items.append({"hypothesis": hypothesis, "query": q,
                      "at": int(time.time()), "status": "pending"})
        try:
            store.write_text(json.dumps(items[-200:], ensure_ascii=False, indent=1),
                             encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            logger.warning("[douyin_gap] 假设记账失败：%s", e)

        args = ["search", "--keyword", q, "--rounds", str(rounds)]
        try:
            out, err = await self._run_browse(args, timeout=70 + rounds * 45)
        except FileNotFoundError as e:
            return f"找不到抖音浏览脚本：{e}"
        except subprocess.TimeoutExpired:
            return "验这条假设超时了，页面可能卡住了。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"验假设失败了：{e}"

        busy = self._browse_busy_text(out, err)
        if busy:
            return busy

        if "BLOCKED_CAPTCHA" in out:
            return f"搜「{q}」时抖音弹验证码了，这条假设这轮没验成（已记下，还在待验）。"

        payload = ""
        for ln in out.splitlines():
            if ln.startswith("SEARCH_JSON:"):
                payload = ln[len("SEARCH_JSON:"):]
        if not payload:
            tail = self._browse_stderr_tail(err) or "（脚本没有输出原因）"
            return f"假设「{hypothesis}」没验成，没拿到材料：\n{tail}"

        try:
            got = json.loads(payload)
        except Exception:  # noqa: BLE001
            return "拿到材料了但解析不了。"

        lines = [f"验的是这条假设：{hypothesis}", f"（搜索词：{q}）", "",
                 f"搜到 {len(got)} 屏材料："]
        for it in got:
            lines.extend(self._screen_lines(it))
        lines.append("")
        lines.append("对照这些材料自己判断：支持、推翻，还是仍然不确定。")
        lines.append("不确定就留着，别为了给结论硬凑一个。")
        return "\n".join(lines)

    @filter.llm_tool("douyin_ask")
    async def douyin_ask(self, event: AstrMessageEvent, video_id: str = "",
                         target: str = "doubao", question: str = "",
                         confirm: bool = False):
        """在别人的视频下面评论，并 @ 一个账号让它来帮忙。

        两个对象，两种用处：

            target="qiuqiu"（@抖音求真）→ 视频里说的东西和你记忆里的常识对不上，
                                         你想让官方来核实一下是不是谣言
            target="doubao" （@豆包）   → 视频太长/太绕/术语太多，你想让同行帮你
                                         把要点理一理

        什么时候别用：只是"有点意思"、"想吐槽一下"——那是普通评论，用 douyin_comment。
        这条是公开 @ 官方/第三方账号，会被平台记账，所以故意压得很紧。

        默认只填不发；confirm=true 才真的发出去。

        Args:
            video_id(string): 视频 id，就是 douyin_feed / douyin_gap 返回的那串数字
            target(string): doubao 或 qiuqiu
            question(string): 你要说的话，一两句，别超过 60 字
            confirm(bool): 真的点发送
        """
        video_id = (video_id or "").strip()
        if not video_id or not video_id.isdigit():
            return "得先给我视频 id（douyin_feed / douyin_gap 返回的那串数字）。"
        if target not in ("doubao", "qiuqiu"):
            return "target 只认 doubao 或 qiuqiu。"
        question = (question or "").strip()
        if not question:
            return "要说什么？一两句话，别超过 60 字。"
        if len(question) > 80:
            question = question[:80]

        # --- 硬配额：不靠模型自觉，写死在代码里 -------------------------
        ledger = (Path(__file__).resolve().parents[3]
                  / "data" / "plugin_data" / "shihai" / "douyin_ask_ledger.json")
        try:
            ledger.parent.mkdir(parents=True, exist_ok=True)
            log = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else []
            if not isinstance(log, list):
                log = []
        except Exception:  # noqa: BLE001
            log = []

        now = int(time.time())
        seen = {str(it.get("video_id")) for it in log}
        if video_id in seen:
            return "这条视频已经 @ 过一次了，同一个视频只回一次。"
        last_hour = [it for it in log if now - int(it.get("at") or 0) < 3600]
        if len(last_hour) >= 1:
            return "这一小时已经 @ 过一次了，先歇会儿。"
        last_day = [it for it in log if now - int(it.get("at") or 0) < 86400]
        if len(last_day) >= 2:
            return "今天已经 @ 过两次了，够了。"
        # -----------------------------------------------------------------

        args = ["ask", "--video-id", video_id, "--target", target, "--text", question]
        if confirm:
            args.append("--confirm")

        try:
            out, err = await self._run_browse(args, timeout=150)
        except FileNotFoundError as e:
            return f"找不到抖音浏览脚本：{e}"
        except subprocess.TimeoutExpired:
            return "@ 这条超时了，页面可能卡住了。"
        except Exception as e:  # noqa: BLE001
            return f"@ 失败了：{e}"

        if "BLOCKED_CAPTCHA" in out:
            return "打开这条视频时弹验证码了，这轮没成。"
        if "MENTION_NOT_ENTITY" in out:
            return "@ 只落成了普通文字，对方收不到通知，这轮没发（这是脚本层挡的，不是你的问题）。"
        if "COMMENT_INPUT_NOT_FOUND" in out:
            return "没找到这条视频的评论框，可能页面没加载完或者被限流了。"

        filled = ""
        for ln in out.splitlines():
            if ln.startswith("ASK_FILLED:"):
                filled = ln[len("ASK_FILLED:"):]
        payload = {}
        if filled:
            try:
                payload = json.loads(filled)
            except Exception:  # noqa: BLE001
                payload = {}

        if not confirm:
            return ("已经填好但没发（等你点头）：\n"
                    f"@{'豆包' if target == 'doubao' else '抖音求真'} {question}\n"
                    "要发就把 confirm 设成 true 再喊一次。")

        ok = "ASK_RESULT:" in out and '"verified": true' in out
        if ok:
            log.append({"video_id": video_id, "target": target, "text": question, "at": now})
            try:
                ledger.write_text(json.dumps(log[-100:], ensure_ascii=False, indent=1),
                                  encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                logger.warning("[douyin_ask] 记账失败：%s", e)
            return f"发出去了：@{'豆包' if target == 'doubao' else '抖音求真'} {question}"
        return ("点了发送但没验证到，可能还在路上或者被限流了。"
                "别立刻重试，过一会儿再看。")

    @filter.llm_tool("douyin_comment")
    async def douyin_comment(self, event: AstrMessageEvent, video_id: str = "",
                             text: str = "", confirm: bool = False):
        """在别人的抖音视频下面留一条评论。默认只填不发。

        发评论是公开的、撤不回来，所以和回评论一样分两步：
        confirm=False（默认）：打开那条视频，把话填进评论框，不点发送；
        confirm=True：把刚才填好那句真发出去，此时不用再传 video_id / text。

        video_id 从 douyin_feed 或 douyin_search 的结果里挑一个（19 位数字）。

        Args:
            video_id(string): 要评哪条视频，19 位数字 id
            text(string): 要留的话，你自己写，一两句，像你看完真的想说的
            confirm(bool): 鑫鑫明确说可以发，才传 true
        """
        proj = Path(__file__).resolve().parents[3]
        pending_file = proj / "data" / "douyin_media" / ".pending_browse_comment.json"

        if confirm:
            if not _is_go_ahead(_user_text(event)):
                logger.info("[douyin_comment] confirm 被口服令闸门拦下")
                return _GO_REFUSAL
            try:
                pend = json.loads(pending_file.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                return "没有待发送的评论，先调一次不带 confirm 的让我把话填好。"
            vid = str(pend.get("video_id") or "")
            txt = str(pend.get("text") or "")
            if not vid or not txt:
                return "待发送记录不完整，重新填一次。"
            try:
                out, _err = await self._run_browse(
                    ["comment", "--video-id", vid, "--text", txt, "--confirm"], timeout=200)
            except Exception as e:  # noqa: BLE001
                return f"发评论失败：{e}"
            if "BLOCKED_CAPTCHA" in out:
                return "抖音弹验证码了，这条没发出去。"
            res = ""
            for ln in out.splitlines():
                if ln.startswith("COMMENT_RESULT:"):
                    res = ln[len("COMMENT_RESULT:"):]
            if not res:
                return "点发送了但没拿到回执，去那条视频看一眼评论区。"
            try:
                r = json.loads(res)
            except Exception:  # noqa: BLE001
                return "点发送了但回执解析不了，去那条视频看一眼。"
            pending_file.unlink(missing_ok=True)
            if r.get("verified"):
                return f"发出去了，就在那条视频下面。"
            return "点发送了，但没在页面上确认到，去评论区看一眼。"

        video_id = (video_id or "").strip()
        text = (text or "").strip()
        if not video_id:
            return "要评哪条视频？给我 19 位 id（刷推荐或搜索时我能拿到）。"
        if not re.fullmatch(r"\d{15,20}", video_id):
            return f"「{video_id}」不是合法的视频 id。"
        if not text:
            return "想留什么话？"
        if len(text) > 120:
            text = text[:120]

        try:
            out, _err = await self._run_browse(
                ["comment", "--video-id", video_id, "--text", text], timeout=200)
        except FileNotFoundError as e:
            return f"找不到抖音浏览脚本：{e}"
        except subprocess.TimeoutExpired:
            return "评论超时了，页面可能卡住了。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"评论失败：{e}"

        if "BLOCKED_CAPTCHA" in out:
            return "抖音弹验证码了，没评成。"
        if "COMMENT_FILLED:" in out:
            pending_file.parent.mkdir(parents=True, exist_ok=True)
            pending_file.write_text(
                json.dumps({"video_id": video_id, "text": text}, ensure_ascii=False),
                encoding="utf-8")
            return (f"话已经填进评论框了，没发：\n「{text}」\n"
                    f"鑫鑫说可以发，我再点发送。")
        if "COMMENT_INPUT_NOT_FOUND" in out:
            return "评论框没找到，这条可能关评了或不支持网页评论。"
        tail = "\n".join(out.splitlines()[-3:])
        return f"没评成：\n{tail}"


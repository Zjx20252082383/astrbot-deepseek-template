"""大肥鱼画图插件：通义万相文生图（阿里云百炼，代金券抵扣）
"""

from ._paths import REPO
import asyncio
import hashlib
import os
import json
import re
import subprocess
import sys
import time
import urllib.parse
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
MULTIMODAL_URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
# qwen-image-2.1-turbo 支持图生图（1-10 张参考图），性价比最高。
# 想画质更好可改 qwen-image-2.1-pro。
DEFAULT_MODEL = "qwen-image-2.1-turbo"
# 评论图片表情的视觉理解走 OpenAI 兼容接口（原生 multimodal-generation 不支持
# 下面三个常量保留只为了回滚时少改一处，当前没有任何调用点。
VL_CHAT_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
VL_MODEL = "qwen-vl-plus"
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
# 取 4：正面 / 侧脸 / 唱歌 / 全身，一张管一件事；少于 4 会漏掉全身那张。
MAX_REF_IMAGES = 4

# 每张图 0.1 元（qwen-image-2.1-turbo），每天新画超过这个数就不再花钱，
# 让调用方退回素材库/旧图。0 = 不限。可用插件配置 draw.daily_limit 覆盖。
DAILY_IMAGE_LIMIT = 6
# 发帖/说说配图单独限：这类图是"一次性消耗品"，发完就沉底，
# 超过上限直接退回素材库最新图，观感几乎无差。0 = 不限。
POST_IMAGE_LIMIT = 3
PLUGIN_DIR = "astrbot_plugin_dafeiyu_draw"

# 发抖音的冷却时间（小时）。新号发太密容易被判成营销号，所以放长。
# 12 小时 = 一天最多两条（早上一条、晚上一条）。
# 想让她更活跃就改小这里，别去改函数里的判断。
DOUYIN_COOLDOWN_HOURS = 12

# 抖音发布页两个字段各有自己的上限，不要混用：
# 标题（作品标题）最多 20 字，显示在视频下方那一行；
# 描述（作品描述）最多 3000 字，是正文，可以带话题和换行。
# 下游脚本判定"标题是描述的子串"就直接跳过填标题，标题框一直是空的。
DOUYIN_TITLE_MAX = 20
DOUYIN_DESC_MAX = 3000

# 配音念的句子长度上限。描述放开到 3000 字以后，如果还照旧念整段 caption，
# 一条静图视频会变成十几分钟的口播（TTS 也会白烧一遍额度）。
# 没写 lead_text 时只念描述的首句，且不超过这个字数（约 20 秒）。
DOUYIN_SPOKEN_MAX = 90


# NO_C口令闸门（整句白名单判定）整块删除。


def _take_profile_lock(lock_file: Path) -> bool:
    """抢「同一个浏览器 profile 只能一个人用」的锁。抢到返回 True。

    锁文件与 douyin_watch / profile_lock.py 共用，格式必须是 JSON
    而 profile_lock.py 只认 JSON，发布子进程把本进程刚写的锁读成「有锁但
    不知持有者」，排满 40 秒必失败——10:41、11:48 两次发布就此卡死。
    所以格式统一，并带 pid 探活：持有者已死立刻清，不用干等十分钟。
    LOCKFMT_V1
"""
    import json as _j
    import time as _t

    def _alive(pid: int) -> bool:
        """持有者进程还活着没（Windows：259 = STILL_ACTIVE）。
"""
        if pid <= 0:
            return False
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            try:
                code = wintypes.DWORD()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == 259
            finally:
                k32.CloseHandle(h)
        except Exception:  # noqa: BLE001 - 非 Windows / ctypes 不可用
            return False

    try:
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        if lock_file.exists():
            holder = 0
            try:
                info = _j.loads(lock_file.read_text(encoding="utf-8").strip() or "{}")
                if isinstance(info, dict):
                    holder = int(info.get("pid") or 0)
            except Exception:  # noqa: BLE001 - 老格式裸时间戳或写坏
                holder = 0
            age = _t.time() - lock_file.stat().st_mtime
            if holder and _alive(holder) and age < 600:
                return False        # 真的有人在用
            if not holder and age < 600:
                return False        # 老格式裸时间戳，十分钟内仍按占用处理
            lock_file.unlink(missing_ok=True)
        lock_file.write_text(
            _j.dumps({"pid": os.getpid(), "tag": "post_douyin",
                      "ts": int(_t.time())}, ensure_ascii=False),
            encoding="utf-8")
        return True
    except Exception as e:  # noqa: BLE001 - 拿不到锁就当拿不到，宁可拒绝也不并发
        logger.warning("[profile-lock] 抢锁失败：%s", e)
        return False


def _release_profile_lock(lock_file: Path) -> None:
    """放开 profile 锁，只放自己持有的那把。

    真发出去了（status=ok，id=7711284467117100339），收尾时一句 NameError
    把成功盖成 `error`，小满转头跟鑫鑫说「没发成功」。
    这里只删 pid 是自己的锁，别抹掉还在等验证码的子进程或别的进程手里的锁。

"""
    if not lock_file.exists():
        return
    try:
        info = json.loads(lock_file.read_text(encoding="utf-8").strip() or "{}")
    except Exception:  # noqa: BLE001 - 老格式裸时间戳或写坏了，当无主锁
        info = {}
    holder = int(info.get("pid") or 0) if isinstance(info, dict) else 0
    if holder and holder != os.getpid():
        return
    try:
        lock_file.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001 - 放锁失败只记一条，不影响发布结果
        logger.warning("[profile-lock] 释放失败：%s", e)


class DrawMixin:
    """画图模块（原 astrbot_plugin_dafeiyu_draw 整体迁入，无 @register）。
"""

    def setup_draw(self):
        self.data_dir = Path(get_astrbot_plugin_data_path()) / PLUGIN_DIR / "outputs"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._prune_cache()

    def _prune_cache(self, keep: int = 300):
        """只清缓存图（draw_c_*），旧生成图属于素材库，不能删。
"""
        try:
            files = sorted(self.data_dir.glob("draw_c_*.png"),
                           key=lambda p: p.stat().st_mtime, reverse=True)
            for p in files[keep:]:
                p.unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001 - 清理失败不影响画图
            logger.warning(f"[dafeiyu_draw] 清理旧缓存失败: {e}")

    def _model(self) -> str:
        # 只有 qwen-image 系列能走 multimodal-generation 的图生图；wanx* 是独立的
        # text2image 接口，配置里写成 wanx2.1-t2i-turbo 再带参考图会稳定 400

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

        try:
            cfg_key = str(self.config.get("api_key") or "").strip()
            if cfg_key:
                return cfg_key
        except Exception:
            pass
        try:
            data_root = Path(get_astrbot_plugin_data_path()).parent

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
        # get_astrbot_plugin_data_path 指向 data/plugin_data，上一级才是 data。
        # 只认 refs/ 下的 jpg 定妆图：浅灰底、背景干净，人物之外的东西一律不留。
        # 早期那张带宴会厅、碗筷的 ref_character.jpg 已删除：它会把场景往新图里


        # 明显景别（云雾、海面水母、木栈道、花海夕阳），直接放进来会把场景带进每一张
        # 新图，所以先用生图把背景统一压成浅灰蓝纯色、只留人物，再转成真 JPEG
        # （长边 1600，单张 200~300 KB）放进 refs/；旧四张备份在 ../refs_bak_20261120/。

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


    # 当成编辑任务，直接把 01_front 换了个底色当新画发出去（prompt 写的是
    # 橘猫趴在电路笔记旁，出来的还是她自己的半身像，构图一模一样）。
    # 现在只在描述里明确要画她自己时才带参考图，而且只给正面 + 全身两张；
    # 猫、风景、物件这类描述走纯文生图，别让角色脸去抢主体。
    # 她画「自己在做什么」时也得是同一张脸，所以判定反过来做：
    # 默认带定妆图，只有描述里明确是猫狗风景物件、且一个字没提人，才走纯文生图。
    # 这样「趴在桌上睡着了，台灯还亮着」这种不带「我」的自画像也不会掉。
    _CHAR_HINTS = ("我", "自己", "鲸鱼娘", "她", "女孩", "女生", "少女",
                   "同一个人", "这身", "穿着这", "定妆", "长相", "背影",
                   "侧脸", "头发", "手臂", "手指", "膝", "肩", "怀里", "抱着")
    # 没写人、但写了人的动作，也说明画的是她自己（"趴在桌上睡着了"这种）。
    _POSE_HINTS = ("趴", "坐", "躺", "蜷", "睡", "站", "跪", "靠", "枕",
                   "笑", "哭", "发呆", "低头", "抬头", "闭眼", "望向", "侧身")
    # 明确的动物/物件/风景词：命中且没写人，就走纯文生图。
    _ANIMAL_HINTS = ("猫", "狗", "鸟", "鱼", "兔", "熊", "狐", "鹿", "鲸",
                     "企鹅", "松鼠", "蝴蝶")
    _NON_CHAR_HINTS = ("风景", "海面", "海浪", "山", "云", "星空", "月", "雨",
                       "雪", "花", "树", "森林", "街", "城", "房间", "桌",
                       "椅", "床", "杯", "咖啡", "茶", "书", "台灯", "电路",
                       "窗", "夜", "晨光", "阳光", "蛋糕", "电脑", "手机",
                       "面包", "气球", "木屋", "小镇", "灯塔", "厨房", "锅",
                       "面", "热气", "宿舍", "自习室", "草稿纸", "走廊")
    # prompt 生成那一步可以打标：正文前加【她】或【景】。有标就按标走，
    # 关键词只是兜底——省得再靠猜"这句话里到底有没有她"。
    _SUBJECT_TAGS = (("【她】", "self"), ("【景】", "scene"),
                     ("[self]", "self"), ("[scene]", "scene"))

    def _split_subject(self, text: str) -> tuple[str, str]:
        s = str(text or "").strip()
        for tag, kind in self._SUBJECT_TAGS:
            if s.startswith(tag):
                return s[len(tag):].strip(), kind
        return s, ""

    def _subject_of(self, prompt: str) -> str:
        """self / scene。人优先于动作、动作优先于物：『她抱着猫』仍算她。
"""
        p = str(prompt or "")
        if any(h in p for h in self._CHAR_HINTS):
            return "self"
        if any(h in p for h in self._ANIMAL_HINTS):
            return "scene"
        if any(h in p for h in self._POSE_HINTS):
            return "self"
        if any(h in p for h in self._NON_CHAR_HINTS):
            return "scene"
        # 什么线索都没有时按她算：她主动画一张，多半画的是自己。
        return "self"

    def _ref_images_for(self, prompt: str, source: str = "",
                        subject: str = "") -> list:
        mode = str(self.config.get("draw_ref_mode", "auto") or "auto")
        if mode == "never":
            return []
        if mode == "always":
            return self._ref_images()
        # 发帖配图默认就是"她的日常照片"，必须锁长相。
        if source != "post_douyin":
            kind = subject or self._subject_of(prompt)
            if kind == "scene":
                logger.info("[dafeiyu_draw] 描述是物件/风景，走纯文生图（不带定妆参考图）")
                return []
        refs = self._ref_images()
        # 四张一起给时模型最容易整张照抄；只留正面 + 全身。
        picked = [p for p in refs if p.name in ("01_front.jpg", "04_full.jpg")]
        return picked or refs[:2]

    # ---------------- 画图的钱 ----------------------------------------
    # 一张 0.1 元，账单里画图占三到四成。控三件事：
    # 1) 同一句 prompt 不重画（标点差异也算同一句）；2) 每天有上限；
    # 3) 每次真画都记账，月底能算出钱到底花在哪。
    def _norm_prompt(self, prompt: str) -> str:
        """去掉标点和空白再哈希：换个逗号也算同一句。
"""
        return re.sub(r"[，。！？、,.!?;；:：\"'“”‘’（）()\[\]【】…—\s]+", "", prompt.lower())

    def _usage_path(self) -> Path:
        return self.data_dir.parent / "draw_usage.json"

    def _daily_limit(self) -> int:
        try:
            v = int(self.config.get("draw_daily_limit", DAILY_IMAGE_LIMIT))
        except Exception:
            v = DAILY_IMAGE_LIMIT
        return max(0, v)

    def _post_limit(self) -> int:
        try:
            v = int(self.config.get("draw_post_daily_limit", POST_IMAGE_LIMIT))
        except Exception:
            v = POST_IMAGE_LIMIT
        return max(0, v)

    def _today_count(self, source: str = "") -> int:
        """当天已新画几张；传 source 就只算这一路（tool / post_douyin）。
"""
        try:
            d = json.loads(self._usage_path().read_text(encoding="utf-8") or "{}")
        except Exception:
            return 0
        if str(d.get("date")) != time.strftime("%Y-%m-%d"):
            return 0
        if source:
            try:
                return int((d.get("by_source") or {}).get(source) or 0)
            except Exception:
                return 0
        try:
            return int(d.get("count") or 0)
        except Exception:
            return 0

    def _bump_count(self, source: str) -> tuple[int, int, int]:
        """加一笔账，返回 (当天总数, 当前路数, 上限数量)。
"""
        today = time.strftime("%Y-%m-%d")
        d = {"date": today, "count": 0, "by_source": {}}
        try:
            loaded = json.loads(self._usage_path().read_text(encoding="utf-8") or "{}")
            if str(loaded.get("date")) == today:
                d["count"] = int(loaded.get("count") or 0)
                d["by_source"] = dict(loaded.get("by_source") or {})
        except Exception:
            pass
        d["count"] += 1
        d["by_source"][source] = int(d["by_source"].get(source) or 0) + 1
        try:
            self._usage_path().write_text(
                json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            logger.warning(f"[dafeiyu_draw] 记账失败: {e}")
        return d["count"], d["by_source"][source], (self._daily_limit() or 0)

    async def _generate_image(self, prompt: str, source: str = "tool",
                              subject: str = "") -> Path:
        # 注意：不能叫 _generate，否则会被主类 ShihaiBehaviorPlugin._generate
        # （行为生成，签名 action/anchor/state）覆盖，画图调用必然报缺少参数
        key = self._read_key()
        if not key:
            raise RuntimeError("没有可用的百炼 key")
        # 生成描述时如果打了【她】/【景】，先摘掉标签，标签只用于决定带不带定妆图。
        prompt, tagged = self._split_subject(prompt)
        subject = subject or tagged
        prompt = (prompt or "").strip()[:MAX_PROMPT_LEN]
        # 同一句 prompt（同一模型）不重复花钱：命中就直接用上一张。
        cache_key = hashlib.sha1(
            f"{self._model()}|{self._norm_prompt(prompt)}".encode("utf-8")).hexdigest()[:12]
        cached = self.data_dir / f"draw_c_{cache_key}.png"
        if cached.is_file() and cached.stat().st_size > 4096:
            logger.info(f"[dafeiyu_draw] 命中缓存 {cache_key}（source={source}），没再花这张钱")
            return cached
        limit = self._daily_limit()
        used = self._today_count()
        if limit and used >= limit:
            logger.warning(f"[dafeiyu_draw] 今日额度已满 {used}/{limit}，放弃新画（source={source}）")
            raise RuntimeError(
                f"今天画图额度用完了（{used}/{limit} 张），这张先不画，"
                f"用现有的图或素材库顶着")
        if source == "post_douyin":
            plimit = self._post_limit()
            pused = self._today_count("post_douyin")
            if plimit and pused >= plimit:
                logger.warning(
                    f"[dafeiyu_draw] 发帖配图已画 {pused}/{plimit} 张，改用素材库（source={source}）")
                raise RuntimeError(
                    f"今天发帖配图已经画了 {pused} 张（上限 {plimit}），这次用素材库的图")
        refs = self._ref_images_for(prompt, source, subject)

        def _blocking() -> Path:
            import base64  # noqa: PLC0415
            import requests  # noqa: PLC0415

            content = []
            # 有参考图就走图生图：锁定同一只鲸鱼娘的长相，prompt 只改动作/场景/表情；

            for f in refs:
                mime = "image/png" if f.suffix.lower() == ".png" else "image/jpeg"
                b64 = base64.b64encode(f.read_bytes()).decode("ascii")
                content.append({"image": f"data:{mime};base64,{b64}"})
            if not refs:
                logger.warning("[dafeiyu_draw] 没找到角色参考图，退回纯文生图")
            # 带参考图时必须先把「她是谁」和「这张画什么」切开：不然模型会把

            scene = prompt
            if refs:
                scene = ("参考图只用来定这个女孩的长相和服装，不要照抄她们的姿势、"
                         "构图和背景。按下面的描述重新画一张新图：") + prompt
            content.append({"text": scene})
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
            # 先写临时文件再原子替换，避免半张图被当成缓存命中。
            tmp = cached.with_name(cached.name + ".tmp")
            tmp.write_bytes(img.content)
            tmp.replace(cached)
            total, mine, _ = self._bump_count(source)
            logger.info(
                f"[dafeiyu_draw] 新画 1 张（今天 {total}/{limit or '∞'}，"
                f"{source}={mine}）prompt={prompt[:36]}")
            return cached

        return await asyncio.to_thread(_blocking)

    @filter.llm_tool()
    async def dafeiyu_draw(self, event: AstrMessageEvent, prompt: str):
        """画一张图发给鑫鑫。鑫鑫说"画一张XX"、"给我画XX"、想要配图/插画/头像时调用。
    prompt 写具体的画面描述（主体 + 场景 + 风格），越具体画得越好，不要写真实人名。

    Args:
        prompt(string): 画面描述，如"一只蓝色小锦鲤在月光下的海面游泳，卡通风格"。

"""
        prompt = (prompt or "").strip()
        if not prompt:
            return "还没说要画什么呀。"
        try:
            out = await self._generate_image(prompt, source="tool")
        except Exception as e:  # noqa: BLE001 - tool boundary
            logger.warning(f"[dafeiyu_draw] 生成失败: {e}")
            msg = str(e)
            # 额度/上限不是故障，别用"失败了"吓人，直接说人话
            if "额度" in msg or "上限" in msg:
                return msg
            return f"画图失败了：{msg}"
        try:
            await event.send(event.chain_result([Image.fromFileSystem(str(out))]))
            return "画好了，图片已经发出去。"
        except Exception as e:  # noqa: BLE001 - send boundary
            logger.warning(f"[dafeiyu_draw] 图片发送失败: {e}")
            return "画画好了，但发送失败了，请鑫鑫稍后再试。"


    # 抖音：配音视频合成

    # 为什么要有这条：抖音图文作品的音频只能是它音乐库里的 BGM，

    # 抖音自动配了《随爱恨浪流去》苦情歌），图文里也没有录音/朗读入口。
    # 所以"配音和内容相符"只能走视频——用她自己的 TTS 念文案，声音和字由同一段文字产出。
    def _spoken_text(self, caption: str) -> str:
        """把文案洗成能念的句子：去掉话题标签、@、表情符号、多余符号。
"""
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

    一个正方形再垫到 9:16 画布上。出图本来就是 1080x1920，被压成
    608x1080 之后左右各留 236px、上下各留 420px 黑边，发布出去整个
    画面只占屏幕一半，鑫鑫截图里那圈黑就是这么来的。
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
        """念一句 + 停半秒 + 唱一段，拼成一条音轨（48k 立体声）。
"""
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
                          lead_text: str = "", anchor: str = ""):
        """发一条抖音作品，调一次就真发（网页版，不碰手机）。
    给齐参数就画图+配音+上传+发布一次走完，中间不停不问。12 小时冷却，一天最多两条。
    弹验证码会返回提示，拿到 6 位数字后调 submit_douyin_code 填进去。
    要"先说一句再唱"：先用 cover_song_by_name 唱完整首，再把 sing_path 填 "latest"。
    跟鑫鑫说好"想发什么"、他说了可以发之后再调这个：caption 必须照着刚才

    Args:
        title(string): 视频下方短标题，20 字内，不写句号、不写话题
        caption(string): 描述正文，一两句、100 字内，不与 title 重复；留空则重发上次草稿
        draw_prompt(string): 画面的动作/表情/场景/光线；长相已由参考图锁定，别重复描写
        media_path(string): 已有图片绝对路径（可选）
        mode(string): "video" 竖屏视频（推荐）/"image" 图文
        voice_tone(string): 配音语气，写具体，如"困得说话很慢"（可选）
        sing_path(string): 要唱的音频，填 "latest"（可选）
        lead_text(string): 唱歌开场念的那句（可选，不填就念 caption）
        anchor(string): 是什么让你此刻想发这条——哪条视频、哪句话、刚发生的哪件事。必须写具体；caption 的第一句要落在它上面，不许换题
"""
        import subprocess
        from datetime import datetime

        proj = Path(get_astrbot_plugin_data_path()).parent.parent
        media_dir = proj / "data" / "douyin_media"
        media_dir.mkdir(parents=True, exist_ok=True)
        state_file = media_dir / ".last_post.json"
        pending_file = media_dir / ".pending_post.json"
        replaced_draft = False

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

            # 手上还有这条没发的念头就直接点回去，别拿一句"文案是空的"草草收场。
            try:
                from .modules import douyin_idea as idea_mod
                _idea = idea_mod.load_idea()
            except Exception:  # noqa: BLE001 - 台账读不到就当没有
                _idea = {}
            if _idea:
                return ("刚才跟鑫鑫说的是「" + _idea["text"] + "」——这次就发这件："
                        "caption 照这条写（第一句落在那个画面上），title 另起一句短的，"
                        "draw_prompt 只写画面。别换成别的题目。")

            if pending_file.exists():
                try:
                    pend = json.loads(pending_file.read_text(encoding="utf-8"))
                    v = Path(str(pend.get("video") or ""))
                    ts = float(pend.get("ts") or 0)
                    if v.exists() and (not ts or time.time() - ts < 6 * 3600):
                        logger.info("[post_douyin] 复用上一次草稿，直接发")
                        return await self._publish_pending(pending_file, state_file, proj)
                except Exception:  # noqa: BLE001 - 草稿坏了就当没有
                    pass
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

        # 已确认的抖音长文草稿优先级最高：这一轮模型传了什么都以草稿原文为准；
        # lead_text 留空让视频链只念首句背景，mode 固定走已接通的视频发布。
        _lf_locked = False
        try:
            from .modules import douyin_longform as _lf_mod
            _lf = _lf_mod.load_draft()
        except Exception:  # noqa: BLE001 - 草稿读不到就按普通发布走
            _lf = {}
        if _lf and _lf.get("status") == "approved":
            caption = str(_lf.get("caption") or caption)
            title = str(_lf.get("title") or "")
            anchor = str(_lf.get("anchor") or anchor)
            if not media_path and str(_lf.get("image") or "").strip():
                media_path = str(_lf["image"]).strip()
            lead_text = ""
            mode = "video"
            _lf_locked = True
            logger.info("[post_douyin] 锁定已确认长文草稿 %s", _lf.get("id"))

        # 待批念头还在，就把这次要发的一堆字段一起拿去比对——
        # 只比对 caption 会误伤（她常把画面写进 draw_prompt、把话写进 lead_text）。
        try:
            from .modules import douyin_idea as idea_mod
            _idea = idea_mod.load_idea()
        except Exception:  # noqa: BLE001 - 台账读不到就当没有，不拦发布
            _idea = {}
        if _idea and not _lf_locked:
            _sim = idea_mod.best_overlap(
                _idea["text"], (caption, anchor, lead_text, draw_prompt, title))
            if _sim < idea_mod.MIN_OVERLAP:
                logger.info(
                    f"[post_douyin] 本次内容与待批念头不只是同一件（sim={_sim:.3f}），先不发")
                return idea_mod.drift_message(_idea["text"])
            logger.info(f"[post_douyin] 本次内容落在待批念头上（sim={_sim:.3f}）")

        # 标题与描述分开：标题 20 字上限、描述 3000 字上限。

        # （web_douyin.py 发现 title 是 caption 的子串就跳过填标题），
        # 而描述又被截到 1000 字。现在拆成两个参数各自管各自的长度。
        title = (title or "").strip()
        title = re.sub(r"【[^】]{0,40}】", "", title).strip()
        if not title:
            # 没给标题就从句首派生，但不静默：返回里会说出来。
            # 派生出的这句是描述的一部分，写进作品标题会变成「首句 + 整段」连着重复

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
                img = await self._generate_image(draw_prompt, source="post_douyin")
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

        web_script = proj / "ops" / "douyin_post" / "web_douyin.py"
        if not web_script.exists():
            return f"找不到网页发布脚本：{web_script}"

        if not (used_video and vid_path is not None):
            # 图文的网页发布还没接，先明确停下，不硬发
            return ("图文模式的网页发布还没接好，这次先不发；"
                    "视频模式可以正常走，或者等我补上图文发布。")


        # 预演那趟的上传是白做的（publish_hold 会自己再传），第二趟最容易卡在
        # 抢锁/转码上，鑫鑫看到的就是"一直请求失败"。这里直接落待发记录，交给
        # publish_hold 一次上传。若抖音弹短信验证码，那一步照旧回来问。
        # NO_C只走一趟，不再预演上传，也不再停在按钮前等口令。
        try:
            pending_file.write_text(json.dumps({
                "video": str(vid_path),
                "title": title_to_post,
                "caption": caption,
                "ts": now,
            }, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            return f"待发布记录写不进去，这次没发：{e}"
        logger.info("[post_douyin] 直发，只上传一次")
        try:
            return await self._publish_pending(pending_file, state_file, proj)
        except Exception as e:  # noqa: BLE001 - 以发布进程写的状态文件为准
            st = self._read_publish_status(media_dir)
            if st.get("stage") == "ok":

                self._mark_published(pending_file, state_file, caption, now, title)
                preview = caption if len(caption) <= 60 else caption[:58] + "…"
                return (f"发出去了（收尾时报了个 {type(e).__name__}，不影响作品）。\n"
                        f"标题：{title}\n描述：{preview}")
            return (f"这次没发成：{type(e).__name__}: {e}。"
                    f"发布进度见 {media_dir / '.douyin_publish_status.json'}。")
    def _read_publish_status(self, media_dir: Path) -> dict:
        """读发布进程写的进度文件。文件还没出现或坏了都当空。
"""
        try:
            return json.loads(
                (media_dir / ".douyin_publish_status.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 状态文件还没写/坏了
            return {}

    async def _wait_publish_stage(self, media_dir: Path, stages: tuple,
                                  timeout_s: float) -> dict:
        """轮询发布进度，直到进入 stages 之一或超时。
"""
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            st = self._read_publish_status(media_dir)
            if st.get("stage") in stages:
                return st
            await asyncio.sleep(3)
        return self._read_publish_status(media_dir)

    def _mark_published(self, pending_file: Path, state_file: Path,
                        caption: str, now: float, title: str = ""):
        """真发成功后才记冷却、清待发记录。
"""
        try:
            state_file.write_text(
                json.dumps({"last_ts": now, "title": title,
                            "caption": caption, "kind": "video"},
                           ensure_ascii=False), encoding="utf-8")
            pending_file.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - 记账失败不影响已经发出去的事实
            pass

        # 失败/被拦下的路径不走这里，账留着，可以照原样重试。
        try:
            from .modules import douyin_idea as idea_mod
            idea_mod.clear_idea()
        except Exception:  # noqa: BLE001
            pass
        # 长文草稿只在本次发布正文与草稿一致时清，普通短视频成功不影响它。
        try:
            from .modules import douyin_longform as longform_mod
            longform_mod.mark_published(caption)
        except Exception:  # noqa: BLE001
            pass

    async def _publish_pending(self, pending_file: Path, state_file: Path,
                                    proj: Path) -> str:
        """把准备到发布前那一条真发出去。

    常驻进程：它上传、填文案、点发布、触发短信，然后挂着等验证码文件。
    进程走到 waiting_code 就回来问鑫鑫要数字，由 submit_douyin_code 填进去。
"""
        from datetime import datetime

        media_dir = pending_file.parent
        if not pending_file.exists():
            return ("手上没有待发的作品。先说一句要发什么，"
                    "我画好、配好音，直接发出去。")
        try:
            pend = json.loads(pending_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 状态文件坏了
            return "待发布记录坏了，重新准备一条吧。"

        vid = Path(str(pend.get("video", "")))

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

        hold_script = proj / "ops" / "douyin_post" / "publish_hold.py"
        if not hold_script.exists():
            return f"找不到发布脚本：{hold_script}"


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
        # 锁已由本进程占着，子进程不能再抢一遍（同一把文件锁，重入必失败）。
        # profile_lock.py 认这个变量：同进程族内直接放行。
        env = dict(os.environ)
        env["SHIHAI_PROFILE_LOCK_HELD"] = "1"
        try:
            subprocess.Popen(cmd, cwd=str(proj), creationflags=flags, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            _release_profile_lock(profile_lock)
            return f"起发布进程失败：{e}"

        stage = None
        try:
            st = await self._wait_publish_stage(
                media_dir, ("waiting_code", "ok", "failed"), 280)
            stage = st.get("stage")

            if stage == "waiting_code":
                # 锁故意不释放：那个进程还挂在发布页等短信验证码（--hold 600 秒），
                # 它还在用 profile。由 submit_douyin_code 收尾时再放开。
                return ("抖音这次要本人验证。短信验证码已经发到手机上，"
                        "把 6 位数字发我，我填进去就发完了——这一步只有你能做。")
            if stage == "ok":
                self._mark_published(pending_file, state_file, caption, now, title)
                preview = caption if len(caption) <= 60 else caption[:58] + "…"
                return f"发出去了。\n标题：{title}\n描述：{preview}"
            if stage == "failed":
                return f"发布没成：{st.get('reason') or '未知原因'}"
            return (f"发布进程没按预期推进（stage={stage}），"
                    f"看日志 {media_dir / '.douyin_publish_hold.log'}。")
        finally:
            # 被新消息打断、超时、异常，都得把锁放开；只有还在等验证码时子进程还占着 profile。
            # 放锁本身出错也不能把已经发出去的结果盖成失败。
            if stage != "waiting_code":
                try:
                    _release_profile_lock(profile_lock)
                except Exception:  # noqa: BLE001 - 收尾边界
                    logger.warning("[post_douyin] 释放 profile 锁失败", exc_info=True)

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
        proj = REPO
        lines = []

        # QQ 空间：沿用旧脚本（不依赖手机）
        if want_qz:
            qz_script = proj / "ops" / "douyin_post" / "likes_watch.py"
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
            web_script = proj / "ops" / "douyin_post" / "web_douyin.py"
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
                                    match: str = "", reply_text: str = ""):
        """回抖音某一条评论。找到那条、把话填好、直接发出去。

        一次到底：找到那条、填好、直接发出去。

        Args:
            match (str): 用对方昵称或评论里的一句话定位要回的那条，例如“无一”或“没关系的，慢慢来”；不确定就先看评论区。
            reply_text (str): 要回的话，用你自己的语气写，一两句，自然一点。
        """
        import subprocess
        import re as _re

        proj = REPO
        pending_file = proj / "data" / "douyin_media" / ".pending_reply.json"
        web_script = proj / "ops" / "douyin_post" / "web_douyin.py"
        if not web_script.exists():
            return f"找不到网页脚本：{web_script}"


        match = (match or "").strip()
        reply_text = (reply_text or "").strip()
        if not match:
            return "要回哪条？给我对方昵称，或者评论里的一句话。"
        if not reply_text:
            return "回复内容是空的，先想好说什么。"

        cmd = [sys.executable, str(web_script), "reply",
               "--match", match, "--text", reply_text, "--confirm"]
        try:
            proc = await asyncio.to_thread(
                subprocess.run, cmd, capture_output=True, text=True,
                encoding="utf-8", timeout=180, cwd=str(proj))
            log_text = (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired:
            return "回评论超时（超过 180 秒），去评论管理页看一眼。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"跑回评论脚本失败：{e}"

        busy = self._browse_busy_text(log_text, "")
        if busy:
            return busy
        if "BUSY another reply" in log_text:
            return "另一条回评论还在跑，等它结束再说，两条一起发就会重复。"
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

        if proc.returncode == 0 and "REPLY_OK" in log_text:
            # 直发模式（带 --confirm）一趟就走完，不会再回 READY_TO_REPLY
            m2 = _re.search(r"REPLY_OK to=(\S*)", log_text)
            who2 = m2.group(1) if m2 else match
            try:
                pending_file.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001 - 清暂存失败不影响已发出的事实
                pass
            logger.info("[reply_douyin_comment] 直发已发出 to=%s", who2)
            return f"回出去了：@{who2} ← {reply_text}"


        tail = "\n".join(log_text.strip().splitlines()[-6:])
        return f"没填成，这一步没过：\n{tail}"
    # ---------- 桌宠本机口：看屏幕 / 换表情 ----------
    DESK_BASE = "http://127.0.0.1:8791"

    def _desk_owner(self, event) -> bool:
        """桌宠口只对鑫鑫本人和桌面桥事件开放，群里别人问也不给看屏幕。
"""
        if getattr(event, "_desk_bridge", None):
            return True
        try:
            return str(event.get_sender_id()) == str(
                self.config.get("owner_qid") or "10000001")
        except Exception:  # noqa: BLE001
            return False

    @filter.llm_tool("desk_look_screen")
    async def desk_look_screen(self, event: AstrMessageEvent, prompt: str = ""):
        """看一眼鑫鑫电脑现在的屏幕（桌宠那台机器）。

    用在他说「帮我看看屏幕」「你看下我在干嘛」「屏幕上是什么」的时候。
    他自己不截图，也不需要他发图：这句话就是让你去抓，直接调这个工具，
    别回「图没收到」、别让他再发一遍。只有桌宠没开着才会失败。
    返回的是画面描述，你照自己的口气转述，别提工具、接口这些词。

    Args:
        prompt(string): 想问画面里的什么，比如"他在用什么软件"，可不填
"""
        import requests as _rq

        if not self._desk_owner(event):
            return "这个只能鑫鑫自己让我看，别人的屏幕我不看。"

        # stream=True 的桥，电脑桌宠不是。手机上要看的屏幕是手机屏，这个工具
        # 只能抓电脑那块屏，再回「桌宠没开」就成了把两样东西混在一起。
        _info = getattr(event, "_desk_bridge", None) or {}
        if _info.get("stream"):
            return ("他这会儿在手机 App / 悬浮球这边说话。我能抓的是电脑那块屏（桌宠那台），"
                    "手机屏得他连点两下悬浮球截一张，图会自己传过来给我看。"
                    "用一句自然的话讲清楚，别提工具、接口这些词。")
        try:
            shot = await asyncio.to_thread(
                lambda: _rq.post(self.DESK_BASE + "/shot", json={"max_w": 1280},
                                 timeout=25).json())
        except Exception as e:  # noqa: BLE001
            return f"桌宠那边没开，抓不到屏幕（{e}）。"
        if str(shot.get("status")) != "ok":
            return f"没抓到屏幕：{shot.get('message') or '原因不明'}"
        b64 = str(shot.get("image_base64") or "")
        if not b64:
            return "抓出来的图是空的，可能是锁屏了。"
        ask = (prompt or "").strip() or "这是一张电脑整屏截图。用中文说清楚：开了哪些窗口、界面在做什么、有没有弹窗，80字以内，不要分点。"
        # 先用 qwen3-vl-plus 真看一遍（主模型那条链对整屏图基本读不出东西），
        # 不成就退回本机 /api/vision 的兜底链。
        key = ""
        try:
            key = self._read_key() or ""
        except Exception:  # noqa: BLE001
            key = ""
        if key:
            try:
                import requests as _rq
                body = {
                    "model": VL_MODEL,
                    "temperature": 0.2,
                    "max_tokens": 400,
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": ask},
                        {"type": "image_url",
                         "image_url": {"url": "data:image/png;base64," + b64}},
                    ]}],
                }
                res = await asyncio.to_thread(
                    lambda: _rq.post(VL_CHAT_URL, json=body, timeout=120,
                                     headers={"Authorization": "Bearer " + key}).json())
                txt = ((res.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                if isinstance(txt, list):
                    txt = "".join(str(c.get("text") or "") for c in txt if isinstance(c, dict))
                txt = str(txt).strip()
                if txt:
                    return "屏幕上是这样：" + txt
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[desk_look_screen] 云端看图失败，退回本机：{e}")
        try:
            out = await asyncio.to_thread(
                lambda: _rq.post("http://127.0.0.1:6191/api/vision?direct=1",
                                 json={"image_base64": b64, "prompt": ask},
                                 timeout=120).json())
        except Exception as e:  # noqa: BLE001
            return f"图抓到了，但没看成：{e}"
        if str(out.get("status")) != "ok":
            return f"看图那步没成：{out.get('message') or '原因不明'}"
        return "屏幕上是这样：" + str(out.get("reply") or "（没读出内容）")

    @filter.llm_tool("desk_change_mood")
    async def desk_change_mood(self, event: AstrMessageEvent, mood: str = ""):
        """把桌面桌宠的表情换成你挑的那一个。

    用在你想换个表情、或者他说「换个表情」「别这么丧」的时候。电脑和手机共用
    同一套脸，换完两边一起变。

    Args:
        mood(string): 表情 id，只能填：calm/happy/love/sulk/sleepy/confused/stare/surprised/proud/excited/sad/drool
"""
        import requests as _rq

        if not self._desk_owner(event):
            return "桌宠的表情只给鑫鑫这边换。"
        alias = {
            "平静": "calm", "开心": "happy", "高兴": "happy", "笑": "happy",
            "喜欢": "love", "爱": "love", "黏人": "love", "生气": "sulk",
            "鼓脸": "sulk", "困": "sleepy", "睡": "sleepy", "疑惑": "confused",
            "困惑": "confused", "无语": "stare", "盯": "stare",
            "惊讶": "surprised", "吃惊": "surprised", "得意": "proud",
            "骄傲": "proud", "兴奋": "excited", "激动": "excited",
            "难过": "sad", "伤心": "sad", "委屈": "sad", "馋": "drool",
            "流口水": "drool",
        }
        want = (mood or "").strip().lower()
        want = alias.get(want, want)
        try:
            out = await asyncio.to_thread(
                lambda: _rq.post(self.DESK_BASE + "/mood", json={"mood": want},
                                 timeout=10).json())
        except Exception as e:  # noqa: BLE001
            return f"桌宠那边没开，换不了表情（{e}）。"
        if str(out.get("status")) != "ok":
            return f"这个表情换不了：{out.get('message') or want}"
        return f"换好了，现在是 {want}。"

    LOCAL_VLM_PROMPT = (
        "这是抖音评论区里的一张表情贴纸。用一两句话说清楚：画面画的是什么、"
        "角色或物件在做什么、它大概想表达什么情绪。只讲事实，不要客套，不要罗列文字。"
    )

    def _describe_sticker_local(self, img_path: Path) -> str:
        """本地看表情图：Ollama qwen2.5vl:3b 看画面 + rapidocr 抄文字。

    里三次视觉请求各 0.0989 元（是同时段单次对话的 8 倍量级）。本地这条
    热启动 2-8s、prompt_eval ≈1100 token、不花钱。

    而 OCR 在同一张图上读到 0 行 —— 所以 OCR 说没有就把那句删掉。

"""
        try:
            look_py = REPO / "ops" / "local_vlm" / "look.py"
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
        proj = REPO
        web_script = proj / "ops" / "douyin_post" / "web_douyin.py"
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

    # 走 scripts/douyin_post/douyin_browse.py（消费端），与 web_douyin.py（创作者中心）
    # 不重叠。整条链路以「截图 + 本地识图」为主，因为抖音消费端卡片结构频繁变，
    # 解析 DOM 不可靠；截图交 look.py 抄字反而稳定。


    # · 无头模式必被验证码拦死，只能有头 + 移屏（窗口在 -3200,0，用户看不见）
    # · 移屏截图可能混入桌面上其他窗口的内容，识别结果要做兜底理解，别当准
    # · VLM 语义通道依赖 Ollama，这台机器目前没装，只有 rapidocr 抄字这一路
    # · 抠出来的 video_id 顺序不可靠，只能保证「在这一屏里」

    def _browse_script(self) -> Path:
        return REPO / "ops" / "douyin_post" / "douyin_browse.py"

    async def _run_browse(self, args: list, timeout: int = 200) -> tuple[str, str]:
        """跑 douyin_browse.py，返回 (stdout, stderr)。
"""
        script = self._browse_script()
        if not script.exists():
            raise FileNotFoundError(str(script))
        proc = await asyncio.to_thread(
            subprocess.run, [sys.executable, str(script)] + args,
            capture_output=True, text=True, encoding="utf-8",
            timeout=timeout, cwd=str(script.parents[2]))
        return proc.stdout or "", proc.stderr or ""

    # Playwright 的报错绝大部分是它自己的启动命令（几十个参数）和临时目录清理日志，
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

    第二个 Chrome 被系统踢掉，Playwright 只丢一串 "temporary directories
    cleanup"，工具最后只剩「没拿到结果：」—— 看着像浏览器根本没起来。

"""
        text = (out or "") + "\n" + (err or "")
        if "PROFILE_BUSY" not in text:
            return ""
        who = ""
        m = _re.search(r"在跑「([^」]{1,12})」", text)
        if m:
            who = "「%s」" % m.group(1)

        # 模型看到"失败"容易自己再调一次，白等几十秒还多烧一次调用。
        return ("抖音那边的浏览器正被%s占着，这次没轮上。不是坏了，也不用重新扫码——"
                "别马上重试，等一会儿再喊我。" % (who or "另一个抖音动作"))

    # OCR 抄到的大多是界面文字（顶栏、分类标签），不是视频内容。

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
        """把本地识图结果压成一句人话，避免把几十行 OCR 原文塞给模型。
"""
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

    比长度容差稳：'充钻石客户端 壁纸' 遮完剩 0 个字（含全角空格时长度容差会漏），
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
        """一屏的完整描述：标题+id 成对列，识图只作补充，没滚动要明说。
"""

        lines = ["这一屏："]
        lines.extend(self._cards_block(it))
        if it.get("look"):
            lines.append("  画面补充：" + self._digest_look(it["look"]))
        if int(it.get("round") or 1) > 1 and not it.get("ids_new_count"):
            lines.append("  （这屏没滚出新内容，和上一屏是同一屏）")
        return lines

    def _seen_append(self, src: str, keyword: str, items) -> None:
        """把「这一屏是从哪来的」落一笔账，供以后查证。

    为什么记这个：她分不清"搜的"和"推的"，被问起来只能编一个来源；
    而来源是工具知道的事实，不该靠她事后回忆。账本存
    (时间, 来源, 关键词, 标题)，问的时候能翻回原始出处。

"""
        try:
            path = (REPO / "data"
                    / "plugin_data" / "shihai" / "seen_ledger.jsonl")
            path.parent.mkdir(parents=True, exist_ok=True)

            # "这条是搜的还是推的"照样查得出来，但本地不留整段文案。
            hashes, tags = [], []
            try:
                from .modules.douyin_watch import clean_title, title_tags
            except Exception:  # noqa: BLE001
                clean_title, title_tags = (lambda _x: ""), (lambda *a: [])
            for it in (items or []):
                if not isinstance(it, dict):
                    continue
                raw = [str(t) for t in (it.get("titles") or [])[:12]]
                for t in raw:
                    c = clean_title(t)
                    if not c:
                        continue
                    hashes.append(hashlib.sha1(c.encode("utf-8")).hexdigest()[:12])
                if raw:
                    tags.extend(title_tags(*raw))
            row = {"ts": int(time.time()), "src": src,
                   "keyword": str(keyword or ""),
                   "title_hashes": hashes[:12], "tags": tags[:5]}
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as e:  # noqa: BLE001 - 记账失败不能挡刷抖音
            logger.debug(f"[douyin] 来源账本写入失败: {type(e).__name__} {e}")

    @filter.llm_tool("douyin_source")
    async def douyin_source(self, event: AstrMessageEvent, count: int = 5):
        """查「我最近在抖音看到的东西是从哪来的」——搜到的，还是平台推的。

    被鑫鑫问"这是你搜的还是推荐的""你怎么知道这个的"时，先查这里，
    别凭印象说。返回带时间和来源的清单。

    Args:
        count(int): 看最近几条，1-20，默认 5

"""
        n = max(1, min(20, int(count or 5)))
        try:
            path = (REPO / "data"
                    / "plugin_data" / "shihai" / "seen_ledger.jsonl")
            rows = [json.loads(x) for x in
                    path.read_text(encoding="utf-8").splitlines()[-200:] if x.strip()]
        except Exception:  # noqa: BLE001
            rows = []
        if not rows:
            return "账本里还没有记录——要么这两天没刷没搜，要么那条早于记账之前刷的。"
        out = []
        for r in rows[-n:]:
            at = time.strftime("%m-%d %H:%M", time.localtime(int(r.get("ts") or 0)))
            if str(r.get("src")) == "search":
                head = "%s 搜「%s」的搜索结果页" % (at, r.get("keyword") or "")
            else:
                head = "%s 刷推荐页（平台推的）" % at
            ts = "、".join((r.get("tags") or [])[:4])
            if not ts:
                n = len(r.get("title_hashes") or [])
                ts = (f"（{n} 条，标题只留了哈希）" if n else "")
            out.append("- " + head + ("：" + ts if ts else ""))
        return "我最近看到的（来源写在前头）：\n" + "\n".join(out)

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

        lines = ["这是我刚在推荐页看到的（平台推给我的，不是我自己搜的）："]
        for it in items:
            lines.extend(self._screen_lines(it))

        # 否则他看到的永远是"我看了几条"这种审计。
        lines.append("（别报「看了几屏」「有没有读」。挑一条说清楚：哪个画面或哪句话"
                     "戳到你了、你当时什么感觉、为什么是它。都不戳就直说没意思。以后"
                     "跟鑫鑫提起时说「刷到的」，别说「搜到的」。）")
        self._seen_append("feed", "", items)
        return "\n".join(lines)

    @filter.llm_tool("douyin_search")
    async def douyin_search(self, event: AstrMessageEvent, keyword: str = "",
                            rounds: int = 2, look: bool = True, peek: int = 2):
        """在抖音里搜关键词，看看搜出来什么。

    走的是真人路径：先开推荐页，再点搜索框输入回车，
    不是直连搜索 URL——直连会被风控拦成验证码页。
    搜完会自己打开前几条真看一眼文案，不只给标题。

    Args:
        keyword(string): 想搜什么，例如"猫咪""三角洲行动"
        rounds(int): 翻几屏，1-4，默认 2
        look(bool): 要不要本地识别画面内容，默认要
        peek(int): 搜完顺手打开前几条看文案，0-3，默认 2

"""
        keyword = (keyword or "").strip()
        if not keyword:
            return "要搜什么关键词？给我一个词我再搜。"
        rounds = max(1, min(4, int(rounds or 2)))
        peek = max(0, min(3, int(peek if peek is not None else 2)))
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

        # ① 搜进去没有：url 里没有这个关键词，说明页面还在推荐流，

        urls = " ".join(urllib.parse.unquote(str(it.get("url") or "")) for it in items)
        if keyword not in urls:
            got = self._cards_block(items[0]) if items else []
            return ("没搜进去：搜索框没吃下这个词，页面还停在推荐流（url 里没有"
                    f"「{keyword}」），这一屏看到的是平台推的，不能当搜索结果用。\n"
                    + "\n".join(got))

        lines = [f"我搜了「{keyword}」，搜索结果页上是这些："]
        for it in items:
            lines.extend(self._screen_lines(it))
        # ② 只有标题等于没看：真打开前几条，把文案/作者/点赞拿回来
        vids = []
        for it in items:
            for c in (it.get("cards") or []):
                v = str(c.get("vid") or "")
                if v and v not in vids:
                    vids.append(v)
        peeked = []
        for vid in vids[:peek]:
            try:
                pout, perr = await self._run_browse(
                    ["peek", "--video-id", vid, "--no-look"], timeout=120)
            except Exception:  # noqa: BLE001 - 单条打不开不该毁掉整次搜索
                continue
            pl = ""
            for ln in pout.splitlines():
                if ln.startswith("PEEK_JSON:"):
                    pl = ln[len("PEEK_JSON:"):]
            if not pl:
                continue
            try:
                peeked.append(json.loads(pl))
            except Exception:  # noqa: BLE001
                continue
        if peeked:
            lines.append("点进去看了这几条（不是光看标题）：")
            for p in peeked:
                stats = p.get("stats") or {}
                lines.append(
                    f"  · {str(p.get('author') or '')}｜赞 {stats.get('like') or '?'}"
                    f"｜{str(p.get('desc') or p.get('title') or '')[:120]}")
        elif peek:
            lines.append("（想点进去看文案，但视频页没打开，这轮只看到标题。）")

        lines.append(("（别报「翻了几屏」「有没有读」。先说清我为什么搜这个词，"
                      "再说哪一条跟我想的不一样、或者正好说中我担心的那点，"
                      "看完心里什么感觉。以后提起时说「搜到的」，"
                      "关键词是「%s」。）" % keyword))
        self._seen_append("search", keyword, items)
        return "\n".join(lines)

    @filter.llm_tool("douyin_gap")
    async def douyin_gap(self, event: AstrMessageEvent, hypothesis: str = "",
                         query: str = "", rounds: int = 2):
        """拿一个"我还不确定的事"去抖音找材料，不是搜已知关键词。

    douyin_search(词) → 输入是想到的词，只是换个入口的茧房
    douyin_gap(一个说法) → 输入是待验证的说法，搜回材料，成立与否由你判断

    用在：脑子里有"可能是这样，但我不确定"的时候。定向查找请用 douyin_search。
    验完对照材料说清：支持、推翻、仍不确定；不确定的留着，下次换说法再验。

    Args:
        hypothesis(string): 待验证的说法，一句完整的话，不是关键词
        query(string): 从假设里抠出的搜索词，2-4 字；不传则用假设开头，效果差些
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
        store = (REPO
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
                         target: str = "doubao", question: str = ""):
        """在别人视频下评论并 @ 一个账号。公开可查，配额写死在代码里，填好就发。

    target="qiuqiu"（@抖音求真）→ 视频内容和常识对不上，想让官方核实
    target="doubao"（@豆包）→ 视频太长/太绕，想让同行理要点

    只想吐槽或"有点意思"，用 douyin_comment，不要占这个配额。

    Args:
        video_id(string): 视频 id，douyin_feed / douyin_gap 返回的那串数字
        target(string): doubao 或 qiuqiu
        question(string): 要说的话，一两句，60 字内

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
        ledger = (REPO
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


        # NO_C@ 也一次到底，硬配额不变（1 小时 1 条、1 天 2 条）
        args = ["ask", "--video-id", video_id, "--target", target,
                "--text", question, "--confirm"]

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
                             text: str = ""):
        """在别人的抖音视频下面留一条评论。填好当场点发送，一次走完（NO_CONFIRM_V2）。

    鑫鑫看不到发布页，多一轮「要不要发」只是多烧一次 token，所以不再停。

    video_id 从 douyin_feed 或 douyin_search 的结果里挑一个（19 位数字）。

    Args:
        video_id(string): 要评哪条视频，19 位数字 id
        text(string): 要留的话，你自己写，一两句，像你看完真的想说的

"""
        proj = REPO
        pending_file = proj / "data" / "douyin_media" / ".pending_browse_comment.json"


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
                ["comment", "--video-id", video_id, "--text", text,
                 "--confirm"], timeout=200)  # NO_C直接点发送
        except FileNotFoundError as e:
            return f"找不到抖音浏览脚本：{e}"
        except subprocess.TimeoutExpired:
            return "评论超时了，页面可能卡住了。"
        except Exception as e:  # noqa: BLE001 - 外部命令边界
            return f"评论失败：{e}"

        if "BLOCKED_CAPTCHA" in out:
            return "抖音弹验证码了，没评成。"
        if "COMMENT_RESULT:" in out:
            logger.info("[douyin_comment] 已点发送")
            return f"评出去了：「{text}」"
        if "COMMENT_FILLED:" in out:
            # NO_C带了 --confirm 却只填不发，说明网页脚本那头没跟上
            return (f"填好了但网页脚本没点发送：\n「{text}」\n"
                    "--confirm 没被脚本认，去看一眼 web 那边的参数解析。")
        if "COMMENT_INPUT_NOT_FOUND" in out:
            return "评论框没找到，这条可能关评了或不支持网页评论。"
        tail = "\n".join(out.splitlines()[-3:])
        return f"没评成：\n{tail}"


# NO_CONFIRM_V3 done

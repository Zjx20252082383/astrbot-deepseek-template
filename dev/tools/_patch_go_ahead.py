# -*- coding: utf-8 -*-
"""按行号替换 draw.py 里的 _is_go_ahead，放宽授权判定。

原因：旧判定"整句 ≤8 字 + 整句白名单"会拒绝「帮我把这张图发抖音」这类正常指令，
导致「准备→她说发→再发」的两轮往返，还常因被拒而重新准备一遍（40 秒/次）。
"""
import io, re, shutil, time

P = r"E:\Users\zjx\Desktop\deepseek接QQ小号\plugins\astrbot_plugin_shihai_behavior\draw.py"
raw = open(P, "rb").read()
bom = raw.startswith(b"\xef\xbb\xbf")
lines = raw.decode("utf-8-sig").split("\n")

start = None
for i, ln in enumerate(lines):
    if ln.startswith("def _is_go_ahead("):
        start = i
        break
assert start is not None, "没找到 _is_go_ahead"

end = None
for j in range(start, min(start + 12, len(lines))):
    if "_GO_RE.match(t)" in lines[j]:
        end = j
        break
assert end is not None, "没找到函数结束行"

print("替换 draw.py 第 %d~%d 行" % (start + 1, end + 1))
print("原:", "\n".join(lines[start:end + 1]))

NEW = '''# 放宽授权判定（2026-11-20 鑫鑫："抖音链路别搞那么麻烦，减少请求次数和确认次数"）。
# 旧写法是"整句 ≤8 字 + 整句白名单"，于是「帮我把这张图发抖音」（11 字）被拒，
# 只能走「先准备 → 她说发 → 再发」两轮，被拒时还会再准备一遍（一次 40 秒）。
# 现在改成：句子里出现发布动作就算授权，但下面三类一律不算——
#   疑问/询问（能不能发、怎么发）、回忆/陈述（你今天发了几条）、否定（别发、算了）。
# 11-15 那次误发（问"你能发抖音吗"被当成授权）正是靠这三类排除挡住的。
_NO_GO_RE = re.compile(
    r"(吗|么|多少|几条|几个|怎么|如何|能不能|可不可以|可以吗|会不会|是不是|"
    r"不想|不要|不用|别发|先别|算了|别提|上次|之前|昨天|刚才|已经发|发过|发的)"
)
_GO_POS_RE = re.compile(
    r"(发出去|发一下|发这条|发这个|发了吧|发吧|帮我发|给我发|直接发|现在就发|"
    r"马上发|可以发|那就发|发抖音|发作品|发视频|发一条|传上去|上传|推上去)"
)


def _is_go_ahead(text: str) -> bool:
    """判断用户这一句是不是在让我发出去。

    放宽后仍只认"句子里明确出现发布动作、且不是提问/回忆/否定"。
    宁可漏掉一次（她再说一句"发"就过），不可把"能不能发"当成"发"。
    """
    t = _GO_STRIP.sub("", (text or "").strip())
    if not t:
        return False
    if _NO_GO_RE.search(t):
        return False
    return bool(_GO_POS_RE.search(t))'''

bak = P + ".bak_gate_" + time.strftime("%Y%m%d_%H%M%S")
shutil.copy2(P, bak)
lines[start:end + 1] = NEW.split("\n")
txt = "\n".join(lines)
if bom:
    open(P, "wb").write(b"\xef\xbb\xbf" + txt.encode("utf-8"))
else:
    open(P, "w", encoding="utf-8", newline="\n").write(txt)
print("已替换，备份 ->", bak.split("\\")[-1])

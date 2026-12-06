"""生成论文补充 PDF：新增的 6 个小节 + 中文译本"""
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_JUSTIFY
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import os

# 注册中文字体
FONT_PATH = r"C:\Windows\Fonts\simsun.ttc"
FONT_BOLD_PATH = r"C:\Windows\Fonts\simhei.ttf"

if os.path.exists(FONT_PATH):
    pdfmetrics.registerFont(TTFont('SimSun', FONT_PATH))
if os.path.exists(FONT_BOLD_PATH):
    pdfmetrics.registerFont(TTFont('SimHei', FONT_BOLD_PATH))

# 样式
styles = getSampleStyleSheet()

en_body = ParagraphStyle(
    'EnBody',
    parent=styles['Normal'],
    fontName='Times-Roman',
    fontSize=11,
    leading=14,
    alignment=TA_JUSTIFY,
    spaceAfter=6,
)

en_heading = ParagraphStyle(
    'EnHeading',
    parent=styles['Heading2'],
    fontName='Times-Bold',
    fontSize=13,
    leading=16,
    spaceBefore=12,
    spaceAfter=6,
)

cn_body = ParagraphStyle(
    'CnBody',
    parent=styles['Normal'],
    fontName='SimSun',
    fontSize=11,
    leading=16,
    alignment=TA_JUSTIFY,
    spaceAfter=6,
)

cn_heading = ParagraphStyle(
    'CnHeading',
    parent=styles['Heading2'],
    fontName='SimHei',
    fontSize=13,
    leading=18,
    spaceBefore=12,
    spaceAfter=6,
)

# 英文内容
en_sections = [
    ("4.5 Two-timescale emotion: fast reaction and slow mood",
     """The emotion field operates at two coupled timescales rather than one. The fast component e_fast is an exponential moving average over the last three turns, used for tone control in the expression layer: it tracks how the current stimulus changes the surface delivery. The slow component e_slow is an exponentially weighted mean over a 200-sample rolling window, used as a retrieval bias in memory recall: it captures the prevailing mood that colours which memories are amplified."""
     """The separation matters because a single vector conflates two different questions. If the same e(t) drives both the next sentence's tone and the recall weight, one harsh message drags the retrieval bias toward negative memories for hours, producing a sustained depressive turn that no single utterance warrants. The fast component responds within two turns and relaxes within minutes; the slow component moves on the order of weeks. The tone interface reads e_fast, and the memory interface reads e_slow, so a transient spike does not re-colour the long-term recall distribution."""
     """The cold-start prior in Section 4.4 applies to the slow component only. The fast component starts from the dominant emotion of the current session, so the first turn after restart carries a tone rather than a flat neutral baseline."""),

    ("5.6 Invalidation and temporal gating",
     """Two additional mechanisms keep the memory graph honest as it ages."""
     """<b>Correction write-back.</b> When the user explicitly disputes a recalled fact — "no, that's not right", "you remembered it wrong" — the system does not merely apologise in the current turn. The disputed node is marked with an <i>invalidated</i> flag, a reason string, and a timestamp, and its retrieval score is multiplied by a penalty factor of 0.05 on every subsequent query. The node is not deleted: it remains in the graph as a trace of what the system once believed, so that repeated corrections on the same subject can accumulate rather than restart from zero. A correction is a persistent state change, not a conversational event."""
     """<b>Temporal gating.</b> Each fact and event node carries two time fields: <i>event_time</i> (when the described event actually occurred) and <i>valid_until</i> (when the assertion ceases to hold). Before retrieval, a hard filter removes any node whose <i>valid_until</i> has passed, so an expired reminder does not surface as a current fact. This separates <i>when the event happened</i> from <i>when the utterance was recorded</i> and from <i>how long the assertion remains true</i> — three timestamps that a single <i>when</i> field conflates. The gating is deterministic and runs before the similarity score, so expired entries never enter the candidate pool."""),

    ("7.5 Silence as a first-class action",
     """Not speaking is itself a decision, not the absence of a decision. The candidate pool includes a <i>silence</i> action with its own utility function: it is favoured when the hour is late, when the agent has spoken recently, or when every other candidate's expected utility is below a floor. When the policy selects <i>silence</i>, no message is generated and no Q-value update is recorded — silence is not a successful interaction and must not reinforce the behaviour that produced it. This replaces the implicit "threshold not reached" gate, under which the system either spoke or did nothing and the reason for the latter was unobservable in the audit trail."""),

    ("7.6 Multiplicative decoupling of history and context",
     """The action score uses a multiplicative rather than additive combination of the current context score and the historical Q-value: U = context_score × (1 + α · Q_norm) + ε, where Q_norm ∈ [0,1] is the normalised historical success rate for the behaviour, α = 0.5 caps the historical contribution at +50%, and ε is an annealing exploration noise that decays as the behaviour is selected more often."""
     """The additive baseline U = Q + β · context suffers from scale dominance: a behaviour with a long history of successes (large Q) wins every turn regardless of whether the current context warrants it, because the two terms are on different scales. The multiplicative form makes history a <i>modulator</i> of the context rather than a competitor: the context score is the primary driver, and historical experience only adjusts it by a bounded factor. The annealing term prevents cold behaviours from being permanently suppressed by the compensation mechanism."""),

    ("8.7 Acoustic sensory input",
     """Voice messages are not reduced to text before entering the state machine. Alongside the transcription, the system extracts three acoustic features from the waveform: speech rate (characters per second), RMS energy (volume), and pause ratio (fraction of the clip spent in silence). These are mapped to an affective stimulus that feeds the external channel s_ext of the emotion field, so a slow, low-volume, hesitant message raises the sadness and fear components independently of what the text says. The text transcript alone cannot carry this: "I'm fine" spoken quickly and loudly is not the same affective event as the same sentence spoken slowly and quietly. The acoustic channel is a parallel sensory input, not a substitute for the text channel."""),

    ("8.8 Relationship cooling after correction",
     """When the user corrects a factual error, the relationship strength with that contact does not drop to a fixed floor and rebound on the next interaction. Instead, a 30-minute cooldown window is opened during which the familiarity gain from each subsequent interaction is multiplied by a deceleration factor. The first correction uses a factor of 0.3, the second 0.5, the third 0.7, and subsequent corrections are capped at 0.7. The window is fixed from the first correction and does not refresh on repeated disputes, so the relationship temperature recovers gradually rather than snapping back immediately after the cooldown expires. The marginal decrease corresponds to the psychological pattern of first-impression dominance: the first error carries the strongest impression, and repeated errors produce diminishing marginal effect."""),
]

# 中文内容
cn_sections = [
    ("4.5 双时标情绪：快速反应与缓慢心境",
     """情绪场在两个耦合的时间尺度上运行，而不是单一尺度。快分量 e_fast 是最近三轮的指数移动平均，用于表达层的语气控制：它追踪当前刺激如何改变表层表达。慢分量 e_slow 是 200 条样本滚动窗口的指数加权均值，用于记忆召回的检索偏置：它捕捉那种影响哪些记忆被放大的主导心境。"""
     """这种区分之所以重要，是因为单一向量会混淆两个不同的问题。如果同一个 e(t) 同时驱动下一句话的语气和检索权重，一条刺耳的消息会把检索偏向负面记忆拖上好几个小时，产生一段持续数轮的低落情绪，而这不是任何单句话 warrant 的。快分量在两轮内响应、几分钟内弛豫；慢分量在周量级上移动。语气接口读取 e_fast，记忆接口读取 e_slow，所以一个瞬时尖峰不会重新染色长期召回分布。"""
     """第 4.4 节的冷启动先验只适用于慢分量。快分量从当前会话的主导情绪开始，所以重启后的第一轮带有语气，而不是平直的中性基线。"""),

    ("5.6 失效标记与时间门控",
     """两个额外的机制保持记忆图随时间老化时的诚实性。"""
     """<b>纠错回写。</b>当用户明确质疑一条被召回的事实——"不对，不是这样的"、"你记错了"——系统不只是在当前轮道歉。被质疑的节点会被打上 <i>invalidated</i> 标记、原因字符串和时间戳，它的检索分数在每次后续查询中乘以 0.05 的惩罚因子。节点不会被删除：它留在图中作为系统曾经相信过的痕迹，这样同一主题上的重复纠错可以累积，而不是从零开始。纠正是一个持久的状态变化，不是一个对话事件。"""
     """<b>时间门控。</b>每个事实和事件节点携带两个时间字段：<i>event_time</i>（描述的事件实际发生的时间）和 <i>valid_until</i>（断言不再成立的时间）。检索前，硬过滤移除所有 <i>valid_until</i> 已过的节点，所以一个过期的提醒不会作为当前事实浮现。这把<i>事件发生的时间</i>和<i>话语记录的时间</i>以及<i>断言保持为真的时长</i>分离开——三个时间戳，单个 <i>when</i> 字段会把它们混为一谈。门控是确定性的，在相似度打分之前运行，所以过期条目永远不会进入候选池。"""),

    ("7.5 沉默作为一等动作",
     """不说话本身就是一个决策，不是决策的缺失。候选池包含一个 <i>silence</i> 动作，有自己的效用函数：它在深夜、系统最近刚说过话、或者其他所有候选的预期效用都低于下限时被偏好。当策略选择 <i>silence</i> 时，不生成消息，也不记录 Q 值更新——沉默不是一次成功的互动，绝不能强化产生它的那个行为。这取代了隐式的"阈值未达"门控：在那种机制下，系统要么说话要么不说话，而后者的原因在审计轨迹中不可见。"""),

    ("7.6 历史与语境的乘性解耦",
     """动作分数使用当前语境分数和历史 Q 值的乘性而非加性组合：U = context_score × (1 + α · Q_norm) + ε，其中 Q_norm ∈ [0,1] 是该行为的归一化历史成功率，α = 0.5 把历史贡献封顶在 +50%，ε 是退火探索噪声，随该行为被选中次数增加而衰减。"""
     """加性基线 U = Q + β · context 存在量纲碾压问题：一个有长期成功历史的行为（大 Q）每一轮都赢，不管当前语境是否 warrant，因为两个项在不同的尺度上。乘性形式让历史成为语境的<b>调制器</b>，而不是竞争者：语境分数是主驱动，历史经验只通过一个有界因子调整它。退火项防止冷门行为被补偿机制永久压制。"""),

    ("8.7 声学感知输入",
     """语音消息在进入状态机之前不会被简化为文字。除了转写之外，系统从波形中提取三个声学特征：语速（字/秒）、RMS 能量（音量）、停顿占比（片段中沉默的比例）。这些被映射为一个情感刺激，输入到情绪场的外部通道 s_ext，所以一段缓慢、低沉、犹豫的消息会独立于文本内容提升悲伤和恐惧分量。单凭文本转写无法携带这个信息："我没事"说得又快又响，和同一句话说得又慢又轻，不是同一个情感事件。声学通道是并行的感官输入，不是文本通道的替代品。"""),

    ("8.8 纠错后的关系降温",
     """当用户纠正一个事实错误时，与该联系人的关系强度不会掉到一个固定下限然后在下一次互动时回弹。相反，系统开启一个 30 分钟的冷却窗口，在此期间每次后续互动带来的熟悉度增益乘以一个减速因子。第一次纠错使用 0.3，第二次 0.5，第三次 0.7，之后的纠错封顶在 0.7。窗口从第一次纠错起固定，重复争议不刷新，所以关系温度是逐渐恢复的，而不是冷却期一过立刻弹回。边际递减对应首因效应的心理模式：第一个错误印象最深，重复错误的边际效应递减。"""),
]

# 生成英文补充 PDF
def generate_en_pdf():
    doc = SimpleDocTemplate(
        r"E:\Users\zjx\Desktop\arXiv\论文_final_补充_EN.pdf",
        pagesize=letter,
        leftMargin=1*inch, rightMargin=1*inch,
        topMargin=1*inch, bottomMargin=1*inch,
    )
    story = []
    story.append(Paragraph("Supplementary Material: New Sections", en_heading))
    story.append(Spacer(1, 12))
    for title, content in en_sections:
        story.append(Paragraph(title, en_heading))
        story.append(Paragraph(content, en_body))
        story.append(Spacer(1, 6))
    doc.build(story)
    print("英文补充 PDF 生成完成")

# 生成中文译本 PDF
def generate_cn_pdf():
    doc = SimpleDocTemplate(
        r"E:\Users\zjx\Desktop\arXiv\论文_final_中文译本.pdf",
        pagesize=letter,
        leftMargin=1*inch, rightMargin=1*inch,
        topMargin=1*inch, bottomMargin=1*inch,
    )
    story = []
    story.append(Paragraph("补充材料：新增章节（中文译本）", cn_heading))
    story.append(Spacer(1, 12))
    for title, content in cn_sections:
        story.append(Paragraph(title, cn_heading))
        story.append(Paragraph(content, cn_body))
        story.append(Spacer(1, 6))
    doc.build(story)
    print("中文译本 PDF 生成完成")

if __name__ == "__main__":
    generate_en_pdf()
    generate_cn_pdf()

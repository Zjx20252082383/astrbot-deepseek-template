# -*- coding: utf-8 -*-
"""LaTeX 渲染层：与 v2/common.py 同 API，输出可交给 xelatex 的主文件。"""
import os, re

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)                    # 软创赛 目录
FIG = os.path.join(BASE, 'figs')
SHOT = os.path.join(BASE, 'shots')
OUT = os.path.join(HERE, 'main.tex')

C_GREY = 'gray'
WIDTH_LOG = []

buf = []          # 正文行
_appendix = [False]


# ---------------- 文本转义 ----------------
_TBL = {
    '\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#',
    '_': r'\_', '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}',
    '\u2074': r'\textsuperscript{4}',
    '\u2080': r'\textsubscript{0}',
}


_SUP = {'¹': '1', '²': '2', '³': '3', '⁴': '4', '⁵': '5', '⁶': '6',
        '⁷': '7', '⁸': '8', '⁹': '9', '⁰': '0'}


_MATH_MAP = [('θ\\_eff', '$\\theta_{\\mathrm{eff}}$'), ('θ\\_adapt', '$\\theta_{\\mathrm{adapt}}$'), ('θ\\_send', '$\\theta_{\\mathrm{send}}$'), ('θ\\_tantrum', '$\\theta_{\\mathrm{tantrum}}$'), ('U\\_CEIL', '$U_{\\mathrm{CEIL}}$'), ('r\\_delay', '$r_{\\mathrm{delay}}$'), ('N\\_recall', '$N_{\\mathrm{recall}}$'), ('Q\\_norm', '$Q_{\\mathrm{norm}}$'), ('c\\_conv', '$c_{\\mathrm{conv}}$'), ('c\\_idle', '$c_{\\mathrm{idle}}$'), ('c\\_fixed', '$c_{\\mathrm{fixed}}$'), ('base\\_rate', '$\\mathrm{base\\_rate}$'), ('W\\_ij', '$W_{ij}$'), ('e\\_i', '$e_i$'), ('s\\_j', '$s_j$'), ('λ\\_i', '$\\lambda_i$'), ('τ\\_i', '$\\tau_i$'), ('ξ\\_i', '$\\xi_i$'), ('xi\\_i', '$\\xi_i$'), ('β\\_N', '$\\beta_N$')]


def esc(t):
    # 先占位上标，避免 _TBL 把 \textsuperscript 的反斜杠转义掉（旧版 10⁻⁴/h⁻¹ 会原样漏出）
    _sups = []

    def _sup(m):
        sign = '-' if m.group(1) else ''
        _sups.append('\\textsuperscript{' + sign + ''.join(_SUP[c] for c in m.group(2)) + '}')
        return '\x00%d\x00' % (len(_sups) - 1)

    t = re.sub('(⁻)?([¹²³⁴⁵⁶⁷⁸⁹⁰]+)', _sup, t)
    t = ''.join(_TBL.get(c, c) for c in t)
    t = re.sub('\x00(\\d+)\x00', lambda m: _sups[int(m.group(1))], t)
    for k, v in _MATH_MAP:
        t = t.replace(k, v)
    t = re.sub(r'(?<![A-Za-z])imp(?![A-Za-z])', r'$\\mathrm{imp}$', t)
    return t


# ---------------- 公式映射 ----------------
TEXMATH = {
    'τ_开心 = 6 h，τ_难过 = 12 h，τ_生气 = 2 h，τ_害怕 = 3 h，τ_爱意 = 24 h，τ_意外 = 1 h':
        r'\tau_{\text{开心}}=6\,\mathrm{h},\quad \tau_{\text{难过}}=12\,\mathrm{h},\quad '
        r'\tau_{\text{生气}}=2\,\mathrm{h},\quad \tau_{\text{害怕}}=3\,\mathrm{h},\quad '
        r'\tau_{\text{爱意}}=24\,\mathrm{h},\quad \tau_{\text{意外}}=1\,\mathrm{h}',
    'de_i/dt = −λ_i ·(e_i − e_i^base) + κ·Σ_j W_ij·s_j(t) + η·ξ_i(t)':
        r'\frac{\mathrm{d}e_i}{\mathrm{d}t}=-\lambda_i\left(e_i-e_i^{\mathrm{base}}\right)'
        r'+\kappa\sum_{j}W_{ij}\,s_j(t)+\eta\,\xi_i(t)',
    'R(t) = exp(−λ·Δt / S)，  S = (1 + β·imp)·(1 + β_N·N_recall)':
        r'R(t)=\exp\left(-\frac{\lambda\,\Delta t}{S}\right),\qquad '
        r'S=\left(1+\beta\,\mathrm{imp}\right)\left(1+\beta_N N_{\mathrm{recall}}\right)',
    'du/dt = base_rate ·(0.5 + 0.5E)· I · T · M，  base_rate = 0.55 /h':
        r'\frac{\mathrm{d}u}{\mathrm{d}t}=\mathrm{base\_rate}\cdot(0.5+0.5E)\cdot I\cdot T\cdot M,'
        r'\qquad \mathrm{base\_rate}=0.55\,\mathrm{h}^{-1}',
    'θ_eff = min(θ_adapt + δ·r_delay， U_CEIL − 0.01)':
        r'\theta_{\mathrm{eff}}=\min\left(\theta_{\mathrm{adapt}}+\delta\,r_{\mathrm{delay}},'
        r'\ U_{\mathrm{CEIL}}-0.01\right)',
    'C_month = 30·(n·c_conv + c_idle) + c_fixed':
        r'C_{\mathrm{month}}=30\left(n\,c_{\mathrm{conv}}+c_{\mathrm{idle}}\right)+c_{\mathrm{fixed}}',
}


class _Doc(object):
    """占位：章节里未被调用的 doc.* 分支需要一个同名对象。"""

    def add_paragraph(self, *a, **k):
        class _P:
            class paragraph_format:
                space_after = None
        return _P()

    def add_table(self, *a, **k):
        raise RuntimeError('LaTeX 版不提供 table 对象')


doc = _Doc()

# ---------------- 段落级接口 ----------------


def body(text, indent=True):
    buf.append(('' if indent else r'\noindent ') + esc(text))
    buf.append('')


def lead(text):
    buf.append(r'\noindent{\small\color{gray} ' + esc(text) + '}')
    buf.append('')


def caption(text):
    buf.append(r'\captionof{figure}{' + esc(_strip_cap(text)) + '}')
    buf.append('')


def h(text, level=1):
    txt = text
    if level == 1:
        if txt.startswith('附录'):
            if not _appendix[0]:
                _appendix[0] = True
                buf.append(r'\appendix')
                buf.append(r'\renewcommand{\thesection}{附录\,\Alph{section}}')
                buf.append(r'\renewcommand{\thesubsection}{\Alph{section}.\arabic{subsection}}')
                buf.append(r'\renewcommand{\thefigure}{\Alph{section}-\arabic{figure}}')
                buf.append(r'\renewcommand{\thetable}{\Alph{section}-\arabic{table}}')
        txt = re.sub(r'^(第[一二三四五六七八九十]+章|附录\s*[A-Z])\s*', '', txt)
        if _appendix[0]:
            buf.append(r'\vspace{10pt}')
        else:
            buf.append(r'\clearpage')
        buf.append(r'\section{' + esc(txt) + '}')
    elif level == 2:
        txt = re.sub(r'^（[一二三四五六七八九十]+）\s*', '', txt)
        buf.append(r'\subsection{' + esc(txt) + '}')
    else:
        txt = re.sub(r'^\d+\.\s*', '', txt)
        buf.append(r'\subsubsection{' + esc(txt) + '}')
    buf.append('')


def _strip_cap(text):
    return re.sub(r'^(表|图)\s*\d+\s*[-－]\s*\d+\s*', '', text)


def _colspec(widths, aligns):
    parts = []
    for w, a in zip(widths, aligns):
        try:
            av = int(a)
        except Exception:
            av = 0
        if av == 1:
            parts.append(r'>{\centering\arraybackslash}p{%.2fcm}' % w)
        elif av == 2:
            parts.append(r'>{\raggedleft\arraybackslash}p{%.2fcm}' % w)
        else:
            parts.append(r'>{\raggedright\arraybackslash}p{%.2fcm}' % w)
    return ''.join(parts)


def fit_widths(widths, total=14.8, mn=1.5):
    w = [max(x, mn) for x in widths]
    for _ in range(30):
        s = total / sum(w)
        w = [x * s for x in w]
        small = [i for i, x in enumerate(w) if x < mn - 1e-6]
        if not small:
            break
        for i in small:
            w[i] = mn
        big = [i for i in range(len(w)) if w[i] > mn]
        rest = total - mn * len(small)
        cur = sum(w[i] for i in big)
        for i in big:
            w[i] = w[i] * rest / cur
    return w


def table(headers, rows, widths, aligns, cap_text, header_fill='DCE3F0', font=10.5):
    # 列数越多，列间距（tabcolsep）累计越宽；6 列时按 14.5 cm 排版，避免溢出版心。
    total = 14.8 if len(headers) <= 4 else (14.5 if len(headers) <= 6 else 14.2)
    widths = fit_widths(widths, total=total)
    WIDTH_LOG.append([round(x, 2) for x in widths])
    buf.append(r'\begin{table}[H]')
    buf.append(r'\centering\footnotesize')
    buf.append(r'\caption{' + esc(_strip_cap(cap_text)) + '}')
    buf.append(r'\begin{tabular}{@{}' + _colspec(widths, aligns) + r'@{}}')
    buf.append(r'\toprule')
    buf.append(r'\rowcolor[HTML]{%s}' % header_fill)
    buf.append(' & '.join(r'\textbf{' + esc(x) + '}' for x in headers) + r' \\')
    buf.append(r'\midrule')
    for r in rows:
        buf.append(' & '.join(esc(str(x)) for x in r) + r' \\')
    buf.append(r'\bottomrule')
    buf.append(r'\end{tabular}')
    buf.append(r'\end{table}')
    buf.append('')


def pic(name, w, cap_text=None, folder=None):
    path = os.path.join(folder or FIG, name)
    assert os.path.exists(path), 'missing image: ' + path
    rel = os.path.relpath(path, HERE).replace('\\', '/')
    frac = min(w, 15.6) / 16.0
    buf.append(r'\begin{figure}[H]')
    buf.append(r'\centering')
    buf.append(r'\includegraphics[width=%.3f\textwidth]{%s}' % (frac, rel))
    if cap_text:
        buf.append(r'\caption{' + esc(_strip_cap(cap_text)) + '}')
    buf.append(r'\end{figure}')
    buf.append('')


def formula(text, cap_text=None):
    tex = TEXMATH.get(text)
    if tex is None:
        raise ValueError('未登记的公式：' + text)
    buf.append(r'\begin{equation}')
    buf.append(tex)
    buf.append(r'\end{equation}')
    buf.append('')


def eqapp(tag, title, tex, note=None):
    buf.append(r'\Needspace{5\baselineskip}')
    buf.append(r'\vspace{2pt}')
    buf.append(r'\noindent\textbf{%s}\quad %s\par' % (tag, esc(title)))
    buf.append(r'\begin{equation*}' + tex + r'\end{equation*}')
    if note:
        buf.append(r'\noindent ' + note)
    buf.append('')


def pagebreak():
    buf.append(r'\clearpage')
    buf.append('')


def bullet_list(items, indent_chars=200):
    buf.append(r'\begin{itemize}')
    for it in items:
        buf.append(r'\item ' + esc(it))
    buf.append(r'\end{itemize}')
    buf.append('')


# ---------------- 文档骨架 ----------------
PREAMBLE = r"""\documentclass[11pt,a4paper,UTF8,fontset=none]{ctexart}
\usepackage{geometry}
\geometry{top=2.5cm,bottom=2.5cm,left=2.5cm,right=2.5cm,headsep=0.6cm,footskip=1.1cm}
\usepackage{graphicx}
\usepackage{amsmath,amssymb}
\usepackage{booktabs,array,tabularx,multirow}
\usepackage[table]{xcolor}
\usepackage{float}
\IfFileExists{needspace.sty}{\usepackage{needspace}}{}
\usepackage{caption}
\usepackage{fancyhdr}
\usepackage[hidelinks]{hyperref}
\hypersetup{pdftitle={识海：长期人格智能体与观测平台},
            pdfauthor={（本人）},
            pdfsubject={第二十届全国大学生软件创新大赛 项目计划书}}
\IfFileExists{tocloft.sty}{\usepackage{tocloft}
\setlength{\cftbeforetoctitleskip}{0pt}
\setlength{\cftaftertoctitleskip}{14pt}
\setlength{\cftbeforesecskip}{0pt}
}{}
\setcounter{tocdepth}{2}
\renewcommand{\contentsname}{目\quad 录}

\setCJKmainfont{Noto Serif CJK SC}
\setCJKsansfont{Noto Sans CJK SC}
\IfFontExistsTF{TeX Gyre Termes}{\setmainfont{TeX Gyre Termes}}{}
\IfFontExistsTF{TeX Gyre Heros}{\setsansfont{TeX Gyre Heros}}{}

\linespread{1.42}
\setlength{\parskip}{0pt}
\setlength{\parindent}{2\ccwd}

\renewcommand{\thesection}{第\chinese{section}章}
\renewcommand{\thesubsection}{\arabic{section}.\arabic{subsection}}
\renewcommand{\thesubsubsection}{\arabic{section}.\arabic{subsection}.\arabic{subsubsection}}
\makeatletter
\@addtoreset{figure}{section}
\@addtoreset{table}{section}
\makeatother
\renewcommand{\thefigure}{\arabic{section}-\arabic{figure}}
\renewcommand{\thetable}{\arabic{section}-\arabic{table}}
\renewcommand{\figurename}{图}
\renewcommand{\tablename}{表}
\captionsetup{labelsep=quad,font=small,justification=centering,skip=6pt}
\renewcommand{\arraystretch}{1.22}
\setlength{\abovedisplayskip}{6pt plus 2pt minus 2pt}
\setlength{\belowdisplayskip}{6pt plus 2pt minus 2pt}
\setlength{\abovedisplayshortskip}{3pt plus 1pt}
\setlength{\belowdisplayshortskip}{4pt plus 1pt}
\setlength{\tabcolsep}{3.5pt}

\pagestyle{fancy}
\fancyhf{}
\fancyhead[C]{\small 识海：长期人格智能体与观测平台}
\fancyfoot[C]{\thepage}
\renewcommand{\headrulewidth}{0.4pt}
\setlength{\headheight}{16pt}

\ctexset{
  section/format = {\Large\bfseries\sffamily\raggedright},
  subsection/format = {\large\bfseries\sffamily\raggedright},
  subsubsection/format = {\normalsize\bfseries\sffamily\raggedright}
}

\begin{document}
"""

COVER = r"""\begin{titlepage}
\thispagestyle{empty}
\centering
\vspace*{3.2cm}
{\sffamily\bfseries\fontsize{44pt}{52pt}\selectfont 识海\par}
\vspace{0.9cm}
{\sffamily\bfseries\fontsize{16pt}{22pt}\selectfont 可观测 · 可干预 · 可复现的长期人格智能体\par}
\vspace{1.1cm}
{\fontsize{13pt}{18pt}\selectfont 第二十届全国大学生软件创新大赛\quad 项目计划书\par}
\vspace{0.5cm}
{\fontsize{11pt}{16pt}\selectfont\color{gray} 赛题方向：AI 融入日常\par}
\vfill
{\fontsize{11pt}{20pt}\selectfont
\begin{flushleft}
\begin{tabular}{l@{\quad}l}
项目名称 & 识海：长期人格智能体与观测平台\\
项目负责人 & （本人）\\
团队成员 & 卢衍托\quad 汪圣康\quad 纪宇洋\\
参赛组别 & 本科生组\\
\end{tabular}
\end{flushleft}\par}
\vspace{2.2cm}
\end{titlepage}

\pagenumbering{roman}
\pagestyle{plain}
\tableofcontents
\clearpage
\pagestyle{fancy}
\pagenumbering{arabic}
"""


def finalize():
    tex = [PREAMBLE, COVER] + buf + [r'\end{document}']
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('\n'.join(tex) + '\n')
    print('wrote', OUT, len(buf))

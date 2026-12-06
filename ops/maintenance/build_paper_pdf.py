"""把 paper_build.md 的 HTML 渲染成 PDF（pandoc 生成 html 已由命令行完成）。

跑法：
    python scripts/build_paper_pdf.py
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

PAPER = Path(__file__).resolve().parents[2] / "docs" / "paper"
HTML = PAPER / "paper_build.html"
OUT = PAPER / "识海_论文_20261115.pdf"


def main():
    if not HTML.exists():
        raise SystemExit("缺 paper_build.html，先跑 pandoc")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--disable-blink-features=AutomationControlled"])
        page = browser.new_page()
        page.goto(HTML.as_uri(), wait_until="load")
        page.wait_for_timeout(2000)
        page.pdf(
            path=str(OUT),
            format="A4",
            print_background=True,
            margin={"top": "20mm", "bottom": "20mm", "left": "18mm", "right": "18mm"},
        )
        browser.close()
    print("PDF:", OUT, OUT.stat().st_size)


if __name__ == "__main__":
    main()

import fitz, os, glob
from pptx import Presentation
base=r"E:\Users\zjx\Desktop\deepseek接QQ小号"
prs=Presentation(os.path.join(base,"core","识海_深度项目调研汇报.pptx"))
out=[]
for i,s in enumerate(prs.slides,1):
    out.append(f"\n## SLIDE {i}")
    for sh in s.shapes:
        if sh.has_text_frame and sh.text_frame.text.strip():
            out.append(sh.text_frame.text.strip().replace("\n"," / "))
        if sh.has_table:
            for r in sh.table.rows:
                out.append(" | ".join(c.text.strip().replace("\n"," ") for c in r.cells))
open(os.path.join(base,"tools","_ppt_text.md"),"w",encoding="utf-8").write("\n".join(out))

doc=fitz.open(os.path.join(base,"paper","识海_论文_20261115.pdf"))
print("pages",doc.page_count)
pages=[]
for i,p in enumerate(doc,1):
    pages.append(f"\n\n===== PAGE {i} =====\n"+p.get_text())
open(os.path.join(base,"tools","_paper_text.md"),"w",encoding="utf-8").write("".join(pages))
print("ppt slides",len(prs.slides),"paper chars",sum(len(p) for p in pages))
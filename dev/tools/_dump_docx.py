from docx import Document
p=r"E:\Users\zjx\Downloads\立项计划书.docx"
d=Document(p)
print("paras",len(d.paragraphs),"tables",len(d.tables))
for i,pa in enumerate(d.paragraphs):
    t=pa.text.strip()
    if t: print(i, "["+pa.style.name+"]", t[:120])
for ti,tb in enumerate(d.tables):
    print("TABLE",ti,len(tb.rows),"x",len(tb.columns))
    for r in tb.rows[:6]:
        print(" | ".join(c.text.strip()[:30] for c in r.cells))
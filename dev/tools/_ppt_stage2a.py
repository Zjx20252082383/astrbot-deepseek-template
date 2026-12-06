# -*- coding: utf-8 -*-
import os, shutil
from pptx import Presentation

BASE=r"E:\Users\zjx\Desktop\deepseek接QQ小号"
SRC=os.path.join(BASE,"core","识海_深度项目调研汇报.pptx")
shutil.copy2(SRC, os.path.join(BASE,"backups","识海_深度项目调研汇报_pre_四痛_20261120.pptx"))
prs=Presentation(SRC)
lst=prs.slides._sldIdLst
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
for idx in (11,10):
    el=lst[idx-1]
    prs.part.drop_rel(el.get(R)); lst.remove(el)
prs.save(os.path.join(BASE,"tools","_stage2.pptx"))
print("after delete", len(prs.slides))
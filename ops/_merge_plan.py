from pathlib import Path
import re

src = Path('dev/plan_src')
a = (src / 'plan_v2.md').read_text(encoding='utf-8').strip()
b = (src / 'plan_v2_part3.md').read_text(encoding='utf-8').strip()
full = a + '\n\n' + b + '\n'
out = src / 'plan_v2_full.md'
out.write_text(full, encoding='utf-8')

cjk = len(re.findall(r'[\u4e00-\u9fff]', full))
print('chars_total', len(full), 'cjk', cjk)
print('h1', len(re.findall(r'^# ', full, re.M)), 'h2', len(re.findall(r'^## ', full, re.M)), 'h3', len(re.findall(r'^### ', full, re.M)))
print('tables', len(re.findall(r'^\|.+\|\s*$', full, re.M)) )
print('rows_out', out)

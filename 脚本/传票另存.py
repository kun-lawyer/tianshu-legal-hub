"""把一份文书里的传票页另存到传票扫描目录（config.json 的 目录.传票扫描），由 传票入库.py 写开庭日程。

用法：python 传票另存.py <文件路径> <案子简称>
文件可以是 PDF 或图片；已过的开庭和传票扫描目录里已有的同一场不存。
"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, str(Path(__file__).resolve().parent))
import 微信材料收取 as w  # noqa: E402

if len(sys.argv) < 3:
    print(__doc__)
    sys.exit(1)
if w.SUMMONS_DIR is None:
    print('未配置传票扫描目录（config.json 的 目录.传票扫描），未另存')
    sys.exit(0)
print(w.summons(Path(sys.argv[1]), {'case_key': sys.argv[2], 'folder': ''}) or f'{sys.argv[1]}：没认出传票页，未另存')

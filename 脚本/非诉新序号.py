"""顾问单位非诉目录与下一个序号。

  python 非诉新序号.py <单位关键词>

在顾问单位根目录（config.json 的 目录.顾问单位）下找名字含关键词的单位目录，
打印它每个名字含「非诉」「法律意见书」或「咨询」的目录、下一个序号、最近三项的文件夹名（照它们的写法命名）。
"""
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cfg  # noqa: E402

ROOT = cfg.path('目录.顾问单位')


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    if not ROOT or not ROOT.is_dir():
        print('未配置顾问单位根目录（config.json 的 目录.顾问单位）或该目录不存在')
        return
    kw = sys.argv[1]
    units = [u for u in ROOT.iterdir() if u.is_dir() and kw in u.name]
    if not units:
        print(f'没有名字含「{kw}」的顾问单位目录')
        return
    for u in units:
        for d in sorted(p for p in u.iterdir() if p.is_dir() and any(k in p.name for k in ('非诉', '法律意见书', '咨询'))):
            # 「2024」「2023年之前」这类年份归档目录不算序号
            subs = [p for p in d.iterdir() if p.is_dir() and re.match(r'\d+', p.name)
                    and not re.match(r'(19|20)\d\d(\D|$)', p.name)]
            subs.sort(key=lambda p: int(re.match(r'\d+', p.name).group()))
            nxt = int(re.match(r'\d+', subs[-1].name).group()) + 1 if subs else 1
            print(f'目录：{d}')
            print(f'下一个序号：{nxt:02d}' if subs and subs[-1].name.startswith('0') else f'下一个序号：{nxt}')
            for p in subs[-3:]:
                print(f'  近例：{p.name}')


if __name__ == '__main__':
    main()

"""本人决定：本人定过的事记在卷宗根目录的 本人决定.md，换一条规则、换一个会话也照此办，不再问第二遍。

  python 本人决定.py add <卷宗目录> <决定> --why <理由> --from <来源>   追加一行；理由没说的写"未说明"
  python 本人决定.py show <卷宗目录>                                    打印已有决定；没有就说没有

卷宗目录用 找案件目录.py 找到的那一层（案件或事务的根目录），不放审级子目录。
"""
import datetime as dt
import sys
from pathlib import Path

if sys.stdout:
    sys.stdout.reconfigure(encoding='utf-8')
NAME = '本人决定.md'
HEAD = ('# 本人决定\n\n'
        '中台各规则动笔前先读这份：这里写过的事照此办，不再问本人；要改的，本人直接改这份文件或另说一句。\n\n'
        '| 日期 | 决定 | 理由 | 来源 |\n|---|---|---|---|\n')
BJ = dt.timezone(dt.timedelta(hours=8))


def cell(s):
    return ' '.join(str(s).split()).replace('|', '｜') or '未说明'


def add(folder, decision, why='', source=''):
    folder = Path(folder)
    if not folder.is_dir():
        raise SystemExit(f'卷宗目录不存在：{folder}')
    f = folder / NAME
    text = f.read_text(encoding='utf-8') if f.exists() else HEAD
    if not text.endswith('\n'):
        text += '\n'
    text += f'| {dt.datetime.now(BJ):%Y-%m-%d} | {cell(decision)} | {cell(why)} | {cell(source)} |\n'
    f.write_text(text, encoding='utf-8')
    return f


def show(folder):
    f = Path(folder) / NAME
    return f.read_text(encoding='utf-8') if f.exists() else ''


def opt(args, flag):
    if flag in args:
        i = args.index(flag)
        val = args[i + 1] if i + 1 < len(args) else ''
        del args[i:i + 2]
        return val
    return ''


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) >= 3 and a[0] == 'add':
        why, src = opt(a, '--why'), opt(a, '--from')
        print(f'已记入 {add(a[1], " ".join(a[2:]), why, src)}')
    elif len(a) == 2 and a[0] == 'show':
        print(show(a[1]) or f'没有记录：{Path(a[1]) / NAME} 不存在')
    else:
        print(__doc__)
        sys.exit(1)

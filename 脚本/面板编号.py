"""面板编号查询：天枢令里写的「案3」「非5」「行2」是哪一项。

  python 面板编号.py 案3 非5 ...     查这几个编号
  python 面板编号.py list [案|非|行]   列全部编号

编号由面板（面板/server.py 的 /api/nums）自动编，存在 日志/面板编号.json，号码不回收。
两项并成一项的（如案18 并进案2），旧号标「已并入」并给出现在那一项，按现在那一项办。
键的含义：案件是案件台账的案件 id（t:、n: 开头的是台账未建案的待办简称或日程名）；
非诉、行政的 task:<id> 是台账待办 id，sched:<id> 是台账日程 id，act:<活动简称> 是同一活动并成的一行。
"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
NUMS = Path(__file__).resolve().parent.parent / '日志' / '面板编号.json'
CATS = {'案': '案件', '非': '非诉事务', '行': '行政事务'}


def load():
    return json.loads(NUMS.read_text(encoding='utf-8')) if NUMS.exists() else {}


def line(cat, no, key, it, data=None):
    out = f"{cat}{no}\t{CATS[cat]}\t{it.get('title', '')}\t键={key}\t编号日={it.get('since', '')}"
    if data and it.get('to'):
        # 并掉的旧号顺着 to 找到现在那一项
        c, k = it['to']
        for _ in range(10):
            nxt = data.get(c, {}).get('items', {}).get(k, {}).get('to')
            if not nxt:
                break
            c, k = nxt
        to = data.get(c, {}).get('items', {}).get(k, {})
        out += f"\t已并入 {c}{to.get('no', '')}：{to.get('title', '')}\t键={k}"
    return out


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    data = load()
    if args[0] == 'list':
        for cat in (args[1:] or list(CATS)):
            items = sorted(data.get(cat, {}).get('items', {}).items(), key=lambda kv: kv[1]['no'])
            for key, it in items:
                print(line(cat, it['no'], key, it, data))
        return
    for a in args:
        m = re.fullmatch(r'\s*([案非行])\s*(\d+)\s*', a)
        if not m:
            print(f'{a}\t认不出，格式是 案3、非5、行2')
            continue
        cat, no = m.group(1), int(m.group(2))
        hit = [(k, it) for k, it in data.get(cat, {}).get('items', {}).items() if it['no'] == no]
        # 活动组沿用组内旧号，同号时在显示的那一项排前
        hit.sort(key=lambda kv: bool(kv[1].get('gone')))
        print(line(cat, no, *hit[0], data) if hit else f'{a}\t没有这个编号')


if __name__ == '__main__':
    main()

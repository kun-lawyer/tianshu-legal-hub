"""等我统计：中台有多少事卡在本人这里、等了多久、哪条规则问得最多。只读中台数据库。

  python 等我统计.py [--days 7]     打印 Markdown，周研判素材会自动并入

口径：
- 提问（ask）：交出去后这件事就停下等本人，等待时长算到本人作答（decided_at），没答就结案的算到结案。
- 待看通知（不加 fyi 的 notice）：要本人看过点「已处理」，等待时长算到结案。
- 时长按自然时间算，夜里和周末也计入。
"""
import datetime as dt
import json
import sqlite3
import statistics
import sys
from collections import defaultdict
from pathlib import Path

if sys.stdout:
    sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cfg  # noqa: E402

HUB_DB = cfg.path('中台.数据库', '~/.agent-autoloop/hub.db')
BJ = dt.timezone(dt.timedelta(hours=8))


def when(s):
    return dt.datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None


def hours(h):
    if h < 1:
        return f'{max(1, round(h * 60))} 分钟'
    return f'{h:.1f} 小时' if h < 48 else f'{h / 24:.1f} 天'


def load_cards():
    con = sqlite3.connect(f'file:{HUB_DB}?mode=ro', uri=True)
    try:
        return [json.loads(d) for (d,) in con.execute("select data from projections where collection='cards'")]
    finally:
        con.close()


def waiting(c, now):
    """返回 (等了几小时, 是否还在等)。"""
    start = when(c['created_at'])
    end = when(c.get('decided_at')) if c['kind'] == 'ask' else None
    end = end or when(c.get('closed_at'))
    return ((end or now) - start).total_seconds() / 3600, end is None


def stats(days=7, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=days)
    cards = [c for c in load_cards() if not c.get('fyi') and c.get('kind') in ('ask', 'notice')]
    recent = [c for c in cards if when(c['created_at']) >= since]
    per = defaultdict(lambda: {'ask': 0, 'notice': 0, 'waits': [], 'rec': 0, 'rec_base': 0, 'free': []})
    for c in recent:
        p = per[c.get('rule') or '未记']
        p[c['kind']] += 1
        h, _ = waiting(c, now)
        p['waits'].append(h)
        if c['kind'] == 'ask' and c.get('state') in ('decided', 'done'):
            if c.get('recommend') is not None and c.get('choice') is not None:
                p['rec_base'] += 1
                p['rec'] += c['choice'] == c['recommend']
            if c.get('choice') is None and c.get('answer'):
                p['free'].append((c['title'], c['answer']))
    still = sorted(((waiting(c, now)[0], c) for c in cards if c.get('state') in ('open', 'decided') and waiting(c, now)[1]),
                   key=lambda x: -x[0])
    return {'days': days, 'recent': recent, 'per': per, 'still': still}


def oldest_open_hours():
    """晚报用：现在仍在等本人的卡片里，最久的等了几小时；没有返回 None。"""
    s = stats(days=1)
    return s['still'][0][0] if s['still'] else None


def markdown(days=7):
    s = stats(days)
    asks = [c for c in s['recent'] if c['kind'] == 'ask']
    notices = [c for c in s['recent'] if c['kind'] == 'notice']
    now = dt.datetime.now(dt.timezone.utc)
    md = [f'## 卡在本人的事（近 {days} 天）', '']
    if not s['recent'] and not s['still']:
        return md + ['近期没有等本人决定或查看的卡片。', '']

    def line(kind, cs):
        if not cs:
            return f'- {kind} 0 张'
        ws = [waiting(c, now)[0] for c in cs]
        worst = max(cs, key=lambda c: waiting(c, now)[0])
        return (f'- {kind} {len(cs)} 张：等待中位数 {hours(statistics.median(ws))}，'
                f'最久 {hours(max(ws))}（{worst.get("rule")}：{worst["title"][:40]}）')
    md.append(line('提问（这件事停下等你定）', asks))
    md.append(line('待看通知（要你看过点已处理）', notices))
    md.append(f'- 两类合计让中台等了 {hours(sum(waiting(c, now)[0] for c in s["recent"]))}')
    md.append('')

    if s['still']:
        md.append(f'### 现在仍在等（{len(s["still"])}）')
        md += [f'- #{c["id"]} {c.get("rule")}｜{c["title"][:50]}｜已等 {hours(h)}' for h, c in s['still'][:10]]
        md.append('')

    md += ['### 按规则', '', '| 规则 | 提问 | 待看通知 | 合计等待 | 等待中位数 | 选了推荐项 |', '|---|---|---|---|---|---|']
    for rule, p in sorted(s['per'].items(), key=lambda x: -sum(x[1]['waits'])):
        rec = f"{p['rec']}/{p['rec_base']}" if p['rec_base'] else '无推荐'
        md.append(f"| {rule} | {p['ask']} | {p['notice']} | {hours(sum(p['waits']))} | {hours(statistics.median(p['waits']))} | {rec} |")
    md.append('')

    # 本人几乎总选推荐项的，说明规则其实判断得了，可以考虑让它自己定
    cand = [(r, p) for r, p in s['per'].items() if p['rec_base'] >= 3 and p['rec'] / p['rec_base'] >= 0.8]
    md.append('### 可以考虑让规则自己定的')
    md += [f"- {r}：{p['rec_base']} 张有推荐项的提问，你 {p['rec']} 张选了推荐项" for r, p in cand] or ['- 本期没有（条件：有推荐项的提问不少于 3 张，八成以上选了推荐项）。']
    md.append('')
    free = [(r, t, a) for r, p in s['per'].items() for t, a in p['free']]
    if free:
        md.append('### 你没选选项、自己写了回答的（看有没有规律可以写进手册）')
        md += [f'- {r}｜{t[:40]}｜答：{str(a)[:60]}' for r, t, a in free[:12]]
        md.append('')
    return md


if __name__ == '__main__':
    d = int(sys.argv[sys.argv.index('--days') + 1]) if '--days' in sys.argv else 7
    print('\n'.join(markdown(d)))

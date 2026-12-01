"""微信查询：直接读本机微信库（实时，含今天的消息），供天枢令、飞书助理回答「谁说过什么」「某人发过什么文件」。只读。

知识库的微信归档（search_kb.py --scope wechat）要等下一次归档才有新消息；查近几天的事用本脚本。

用法：
  python 微信查询.py who <名字片段>
      列出备注、昵称或群名含该片段的联系人和群
  python 微信查询.py search <词> [更多词] [--who 联系人或群] [--days 90] [--limit 40] [--context 0]
      按词搜消息正文和文件名（多个词须同时命中）；--who 限定会话；--context N 每条带前后 N 条
  python 微信查询.py chat <联系人或群> [--days 3] [--since "YYYY-MM-DD HH:MM"] [--until "..."] [--limit 300] [--no-voice] [--img]
      某个会话的原文，语音默认转文字（本机 FunASR），--img 把图片解到本机给出路径
  python 微信查询.py files [--who 联系人或群] [--days 30] [--limit 40] [词]
      对方发来的文件及本机路径

时间按 config.json 的 时区（默认北京时间）。语音转写的人名、数字可能有误，写进对外文书前要回听原声。
"""
import argparse
import datetime as dt
import hashlib
import sys
from pathlib import Path

if sys.stdout:
    sys.stdout.reconfigure(encoding='utf-8')
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cfg  # noqa: E402
import 微信库  # noqa: E402
import 微信消息摘取 as 摘取  # noqa: E402

BJ = dt.timezone(dt.timedelta(hours=cfg.TZ_HOURS))
SKIP = ('filehelper', 'weixin', 'notifymessage')


def contacts():
    con = 微信库.connect('contact/contact.db')
    names = {}
    for table in ('stranger', 'contact'):
        try:
            for u, r, n in con.execute(f'SELECT username, remark, nick_name FROM {table}'):
                names[u] = r or n or u
        except Exception:  # noqa: BLE001
            pass
    con.close()
    return names


def pick(names, word):
    """名字片段 → 会话 wxid 列表；完全相同的优先。"""
    exact = [u for u, n in names.items() if n == word or u == word]
    return exact or [u for u, n in names.items() if word in n]


def scan(since, until, talkers=None):
    """逐库读消息，产出 (时间, 会话, 发送人, local_id, local_type, 正文)。"""
    store = 微信库.account()[1]
    tables = {'Msg_' + hashlib.md5(t.encode()).hexdigest(): t for t in talkers} if talkers else None
    for i in range(10):
        rel = f'message/message_{i}.db'
        src = store / rel
        if not src.exists():
            continue
        wal = src.with_name(src.name + '-wal')
        if max(src.stat().st_mtime, wal.stat().st_mtime if wal.exists() else 0) < since:
            continue
        con = 微信库.connect(rel)
        try:
            ids = {rid: u for rid, u in con.execute('SELECT rowid, user_name FROM Name2Id')}
            talker_of = tables or {'Msg_' + hashlib.md5(u.encode()).hexdigest(): u for u in ids.values()}
            have = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")}
            for table, talker in talker_of.items():
                if table not in have or talker.startswith('gh_') or talker in SKIP:
                    continue
                for lid, ct, lt, sid, content in con.execute(
                        f'SELECT local_id, create_time, local_type, real_sender_id, message_content FROM "{table}" '
                        f'WHERE create_time BETWEEN ? AND ? ORDER BY create_time', (since, until)):
                    body = 摘取.text_of(lt, content)
                    if body:
                        yield ct, talker, ids.get(sid, ''), lid, lt, body
        finally:
            con.close()


def when(ct):
    return f'{dt.datetime.fromtimestamp(ct, BJ):%Y-%m-%d %H:%M}'


def with_path(store, ct, body):
    if body.startswith('[文件] '):
        p = 摘取.file_path(store, body[5:], ct)
        return body + (f'（本机：{p}）' if p else '（本机未下载）')
    return body


def window(a):
    now = dt.datetime.now(BJ)
    parse = lambda s: dt.datetime.strptime(s, '%Y-%m-%d %H:%M').replace(tzinfo=BJ)  # noqa: E731
    until = parse(a.until) if getattr(a, 'until', None) else now
    since = parse(a.since) if getattr(a, 'since', None) else until - dt.timedelta(days=a.days)
    return int(since.timestamp()), int(until.timestamp())


def talkers_of(names, who):
    if not who:
        return None
    hit = pick(names, who)
    if not hit:
        sys.exit(f'没找到名字含「{who}」的联系人或群，先用 who 子命令查准名字')
    if len(hit) > 8:
        sys.exit(f'「{who}」对上 {len(hit)} 个会话，写得再具体些：' + '、'.join(names[u] for u in hit[:15]))
    return hit


def cmd_who(a, names):
    hit = pick(names, a.name)
    for u in hit[:50]:
        print(f"{names[u]}\t{'群' if u.endswith('@chatroom') else '私聊'}\t{u}")
    print(f'共 {len(hit)} 个' + ('（只列前 50 个）' if len(hit) > 50 else ''))


def cmd_search(a, names):
    since, until = window(a)
    store = 微信库.account()[1]
    words = a.words
    rows = sorted(scan(since, until, talkers_of(names, a.who)), key=lambda r: r[0])
    hits = [k for k, r in enumerate(rows) if all(w in r[5] or w in names.get(r[2], '') for w in words)]
    hits = hits[-a.limit:]
    by_chat, chats = {}, {}
    for k in hits:
        by_chat.setdefault(rows[k][1], []).append(k)
    for k, r in enumerate(rows):
        if r[1] in by_chat:
            chats.setdefault(r[1], []).append(k)
    for talker, ks in sorted(by_chat.items(), key=lambda kv: -rows[kv[1][-1]][0]):
        chat = chats[talker]
        print(f"### {'群' if talker.endswith('@chatroom') else '私聊'}：{names.get(talker, talker)}")
        shown = set()
        for k in ks:
            pos = chat.index(k)
            for j in chat[max(0, pos - a.context):pos + a.context + 1]:
                if j in shown:
                    continue
                shown.add(j)
                ct, _, sid, _, _, body = rows[j]
                mark = '▶ ' if j == k else '  '
                print(f'{mark}{when(ct)} {names.get(sid, sid)}：{with_path(store, ct, body)[:600]}')
        print()
    print(f"「{' '.join(words)}」{when(since)} 至 {when(until)} 命中 {len(hits)} 条" +
          ('（已截到最近的 --limit 条）' if len(hits) >= a.limit else '') + '。语音未参与搜索，要看语音用 chat 子命令。')


def cmd_chat(a, names):
    since, until = window(a)
    store = 微信库.account()[1]
    talkers = talkers_of(names, a.name)
    rows = sorted(scan(since, until, talkers))[-a.limit:]
    voices = {(t, ct, lid): None for ct, t, _, lid, _, body in rows if body == '[语音]'} if not a.no_voice else {}
    摘取.transcribe_voices(voices)
    for talker in talkers:
        msgs = [r for r in rows if r[1] == talker]
        if not msgs:
            continue
        print(f"### {'群' if talker.endswith('@chatroom') else '私聊'}：{names.get(talker, talker)}")
        for ct, t, sid, lid, lt, body in msgs:
            if body == '[语音]' and voices.get((t, ct, lid)):
                body = f'[语音转写] {voices[(t, ct, lid)]}'
            elif body == '[图片]' and a.img:
                body = 摘取.image_text(('img', t, ct, packed(t, ct, lid), sid), names.get(sid, sid))
            print(f'{when(ct)} {names.get(sid, sid)}：{with_path(store, ct, body)[:1500]}')
        print()
    print(f'{when(since)} 至 {when(until)} 共 {len(rows)} 条' + ('（已截到最近的 --limit 条）' if len(rows) >= a.limit else ''))


def packed(talker, ct, lid):
    """图片定位要 packed_info_data，scan 里不取（大），用到时单查。"""
    store = 微信库.account()[1]
    table = 'Msg_' + hashlib.md5(talker.encode()).hexdigest()
    for i in range(10):
        rel = f'message/message_{i}.db'
        if not (store / rel).exists():
            continue
        con = 微信库.connect(rel)
        try:
            if con.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone():
                row = con.execute(f'SELECT packed_info_data FROM "{table}" WHERE local_id=? AND create_time=?', (lid, ct)).fetchone()
                if row:
                    return row[0]
        finally:
            con.close()
    return None


def cmd_files(a, names):
    since, until = window(a)
    store = 微信库.account()[1]
    rows = [r for r in scan(since, until, talkers_of(names, a.who))
            if r[5].startswith('[文件] ') and all(w in r[5] for w in a.words)][-a.limit:]
    for ct, t, sid, _, _, body in sorted(rows, reverse=True):
        print(f"{when(ct)} {names.get(t, t)} · {names.get(sid, sid)}：{with_path(store, ct, body)}")
    print(f'共 {len(rows)} 个文件')


def main():
    if len(sys.argv) == 1:
        print(__doc__)
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('who')
    p.add_argument('name')
    p = sub.add_parser('search')
    p.add_argument('words', nargs='+')
    p.add_argument('--who')
    p.add_argument('--days', type=float, default=90)
    p.add_argument('--since')
    p.add_argument('--until')
    p.add_argument('--limit', type=int, default=40)
    p.add_argument('--context', type=int, default=0)
    p = sub.add_parser('chat')
    p.add_argument('name')
    p.add_argument('--days', type=float, default=3)
    p.add_argument('--since')
    p.add_argument('--until')
    p.add_argument('--limit', type=int, default=300)
    p.add_argument('--no-voice', action='store_true')
    p.add_argument('--img', action='store_true')
    p = sub.add_parser('files')
    p.add_argument('words', nargs='*')
    p.add_argument('--who')
    p.add_argument('--days', type=float, default=30)
    p.add_argument('--since')
    p.add_argument('--until')
    p.add_argument('--limit', type=int, default=40)
    a = ap.parse_args()
    names = contacts()
    {'who': cmd_who, 'search': cmd_search, 'chat': cmd_chat, 'files': cmd_files}[a.cmd](a, names)


if __name__ == '__main__':
    if not cfg.enabled('微信'):
        print('微信模块未启用（config.json 的 微信.启用）')
        sys.exit(0)
    main()

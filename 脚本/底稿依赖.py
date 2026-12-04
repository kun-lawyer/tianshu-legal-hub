"""底稿依赖：记下每份出稿依据了哪些文件，依据改过以后，把要跟着复查的稿找出来。纯脚本，只读卷宗。

  python 底稿依赖.py register <出的稿> --from <依据文件> [<依据文件> ...]   出稿后登记；同一份稿重出时覆盖旧登记
  python 底稿依赖.py check [<卷宗目录或稿件> ...]                           列出依据改过或不见了的稿；不给参数查全部
  python 底稿依赖.py ok <稿件> [说明]                                       已复查（改过或确认不用改），按依据现状重新登记

依据：稿里证据编号、页码、金额、事实认定、焦点口径所来自的文件，如最终证据目录、定稿质证意见、
答辩状或起诉状、鉴定意见、事实底稿。只改了一份依据的，只有登记了它的稿要复查，其他稿照常。
登记放 日志/底稿依赖.json。
"""
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

if sys.stdout:
    sys.stdout.reconfigure(encoding='utf-8')
ROOT = Path(__file__).resolve().parent.parent
REG = ROOT / '日志' / '底稿依赖.json'
BJ = dt.timezone(dt.timedelta(hours=8))


def now():
    return dt.datetime.now(BJ).isoformat(timespec='minutes')


def load():
    return json.loads(REG.read_text(encoding='utf-8')) if REG.exists() else {}


def save(reg):
    REG.parent.mkdir(parents=True, exist_ok=True)
    tmp = REG.with_suffix('.tmp')
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(REG)


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def stamp(paths):
    out = {}
    for p in paths:
        p = Path(p).resolve()
        if p.is_file():
            out[str(p)] = {'hash': digest(p), 'mtime': p.stat().st_mtime}
    return out


def register(doc, sources, note=''):
    doc = Path(doc).resolve()
    srcs = [Path(s).resolve() for s in sources if Path(s).resolve() != doc]
    missing = [str(s) for s in srcs if not s.is_file()]
    reg = load()
    reg[str(doc)] = {'at': now(), 'sources': stamp(srcs), 'note': note}
    save(reg)
    return len(reg[str(doc)]['sources']), missing


def stale_of(doc, info):
    """返回这份稿的依据变化：[(依据路径, '改过'|'不见了', 改动时间)]。"""
    out = []
    for src, s in info['sources'].items():
        p = Path(src)
        if not p.is_file():
            out.append((src, '不见了', ''))
        elif p.stat().st_mtime != s['mtime'] and digest(p) != s['hash']:
            out.append((src, '改过', dt.datetime.fromtimestamp(p.stat().st_mtime, BJ).strftime('%m-%d %H:%M')))
    return out


def check(scopes=None):
    """scopes 为卷宗目录或稿件路径；空则查全部。返回一行一条的说明。"""
    reg = load()
    roots = [Path(s).resolve() for s in scopes or []]
    lines = []
    for doc, info in reg.items():
        d = Path(doc)
        if not d.exists():
            continue
        if roots and not any(d == r or r in d.parents for r in roots):
            continue
        for src, what, at in stale_of(doc, info):
            tail = f'在 {at} 改过' if what == '改过' else '不见了（移走、改名或删了）'
            lines.append(f'《{d.name}》依据的《{Path(src).name}》{tail}，稿子登记于 {info["at"][5:16].replace("T", " ")}，'
                         f'需复查｜稿：{doc}')
    return lines


def main(args):
    if not args or args[0] not in ('register', 'check', 'ok'):
        print(__doc__)
        sys.exit(1)
    cmd, rest = args[0], args[1:]
    if cmd == 'register':
        if '--from' not in rest or rest.index('--from') != 1:
            print('用法：register <出的稿> --from <依据文件> ...')
            sys.exit(1)
        n, missing = register(rest[0], rest[2:])
        print(f'已登记《{Path(rest[0]).name}》，依据 {n} 份' + (f'；找不到、未登记：{"；".join(missing)}' if missing else ''))
    elif cmd == 'check':
        lines = check(rest)
        print('\n'.join(lines) if lines else '没有要复查的稿：登记过的依据都没改')
    else:
        reg = load()
        doc = str(Path(rest[0]).resolve()) if rest else ''
        if doc not in reg:
            print(f'没登记过：{doc}')
            sys.exit(1)
        n, _ = register(doc, list(reg[doc]['sources']), ' '.join(rest[1:]) or reg[doc].get('note', ''))
        print(f'已按依据现状重新登记《{Path(doc).name}》，依据 {n} 份')


if __name__ == '__main__':
    main(sys.argv[1:])

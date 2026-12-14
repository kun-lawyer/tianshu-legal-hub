"""本机台账：没有案件管理系统时，台账存在本机一个 SQLite 文件里。

只给 ledger.py 用：它在「台账.后端」为「本机」时把 call() 转到这里。路径与返回格式照 HTTP 台账：
  GET   /api/tables/<表>?limit=&offset=   → {"data": [...], "total": n}
  GET   /api/tables/<表>/<id>             → {"data": {...}}
  POST  /api/tables/<表>                  → {"data": {...}}，自动补 id、created_at、updated_at
  PATCH /api/tables/<表>/<id>             → {"data": {...}}
没有删除，与 ledger.py 的约定一致。
"""
import datetime as dt
import json
import sqlite3
import urllib.parse
import uuid
from pathlib import Path


class NotFound(Exception):
    pass


def _db(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # 面板和定时脚本会同时读写，开启 WAL 并等锁而不是报错
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.execute('PRAGMA busy_timeout=30000')
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('CREATE TABLE IF NOT EXISTS rows (seq INTEGER PRIMARY KEY AUTOINCREMENT, tbl TEXT NOT NULL, '
                'id TEXT NOT NULL, data TEXT NOT NULL, UNIQUE (tbl, id))')
    con.execute('CREATE INDEX IF NOT EXISTS idx_rows_tbl_seq ON rows (tbl, seq)')
    return con


def _get(con, tbl, rid):
    r = con.execute('SELECT data FROM rows WHERE tbl = ? AND id = ?', (tbl, str(rid))).fetchone()
    if not r:
        raise NotFound(f'{tbl} 里没有 {rid}')
    return json.loads(r[0])


def _do(con, method, tbl, rid, query, body, now):
    if method == 'GET' and rid is None:
        q = urllib.parse.parse_qs(query)
        limit, offset = int(q.get('limit', ['1000'])[0]), int(q.get('offset', ['0'])[0])
        total = con.execute('SELECT COUNT(*) FROM rows WHERE tbl = ?', (tbl,)).fetchone()[0]
        rows = [json.loads(r[0]) for r in con.execute(
            'SELECT data FROM rows WHERE tbl = ? ORDER BY seq LIMIT ? OFFSET ?', (tbl, limit, offset))]
        return {'data': rows, 'total': total}
    if method == 'GET':
        return {'data': _get(con, tbl, rid)}
    if method == 'POST' and rid is None:
        row = {**(body or {}), 'id': str(uuid.uuid4()), 'created_at': now, 'updated_at': now}
        con.execute('INSERT INTO rows (tbl, id, data) VALUES (?, ?, ?)', (tbl, row['id'], json.dumps(row, ensure_ascii=False)))
        return {'data': row}
    if method == 'PATCH' and rid is not None:
        row = {**_get(con, tbl, rid), **(body or {}), 'updated_at': now}
        con.execute('UPDATE rows SET data = ? WHERE tbl = ? AND id = ?', (json.dumps(row, ensure_ascii=False), tbl, str(rid)))
        return {'data': row}
    raise NotFound(f'本机台账不支持 {method}')


def call(path, method, url, body, tz):
    u = urllib.parse.urlsplit(url)
    parts = [urllib.parse.unquote(p) for p in u.path.strip('/').split('/')]
    if len(parts) not in (3, 4) or parts[:2] != ['api', 'tables']:
        raise NotFound(f'本机台账不支持 {method} {url}')
    now = dt.datetime.now(tz).strftime('%Y-%m-%d %H:%M:%S')
    con = _db(path)
    writing = method in ('POST', 'PATCH')
    try:
        if writing:
            con.execute('BEGIN IMMEDIATE')
        res = _do(con, method, parts[2], parts[3] if len(parts) == 4 else None, u.query, body, now)
        if writing:
            con.execute('COMMIT')
        return res
    except BaseException:
        if writing and con.in_transaction:
            con.execute('ROLLBACK')
        raise
    finally:
        con.close()

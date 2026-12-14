"""一句话或一份文件识别成台账记录：先出方案，本人在面板确认、改正后才写。

  python 录入识别.py text "下周三上午九点半区法院开庭，甲公司与乙公司买卖合同"
  python 录入识别.py file <文件路径>
只打印识别方案（JSON），不写台账。面板「+ 录入」调用 parse_text、parse_file 出方案，确认后调用 apply 写入。

纯规则识别，不调模型：
- 一句话：认日期（12月10日、下周三、明天）、时间（上午九点半、14:30）、事项类型（开庭、会见、提交材料……）、
  地点（某某法院、第三法庭）、案号；按案号或当事人字号对上台账里的案件。有钟点或开庭的建日程，其余建待办。
- 文件：docx、有文字层的 pdf、txt、md 直接读；图片和扫描件配了 MinerU 的先识别，没配只看文件名。
  认文书类型（传票、应诉通知书、判决书、起诉状……），读案号、法院、案由、当事人、我方、开庭时间和法庭、举证期限。
  对上台账案件的挂上去，对不上而读出案号的建议新建案件；文件复制进卷宗，不移动原文件、不覆盖同名文件。
上诉期限、举证期限等从送达日起算的期限不推算，文书上写明日期的才读。
"""
import datetime as dt
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

if sys.stdout:  # 面板用 pythonw 加载本模块时没有标准输出
    sys.stdout.reconfigure(encoding='utf-8')
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cfg  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ldg = load('ledger')  # 面板会换成它自己那份（出错抛异常而不是退出）
imp = load('导入文件夹')
summons = load('传票入库')
finder = load('找案件目录')
BJ = dt.timezone(dt.timedelta(hours=cfg.TZ_HOURS))
FOLDERS = cfg.ROOT / '日志' / '案件卷宗.json'
SCH_TYPES = ['开庭', '会见当事人', '法院沟通', '文书提交', '外出调查', '顾问会议', '其他']
ACTIONS = ['建日程', '建待办', '只登记案件']


def today():
    return dt.datetime.now(BJ).date()


# ===== 日期、时间 =====

CN = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
NUM = r'(?:\d{1,2}|[零〇一二两三四五六七八九十]{1,3})'
WEEK = {'一': 0, '二': 1, '三': 2, '四': 3, '五': 4, '六': 5, '日': 6, '天': 6, '1': 0, '2': 1, '3': 2, '4': 3, '5': 4,
        '6': 5, '7': 6}


def num(s):
    if s.isdigit():
        return int(s)
    if '十' not in s:
        return CN[s] if len(s) == 1 else int(''.join(str(CN[c]) for c in s))
    a, _, b = s.partition('十')
    return (CN[a] if a else 1) * 10 + (CN[b] if b else 0)


DATE_PATTERNS = [
    re.compile(r'(?P<y>20\d\d)\s*[年\-/.]\s*(?P<m>\d{1,2})\s*[月\-/.]\s*(?P<d>\d{1,2})\s*[日号]?'),
    re.compile(rf'(?P<m>{NUM})\s*月\s*(?P<d>{NUM})\s*[日号]?'),
    re.compile(r'(?<![\d.])(?P<m>1[0-2]|0?[1-9])[/.](?P<d>3[01]|[12]\d|0?[1-9])(?![\d点时:：分])'),
    re.compile(r'(?P<rel>今天|今日|明天|明日|后天|大后天)'),
    re.compile(r'(?P<wk>下下|下个?|本|这个?)?\s*(?:周|星期|礼拜)(?P<wd>[一二三四五六日天1-7])'),
    re.compile(rf'(?<![\d月第])(?P<d>{NUM})\s*号(?!\s*(?:法庭|审判庭|仲裁庭|楼|栋|幢|室|院|门|窗|口|机|线|路|巷|弄|街|道|码|段|区|号))'),
]
NOT_TIME = re.compile(r'^\s*(?:小?时|分钟|钟头|[一-鿿]{0,2}(?:意见|要求|问题|建议|理由|说明|事项|注意|补充|提示|看法|想法|'
                      r'原则|区别|变化|影响|内容|结论|情况|事实|焦点|疑问|风险|错误|缺陷|不足|优势|重点|要点|难点|特点|思路|方面))')
TIME = re.compile(rf'(?P<p>上午|早上|中午|下午|晚上|傍晚)?\s*(?P<h>{NUM})\s*(?:[:：]\s*(?P<mm>\d{{2}})|[点时]\s*'
                  rf'(?P<frac>半|一刻|三刻|(?P<mi>{NUM})\s*分?)?)')


def find_date(s):
    """返回 (日期, 匹配到的原文)；没有日期返回 (None, '')。没写年份的，已过一周以上的算明年。"""
    t = today()
    for pat in DATE_PATTERNS:
        m = pat.search(s)
        if not m:
            continue
        g = m.groupdict()
        try:
            if g.get('rel'):
                d = t + dt.timedelta(days={'今天': 0, '今日': 0, '明天': 1, '明日': 1, '后天': 2, '大后天': 3}[g['rel']])
            elif g.get('wd'):
                monday = t - dt.timedelta(days=t.weekday())
                shift = {'下下': 2, '下': 1, '下个': 1}.get(g.get('wk') or '', 0)
                d = monday + dt.timedelta(weeks=shift, days=WEEK[g['wd']])
                if not g.get('wk') and d < t:
                    d += dt.timedelta(weeks=1)
            elif g.get('y'):
                d = dt.date(int(g['y']), int(g['m']), int(g['d']))
            elif g.get('m') is None:
                day = num(g['d'])
                y, mth, d = t.year, t.month, None
                for _ in range(13):
                    try:
                        cand = dt.date(y, mth, day)
                        if cand >= t:
                            d = cand
                            break
                    except ValueError:
                        pass
                    mth = mth % 12 + 1
                    y += mth == 1
                if d is None:
                    continue
            else:
                mth, day = num(g['m']), num(g['d'])
                try:
                    d = dt.date(t.year, mth, day)
                except ValueError:
                    d = dt.date(t.year + 1, mth, day)
                if d < t - dt.timedelta(days=7):
                    d = dt.date(t.year + 1, mth, day)
        except (ValueError, KeyError):
            continue
        return d, m.group(0)
    return None, ''


def find_time(s):
    for m in TIME.finditer(s):
        if not m['p'] and not m['mm'] and not m['frac'] and NOT_TIME.match(s[m.end():]):
            continue
        try:
            h = num(m['h'])
            mi = int(m['mm']) if m['mm'] else {'半': 30, '一刻': 15, '三刻': 45}.get(m['frac'] or '', None)
            if mi is None:
                mi = num(m['mi']) if m['mi'] else 0
        except (KeyError, ValueError):
            continue
        p = m['p'] or ''
        if p in ('下午', '晚上', '傍晚') and h < 12 or p == '中午' and h < 3:
            h += 12
        elif not p and 1 <= h <= 6:
            h += 12  # 「两点开庭」说的是下午
        if h < 24 and mi < 60:
            return f'{h:02d}:{mi:02d}', m.group(0)
    return '', ''


# ===== 一句话 =====

KINDS = [  # (关键词, 日程类型)
    (r'开庭|庭审|出庭|听证|宣判', '开庭'),
    (r'调解', '法院沟通'),
    (r'法官|书记员|立案庭|阅卷|法院沟通', '法院沟通'),
    (r'会见|见面|约见|来所|面谈|见客户|拜访|接待', '会见当事人'),
    (r'调查|取证|勘验|现场', '外出调查'),
    (r'顾问|例会', '顾问会议'),
    (r'提交|递交|邮寄|寄出|交.{0,6}材料|举证', '文书提交'),
    (r'开会|会议|讲课|培训|活动', '其他'),
]
TODO = re.compile(r'前|之前|以前|截止|到期|期限|要|需要|准备|写|起草|修改|回复|提醒|记得|别忘')
LOC = re.compile(r'[一-鿿]{1,20}?(?:人民法院|中级法院|中院|法院|仲裁委员会|仲裁委|检察院|公安局|派出所)|中院|'
                 r'第?[一二三四五六七八九十\d]{1,3}\s*(?:法庭|审判庭|仲裁庭)')
TITLE_LEAD = re.compile(r'^(之?前|以前|记得|别忘了?|需要|要|得)+')
PARTIES = re.compile(r'([一-鿿A-Za-z]{2,20})\s*(?:诉|与|vs|VS|Vs)\s*([一-鿿A-Za-z]{2,40})')
# 对方字号后面接的案由、事项词，截掉
TRAIL = re.compile(r'(买卖|借款|借贷|租赁|劳动|建设|工程|施工|承揽|服务|股权|合同|纠纷|一案|案件|案|开庭|庭审|调解|宣判|'
                   r'的|要|需|准备|提交|材料|在|于)')
LEAD = re.compile(r'^(去|到|在|和|跟|给|约|帮|把)+')


def parties_in(text):
    """「甲公司诉乙公司借款纠纷」→ (甲公司, 乙公司, 借款纠纷)。"""
    for clause in re.split(r'[，,。；;\s]+', text):
        m = PARTIES.search(clause)
        if m:
            left, right = LEAD.sub('', m[1]), TRAIL.split(m[2])[0]
            cause = re.match(r'([一-鿿]{0,10}?(?:纠纷|争议))', m[2][len(right):])
            if len(left) >= 2 and len(right) >= 2:
                return left, right, cause[1] if cause else ''
    return None


def match_strict(case_no, text):
    """读出了案号却对不上台账的，是新案子，不再按当事人字号硬凑（同一委托人常有好几个案子）。"""
    if case_no:
        # 按案号连已结案的一起对：已结案件又收到文书（如判决书）不该再建一个
        c, how = summons.match_case(ldg.get_all('cases'), case_no, '')
        return (c, how) if c else (None, '')
    return summons.match_case(cases_open(), '', text)


def cases_open():
    return [c for c in ldg.get_all('cases') if c.get('status') != '已结案']


def parse_text(s):
    s = re.sub(r'\s+', ' ', (s or '').strip())
    if not s:
        raise ValueError('先写一句话')
    rest = s
    date, dtxt = find_date(rest)
    rest = rest.replace(dtxt, ' ', 1) if dtxt else rest
    time_, ttxt = find_time(rest)
    rest = rest.replace(ttxt, ' ', 1) if ttxt else rest
    kind = next((k for pat, k in KINDS if re.search(pat, s)), '其他')
    locs = [m.group(0) for m in LOC.finditer(rest)]
    case_no = (imp.CASE_NO.search(s) or [''])[0]
    case, how = match_strict(case_no, s)
    notes = []
    if time_ or kind == '开庭' or (date and not TODO.search(s)):
        action = '建日程'
    else:
        action = '建待办'
    if not date:
        notes.append('没读出日期' + ('，待办不设截止日' if action == '建待办' else '，请填上'))
    if action == '建日程' and not time_ and kind != '开庭':
        notes.append('没读出钟点')
    title = rest
    for x in locs + ([case_no] if case_no else []):
        title = title.replace(x, ' ')
    title = re.sub(r'^[\s，,。；;在于到去、]+|[\s，,。；;、]+$', '', re.sub(r'\s+', ' ', title))
    title = TITLE_LEAD.sub('', title)
    locs = [LEAD.sub('', x) for x in locs]
    new = {}
    stripped = rest
    for x in locs:
        stripped = stripped.replace(x, ' ')
    pm = parties_in(stripped)
    if not case and (case_no or pm):
        new = {'case_name': summons.standard_name(f'{pm[0]}与{pm[1]}', '') + pm[2] if pm else '', 'court_case_no': case_no,
               'court_name': next((x for x in locs if re.search('法院|中院|仲裁', x)), '')}
    if kind == '开庭' and (case or new.get('case_name')):
        title = case['case_name'] if case else new['case_name']
    return {
        'source': 'text', 'raw': s, 'file': '', 'doc': '', 'action': action,
        'title': title[:60] or s[:60], 'date': date.isoformat() if date else '', 'time': time_, 'type': kind,
        'location': ' · '.join(dict.fromkeys(locs)), 'case_id': case['id'] if case else '',
        'case_name': case['case_name'] if case else new.get('case_name', ''), 'how': how,
        'create': '是' if not case and kind == '开庭' and new.get('case_name') else '否', 'new': new,
        'evidence_deadline': '', 'folder': '', 'folders': [], 'notes': notes}


# ===== 文件 =====

def file_text(p):
    ext = p.suffix.lower()
    text = ''
    try:
        if ext == '.docx':
            import docx
            d = docx.Document(p)
            # 要素式起诉状、答辩状的当事人信息在表格里
            text = '\n'.join([x.text for x in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
        elif ext == '.pdf':
            import pymupdf as fitz
            with fitz.open(p) as d:
                # 法院送达的常是起诉状、传票、举证通知合成一份，传票在后面几页
                text = '\n'.join(d[i].get_text() for i in range(min(d.page_count, 40)))
        elif ext in ('.txt', '.md'):
            text = p.read_text(encoding='utf-8', errors='ignore')
    except Exception:  # noqa: BLE001
        text = ''
    ocr = False
    if len(text.strip()) < 50 and ext in ('.pdf', '.jpg', '.jpeg', '.png'):
        text, ocr = summons.ocr_text(p), True
    return text, ocr


def by_filename(name):
    """传票扫描件常按「12.10-9:30甲公司与乙公司」命名：返回 (日期, 时间, 简称)。"""
    m = summons.NAME.match(Path(name).stem)
    if not m:
        return None
    try:
        d = dt.date(today().year, int(m[1]), int(m[2]))
    except ValueError:
        return None
    if d < today() - dt.timedelta(days=200):
        d = d.replace(year=d.year + 1)
    t = f'{int(m[3]):02d}:{m[4] or "00"}' if m[3] else ''
    return d, t, re.sub(r'\s*\(\d+\)$', '', m[5]).strip(' （）()-_')


EVIDENCE = re.compile(r'举证期限[^。\n]{0,30}?(20\d\d\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)')
ROOM = re.compile(r'第?[一二三四五六七八九十\d]{1,3}\s*(?:法庭|审判庭|仲裁庭)')


LABELED_NO = re.compile(r'案\s*号[\s:：]{0,4}(' + imp.CASE_NO.pattern + ')')
COURT_BAD = re.compile(r'向|需|时|应|请|至|的|由|在')


def pick_no(text, name):
    """法院送达的合并扫描件里常有好几个案号：标了「案号」的优先，再取开头的，再取文件名里的。"""
    for m in [LABELED_NO.search(text[:20000]), imp.CASE_NO.search(text[:1500]), imp.CASE_NO.search(name)]:
        if m:
            return re.sub(r'\s', '', m.group(1) if m.re is LABELED_NO else m.group(0))
    return ''


def court_of(head, text):
    """文书抬头的法院；起诉状这类没有抬头的取「此致」后面的。正文里「需向人民法院」这类不算。"""
    top = summons.COURT.search(head[:200])
    to = re.search(r'此致\s*([一-鿿]{2,20}(?:人民法院|仲裁委员会))', text)
    cands = [top.group(0) if top else '', to[1] if to else '', *(x.group(0) for x in summons.COURT.finditer(text[:20000]))]
    return next((c for c in cands if c and not COURT_BAD.search(c)), '')


def folders_for(case, case_no, words):
    """卷宗候选：登记过的在前，再按案号、当事人字号找。"""
    out = []
    if case:
        try:
            saved = json.loads(FOLDERS.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = {}
        if saved.get(case['id']) and Path(saved[case['id']]).is_dir():
            out.append(saved[case['id']])
    ws = [w for w in [case_no, *words] if w]
    for score, path, _ in finder.search(ws)[:5] if ws else []:
        if score >= 20 or case_no and score >= 80:
            out.append(path)
    return list(dict.fromkeys(out))


def parse_file(p, display_name=''):
    p = Path(p)
    name = display_name or p.name
    text, ocr = file_text(p)
    notes = []
    if not text.strip():
        notes.append('文件里读不出文字' + ('（OCR 也没读出）' if ocr else '') + '，只按文件名识别；扫描件要在 config.json 配 工具.mineru_convert')
    head = re.sub(r'[ 　]+', '', text[:600])
    tm = imp.zb.TITLE.search(head)
    dm = imp.DOC.search(name)
    doc = tm.group(0) if tm else dm.group(0) if dm else next(
        (k for k in ('起诉状', '答辩状', '上诉状', '仲裁申请书', '代理词', '证据目录') if k in head[:100]), '')
    case_no = pick_no(text, name)
    court = court_of(head, text)
    cause = (summons.CAUSE.search(text[:20000]) or [None, ''])[1]
    roles, ours = [], ''
    lawyers = [n for n in [cfg.ME, *cfg.COLLEAGUES] if n]
    last = None
    for line in text[:6000].split('\n'):
        m = imp.PARTY.match(line)
        if m and not imp.NOT_NAME.match(m[2]):
            last = (m[1], re.sub(r'公$', '公司', m[2]))
            roles.append(last)
        elif last and imp.AGENT_LINE.search(line) and any(n in line for n in lawyers):
            ours = ours or last[1]
    if not ours and '传票' in doc:
        # 被传唤人就是本方；表格版式常读串行，读不像名称的不用，改看文件名「传票（某某公司）」
        s = summons.SUMMONED.search(text[:3000])
        fn = re.search(r'传票[（(](.+)[）)]', Path(name).stem)
        for v in [s[1].strip() if s else '', fn[1] if fn else '']:
            if re.fullmatch(r'[一-鿿A-Za-z（）()·]{2,40}', v) and not re.search(r'必须|应到|处所|时间', v):
                ours = v
                break
    plaintiffs = [n for r, n in roles if r in imp.PLAINTIFF]
    defendants = [n for r, n in roles if r in imp.DEFENDANT]
    if not ours and len(roles) >= 2:
        # 顾问单位名称、别名对得上的一方是我方
        ours = next((n for _, n in roles if any(a and len(a) >= 2 and a in n for a in summons.ALIASES)), '')
    # 法院送达来的起诉状（同一份里有应诉通知、传票）是对方起诉，我方是被告
    served = bool(re.search(r'应诉通知|传票|举证通知|送达', name + text[:20000].replace(' ', '')))
    if not ours and doc in ('起诉状', '上诉状', '仲裁申请书'):
        ours = (defendants or [''])[0] if served else (plaintiffs or [''])[0]
    if not ours and doc == '答辩状' and defendants:
        ours = defendants[0]
    other = defendants if ours in plaintiffs else plaintiffs if ours in defendants else []
    opponent = next((n for n in other if n != ours), '')
    if not cause:
        cause = imp.cause_of([text], [name, text[:1500]], plaintiffs + defendants)

    # 开庭：传票、开庭通知读开庭日期时间和法庭；文件名「12.10-9:30某某」也认
    trial = imp.trial_of(text) if text else None
    byname = by_filename(name)
    date, time_ = (trial[0].isoformat(), trial[1]) if trial else ((byname[0].isoformat(), byname[1]) if byname else ('', ''))
    room = (ROOM.search(text) or [''])[0]
    ev = EVIDENCE.search(text)
    evidence = ''
    if ev:
        d, _ = find_date(ev[1])
        evidence = d.isoformat() if d else ''

    words = [imp.short(x) for x in (ours, opponent) if x]
    if not words and byname:
        words = [w for w in re.split(r'诉|与|vs|VS|Vs', byname[2]) if w]
    # 对方字号区分度高，放前面；只认得出我方时同一委托人的几个案子会并列，宁可不认
    case, how = match_strict(case_no, ' '.join([imp.short(opponent)] if opponent else words))
    std = f'{imp.short(ours)}与{imp.short(opponent)}{cause}' if ours and opponent else \
        f'{imp.short(plaintiffs[0])}与{imp.short(defendants[0])}{cause}' if plaintiffs and defendants else ''
    if date and date >= today().isoformat():
        action = '建日程'
        title = case['case_name'] if case else (std or Path(name).stem)
    else:
        action, title = '只登记案件', case['case_name'] if case else (std or Path(name).stem)
        if date:
            notes.append(f'读到的开庭日期 {date} 已过，不建日程')
            date, time_ = '', ''
    if doc in ('判决书', '裁定书', '民事判决书', '民事裁定书') or '判决书' in doc or '裁定书' in doc:
        notes.append('上诉、申请再审期限从送达之日起算，按实际收到日期自行登记，这里不推算')
    if not case and not std and case_no:
        notes.append('没读出对方当事人：新建案件前请在「关联案件」写上案件名称（我方简称与对方简称XX纠纷）')
    folders = folders_for(case, case_no, words)
    new = {} if case else {'case_name': std, 'court_case_no': case_no, 'court_name': court, 'client_name': ours,
                           'opponent_name': opponent, 'cause': cause, 'case_procedure': imp.procedure(case_no, court)}
    if not case and not folders and std and cfg.path('目录.单次案件'):
        folders = [str(cfg.path('目录.单次案件') / re.sub(r'[\\/:*?"<>|]', '', std))]
        notes.append('没找到卷宗，建议新建单次案件文件夹（写入时才建）')
    return {
        'source': 'file', 'raw': name, 'file': str(p), 'doc': doc, 'action': action, 'title': title[:60],
        'date': date, 'time': time_, 'type': '开庭' if action == '建日程' else '其他',
        'location': ' · '.join(x for x in (court, room) if x), 'case_id': case['id'] if case else '',
        'case_name': case['case_name'] if case else new.get('case_name', ''), 'how': how,
        'create': '是' if not case and (case_no or std) else '否', 'new': new, 'evidence_deadline': evidence,
        'folder': folders[0] if folders else '', 'folders': folders, 'notes': notes,
        'read': {'案号': case_no, '法院': court, '案由': cause, '我方': ours, '对方': opponent,
                 '当事人': '、'.join(dict.fromkeys(plaintiffs + defendants))}}


# ===== 写入 =====

def under_roots(p):
    p = Path(p).resolve()
    return any(p == r.resolve() or r.resolve() in p.parents for r in cfg.paths('资料根目录'))


def _sha256(p):
    import hashlib
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def copy_in(src, folder, name):
    folder = Path(folder)
    if not under_roots(folder):
        raise ValueError('卷宗目录须在 config.json 的资料根目录下')
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', Path(str(name or Path(src).name)).name).strip(' .')
    if not clean or clean in ('.', '..'):
        raise ValueError('文件名无效')
    folder.mkdir(parents=True, exist_ok=True)
    dst = (folder / clean).resolve()
    if dst.parent != folder.resolve():
        raise ValueError('文件名不能包含路径')
    if dst.exists():
        if dst.stat().st_size == Path(src).stat().st_size and _sha256(dst) == _sha256(src):
            return dst, False
        stem, n = dst.stem, 2
        while dst.exists():
            dst = folder / f'{stem}（{n}）{dst.suffix}'
            n += 1
    shutil.copy2(src, dst)
    return dst, True


def register(case_id, folder):
    try:
        saved = json.loads(FOLDERS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        saved = {}
    if saved.get(case_id) != folder:
        saved[case_id] = folder
        FOLDERS.parent.mkdir(exist_ok=True)
        tmp = FOLDERS.with_suffix('.tmp')
        tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding='utf-8')
        tmp.replace(FOLDERS)


def apply(b):
    """按面板确认后的方案写台账、归档文件。返回做了什么。"""
    done = []
    action = b.get('action') or '建待办'
    if action not in ACTIONS:
        raise ValueError('识别为哪类没选对')
    date, time_ = (b.get('date') or '').strip(), (b.get('time') or '').strip()
    if date and not ldg.DATE.match(date):
        raise ValueError('日期须为 YYYY-MM-DD')
    if action == '建日程' and not date:
        raise ValueError('日程要有日期')

    # 关联案件：选了台账里的案件就用它；写了新名称且选了新建案件的才新建
    name = (b.get('case_name') or '').strip()
    cases = ldg.get_all('cases')
    case = next((c for c in cases if c['id'] == b.get('case_id') and c.get('case_name') == name), None) \
        or next((c for c in cases if name and c.get('case_name') == name), None)
    new = {k: (b.get(k) or '').strip() for k in ('court_case_no', 'court_name', 'client_name', 'opponent_name', 'cause')}
    if not case and name and b.get('create') == '是':
        if why := ldg.name_problem(name):
            raise ValueError(f'案件名称「{name}」不合规范：{why}。{ldg.NAME_HINT}')
        data = {'case_name': name, **{k: v for k, v in new.items() if v},
                'case_procedure': imp.procedure(new['court_case_no'], new['court_name']),
                'case_type': imp.case_type(new['court_case_no'], new['court_name']),
                'status': '庭审阶段' if action == '建日程' and b.get('type') == '开庭' else '已立案' if new['court_case_no'] else '待接案',
                'description': '面板录入新建，' + (f"据文件「{b.get('raw')}」" if b.get('source') == 'file' else f"据一句话：{b.get('raw')}")}
        case = ldg.add_case({k: v for k, v in data.items() if v})
        done.append(f"新建案件 {case.get('case_number', '')} {name}")
    elif case:
        # 已有案件只补空着的格子
        fill = {k: v for k, v in new.items() if v and not case.get(k)}
        if fill:
            ldg.call('PATCH', f"/api/tables/cases/{case['id']}", fill)
            ldg.log(case, '面板录入补全：' + '；'.join(f'{k}={v}' for k, v in fill.items()))
            done.append('补全案件信息：' + '、'.join(fill))
    elif name:
        raise ValueError(f'台账里没有「{name}」这个案件：从下拉里选，或把「新建案件」选为是')
    elif b.get('create') == '是':
        raise ValueError('新建案件要在「关联案件」写上案件名称，如：我方简称与对方简称XX纠纷')

    ev = (b.get('evidence_deadline') or '').strip()
    if ev and case and ldg.DATE.match(ev) and case.get('evidence_deadline') != ev:
        ldg.call('PATCH', f"/api/tables/cases/{case['id']}", {'evidence_deadline': ev})
        ldg.log(case, f'面板录入：举证期限 {case.get("evidence_deadline") or "空"} → {ev}')
        done.append(f'举证期限 {ev}')

    title = (b.get('title') or '').strip() or (case['case_name'] if case else '')
    if case and action == '建日程' and b.get('type') == '开庭':
        title = case['case_name']  # 开庭日程标题统一用案件名称，面板据此并进案件卡
    desc = '[面板录入] ' + (f"据文件「{b.get('raw')}」" if b.get('source') == 'file' else f"原话：{b.get('raw') or ''}")
    if (b.get('description') or '').strip():
        desc += '\n' + b['description'].strip()
    if action == '建日程':
        stype = b.get('type') if b.get('type') in SCH_TYPES else '其他'
        sched = {'title': title, 'schedule_date': date, 'schedule_time': time_, 'schedule_type': stype,
                 'location': (b.get('location') or '').strip(), 'description': desc}
        if case:
            sched.update(case_id=case['id'], case_name=case['case_name'])
        dup = ldg.existing_schedule(sched)
        if dup:
            done.append(f"已有同一日程，未重复建：{dup['schedule_date']} {dup.get('schedule_time') or ''} {dup['title']}")
        else:
            ldg.call('POST', '/api/tables/schedules', {'assigned_to': ldg.CRED['username'], **sched})
            done.append(f'建日程 {date} {time_} {stype}：{title}')
        if case and stype == '开庭' and date >= today().isoformat():
            cur = case.get('trial_date') or ''
            if not cur or cur < today().isoformat() or date < cur:
                ldg.call('PATCH', f"/api/tables/cases/{case['id']}", {'trial_date': date, 'trial_time': time_})
                ldg.log(case, f"面板录入更新开庭：{cur or '空'} → {date} {time_}")
                done.append('案件开庭日已更新')
    elif action == '建待办':
        if not title:
            raise ValueError('待办要写事项')
        data = {'title': title, 'due_date': date, 'description': desc}
        if case:
            data.update(case_id=case['id'], case_name=case['case_name'])
            # 总任务按「案子简称」归组：案件名称去掉案由
            key = case['case_name'].replace(case.get('cause') or '\0', '') or case['case_name']
            ldg.add_sub(data, key[:20])
        else:
            ldg.call('POST', '/api/tables/tasks', {'status': '待处理', 'priority': '中', 'task_type': '其他',
                                                   'assigned_to': ldg.CRED['username'], **data})
        done.append(f"建待办{('（截止 ' + date + '）') if date else ''}：{title}")

    src, folder = b.get('file') or '', (b.get('folder') or '').strip()
    if src and folder:
        dst, copied = copy_in(src, folder, b.get('raw') or Path(src).name)
        done.append(('文件已放进卷宗：' if copied else '卷宗里已有同一文件：') + str(dst))
        if case:
            register(case['id'], folder)
    elif src:
        done.append('文件没指定卷宗，未归档')
    return {'ok': True, 'done': done, 'case': case['case_name'] if case else ''}


if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in ('text', 'file'):
        print(__doc__)
        sys.exit(0 if len(sys.argv) < 2 else 1)
    res = parse_text(' '.join(sys.argv[2:])) if sys.argv[1] == 'text' else parse_file(sys.argv[2])
    print(json.dumps(res, ensure_ascii=False, indent=1))

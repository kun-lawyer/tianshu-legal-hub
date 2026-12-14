"""把本机已有的案件文件夹导入台账：先扫描出预览表，本人勾选、改正后再写入。

用法：
  python 导入文件夹.py 扫描 [根目录 ...]   不写根目录时扫 config 的资料根目录、单次案件、顾问单位。
                                          只读文件夹，输出仓库根目录的 案件导入预览.xlsx
  python 导入文件夹.py 写入 [预览表]       把「导入」为「是」的行建进台账（有开庭的同时建日程），
                                          并登记到 日志/案件卷宗.json；已登记的文件夹、台账已有的案号不重复建

认案件文件夹：目录名像案件（含「诉」「纠纷」或案号），或目录里有起诉状、判决书、传票这类文书。
几个子目录各像一个案件的，当分类目录往下找；子目录都叫一审、证据、开庭这类的，整个当一个案件。
读文书（docx、有文字层的 pdf、同名的 OCR 结果 md）取案号、法院、当事人、案由、下次开庭；
在办与否照 在办判断.py 的规则初判。没有文字层的扫描件只看文件名，读不出的格子留空由本人补。
"""
import datetime as dt
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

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


zb = load('在办判断')
OUT = cfg.ROOT / '案件导入预览.xlsx'
FOLDERS = cfg.ROOT / '日志' / '案件卷宗.json'
BJ = dt.timezone(dt.timedelta(hours=cfg.TZ_HOURS))
TODAY = dt.datetime.now(BJ).date()

DOC = re.compile(r'起诉状|答辩状|上诉状|反诉状|再审申请|仲裁申请|判决书|裁定书|调解书|裁决书|传票|应诉通知|举证通知|'
                 r'受理(案件)?通知|开庭通知|出庭通知|代理词|质证意见|证据目录|执行申请|强制执行申请')
# 案号的类型字里须有民刑行执赔破仲诉监保之一，免得把信访、发文字号当案号
CASE_NO = re.compile(r'[（(〔\[]\s*(20\d\d)\s*[）)〕\]]\s*[一-鿿]{1,2}\s*\d{0,4}\s*[一-鿿]{0,3}[民刑行执赔破仲诉监保]'
                     r'[一-鿿]{0,3}\s*\d+\s*号')
CASE_DIR = re.compile(r'纠纷|一案|(?<![起上申应被投告胜败])诉(?![讼状求请前辩])')
STAGE = re.compile(r'一审|二审|再审|重审|发回|执行|证据|庭审|开庭|立案|起诉|上诉|答辩|仲裁|材料|文书|卷宗|判决|裁定|调解|保全|'
                   r'鉴定|评估|往来|沟通|函件|草稿|定稿|送达|委托|手续|附件|图片|照片|扫描|收费|发票|笔录|代理|对方|原告|被告|'
                   r'申请|法院|过程|证人|质证|合同|录音|视频|聊天|备忘|案情|检索|类案')
# 类案、法规这类参考材料里的判决会被误读成本案；非诉事务不是案件
SKIP_DIR = re.compile(r'^[_.~$]|回收站|备份|bak$|类案|检索|参考|案例|法规|学习|非诉', re.I)
MAX_DEPTH = 6
COURT = re.compile(r'[一-鿿]{2,20}(?:人民法院|仲裁委员会)')
PARTY = re.compile(r'^\s*(原审原告|原审被告|再审申请人|被申请人|申请执行人|被执行人|被上诉人|上诉人|申请人|原告|被告|第三人)'
                   r'(?:[（(][^）)\n]{0,12}[）)])?[ \t　]*[：:][ \t　]*([^，,。；;（(\s]{2,40})', re.M)
NOT_NAME = re.compile(r'^(姓名|名称|住所|住址|法定代表人|负责人|性别|民族|身份证)')
PLAINTIFF = {'原告', '上诉人', '申请人', '申请执行人', '再审申请人', '原审原告'}
DEFENDANT = {'被告', '被上诉人', '被申请人', '被执行人', '原审被告'}
AGENT_LINE = re.compile(r'委托(诉讼)?代理人')
SUMMONED = re.compile(r'被传唤人\s*[：:|]?\s*([^\s|，,。<]{2,40})')
CAUSE = re.compile(r'案\s*由[^一-鿿]{0,30}?([一-鿿]{2,15}(?:纠纷|争议))')
TRIAL_CUE = re.compile(r'开庭|应到|到庭|出庭|传唤')
CLOCK = re.compile(r'^\D{0,6}?(上午|下午)?\s*(\d{1,2})\s*[时:：点]\s*(\d{1,2})?')
OURS_PLAINTIFF = re.compile(r'起诉状|上诉状|仲裁申请|再审申请|执行申请')
OURS_DEFENDANT = re.compile(r'答辩状')

HEAD = ['导入', '在办初判', '案件名称', '案号', '法院', '我方', '对方', '案由', '程序', '状态', '开庭日期', '开庭时间',
        '初判依据', '台账已有', '文件夹']


# ===== 认案件文件夹 =====

def subdirs(d):
    try:
        return [x for x in sorted(d.iterdir()) if x.is_dir() and not SKIP_DIR.search(x.name)]
    except OSError:
        return []


def doc_name(name):
    return bool(DOC.search(name) or CASE_NO.search(name))


_sig = {}


def has_signal(d):
    """目录名像案件，或目录里（含子目录）有诉讼文书。"""
    if d not in _sig:
        hit = bool(CASE_DIR.search(d.name) or CASE_NO.search(d.name))
        n = 0
        for root, dirs, files in os.walk(d) if not hit else ():
            dirs[:] = [x for x in dirs if not SKIP_DIR.search(x)]
            n += len(files)
            if any(doc_name(f) for f in files):
                hit = True
                break
            if n > 5000:
                break
        _sig[d] = hit
    return _sig[d]


def direct_signal(d):
    try:
        return any(f.is_file() and doc_name(f.name) for f in d.iterdir())
    except OSError:
        return False


def is_stage(name):
    """一审、证据、第三次开庭（11.16）、2.鉴定相关这类案件内部的子目录；只剩数字日期的（11.1）也算。"""
    core = re.sub(r'[（(][^）)]*[）)]|[\d\s.、．_\-]+', '', name)
    if not core:
        return True
    return len(core) <= 10 and bool(STAGE.search(core)) and not CASE_DIR.search(core) and not core.endswith('案')


def find_cases(d, depth=0, out=None):
    out = [] if out is None else out
    sig = [x for x in subdirs(d) if has_signal(x)]
    others = [x for x in sig if not is_stage(x.name)]
    if depth > 0:
        # 下面有两个以上非阶段名的、各带诉讼文书的子目录，多半是分类目录，各子目录各是一案
        if (CASE_DIR.search(d.name) or CASE_NO.search(d.name)) and len(others) < 2 \
                or not others and (sig or direct_signal(d)) \
                or len(others) == 1 and direct_signal(d) \
                or depth >= MAX_DEPTH and (sig or direct_signal(d)):
            out.append(d)
            return out
    for x in sig:
        find_cases(x, depth + 1, out)
    return out


# ===== 读一个案件文件夹 =====

def files_of(folder):
    files, md_of = [], {}
    for root, dirs, names in os.walk(folder):
        dirs[:] = [x for x in dirs if not SKIP_DIR.search(x)]
        for n in names:
            p = Path(root) / n
            if n.startswith('~$'):
                continue
            if p.suffix.lower() == '.md':
                md_of[p.stem] = p
            files.append(p)
    return files, md_of


def mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def trial_of(text):
    """文书里将来的开庭日期和时间：日期前 40 字内有开庭、应到、出庭这类词才算。"""
    best = None
    for pos, d in zb.dates_in(text):
        if d < TODAY or not TRIAL_CUE.search(text[max(0, pos - 40):pos]):
            continue
        m = re.search(r'日', text[pos:pos + 14])
        tail = text[pos + (m.end() if m else 0):pos + 40]
        c = CLOCK.search(tail)
        t = ''
        if c:
            h = int(c[2]) + (12 if c[1] == '下午' and int(c[2]) < 12 else 0)
            if h < 24:
                t = f'{h:02d}:{int(c[3] or 0):02d}'
        if not best or d < best[0]:
            best = (d, t)
    return best


def procedure(no, court):
    m = re.search(r'\d\s*([民刑行])?\s*([初终申再监执])', no or '')
    if '仲裁' in (court or ''):
        return '仲裁'
    if not m:
        return ''
    return {'初': '一审', '终': '二审', '申': '再审', '再': '再审', '监': '再审', '执': '执行'}[m[2]]


def case_type(no, court):
    if '仲裁' in (court or ''):
        return '仲裁案件'
    m = re.search(r'\d\s*([民刑行])', no or '')
    return {'刑': '刑事案件', '行': '行政案件'}.get(m[1] if m else '', '民商事案件')


def cause_of(texts, names, parties):
    for t in texts:
        m = CAUSE.search(t[:3000])
        if m:
            return m[1]
    for s in names:
        for p in parties:
            s = s.replace(p, ' ').replace(short(p), ' ')
        s = re.sub(r'你单位|你方|贵司|本院|已受理|原告|被告|上诉人|申请人|诉|与|及|等|一案|你', ' ', s)
        m = re.search(r'([一-鿿]{2,12}?(?:纠纷|争议))', s)
        if m:
            return m[1]
    return ''


def short(name):
    return re.sub(r'(股份)?有限(责任)?公司$', '', name)


def bigrams(s):
    s = re.sub(r'[^一-鿿]', '', s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def unit_party(folder, parties):
    """顾问单位目录下的案件，当事人里与单位目录名对得上的就是我方（委托人）。"""
    root = cfg.path('目录.顾问单位')
    if not root or not parties or not Path(folder).is_relative_to(root) or Path(folder) == root:
        return ''
    unit = Path(folder).relative_to(root).parts[0]
    core = re.sub(r'^[\d\s.、．_\-]+|[（(].*?[）)]|(有限|股份|责任)*(公司|集团)$', '', unit)
    g = bigrams(core) - {'公司', '集团', '有限'}
    if not g:
        return ''
    need = min(2, len(g))
    hits = [p for p in parties if len(g & bigrams(p)) >= need]
    return hits[0] if hits else ''


def read_case(folder):
    files, md_of = files_of(folder)
    cand = [p for p in files if p.suffix.lower() in ('.pdf', '.docx', '.md') and (doc_name(p.name) or p.suffix.lower() == '.pdf')]
    # 诉讼文书优先，其次新的；证据 pdf 多，最多读 12 份
    cand.sort(key=lambda p: (not DOC.search(p.name), -mtime(p)))
    texts, numbers, courts = [], [], []
    for p in cand[:12]:
        t = zb.read_text(p, md_of) if p.suffix.lower() != '.md' else p.read_text(encoding='utf-8', errors='ignore')
        if not t.strip():
            continue
        texts.append((p, t))
        head = t[:800]
        for m in CASE_NO.finditer(head):
            numbers.append((int(m[1]), mtime(p), re.sub(r'\s', '', m[0])))
        c = COURT.search(head[:200])
        if c:
            courts.append((mtime(p), c[0]))
    for p in files:
        for m in CASE_NO.finditer(p.name):
            numbers.append((int(m[1]), mtime(p) - 1, re.sub(r'\s', '', m[0])))
    for m in CASE_NO.finditer(folder.name):
        numbers.append((int(m[1]), 0, re.sub(r'\s', '', m[0])))
    # 保全、诉前案号不是本案主案号，有别的就不取
    no = max(numbers, key=lambda x: (not re.search(r'保|诉前', x[2]), x[0], x[1]))[2] if numbers else ''
    court = max(courts)[1] if courts else ''

    # 当事人：本所律师作代理人的文书优先（卷宗里常夹着别案判决），先出现的原被告；律师所代理的那一方是我方
    lawyers = [n for n in [cfg.ME, *cfg.COLLEAGUES] if n]
    own = [x for x in texts if any(n in x[1][:6000] for n in lawyers)] or texts
    roles, ours, summoned = [], '', ''
    for p, t in sorted(own, key=lambda x: mtime(x[0])):
        last = None
        for line in t[:6000].split('\n'):
            m = PARTY.match(line)
            if m and not NOT_NAME.match(m[2]):
                # pdf 换行把「公司」拆成两行
                last = (m[1], re.sub(r'公$', '公司', m[2].strip('：:')))
                roles.append(last)
            elif last and AGENT_LINE.search(line) and any(n in line for n in lawyers):
                ours = ours or last[1]
        s = SUMMONED.search(t[:3000])
        if s and '传票' in re.sub(r'\s', '', t[:300]) and not NOT_NAME.match(s[1]):
            summoned = summoned or s[1]
    plaintiffs = list(dict.fromkeys(n for r, n in roles if r in PLAINTIFF))
    defendants = list(dict.fromkeys(n for r, n in roles if r in DEFENDANT))
    ours = ours or unit_party(folder, plaintiffs + defendants) or summoned
    if not ours:
        drafts = [p.name for p in files if p.suffix.lower() == '.docx']
        if any(OURS_PLAINTIFF.search(n) for n in drafts) and plaintiffs:
            ours = plaintiffs[0]
        elif any(OURS_DEFENDANT.search(n) for n in drafts) and defendants:
            ours = defendants[0]
    other = defendants if ours in plaintiffs else plaintiffs if ours in defendants else []
    opponent = next((n for n in other if n != ours), '')
    cause = cause_of([t for _, t in texts], [folder.name] + [t[:1500] for _, t in texts], plaintiffs + defendants)

    # 案件名称统一为「我方简称与对方简称XX纠纷」；读不出我方的按原告在前
    if ours and opponent:
        name = f'{short(ours)}与{short(opponent)}{cause}'
    elif plaintiffs and defendants:
        name = f'{short(plaintiffs[0])}与{short(defendants[0])}{cause}'
    else:
        name = re.sub(r'^[\d\s.、．_\-]+', '', folder.name)

    trial = None
    for p, t in texts:
        x = trial_of(t)
        if x and (not trial or x[0] < trial[0]):
            trial = x
    return {'name': name, 'no': no, 'court': court, 'ours': ours, 'opponent': opponent, 'cause': cause,
            'proc': procedure(no, court), 'type': case_type(no, court), 'trial': trial,
            'docs': [p.name for p, _ in texts]}


def status_of(info, verdict):
    if verdict == '否':
        return '已结案'
    if info['proc'] == '执行':
        return '执行阶段'
    if info['trial']:
        return '庭审阶段'
    return '已立案' if info['no'] else '待接案'


# ===== 扫描 =====

def read_json(p):
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def roots_from_config():
    roots = cfg.paths('资料根目录') + [p for p in (cfg.path('目录.单次案件'), cfg.path('目录.顾问单位')) if p]
    roots = [r for r in roots if r.is_dir()]
    # 已在别的根目录里面的不重复扫
    return [r for r in roots if not any(o != r and r.is_relative_to(o) for o in roots)]


def ledger():
    return load('ledger')


def cmd_scan(args):
    roots = [Path(a) for a in args] or roots_from_config()
    roots = [r for r in roots if r.is_dir()]
    if not roots:
        sys.exit('没有可扫描的目录：命令后写根目录，或在 config.json 填 资料根目录')
    print('扫描：' + '；'.join(map(str, roots)))
    folders = list(dict.fromkeys(f for r in roots for f in find_cases(r)))
    print(f'认出 {len(folders)} 个案件文件夹，逐个读文书……')
    ldg = ledger()
    cases = ldg.get_all('cases')
    by_id = {c['id']: c for c in cases}
    registered = {os.path.normcase(v): k for k, v in read_json(FOLDERS).items()}
    rows = []
    for i, f in enumerate(folders, 1):
        try:
            info = read_case(f)
            scanned = zb.classify(f)
        except Exception as e:  # noqa: BLE001
            rows.append(['否', '待定', f.name, '', '', '', '', '', '', '', '', '', f'读取出错：{e}', '', str(f)])
            continue
        match = by_id.get(registered.get(os.path.normcase(str(f))))
        if not match and cases:
            nos = {zb.norm_no(info['no'])} | scanned[1] if info['no'] else scanned[1]
            match, _ = zb.candidate(f, nos, cases)
        verdict, basis, _, _ = zb.judge({'目录': str(f)}, scanned, match)
        have = f"{match['case_name']}｜{match.get('status') or ''}" if match else ''
        t = info['trial'] or ('', '')
        # 案号、当事人都读不出的多半不是案件（如判决书汇编、学习资料），默认不导
        readable = info['no'] or info['ours'] or info['opponent']
        rows.append(['是' if not match and verdict != '否' and readable else '否', verdict, info['name'], info['no'], info['court'],
                     info['ours'], info['opponent'], info['cause'], info['proc'], status_of(info, verdict),
                     t[0].isoformat() if t[0] else '', t[1], basis, have, str(f)])
        if i % 20 == 0:
            print(f'  已读 {i}/{len(folders)}')
    order = {'是': 0, '待定': 1, '否': 2}
    rows.sort(key=lambda r: (r[0] != '是', order.get(r[1], 1), r[14]))
    save_sheet(rows)
    n = sum(r[0] == '是' for r in rows)
    print(f'已生成 {OUT}：{len(rows)} 个文件夹，默认导入 {n} 个（在办或待定、台账里还没有、读得出案号或当事人的）。')
    print('打开表格复核：「导入」改成是或否，名称、我方、对方等格子可直接改；改完保存，再运行 python 脚本/导入文件夹.py 写入')


def save_sheet(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = '导入预览'
    ws.append(HEAD)
    fills = {'是': 'C6EFCE', '待定': 'FFEB9C', '否': 'FCE9D9'}
    for i, r in enumerate(rows, 2):
        ws.append(r)
        ws.cell(i, 2).fill = PatternFill('solid', fgColor=fills.get(r[1], 'FFFFFF'))
        for col in (1, 2):
            ws.cell(i, col).alignment = Alignment(horizontal='center')
    for c in ws[1]:
        c.font = Font(bold=True)
    last = len(rows) + 1
    for col, opts in (('A', '是,否'), ('J', '待接案,已立案,庭审阶段,执行阶段,已结案')):
        dv = DataValidation(type='list', formula1=f'"{opts}"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f'{col}2:{col}{last}')
    for col, w in zip('ABCDEFGHIJKLMNO', (6, 8, 36, 24, 22, 18, 18, 16, 6, 9, 11, 8, 48, 24, 60)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = 'D2'
    ws.auto_filter.ref = f'A1:O{last}'
    note = wb.create_sheet('说明')
    for line in [
        '每行是一个认出的案件文件夹。「导入」为是的行，运行「写入」后建进台账；改成否的不建。',
        '默认：在办或待定、台账里还没有、读得出案号或当事人的为是；初判不在办、台账已有、或案号当事人都读不出的为否。',
        '名称、案号、法院、我方、对方、案由、程序、状态、开庭日期（YYYY-MM-DD）、开庭时间（HH:MM）都可直接改，写入时以表格为准。',
        '我方：文书里本人作代理人的那一方；读不出时按文件夹里自己写的起诉状、答辩状推断，仍读不出的留空，请补上。',
        '状态选已结案的，照样建进台账作历史记录，不进晨报和面板。',
        '漏认的文件夹：写入后在面板天枢令里说「把某某文件夹登记为某案卷宗」，或重跑扫描时把它的上级目录写在命令后面。',
    ]:
        note.append([line])
    note.column_dimensions['A'].width = 120
    OUT.parent.mkdir(exist_ok=True)
    wb.save(OUT)


# ===== 写入 =====

def cell(r, k):
    v = r[HEAD.index(k)]
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime('%Y-%m-%d') if k == '开庭日期' else v.strftime('%H:%M')
    if isinstance(v, dt.time):
        return v.strftime('%H:%M')
    return str(v).strip() if v is not None else ''


def cmd_write(args):
    src = Path(args[0]) if args else OUT
    if not src.exists():
        sys.exit(f'没有预览表 {src}：先运行 python 脚本/导入文件夹.py 扫描')
    ws = load_workbook(src).worksheets[0]
    if [c.value for c in ws[1]][:len(HEAD)] != HEAD:
        sys.exit('表头和预期不一致，请用「扫描」生成的预览表，不要增删列')
    ldg = ledger()
    cases = ldg.get_all('cases')
    saved = read_json(FOLDERS)
    registered = {os.path.normcase(v) for v in saved.values()}
    made, skipped = [], []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if cell(r, '导入') != '是':
            continue
        folder, name, no = cell(r, '文件夹'), cell(r, '案件名称'), cell(r, '案号')
        if not name:
            skipped.append(f'{folder}：案件名称为空')
            continue
        if why := ldg.name_problem(name):
            skipped.append(f'{name}：案件名称不合规范（{why}），在预览表里改好再写入')
            continue
        if os.path.normcase(folder) in registered:
            skipped.append(f'{name}：该文件夹已登记过')
            continue
        if no and any(ldg.norm_no(c.get('court_case_no')) == ldg.norm_no(no) for c in cases):
            skipped.append(f'{name}：案号 {no} 台账已有')
            continue
        status = cell(r, '状态') or '待接案'
        if status not in ldg.STATUSES:
            skipped.append(f'{name}：状态「{status}」不认识')
            continue
        date, time_ = cell(r, '开庭日期'), cell(r, '开庭时间')
        if date and not ldg.DATE.match(date):
            skipped.append(f'{name}：开庭日期「{date}」须为 YYYY-MM-DD')
            continue
        court = cell(r, '法院')
        data = {'case_name': name, 'court_case_no': no, 'court_name': court, 'client_name': cell(r, '我方'),
                'opponent_name': cell(r, '对方'), 'cause': cell(r, '案由'), 'case_procedure': cell(r, '程序'),
                'case_type': case_type(no, court), 'status': '已立案' if status == '已结案' else status,
                'trial_date': date, 'trial_time': time_,
                'description': f"导入自本机文件夹（{TODAY}）\n卷宗：{folder}\n初判：{cell(r, '初判依据')}"}
        created = ldg.add_case({k: v for k, v in data.items() if v})
        if status == '已结案':
            # 表格里本人选了已结案，就是本人确认
            ldg.call('PATCH', f"/api/tables/cases/{created['id']}", {'status': '已结案'})
            ldg.log(created, '导入案件文件夹：本人在预览表里选了已结案')
        cases.append(created)
        saved[created['id']] = folder
        registered.add(os.path.normcase(folder))
        if date and date >= TODAY.isoformat() and status != '已结案':
            sched = {'title': name, 'schedule_date': date, 'schedule_time': time_, 'schedule_type': '开庭',
                     'location': court, 'case_id': created['id'], 'case_name': name,
                     'description': f'导入案件文件夹时据卷宗文书写入：{folder}'}
            if not ldg.existing_schedule(sched):
                ldg.call('POST', '/api/tables/schedules', {'assigned_to': ldg.CRED['username'], **sched})
        made.append(f"{created['case_number']} {name}" + (f'（开庭 {date} {time_}）' if date >= TODAY.isoformat() else ''))
    FOLDERS.parent.mkdir(exist_ok=True)
    tmp = FOLDERS.with_suffix('.tmp')
    tmp.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, FOLDERS)
    print(f'已建 {len(made)} 个案件：')
    print('\n'.join('  ' + x for x in made) or '  无')
    if skipped:
        print(f'跳过 {len(skipped)} 行：')
        print('\n'.join('  ' + x for x in skipped))
    if made:
        print('要给这些案件各写一页概要，在面板天枢令里说「给导入的案件写概要」（照 手册/导入概要.md 做）。')


if __name__ == '__main__':
    cmds = {'扫描': cmd_scan, 'scan': cmd_scan, '写入': cmd_write, 'write': cmd_write}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        print(__doc__)
        sys.exit(0 if len(sys.argv) < 2 else 1)
    cmds[sys.argv[1]](sys.argv[2:])

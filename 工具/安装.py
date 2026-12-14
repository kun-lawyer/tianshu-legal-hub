"""天枢中台安装向导。由 install.ps1（Windows）或 install.sh（macOS）在装好 Python 依赖后调用，也可单独重跑：
python 工具/安装.py

每一步都可跳过、可重跑；已有的配置、凭据、skill、规则不会被静默覆盖，覆盖前先备份。
--answers 应答.json 可预填全部提问（键名见各 ask 调用的第一个参数），用于批量部署或无人值守安装。
"""
import argparse
import datetime as dt
import getpass
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
REPO = Path(__file__).resolve().parent.parent
IS_WIN = os.name == 'nt'
IS_MAC = sys.platform == 'darwin'
PY = Path(sys.executable)
# Windows 上常驻程序用 pythonw 起，不留黑窗口；macOS 没有这一分
PYW = PY.with_name('pythonw.exe') if IS_WIN and PY.with_name('pythonw.exe').exists() else PY
HOME = Path.home()
AA_HOME = Path(os.environ.get('AGENT_AUTOLOOP_HOME') or HOME / '.agent-autoloop')
AA_PROGRAM = AA_HOME / 'app' / 'bin' / 'agent-autoloop.ts'
AA_INSTALL = 'https://raw.githubusercontent.com/KKKKhazix/agent-autoloop/main/install.' + ('ps1' if IS_WIN else 'sh')
WDA_REPO = 'LifeArchiveProject/WeChatDataAnalysis'
STAMP = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
# 未启用的模块，其规则不装：脚本虽会安静退出，交给 Agent 的规则却会白白启动一轮
MODULE_RULES = {'微信': ['微信待办', '微信材料收取'], '顾问单位': ['送审收件读取', '送审收件处理'],
                '飞书': ['飞书助理'], '知识库': ['知识库刷新'], '天枢令': ['天枢令']}
UNBUNDLED_SKILLS = ['guwen-review', 'law-opinion-writer', 'litigation-doc-generator']
ANSWERS = {}


def ask(key, question, default=''):
    if key in ANSWERS:
        print(f'{question}：{ANSWERS[key]}（应答文件）')
        return str(ANSWERS[key])
    hint = f'（回车用 {default}）' if default else '（可留空）'
    return input(f'{question}{hint}：').strip() or default


def yes(key, question, default=True):
    if key in ANSWERS:
        print(f'{question}：{"是" if ANSWERS[key] else "否"}（应答文件）')
        return bool(ANSWERS[key])
    v = input(f'{question} [{"Y/n" if default else "y/N"}]：').strip().lower()
    return default if not v else v.startswith('y')


def secret(key, question):
    return str(ANSWERS[key]) if key in ANSWERS else getpass.getpass(f'{question}：')


STEPS = [0, 13]


def step(title):
    STEPS[0] += 1
    print(f'\n== {STEPS[0]}/{STEPS[1]} {title.split(" ", 1)[-1]}')


def shell():
    return shutil.which('pwsh') or shutil.which('powershell') or 'powershell'


def run_ps(script, *args, capture=True):
    """把 PowerShell 片段写成带 BOM 的临时脚本再运行，避免命令行转义和 5.1 的编码问题。"""
    with tempfile.NamedTemporaryFile('w', suffix='.ps1', delete=False, encoding='utf-8-sig') as f:
        f.write(script)
    try:
        return subprocess.run([shell(), '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', f.name, *map(str, args)],
                              capture_output=capture, text=True, encoding='utf-8', errors='replace')
    finally:
        os.unlink(f.name)


def node_exe():
    """找 node：PATH 上的，config.json 里记下的绝对路径，Homebrew 的 node@24（keg-only，默认不在 PATH 上）。
    直接重跑 python 工具/安装.py 时没有 install.sh 临时加的 PATH，不这样找就会报找不到 node。"""
    found = shutil.which('node')
    if found:
        return found
    try:
        saved = json.loads((REPO / 'config.json').read_text(encoding='utf-8'))['工具'].get('node', '')
        if saved and Path(saved).is_absolute() and Path(saved).exists():
            return saved
    except (OSError, ValueError, KeyError):
        pass
    if shutil.which('brew'):
        r = subprocess.run(['brew', '--prefix', 'node@24'], capture_output=True, text=True)
        node = Path(r.stdout.strip()) / 'bin' / 'node'
        if r.returncode == 0 and node.exists():
            return str(node)
    return 'node'


def node_cmd(*args):
    return [node_exe(), '--disable-warning=ExperimentalWarning', *map(str, args)]


def aa(*args):
    env = dict(os.environ, AGENT_AUTOLOOP_HOME=str(AA_HOME))
    return subprocess.run(node_cmd(AA_PROGRAM, *args), capture_output=True, text=True, encoding='utf-8',
                          errors='replace', env=env)


def expand(p):
    return Path(os.path.expandvars(os.path.expanduser(str(p))))


def venv_python(venv):
    return venv / 'Scripts' / 'python.exe' if IS_WIN else venv / 'bin' / 'python'


def npm():
    return shutil.which('npm') or ('npm.cmd' if IS_WIN else 'npm')


def npm_global_root():
    """npm 全局包目录：Windows 一般是 %APPDATA%/npm/node_modules，macOS 看 Node 怎么装的，问 npm 最准。"""
    try:
        r = subprocess.run([npm(), 'root', '-g'], capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and r.stdout.strip():
            return Path(r.stdout.strip())
    except OSError:
        pass
    return expand('%APPDATA%/npm/node_modules') if IS_WIN else Path('/usr/local/lib/node_modules')


def desktop_dir():
    if ANSWERS.get('desktop_dir'):
        return expand(ANSWERS['desktop_dir'])
    if IS_WIN:
        return Path(run_ps("[Environment]::GetFolderPath('Desktop')").stdout.strip())
    return HOME / 'Desktop'


# 1 配置
def step_config():
    step('1/9 本机配置 config.json')
    path = REPO / 'config.json'
    if path.exists() and not yes('config_overwrite', '已有 config.json，重新填写？（旧的会备份）', False):
        return json.loads(path.read_text(encoding='utf-8'))
    if path.exists():
        shutil.copy2(path, path.with_name(f'config.json.bak-{STAMP}'))
    c = json.loads((REPO / 'config.example.json').read_text(encoding='utf-8'))
    c['本人'] = ask('本人', '您的姓名（台账、待办里的"本人"）', c['本人'])
    c['同事'] = [x for x in ask('同事', '同事姓名，用顿号或逗号分隔').replace('，', '、').replace(',', '、').split('、') if x]
    c['地名停用词'] = [x for x in ask('地名停用词', '本地常见的市、省名，如 某某市、某某省，用顿号分隔').replace('，', '、').split('、') if x]
    root = ask('资料根目录', '案件资料的根目录', 'D:/资料' if IS_WIN else '~/资料').replace('\\', '/')
    c['资料根目录'] = [root]
    d = c['目录']
    d['本人目录'] = ask('本人目录', '本人的工作目录', root)
    d['单次案件'] = ask('单次案件', '单次（非顾问单位）案件目录，下面每个子文件夹是一个案件', f'{root}/单次案件')
    d['顾问单位'] = ask('顾问单位目录', '顾问单位目录，下面每个子文件夹是一家单位')
    d['传票扫描'] = ask('传票扫描', '传票扫描目录（扫描的传票放进来，自动登记开庭日程）')
    d['事务目录'], d['额外扫描目录'], d['送审收件清单'] = [], [], ''
    for k in ('单次案件', '传票扫描'):
        if d[k] and not expand(d[k]).exists() and yes(f'mkdir_{k}', f'{d[k]} 不存在，现在新建？'):
            expand(d[k]).mkdir(parents=True, exist_ok=True)
    if not IS_WIN:
        # 模板里是 Windows 的默认值，换成 macOS 的
        c['工具']['lark_cli'] = ''
        c['工具']['funasr_python'] = '~/.funasr-local/venv/bin/python'
        c['工具']['中文字体'] = c['工具']['中文粗体'] = '/System/Library/Fonts/PingFang.ttc'
        c['微信']['密钥文件'] = '~/Library/Application Support/wechat-data-analysis-desktop/output/account_keys.json'
    c['微信']['启用'] = yes('微信', '启用微信模块？（读本机微信 4.x 数据库，需 WeChatDataAnalysis 取得的密钥，后面一步会提示安装）', False)
    c['顾问单位']['启用'] = yes('顾问单位', '启用顾问单位送审模块？（需自备 guwen-review skill）', False)
    if c['顾问单位']['启用']:
        d['送审收件清单'] = ask('送审收件清单', '送审收件清单文件路径', f"{d['顾问单位'] or root}/_微信收件/收件清单.json")
        print('   请照 示例/units.example.json、示例/inbox.example.json 写好自己的单位参数，并在 config.json 的「顾问单位」里指过去。')
    c['工具']['知识库刷新脚本'] = ask('知识库刷新脚本', '知识库每日刷新脚本路径（没有留空）')
    # 记绝对路径：登录自启的程序拿不到终端里的 PATH
    if Path(node_exe()).is_absolute():
        c['工具']['node'] = Path(node_exe()).as_posix()
    path.write_text(json.dumps(c, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'   已写入 {path}')
    return c


def save_config(c):
    (REPO / 'config.json').write_text(json.dumps(c, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


# 2 案件台账
def step_backend(c):
    step('2/9 案件台账')
    led = c.setdefault('台账', {})
    cred_dir = expand(led.get('凭据目录') or '~/.tianshu-ledger')
    cred = cred_dir / 'credentials.json'
    # 1.2 以前装的没有「后端」一项，有凭据就是接口
    if led.get('后端', '接口') == '接口' and cred.exists() \
            and not yes('backend_overwrite', f'已有案件管理系统凭据 {cred}，重新选择？', False):
        led['后端'] = '接口'
        return True

    def use_local():
        led['后端'] = '本机'
        print(f'   用本机台账：存在 {cred_dir / "本机台账.db"}，不需要网站。已有案件文件夹可在最后一步导入。')
        return True
    if not yes('backend_http', '有自己的案件管理系统接口要连吗？（没有选 n，用本机台账）', False):
        return use_local()
    base = ask('backend_base', '台账后端地址，如 https://...（留空改用本机台账）')
    if not base:
        return use_local()
    user = ask('backend_user', '台账账号')
    pwd = secret('backend_password', '台账密码（输入时不显示）')
    try:
        req = urllib.request.Request(base.rstrip('/') + '/api/auth/login', method='POST',
                                     data=json.dumps({'username': user, 'password': pwd}).encode('utf-8'),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=20) as r:
            ok = bool(json.loads(r.read()).get('token'))
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f'   登录测试失败：{e}')
    if not ok and not yes('backend_keep', '登录没通过，仍然保存这组凭据？', False):
        return use_local()
    led['后端'] = '接口'
    cred_dir.mkdir(parents=True, exist_ok=True)
    cred.write_text(json.dumps({'base': base, 'username': user, 'password': pwd}, ensure_ascii=False), encoding='utf-8')
    print(f'   {"登录成功，" if ok else ""}凭据已存 {cred}（只在本机）')
    return True


# 3 Agent 工具
def step_agent():
    step('3/9 交给哪个 Agent 干活')
    print('   1. Claude Code\n   2. 其他命令行 Agent（填一条命令模板）')
    kind = ask('agent', '选 1 或 2', '1')
    if kind != '2':
        if not shutil.which('claude'):
            print('   提醒：当前找不到 claude 命令。请先安装并登录 Claude Code，再运行本向导。')
        return {'kind': 'claude'}
    while True:
        tpl = ask('agent_command', '命令模板，用 {prompt} 代表交给它的指令，如 opencode run {prompt}')
        parts = [p.strip('"') for p in shlex.split(tpl, posix=False)]
        if '{prompt}' not in ' '.join(parts):
            print('   模板里要有 {prompt}。')
            if 'agent_command' in ANSWERS:
                sys.exit(1)
            continue
        if not shutil.which(parts[0]):
            print(f'   提醒：当前找不到 {parts[0]}，请确认已安装并能在命令行直接运行。')
        return {'kind': 'command', 'command': parts, 'template': tpl}


# 4 规则引擎
def step_engine(agent):
    step('4/9 规则引擎 agent-autoloop')
    if (AA_HOME / 'config.json').exists() and AA_PROGRAM.exists():
        print(f'   已安装：{AA_HOME}')
        return True
    if not yes('engine_install', '没装 agent-autoloop，现在从 GitHub 下载官方安装脚本安装？'):
        print('   跳过。规则不会自动运行；以后装好再重跑本向导。')
        return False
    # 上游 init --agent claude 在找不到 claude 时会一直卡住不退出（2026-11-22 在 Ubuntu 上实测）
    if agent['kind'] == 'claude' and not shutil.which('claude'):
        print('   找不到 claude 命令，规则引擎先不装：装好并登录 Claude Code 后重跑本向导。其余步骤照常继续。')
        return False
    tmp = Path(tempfile.gettempdir()) / f'agent-autoloop-install-{STAMP}.{"ps1" if IS_WIN else "sh"}'
    # raw.githubusercontent.com 在国内常被拦，拦了就从 GitHub API 取同一个文件
    api = 'https://api.github.com/repos/KKKKhazix/agent-autoloop/contents/' + AA_INSTALL.rsplit('/', 1)[1]
    for url, headers in ((AA_INSTALL, {}), (api, {'Accept': 'application/vnd.github.raw'})):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'tianshu-installer', **headers})
            with urllib.request.urlopen(req, timeout=30) as r:
                tmp.write_bytes(r.read())
            break
        except OSError as e:
            print(f'   下载安装脚本失败（{url.split("/")[2]}：{e}）')
    else:
        print('   连不上 GitHub，规则引擎这次没装；网络通了再重跑本向导。其余步骤照常继续。')
        return False
    args = ['--agent', 'claude'] if agent['kind'] == 'claude' else ['--command', agent['template']]
    if ANSWERS.get('engine_no_service'):
        args.append('--no-service')
    if ANSWERS.get('engine_port'):
        args += ['--port', str(ANSWERS['engine_port'])]
    # 上游 Windows 用 install.ps1、macOS 用 install.sh，参数相同
    launcher = [shell(), '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File'] if IS_WIN else ['sh']
    r = subprocess.run([*launcher, str(tmp), *args])
    tmp.unlink(missing_ok=True)
    if r.returncode != 0 or not AA_PROGRAM.exists():
        print('   引擎没装好，请看上面的报错；装好后重跑本向导。')
        return False
    return True


# 5 skill
def step_skills(agent):
    step('5/9 skill')
    src = sorted(p for p in (REPO / 'skills').iterdir() if p.is_dir()) if (REPO / 'skills').is_dir() else []
    targets = []
    if agent['kind'] == 'claude':
        targets.append(HOME / '.claude' / 'skills')
    else:
        print('   其他 Agent 直接读仓库 skills/ 下的 SKILL.md（AGENTS.md 已写明），不必安装。')
    extra = ask('skills_dir', '您的工具若有自己的 skill 目录，填上可一并复制（没有留空）')
    if extra:
        targets.append(expand(extra))
    for target in targets:
        target.mkdir(parents=True, exist_ok=True)
        # 备份放在 skill 目录之外，免得 Agent 把备份也当成 skill 加载
        backup = target.parent / f'{target.name}_tianshu_backup_{STAMP}'
        for s in src:
            dest = target / s.name
            if dest.exists():
                if not yes('skill_overwrite', f'{dest} 已存在，覆盖？（旧的移到 {backup}）', False):
                    continue
                backup.mkdir(exist_ok=True)
                shutil.move(str(dest), str(backup / s.name))
            shutil.copytree(s, dest)
            print(f'   已装 {s.name} → {target}')
    have = {p.name for t in [HOME / '.claude' / 'skills', *targets] if t.is_dir() for p in t.iterdir()} | \
        {p.name for p in src}
    missing = [s for s in UNBUNDLED_SKILLS if s not in have]
    if missing:
        print('   手册还会用到这些不随仓库提供的 skill：' + '、'.join(missing) + '。没有时手册按通用做法处理。')
    return targets


# 6 语音转写 FunASR、7 扫描件识别 MinerU：体积大，各装独立环境，免得与主环境的依赖版本冲突
DRY = []  # 应答文件里 install_dry_run 为真时，只预演 pip 安装、不真装（测试用）


def uv(*args, **kw):
    """用主环境里的 uv 建虚拟环境、装包；uv 能自动下载所需的 Python 版本。"""
    if subprocess.run([PY, '-m', 'uv', '--version'], capture_output=True).returncode != 0:
        subprocess.run([PY, '-m', 'pip', 'install', '-q', '--disable-pip-version-check', 'uv'], check=True)
    return subprocess.run([PY, '-m', 'uv', *map(str, args)], **kw)


def pip_into(py, *pkgs, backend=None):
    args = ['pip', 'install', '--python', py, *pkgs] + (['--torch-backend', backend] if backend else []) + DRY
    return uv(*args).returncode == 0


def new_venv(path):
    py = venv_python(path)
    if not py.exists():
        uv('venv', path, '--python', '3.12', '--seed', check=True)
    return py


def gpu_info():
    """返回 (显卡名, 驱动支持的 CUDA 主次版本) 或 None。macOS 没有 NVIDIA 显卡，直接返回 None。"""
    if IS_MAC:
        return None
    try:
        name = subprocess.run(['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'], capture_output=True,
                              text=True, timeout=20).stdout.strip().splitlines()[0]
        top = subprocess.run(['nvidia-smi'], capture_output=True, text=True, timeout=20).stdout
    except (OSError, IndexError, subprocess.TimeoutExpired):
        return None
    m = re.search(r'CUDA Version:\s*(\d+)\.(\d+)', top)
    return (name, (int(m[1]), int(m[2]))) if m else None


# PyPI 上的 torch 在 Windows 是 CPU 版，且版本常领先于 PyTorch 的 CUDA 源（如 PyPI 2.15.0、cu130 源最高 2.14.1），
# 先装再按同版本号换 CUDA 版会找不到包。改由 uv 的 --torch-backend 在解析时就取 CUDA 源，
# 并按 nvidia-smi 报的驱动 CUDA 上限显式选，不用 auto（auto 曾为 CUDA 13.0 的驱动选了 cu132）
CUDA_BACKENDS = [((13, 2), 'cu132'), ((13, 0), 'cu130'), ((12, 9), 'cu129'), ((12, 8), 'cu128'), ((12, 6), 'cu126'),
                 ((12, 4), 'cu124'), ((12, 1), 'cu121'), ((11, 8), 'cu118')]


def step_funasr(c):
    step('6/11 语音转写 FunASR（可选）')
    if not yes('funasr', '安装本机语音转写？（飞书、微信语音转文字用；依赖加模型约 2 至 3 GB，需联网，CPU 即可）', False):
        return
    skill = REPO / 'skills' / 'funasr-transcribe'
    py = new_venv(HOME / '.funasr-local' / 'venv')
    print(f'   独立环境：{py.parent.parent}；依赖装好后下载模型到 ~/.cache/modelscope（较慢，请耐心等）')
    args = [py, skill / 'scripts' / 'setup.py'] + (['--check'] if DRY else [])
    # modelscope 对 500 MB 以上的文件改用多连接分块下载，经代理时实测会卡死不动（867 MB 的主模型停在 0 字节），
    # 门槛调高后整份单连接下载，慢一点但稳
    env = dict(os.environ, MODELSCOPE_PARALLEL_DOWNLOAD_THRESHOLD_MB='100000')
    if subprocess.run(list(map(str, args)), cwd=skill, env=env).returncode != 0:
        print('   安装没完成，请看上面的报错；可稍后单独运行：' + f'{py} {skill / "scripts" / "setup.py"}')
        return
    if not DRY:
        ok = subprocess.run([str(py), str(skill / 'scripts' / 'setup.py'), '--verify'], cwd=skill).returncode == 0
        print('   语音转写已就绪' if ok else '   自检没通过，请看上面的提示')
    c['工具']['funasr_python'] = py.as_posix()


def write_mineru_token(token, targets):
    dirs = [REPO / 'skills' / 'mineru-ocr'] + [t / 'mineru-ocr' for t in targets]
    for d in dirs:
        if not (d / 'config').is_dir():
            continue
        env = d / 'config' / '.env'
        lines = (env if env.exists() else d / 'config' / '.env.example').read_text(encoding='utf-8').splitlines()
        lines = [f'MINERU_API_TOKEN={token}' if ln.startswith('MINERU_API_TOKEN=') else ln for ln in lines]
        env.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        print(f'   Token 已写入 {env}')


def step_mineru(targets):
    step('7/11 扫描件识别 MinerU（可选）')
    gpu = gpu_info()
    apple = IS_MAC and platform.machine() == 'arm64'
    print(f'   显卡：{gpu[0]}，驱动支持 CUDA {gpu[1][0]}.{gpu[1][1]}' if gpu
          else '   Apple 芯片：本机识别走 MPS 加速，比 NVIDIA 显卡慢' if apple else '   没检测到 NVIDIA 显卡')
    print('   local：本机识别，文件不出本机，首次识别时自动下载约 4.6 GB 模型' + ('' if gpu or apple else '（无显卡时很慢）')
          + '\n   cloud：MinerU 云端识别，文件会上传，需申请 Token\n   skip：跳过（传票入库仍可按文件名和文字层登记）')
    mode = ask('mineru', '选 local、cloud 或 skip', 'local' if gpu else 'cloud')
    if mode == 'local':
        py = new_venv(HOME / '.mineru-local' / 'venv')
        print(f'   独立环境：{py.parent.parent}，安装 MinerU 4（下载量较大，请耐心等）')
        # macOS 的 PyPI torch 自带 MPS 支持，不指定 CUDA 源
        tags = ['默认'] if IS_MAC else [tag for need, tag in CUDA_BACKENDS if gpu and gpu[1] >= need] + ['cpu']
        used = ''
        for t in tags:
            print(f'   用 {t} 版 PyTorch 安装……')
            if pip_into(py, '-U', 'mineru[torch]>=4.0,<5', backend=None if t == '默认' else t):
                used = t
                break
        if not used:
            print('   MinerU 没装上，请看上面的报错；识别会走云端。')
        elif gpu and not DRY:
            ok = subprocess.run([py, '-c', 'import torch;print(torch.cuda.is_available())'], capture_output=True,
                                text=True).stdout.strip() == 'True'
            print(f'   已装 {used} 版 PyTorch，显卡可用' if ok
                  else '   显卡没用上，MinerU 会用 CPU 跑（慢），可按 skills/mineru-ocr/SKILL.md 手动处理。')
        if not DRY:
            kit = py.with_name('mineru-kit.exe' if IS_WIN else 'mineru-kit')
            print('   本机 MinerU 已就绪' if kit.exists() else f'   没找到 {kit}，本机通道不可用，识别会走云端。')
        print('   建议再配一个云端 Token，本机识别失败时自动回落。')
    if mode in ('local', 'cloud'):
        token = secret('mineru_token', 'MinerU API Token（https://mineru.net/apiManage/token 申请；留空跳过，输入时不显示）')
        if token:
            write_mineru_token(token, targets)


# 8 微信：数据库密钥由第三方 WeChatDataAnalysis 取得，本仓库不含取密钥的代码，这一步只提示安装、指路
def wda_apps():
    if IS_WIN:
        return [expand('%LOCALAPPDATA%/Programs/WeChatDataAnalysis/WeChatDataAnalysis.exe')]
    return [Path('/Applications/WeChatDataAnalysis.app'), HOME / 'Applications' / 'WeChatDataAnalysis.app']


def apple_silicon():
    # Rosetta 下运行的 Intel 版 Python 也报 x86_64，问 sysctl 才准
    if platform.machine() == 'arm64':
        return True
    r = subprocess.run(['sysctl', '-n', 'hw.optional.arm64'], capture_output=True, text=True)
    return r.stdout.strip() == '1'


def mac_major():
    try:
        return int(platform.mac_ver()[0].split('.')[0])
    except ValueError:
        return 0


def wda_keys_candidates():
    return [expand('%APPDATA%/wechat-data-analysis-desktop/output/account_keys.json')] if IS_WIN else \
        [HOME / 'Library' / 'Application Support' / d / 'output' / 'account_keys.json'
         for d in ('wechat-data-analysis-desktop', 'WeChatDataAnalysis')]


def github_json(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'tianshu-installer', 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def wda_download():
    """取 GitHub 最新发布里本系统的安装包，按官方 SHA256SUMS 校验。返回本地路径或 None。"""
    try:
        rel = github_json(f'https://api.github.com/repos/{WDA_REPO}/releases/latest')
    except Exception as e:  # noqa: BLE001
        print(f'   读不到最新版本信息：{e}')
        return None
    assets = {a['name']: a['browser_download_url'] for a in rel.get('assets', [])}
    if IS_WIN:
        name = next((n for n in assets if n.endswith('-Setup.exe')), '')
        sums = 'SHA256SUMS.txt'
    else:
        arch = 'arm64' if apple_silicon() else 'x64'
        name = next((n for n in assets if n.endswith(f'-mac-{arch}.dmg')), '')
        sums = 'SHA256SUMS-macos.txt'
    if not name:
        print(f'   {rel.get("tag_name", "最新版")} 没有适合本机的安装包'
              + ('（目前只发布了 Apple 芯片、macOS 15 以上的版本，Intel 芯片的 Mac 用不了）' if IS_MAC else '') + '。')
        return None
    dest = Path(tempfile.gettempdir()) / name
    print(f'   下载 {rel.get("tag_name", "")} {name}（约 {round(dict((a["name"], a["size"]) for a in rel["assets"])[name] / 2**20)} MB）……')
    try:
        with urllib.request.urlopen(urllib.request.Request(assets[name], headers={'User-Agent': 'tianshu-installer'}),
                                    timeout=60) as r, dest.open('wb') as f:
            total, done, shown = int(r.headers.get('Content-Length') or 0), 0, -1
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total and done * 10 // total != shown:
                    shown = done * 10 // total
                    print(f'   {shown * 10}%')
    except Exception as e:  # noqa: BLE001
        print(f'   下载失败：{e}。可在浏览器打开 https://github.com/{WDA_REPO}/releases/latest 手动下载 {name}。')
        return None
    want = ''
    if sums in assets:
        with urllib.request.urlopen(urllib.request.Request(assets[sums], headers={'User-Agent': 'tianshu-installer'}),
                                    timeout=30) as r:
            for line in r.read().decode('utf-8', 'replace').splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].lstrip('*') == name:
                    want = parts[0].lower()
    got = hashlib.sha256(dest.read_bytes()).hexdigest()
    if want and got != want:
        print(f'   校验不通过（应为 {want}，实为 {got}），已删除，未安装。')
        dest.unlink(missing_ok=True)
        return None
    print(f'   SHA256 {"与官方一致" if want else "（官方未提供校验值）"}：{got}')
    return dest


def step_wechat(c):
    step('8/12 微信数据库密钥 WeChatDataAnalysis（可选）')
    if not c['微信']['启用']:
        print('   微信模块没启用，跳过。')
        return
    keys = expand(c['微信']['密钥文件'])
    found = next((p for p in [keys, *wda_keys_candidates()] if p.exists()), None)
    if found:
        c['微信']['密钥文件'] = found.as_posix()
        print(f'   已有密钥文件：{found}')
        return
    print(f'   微信模块要用 WeChatDataAnalysis（第三方开源项目 https://github.com/{WDA_REPO}）从本机微信 4.x 取得数据库密钥，'
          '\n   本仓库不含取密钥的代码。只对本人电脑上的本人账号使用，并确认符合所在单位制度和相关法律法规。')
    app = next((p for p in wda_apps() if p.exists()), None)
    if app:
        print(f'   已安装：{app}')
    elif IS_MAC and 0 < mac_major() < 15:
        print(f'   本机是 macOS {platform.mac_ver()[0]}，WeChatDataAnalysis 要求 macOS 15 以上，装了也打不开。'
              '\n   先在「系统设置 → 通用 → 软件更新」升级系统，再重跑本向导。')
    elif yes('wda_install', '没装 WeChatDataAnalysis，现在从 GitHub 下载最新版安装包？（约 400 MB）'):
        pkg = wda_download()
        if pkg and IS_WIN:
            print('   正在打开安装程序，按提示装完再回来。')
            subprocess.run([str(pkg)])
        elif pkg:
            subprocess.run(['open', str(pkg)])
            print('   已打开安装镜像：把 WeChatDataAnalysis 拖进「应用程序」文件夹；第一次打开若提示无法验证开发者，'
                  '\n   在「应用程序」里按住 control 点它选「打开」。')
    else:
        print(f'   以后可到 https://github.com/{WDA_REPO}/releases/latest 下载安装。')
    print('   取密钥：先登录电脑版微信，再打开 WeChatDataAnalysis，按它的界面提示取得数据库密钥（解密）。'
          '\n   它会把密钥存进 account_keys.json，微信模块就读这个文件。')
    if not yes('wda_done', '已经在 WeChatDataAnalysis 里取好密钥了？（选否可以以后再做，重跑本向导即可）', False):
        print(f'   先跳过。取好后重跑安装向导，或把密钥文件路径填进 config.json 的 微信.密钥文件（默认 {keys}）。')
        return
    found = next((p for p in [keys, *wda_keys_candidates()] if p.exists()), None)
    if not found:
        typed = ask('wda_keys', '没在默认位置找到 account_keys.json，请填它的完整路径（留空跳过）')
        found = expand(typed) if typed and expand(typed).exists() else None
    if found:
        c['微信']['密钥文件'] = found.as_posix()
        print(f'   已记下密钥文件：{found}')
    else:
        print('   还是没找到，先跳过；找到后填进 config.json 的 微信.密钥文件。')


# 9 飞书
def lark_js(c):
    if c['工具'].get('lark_cli'):
        return expand(c['工具']['lark_cli'])
    return npm_global_root() / '@larksuite' / 'cli' / 'scripts' / 'run.js'


def capture_open_id(js, seconds=180):
    """临时监听收消息事件，抓第一条私聊的发送人 open_id。机器只能有一个监听，所以先停掉自启的收消息程序再用。"""
    proc = subprocess.Popen(node_cmd(js, 'event', 'consume', 'im.message.receive_v1', '--as', 'bot'),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, encoding='utf-8', errors='replace')
    found = []

    def read():
        for line in proc.stdout:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get('chat_type') == 'p2p' and e.get('sender_id'):
                found.append(e['sender_id'])
                return
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(seconds)
    proc.kill()
    return found[0] if found else ''


def step_feishu(c):
    step('6/9 飞书（可选）')
    if not yes('飞书', '启用飞书？（手机上收晨报晚报、发任务给助理、转发法院短信）', False):
        c['飞书']['启用'] = False
        return ''
    js = lark_js(c)
    if not js.exists():
        if not yes('lark_install', '没装 lark-cli，现在用 npm 安装 @larksuite/cli？'):
            c['飞书']['启用'] = False
            return ''
        subprocess.run([npm(), 'install', '-g', '@larksuite/cli'])
        js = lark_js(c)
    if not js.exists():
        print(f'   没找到 {js}；装好 lark-cli 后把它的 scripts/run.js 路径填进 config.json 的 工具.lark_cli。')
        c['飞书']['启用'] = False
        return ''
    # 写绝对路径：登录自启的程序（尤其 macOS 的 LaunchAgent）拿不到终端里的 PATH，找不到 node 和 lark-cli
    c['工具']['lark_cli'] = js.as_posix()
    if shutil.which('node'):
        c['工具']['node'] = Path(shutil.which('node')).as_posix()
    doctor = subprocess.run(node_cmd(js, 'doctor'), capture_output=True, text=True, encoding='utf-8', errors='replace')
    if '"config_file"' in doctor.stdout and '"not configured"' in doctor.stdout:
        print('   lark-cli 还没绑定飞书应用：接下来会给出一个网址，在浏览器里打开按提示建好应用。')
        subprocess.run(node_cmd(js, 'config', 'init', '--new'))
    print('   请确认飞书开发者后台里这个应用：已开启机器人能力；已订阅事件 im.message.receive_v1；'
          '已开通权限 im:message.p2p_msg:readonly；已发布版本。')
    oid = ask('feishu_open_id', '您的飞书 open_id（ou_ 开头；留空则现在给机器人发一句话自动获取）')
    if not oid:
        print('   请在 3 分钟内用飞书私聊这个机器人，随便发一句话……')
        oid = capture_open_id(js)
        print(f'   获取到：{oid}' if oid else '   没收到消息。以后可手工填 config.json 的 飞书.本人open_id。')
    c['飞书'].update({'启用': bool(oid), '本人open_id': oid})
    if oid and yes('feishu_autostart', '登录电脑时自动启动飞书收消息程序？'):
        autostart('feishu-sms', '天枢中台-飞书收短信', REPO / '脚本' / '飞书收短信.py')
    print('   请再确认这个应用已订阅「卡片回传交互」（长连接），否则卡片能推到飞书但点了没反应。'
          '后面合并规则时会自动接好飞书通道。注意：同一个飞书应用只能在一台电脑上收卡片点击。')
    return oid


# 10 手机聊天桥接 claude-to-im：在飞书等 IM 里直接和本机的 Claude Code 对话
def step_im_bridge(targets):
    step('10/13 手机聊天桥接 claude-to-im（可选）')
    dirs = [t / 'claude-to-im' for t in targets if (t / 'claude-to-im' / 'package.json').exists()]
    if not dirs:
        print('   claude-to-im 没装进 Agent 的 skill 目录（只有 Claude Code、Codex 能用，或上一步选了不覆盖），跳过。')
        return
    if not yes('im_bridge', '安装手机聊天桥接？（在飞书、微信等里直接和本机 Claude 对话、发文件和语音；npm 依赖约 400 MB）', False):
        print(f'   以后要用：在 {dirs[0]} 下按 skills/claude-to-im/NOTICE.md 安装，或重跑本向导。')
        return
    for d in dirs:
        # 核心库先装（它的 npm install 会顺带编译 dist），skill 再按 file: 依赖链过去并打包 daemon
        for cwd, args in ((d / 'vendor' / 'Claude-to-IM', ['install']), (d, ['install']), (d, ['run', 'build'])):
            print(f'   {cwd.name}：npm {" ".join(args)}……')
            r = subprocess.run([npm(), *args, '--no-fund', '--no-audit'] if args == ['install'] else [npm(), *args], cwd=cwd)
            if r.returncode:
                print(f'   没成功，请看上面的报错；可在 {cwd} 手动运行 npm {" ".join(args)}。')
                return
    tools = HOME / '.claude-to-im' / 'tools'
    tools.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dirs[0] / 'tools' / '识别飞书媒体.py', tools / '识别飞书媒体.py')
    start = 'pwsh -File "' + str(dirs[0] / 'scripts' / 'start-bridge.ps1') + '"' if IS_WIN else '/claude-to-im start'
    print('   装好了。接下来在 Claude Code 里输入 /claude-to-im setup，按提示填 IM 机器人的凭据（飞书要另建一个应用，'
          f'或复用前面的应用但不要与中台同时监听），再启动：{start}。'
          '\n   语音、视频识别要 ffmpeg 和前面装的 FunASR。')


TASK_PS = r'''param($Name, $Exe, $Script, $Dir)
$a = New-ScheduledTaskAction -Execute $Exe -Argument ('"' + $Script + '"') -WorkingDirectory $Dir
$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $Name -Action $a -Trigger $t -Settings $s -Force | Out-Null
Start-ScheduledTask -TaskName $Name
'''

LAUNCH_AGENT = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key><array><string>{python}</string><string>{script}</string></array>
  <key>WorkingDirectory</key><string>{cwd}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
'''


def autostart(key, title, script):
    """登录时自动启动常驻脚本并立即拉起：Windows 注册计划任务，macOS 写 LaunchAgent。"""
    if IS_WIN:
        r = run_ps(TASK_PS, title, PYW, script, REPO)
        print(f'   已注册计划任务「{title}」并启动' if r.returncode == 0 else f'   计划任务没建成：{r.stderr.strip()[-300:]}')
        return
    from xml.sax.saxutils import escape
    label = f'cn.tianshu.{key}'
    plist = HOME / 'Library' / 'LaunchAgents' / f'{label}.plist'
    plist.parent.mkdir(parents=True, exist_ok=True)
    (REPO / '日志').mkdir(exist_ok=True)
    plist.write_text(LAUNCH_AGENT.format(label=label, python=escape(str(PY)), script=escape(str(script)),
                                         cwd=escape(str(REPO)), log=escape(str(REPO / '日志' / f'{key}.err.log'))),
                     encoding='utf-8')
    subprocess.run(['launchctl', 'unload', str(plist)], capture_output=True)
    r = subprocess.run(['launchctl', 'load', '-w', str(plist)], capture_output=True, text=True)
    print(f'   已写 {plist} 并启动' if r.returncode == 0 else f'   LaunchAgent 没装上：{(r.stderr or r.stdout).strip()[-300:]}')


# 7 规则
def step_rules(c, agent, oid):
    step('7/9 合并规则到 agent-autoloop')
    path = AA_HOME / 'rules.json'
    if not path.exists() or not AA_PROGRAM.exists():
        print('   规则引擎没装，跳过。')
        return False
    cur = json.loads(path.read_text(encoding='utf-8'))
    ex = json.loads((REPO / 'rules.example.json').read_text(encoding='utf-8'))
    worker = next((a['worker'] for a in cur.get('agents', {}).values() if a.get('worker')), socket.gethostname().lower())
    off = {m for m in ('微信', '顾问单位', '飞书') if not c.get(m, {}).get('启用')}
    if not c.get('天枢令', {}).get('启用', True):
        off.add('天枢令')
    if not c['工具'].get('知识库刷新脚本'):
        off.add('知识库')
    drop = {name for m in off for name in MODULE_RULES[m]}
    # 用模板里全部规则名去替换旧规则：这样关掉模块后重跑，旧装的该模块规则也会被清掉
    names = {r['name'] for r in ex['rules']}
    rules = []
    for r in ex['rules']:
        if r['name'] in drop:
            continue
        r['cwd'] = REPO.as_posix()
        if not oid and 'channels' in r:
            r['channels'] = [ch for ch in r['channels'] if ch != 'feishu']
        rules.append(r)
    used = {r['to'] for r in rules}
    agents = {}
    for key, a in ex['agents'].items():
        if key not in used:
            continue
        a['worker'] = worker
        if key in ('assistant', 'assistant-full') and agent['kind'] == 'command':
            # 自选的命令行 Agent 权限由它自己的命令参数决定，access 不起作用
            a = {'name': a['name'], 'worker': worker, 'use': 'command', 'command': list(agent['command']),
                 'timeout': a.get('timeout', 120)}
        if a.get('command') and a['command'][0] == 'python':
            a['command'][0] = PY.as_posix()
        agents[key] = a
    channels = dict(ex.get('channels', {}))
    if oid:
        channels['feishu']['answerers'] = [oid]
    else:
        channels.pop('feishu', None)
    out = dict(cur)
    out['timezone'] = cur.get('timezone') or ex.get('timezone')
    out['askFirst'] = list(dict.fromkeys((cur.get('askFirst') or []) + (ex.get('askFirst') or [])))
    out['sources'] = {**cur.get('sources', {}), **ex.get('sources', {})}
    out['agents'] = {**cur.get('agents', {}), **agents}
    out['channels'] = {**cur.get('channels', {}), **channels}
    out['rules'] = [r for r in cur.get('rules', []) if r['name'] not in names] + rules
    backup = path.with_name(f'rules.json.bak-tianshu-{STAMP}')
    shutil.copy2(path, backup)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    chk = aa('check')
    if chk.returncode != 0:
        shutil.copy2(backup, path)
        print('   规则校验没通过，已恢复原规则：\n' + (chk.stdout + chk.stderr).strip()[-800:])
        return False
    print(f'   已合并 {len(rules)} 条规则（未启用模块跳过 {len(drop)} 条），校验通过；原规则备份在 {backup.name}')
    if oid:
        connect_feishu_channel(oid)
    return True


def connect_feishu_channel(oid):
    """接飞书通道（卡片推到飞书、在飞书里点选回答）。rules.json 那一半（通道名、谁能回答）上面合并规则时已写；
    这里写 agent-autoloop 的 config.json：通道密钥和本人 open_id，写完重启中台生效。"""
    path = AA_HOME / 'config.json'
    conf = json.loads(path.read_text(encoding='utf-8'))
    ch = conf.setdefault('channels', {}).setdefault('feishu', {})
    if ch.get('key') and ch.get('user') == oid:
        print('   飞书通道已接好')
        return
    if not ch.get('key'):
        r = aa('key', 'new', 'channel', 'feishu')
        key = (r.stdout or '').strip().splitlines()[-1:] if r.returncode == 0 else []
        if not key:
            print('   飞书通道密钥没拿到，卡片暂时推不到飞书：' + (r.stdout + r.stderr).strip()[-300:])
            return
        ch['key'] = key[0].strip()
    ch['user'] = oid
    shutil.copy2(path, path.with_name(f'config.json.bak-tianshu-{STAMP}'))
    path.write_text(json.dumps(conf, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if ANSWERS.get('engine_no_service'):
        print('   飞书通道已写入中台配置；中台没装成服务，下次运行 agent-autoloop up 时生效。')
        return
    r = aa('service', 'install')
    print('   飞书通道已接好，中台已重启，晨报晚报和待决定卡片会推到飞书。' if r.returncode == 0
          else '   飞书通道已写入，但中台重启没成功，请运行 agent-autoloop service install：' + (r.stdout + r.stderr).strip()[-300:])


# 8 面板
SHORTCUT_PS = r'''param($Lnk, $Exe, $Arg, $Dir)
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($Lnk)
$s.TargetPath = $Exe; $s.Arguments = $Arg; $s.WorkingDirectory = $Dir; $s.Save()
'''


PANEL_COMMAND = '''#!/bin/sh
# 天枢中台面板：双击启动本机面板并打开浏览器；面板已在运行时只打开浏览器。关掉这个终端窗口即停止面板
cd {repo}
exec {python} 面板/server.py
'''


def step_panel():
    step('8/9 面板')
    server = REPO / '面板' / 'server.py'
    if not yes('panel_shortcut', '在桌面放一个「天枢中台面板」快捷方式？'):
        print(f'   以后运行 {PY} {server} 打开面板。')
        return
    if IS_WIN:
        lnk = desktop_dir() / '天枢中台面板.lnk'
        r = run_ps(SHORTCUT_PS, lnk, PYW, f'"{server}"', REPO)
        print(f'   已放在 {lnk}' if r.returncode == 0 and lnk.exists() else f'   快捷方式没建成：{r.stderr.strip()[-300:]}')
        return
    cmd = desktop_dir() / '天枢中台面板.command'
    cmd.write_text(PANEL_COMMAND.format(repo=shlex.quote(str(REPO)), python=shlex.quote(str(PY))), encoding='utf-8')
    cmd.chmod(0o755)
    print(f'   已放在 {cmd}（双击启动；第一次若提示无法验证开发者，按住 control 点它选「打开」）')


# 9 自检
def step_selftest(has_backend):
    step('9/9 自检')
    checks = [('台账', [PY, REPO / '脚本' / 'ledger.py', 'active'])] if has_backend else []
    checks.append(('晨报', [PY, REPO / '脚本' / '晨报.py']))
    for label, cmd in checks:
        r = subprocess.run(list(map(str, cmd)), capture_output=True, text=True, encoding='utf-8', errors='replace',
                           cwd=REPO)
        first = (r.stdout.strip() or r.stderr.strip()).splitlines()[:1]
        print(f'   {label}：{"通过" if r.returncode == 0 else "失败"}  {first[0][:120] if first else ""}')
    if has_backend and yes('import_dirs', '现在扫描已有的案件文件夹，生成导入预览表？（只读文件夹，不写台账）', True):
        subprocess.run([str(PY), str(REPO / '脚本' / '导入文件夹.py'), '扫描'], cwd=REPO)
        print('   复核 案件导入预览.xlsx 后运行：' + ('.venv\\Scripts\\python 脚本\\导入文件夹.py 写入' if IS_WIN
                                                 else '.venv/bin/python 脚本/导入文件夹.py 写入'))
    if AA_PROGRAM.exists():
        print('   规则引擎：' + (aa('rules', 'explain').stdout.strip().splitlines() or ['读不到规则'])[0][:160])
    print('\n装好了。规则引擎装成系统服务的会在登录后自动运行；装时选了不装服务的，运行 agent-autoloop up 启动。'
          '\n可选组件（MinerU 识别扫描件、FunASR 语音转写、微信）的安装见 README「可选组件」一节。')


def main():
    ap = argparse.ArgumentParser(description='天枢中台安装向导')
    ap.add_argument('--answers', help='应答文件（JSON），预填全部提问')
    a = ap.parse_args()
    if a.answers:
        ANSWERS.update(json.loads(Path(a.answers).read_text(encoding='utf-8')))
    if ANSWERS.get('install_dry_run'):
        DRY.append('--dry-run')
    print(f'天枢中台安装向导（仓库：{REPO}）')
    c = step_config()
    has_backend = step_backend(c)
    agent = step_agent()
    step_engine(agent)
    targets = step_skills(agent)
    step_funasr(c)
    step_mineru(targets)
    step_wechat(c)
    oid = step_feishu(c)
    step_im_bridge(targets)
    save_config(c)
    step_rules(c, agent, oid)
    step_panel()
    step_selftest(has_backend)


if __name__ == '__main__':
    main()

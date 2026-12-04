"""从本仓库生成可上传 SkillHub（skillhub.cn）的完整版。

用法：python 工具/生成SkillHub版.py <输出目录> [--version 1.1.0]
推荐：加 --entry 生成安装入口及同名 zip，完整程序从 GitHub 固定提交获取。

SkillHub 只收部分文本类型，拒收 .gitignore、无扩展名文件、脚本类（.ps1、.cmd 等）和点开头的路径。
本脚本不改源码，只在副本里改名：不收的文件加 .skillhub.txt 后缀，点开头的目录或文件名改成 dot_ 开头，
对应关系写进 还原清单.json；超过 200 个文件时，附带 skill 从文件最多的起依次合成 合包-<名>.json（base64）；取用时按 SKILL.md 里的一条 PowerShell 命令还原，得到与 GitHub 完全相同的程序。
.gitignore 不打包；图文介绍的配图不打包，改为引用 GitHub 上的原图。
"""
import argparse
import base64
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
import zipfile
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
REPO = Path(__file__).resolve().parent.parent
ALLOWED = {'.md', '.txt', '.json', '.py', '.js'}
SUFFIX = '.skillhub.txt'
MANIFEST = '还原清单.json'
MAX_FILES = 200
MAX_BYTES = 10_000_000
ENTRY = '''
# 天枢中台

这是天枢中台 {version} 的 SkillHub 安装入口。为遵守最多 200 个文件的限制，完整程序保存在 [GitHub]({github})，首次安装需要联网下载；本包不包含程序源码，不需要还原文件名。

## 安装或升级

1. 先确认程序目录。用户已指定的沿用；新安装默认 Windows 用 `%USERPROFILE%/tianshu-legal-hub`，macOS 用 `~/tianshu-legal-hub`。命令中的 `<程序目录>` 要替换为实际绝对路径。不要在本 skill 目录里安装。
2. 新安装且目标目录不存在时，按顺序运行：

```text
git clone --no-checkout {github}.git "<程序目录>"
git -C "<程序目录>" checkout --detach {commit}
git -C "<程序目录>" rev-parse HEAD
```

最后输出必须为 `{commit}`。这是本包对应的固定源码版本，不随主分支更新而改变。

没有 Git 时，下载 [同一版本的完整源码 zip]({github}/archive/{commit}.zip)，解压后将其中的程序根目录放到选定位置。下载失败时报告网络问题，不声称安装成功。

3. 如果程序目录已经存在，先检查配置、未提交修改及版本。Git 仓库用 `git status --short` 查看本地改动，获取远端后再切换到上述固定提交；有改动时先备份并处理冲突，不强制覆盖。普通文件夹安装的，先备份已有程序再合并新源码，保留 `config.json`、`.venv`、日志、报告及本机凭据；不要直接覆盖同名配置。用户已装更新版本且仅要求排错时，不降级。
4. 获取后，先读**程序目录**的 `AGENTS.md` 和 `SKILL.md`，照其安装流程继续。Windows 双击 `安装.cmd` 或运行 `install.ps1`；macOS 在程序目录运行 `sh install.sh`。后续手册、脚本和附带技能的相对路径都以程序目录为准。
5. 安装向导会创建本机环境、下载依赖，并按用户选择配置可选服务。已有答案直接使用，其余影响配置的选项由用户回答，不编造账号、密钥或目录。完成后按程序内自检核实结果，分别说明已安装、未配置和未验证的功能。

## 已安装程序的使用与排错

先定位用户实际使用的程序目录，再读该目录的 `SKILL.md`，按对应的改配置、看状态、排错流程执行。安装入口目录本身没有面板或业务脚本。用户只问状态时，不重新下载安装。

案件、合同、微信数据和凭据只按用户授权处理，不上传 GitHub 或 SkillHub；对外发文、提交和删除仍按程序的确认规则执行。

本次功能和已知限制见 [更新说明](更新说明.md)。macOS 尚未真机验证。项目自有部分采用 MIT，见 [许可](LICENSE.txt)；完整源码附带的第三方组件保留其原许可。
'''
BUNDLE = '合包-{}.json'
# PowerShell 5.1 的 ConvertFrom-Json 最多读约 2M 字符，每个合包控制在这以下
MAX_BUNDLE = 1_900_000
RESTORE = ("$m = Get-Content -Raw -Encoding UTF8 .\\还原清单.json | ConvertFrom-Json; "
           "foreach ($p in $m.PSObject.Properties) { $d = Split-Path $p.Value; "
           "if ($d) { New-Item -ItemType Directory -Force $d | Out-Null }; "
           "Move-Item -LiteralPath $p.Name -Destination $p.Value -Force }; Remove-Item .\\还原清单.json; "
           "foreach ($f in Get-ChildItem .\\合包-*.json) { $b = Get-Content -Raw -Encoding UTF8 $f.FullName | ConvertFrom-Json; "
           "foreach ($p in $b.PSObject.Properties) { $d = Split-Path $p.Name; "
           "if ($d) { New-Item -ItemType Directory -Force $d | Out-Null }; "
           "[IO.File]::WriteAllBytes((Join-Path $PWD.Path $p.Name), [Convert]::FromBase64String($p.Value)) }; "
           "Remove-Item $f.FullName }")
# macOS 自带 python3，用它还原，并把 shell 脚本恢复为可执行
RESTORE_MAC = ("python3 -c \"import json,os,shutil,glob,base64; m=json.load(open('还原清单.json',encoding='utf-8')); "
               "[(os.makedirs(os.path.dirname(v) or '.',exist_ok=True), shutil.move(k,v), "
               "v.endswith(('.sh','.command')) and os.chmod(v,0o755)) for k,v in m.items()]; os.remove('还原清单.json'); "
               "[(os.makedirs(os.path.dirname(k) or '.',exist_ok=True), open(k,'wb').write(base64.b64decode(v)), "
               "k.endswith(('.sh','.command')) and os.chmod(k,0o755)) "
               "for f in glob.glob('合包-*.json') for k,v in json.load(open(f,encoding='utf-8')).items()]; "
               "[os.remove(f) for f in glob.glob('合包-*.json')]\"")
GUIDE = '''
## 首次使用：把程序放到工作目录

本 skill 自带完整程序。为符合 SkillHub 的文件类型和文件数限制，安装脚本、网页面板等文件打包时改了名，附带的部分 skill 合成了 `合包-*.json`，用前要还原：

1. 问用户把程序放在哪，没有偏好用 `%USERPROFILE%\\tianshu-legal-hub`（macOS 用 `~/tianshu-legal-hub`）。不要直接在 skill 目录里运行：安装会在程序目录里建虚拟环境、日志和报告。
2. 把本 skill 目录（这份 SKILL.md 所在的文件夹）整个复制过去：Windows 用 `Copy-Item -Recurse -Force "<skill 目录>\\*" "<程序目录>"`，macOS 用 `cp -R "<skill 目录>/." "<程序目录>"`。
3. 在程序目录运行下面这条命令，按 `还原清单.json` 把文件改回原名，并把 `合包-*.json` 里的文件解出来。Windows 用 PowerShell（5.1 和 7 都可以）：

```powershell
{restore}
```

macOS 在终端运行：

```sh
{restore_mac}
```

4. 之后照下文「安装」继续。以后 SkillHub 上有新版本，重复 2、3 两步覆盖程序文件（`config.json`、`.venv`、日志和报告不在包里，不受影响），再重跑安装向导。

同一套程序也在 GitHub：{github}，用 `git clone` 取得的无需还原。
'''


def tracked_files():
    """git 跟踪的文件，加上还没提交、也没被 .gitignore 排除的新文件；工作区里已删除的不打包。"""
    if (REPO / '.git').exists():
        out = subprocess.run(['git', '-C', str(REPO), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                             capture_output=True, check=True).stdout
        return sorted({p for p in out.decode('utf-8').split('\0') if p and (REPO / p).is_file()})
    sys.exit('本脚本按 git 跟踪的文件打包，请在 git 仓库里运行。')


def github_repo():
    url = subprocess.run(['git', '-C', str(REPO), 'remote', 'get-url', 'origin'], capture_output=True,
                         text=True).stdout.strip()
    m = re.search(r'github\.com[/:]([^/]+/[^/.]+)', url)
    return m[1] if m else ''


def target(rel):
    """返回 (打包后的相对路径, 是否需要还原)。"""
    parts = rel.split('/')
    renamed = ['dot_' + p[1:] if p.startswith('.') else p for p in parts]
    name = parts[-1]
    if rel == 'LICENSE':
        return 'LICENSE.txt', False
    ext = Path(name).suffix.lower() if not name.startswith('.') else ''
    new = '/'.join(renamed)
    if ext not in ALLOWED:
        new += SUFFIX
    return new, new != rel


def build_entry(out, version, gh):
    if not gh:
        sys.exit('未找到 GitHub 远端，不能生成下载入口。')
    commit = subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip()
    source = (REPO / 'SKILL.md').read_text(encoding='utf-8')
    frontmatter = source.split('---', 2)[1]
    if version:
        frontmatter = re.sub(r'^version: .*$', f'version: {version}', frontmatter, flags=re.M)
    version = re.search(r'^version: (.*)$', frontmatter, re.M)[1]
    out.mkdir(parents=True, exist_ok=True)
    body = ENTRY.format(version=version, github=f'https://github.com/{gh}', commit=commit)
    (out / 'SKILL.md').write_text('---' + frontmatter + '---\n' + body, encoding='utf-8')
    shutil.copy2(REPO / 'LICENSE', out / 'LICENSE.txt')
    shutil.copy2(REPO / '更新说明.md', out / '更新说明.md')
    notes = out / '更新说明.md'
    text = notes.read_text(encoding='utf-8')
    text = re.sub(r'^- \*\*从 SkillHub 取得的\*\*：.*$',
                  '- **从 SkillHub 取得的**：新版为安装入口，按本包 SKILL.md 获取固定版本的完整源码，再运行安装向导；升级前备份并保留已有配置和数据。',
                  text, flags=re.M)
    notes.write_text(text, encoding='utf-8')
    files = sorted(p for p in out.rglob('*') if p.is_file())
    size = sum(p.stat().st_size for p in files)
    if len(files) > MAX_FILES or size > MAX_BYTES:
        sys.exit('安装入口超出 SkillHub 文件数量或体积限制。')
    archive = out.parent / (out.name + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in files:
            z.write(path, path.relative_to(out).as_posix())
    print(f'上传包：{archive}\n文件 {len(files)} 个，解压后 {size} 字节\n源码提交：{commit}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--version')
    ap.add_argument('--entry', action='store_true', help='生成从 GitHub 固定版本下载程序的轻量安装入口及 zip')
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out == REPO or out in REPO.parents:
        sys.exit('输出目录不能是源码目录或其上级目录。')
    if out.exists():
        if any(out.iterdir()) and not (out / 'SKILL.md').exists():
            sys.exit(f'{out} 不是空目录，也不像之前生成的 SkillHub 版，为免误删请换一个目录。')
        shutil.rmtree(out)
    gh = github_repo()
    if a.entry:
        build_entry(out, a.version, gh)
        return
    raw = f'https://raw.githubusercontent.com/{gh}/main/' if gh else ''
    manifest, skipped, rels = {}, [], []
    for rel in tracked_files():
        name = rel.split('/')[-1]
        if name == '.gitignore' or (rel.startswith('docs/') and rel.lower().endswith('.png')):
            skipped.append(rel)
        else:
            rels.append(rel)
    # 超过文件数上限时，把附带 skill 按文件多少依次合成一个 合包 JSON（base64），还原时解出
    groups = Counter('/'.join(r.split('/')[:2]) for r in rels if r.startswith('skills/') and r.count('/') >= 2)
    bundles, count = {}, len(rels) + 1
    for g, n in groups.most_common():
        if count <= MAX_FILES:
            break
        bundles[g] = {}
        count -= n - 1
    for rel in rels:
        g = '/'.join(rel.split('/')[:2])
        if g in bundles:
            bundles[g][rel] = base64.b64encode((REPO / rel).read_bytes()).decode('ascii')
            continue
        new, restore = target(rel)
        dst = out / new
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst)
        if restore:
            manifest[new] = rel
    too_big = []
    for g, files in bundles.items():
        text = json.dumps(files, ensure_ascii=False, indent=0)
        (out / BUNDLE.format(g.split('/')[1])).write_text(text, encoding='utf-8')
        if len(text) > MAX_BUNDLE:
            too_big.append(g)
    # 配图改引用 GitHub 原图
    quote = lambda p: urllib.parse.quote(p)
    for md in [out / 'README.md', *out.glob('docs/**/*.md')]:
        t = md.read_text(encoding='utf-8')
        base = md.parent.relative_to(out).as_posix()
        t = re.sub(r'\]\(((?!https?://)[^)\s]+\.png)\)',
                   lambda m: '](' + raw + quote(str(Path(base, m[1]).as_posix()).lstrip('./')) + ')' if raw else m[0], t)
        t = t.replace('](LICENSE)', '](LICENSE.txt)')
        md.write_text(t, encoding='utf-8')
    # SKILL.md：加首次使用说明，按需改版本号
    sk = out / 'SKILL.md'
    t = sk.read_text(encoding='utf-8')
    if a.version:
        t = re.sub(r'^version: .*$', f'version: {a.version}', t, count=1, flags=re.M)
    guide = GUIDE.replace('{restore_mac}', RESTORE_MAC).replace('{restore}', RESTORE) \
        .replace('{github}', f'https://github.com/{gh}' if gh else 'GitHub')
    # 用函数替换：说明里有 \t、\还 这类反斜杠，直接当替换串会被 re 当成转义
    t = re.sub(r'\n## 安装\n', lambda m: guide + '\n## 安装\n', t, count=1)
    sk.write_text(t, encoding='utf-8')
    (out / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')

    # 自检：扩展名、点开头路径、层级、体积、文本编码
    files = [f for f in out.rglob('*') if f.is_file()]
    bad = [f.relative_to(out).as_posix() for f in files
           if f.suffix.lower() not in ALLOWED or any(p.startswith('.') for p in f.relative_to(out).parts)]
    not_utf8 = []
    for f in files:
        try:
            f.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            not_utf8.append(f.relative_to(out).as_posix())
    depth = max(len(f.relative_to(out).parts) for f in files)
    size = sum(f.stat().st_size for f in files)
    print(f'输出：{out}')
    print(f'文件 {len(files)} 个，{size / 1024:.0f} KB，最深 {depth} 层；改名待还原 {len(manifest)} 个，未打包 {len(skipped)} 个')
    for k, v in manifest.items():
        print(f'   {k}  ←  {v}')
    for g, fs in bundles.items():
        print(f'   {BUNDLE.format(g.split("/")[1])}  ←  {g}（{len(fs)} 个文件）')
    print('不合规文件：', bad or '无', '｜非 UTF-8 文本：', not_utf8 or '无')
    print('版本：', re.search(r'^version: (.*)$', t, re.M)[1])
    over_limit = len(files) > MAX_FILES or size > MAX_BYTES
    if over_limit:
        print('超过 SkillHub 的 200 文件或 10 MB 限制，请加 --entry 生成安装入口。')
    if too_big:
        print('合包超过 PowerShell 5.1 能读的大小：', too_big)
    if bad or not_utf8 or over_limit or too_big:
        sys.exit(1)
    archive = out.parent / (out.name + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for path in sorted(files):
            z.write(path, path.relative_to(out).as_posix())
    print(f'上传包：{archive}（{archive.stat().st_size / 1024:.0f} KB）')


if __name__ == '__main__':
    main()

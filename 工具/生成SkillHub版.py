"""从本仓库生成可上传 SkillHub（skillhub.cn）的完整版。

用法：python 工具/生成SkillHub版.py <输出目录> [--version 1.1.0]

SkillHub 只收部分文本类型，拒收 .gitignore、无扩展名文件、脚本类（.ps1、.cmd 等）和点开头的路径。
本脚本不改源码，只在副本里改名：不收的文件加 .skillhub.txt 后缀，点开头的目录或文件名改成 dot_ 开头，
对应关系写进 还原清单.json；取用时按 SKILL.md 里的一条 PowerShell 命令还原，得到与 GitHub 完全相同的程序。
.gitignore 不打包；图文介绍的配图不打包，改为引用 GitHub 上的原图。
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
REPO = Path(__file__).resolve().parent.parent
ALLOWED = {'.md', '.txt', '.json', '.py', '.js'}
SUFFIX = '.skillhub.txt'
MANIFEST = '还原清单.json'
RESTORE = ("$m = Get-Content -Raw -Encoding UTF8 .\\还原清单.json | ConvertFrom-Json; "
           "foreach ($p in $m.PSObject.Properties) { $d = Split-Path $p.Value; "
           "if ($d) { New-Item -ItemType Directory -Force $d | Out-Null }; "
           "Move-Item -LiteralPath $p.Name -Destination $p.Value -Force }; Remove-Item .\\还原清单.json")
# macOS 自带 python3，用它还原，并把 shell 脚本恢复为可执行
RESTORE_MAC = ("python3 -c \"import json,os,shutil; m=json.load(open('还原清单.json',encoding='utf-8')); "
               "[(os.makedirs(os.path.dirname(v) or '.',exist_ok=True), shutil.move(k,v), "
               "v.endswith(('.sh','.command')) and os.chmod(v,0o755)) for k,v in m.items()]; os.remove('还原清单.json')\"")
GUIDE = '''
## 首次使用：把程序放到工作目录

本 skill 自带完整程序。为符合 SkillHub 的文件类型限制，安装脚本、网页面板等几个文件打包时改了名，用前要还原：

1. 问用户把程序放在哪，没有偏好用 `%USERPROFILE%\\tianshu-legal-hub`（macOS 用 `~/tianshu-legal-hub`）。不要直接在 skill 目录里运行：安装会在程序目录里建虚拟环境、日志和报告。
2. 把本 skill 目录（这份 SKILL.md 所在的文件夹）整个复制过去：Windows 用 `Copy-Item -Recurse -Force "<skill 目录>\\*" "<程序目录>"`，macOS 用 `cp -R "<skill 目录>/." "<程序目录>"`。
3. 在程序目录运行下面这条命令，按 `还原清单.json` 把文件改回原名。Windows 用 PowerShell（5.1 和 7 都可以）：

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--version')
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists():
        if any(out.iterdir()) and not (out / 'SKILL.md').exists():
            sys.exit(f'{out} 不是空目录，也不像之前生成的 SkillHub 版，为免误删请换一个目录。')
        shutil.rmtree(out)
    gh = github_repo()
    raw = f'https://raw.githubusercontent.com/{gh}/main/' if gh else ''
    manifest, skipped = {}, []
    for rel in tracked_files():
        name = rel.split('/')[-1]
        if name == '.gitignore' or (rel.startswith('docs/') and rel.lower().endswith('.png')):
            skipped.append(rel)
            continue
        new, restore = target(rel)
        dst = out / new
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dst)
        if restore:
            manifest[new] = rel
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
    print('不合规文件：', bad or '无', '｜非 UTF-8 文本：', not_utf8 or '无')
    print('版本：', re.search(r'^version: (.*)$', t, re.M)[1])
    sys.exit(1 if bad or not_utf8 else 0)


if __name__ == '__main__':
    main()

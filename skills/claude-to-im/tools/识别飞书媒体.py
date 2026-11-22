"""本地飞书媒体预处理。stdin 输入 JSON，stdout 只输出结果 JSON。

由桥接核心库（vendor/Claude-to-IM 的 feishu-media.ts）调用，安装向导把本文件复制到 ~/.claude-to-im/tools/。
视频均匀抽帧、音视频经本机 FunASR 转写（需 ffmpeg、ffprobe）；非 PNG/JPEG/WebP 图片转成 PNG 交给模型看。
FunASR 服务没开时按下列顺序找服务脚本拉起来：环境变量 CTI_FUNASR_SERVER，天枢中台仓库或各 Agent 目录里的
funasr-transcribe skill；运行它的 Python 优先用安装向导建的 ~/.funasr-local/venv。只启动现有环境，不装依赖、不下模型。
"""
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import urllib.error

API = os.environ.get('CTI_FUNASR_URL', 'http://127.0.0.1:8765').rstrip('/')
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
HOME = Path.home()


def command(args, timeout=90):
    return subprocess.run(args, check=True, capture_output=True, timeout=timeout,
                          creationflags=FLAGS).stdout


def funasr_server():
    here = Path(__file__).resolve()
    cands = [os.environ.get('CTI_FUNASR_SERVER', '')]
    # 本文件在仓库 skills/claude-to-im/tools/ 下时，同仓库的 funasr-transcribe
    cands += [str(p / 'funasr-transcribe' / 'scripts' / 'server.py') for p in here.parents if p.name == 'skills']
    cands += [str(HOME / d / 'skills' / 'funasr-transcribe' / 'scripts' / 'server.py') for d in ('.claude', '.codex', '.agents')]
    return next((Path(c) for c in cands if c and Path(c).is_file()), None)


def funasr_python():
    venv = HOME / '.funasr-local' / 'venv'
    py = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    return str(py) if py.is_file() else sys.executable


def ensure_asr():
    def health():
        with urllib.request.urlopen(API + '/health', timeout=3) as response:
            info = json.load(response)
        if info.get('service') != 'FunASR Transcribe' or info.get('status') != 'ok':
            raise RuntimeError('8765 端口不是可用的 FunASR 服务，未改动现有服务')
    try:
        health()
        return
    except urllib.error.URLError:
        pass
    script = funasr_server()
    if not script:
        raise RuntimeError('未找到本地 FunASR 服务脚本（funasr-transcribe skill）')
    log_path = HOME / '.claude-to-im' / 'logs' / 'media-asr.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('ab') as log:
        process = subprocess.Popen([funasr_python(), str(script), '--host', '127.0.0.1',
                                    '--port', API.rsplit(':', 1)[-1], '--idle-timeout', '600'],
                                   stdout=log, stderr=log, creationflags=FLAGS)
    for _ in range(60):
        if process.poll() is not None:
            raise RuntimeError('FunASR 启动失败，请检查 media-asr.log')
        time.sleep(1)
        try:
            health()
            return
        except urllib.error.URLError:
            continue
    raise RuntimeError('FunASR 启动超时')


def process_media(request):
    source = Path(request['path']).resolve(strict=True)
    result = {'notes': [], 'frames': []}
    output = source.parent / (source.stem + '-识别')
    output.mkdir(exist_ok=True)
    if request.get('type', '').startswith('image/'):
        destination = output / 'image.png'
        try:
            from PIL import Image
        except ImportError:
            # 桥接用系统 python3 调本脚本，那里常没装 Pillow（macOS 尤其），改用 ffmpeg 取首帧转 PNG
            command(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-frames:v', '1', str(destination)])
            result['frames'].append({'path': str(destination), 'label': '图片'})
            return result
        with Image.open(source) as image:
            image.seek(0)
            image.convert('RGB').save(destination)
            result['frames'].append({'path': str(destination), 'label': '图片'})
            if getattr(image, 'n_frames', 1) > 1:
                result['notes'].append('动态图仅读取首帧，未分析完整动画。')
        return result
    probe = json.loads(command(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(source)], 20))
    streams = probe.get('streams', [])
    has_audio = any(s.get('codec_type') == 'audio' for s in streams)
    has_video = any(s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic') for s in streams)
    duration = float(probe.get('format', {}).get('duration') or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError('无法确认媒体时长，未自动识别')
    if duration > 1200:
        result['notes'].append(f'媒体时长 {duration:.0f} 秒，超过自动处理的 20 分钟上限；已保留文件，需要分段识别，尚未转录或抽帧。')
        return result
    if has_video and request.get('frames', True):
        try:
            count = min(6, max(1, math.ceil(duration / 3)))
            for i in range(count):
                at = duration * (i + 0.5) / count
                destination = output / f'frame-{i+1}.jpg'
                command(['ffmpeg', '-v', 'error', '-y', '-ss', str(at), '-i', str(source),
                         '-frames:v', '1', '-vf', 'scale=1280:1280:force_original_aspect_ratio=decrease', str(destination)])
                if destination.is_file():
                    result['frames'].append({'path': str(destination), 'label': f'{at:.2f} 秒'})
            result['notes'].append(f'视频全长 {duration:.2f} 秒；仅均匀抽取 {len(result["frames"])} 帧，不代表已逐帧观看，可能遗漏短暂画面。')
        except Exception as error:
            result['notes'].append('视频抽帧失败：' + type(error).__name__)
    if request.get('transcribe', True):
        if not has_audio:
            result['notes'].append('未发现音轨，未进行语音转写。')
        else:
            wav = output / 'audio.wav'
            try:
                command(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-vn', '-ac', '1', '-ar', '16000', str(wav)])
                ensure_asr()
                transcript_path = output / '转写.md'
                body = {'file_path': str(wav), 'output_path': str(transcript_path),
                        'diarize': False, 'extract_slides': False}
                req = urllib.request.Request(API + '/transcribe', data=json.dumps(body).encode(),
                                             headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(req, timeout=300) as response:
                    data = json.load(response)
                if not data.get('success'):
                    raise RuntimeError(str(data.get('error') or 'FunASR 未返回成功结果'))
                text = (data.get('text') or '').strip()
                result['transcript'] = text[:24000]
                result['transcript_path'] = str(transcript_path)
                result['notes'].append('本地语音自动转写，未做说话人区分；姓名、金额和日期可能误识别。')
                if not text:
                    result['notes'].append('未识别出可用文字，不能据此判断原音频没有讲话。')
                if len(text) > 24000:
                    result['notes'].append('当前注入文字已截断，完整转写请读取转写文件。')
            except Exception as error:
                result['notes'].append('语音转写失败，未识别音频内容：' + str(error)[:240])
            finally:
                wav.unlink(missing_ok=True)
    return result


if __name__ == '__main__':
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        result = process_media(json.load(sys.stdin))
    except Exception as error:
        result = {'notes': ['媒体预处理失败，不能声称已识别：' + str(error)[:240]], 'frames': []}
    print(json.dumps(result, ensure_ascii=False))

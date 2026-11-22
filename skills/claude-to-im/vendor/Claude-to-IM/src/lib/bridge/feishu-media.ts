import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import type { FileAttachment } from './types.js';

type SavedFile = { filePath: string; name: string; type: string };
type MediaResult = { notes?: string[]; transcript?: string; transcript_path?: string; frames?: Array<{ path: string; label: string }> };

export function mediaOptions(text: string) {
  const skip = /(?:只|仅)(?:保存|转发|发送|收下)|(?:不要|无需)(?:识别|分析|处理)/.test(text);
  return {
    skip,
    transcribe: !/(?:只|仅)(?:看|分析)(?:画面|图像)|(?:不要|无需)(?:转写|转录|识别声音)/.test(text),
    frames: !/(?:只|仅)(?:转写|转录|听|识别语音)|(?:不要|无需)(?:抽帧|分析画面)/.test(text),
  };
}

function runHelper(request: unknown, signal?: AbortSignal): Promise<MediaResult> {
  return new Promise((resolve, reject) => {
    const script = path.join(os.homedir(), '.claude-to-im', 'tools', '识别飞书媒体.py');
    const python = process.env.CTI_MEDIA_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
    const child = spawn(python, ['-X', 'utf8', script], { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'], signal });
    let output = '';
    const timer = setTimeout(() => { child.kill(); reject(new Error('媒体处理超时')); }, 480000);
    child.stdout.on('data', chunk => {
      output += chunk.toString();
      if (output.length > 2_000_000) { child.kill(); reject(new Error('媒体处理输出超限')); }
    });
    child.stderr.resume();
    child.on('error', error => { clearTimeout(timer); reject(error); });
    child.stdin.on('error', () => { /* 子进程退出由 close/error 处理。 */ });
    child.on('close', code => {
      clearTimeout(timer);
      try { if (code !== 0) throw new Error(`媒体处理退出码 ${code}`); resolve(JSON.parse(output)); }
      catch (error) { reject(error); }
    });
    child.stdin.end(JSON.stringify(request));
  });
}

export async function prepareFeishuMedia(saved: SavedFile[], text: string, signal?: AbortSignal) {
  const notes: string[] = [];
  const images: FileAttachment[] = [];
  const options = mediaOptions(text);
  if (options.skip) return { notes, images, replaced: new Set<string>() };
  const replaced = new Set<string>();
  for (const file of saved) {
    if (!/^(audio|video|image)\//.test(file.type)) continue;
    if (['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) continue;
    try {
      const result = await runHelper({ path: file.filePath, type: file.type, ...options }, signal);
      if (signal?.aborted) throw new Error('已取消媒体处理');
      const frameLabels: string[] = [];
      for (const frame of result.frames || []) {
        const data = fs.readFileSync(frame.path);
        images.push({ id: crypto.randomUUID(), name: path.basename(frame.path), type: frame.path.endsWith('.png') ? 'image/png' : 'image/jpeg', size: data.length, data: data.toString('base64') });
        frameLabels.push(`${frame.label} (${frame.path})`);
      }
      if (file.type.startsWith('image/') && frameLabels.length) replaced.add(file.filePath);
      notes.push(JSON.stringify({ file: file.name, ...result, frames: frameLabels }));
    } catch (error) {
      if (signal?.aborted) throw error;
      notes.push(JSON.stringify({ file: file.name, error: String(error), recognized: false }));
    }
  }
  return { notes, images, replaced };
}

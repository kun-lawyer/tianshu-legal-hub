import path from 'node:path';

const types: Record<string, string> = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', bmp: 'image/bmp',
  ogg: 'audio/ogg', opus: 'audio/ogg', wav: 'audio/wav', mp3: 'audio/mpeg', m4a: 'audio/mp4', flac: 'audio/flac', aac: 'audio/aac',
  mp4: 'video/mp4', mov: 'video/quicktime', webm: 'video/webm', mkv: 'video/x-matroska', avi: 'video/x-msvideo',
  pdf: 'application/pdf', docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
};

export function fileInfo(data: Buffer, originalName: string, kind: string, fallback: string) {
  const safe = path.win32.basename(originalName || '').replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(-160);
  const declared = path.extname(safe).slice(1).toLowerCase();
  const head = data.subarray(0, 16).toString('latin1');
  let ext = '';
  if (data.subarray(0, 8).equals(Buffer.from([137,80,78,71,13,10,26,10]))) ext = 'png';
  else if (data[0] === 255 && data[1] === 216 && data[2] === 255) ext = 'jpg';
  else if (head.startsWith('GIF8')) ext = 'gif';
  else if (head.startsWith('RIFF') && head.slice(8,12) === 'WEBP') ext = 'webp';
  else if (head.startsWith('RIFF') && head.slice(8,12) === 'WAVE') ext = 'wav';
  else if (head.startsWith('RIFF') && head.slice(8,12) === 'AVI ') ext = 'avi';
  else if (head.startsWith('BM')) ext = 'bmp';
  else if (head.startsWith('OggS')) ext = 'ogg';
  else if (head.startsWith('fLaC')) ext = 'flac';
  else if (head.startsWith('ID3') || (data[0] === 255 && (data[1] & 0xe0) === 0xe0)) ext = declared === 'aac' ? 'aac' : 'mp3';
  else if (head.slice(4,8) === 'ftyp') ext = kind === 'audio' || declared === 'm4a' ? 'm4a' : declared === 'mov' ? 'mov' : 'mp4';
  else if (head.startsWith('%PDF-')) ext = 'pdf';
  else if (data.subarray(0,4).equals(Buffer.from([0x1a,0x45,0xdf,0xa3]))) ext = declared === 'webm' ? 'webm' : 'mkv';
  // 未识别的二进制保留原扩展名，不假定它一定是图片或音视频。
  ext ||= declared || 'bin';
  const compatible = declared === ext || (declared === 'jpeg' && ext === 'jpg') || (declared === 'opus' && ext === 'ogg');
  const name = safe ? compatible ? safe : `${path.parse(safe).name}.${ext}` : `${fallback}.${ext}`;
  return { name, type: types[ext] || 'application/octet-stream' };
}

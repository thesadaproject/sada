import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const target = process.argv[2] || (process.platform === 'win32' ? 'win' : 'mac');

async function download(url, dest) {
  let res;
  for (let attempt = 1; ; attempt++) {
    try {
      res = await fetch(url, { redirect: 'follow' });
      if (res.ok) break;
      if (res.status < 500 && res.status !== 429) throw new Error(`Download failed (${res.status}) for ${url}`);
      if (attempt >= 4) throw new Error(`Download failed (${res.status}) for ${url}`);
    } catch (err) {
      if (attempt >= 4 || err.message.startsWith('Download failed (4')) throw err;
    }
    console.warn(`Download attempt ${attempt} failed for ${url}, retrying in ${attempt * 15}s`);
    await new Promise((r) => setTimeout(r, attempt * 15000));
  }
  const buf = Buffer.from(await res.arrayBuffer());
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.writeFileSync(dest, buf);
}

async function fetchWin() {
  const outDir = path.resolve(__dirname, '..', 'build', 'ffmpeg', 'win');
  const ffmpegPath = path.join(outDir, 'ffmpeg.exe');
  const ffprobePath = path.join(outDir, 'ffprobe.exe');
  if (fs.existsSync(ffmpegPath) && fs.existsSync(ffprobePath)) {
    console.log('Windows ffmpeg/ffprobe already present.');
    return;
  }
  const tmpZip = path.join(outDir, 'ffmpeg-win.zip');
  const url = process.env.FFMPEG_WIN_URL || 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip';
  console.log('Downloading Windows ffmpeg + ffprobe...');
  await download(url, tmpZip);
  const extractDir = path.join(outDir, '_tmp');
  fs.rmSync(extractDir, { recursive: true, force: true });
  fs.mkdirSync(extractDir, { recursive: true });
  execFileSync('tar', ['-xf', tmpZip, '-C', extractDir], { stdio: 'inherit' });
  const rootEntry = fs.readdirSync(extractDir).find((n) => n.startsWith('ffmpeg-'));
  if (!rootEntry) throw new Error('Unexpected archive layout for Windows ffmpeg');
  fs.copyFileSync(path.join(extractDir, rootEntry, 'bin', 'ffmpeg.exe'), ffmpegPath);
  fs.copyFileSync(path.join(extractDir, rootEntry, 'bin', 'ffprobe.exe'), ffprobePath);
  fs.rmSync(extractDir, { recursive: true, force: true });
  fs.rmSync(tmpZip, { force: true });
  console.log('Windows ffmpeg + ffprobe ready in', outDir);
}

async function fetchMacArch(arch) {
  const outDir = path.resolve(__dirname, '..', 'build', 'ffmpeg', `mac-${arch}`);
  const ffmpegPath = path.join(outDir, 'ffmpeg');
  const ffprobePath = path.join(outDir, 'ffprobe');
  if (fs.existsSync(ffmpegPath) && fs.existsSync(ffprobePath)) {
    console.log(`macOS ${arch} ffmpeg/ffprobe already present.`);
    return;
  }
  fs.mkdirSync(outDir, { recursive: true });
  // Martin Riedl static macOS builds (ffmpeg + ffprobe)
  const base = arch === 'arm64'
    ? 'https://ffmpeg.martin-riedl.de/redirect/latest/macos/arm64/release'
    : 'https://ffmpeg.martin-riedl.de/redirect/latest/macos/amd64/release';
  for (const tool of ['ffmpeg', 'ffprobe']) {
    const zipPath = path.join(outDir, `${tool}.zip`);
    console.log(`Downloading macOS ${arch} ${tool}...`);
    await download(`${base}/${tool}.zip`, zipPath);
    execFileSync('unzip', ['-o', zipPath, '-d', outDir], { stdio: 'inherit' });
    fs.rmSync(zipPath, { force: true });
    fs.chmodSync(path.join(outDir, tool), 0o755);
  }
  console.log(`macOS ${arch} ffmpeg + ffprobe ready in`, outDir);
}

if (target === 'win') {
  await fetchWin();
} else if (target === 'mac-arm64') {
  await fetchMacArch('arm64');
} else if (target === 'mac-x64') {
  await fetchMacArch('x64');
} else if (target === 'mac') {
  await fetchMacArch('arm64');
  await fetchMacArch('x64');
} else {
  throw new Error(`Unknown target: ${target}`);
}

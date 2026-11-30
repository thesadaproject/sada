const { app, BrowserWindow, dialog, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');

let mainWindow = null;
let backendProc = null;
let isQuitting = false;

function findFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      const port = typeof addr === 'object' && addr ? addr.port : 8765;
      srv.close(() => resolve(port));
    });
  });
}

function waitForHealth(port, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const probe = () => {
      if (Date.now() > deadline) {
        reject(new Error('Backend health check timed out'));
        return;
      }
      const req = http.get(`http://127.0.0.1:${port}/health`, (res) => {
        res.resume();
        if (res.statusCode === 200) {
          resolve();
        } else {
          setTimeout(probe, 200);
        }
      });
      req.on('error', () => setTimeout(probe, 200));
      req.setTimeout(1000, () => {
        req.destroy();
        setTimeout(probe, 200);
      });
    };
    probe();
  });
}

function resolveBundledBinary(name) {
  const ext = process.platform === 'win32' ? '.exe' : '';
  const binDir = app.isPackaged
    ? path.join(process.resourcesPath, 'ffmpeg')
    : path.join(__dirname, 'build', 'ffmpeg', process.platform === 'win32' ? 'win' : `mac-${process.arch}`);
  const candidate = path.join(binDir, `${name}${ext}`);
  return fs.existsSync(candidate) ? candidate : name;
}

function startBackend(port) {
  const dataDir = path.join(app.getPath('userData'), 'data');
  fs.mkdirSync(dataDir, { recursive: true });

  const webDir = app.isPackaged
    ? path.join(process.resourcesPath, 'web')
    : path.resolve(__dirname, '..', 'web', 'dist');

  const env = {
    ...process.env,
    SADA_CLIPS_DATA_DIR: dataDir,
    SADA_CLIPS_WEB_DIR: webDir,
    SADA_CLIPS_FFMPEG: resolveBundledBinary('ffmpeg'),
    SADA_CLIPS_FFPROBE: resolveBundledBinary('ffprobe'),
    SADA_CLIPS_HOST: '127.0.0.1',
    SADA_CLIPS_PORT: String(port),
  };

  if (app.isPackaged) {
    const exeName = process.platform === 'win32' ? 'sada-clips-backend.exe' : 'sada-clips-backend';
    const backendExe = path.join(process.resourcesPath, 'backend', exeName);
    backendProc = spawn(backendExe, ['--host', '127.0.0.1', '--port', String(port)], {
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
    });
  } else {
    const repoRoot = path.resolve(__dirname, '..', '..', '..');
    const py = process.env.SADA_CLIPS_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
    backendProc = spawn(py, ['-m', 'sada.clips_app.desktop_server', '--host', '127.0.0.1', '--port', String(port)], {
      cwd: repoRoot,
      env: { ...env, PYTHONPATH: repoRoot },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
    });
  }

  backendProc.stdout?.on('data', (chunk) => process.stdout.write(`[backend] ${chunk}`));
  backendProc.stderr?.on('data', (chunk) => process.stderr.write(`[backend] ${chunk}`));
  backendProc.on('exit', (code, signal) => {
    backendProc = null;
    if (!isQuitting) {
      dialog.showErrorBox(
        'Sada Clips',
        `Le serveur local s'est arrete de maniere inattendue (code=${code}, signal=${signal}).`
      );
      app.quit();
    }
  });
}

function stopBackend() {
  if (!backendProc) return;
  const proc = backendProc;
  backendProc = null;
  try {
    proc.kill('SIGTERM');
  } catch {
    // ignore
  }
  setTimeout(() => {
    try {
      proc.kill('SIGKILL');
    } catch {
      // ignore
    }
  }, 3000).unref();
}

async function createWindow(port) {
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 900,
    minWidth: 960,
    minHeight: 680,
    title: 'Sada Clips & Habillage',
    backgroundColor: '#f5f2ea',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  await mainWindow.loadURL(`http://127.0.0.1:${port}/`);
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

app.whenReady().then(async () => {
  try {
    const port = await findFreePort();
    startBackend(port);
    await waitForHealth(port);
    await createWindow(port);
  } catch (err) {
    dialog.showErrorBox('Sada Clips', `Impossible de demarrer le backend local : ${err.message}`);
    isQuitting = true;
    stopBackend();
    app.quit();
  }
});

app.on('before-quit', () => {
  isQuitting = true;
  stopBackend();
});

app.on('window-all-closed', () => {
  isQuitting = true;
  stopBackend();
  app.quit();
});

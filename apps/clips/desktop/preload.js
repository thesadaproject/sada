const { contextBridge } = require('electron');

contextBridge.exposeInMainWorld('sadaClipsDesktop', {
  platform: process.platform,
  versions: {
    electron: process.versions.electron,
  },
});

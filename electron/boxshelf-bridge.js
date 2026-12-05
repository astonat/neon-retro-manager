const http = require('http');

function fetchJson(url) {
  return new Promise((resolve, reject) => {
    http.get(url, (res) => {
      let body = '';
      res.on('data', (c) => (body += c));
      res.on('end', () => {
        try {
          resolve(JSON.parse(body));
        } catch (e) {
          reject(e);
        }
      });
    }).on('error', reject);
  });
}

async function syncFromEnginePort(port, boxshelfApi) {
  if (!port || !boxshelfApi || !boxshelfApi.syncFromNeon) return { ok: false };
  try {
    const payload = await fetchJson(`http://127.0.0.1:${port}/api/boxshelf/sync_map`);
    return boxshelfApi.syncFromNeon(payload);
  } catch (e) {
    return { ok: false, error: e.message };
  }
}

module.exports = { syncFromEnginePort };

// Collection names and folders on disk: <data folder>/collections/<name>, as kb/registry.py lays them out.
const fs = require('node:fs');
const path = require('node:path');

const COLLECTION_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

// The folder of an existing collection, or why there is none. The name is checked before any path is built, and the
// result must sit directly under collections/, so a name from the page can never point anywhere else.
function collectionDir(dataDir, name) {
  if (typeof name !== 'string' || !COLLECTION_RE.test(name)) return { ok: false, message: 'Not a collection name.' };
  const root = path.resolve(dataDir, 'collections');
  const dir = path.resolve(root, name);
  if (path.dirname(dir) !== root || !fs.existsSync(dir) || !fs.statSync(dir).isDirectory()) {
    return { ok: false, message: `There is no collection named ${name}.` };
  }
  return { ok: true, dir };
}

module.exports = { COLLECTION_RE, collectionDir };

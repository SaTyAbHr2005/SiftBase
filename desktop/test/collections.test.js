const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { collectionDir } = require('../lib/collections');

function dataDir() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sift-'));
  fs.mkdirSync(path.join(root, 'collections', 'train'), { recursive: true });
  fs.mkdirSync(path.join(root, 'collections', 'demo_docs-2'), { recursive: true });
  return root;
}

test('an indexed collection resolves to its own folder under collections', () => {
  const root = dataDir();
  assert.deepStrictEqual(collectionDir(root, 'demo_docs-2'), { ok: true, dir: path.join(root, 'collections', 'demo_docs-2') });
});

test('a name that is not a collection name is refused before touching the disk', () => {
  const root = dataDir();
  for (const name of ['', '..', '../train', 'train/..', 'a\\b', '.hidden', 'x'.repeat(65), null, 42, ['train']]) {
    const r = collectionDir(root, name);
    assert.strictEqual(r.ok, false, `accepted ${JSON.stringify(name)}`);
  }
});

test('a collection that does not exist is refused', () => {
  const r = collectionDir(dataDir(), 'missing');
  assert.strictEqual(r.ok, false);
  assert.match(r.message, /missing/);
});

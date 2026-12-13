const assert = require('node:assert/strict');
const test = require('node:test');

test('saving another edit leaves the initial copy and earlier edits intact', async () => {
  const { writeNew } = await import('../review-ui-v2/js/copy-files.js');
  const files = new Map();
  const folder = {
    async getFileHandle(name, { create } = {}) {
      if (!files.has(name) && !create) throw new DOMException('', 'NotFoundError');
      return {
        getFile: () => files.get(name),
        createWritable: async () => {
          let pending;
          return {
            write: data => { pending = data; },
            close: () => files.set(name, pending),
          };
        },
      };
    },
  };
  const baseline = new Blob(['baseline']);
  const first = new Blob(['first']);
  const second = new Blob(['second']);
  assert.equal(await writeNew(folder, 'initial.png', baseline), baseline);
  await writeNew(folder, 'edit.png', first);
  await assert.rejects(writeNew(folder, 'initial.png', second));
  await assert.rejects(writeNew(folder, 'edit.png', second));
  await writeNew(folder, 'edit-2.png', second);
  assert.equal(files.get('initial.png'), baseline);
  assert.equal(files.get('edit.png'), first);
  assert.equal(files.get('edit-2.png'), second);
});

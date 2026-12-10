const { readFileSync } = require('node:fs');
const { runInNewContext } = require('node:vm');
const { test } = require('node:test');
const assert = require('node:assert/strict');

const script = readFileSync(__dirname + '/index.template.html', 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];

async function download(feed, random = () => 0, ok = true) {
  let handler, file, clicked = false;
  const status = { textContent: '' };
  const link = { href: 'https://example.com/room.txt', addEventListener: (_, callback) => { handler = callback; } };
  runInNewContext(script, {
    document: {
      getElementById: id => id === 'download' ? link : status,
      createElement: () => ({ click: () => { clicked = true; } }),
    },
    fetch: async () => ({ ok, text: async () => feed }),
    Math: Object.assign(Object.create(Math), { random }),
    Blob,
    URL: { createObjectURL: blob => { file = blob; return 'blob:test'; }, revokeObjectURL() {} },
    setTimeout: callback => callback(),
  });
  await handler({ preventDefault() {} });
  return { clicked, body: file ? await file.text() : null, status: status.textContent };
}

const rows = Array.from({ length: 411 }, (_, i) => `b${i}:${i + 1}\tSong ${i}`);

test('random single can draw the first or last song from all 411 candidates', async () => {
  const feed = ['RH2', 'single-random', ...rows].join('\n') + '\n';
  for (const [draw, expected] of [[0, rows[0]], [0.999999, rows[410]]]) {
    const result = await download(feed, () => draw);
    assert.equal(result.clicked, true);
    assert.equal(result.body, `RH2\nfixed\n${expected}\n`);
  }
});

test('random list still downloads 100 distinct songs', async () => {
  const result = await download(['RH2', 'random', ...rows].join('\n'), () => 0.99);
  const selected = result.body.trimEnd().split('\n').slice(2);
  assert.equal(selected.length, 100);
  assert.equal(new Set(selected).size, 100);
});

test('fixed list retains order and specified single remains one song', async () => {
  const result = await download(['RH2', 'fixed', ...rows].join('\n'));
  assert.equal(result.body, ['RH2', 'fixed', ...rows.slice(0, 100), ''].join('\n'));
  assert.equal((await download(`RH2\nfixed\n${rows[39]}\n`)).body, `RH2\nfixed\n${rows[39]}\n`);
});

test('built-in single response is retained', async () => {
  assert.equal((await download('RH2\nsingle\n')).body, 'RH2\nsingle\n');
});

test('HTTP failure and unknown modes do not download a file', async () => {
  for (const result of [await download('RH2\nsingle\n', () => 0, false), await download('RH2\nunknown\n')]) {
    assert.equal(result.clicked, false);
    assert.equal(result.body, null);
    assert.match(result.status, /无法下载/);
  }
});

import assert from 'node:assert/strict';
import { parseDiff } from '../src/codeDiff.js';

const text = [
  'diff --git a/test b/test', '--- a/test', '+++ b/test', '@@ -10,3 +15,3 @@ fn',
  ' context', '--- literal', '+++ literal', ' another', '@@ -50 +61,2 @@',
  '-old', '+<span>', '+more', '\\ No newline at end of file',
].join('\r\n');
const { rows, added, removed, changes } = parseDiff(text);
assert.equal(rows.map(row => row.value).join(''), text);
assert.equal(added, 3);
assert.equal(removed, 2);
assert.deepEqual(changes, [5, 9]);
assert.deepEqual(rows.slice(4, 8).map(({left, right}) => [left, right]),
  [[10, 15], [11, ''], ['', 16], [12, 17]]);
assert.equal(rows[9].left, 50);
assert.equal(rows[11].right, 62);
assert.equal(rows[12].right, '');

const raw = parseDiff('+a\n-b\n\n', true);
assert.deepEqual(raw.changes, []);
assert.deepEqual(raw.rows.map(row => row.right), [1, 2, 3]);
assert.equal(raw.rows.map(row => row.value).join(''), '+a\n-b\n\n');
assert.equal(parseDiff('').rows.length, 0);
assert.deepEqual(parseDiff('-old\n+new\n').changes, [0]);
assert.deepEqual(parseDiff(' unchanged\n'.repeat(404) + '+tail').changes, [404]);
console.log('Code diff checks passed.');

import assert from 'node:assert/strict';
import { findLogMatches, logFragments, verifiedLogLines } from '../src/logReading.js';

const prefix = '开始 ✅\r\n';
const problem = 'RuntimeError: 配置 [a.b] 缺失';
const output = prefix + problem + '\r\n下一行 [A.B]\n';
const pageStart = 128;
const end = pageStart + Buffer.byteLength(output);
const lineStart = pageStart + Buffer.byteLength(prefix);
const lineEnd = lineStart + Buffer.byteLength(problem);
const range = { start: lineStart, end: lineEnd };
const evidence = { log_clue: problem, log_offset: lineStart };
const lines = verifiedLogLines(output, pageStart, end, end, [range], evidence);
assert.deepEqual(lines, [{ start: prefix.length, end: prefix.length + problem.length, highlight: true, clue: true }]);
const search = findLogMatches(output, '[a.b]');
assert.equal(search.ranges.length, 2);
const parts = logFragments(output, lines, search.ranges);
assert.equal(parts.map(item => item.text).join(''), output);
assert.equal(parts.filter(item => item.highlight).map(item => item.text).join(''), problem);
assert.deepEqual(parts.filter(item => item.match >= 0).map(item => item.text), ['[a.b]', '[A.B]']);
assert.equal(findLogMatches(output + 'Timeout 失败', '', true).ranges.length, 3);
assert.equal(findLogMatches('İ[.*]💡', '[.*]').ranges[0].start, 1);
assert.equal(findLogMatches('line\n'.repeat(8000), 'line').ranges.length, 500);
assert.equal(findLogMatches('line\n'.repeat(8000), 'line').truncated, true);
assert.equal(findLogMatches('line\n'.repeat(500), 'line').truncated, false);

for (const invalid of [{ ...range, start: lineStart + 1 }, { ...range, end: lineEnd - 1 }, {}]) {
  assert.deepEqual(verifiedLogLines(output, pageStart, end, end, [invalid]), []);
}
assert.deepEqual(verifiedLogLines(output, pageStart, end, end, [], { ...evidence, log_clue: 'other' }), []);
assert.deepEqual(verifiedLogLines(output, pageStart, end - 1, end, [range]), []);
assert.deepEqual(verifiedLogLines(prefix + problem, pageStart, lineEnd, end, [range]), []);
assert.deepEqual(verifiedLogLines('\ufffd', 0, 3, 3, [{ start: 0, end: 3 }]), []);
console.log('Literal search, match limits, byte offsets and lossless highlights passed.');

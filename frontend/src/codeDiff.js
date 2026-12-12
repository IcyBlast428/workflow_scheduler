// Keep every original character in the text column. Line numbers only exist in
// the gutter, so copying a selection preserves the unified diff.
export function parseDiff(text, plain = false) {
  const lines = text.split('\n');
  if (lines.at(-1) === '') lines.pop();
  const changes = [];
  let added = 0, removed = 0, before = null, after = null, inChange = false;
  const rows = lines.map((line, index) => {
    const hunk = !plain && line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    let tone = '', left = '', right = '';
    if (plain) right = index + 1;
    else if (hunk) {
      before = Number(hunk[1]);
      after = Number(hunk[2]);
      tone = 'hunk';
    } else if (before === null && /^(--- |\+\+\+ |diff --git |index )/.test(line)) {
      tone = 'header';
    } else if (line.startsWith('+')) {
      tone = 'add';
      added++;
      if (after !== null) right = after++;
    } else if (line.startsWith('-')) {
      tone = 'delete';
      removed++;
      if (before !== null) left = before++;
    } else if (before !== null && line.startsWith(' ')) {
      left = before++;
      right = after++;
    }
    const changed = tone === 'add' || tone === 'delete';
    if (changed && !inChange) changes.push(index);
    inChange = changed;
    const value = line + (index < lines.length - 1 || text.endsWith('\n') ? '\n' : '');
    return { value, tone, left, right };
  });
  return { rows, changes, added, removed };
}

// Keep offsets in the original string. Unusually dense pages use the plain reader
// so a stream of empty lines cannot create hundreds of thousands of DOM nodes.
const maxRows = 4096;
const timestamp = /^\s*\[?(?:\d{4}[-/]\d\d[-/]\d\d[ T])?\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?\]?/;
const level = /\b(INFO|WARN(?:ING)?|ERROR|FATAL|CRITICAL|DEBUG)\b/i;
const frame = /^\s*File "([^"\r\n]+\.py)", line ([1-9]\d{0,7})\b/;
const exception = /^(?:[\w.]*?(?:Error|Exception)|KeyboardInterrupt|SystemExit|StopIteration)(?:\s*:|$)/;

export function inspectLog(text) {
  const rows = [], traces = [];
  let trace;
  for (let start = 0; start < text.length;) {
    if (rows.length === maxRows) return null;
    const newline = text.indexOf('\n', start);
    const end = newline < 0 ? text.length : newline + 1;
    const raw = text.slice(start, end).replace(/\r?\n$/, '');
    const time = timestamp.exec(raw)?.[0] || '';
    const tag = level.exec(raw.slice(time.length, time.length + 80))?.[1]?.toUpperCase();
    const row = { start, end, raw, time, number: rows.length + 1, tone: '' };
    const location = frame.exec(raw);
    if (raw.trim() === 'Traceback (most recent call last):') {
      trace = { start, first: rows.length, frames: [] };
      row.tone = 'trace';
    } else if (location) {
      row.tone = 'frame';
      trace?.frames.push({ path: location[1].replaceAll('\\', '/'), line: Number(location[2]) });
    } else if (exception.test(raw)) {
      row.tone = 'error';
      if (trace?.frames.length) {
        traces.push({ ...trace, end, last: rows.length, message: raw });
      }
      trace = null;
    } else {
      if (raw && !/^\s/.test(raw)) trace = null;
      if (tag) row.tone = /ERROR|FATAL|CRITICAL/.test(tag) ? 'error' : tag.startsWith('WARN') ? 'warning' : 'info';
    }
    rows.push(row);
    start = end;
  }
  return { rows, traces };
}

// Split only at presentation boundaries. Never split an existing match or
// verified range for timestamp styling. Preserve CRLF for text selection.
export function decorateLog(rows, fragments) {
  let index = 0;
  return rows.map(row => {
    const parts = [];
    for (let start = row.start; start < row.end;) {
      const part = fragments[index];
      const stop = part.start + part.text.length;
      const timeEnd = row.start + row.time.length;
      const time = start < timeEnd && part.match < 0 && !part.highlight && !part.clue;
      const end = Math.min(stop, time ? timeEnd : row.end);
      parts.push({ ...part, start, time, text: part.text.slice(start - part.start, end - part.start) });
      if (end === stop) index++;
      start = end;
    }
    return { ...row, parts };
  });
}

// Validate with JSON.parse, but keep literal strings and large integers exactly as written.
export function prettyLine(raw) {
  if (!raw || raw.length > 16384) return '';
  const text = raw.trim();
  if (!/^[{[]/.test(text)) return '';
  try { JSON.parse(text); } catch { return ''; }
  let indent = 0, result = '', quoted = false;
  const newline = () => '\n' + '  '.repeat(indent);
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      result += c;
      if (c === '\\') result += text[++i];
      else if (c === '"') quoted = false;
    } else if (c === '"') {
      quoted = true;
      result += c;
    } else if (c === '[' || c === '{') {
      if (++indent > 24) return '';
      result += c + newline();
    } else if (c === ']' || c === '}') {
      indent--;
      result += newline() + c;
    } else if (c === ',') result += ',' + newline();
    else if (c === ':') result += ': ';
    else if (!/\s/.test(c)) result += c;
  }
  return result;
}

export function taskFrame(trace, record) {
  const version = record.code_version;
  if (!trace || !version || !record.pid) return null;
  const prefix = '/' + record.pid + '/releases/' + version.task_release + '/code/';
  for (const { path, line } of [...trace.frames].reverse()) {
    const index = path.lastIndexOf(prefix);
    const file = version.task_release && index >= 0 ? path.slice(index + prefix.length) : path;
    if (file.length > 512 || file.split('/').some(segment => !/^[\p{L}\p{N}_ .-]+$/u.test(segment) || /^\.+$/.test(segment))) continue;
    if ((version.task_release && index >= 0) || (file === version.entry && version.entry_sha256)) return { file, line };
  }
  return null;
}

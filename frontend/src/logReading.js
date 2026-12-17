// Search is local to the visible buffer. Escape input so user searches are literal.
const MATCH_LIMIT = 500;
const clues = /\b(?:traceback|fatal|critical|panic|[a-z0-9_]*(?:error|exception)|failed|timeout)\b|异常|错误|失败|超时/giu;

export function findLogMatches(text, query, findClues = false) {
  const ranges = [];
  if (text && (query || findClues)) {
    const pattern = findClues ? clues : new RegExp(query.replace(/[.*+?^${}|[\]\\]/g, '\\$&'), 'giu');
    for (const match of text.matchAll(pattern)) {
      if (ranges.length === MATCH_LIMIT) return { ranges, truncated: true };
      ranges.push({ start: match.index, end: match.index + match[0].length });
    }
  }
  return { ranges, truncated: false };
}

const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8', { ignoreBOM: true });

// Server positions are UTF-8 bytes. Only trust complete lines within this exact page.
export function verifiedLogLines(text, startOffset, endOffset, size, highlights, evidence, frames = []) {
  const spans = Array.isArray(highlights) ? highlights.filter(item =>
    Number.isSafeInteger(item?.start) && Number.isSafeInteger(item?.end)) : [];
  for (const frame of frames) spans.push({start:frame.start, end:frame.end, frame});
  const clue = evidence?.log_offset;
  if (Number.isSafeInteger(clue) && evidence.log_clue) spans.push({ start: clue, clue: true });
  if (!text || !spans.length || text.includes('\ufffd')) return [];
  const bytes = encoder.encode(text);
  if (bytes.length !== endOffset - startOffset) return [];

  const lines = [];
  let previousEnd = 0;
  let position = 0;
  for (const span of spans.sort((a, b) => a.start - b.start)) {
    const start = span.start - startOffset;
    if (start < 0 || start >= bytes.length || (start && bytes[start - 1] !== 10)) continue;
    const newline = bytes.indexOf(10, start);
    if (newline === -1 && endOffset < size) continue;
    let end = newline === -1 ? bytes.length : newline;
    if (newline !== -1 && bytes[end - 1] === 13) end--;
    if (end <= start || (!span.clue && span.end !== startOffset + end)) continue;
    const line = decoder.decode(bytes.subarray(start, end));
    if (span.clue && line.trim() !== evidence.log_clue) continue;
    if (start < previousEnd) {
      if (span.clue) lines.at(-1).clue = true;
      if (span.frame) lines.at(-1).frame = span.frame;
      continue;
    }
    position += decoder.decode(bytes.subarray(previousEnd, start)).length;
    lines.push({ start: position, end: position + line.length, highlight: !span.clue && !span.frame, clue: !!span.clue, ...(span.frame && {frame:span.frame}) });
    position += line.length;
    previousEnd = end;
  }
  return lines;
}

// Merge the two sorted sets of ranges without changing the text, including CRLF and whitespace.
export function logFragments(text, lines, matches) {
  const parts = [];
  let lineIndex = 0, matchIndex = 0, start = 0;
  while (start < text.length) {
    const line = lines[lineIndex], match = matches[matchIndex];
    const inLine = line && line.start <= start;
    const inMatch = match && match.start <= start;
    const end = Math.min(inLine ? line.end : line?.start ?? text.length,
      inMatch ? match.end : match?.start ?? text.length);
    parts.push({
      start, text: text.slice(start, end), highlight: inLine && line.highlight,
      frame: inLine && line.frame, clue: inLine && line.clue, match: inMatch ? matchIndex : -1,
    });
    if (end === line?.end) lineIndex++;
    if (end === match?.end) matchIndex++;
    start = end;
  }
  return parts;
}

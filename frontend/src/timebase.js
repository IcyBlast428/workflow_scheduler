const BUSINESS_TIMEZONE = 'Asia/Shanghai';
const dateOptions = { timeZone: BUSINESS_TIMEZONE, year: 'numeric', month: '2-digit', day: '2-digit' };
const dateFormatter = new Intl.DateTimeFormat('en-CA', dateOptions);
const minuteOptions = { ...dateOptions, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };
const minuteFormatter = new Intl.DateTimeFormat('en-CA', minuteOptions);
const secondFormatter = new Intl.DateTimeFormat('en-CA', { ...minuteOptions, second: '2-digit' });

export function businessDate(date = new Date()) {
  const parts = dateFormatter.formatToParts(date);
  const values = Object.fromEntries(parts.map(item => [item.type, item.value]));
  return `${values.year}-${values.month}-${values.day}`;
}
export function recentDates(days = 7, date = new Date()) {
  const end = businessDate(date);
  const start = new Date(`${end}T00:00:00+08:00`); start.setUTCDate(start.getUTCDate()-days+1);
  return { start: businessDate(start), end };
}
export function businessDateTime(date = new Date()) {
  const parts = minuteFormatter.formatToParts(date);
  const value = Object.fromEntries(parts.map(part => [part.type,part.value]));
  return `${value.year}-${value.month}-${value.day}T${value.hour}:${value.minute}`;
}
export function timestamp(value) {
  if (!value) return NaN;
  const text = String(value).replace(' ', 'T');
  return Date.parse(/[zZ]$|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}+08:00`);
}

// API dates without an offset are business time, never the browser's timezone.
export function displayDateTime(value, fallback = '—') {
  const instant = timestamp(value);
  if (!Number.isFinite(instant)) return value ? String(value) : fallback;
  const parts = secondFormatter.formatToParts(instant);
  const date = Object.fromEntries(parts.map(part => [part.type, part.value]));
  return `${date.year}-${date.month}-${date.day} ${date.hour}:${date.minute}:${date.second}`;
}

export function nextRunLabel(value, now) {
  const time = timestamp(value);
  if (!Number.isFinite(time)) return value || '未安排';
  const delta = time - now;
  if (delta > 0 && delta < 3600000) {
    return delta < 60000 ? '1 分钟内' : Math.ceil(delta / 60000) + ' 分钟后';
  }
  const exact = displayDateTime(value);
  const day = exact.slice(0, 10);
  const diff = (timestamp(day + ' 00:00') - timestamp(businessDate(new Date(now)) + ' 00:00')) / 86400000;
  const label = ({ '-1': '昨天', 0: '今天', 1: '明天' })[diff];
  return label ? label + ' ' + exact.slice(11, 16) : exact;
}

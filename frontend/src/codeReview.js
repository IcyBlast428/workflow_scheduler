export function priorityName(priority) {
  return ({ high: '高优先', medium: '中优先', low: '低优先' })[priority] || '建议';
}

export function lineLocation(finding) {
  const range = finding.end_line > finding.start_line ? `–${finding.end_line}` : '';
  return `${finding.path}:${finding.start_line}${range}`;
}

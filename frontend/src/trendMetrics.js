// Completed runs without a success/failure outcome do not define a rate.
export function successRate({ success, failed }) {
  return success + failed > 0 ? 100 * success / (success + failed) : null;
}

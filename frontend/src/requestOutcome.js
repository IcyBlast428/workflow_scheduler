// Only a definitive rejection allows a fresh ID. Transport errors and unknown
// write outcomes must retain the original receipt, even across page reloads.
export function requestRejected(error) {
  if (error.errorCode) {
    return ['INVALID_REQUEST', 'UNAUTHENTICATED', 'FORBIDDEN', 'NOT_FOUND', 'PAYLOAD_TOO_LARGE',
      'EXECUTION_REJECTED'].includes(error.errorCode);
  }
  return ['HTTP_400', 'HTTP_401', 'HTTP_403', 'HTTP_404', 'HTTP_413'].includes(error.code);
}

/** Read models use separate identifiers and status domains. */
export type RunStatus = 'queued' | 'running' | 'success' | 'failed' | 'timed_out' |
  'cancelled' | 'interrupted' | 'skipped' | 'missed';

export type RequestStatus = 'pending' | 'dispatching' | 'accepted' | 'expired' | 'rejected' |
  'unknown' | 'reviewed' | 'cancelled' | 'merged';

export interface TaskSummary {
  id: string;
  name: string;
  last_status?: RunStatus | null;
  pending?: boolean;
}

export interface ExecutionRequest {
  id: string;
  pid: string;
  kind: string;
  status: RequestStatus;
  run_id?: string | null;
  message?: string;
}

export interface ExecutionRun {
  run_id: string;
  pid: string;
  status: RunStatus;
  start_time: string;
  end_time: string;
  reason?: string;
}

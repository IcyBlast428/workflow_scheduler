"""Exceptions shared across admission, execution, task files and HTTP handlers."""


class _StatusError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class PackageError(_StatusError):
    pass


class SourceError(_StatusError):
    pass


class EvidenceError(_StatusError):
    pass


class TaskNotFound(ValueError):
    pass


class CapacityUnavailable(ValueError):
    pass


class PlanCancelled(ValueError):
    pass


class InvalidRequestKey(ValueError):
    pass


class RetryConflict(ValueError):
    pass


class ScheduleConflict(RuntimeError):
    pass


class MaintenanceClosed(RuntimeError):
    pass


class LaunchExpired(RuntimeError):
    pass


class LaunchCancelled(RuntimeError):
    pass

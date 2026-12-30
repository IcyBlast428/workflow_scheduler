"""One reentrant configuration lock per process.

Take this before admission.lock when both are required. A manual submission or
publication can re-enter configuration while registering a job with the scheduler.
"""
from functools import wraps
import threading


configuration_lock = threading.RLock()


def serialized_configuration(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with configuration_lock:
            return function(*args, **kwargs)
    return wrapped

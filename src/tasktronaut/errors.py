"""
Errors module.
"""


class NonRetryableProcessError(Exception):  # pragma: no cover
    """Exception to indicate a process error that should not be retried.

    This exception is used to signal that a process has encountered an error
    condition that is permanent and attempting to retry the process would be
    futile. When a task raises this exception it fails without being retried, even
    if its job is configured with retries, and the steps which follow don't run.

    :raises NonRetryableProcessError: When a process encounters an unrecoverable error.
    """


class CancelProcessError(Exception):  # pragma: no cover
    """Raised to cancel the execution of a process.

    This exception is used to signal that a process should be cancelled and
    terminated immediately. When raised by a task, it will halt the current process
    and any pending tasks without completing the normal process flow. It has no
    special meaning when raised by a lifecycle hook, such as ``on_started``.

    Unlike ``NonRetryableProcessError``, which fails the task and leaves the
    steps which follow waiting, ``CancelProcessError`` isn't treated as a failure, and
    causes any waiting tasks to be removed from the queue.

    :raises CancelProcessError: When a process needs to be cancelled.
    """

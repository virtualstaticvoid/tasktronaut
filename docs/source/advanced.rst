Advanced Use Cases
==================

.. _retries:

Retries and Timeouts
--------------------

By default, tasks aren't retried, and fail if they take longer than the default timeout of the
queue, which is 180 seconds unless ``default_timeout`` is given to ``RqQueue``.

Use the ``@task`` decorator to change this for a task, or ``builder.task`` for a single step:

.. code-block:: python

    class ImportProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.task(self.download)
            builder.task(self.import_rows, timeout="1h")

        @task(timeout="10m", retries=3, retry_interval=[10, 60, 300])
        def download(self, **kwargs):
            pass

        def import_rows(self, **kwargs):
            pass

``timeout``
    How long each attempt can take, in seconds or as a string such as ``"90s"``, ``"10m"`` or
    ``"1h"``. Use ``-1`` for no timeout.

``retries``
    How many times to retry the task if it fails, in addition to the first attempt. Use ``0`` to
    not retry it.

``retry_interval``
    How many seconds to wait before each retry, or a list with the wait before each one. Tasks
    are retried immediately by default.

Set defaults for all tasks on the backend:

.. code-block:: python

    backend = RqBackend(queue=queue, timeout="5m", retries=2, retry_interval=30)

Each option is taken from ``builder.task`` if given, then the decorator, then the backend. They
don't apply to ``on_started`` and ``on_completed``, which use the defaults of the queue.

The steps which follow a task wait until it succeeds. A task which raises
``NonRetryableProcessError`` isn't retried.

.. note::
   Retries with an interval are scheduled, so at least one worker must run RQ's scheduler, with
   ``rq worker --with-scheduler``. Otherwise the task is never retried.

.. _django-transactions:

Django Transactions
-------------------

By default, ``django-rq`` postpones enqueueing jobs within a database transaction until it
commits. The steps of a process depend on each other's jobs, so they can't be postponed one at a
time, and enqueueing a process within a transaction raises ``RuntimeError``. Postpone the
process as a whole instead:

.. code-block:: python

    from django.db import transaction

    process = MyProcess.build(user_id=user.id)
    transaction.on_commit(lambda: process.enqueue(backend))

The ``request_finished`` commit mode isn't supported.

Synchronous Queues
------------------

A queue created with ``is_async=False`` runs each step while the process is being enqueued,
without a worker, which can be useful for tests. Concurrent steps run one after another, and tasks
aren't retried.

Custom Backends
---------------

Implement :class:`~tasktronaut.Backend` to execute processes with something other than RQ:

- ``enqueue_perform_start``, ``enqueue_perform_task`` and ``enqueue_perform_complete`` are
  required. Each enqueues a job which calls the matching ``perform_...`` method once the jobs
  given by ``depends_on`` have succeeded, and returns the job.
- ``enqueue_perform_join`` should be implemented, so that ``on_completed`` isn't also called at
  the end of each block.
- ``supports_parents`` can be set to ``True`` if ``enqueue_perform_task`` accepts a ``parents``
  argument and passes it on to ``perform_task``, so that ``on_failed`` and ``on_cancelled`` are
  also called for the processes which enclose a sub-process.
- ``supports_task_options`` can be set to ``True`` if ``enqueue_perform_task`` accepts a
  ``task_options`` argument, with the timeout and retry options of the task.
- ``release_start`` and ``discard_start`` can be implemented to hold back the start of a process
  until all of its steps are enqueued.
- ``cancel_job`` and ``prevent_retry`` can be overridden to suit how the backend deletes and
  retries jobs.

# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased] - YYYY-MM-DD

### Added

### Changed

### Deprecated

### Removed

### Fixed

### Security

## [0.6.0](https://github.com/virtualstaticvoid/tasktronaut/compare/v0.5.0...v0.6.0) - 2026-12-29

### Added

* `strict_arguments` attribute of process definitions, for `expected_arguments` to reject values which would need to be
  converted to the expected type
* sales report example process
* `timeout`, `retries` and `retry_interval` options for tasks, given to `@task` or `builder.task`, with defaults given to
  `RqBackend`. Custom backends must set `supports_task_options` for this
* `Context` now has `identifier`, `step` and `description` attributes
* `CancelProcessError` and `NonRetryableProcessError` can be imported from `tasktronaut`
* `Backend.prevent_retry` and `Backend.discard_start`, which custom backends can override

### Changed

* Upgrade workers before the applications which enqueue processes: jobs now use functions and arguments which
  workers running earlier versions don't have
* Cancelling a process now also calls `on_cancelled` of the processes which enclose a sub-process. Custom backends
  must set `supports_parents` for this
* `on_failed` is now also called for the processes which enclose a sub-process, and errors which it raises are logged
  rather than replacing the error of the task. Custom backends must set `supports_parents` for the enclosing processes
* `Builder.task` now raises `TypeError` for functions which aren't methods of the process definition; they previously
  failed when executed
* The `description` of a process definition is now used for its tasks which don't have their own
* Enqueueing a process with `django-rq` within a database transaction now raises `RuntimeError`, since its steps would
  run out of order. Use `transaction.on_commit(lambda: process.enqueue(backend))` instead
* Cancelling a process is now logged as information rather than as an error
* The `rq` extra now requires `rq<4`

### Fixed

* Nested concurrent blocks now wait for the preceding step, and empty concurrent blocks no longer break the chain
* Nested concurrent blocks no longer trigger an additional `on_started` call
* `on_started` is now called for sequential sub-processes, and for concurrent sub-processes only once the preceding step has finished
* `on_completed` is no longer called at the end of each sequential or concurrent block, only once the process completes. Custom backends must implement `enqueue_perform_join` for this; otherwise they behave as before
* Cancelling a process with the RQ backend now deletes all of its waiting steps, including those of concurrent branches, so that it can no longer carry on. Steps which have already started still finish
* Processes no longer start running with the RQ backend until all of their steps are enqueued, so that a step which cancels the process early can't miss the steps still to be enqueued. This doesn't apply to synchronous queues (`is_async=False`)
* `on_cancelled` is now called when concurrent steps cancel the process at the same time, or when the job was already cancelled
* `NonRetryableProcessError` now prevents RQ from retrying the job
* Cancelling a process with a synchronous queue (`is_async=False`) now stops the remaining steps, and no longer calls `on_completed`
* The RQ backend now works with RQ's `JSONSerializer`
* Steps which were already enqueued are now deleted if enqueueing the rest of the process fails. The cancelled start job
  expires after a day
* Process definitions nested within another class can now be executed
* Tasks decorated with `@task` without a description now use the one from `each`, `transform` or the enclosing block
* The error raised by `expected_arguments` now reports the expected type

## [0.5.0](https://github.com/virtualstaticvoid/tasktronaut/compare/v0.4.0...v0.5.0) - 2026-11-17

### Added

* `tasktronaut.backends.rq.RqQueue` queue class, and `JobScopedReadyJobRegistryMixin` for custom queue classes
  (e.g. `django-rq`'s `DjangoRQ`), which hand off ready dependent jobs via `JobScopedReadyJobRegistry`

### Fixed

* steps of a process could wait up to ten minutes (until RQ worker maintenance) before being enqueued, because
  RQ 3.0 aborts the hand-off of a ready dependent job whenever any other worker concurrently readies or enqueues
  a dependent job on the same queue; workers should use `RqQueue` (e.g. `rq worker --queue-class
  tasktronaut.backends.rq.RqQueue`) as their queue class

## [0.4.0](https://github.com/virtualstaticvoid/tasktronaut/compare/v0.3.0...v0.4.0) - 2026-11-16

### Added

* `rq` optional dependency extra (`pip install tasktronaut[rq]`), as already described in the documentation

### Changed

* require `rq>=3.0.0` (and `django-rq>=4.2.0` for development)

### Fixed

* jobs which completed successfully could be left in RQ's started job registry, and later marked as failed
  with `AbandonedJobError`, when RQ < 3.0 retried the success handling transaction after a `WatchError`

## [0.3.0](https://github.com/virtualstaticvoid/tasktronaut/compare/v0.2.0...v0.3.0) - 2025-11-12

### Added

* `context` argument to the `around_task` hook method
* `tasktronaut.__version__` attribute
* library documentation, including getting started guide, user guide and API reference
* greeting example process

### Removed

* **breaking**: `ProcessDefinition.create_process` is no longer a public method;
  use `ProcessDefinition.build()` to create a process instead

### Fixed

* task functions without a `context` parameter failed when executed

## [0.2.0](https://github.com/virtualstaticvoid/tasktronaut/compare/v0.1.0...v0.2.0) - 2025-11-07

### Changed

* move source to `src` directory
* initial documentation

## [0.1.0](https://github.com/virtualstaticvoid/tasktronaut/compare/v0.0.0...v0.1.0) - 2025-11-07

### Added

Initial release

"""
RQ Backend implementation for Tasktronaut process execution.

This module provides a concrete implementation of the Backend abstract base class
using the RQ (Redis Queue) job queue library. It enables asynchronous execution
of Tasktronaut processes with support for job dependencies and Redis-backed
job persistence.

Workers executing Tasktronaut processes should use :class:`RqQueue` (or a queue class
including :class:`JobScopedReadyJobRegistryMixin`) as their queue class, so that the
jobs of a process are enqueued as soon as the jobs they depend on have finished. For
example, ``rq worker --queue-class tasktronaut.backends.rq.RqQueue``.
"""

import logging
from typing import Any, Dict, List, Optional, Set, Tuple, Union, cast

import rq
from redis.client import Pipeline
from redis.exceptions import WatchError
from rq.exceptions import DeserializationError, InvalidJobOperation
from rq.job import JobStatus
from rq.registry import ReadyJobRegistry
from rq.utils import as_text

from ..backend import Backend, Job
from ..types import (
    Description,
    ParentDefinitions,
    RetryInterval,
    TaskOptions,
    Timeout,
)

logger = logging.getLogger(__name__)

WAITING_STATUSES = (
    JobStatus.DEFERRED,
    JobStatus.READY_TO_ENQUEUE,
    JobStatus.QUEUED,
    JobStatus.SCHEDULED,
)
"""Statuses of the jobs which haven't started yet."""

DISCARDED_JOB_TTL = 24 * 60 * 60
"""How long to keep the start job of a process which couldn't be enqueued, in seconds."""


class JobScopedReadyJobRegistry(ReadyJobRegistry):
    """
    Ready job registry whose claim of a job only conflicts with changes to that job.

    RQ (3.0 and later) claims each ready dependent job in an optimistic transaction which watches
    the queue's shared ready job registry as well as the job. Every worker writes to
    that registry when readying or enqueueing any dependent job, so concurrent
    hand-offs of unrelated jobs abort each other, and the aborted job waits for worker
    maintenance, which can be up to ten minutes later. Meanwhile, the subsequent steps
    of the process sit in the deferred job registry.

    Watching only the job keeps the guarantee against enqueueing a job twice: every
    successful claim, and every deletion or cancellation of a job, writes the job's
    hash in its transaction, so a competing change to the same job still aborts the
    claim.
    """

    def enqueue_jobs(self, job_ids: List[str]) -> List[rq.job.Job]:
        """
        Move ready jobs from the registry onto the queue.

        Mirrors :meth:`rq.registry.ReadyJobRegistry.enqueue_jobs`, as of RQ 3.1, except
        for the keys it watches; re-check it against RQ's implementation when upgrading
        RQ. A job whose claim conflicts with a concurrent change to that job is
        skipped and left for :meth:`cleanup`.

        :param job_ids: Ids of the jobs to enqueue, in enqueue order
        :type job_ids: List[str]
        :return: The jobs that were enqueued
        :rtype: List[rq.job.Job]
        """
        if not job_ids:
            return []

        queue = rq.Queue(
            name=self.name,
            connection=self.connection,
            job_class=self.job_class,
            serializer=self.serializer,
        )
        fetched = self.job_class.fetch_many(
            job_ids, connection=self.connection, serializer=self.serializer
        )

        enqueued: List[rq.job.Job] = []
        for job_id, job in zip(job_ids, fetched):
            if job is None:
                self.connection.zrem(self.key, job_id)
                continue
            if job.get_status(refresh=False) != JobStatus.READY_TO_ENQUEUE:
                self.connection.zrem(self.key, job_id)
                continue
            try:
                with self.connection.pipeline() as pipe:
                    # NOTE: RQ also watches `self.key`, the shared registry
                    pipe.watch(job.key)

                    if pipe.zscore(self.key, job.id) is None:
                        pipe.unwatch()
                        continue

                    status = pipe.hget(job.key, "status")
                    # NOTE: `isinstance` narrows the type of `status` for both the
                    #  loosely (redis < 8) and precisely (redis >= 8) typed `hget`
                    if (
                        not status
                        or not isinstance(status, (bytes, str))
                        or JobStatus(as_text(status)) != JobStatus.READY_TO_ENQUEUE
                    ):
                        pipe.multi()
                        self.remove(job, pipeline=pipe)
                        pipe.execute()
                        continue

                    pipe.multi()
                    self.remove(job, pipeline=pipe)
                    # pylint: disable=protected-access
                    if job.has_rate_limit:
                        queue._enqueue_rate_limited_job(job, pipeline=pipe)
                    else:
                        queue._enqueue_job(
                            job,
                            pipeline=pipe,
                            at_front=job.should_enqueue_at_front(),
                        )
                    pipe.execute()
            except WatchError:
                logger.info(
                    "Ready job %s changed while enqueueing; skipping for now", job_id
                )
                continue
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception(
                    "Failed to enqueue ready job %s; leaving in ReadyJobRegistry",
                    job_id,
                )
                continue
            enqueued.append(job)
        return enqueued


class JobScopedReadyJobRegistryMixin:  # pylint: disable=too-few-public-methods
    """
    Queue mixin which hands off ready dependent jobs via the job-scoped registry.

    A worker enqueues the dependents of a finished job through the
    ``ready_job_registry`` of its queue class, so mix this into the queue class
    workers are configured with. For example, with ``django-rq``::

        class ApplicationQueue(JobScopedReadyJobRegistryMixin, DjangoRQ):
            pass

        RQ = {"QUEUE_CLASS": "myapp.queues.ApplicationQueue"}
    """

    @property
    def ready_job_registry(self) -> JobScopedReadyJobRegistry:
        queue = cast(rq.Queue, self)
        return JobScopedReadyJobRegistry(
            queue=queue, job_class=queue.job_class, serializer=queue.serializer
        )


class RqQueue(JobScopedReadyJobRegistryMixin, rq.Queue):
    """
    RQ queue which hands off ready dependent jobs via :class:`JobScopedReadyJobRegistry`.

    Use it as the queue class of workers executing Tasktronaut processes, e.g.
    ``rq worker --queue-class tasktronaut.backends.rq.RqQueue``.
    """


# pylint: disable=too-many-arguments,too-many-positional-arguments
class RqBackend(Backend):
    """
    Backend implementation using RQ (Redis Queue) for process execution.

    This backend enqueues process start, task, and completion callbacks to an RQ queue
    for asynchronous execution. It leverages RQ's job dependency features to ensure
    proper task ordering and provides Redis-backed persistence of job state.

    The timeout and retry options are the defaults for tasks which don't specify their
    own. They don't apply to the jobs which call ``on_started`` and ``on_completed``.

    :param queue: The RQ Queue instance to which jobs will be enqueued
    :type queue: rq.Queue
    :param timeout: How long tasks can take before they fail
    :type timeout: Optional[Timeout]
    :param retries: How many times to retry tasks which fail
    :type retries: Optional[int]
    :param retry_interval: How many seconds to wait before each retry
    :type retry_interval: Optional[RetryInterval]
    """

    supports_parents = True
    supports_task_options = True

    def __init__(
        self,
        queue: rq.Queue,
        *,
        timeout: Optional[Timeout] = None,
        retries: Optional[int] = None,
        retry_interval: Optional[RetryInterval] = None,
    ):
        """
        Initialize the RQ backend with a queue instance.

        :param queue: The RQ Queue instance to which jobs will be enqueued
        :type queue: rq.Queue
        :param timeout:
            Default timeout of tasks, in seconds or as a string such as ``"10m"``. Use -1
            for no timeout. If not provided, the default timeout of the queue is used.
        :type timeout: Optional[Timeout]
        :param retries: Default number of times to retry tasks which fail
        :type retries: Optional[int]
        :param retry_interval:
            Default number of seconds to wait before each retry, or a sequence of them
        :type retry_interval: Optional[RetryInterval]
        """
        self.queue = queue
        self.task_options = TaskOptions(
            timeout=timeout, retries=retries, retry_interval=retry_interval
        )
        # ids of jobs after which nothing may run, only used for synchronous queues
        self._cancelled_ids: Set[str] = set()

    def _enqueue(
        self,
        func: Any,
        depends_on: Optional[Union[Job, List[Job]]] = None,
        **kwargs: Any,
    ) -> Job:
        """
        Enqueue a function to the RQ queue, with the given keyword arguments.

        A synchronous queue runs each job as it is enqueued, so there are no waiting jobs
        for :meth:`cancel_job` to delete. Instead, the jobs of a process which was
        cancelled are neither saved nor run.

        :raises RuntimeError: If the queue doesn't return a job to depend on
        """
        if not self.queue.is_async and self._follows_cancelled(depends_on):
            skipped = self.queue.create_job(
                func, kwargs=kwargs, status=JobStatus.CANCELED
            )
            self._cancelled_ids.add(skipped.id)
            return skipped

        job = self.queue.enqueue(func, depends_on=depends_on, **kwargs)
        if job is None:
            raise RuntimeError(
                f"{type(self.queue).__name__} postponed enqueueing a job, so the steps "
                "which follow can't depend on it. With django-rq, enqueue the process "
                "once the transaction commits, with "
                "`transaction.on_commit(lambda: process.enqueue(backend))`, and don't "
                "use the `request_finished` commit mode."
            )

        if not self.queue.is_async and job in self.queue.canceled_job_registry:
            self._mark_cancelled(job)
        return job

    def _follows_cancelled(self, depends_on: Optional[Union[Job, List[Job]]]) -> bool:
        """Check whether any of the dependencies belong to a cancelled process."""
        if depends_on is None:
            return False
        jobs = depends_on if isinstance(depends_on, list) else [depends_on]
        return any(cast(rq.job.Job, job).id in self._cancelled_ids for job in jobs)

    def _mark_cancelled(self, rq_job: rq.job.Job):
        """
        Mark a job, and the jobs of its process which led to it, as cancelled.

        Concurrent branches depend on one of the preceding jobs, rather than on the job
        which cancelled the process.
        """
        identifier = self._process_identifier(rq_job)
        pending = [rq_job]
        while pending:
            job = pending.pop()
            self._cancelled_ids.add(job.id)
            pending.extend(
                dependency
                for dependency in job.fetch_dependencies()
                if dependency.id not in self._cancelled_ids
                and self._process_identifier(dependency) == identifier
            )

    def enqueue_perform_start(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        depends_on: Optional[Job] = None,
    ) -> Job:
        """
        Enqueue a process start callback.

        Schedules the execution of the process start callback, which allows the
        process definition to perform initialization logic when execution begins.

        Without ``depends_on`` the job is only saved, and :meth:`release_start` enqueues
        it once the rest of the process is enqueued. Otherwise a step could cancel the
        process before the steps which follow are enqueued, and since RQ considers a
        dependency which no longer exists as met, they would still run.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param depends_on:
            Optional job that this job depends on. If provided,
            this job will not execute until the dependency completes.
        :type depends_on: Optional[Job]
        :return: Job object representing the enqueued task
        :rtype: Job
        """
        # NOTE: a synchronous queue runs each job as it is enqueued, so can't wait
        if depends_on is None and self.queue.is_async:
            job = self.queue.create_job(
                self.perform_start,
                kwargs={
                    "identifier": identifier,
                    "module_name": module_name,
                    "definition_class": definition_class,
                },
                status=JobStatus.CREATED,
            )
            job.save()
            return job

        return self._enqueue(
            self.perform_start,
            identifier=identifier,
            module_name=module_name,
            definition_class=definition_class,
            depends_on=depends_on,
        )

    def release_start(self, job: Job):
        """
        Enqueue the start job saved by :meth:`enqueue_perform_start`.

        :param job: The start job of the process
        :type job: Job
        """
        rq_job = cast(rq.job.Job, job)
        if rq_job.get_status(refresh=False) != JobStatus.CREATED:
            return  # already enqueued

        # NOTE: replaces the saved job, rather than using `Queue.enqueue_job`, so that
        #  queue classes which override `enqueue_call` can apply their options to it
        self._enqueue(cast(str, rq_job.func_name), job_id=rq_job.id, **rq_job.kwargs)

    def discard_start(self, job: Job):
        """
        Cancel the start job saved by :meth:`enqueue_perform_start`.

        Also deletes the jobs which were enqueued to follow it. The start job itself is
        kept for :data:`DISCARDED_JOB_TTL`, in case the queue postponed enqueueing any job
        which follows it, since RQ considers a dependency which no longer exists as met.

        :param job: The start job of the process
        :type job: Job
        """
        rq_job = cast(rq.job.Job, job)
        if rq_job.get_status() != JobStatus.CREATED:
            return

        self.cancel_job(job)
        with rq_job.connection.pipeline() as pipe:
            # RQ never removes jobs which no longer exist from this registry
            self.queue.canceled_job_registry.remove(rq_job, pipeline=pipe)
            pipe.expire(rq_job.key, DISCARDED_JOB_TTL)
            pipe.execute()

    def enqueue_perform_task(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        function_name: str,
        description: Optional[str],
        kwargs: Dict[str, Any],
        depends_on: Optional[Job] = None,
        parents: ParentDefinitions = (),
        task_options: Optional[TaskOptions] = None,
    ) -> Job:
        """
        Enqueue a process task for execution to the RQ queue.

        Schedules the execution of a specific task function within a process definition
        by enqueueing the rq_perform_task method to the configured RQ queue. Uses a
        wrapper method to handle RQ-specific parameter handling.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param function_name: Name of the task method to execute
        :type function_name: str
        :param description: Human-readable description of the task
        :type description: Optional[str]
        :param kwargs: Keyword arguments to pass to the task function
        :type kwargs: Dict[str, Any]
        :param depends_on:
            Optional job that this job depends on. If provided,
            this job will not execute until the dependency completes.
        :type depends_on: Optional[Job]
        :param parents: Definitions of the enclosing processes, innermost first
        :type parents: ParentDefinitions
        :param task_options:
            Timeout and retry options of the task, used in preference to the defaults
            of this backend
        :type task_options: Optional[TaskOptions]
        :return: RQ Job object representing the enqueued task
        :rtype: Job
        """

        # only given when needed, so that workers without support can run other tasks
        parents_kwargs = {"task_parents": parents} if parents else {}

        # NOTE: given by name, since rq would otherwise serialize this class as well,
        #  which not every serializer supports
        cls = type(self)
        func = f"{cls.__module__}.{cls.__qualname__}.{cls.rq_perform_task.__name__}"

        # NOTE: `description` and `kwargs` are used by rq
        return self._enqueue(
            func,
            identifier=identifier,
            module_name=module_name,
            definition_class=definition_class,
            function_name=function_name,
            task_description=description,
            task_kwargs=kwargs,
            depends_on=depends_on,
            **parents_kwargs,
            **self._job_options(task_options or TaskOptions()),
        )

    def _job_options(self, task_options: TaskOptions) -> Dict[str, Any]:
        """Return the arguments of ``Queue.enqueue`` for the options of a task."""
        options = task_options.merge(self.task_options)
        job_options: Dict[str, Any] = {}
        # NOTE: left out if not specified, so that the defaults of the queue apply
        if options.timeout is not None:
            job_options["job_timeout"] = options.timeout
        if options.retries:
            job_options["retry"] = rq.Retry(
                max=options.retries, interval=options.retry_interval or 0
            )
        return job_options

    @classmethod
    def rq_perform_task(
        cls,
        identifier: str,
        module_name: str,
        definition_class: str,
        function_name: str,
        task_description: Description,
        task_kwargs: Dict[str, Any],
        task_parents: ParentDefinitions = (),
    ):
        """
        Execute a process task from within an RQ job context.

        This classmethod serves as the RQ job entry point for task execution. It retrieves
        the current RQ job, and delegates to the perform_task method.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param function_name: Name of the task method to execute
        :type function_name: str
        :param task_description: Human-readable description of the task
        :type task_description: Description
        :param task_kwargs: Keyword arguments to pass to the task function
        :type task_kwargs: Dict[str, Any]
        :param task_parents: Definitions of the enclosing processes, innermost first
        :type task_parents: ParentDefinitions
        """

        job = cast(Job, rq.get_current_job())

        super().perform_task(
            job=job,
            identifier=identifier,
            module_name=module_name,
            definition_class=definition_class,
            function_name=function_name,
            description=task_description,
            kwargs=task_kwargs,
            parents=task_parents,
        )

    @classmethod
    def prevent_retry(cls, job: Job):
        """
        Discard the remaining retries of a job.

        :param job: The RQ job of the task which failed
        :type job: Job
        """
        cast(rq.job.Job, job).retries_left = 0

    @classmethod
    def cancel_job(cls, job: Job):
        """
        Cancel a job, and delete the jobs of its process which are still waiting.

        Every job which directly or indirectly follows it is deleted, since RQ only
        deletes direct dependents, and considers a dependency which no longer exists as
        met. So are the waiting jobs of concurrent branches. Jobs which have already
        started are left to finish, with nothing left to follow them.

        The jobs are deleted in one transaction, which also removes them from the
        dependents of the jobs they wait for. Workers watch those dependents while
        readying jobs, so a worker which has already read a deleted job starts again,
        rather than writing its status back to Redis.

        :param job: The RQ job of the task which cancelled the process
        :type job: Job
        """
        rq_job = cast(rq.job.Job, job)
        if not rq_job.is_canceled:
            rq_job.cancel()

        while True:
            with rq_job.connection.pipeline() as pipe:
                try:
                    waiting = cls._watch_waiting_jobs(rq_job, pipe)
                    pipe.multi()
                    for waiting_job, dependency_ids in waiting:
                        for dependency_id in dependency_ids:
                            pipe.srem(
                                rq_job.dependents_key_for(dependency_id), waiting_job.id
                            )
                        waiting_job.delete(pipeline=pipe)
                    pipe.delete(rq_job.dependents_key)
                    pipe.execute()
                    return
                except (WatchError, InvalidJobOperation):
                    # a job was started, or deleted by another branch which cancelled
                    logger.debug("Jobs following %s changed; retrying", rq_job.id)

    @classmethod
    def _watch_waiting_jobs(
        cls, rq_job: rq.job.Job, pipe: Pipeline
    ) -> List[Tuple[rq.job.Job, List[str]]]:
        """
        Find the waiting jobs of a process, and watch them for changes.

        Follows the dependents of each job, and also its dependencies, which lead to
        the concurrent branches since they are all joined by a following job.

        :param rq_job: The job which cancelled the process
        :type rq_job: rq.job.Job
        :param pipe: The pipeline to watch the jobs with
        :type pipe: Pipeline
        :return: The jobs, each with the ids of the jobs it depends on
        :rtype: List[Tuple[rq.job.Job, List[str]]]
        """
        identifier = cls._process_identifier(rq_job)
        waiting: List[Tuple[rq.job.Job, List[str]]] = []
        seen = {rq_job.id}
        following = set(rq_job.dependent_ids) - seen
        preceding: Set[str] = set()

        while following or preceding:
            job_ids = [*following, *(preceding - following)]
            seen.update(job_ids)
            # watch before reading, so that any later change aborts the transaction
            pipe.watch(*[rq_job.key_for(job_id) for job_id in job_ids])
            found = rq_job.__class__.fetch_many(
                job_ids, connection=rq_job.connection, serializer=rq_job.serializer
            )
            next_following: Set[str] = set()
            next_preceding: Set[str] = set()
            for found_job in found:
                # RQ defaults to created if the status is missing; such a remnant of a
                # job can't run, and `Job.delete` would always raise an error for it
                if (
                    found_job is None
                    or found_job.get_status(refresh=False) == JobStatus.CREATED
                ):
                    continue
                # a following job can also depend on the jobs of other processes
                if found_job.id not in following and not (
                    found_job.get_status(refresh=False) in WAITING_STATUSES
                    and identifier is not None
                    and cls._process_identifier(found_job) == identifier
                ):
                    continue
                dependency_ids = found_job.dependency_ids
                waiting.append((found_job, dependency_ids))
                next_following.update(found_job.dependent_ids)
                next_preceding.update(dependency_ids)
            following = next_following - seen
            preceding = next_preceding - seen

        return waiting

    @staticmethod
    def _process_identifier(rq_job: rq.job.Job) -> Optional[str]:
        """Return the identifier of the process a job belongs to, if it has one."""
        try:
            return cast(Optional[str], rq_job.kwargs.get("identifier"))
        except DeserializationError:
            # not a job of this library
            return None

    def enqueue_perform_complete(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        depends_on: Optional[Union[Job, List[Job]]] = None,
    ) -> Job:
        """
        Enqueue a process completion callback to the RQ queue.

        Schedules the execution of the process completion callback by enqueueing the
        perform_complete method to the configured RQ queue. The job will optionally
        depend on one or more other jobs before execution.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param depends_on:
            Optional job or list of jobs that this job depends on.
            If provided, this job will not execute until all dependencies complete.
        :type depends_on: Optional[Union[Job, List[Job]]]
        :return: RQ Job object representing the enqueued task
        :rtype: Job
        """

        return self._enqueue(
            self.perform_complete,
            identifier=identifier,
            module_name=module_name,
            definition_class=definition_class,
            depends_on=depends_on,
        )

    def enqueue_perform_join(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        depends_on: Optional[Union[Job, List[Job]]] = None,
    ) -> Job:
        """
        Enqueue a job to the RQ queue which joins the steps of a block.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class
        :type definition_class: str
        :param depends_on: Optional job or list of jobs that this job depends on.
            If provided, this job will not execute until all dependencies complete.
        :type depends_on: Optional[Union[Job, List[Job]]]
        :return: RQ Job object representing the enqueued job
        :rtype: Job
        """

        return self._enqueue(
            self.perform_join,
            identifier=identifier,
            module_name=module_name,
            definition_class=definition_class,
            depends_on=depends_on,
        )

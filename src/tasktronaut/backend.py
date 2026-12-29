"""
Backend module.
"""

import inspect
import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Protocol, TYPE_CHECKING, Union

from .context import Context
from .errors import CancelProcessError, NonRetryableProcessError
from .types import Description, ParentDefinitions
from .utils import load_definition

if TYPE_CHECKING:
    from .process import ProcessDefinition

logger = logging.getLogger(__name__)


class Job(Protocol):
    """
    Protocol defining the interface for a job object.

    A job represents an enqueued unit of work in the backend system and provides
    methods to manage its lifecycle.
    """

    def cancel(self):  # pragma: no cover
        """
        Cancel the execution of this job.

        Stops the job from being executed if it hasn't already started.
        """

    def delete_dependents(self):  # pragma: no cover
        """
        Delete all jobs that depend on this job.

        Removes any downstream jobs that were scheduled to run after completion
        of this job.
        """


# pylint: disable=too-many-arguments,too-many-positional-arguments
class Backend(ABC):
    """
    Abstract base class defining the interface for process execution backends.

    Backends are responsible for enqueueing tasks, managing job dependencies, and
    executing process lifecycle callbacks. Subclasses must implement the abstract
    enqueue methods to integrate with specific job queue systems.

    The backend handles three main phases of process execution:
    - Process start callbacks
    - Individual task execution with error handling
    - Process completion callbacks

    Backends should also implement :meth:`enqueue_perform_join`, so that blocks of
    steps within a process don't call the process's completion callback.

    :cvar supports_parents:
        Whether :meth:`enqueue_perform_task` accepts a ``parents`` argument, to pass
        on to :meth:`perform_task`. It is only given for the tasks of a sub-process,
        so that ``on_failed`` and ``on_cancelled`` of the enclosing processes are
        also called.
    :cvar supports_task_options:
        Whether :meth:`enqueue_perform_task` accepts a ``task_options`` argument, with the
        :class:`~tasktronaut.types.TaskOptions` of the task. It is only given for tasks
        which specify any; otherwise a warning is logged for those tasks.
    """

    supports_parents: bool = False
    supports_task_options: bool = False

    @abstractmethod
    def enqueue_perform_start(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        depends_on: Optional[Job] = None,
    ) -> Job:  # pragma: no cover
        """
        Enqueue a process start callback.

        Schedules the execution of the process start callback, which allows the
        process definition to perform initialization logic when execution begins.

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

    @staticmethod
    def perform_start(
        identifier: str,
        module_name: str,
        definition_class: str,
    ):
        """
        Execute the process start callback.

        Loads the process definition and invokes its start callback. This method
        is typically called by the backend after the job has been dequeued.

        It is implemented as a staticmethod, to allow for the most flexibility in
        backend implementations.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        """

        definition = load_definition(module_name, definition_class)
        definition.on_started(identifier)

    def release_start(self, job: Job):
        """
        Release the start job of a process, once all of its jobs are enqueued.

        Called with the job returned by :meth:`enqueue_perform_start` for the outermost
        process. Backends which hold that job back until now prevent the process from
        running, and possibly being cancelled, while it is still being enqueued.

        Does nothing by default, for backends which enqueue the start job directly.

        :param job: The start job of the process
        :type job: Job
        """

    def discard_start(self, job: Job):
        """
        Discard the start job of a process which couldn't be entirely enqueued.

        Called instead of :meth:`release_start` if enqueueing a step raises an error.
        Backends which hold the start job back should remove the jobs enqueued so far.

        Does nothing by default.

        :param job: The start job of the process
        :type job: Job
        """

    @abstractmethod
    def enqueue_perform_task(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        function_name: str,
        description: Description,
        kwargs: Dict[str, Any],
        depends_on: Optional[Job] = None,
    ) -> Job:  # pragma: no cover
        """
        Enqueue a process task for execution.

        Schedules the execution of a specific task function within a process definition.
        The task will be executed with the provided keyword arguments and can optionally
        depend on another job.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param function_name: Name of the task method to execute
        :type function_name: str
        :param description: Human-readable description of the task
        :type description: Description
        :param kwargs: Keyword arguments to pass to the task function
        :type kwargs: Dict[str, Any]
        :param depends_on:
            Optional job that this job depends on. If provided,
            this job will not execute until the dependency completes.
        :type depends_on: Optional[Job]
        :return: Job object representing the enqueued task
        :rtype: Job
        """

    @classmethod
    def perform_task(
        cls,
        job: Job,
        identifier: str,
        module_name: str,
        definition_class: str,
        function_name: str,
        description: Description,
        kwargs: Dict[str, Any],
        parents: ParentDefinitions = (),
    ):
        """
        Execute a process task with comprehensive error handling.

        Loads the process definition, creates an execution context, and invokes the
        specified task function. Handles three categories of errors:

        - NonRetryableProcessError: Logs error, prevents the job from being retried, calls
          on_failed callback, and re-raises
        - CancelProcessError: Cancels the job and its dependents, calls on_cancelled callback
        - Other exceptions: Logs error, calls on_failed callback, and re-raises, so that
          the backend can retry the job if it is configured to

        The on_failed and on_cancelled callbacks are called on the process, and then on
        each process which encloses it.

        The task execution is wrapped with the definition's around_task context manager,
        allowing the definition to perform setup and teardown logic.

        :param job: Job object that can be cancelled or have dependents deleted
        :type job: Job
        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param function_name: Name of the task method to execute
        :type function_name: str
        :param description: Human-readable description of the task
        :type description: Description
        :param kwargs: Keyword arguments to pass to the task function
        :type kwargs: Dict[str, Any]
        :param parents: Definitions of the enclosing processes, innermost first
        :type parents: ParentDefinitions

        :raises NonRetryableProcessError: When task execution raises a non-retryable error
        :raises Exception: When task execution raises an unhandled error (retryable)
        """

        definition = load_definition(module_name, definition_class)
        task_func = getattr(definition, function_name)

        signature = inspect.signature(task_func)
        has_context = "context" in signature.parameters

        context = Context(
            identifier=identifier,
            step=function_name,
            description=description,
        )
        try:
            with definition.around_task(
                identifier=identifier,
                step=function_name,
                description=description,
                context=context,
            ):
                if has_context:
                    task_func(context=context, **kwargs)
                else:
                    task_func(**kwargs)

        except NonRetryableProcessError as e:
            logger.error(
                "Failed to execute task '%s', a non-retryable error was raised.",
                function_name,
                exc_info=True,
                stack_info=True,
            )
            cls.prevent_retry(job)
            cls._notify_failed(definition, identifier, function_name, e, parents)
            # re-raise error to fail job
            raise

        except CancelProcessError:
            logger.info(
                "Task '%s' cancelled the process [%s].", function_name, identifier
            )
            cls.cancel_job(job)
            definition.on_cancelled(identifier)
            cls._notify_parents_cancelled(identifier, parents)
            # ignore error

        except Exception as e:
            logger.error(
                "Failed to execute task '%s' due to an unhandled error.",
                function_name,
                exc_info=True,
                stack_info=True,
            )
            cls._notify_failed(definition, identifier, function_name, e, parents)
            # re-raise error to fail job
            raise

    @staticmethod
    def _notify_failed(
        definition: "ProcessDefinition",
        identifier: str,
        step: str,
        error: Exception,
        parents: ParentDefinitions,
    ):
        """
        Call ``on_failed`` of the process, and then of each enclosing process.

        Errors raised by the hooks are only logged, so that the job fails with the
        error of the task, and each of the processes is notified.
        """
        try:
            definition.on_failed(identifier, step, error)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Failed to call on_failed [%s].", identifier)

        for module_name, definition_class in parents:
            try:
                parent = load_definition(module_name, definition_class)
                parent.on_failed(identifier, step, error)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception(
                    "Failed to call on_failed of %s.%s [%s].",
                    module_name,
                    definition_class,
                    identifier,
                )

    @staticmethod
    def _notify_parents_cancelled(identifier: str, parents: ParentDefinitions):
        """Call ``on_cancelled`` of each enclosing process, innermost first."""
        for module_name, definition_class in parents:
            load_definition(module_name, definition_class).on_cancelled(identifier)

    @classmethod
    def prevent_retry(cls, job: Job):
        """
        Prevent a job from being retried once it fails.

        Called when a task raises ``NonRetryableProcessError``. Does nothing by
        default, for backends which don't retry jobs.

        :param job: The job of the task which failed
        :type job: Job
        """

    @classmethod
    def cancel_job(cls, job: Job):
        """
        Cancel a job, and delete the jobs which follow it.

        Called when a task raises ``CancelProcessError``. Override it if the
        job's ``delete_dependents`` only deletes direct dependents, and the remaining
        jobs could still run.

        :param job: The job of the task which cancelled the process
        :type job: Job
        """
        job.cancel()
        job.delete_dependents()  # clean up

    @abstractmethod
    def enqueue_perform_complete(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        depends_on: Optional[Union[Job, List[Job]]] = None,
    ) -> Job:  # pragma: no cover
        """
        Enqueue a process completion callback.

        Schedules the execution of the process completion callback, which allows the
        process definition to perform finalization logic when all tasks have completed.
        Can depend on one or more jobs.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        :param depends_on: Optional job or list of jobs that this job depends on.
            If provided, this job will not execute until all dependencies complete.
        :type depends_on: Optional[Union[Job, List[Job]]]
        :return: Job object representing the enqueued task
        :rtype: Job
        """

    @staticmethod
    def perform_complete(
        identifier: str,
        module_name: str,
        definition_class: str,
    ):
        """
        Execute the process completion callback.

        Loads the process definition and invokes its completion callback. This method
        is typically called by the backend after all process tasks have completed
        successfully.

        It is implemented as a staticmethod, to allow for the most flexibility in
        backend implementations.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class to instantiate
        :type definition_class: str
        """

        definition = load_definition(module_name, definition_class)
        definition.on_completed(identifier)

    def enqueue_perform_join(
        self,
        identifier: str,
        module_name: str,
        definition_class: str,
        depends_on: Optional[Union[Job, List[Job]]] = None,
    ) -> Job:
        """
        Enqueue a job which joins the steps of a block within a process.

        The job marks the end of a sequential or concurrent block, for the next step
        to depend on. It should run :meth:`perform_join`, which does nothing.

        Backends which don't override this method fall back to
        :meth:`enqueue_perform_complete`, which keeps the order of the steps but also
        calls the process completion callback at the end of each block.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class
        :type definition_class: str
        :param depends_on: Optional job or list of jobs that this job depends on.
            If provided, this job will not execute until all dependencies complete.
        :type depends_on: Optional[Union[Job, List[Job]]]
        :return: Job object representing the enqueued job
        :rtype: Job
        """
        return self.enqueue_perform_complete(
            identifier=identifier,
            module_name=module_name,
            definition_class=definition_class,
            depends_on=depends_on,
        )

    @staticmethod
    def perform_join(
        identifier: str,
        module_name: str,
        definition_class: str,
    ):
        """
        Join the steps of a block, without calling any process callback.

        :param identifier: Unique identifier for the process execution instance
        :type identifier: str
        :param module_name: Fully qualified module name containing the process definition
        :type module_name: str
        :param definition_class: Name of the process definition class
        :type definition_class: str
        """
        logger.debug(
            "Joined block of %s.%s process [%s].",
            module_name,
            definition_class,
            identifier,
        )

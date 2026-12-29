"""
Process module.
"""

import enum
import logging
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any, Generator, Iterator, List, Optional, Sequence, Type, Union

from .backend import Backend, Job
from .builder import Builder
from .context import Context
from .steps import Step, Steps
from .types import Description, Options, TaskOptions
from .utils import to_dict

logger = logging.getLogger(__name__)


class Process(ABC):
    """Abstract base class for process execution workflows.

    A Process represents an executable workflow composed of multiple steps that can be
    enqueued and executed by a backend. Processes are created with an identifier and
    a process definition that specifies the workflow structure.

    This is an abstract base class that must be subclassed to implement specific
    execution strategies (e.g., sequential, concurrent).

    :param identifier: Unique identifier for this process instance
    :type identifier: str
    :param definition: The ProcessDefinition class that defines the workflow structure
    :type definition: Type[ProcessDefinition]
    :param is_block:
        Whether this is a block of steps within a process, rather than a process
        with its own ``on_started`` and ``on_completed`` lifecycle calls.
        Defaults to False.
    :type is_block: bool
    :param parents:
        Definitions of the processes which enclose this one, innermost first.
        Defaults to none.
    :type parents: Sequence[Type[ProcessDefinition]]

    :ivar identifier: Unique identifier for this process instance
    :type identifier: str
    :ivar definition: The ProcessDefinition class associated with this process
    :type definition: Type[ProcessDefinition]
    :ivar steps: Collection of steps that comprise this process workflow
    :type steps: Steps
    :ivar is_block: Whether this is a block of steps within a process
    :type is_block: bool
    :ivar parents: Definitions of the enclosing processes, innermost first
    :type parents: List[Type[ProcessDefinition]]
    """

    def __init__(
        self,
        identifier: str,
        definition: Type["ProcessDefinition"],
        is_block: bool = False,
        parents: Sequence[Type["ProcessDefinition"]] = (),
    ):
        """Initialize a new Process instance.

        :param identifier: Unique identifier for this process instance
        :type identifier: str
        :param definition: The ProcessDefinition class that defines the workflow
        :type definition: Type[ProcessDefinition]
        :param is_block: Whether this is a block of steps within a process
        :type is_block: bool
        :param parents: Definitions of the enclosing processes, innermost first
        :type parents: Sequence[Type[ProcessDefinition]]
        """
        self.identifier = identifier
        self.definition: Type[ProcessDefinition] = definition
        self.steps = Steps()
        self.is_block = is_block
        self.parents: List[Type[ProcessDefinition]] = list(parents)

    @property
    def is_process(self) -> bool:
        """Check if this object is a Process.

        This property provides a consistent way to identify Process instances
        throughout the framework.

        :return: Always returns True
        :rtype: bool
        """
        return True

    @abstractmethod
    def enqueue(
        self, backend: Backend, start_job: Optional[Job] = None
    ) -> Job:  # pragma: no cover
        """Enqueue this process for execution on the specified backend.

        This abstract method must be implemented by subclasses to define how the
        process and its steps are queued for execution. Different execution modes
        (sequential, concurrent) will have different enqueueing strategies.

        :param backend: The execution backend that will run the process
        :type backend: Backend
        :param start_job:
            Optional job to execute before this process begins.
            Used for chaining processes together.
        :type start_job: Optional[Job]

        :return: A Job representing the enqueued process execution
        :rtype: Job

        :raises NotImplementedError: If subclass does not implement this method

        .. note::
           Subclasses must implement this method to define their specific
           execution strategy (sequential vs concurrent ordering, dependency
           management, etc.)
        """

    def _enqueue_start(
        self, backend: Backend, start_job: Optional[Job], **kwargs: Any
    ) -> Job:
        """Return the job which the first steps of this process depend on.

        A block belongs to a process which has already started, so its steps follow
        on from ``start_job``. A process, including a sub-process, has its own start
        job, which waits for ``start_job`` if there is one.
        """
        if self.is_block and start_job:
            return start_job
        return backend.enqueue_perform_start(depends_on=start_job, **kwargs)

    def _enqueue_task(
        self, backend: Backend, step: Step, depends_on: Job, **kwargs: Any
    ) -> Job:
        """Enqueue the task of a step, and return its job."""
        if self.parents and backend.supports_parents:
            kwargs["parents"] = [
                (parent.__module__, parent.__qualname__) for parent in self.parents
            ]
        # only given when needed, as for the parents
        if step.options != TaskOptions():
            if backend.supports_task_options:
                kwargs["task_options"] = step.options
            else:
                logger.warning(
                    "%s doesn't support the timeout and retry options of '%s'.",
                    type(backend).__name__,
                    step.func.__name__,
                )
        return backend.enqueue_perform_task(
            function_name=step.func.__name__,
            description=step.description,
            kwargs=step.kwargs,
            depends_on=depends_on,
            **kwargs,
        )

    def _enqueue_end(
        self, backend: Backend, depends_on: Union[Job, List[Job]], **kwargs: Any
    ) -> Job:
        """Return the job which whatever follows this process depends on.

        The process which a block belongs to still has to complete, so a block only
        joins its steps, without calling ``on_completed``.
        """
        if self.is_block:
            return backend.enqueue_perform_join(depends_on=depends_on, **kwargs)
        return backend.enqueue_perform_complete(depends_on=depends_on, **kwargs)

    @contextmanager
    def _release_when_enqueued(
        self, backend: Backend, start_job: Optional[Job], first: Job
    ) -> Iterator[None]:
        """Release the first job once the steps are enqueued, or discard it on error.

        Only applies to the outermost process, which has no ``start_job``.
        """
        try:
            yield
        except Exception:
            if start_job is None:
                try:
                    backend.discard_start(first)
                except Exception:  # pylint: disable=broad-exception-caught
                    logger.exception("Failed to discard process [%s].", self.identifier)
            raise
        if start_job is None:
            backend.release_start(first)

    def __str__(self):
        """Return a human-readable string representation of the Process."""
        return (
            f"{self.__class__.__name__}("
            f"id={self.identifier},"
            f"definition={self.definition.__name__},"
            f"steps={len(self.steps)},"
            ")"
        )

    def __repr__(self):
        """Return a developer-focused string representation of the Process."""
        return (
            f"{self.__class__.__name__}("
            f"id={self.identifier},"
            f"definition={self.definition.__name__},"
            f"steps={len(self.steps)},"
            ")"
        )


class SequentialProcess(Process):
    """A process that executes its steps in sequential order.

    SequentialProcess is a concrete implementation of the Process base class that
    enqueues steps for execution in a strict sequential manner. Each step must
    complete before the next step begins, creating a chain of dependent jobs.
    """

    def enqueue(self, backend: Backend, start_job: Optional[Job] = None) -> Job:
        """Enqueue this process for execution on the specified backend."""
        base_kwargs = to_dict(
            identifier=self.identifier,
            module_name=self.definition.__module__,
            definition_class=self.definition.__qualname__,
        )

        job = first = self._enqueue_start(backend, start_job, **base_kwargs)

        with self._release_when_enqueued(backend, start_job, first):
            for step in self.steps:
                if isinstance(step, Process):
                    job = step.enqueue(backend=backend, start_job=job)
                else:
                    job = self._enqueue_task(backend, step, job, **base_kwargs)

            end = self._enqueue_end(backend, job, **base_kwargs)
        return end


class ConcurrentProcess(Process):
    """A process that executes its steps concurrently in parallel.

    ConcurrentProcess is a concrete implementation of the Process base class that
    enqueues steps for parallel execution. All steps depend only on the initial
    start job and can execute simultaneously, with a final completion job that
    depends on all step jobs finishing.
    """

    def enqueue(self, backend: Backend, start_job: Optional[Job] = None) -> Job:
        """Enqueue this process for execution on the specified backend."""
        base_kwargs = to_dict(
            identifier=self.identifier,
            module_name=self.definition.__module__,
            definition_class=self.definition.__qualname__,
        )

        job = self._enqueue_start(backend, start_job, **base_kwargs)

        jobs = []
        with self._release_when_enqueued(backend, start_job, job):
            for step in self.steps:
                if isinstance(step, Process):
                    jobs.append(step.enqueue(backend=backend, start_job=job))
                else:
                    jobs.append(self._enqueue_task(backend, step, job, **base_kwargs))

            # an empty block must still wait for the step before it
            end = self._enqueue_end(backend, jobs or job, **base_kwargs)
        return end


class ExecutionMode(enum.Enum):
    """
    Defines the available execution modes for the process.

    The execution mode determines how tasks within a process are executed.
    Sequential execution runs tasks one after another in order, while
    concurrent execution allows tasks to run in parallel.
    """

    SEQUENTIAL = SequentialProcess
    """
    Sequential execution mode. Tasks are executed one at a time in the
    order they are defined. Each task completes before the next begins.
    This is the default execution mode for processes.
    """

    CONCURRENT = ConcurrentProcess
    """
    Concurrent execution mode. Tasks are executed in parallel, allowing
    multiple tasks to run simultaneously. This mode is suitable for processes
    with independent tasks that can benefit from parallel execution.
    """


class ProcessDefinition(ABC):
    """Base class for defining workflow processes in Tasktronaut.

    This class serves as the foundation for creating custom process definitions.
    Subclasses must implement the :meth:`define_process` method to specify the
    workflow structure using the provided :class:`Builder` instance.

    :ivar description: Optional description of the process. Defaults to None.
    :type description: Optional[Description]
    :ivar execution_mode:
        The execution mode for the process (SEQUENTIAL or CONCURRENT).
        Defaults to SEQUENTIAL.
    :type execution_mode: ExecutionMode
    :ivar strict_arguments:
        Whether expected arguments must already be of the expected type.
        Defaults to False.
    :type strict_arguments: bool

    Example::

            class MyProcess(ProcessDefinition):
                execution_mode = ExecutionMode.SEQUENTIAL

                def define_process(self, builder: Builder):
                    builder.task(self.my_task)

                @task
                def my_task(self, context, **kwargs):
                    print("Executing task")
    """

    description: Description = None
    """
    Optional description of the process, used for its tasks which don't have their own.
    Defaults to None.
    """

    execution_mode: ExecutionMode = ExecutionMode.SEQUENTIAL
    """The execution mode for the process (SEQUENTIAL or CONCURRENT)."""

    strict_arguments: bool = False
    """
    Whether :meth:`Builder.expected_arguments` only accepts values which are already of the
    expected type, rather than also those which can be converted to it, such as ``"5"`` for
    ``int``. It isn't applied to sub-processes, which have their own. Defaults to False.
    """

    @abstractmethod
    def define_process(self, builder: Builder):  # pragma: no cover
        """Define the workflow process structure.

        This method must be implemented by subclasses to specify the
        tasks and execution flow of the process using the provided builder.

        :param builder:
            The builder instance used to construct the process workflow.
        :type builder: Builder
        :raises NotImplementedError: If not implemented by subclass.

        Example::

                def define_process(self, builder: Builder):
                    builder.task(self.first_task)
                    with builder.concurrent() as block:
                        block.task(self.second_task)
                        block.task(self.third_task)
                    builder.task(self.fourth_task)
        """

    @classmethod
    def build(
        cls,
        identifier: Optional[str] = None,
        options: Optional[Options] = None,
        **kwargs,
    ) -> Process:
        """Build and return a Process instance from this definition.

        This class method constructs a complete process by instantiating the
        definition class, invoking :meth:`define_process`, and returning the
        fully configured process.

        :param identifier:
            Unique identifier for the process instance. If not provided,
            a random UUID hex string is generated.
        :type identifier: Optional[str]
        :param options:
            Configuration options to pass to the builder for conditional
            process logic.
        :type options: Optional[Options]
        :param kwargs:
            Additional keyword arguments passed to tasks during execution. Every task
            receives all of them, so tasks must accept the ones they don't use.
        :type kwargs: Dict[str, Any]
        :return: A fully configured process ready for execution.
        :rtype: Process

        Example::

                process = MyProcess.build(
                    identifier="my-process-001",
                    options={"debug": True},
                    user_id=123
                )
        """

        builder = Builder(
            process=cls.execution_mode.value(
                identifier=identifier or uuid.uuid4().hex,
                definition=cls,
            ),
            options=options,
            description=cls.description,
            kwargs=kwargs,
        )
        cls().define_process(builder)
        return builder.process

    def on_started(self, identifier: str):
        """Lifecycle hook called when the process starts execution.

        This method is invoked automatically when process execution begins.
        Override to implement custom startup logic such as resource initialization
        or logging.

        :param identifier: The unique identifier of the process instance.
        :type identifier: str

        Note:
            The default implementation logs an informational message indicating
            the process has started.
        """
        logger.info("%s started [%s].", self.__class__.__name__, identifier)

    @contextmanager
    def around_task(
        self,
        identifier: str,
        step: str,
        description: Description,
        context: Context,  # pylint: disable=unused-argument
    ) -> Generator[None, None, None]:
        """Lifecycle hook called around the execution of a task. It is a context manager
        that wraps individual task execution.

        This method provides a context for task execution, allowing pre- and
        post-task actions such as logging, metrics collection, or resource
        management. Override to implement custom behavior around task execution.

        :param identifier: The unique identifier of the process instance.
        :type identifier: str
        :param step: The step identifier within the process.
        :type step: str
        :param description: Human-readable description of the task being executed.
        :type description: Description
        :param context:
            The context for the invocation of the task. Attributes can be set on this
            object to pass additional metadata to the task if needed.
        :type context: Context

        :yield: Control is yielded during task execution.
        :rtype: Generator[None, None, None]

        Example::

                @contextmanager
                def around_task(self, identifier, step, description, context):
                    start_time = time.time()
                    with super().around_task(identifier, step, description, context):
                        yield
                    duration = time.time() - start_time
                    logger.info(f"Task took {duration:.2f}s")

        Note:
            The default implementation logs when task execution begins and completes.
        """
        logger.info(
            "Executing '%s' (%s) of %s process [%s].",
            description,
            step,
            self.__class__.__name__,
            identifier,
        )

        yield

        logger.info(
            "Completed '%s' (%s) of %s process [%s].",
            description,
            step,
            self.__class__.__name__,
            identifier,
        )

    def on_completed(self, identifier: str):
        """Lifecycle hook called when the process completes successfully.

        This method is invoked automatically when all process tasks complete
        without errors. Override to implement custom completion logic such as
        cleanup, notifications, or result processing.

        :param identifier: The unique identifier of the process instance.
        :type identifier: str

        Note:
            The default implementation logs an informational message indicating
            the process has completed.
        """
        logger.info("%s completed [%s].", self.__class__.__name__, identifier)

    def on_failed(self, identifier: str, step: str, e: Exception):
        """Lifecycle hook called when the process fails due to an exception.

        This method is invoked automatically when a task raises an exception
        during process execution. Override to implement custom error handling
        such as rollback operations, error notifications, or recovery attempts.

        It is called for every failed attempt, including those which the backend will
        retry. If a task of a sub-process fails, this is called for the sub-process, and
        then for each process which encloses it. Errors raised by this method are logged.

        :param identifier: The unique identifier of the process instance.
        :type identifier: str
        :param step: The step identifier where the failure occurred.
        :type step: str
        :param e: The exception that caused the failure.
        :type e: Exception

        Note:
            The default implementation logs an error message with the exception details.
        """
        logger.error(
            "%s failed executing %s step [%s].\n%s",
            self.__class__.__name__,
            step,
            identifier,
            e,
        )

    def on_cancelled(self, identifier: str):
        """Lifecycle hook called when the process is cancelled.

        This method is invoked automatically when process execution is
        deliberately cancelled before completion. Override to implement custom
        cancellation logic such as cleanup or state restoration.

        If a task of a sub-process cancels, this is called for the sub-process, and
        then for each process which encloses it. Tasks of concurrent branches which
        had already started can still be running.

        :param identifier: The unique identifier of the process instance.
        :type identifier: str

        Note:
            The default implementation logs a warning message indicating
            the process was cancelled.
        """
        logger.warning("%s cancelled [%s].", self.__class__.__name__, identifier)

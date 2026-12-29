"""
Context module.
"""

from .types import Description


class Context:  # pylint: disable=too-few-public-methods
    """
    Describes the execution of a single task.

    A new context is created each time a task is executed. It is given to
    :meth:`~tasktronaut.ProcessDefinition.around_task`, and to the task itself if it
    has a ``context`` parameter. ``around_task`` can set further attributes on it, for
    the task to use.

    It isn't shared between the tasks of a process, and doesn't hold their arguments,
    which are passed to each task as keyword arguments.

    :param identifier: Unique identifier of the process instance
    :type identifier: Optional[str]
    :param step: Name of the task method being executed
    :type step: Optional[str]
    :param description: Human-readable description of the task
    :type description: Description
    """

    def __init__(
        self,
        identifier: str | None = None,
        step: str | None = None,
        description: Description = None,
    ):
        self.identifier = identifier
        self.step = step
        self.description = description

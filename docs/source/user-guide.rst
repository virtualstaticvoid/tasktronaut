User Guide
==========

Introduction
------------

Tasktronaut is a Python library for defining and executing processes composed of individual tasks.

It provides a declarative API for organizing tasks into complex workflows with support for sequential
execution, concurrent execution, conditional logic, iteration, and nested sub-processes.

Getting Started
---------------

Basic Process Definition
~~~~~~~~~~~~~~~~~~~~~~~~

To create a process, subclass ``ProcessDefinition`` and implement the ``define_process`` method:

.. code-block:: python

    from tasktronaut import ProcessDefinition, Builder

    class MyProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.task(self.step_one)
            builder.task(self.step_two)
            builder.task(self.step_three)

        def step_one(self, **kwargs):
            print("Executing step one")

        def step_two(self, **kwargs):
            print("Executing step two")

        def step_three(self, **kwargs):
            print("Executing step three")

The ``builder`` object is used to add tasks and structure your process flow.

The other examples in this guide leave out the imports from ``tasktronaut`` and ``typing``, and tasks which aren't relevant.


Tasks
-----

Defining Tasks
~~~~~~~~~~~~~~

Tasks are methods of the process definition that perform work within a process. They are looked up by name when they are executed, so functions defined elsewhere, and methods whose names start with two underscores, can't be used. There are several ways to define tasks:

**Simple Methods:**

Any method can be used as a task. It is called with all of the arguments of the process, as keyword arguments, so accept ``**kwargs`` for the ones it doesn't use:

.. code-block:: python

    def my_task(self, **kwargs):
        # Task implementation
        pass

**Context-Aware Methods:**

Methods with a ``context`` parameter receive a ``Context`` object, which describes the execution of the task:

.. code-block:: python

    from tasktronaut import Context

    def my_task(self, context: Context, **kwargs):
        print(context.identifier)  # of the process
        print(context.step)  # "my_task"
        print(context.description)

Each task gets its own context, so it can't be used to pass state from one task to another. The ``around_task`` hook receives the same object, and can set further attributes for the task to use:

.. code-block:: python

    from contextlib import contextmanager

    @contextmanager
    def around_task(self, identifier, step, description, context):
        with open_connection() as connection:
            context.connection = connection
            with super().around_task(identifier, step, description, context):
                yield

**Task Decorator:**

Use the ``@task`` decorator to add metadata like descriptions:

.. code-block:: python

    from tasktronaut import task

    @task(description="Processes data input")
    def my_task(self, **kwargs):
        pass

    @task()
    def another_task(self, **kwargs):
        pass

    @task
    def simple_task(self, **kwargs):
        pass

A task without a description uses the one given to the enclosing ``each``, ``transform`` or block, or else the ``description`` of the process definition.


Execution Modes
---------------

Sequential Execution
~~~~~~~~~~~~~~~~~~~~

By default, tasks execute one after another in the order they are defined. Set the execution mode explicitly:

.. code-block:: python

    from tasktronaut import ExecutionMode, ProcessDefinition

    class SequentialProcess(ProcessDefinition):
        execution_mode = ExecutionMode.SEQUENTIAL

        def define_process(self, builder: Builder):
            builder.task(self.task_a)
            builder.task(self.task_b)
            builder.task(self.task_c)

Tasks execute in order: task_a, then task_b, then task_c.

Concurrent Execution
~~~~~~~~~~~~~~~~~~~~

Execute multiple tasks in parallel:

.. code-block:: python

    class ConcurrentProcess(ProcessDefinition):
        execution_mode = ExecutionMode.CONCURRENT

        def define_process(self, builder: Builder):
            builder.task(self.task_a)
            builder.task(self.task_b)
            builder.task(self.task_c)

All three tasks may execute simultaneously.


Process Structure
-----------------

Sequential and Concurrent Blocks
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Group tasks into sequential or concurrent sections within a larger process:

.. code-block:: python

    class MixedProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.task(self.setup)

            # Run these tasks sequentially
            with builder.sequential() as b:
                b.task(self.step_one)
                b.task(self.step_two)

            # Run these tasks concurrently
            with builder.concurrent() as b:
                b.task(self.parallel_task_a)
                b.task(self.parallel_task_b)

            builder.task(self.cleanup)

This allows fine-grained control over execution flow within a single process.


Input Arguments
---------------

Defining Expected Arguments
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Specify the input arguments your process accepts with type hints:

.. code-block:: python

    import datetime
    from typing import List, Optional

    class ProcessWithArguments(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.expected_arguments(
                name=str,
                count=int,
                date=datetime.date,
                tags=List[str],
                description=Optional[str],
                data=None,  # Any type accepted
            )
            builder.task(self.process_data)

        def process_data(self, name: str, count: int, **kwargs):
            pass

Pass the arguments when building the process:

.. code-block:: python

    process = ProcessWithArguments.build(
        name="example",
        count=1,
        date=datetime.date(2025, 1, 1),
        tags=["a", "b"],
        description=None,
        data={},
    )

A missing argument raises ``TypeError``, and one of the wrong type raises ``ValueError``. Values which can be converted to the expected type are also accepted, such as ``"5"`` for ``int``, but they aren't converted: tasks receive the value as it was given. Additional arguments aren't checked.

Set ``strict_arguments`` to only accept values which are already of the expected type:

.. code-block:: python

    class StrictProcess(ProcessDefinition):
        strict_arguments = True

        def define_process(self, builder: Builder):
            builder.expected_arguments(count=int)  # "5", 5.0 and True raise ValueError
            builder.task(self.process_data)

It only applies to the definition it is set on, so set it on sub-processes as well if needed.

The arguments are passed to every task as keyword arguments. The names ``identifier`` and ``options`` are parameters of ``build``, and ``context`` is used for the ``Context`` object, so don't use them for your own arguments.


Conditional Logic
-----------------

Using Options
~~~~~~~~~~~~~

Include or exclude tasks based on options:

.. code-block:: python

    class ConditionalProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            if builder.option("enable_validation", False):
                builder.task(self.validate_input)

            builder.task(self.process)

            if builder.option("enable_logging", True):
                builder.task(self.log_results)

The first argument is the option name, and the second is the default value. Options are given separately from the arguments, and aren't passed to tasks:

.. code-block:: python

    process = ConditionalProcess.build(options={"enable_validation": True})


Iteration
---------

The Each Pattern
~~~~~~~~~~~~~~~~

Iterate over a collection and execute tasks for each item:

.. code-block:: python

    from typing import Iterator, List

    class IterativeProcess(ProcessDefinition):
        def items(self, files: List[str], **_) -> Iterator[dict]:
            for file in files:
                yield {"filename": file}

        def define_process(self, builder: Builder):
            for iteration in builder.each(self.items):
                iteration.task(self.process_file)

        def process_file(self, filename: str, **kwargs):
            print(f"Processing {filename}")

The ``items`` method is a generator that yields dictionaries of arguments for each iteration.

These *replace* the arguments of the process for the tasks of the iteration. To add to them instead, use ``to_kwargs``:

.. code-block:: python

    from tasktronaut.utils import to_kwargs

    def items(self, files: List[str], **kwargs) -> Iterator[dict]:
        for file in files:
            yield to_kwargs(kwargs, filename=file)

**With Descriptions:**

Optionally provide descriptions for each iteration:

.. code-block:: python

    from typing import Iterator, List, Tuple

    class IterativeProcessWithDescriptions(ProcessDefinition):
        def items(self, files: List[str], **_) -> Iterator[Tuple[dict, str]]:
            for file in files:
                yield ({"filename": file}, f"Processing {file}")

        def define_process(self, builder: Builder):
            for iteration in builder.each(self.items):
                iteration.task(self.process_file)


Transformation
--------------

The Transform Pattern
~~~~~~~~~~~~~~~~~~~~~

Transform input arguments before executing tasks:

.. code-block:: python

    class TransformingProcess(ProcessDefinition):
        def transform_input(self, raw_data: str, **_) -> dict:
            return {
                "processed_data": raw_data.upper(),
            }

        def define_process(self, builder: Builder):
            with builder.transform(self.transform_input) as transformed:
                transformed.task(self.process)

        def process(self, processed_data: str, **kwargs):
            pass

The transform method receives the input arguments and returns a dictionary of transformed arguments. As with ``each``, they replace the arguments of the process within the block; use ``to_kwargs`` to add to them instead.

**With Descriptions:**

Include descriptions for transformed sections:

.. code-block:: python

    from typing import Tuple

    class TransformingProcessWithDescription(ProcessDefinition):
        def transform_input(self, item_id: int, **_) -> Tuple[dict, str]:
            return (
                {"processed_id": item_id * 2},
                f"Processing item {item_id}",
            )

        def define_process(self, builder: Builder):
            with builder.transform(self.transform_input) as transformed:
                transformed.task(self.process)


Sub-Processes
-------------

Nesting Processes
~~~~~~~~~~~~~~~~~

Include another ``ProcessDefinition`` as a sub-process:

.. code-block:: python

    class ValidationProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.task(self.check_schema)
            builder.task(self.check_constraints)

    class MainProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.task(self.load_data)
            builder.sub_process(ValidationProcess)
            builder.task(self.save_data)

Sub-processes allow you to compose larger workflows from smaller, reusable process definitions.

The lifecycle hooks of a sub-process, such as ``on_started`` and ``on_completed``, are called on its own definition, whether it is sequential or concurrent.


Failures
--------

If a task raises an exception, the task fails, and the steps which follow it don't run. With the RQ backend they remain in the deferred job registry, so they carry on if the failed job is requeued and then succeeds.

Override ``on_failed`` to handle failures:

.. code-block:: python

    class ImportProcess(ProcessDefinition):
        def on_failed(self, identifier: str, step: str, e: Exception):
            print(f"Failed to execute {step} [{identifier}]: {e}")

If a task of a sub-process fails, ``on_failed`` is called on the definition of the sub-process first, then on each enclosing definition.

Tasks are only retried if they, or the backend, specify ``retries``; see :ref:`retries`. ``on_failed`` is called for each failed attempt. Raise ``NonRetryableProcessError`` to fail a task without retrying it:

.. code-block:: python

    from tasktronaut import NonRetryableProcessError

    def import_file(self, filename: str, **kwargs):
        if not filename.endswith(".csv"):
            raise NonRetryableProcessError(f"Unsupported file: {filename}")

``on_failed`` isn't called for errors raised by ``on_started`` or ``on_completed``.


Cancellation
------------

Raise ``CancelProcessError`` from a task to cancel the process:

.. code-block:: python

    from tasktronaut import CancelProcessError

    class ImportProcess(ProcessDefinition):
        def define_process(self, builder: Builder):
            builder.task(self.check_for_changes)
            builder.task(self.import_changes)

        def check_for_changes(self, **kwargs):
            if not has_changes():
                raise CancelProcessError()

        def import_changes(self, **kwargs):
            pass

        def on_cancelled(self, identifier: str):
            print(f"Nothing to import [{identifier}]")

With the RQ backend, none of the waiting tasks of the process will run, including those of other concurrent branches. Tasks which have already started are left to finish, so they can still be running when ``on_cancelled`` is called. If more than one of them cancels the process, ``on_cancelled`` is called for each.

Only tasks can cancel the process. An error raised by a lifecycle hook such as ``on_started``, including ``CancelProcessError``, fails its job instead.

Cancelling a sub-process also cancels the processes which enclose it. ``on_cancelled`` is called on the definition of the sub-process first, then on each enclosing definition.


Advanced Patterns
-----------------

Combining Multiple Patterns
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Complex workflows can combine multiple patterns:

.. code-block:: python

    class ComplexProcess(ProcessDefinition):
        def get_batches(self, items: List[str], **_) -> Iterator[Tuple[dict, str]]:
            for i in range(0, len(items), 10):
                batch = items[i:i+10]
                yield ({"batch": batch}, f"Batch {i//10}")

        def define_process(self, builder: Builder):
            builder.task(self.setup)

            for batch_iter in builder.each(self.get_batches):
                with batch_iter.transform(self.prepare_batch) as prepared:
                    with prepared.concurrent() as b:
                        b.task(self.process_item_a)
                        b.task(self.process_item_b)

            builder.task(self.finalize)

This process iterates over batches, transforms them, and then processes items concurrently within each batch.


Best Practices
--------------

- **Keep tasks focused**: Each task should have a single responsibility.
- **Use descriptions**: Add task descriptions for clarity and debugging.
- **Handle exceptions**: Include error handling within task methods.
- **Leverage context**: Use the Context object to identify the process and step, such as for logging.
- **Organize related tasks**: Use sub-processes to organize large workflows into logical units.
- **Document arguments**: Clearly define expected arguments in ``expected_arguments()``.
- **Use type hints**: Include type hints for better IDE support and documentation.

# pylint: disable=arguments-differ
import itertools
from unittest import TestCase, mock

from tasktronaut import Builder, ExecutionMode, ProcessDefinition
from tasktronaut.backend import Backend
from tasktronaut.types import TaskOptions


class RecordingBackend(Backend):
    """Records each job with the jobs it directly depends on."""

    def __init__(self):
        self.ids = itertools.count(1)
        self.names = {}
        self.parents = {}
        self.released = []

    def record(self, name, depends_on):
        job = next(self.ids)
        if depends_on is None:
            depends_on = []
        elif not isinstance(depends_on, list):
            depends_on = [depends_on]
        self.names[job] = name
        self.parents[job] = depends_on
        return job

    def enqueue_perform_start(self, definition_class, depends_on=None, **_):
        return self.record(f"{definition_class} started", depends_on)

    def enqueue_perform_task(self, function_name, depends_on=None, **_):
        return self.record(function_name, depends_on)

    def enqueue_perform_complete(self, definition_class, depends_on=None, **_):
        return self.record(f"{definition_class} completed", depends_on)

    def enqueue_perform_join(self, depends_on=None, **_):
        return self.record("join", depends_on)

    def release_start(self, job):
        self.released.append((self.names[job], len(self.names)))

    def ancestors(self, name):
        """Names of every job which must finish before the named task runs."""
        pending = [job for job, value in self.names.items() if value == name]
        found = set()
        while pending:
            for parent in self.parents[pending.pop()]:
                found.add(self.names[parent])
                pending.append(parent)
        return found


class NestedConcurrentProcess(ProcessDefinition):
    def define_process(self, builder: Builder):
        builder.task(self.first)
        with builder.concurrent() as block:
            block.task(self.left)
            block.task(self.right)
        builder.task(self.last)

    def first(self, **_):
        pass

    def left(self, **_):
        pass

    def right(self, **_):
        pass

    def last(self, **_):
        pass


class NestedSequentialProcess(NestedConcurrentProcess):
    def define_process(self, builder: Builder):
        builder.task(self.first)
        with builder.sequential() as block:
            block.task(self.left)
            block.task(self.right)
        builder.task(self.last)


class EmptyConcurrentProcess(ProcessDefinition):
    def define_process(self, builder: Builder):
        builder.task(self.first)
        with builder.concurrent():
            pass
        builder.task(self.last)

    def first(self, **_):
        pass

    def last(self, **_):
        pass


class SequentialSubProcess(ProcessDefinition):
    def define_process(self, builder: Builder):
        builder.task(self.child)

    def child(self, **_):
        pass


class ConcurrentSubProcess(SequentialSubProcess):
    execution_mode = ExecutionMode.CONCURRENT


class SequentialParentProcess(ProcessDefinition):
    sub_process = SequentialSubProcess

    def define_process(self, builder: Builder):
        builder.task(self.first)
        builder.sub_process(self.sub_process)
        builder.task(self.last)

    def first(self, **_):
        pass

    def last(self, **_):
        pass


class ConcurrentParentProcess(SequentialParentProcess):
    sub_process = ConcurrentSubProcess


class ConcurrentDependenciesTestCase(TestCase):
    def test_nested_block_waits_for_previous_step(self):
        backend = RecordingBackend()
        NestedConcurrentProcess.build().enqueue(backend)

        self.assertIn("first", backend.ancestors("left"))
        self.assertIn("first", backend.ancestors("right"))
        self.assertLessEqual({"first", "left", "right"}, backend.ancestors("last"))
        self.assertNotIn("left", backend.ancestors("right"))
        self.assertEqual(
            1, list(backend.names.values()).count("NestedConcurrentProcess started")
        )

    def test_process_completes_once_after_every_step(self):
        for definition in (
            NestedConcurrentProcess,
            NestedSequentialProcess,
            EmptyConcurrentProcess,
        ):
            with self.subTest(definition=definition.__name__):
                backend = RecordingBackend()
                definition.build().enqueue(backend)

                completed = f"{definition.__name__} completed"
                self.assertEqual(1, list(backend.names.values()).count(completed))
                self.assertIn("last", backend.ancestors(completed))

    def test_empty_block_keeps_the_chain(self):
        backend = RecordingBackend()
        EmptyConcurrentProcess.build().enqueue(backend)

        self.assertIn("first", backend.ancestors("last"))


class SubProcessLifecycleTestCase(TestCase):
    """A sub-process starts after the step before it, and completes before the next."""

    def assert_lifecycle(self, parent, child):
        backend = RecordingBackend()
        parent.build().enqueue(backend)

        started, completed = f"{child} started", f"{child} completed"
        names = list(backend.names.values())
        self.assertEqual(1, names.count(started))
        self.assertEqual(1, names.count(completed))
        self.assertEqual(1, names.count(f"{parent.__name__} started"))
        self.assertEqual(1, names.count(f"{parent.__name__} completed"))

        self.assertIn("first", backend.ancestors(started))
        self.assertIn(started, backend.ancestors("child"))
        self.assertIn("child", backend.ancestors(completed))
        self.assertIn(completed, backend.ancestors("last"))

    def test_sequential_sub_process(self):
        self.assert_lifecycle(SequentialParentProcess, "SequentialSubProcess")

    def test_concurrent_sub_process(self):
        self.assert_lifecycle(ConcurrentParentProcess, "ConcurrentSubProcess")

    def test_releases_only_the_root_once_everything_is_enqueued(self):
        for definition in (SequentialParentProcess, ConcurrentParentProcess):
            with self.subTest(definition=definition.__name__):
                backend = RecordingBackend()
                definition.build().enqueue(backend)

                self.assertEqual(
                    [(f"{definition.__name__} started", len(backend.names))],
                    backend.released,
                )


class ParentsTestCase(TestCase):
    """Backends which support it are told which processes enclose a task."""

    class ParentsBackend(RecordingBackend):
        supports_parents = True

    def enqueue(self, backend):
        with mock.patch.object(
            backend, "enqueue_perform_task", wraps=backend.enqueue_perform_task
        ) as enqueue_perform_task:
            SequentialParentProcess.build().enqueue(backend)
        return {
            call.kwargs["function_name"]: call.kwargs
            for call in enqueue_perform_task.call_args_list
        }

    def test_only_passed_for_sub_processes(self):
        calls = self.enqueue(self.ParentsBackend())

        self.assertEqual(
            [(__name__, "SequentialParentProcess")], calls["child"]["parents"]
        )
        self.assertNotIn("parents", calls["first"])

    def test_not_passed_to_other_backends(self):
        for kwargs in self.enqueue(RecordingBackend()).values():
            self.assertNotIn("parents", kwargs)


class TaskOptionsTestCase(TestCase):
    """Backends which support it are given the options of the tasks which have any."""

    class OptionsBackend(RecordingBackend):
        supports_task_options = True

    class OptionsProcess(SequentialSubProcess):
        def define_process(self, builder: Builder):
            builder.task(self.child)
            builder.task(self.child, retries=1)

    def enqueue(self, backend):
        with mock.patch.object(backend, "enqueue_perform_task") as enqueue_perform_task:
            self.OptionsProcess.build().enqueue(backend)
        return [
            call.kwargs.get("task_options")
            for call in enqueue_perform_task.call_args_list
        ]

    def test_supported(self):
        self.assertEqual(
            [None, TaskOptions(retries=1)], self.enqueue(self.OptionsBackend())
        )

    def test_not_supported(self):
        with self.assertLogs("tasktronaut.process", "WARNING") as logs:
            self.assertEqual([None, None], self.enqueue(RecordingBackend()))
        self.assertEqual(1, len(logs.records))

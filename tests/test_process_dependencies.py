# pylint: disable=arguments-differ
import itertools
from unittest import TestCase

from tasktronaut import Builder, ProcessDefinition
from tasktronaut.backend import Backend


class RecordingBackend(Backend):
    """Records each job with the jobs it directly depends on."""

    def __init__(self):
        self.ids = itertools.count(1)
        self.names = {}
        self.parents = {}

    def record(self, name, depends_on):
        job = next(self.ids)
        if depends_on is None:
            depends_on = []
        elif not isinstance(depends_on, list):
            depends_on = [depends_on]
        self.names[job] = name
        self.parents[job] = depends_on
        return job

    def enqueue_perform_start(self, depends_on=None, **_):
        return self.record("start", depends_on)

    def enqueue_perform_task(self, function_name, depends_on=None, **_):
        return self.record(function_name, depends_on)

    def enqueue_perform_complete(self, depends_on=None, **_):
        return self.record("complete", depends_on)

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


class ConcurrentDependenciesTestCase(TestCase):
    def test_nested_block_waits_for_previous_step(self):
        backend = RecordingBackend()
        NestedConcurrentProcess.build().enqueue(backend)

        self.assertIn("first", backend.ancestors("left"))
        self.assertIn("first", backend.ancestors("right"))
        self.assertLessEqual({"first", "left", "right"}, backend.ancestors("last"))
        self.assertNotIn("left", backend.ancestors("right"))
        self.assertEqual(1, list(backend.names.values()).count("start"))

    def test_empty_block_keeps_the_chain(self):
        backend = RecordingBackend()
        EmptyConcurrentProcess.build().enqueue(backend)

        self.assertIn("first", backend.ancestors("last"))

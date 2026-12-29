import unittest
import uuid
from typing import List
from unittest import mock

import fakeredis
import rq
from rq.job import Job, JobStatus
from rq.serializers import JSONSerializer

from tasktronaut import Builder, ProcessDefinition, task
from tasktronaut.backend import Backend
from tasktronaut.backends.rq import DISCARDED_JOB_TTL, RqBackend, RqQueue
from tasktronaut.errors import CancelProcessError, NonRetryableProcessError
from tests.examples import LifecycleProcess
from tests.mocks import MockDefinition


class RqBackendTestCase(unittest.TestCase):
    def setUp(self):
        self.queue = mock.MagicMock()
        self.backend = RqBackend(queue=self.queue)

    def test_enqueue_perform_start(self):
        self.backend.enqueue_perform_start(
            identifier="test",
            module_name="test",
            definition_class="test",
            depends_on="other",
        )
        self.assertTrue(self.queue.enqueue.called)

    def test_enqueue_perform_task(self):
        self.backend.enqueue_perform_task(
            identifier="test",
            module_name="test",
            definition_class="test",
            function_name="test",
            description="test",
            kwargs={},
            depends_on=None,
        )
        self.assertTrue(self.queue.enqueue.called)

    @mock.patch.object(rq, "get_current_job")
    @mock.patch.object(MockDefinition, "task_success")
    def test_rq_perform_task(self, mock_task_success, mock_get_current_job):
        self.backend.rq_perform_task(
            identifier="test",
            module_name=MockDefinition.__module__,
            definition_class=MockDefinition.__qualname__,
            function_name="task_success",
            task_description="test",
            task_kwargs={},
        )
        self.assertTrue(mock_get_current_job.called)
        self.assertTrue(mock_task_success.called)

    def test_enqueue_perform_complete(self):
        self.backend.enqueue_perform_complete(
            identifier="test",
            module_name="test",
            definition_class="test",
            depends_on=None,
        )
        self.assertTrue(self.queue.enqueue.called)

    def test_enqueue_perform_join(self):
        self.backend.enqueue_perform_join(
            identifier="test",
            module_name="test",
            definition_class="test",
            depends_on=None,
        )
        self.queue.enqueue.assert_called_once()
        self.assertEqual(
            self.backend.perform_join, self.queue.enqueue.call_args.args[0]
        )


class CancelInBranch(ProcessDefinition):
    """Cancels from the last step of a sequential block, within a concurrent block."""

    events: List[str] = []

    def define_process(self, builder: Builder):
        with builder.concurrent() as block:
            with block.sequential() as branch:
                branch.task(self.cancel)
            block.task(self.sibling)
        builder.task(self.last)

    def cancel(self, **_):
        raise CancelProcessError()

    def sibling(self, **_):  # pragma: no cover
        self.events.append("sibling")

    def last(self, **_):  # pragma: no cover
        self.events.append("last")

    def on_completed(self, identifier: str):  # pragma: no cover
        self.events.append("on_completed")

    def on_cancelled(self, identifier: str):
        self.events.append("on_cancelled")


class Recorded(ProcessDefinition):  # pylint: disable=abstract-method
    """Records the steps and hooks which run, by definition."""

    events: List[str] = []

    def record(self, event: str):
        self.events.append(f"{type(self).__name__}.{event}")

    def step(self, **_):
        self.record("step")

    def cancel(self, **_):
        raise CancelProcessError()

    def cancel_twice(self, **_):
        # as when the job is cancelled by something else while it runs
        rq.get_current_job().cancel()
        raise CancelProcessError()

    def on_completed(self, identifier: str):
        self.record("on_completed")

    def on_cancelled(self, identifier: str):
        self.record("on_cancelled")


class CancelFirst(Recorded):
    def define_process(self, builder: Builder):
        builder.task(self.cancel)
        builder.task(self.step)
        builder.task(self.step)


class AlreadyCancelled(Recorded):
    def define_process(self, builder: Builder):
        builder.task(self.cancel_twice)
        builder.task(self.step)


class CancelBesideBranch(Recorded):
    def define_process(self, builder: Builder):
        with builder.concurrent() as block:
            block.task(self.cancel)
            with block.sequential() as branch:
                branch.task(self.step)
                with branch.concurrent() as nested:
                    nested.task(self.step)
                    nested.task(self.step)
        builder.task(self.step)


class CancelInner(Recorded):
    def define_process(self, builder: Builder):
        with builder.sequential() as block:
            block.task(self.cancel)


class CancelMiddle(Recorded):
    def define_process(self, builder: Builder):
        with builder.concurrent() as block:
            block.sub_process(CancelInner)


class CancelOuter(Recorded):
    def define_process(self, builder: Builder):
        builder.sub_process(CancelMiddle)
        builder.task(self.step)


class CancelSynchronously(Recorded):
    def define_process(self, builder: Builder):
        with builder.concurrent() as block:
            with block.sequential() as branch:
                branch.task(self.step)
                branch.sub_process(CancelInner)
            block.task(self.step)
        builder.task(self.step)


class FailWithoutRetry(Recorded):
    def define_process(self, builder: Builder):
        builder.task(self.fail)

    def fail(self, **_):
        self.record("fail")
        raise NonRetryableProcessError()


class RetryQueue(RqQueue):
    def enqueue_call(self, *args, **kwargs):
        return super().enqueue_call(*args, **{**kwargs, "retry": rq.Retry(max=2)})


class PostponingQueue(RqQueue):
    """Enqueues later, as django-rq does within a transaction."""

    def enqueue_call(self, *args, **kwargs):
        return None


class CustomBackend(RqBackend):
    @classmethod
    def cancel_job(cls, job):
        Recorded.events.append("cancel_job")
        super().cancel_job(job)


# pylint: disable=too-many-public-methods
class CancelProcessTestCase(unittest.TestCase):
    """Cancelling a process must drop every step which follows, not only the next."""

    def setUp(self):
        self.connection = fakeredis.FakeStrictRedis()
        self.queue = RqQueue(f"test-{uuid.uuid4().hex}", connection=self.connection)
        CancelInBranch.events.clear()
        Recorded.events.clear()

    def work(self):
        rq.SimpleWorker(
            [self.queue], connection=self.connection, queue_class=RqQueue
        ).work(burst=True)

    def enqueue_step(self, identifier, depends_on=None):
        return self.queue.enqueue(
            Backend.perform_join,
            identifier=identifier,
            module_name="test",
            definition_class="test",
            depends_on=depends_on,
        )

    def assert_nothing_waits(self):
        self.assertEqual([], self.queue.get_job_ids())
        self.assertEqual([], self.queue.deferred_job_registry.get_job_ids())
        self.assertEqual([], self.queue.ready_job_registry.get_job_ids(cleanup=False))

    def test_nothing_follows_a_cancelled_branch(self):
        CancelInBranch.build().enqueue(RqBackend(self.queue))
        rq.SimpleWorker(
            [self.queue], connection=self.connection, queue_class=RqQueue
        ).work(burst=True)

        # the sibling only runs if it started before the cancellation
        self.assertIn(
            CancelInBranch.events, (["on_cancelled"], ["sibling", "on_cancelled"])
        )
        self.assertEqual([], self.queue.deferred_job_registry.get_job_ids())

    def test_deletes_every_following_job(self):
        first = self.queue.enqueue(print)
        left = self.queue.enqueue(print, depends_on=first)
        right = self.queue.enqueue(print, depends_on=first)
        join = self.queue.enqueue(print, depends_on=[left, right])
        last = self.queue.enqueue(print, depends_on=[first, join])
        unrelated = self.queue.enqueue(print)

        RqBackend.cancel_job(first)

        for job in (left, right, join, last):
            self.assertFalse(Job.exists(job.id, connection=self.connection))
        self.assertTrue(first.is_canceled)
        self.assertEqual([], first.dependent_ids)
        self.assertEqual([], self.queue.deferred_job_registry.get_job_ids())
        self.assertEqual([unrelated.id], self.queue.get_job_ids())

    def test_does_not_restore_a_job_another_worker_is_readying(self):
        cancelled = self.queue.enqueue(print)
        sibling = self.queue.enqueue(print)
        branch = self.queue.enqueue(print, depends_on=cancelled)
        join = self.queue.enqueue(print, depends_on=[branch, sibling])

        dependencies_are_met = Job.dependencies_are_met
        called = []

        def cancel_then_check(job, *args, **kwargs):
            # the sibling's worker has read the job, but not its dependencies
            if not called:
                called.append(job.id)
                RqBackend.cancel_job(cancelled)
            return dependencies_are_met(job, *args, **kwargs)

        sibling.set_status(JobStatus.FINISHED)
        with mock.patch.object(
            Job, "dependencies_are_met", autospec=True, side_effect=cancel_then_check
        ):
            self.queue.enqueue_dependents(sibling)

        self.assertEqual([join.id], called)
        self.assertFalse(self.connection.exists(join.key))
        self.assertEqual([], self.queue.ready_job_registry.get_job_ids(cleanup=False))

    def test_skips_dependents_which_no_longer_exist(self):
        first = self.queue.enqueue(print)
        dependent = self.queue.enqueue(print, depends_on=first)
        self.connection.delete(dependent.key)

        RqBackend.cancel_job(first)

        self.assertTrue(first.is_canceled)
        self.assertEqual([], first.dependent_ids)

    def test_cancelled_while_the_process_is_being_enqueued(self):
        setup_dependencies = self.queue.setup_dependencies

        def work_after_each_enqueue(job, *args, **kwargs):
            job = setup_dependencies(job, *args, **kwargs)
            self.work()
            return job

        with mock.patch.object(
            self.queue, "setup_dependencies", side_effect=work_after_each_enqueue
        ):
            CancelFirst.build().enqueue(RqBackend(self.queue))
            self.assertEqual([], Recorded.events)
        self.work()

        self.assertEqual(["CancelFirst.on_cancelled"], Recorded.events)
        self.assert_nothing_waits()

    def test_enqueues_the_start_job_with_the_options_of_the_queue(self):
        # e.g. django-rq's queue class applies its `DEFAULT_RESULT_TTL` setting
        enqueue_call = self.queue.enqueue_call
        with mock.patch.object(
            self.queue,
            "enqueue_call",
            side_effect=lambda *a, **kw: enqueue_call(*a, **{**kw, "result_ttl": 42}),
        ):
            CancelFirst.build().enqueue(RqBackend(self.queue))

        (job_id,) = self.queue.get_job_ids()
        start = Job.fetch(job_id, connection=self.connection)
        self.assertTrue(start.func_name.endswith("perform_start"))
        self.assertEqual(42, start.result_ttl)

    def test_synchronous_queue(self):
        queue = RqQueue("sync", connection=self.connection, is_async=False)
        LifecycleProcess.events.clear()
        self.addCleanup(LifecycleProcess.events.clear)

        LifecycleProcess.build().enqueue(RqBackend(queue))

        events = LifecycleProcess.events
        self.assertEqual(1, events.count("LifecycleProcess.on_started"))
        self.assertEqual("LifecycleProcess.on_completed", events[-1])

    def test_another_branch_cancels_concurrently(self):
        left = self.queue.enqueue(print)
        right = self.queue.enqueue(print)
        after_left = self.queue.enqueue(print, depends_on=left)
        after_right = self.queue.enqueue(print, depends_on=right)
        self.queue.enqueue(print, depends_on=[after_left, after_right])

        delete = Job.delete
        called = []

        def cancel_then_delete(job, *args, **kwargs):
            if not called:
                called.append(job.id)
                RqBackend.cancel_job(right)
            return delete(job, *args, **kwargs)

        with mock.patch.object(
            Job, "delete", autospec=True, side_effect=cancel_then_delete
        ):
            RqBackend.cancel_job(left)

        self.assertTrue(called)
        self.assertTrue(left.is_canceled)
        self.assertTrue(right.is_canceled)
        self.assert_nothing_waits()

    def test_deletes_waiting_steps_of_other_branches(self):
        CancelBesideBranch.build().enqueue(RqBackend(self.queue))
        self.work()

        # the first step of the branch can run before the cancellation
        self.assertEqual("CancelBesideBranch.on_cancelled", Recorded.events[-1])
        self.assertLessEqual(len(Recorded.events), 2)
        self.assert_nothing_waits()

    def test_leaves_a_started_step_of_another_branch(self):
        cancelled = self.enqueue_step("a")
        started = self.enqueue_step("a")
        following = self.enqueue_step("a", depends_on=started)
        self.enqueue_step("a", depends_on=[cancelled, following])
        self.queue.remove(started)
        started.set_status(JobStatus.STARTED)

        RqBackend.cancel_job(cancelled)

        self.assertEqual(JobStatus.STARTED, started.get_status())
        self.assertEqual([], started.dependent_ids)
        self.assert_nothing_waits()

    def test_retries_when_another_branch_starts_a_step(self):
        cancelled = self.enqueue_step("a")
        sibling = self.enqueue_step("a")
        self.enqueue_step("a", depends_on=[cancelled, sibling])

        delete = Job.delete
        called = []

        def start_then_delete(job, *args, **kwargs):
            if not called:
                called.append(job.id)
                self.queue.remove(sibling)
                sibling.set_status(JobStatus.STARTED)
            return delete(job, *args, **kwargs)

        with mock.patch.object(
            Job, "delete", autospec=True, side_effect=start_then_delete
        ):
            RqBackend.cancel_job(cancelled)

        self.assertTrue(called)
        self.assertEqual(JobStatus.STARTED, sibling.get_status())
        self.assert_nothing_waits()

    def test_leaves_another_process_with_a_shared_dependent(self):
        cancelled = self.enqueue_step("a")
        other = self.enqueue_step("b")
        unidentified = self.queue.enqueue(print)
        shared = self.queue.enqueue(print, depends_on=[cancelled, other, unidentified])

        RqBackend.cancel_job(cancelled)

        self.assertFalse(Job.exists(shared.id, connection=self.connection))
        self.assertEqual([other.id, unidentified.id], self.queue.get_job_ids())

    def test_skips_a_dependent_without_a_status(self):
        first = self.queue.enqueue(print)
        dependent = self.queue.enqueue(print, depends_on=first)
        self.connection.hdel(dependent.key, "status")

        RqBackend.cancel_job(first)

        self.assertTrue(first.is_canceled)
        self.assertEqual([], first.dependent_ids)

    def test_job_which_is_already_cancelled(self):
        AlreadyCancelled.build().enqueue(RqBackend(self.queue))
        self.work()

        self.assertEqual(["AlreadyCancelled.on_cancelled"], Recorded.events)
        self.assert_nothing_waits()

    def test_notifies_enclosing_processes(self):
        CancelOuter.build().enqueue(RqBackend(self.queue))
        self.work()

        self.assertEqual(
            [
                "CancelInner.on_cancelled",
                "CancelMiddle.on_cancelled",
                "CancelOuter.on_cancelled",
            ],
            Recorded.events,
        )
        self.assert_nothing_waits()

    def test_cancel_with_a_synchronous_queue(self):
        queue = RqQueue("sync", connection=self.connection, is_async=False)
        backend = RqBackend(queue)

        # the same identifier can be used again
        for _ in range(2):
            Recorded.events.clear()
            CancelSynchronously.build(identifier="test").enqueue(backend)
            self.assertEqual(
                [
                    "CancelSynchronously.step",
                    "CancelInner.on_cancelled",
                    "CancelSynchronously.on_cancelled",
                ],
                Recorded.events,
            )

    def test_non_retryable_error_is_not_retried(self):
        self.queue = RetryQueue(self.queue.name, connection=self.connection)
        FailWithoutRetry.build().enqueue(RqBackend(self.queue))
        self.work()

        self.assertEqual(["FailWithoutRetry.fail"], Recorded.events)
        self.assertEqual(1, self.queue.failed_job_registry.count)

    def test_queue_which_postpones_enqueueing(self):
        queue = PostponingQueue("postponing", connection=self.connection)
        with self.assertRaisesRegex(RuntimeError, "on_commit"):
            CancelFirst.build().enqueue(RqBackend(queue))

    def test_error_while_enqueueing_discards_the_process(self):
        process = CancelFirst.build()
        process.steps[-1].kwargs = {"unpicklable": (_ for _ in ())}

        self.assertRaises(TypeError, process.enqueue, RqBackend(self.queue))

        self.assert_nothing_waits()
        # only the start job remains for a while, since jobs which follow it could be
        # enqueued later
        (key,) = self.connection.keys("rq:job*")
        self.assertTrue(0 < self.connection.ttl(key) <= DISCARDED_JOB_TTL)
        self.assertEqual([], self.queue.canceled_job_registry.get_job_ids())
        start = Job.fetch(
            key.decode().removeprefix("rq:job:"), connection=self.connection
        )
        self.assertEqual(JobStatus.CANCELED, start.get_status())
        self.assertEqual([], start.dependent_ids)

    def test_json_serializer(self):
        self.queue = RqQueue(
            self.queue.name, connection=self.connection, serializer=JSONSerializer
        )
        CancelOuter.build().enqueue(RqBackend(self.queue))
        rq.SimpleWorker(
            [self.queue],
            connection=self.connection,
            queue_class=RqQueue,
            serializer=JSONSerializer,
        ).work(burst=True)

        self.assertEqual("CancelOuter.on_cancelled", Recorded.events[-1])
        self.assertEqual(3, len(Recorded.events))

    def test_uses_overrides_of_a_custom_backend(self):
        CancelFirst.build().enqueue(CustomBackend(self.queue))
        self.work()

        self.assertEqual(["cancel_job", "CancelFirst.on_cancelled"], Recorded.events)


class WithOptions(Recorded):
    def define_process(self, builder: Builder):
        builder.task(self.step)
        builder.task(self.decorated)
        builder.task(self.decorated, timeout="2m", retries=0)

    @task(timeout=30, retries=2, retry_interval=[1, 5])
    def decorated(self, **_):
        self.record("decorated")


class Flaky(Recorded):
    def define_process(self, builder: Builder):
        builder.task(self.flaky, retries=2)
        builder.task(self.step)

    def flaky(self, **_):
        self.record("flaky")
        if self.events.count("Flaky.flaky") < 3:
            raise RuntimeError()

    def on_failed(self, identifier: str, step: str, e: Exception):
        self.record("on_failed")


class TaskOptionsTestCase(unittest.TestCase):
    def setUp(self):
        self.connection = fakeredis.FakeStrictRedis()
        self.queue = RqQueue("test", connection=self.connection, default_timeout=99)
        Recorded.events.clear()

    def enqueue(self, definition, **kwargs):
        """Return the options of each job, in the order they run."""
        job = definition.build().enqueue(RqBackend(self.queue, **kwargs))
        jobs = [job]
        while job.dependency_ids:
            job = job.fetch_dependencies()[0]
            jobs.insert(0, job)
        return [(job.timeout, job.retries_left, job.retry_intervals) for job in jobs]

    def test_options_of_tasks(self):
        unspecified = (99, None, None)
        self.assertEqual(
            [
                unspecified,
                unspecified,
                (30, 2, [1, 5]),
                (120, None, None),
                unspecified,
            ],
            self.enqueue(WithOptions),
        )

    def test_defaults_of_backend_only_apply_to_tasks(self):
        self.assertEqual(
            [
                (99, None, None),
                (-1, 4, [10]),
                (30, 2, [1, 5]),
                (120, None, None),
                (99, None, None),
            ],
            self.enqueue(WithOptions, timeout=-1, retries=4, retry_interval=10),
        )

    def test_retries_until_the_task_succeeds(self):
        self.enqueue(Flaky)
        rq.SimpleWorker(
            [self.queue], connection=self.connection, queue_class=RqQueue
        ).work(burst=True)

        self.assertEqual(
            [
                "Flaky.flaky",
                "Flaky.on_failed",
                "Flaky.flaky",
                "Flaky.on_failed",
                "Flaky.flaky",
                "Flaky.step",
                "Flaky.on_completed",
            ],
            Recorded.events,
        )

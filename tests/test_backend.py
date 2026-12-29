import unittest
from unittest import mock

from tasktronaut.errors import NonRetryableProcessError
from .mocks import MockBackend, MockBasicDefinition, MockDefinition, MockJob


class BackendTestCase(unittest.TestCase):
    def setUp(self):
        self.backend = MockBackend()
        self.identifier = "foo"
        self.module_name = MockDefinition.__module__
        self.definition_class = MockDefinition.__qualname__

    @mock.patch.object(MockDefinition, "on_started")
    def test_perform_start(self, mock_on_started):
        self.backend.perform_start(
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
        )
        self.assertTrue(mock_on_started.called)

    @mock.patch.object(MockDefinition, "on_completed")
    def test_perform_join(self, mock_on_completed):
        self.backend.perform_join(
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
        )
        self.assertFalse(mock_on_completed.called)

    def test_enqueue_perform_join_falls_back_to_complete(self):
        kwargs = {
            "identifier": self.identifier,
            "module_name": self.module_name,
            "definition_class": self.definition_class,
            "depends_on": [MockJob()],
        }
        with mock.patch.object(
            self.backend, "enqueue_perform_complete"
        ) as mock_complete:
            result = self.backend.enqueue_perform_join(**kwargs)

        mock_complete.assert_called_once_with(**kwargs)
        self.assertIs(mock_complete.return_value, result)

    @mock.patch.object(MockDefinition, "around_task")
    def test_perform_task_around_task(self, mock_around_task):
        self.backend.perform_task(
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_success.__name__,
            description="foo",
            kwargs={},
        )
        self.assertTrue(mock_around_task.called)

    @mock.patch.object(MockDefinition, "mock_hook")
    def test_perform_task_with_no_args(self, mock_hook):
        self.backend.perform_task(
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_with_no_args.__name__,
            description="foo",
            kwargs={},
        )
        self.assertTrue(mock_hook.called)

    @mock.patch.object(MockDefinition, "mock_hook")
    def test_perform_task_with_args(self, mock_hook):
        self.backend.perform_task(
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_with_args.__name__,
            description="foo",
            kwargs={},
        )
        self.assertTrue(mock_hook.called)

    @mock.patch.object(MockDefinition, "mock_hook")
    def test_perform_task_with_context(self, mock_hook):
        self.backend.perform_task(
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_with_context.__name__,
            description="foo",
            kwargs={},
        )
        context = mock_hook.call_args.kwargs["context"]
        self.assertEqual(self.identifier, context.identifier)
        self.assertEqual(MockDefinition.task_with_context.__name__, context.step)
        self.assertEqual("foo", context.description)

    def perform_failing_task(self, parents=()):
        self.assertRaises(
            NotImplementedError,
            self.backend.perform_task,
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_fail.__name__,
            description="foo",
            kwargs={},
            parents=parents,
        )

    @mock.patch.object(MockBasicDefinition, "on_failed")
    @mock.patch.object(MockDefinition, "on_failed")
    def test_perform_task_on_failed_of_parents(self, mock_on_failed, mock_parent):
        # errors of the hooks neither replace the task's, nor stop the others
        mock_on_failed.side_effect = RuntimeError("hook")
        mock_parent.side_effect = RuntimeError("parent hook")
        parent = (MockBasicDefinition.__module__, MockBasicDefinition.__qualname__)

        self.perform_failing_task(parents=[parent, parent])

        self.assertEqual(1, mock_on_failed.call_count)
        self.assertEqual(2, mock_parent.call_count)
        identifier, step, error = mock_parent.call_args.args
        self.assertEqual(self.identifier, identifier)
        self.assertEqual("task_fail", step)
        self.assertIsInstance(error, NotImplementedError)

    @mock.patch.object(MockDefinition, "on_failed")
    def test_perform_task_on_failed(self, mock_on_failed):
        self.assertRaises(
            NotImplementedError,
            self.backend.perform_task,
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_fail.__name__,
            description="foo",
            kwargs={},
        )
        self.assertTrue(mock_on_failed.called)

    @mock.patch.object(MockDefinition, "on_failed")
    def test_perform_task_on_failed_no_retry(self, mock_on_failed):
        self.assertRaises(
            NonRetryableProcessError,
            self.backend.perform_task,
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_fail_no_retry.__name__,
            description="foo",
            kwargs={},
        )
        self.assertTrue(mock_on_failed.called)

    @mock.patch.object(MockDefinition, "on_cancelled")
    @mock.patch.object(MockJob, "cancel")
    @mock.patch.object(MockJob, "delete_dependents")
    def test_perform_task_on_cancelled(
        self,
        mock_job_delete_dependents,
        mock_job_cancel,
        mock_on_cancelled,
    ):
        self.backend.perform_task(
            job=MockJob(),
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
            function_name=MockDefinition.task_cancel.__name__,
            description="foo",
            kwargs={},
        )
        self.assertTrue(mock_job_delete_dependents.called)
        self.assertTrue(mock_job_cancel.called)
        self.assertTrue(mock_on_cancelled.called)

    @mock.patch.object(MockDefinition, "on_completed")
    def test_perform_complete(self, mock_on_completed):
        self.backend.perform_complete(
            identifier=self.identifier,
            module_name=self.module_name,
            definition_class=self.definition_class,
        )
        self.assertTrue(mock_on_completed.called)

import unittest

from tasktronaut.types import TaskOptions


class TaskOptionsTestCase(unittest.TestCase):
    def test_merge(self):
        defaults = TaskOptions(timeout=1, retries=2, retry_interval=3)

        self.assertEqual(defaults, TaskOptions().merge(defaults))
        self.assertEqual(defaults, defaults.merge(None))
        self.assertEqual(
            TaskOptions(timeout=1, retries=0, retry_interval=0),
            TaskOptions(retries=0, retry_interval=0).merge(defaults),
        )

    def test_invalid(self):
        for kwargs in (
            {"timeout": 0},
            {"retries": -1},
            {"retry_interval": -1},
            {"retry_interval": [1, -1]},
            {"retry_interval": []},
        ):
            with self.subTest(**kwargs):
                self.assertRaises(ValueError, TaskOptions, **kwargs)

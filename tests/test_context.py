import unittest

from tasktronaut.context import Context


class ContextTestCase(unittest.TestCase):
    def test(self):
        result = Context()
        self.assertIsNotNone(result)
        self.assertIsNone(result.identifier)

    def test_attributes(self):
        result = Context(identifier="foo", step="bar", description="baz")
        self.assertEqual("foo", result.identifier)
        self.assertEqual("bar", result.step)
        self.assertEqual("baz", result.description)

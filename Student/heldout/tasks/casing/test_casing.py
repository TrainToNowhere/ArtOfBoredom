import unittest
from casing import camel_to_snake, snake_to_camel


class TestCasing(unittest.TestCase):
    def test_camel_to_snake(self):
        self.assertEqual(camel_to_snake("parseHttpResponse"), "parse_http_response")
        self.assertEqual(camel_to_snake("parseHTTPResponse"), "parse_http_response")
        self.assertEqual(camel_to_snake("userId2"), "user_id2")
        self.assertEqual(camel_to_snake("simple"), "simple")

    def test_snake_to_camel(self):
        self.assertEqual(snake_to_camel("parse_http_response"), "parseHttpResponse")
        self.assertEqual(snake_to_camel("_private_name"), "_privateName")
        self.assertEqual(snake_to_camel("x"), "x")

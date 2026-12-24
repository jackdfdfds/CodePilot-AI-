import unittest

from range_parser import parse_ranges


class TestRangeParser(unittest.TestCase):
    def test_single_numbers(self):
        self.assertEqual(parse_ranges("2, 5, 9"), [2, 5, 9])

    def test_inclusive_range(self):
        self.assertEqual(parse_ranges("1-3, 5"), [1, 2, 3, 5])

    def test_single_element_range(self):
        self.assertEqual(parse_ranges("4-4"), [4])

    def test_invalid_reverse_range(self):
        with self.assertRaises(ValueError):
            parse_ranges("5-2")


if __name__ == "__main__":
    unittest.main()

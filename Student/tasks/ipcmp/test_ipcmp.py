import unittest
from ipcmp import cmp_ips


class TestCmpIps(unittest.TestCase):
    def test_numeric(self):
        self.assertEqual(cmp_ips("1.2.9", "1.2.10"), -1)
        self.assertEqual(cmp_ips("192.168.1.1", "192.168.1.1"), 0)
        self.assertEqual(cmp_ips("10.0.0.2", "10.0.0.1"), 1)

    def test_missing_octets_as_zero(self):
        self.assertEqual(cmp_ips("1.2", "1.2.0"), 0)
        self.assertEqual(cmp_ips("1.2.3", "1.2"), 1)


if __name__ == "__main__":
    unittest.main()

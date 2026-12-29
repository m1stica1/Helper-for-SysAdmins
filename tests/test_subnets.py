"""Regression tests for the standalone address calculator."""
import ipaddress
import unittest
from unittest.mock import patch

from subnet import tool_subnet


class SubnetTests(unittest.TestCase):
    def test_normalizes_host_bits_whitespace_and_non_octet_mask(self):
        subnet = tool_subnet("  192.168.10.8/22  ")
        self.assertEqual(subnet["ipVersion"], 4)
        self.assertEqual(subnet["cidr"], "192.168.8.0/22")
        self.assertEqual(subnet["network"], "192.168.8.0")
        self.assertEqual(subnet["lastAddress"], "192.168.11.255")
        self.assertEqual(subnet["broadcast"], "192.168.11.255")
        self.assertEqual(subnet["netmask"], "255.255.252.0")
        self.assertEqual(subnet["wildcard"], "0.0.3.255")
        self.assertEqual(subnet["prefixLength"], 22)
        self.assertEqual(subnet["totalAddresses"], 1024)
        self.assertEqual(subnet["usableHosts"], 1022)
        self.assertEqual(subnet["firstHost"], "192.168.8.1")
        self.assertEqual(subnet["lastHost"], "192.168.11.254")
        self.assertTrue(subnet["isPrivate"])

    def test_full_ipv4_space_does_not_enumerate_hosts(self):
        with patch.object(ipaddress.IPv4Network, "hosts", side_effect=AssertionError):
            subnet = tool_subnet("0.0.0.0/0")
        self.assertEqual(subnet["totalAddresses"], 2**32)
        self.assertEqual(subnet["usableHosts"], 2**32 - 2)
        self.assertEqual(subnet["firstHost"], "0.0.0.1")
        self.assertEqual(subnet["lastHost"], "255.255.255.254")
        self.assertEqual(subnet["broadcast"], "255.255.255.255")

    def test_point_to_point_and_single_address_prefixes(self):
        cases = [
            ("10.0.0.7/31", 2, "10.0.0.6", "10.0.0.7"),
            ("10.0.0.7/32", 1, "10.0.0.7", "10.0.0.7"),
            ("2001:db8::7/127", 2, "2001:db8::6", "2001:db8::7"),
            ("2001:db8::7/128", 1, "2001:db8::7", "2001:db8::7"),
        ]
        for cidr, count, first, last in cases:
            with self.subTest(cidr=cidr):
                subnet = tool_subnet(cidr)
                self.assertEqual(subnet["totalAddresses"], count)
                self.assertEqual(subnet["usableHosts"], count)
                self.assertEqual(subnet["firstHost"], first)
                self.assertEqual(subnet["lastHost"], last)
                self.assertEqual(subnet["lastAddress"], last)
                self.assertIsNone(subnet["broadcast"])

    def test_ipv6_has_no_broadcast_and_includes_last_address(self):
        with patch.object(ipaddress.IPv6Network, "hosts", side_effect=AssertionError):
            subnet = tool_subnet("2001:db8:1::42/64")
        self.assertEqual(subnet["ipVersion"], 6)
        self.assertEqual(subnet["cidr"], "2001:db8:1::/64")
        self.assertEqual(subnet["firstHost"], "2001:db8:1::1")
        self.assertEqual(subnet["lastHost"], "2001:db8:1:0:ffff:ffff:ffff:ffff")
        self.assertEqual(subnet["lastAddress"], subnet["lastHost"])
        self.assertEqual(subnet["netmask"], "ffff:ffff:ffff:ffff::")
        self.assertEqual(subnet["wildcard"], "::ffff:ffff:ffff:ffff")
        self.assertIsNone(subnet["broadcast"])
        self.assertEqual(subnet["totalAddresses"], "18446744073709551616")
        self.assertEqual(subnet["usableHosts"], "18446744073709551615")

    def test_browser_integer_precision_boundary(self):
        with patch.object(ipaddress.IPv6Network, "hosts", side_effect=AssertionError):
            subnet = tool_subnet("2001:db8::/75")
        self.assertEqual(subnet["totalAddresses"], "9007199254740992")
        self.assertEqual(subnet["usableHosts"], 9007199254740991)

    def test_ipv6_zero_prefix_retains_address_family(self):
        with patch.object(ipaddress.IPv6Network, "hosts", side_effect=AssertionError):
            subnet = tool_subnet("::/0")
        self.assertEqual(subnet["firstHost"], "::1")
        self.assertEqual(subnet["lastHost"], "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff")
        self.assertEqual(subnet["totalAddresses"], str(2**128))
        self.assertEqual(subnet["usableHosts"], str(2**128 - 1))

    def test_invalid_input(self):
        for value in ("", "  ", "bad", "10.0.0.256/24", "10.0.0.1/33", "2001:db8::/129"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tool_subnet(value)


if __name__ == "__main__":
    unittest.main()

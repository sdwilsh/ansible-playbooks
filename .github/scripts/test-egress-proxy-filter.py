#!/usr/bin/env python3
"""Test the `egress_proxy_deny_cidrs` filter of the egress-proxy codegen."""

import importlib.machinery
import importlib.util
import ipaddress
import pathlib
import unittest

import yaml

from ansible.errors import AnsibleFilterError

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOADER = importlib.machinery.SourceFileLoader(
    "egress_proxy", str(ROOT / "plays/codegen/filter_plugins/egress_proxy.py")
)
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
assert SPEC is not None
egress_proxy = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(egress_proxy)
deny_cidrs = egress_proxy.egress_proxy_deny_cidrs

PLAY = yaml.safe_load((ROOT / "plays/codegen/egress-proxy.yml").read_text())
DEFAULTS = PLAY[0]["vars"]["default_deny_cidrs"]


class DenyCidrs(unittest.TestCase):
    def test_no_allow_keeps_the_defaults_in_order(self):
        self.assertEqual(deny_cidrs(DEFAULTS), DEFAULTS)
        self.assertEqual(deny_cidrs(DEFAULTS, []), DEFAULTS)

    def test_one_address_leaves_a_hole_and_nothing_else_changes(self):
        got = deny_cidrs(DEFAULTS, ["10.11.1.64/32"])
        self.assertEqual(len(got), len(DEFAULTS) - 1 + 24)
        self.assertEqual([c for c in got if not c.startswith("10.")], [c for c in DEFAULTS if c != "10.0.0.0/8"])
        self.assertEqual(got[0], "0.0.0.0/8")
        self.assertEqual(got[-2:], ["::/128", "::1/128"])
        self.assertEqual(got[1], "10.0.0.0/13")

    def test_two_addresses_are_both_removed(self):
        got = deny_cidrs(DEFAULTS, ["10.11.1.64/32", "192.168.1.1/32"])
        self.assertNotIn("10.0.0.0/8", got)
        self.assertNotIn("192.168.0.0/16", got)
        self.assertIn("192.168.0.0/24", got)

    def test_neighbours_of_the_hole_stay_denied(self):
        got = [ipaddress.ip_network(c) for c in deny_cidrs(DEFAULTS, ["10.11.1.64/32"])]

        def denied(address):
            return any(ipaddress.ip_address(address) in net for net in got)

        self.assertFalse(denied("10.11.1.64"))
        for neighbour in ("10.11.1.63", "10.11.1.65", "10.11.1.0", "10.0.0.0", "10.255.255.255"):
            self.assertTrue(denied(neighbour), neighbour)

    def test_range_edges_are_holes(self):
        got = deny_cidrs(DEFAULTS, ["10.0.0.0/32", "10.255.255.255/32"])
        self.assertNotIn("10.0.0.0/8", got)
        got = [ipaddress.ip_network(c) for c in got]
        self.assertEqual(sum(n.num_addresses for n in got if n.network_address in ipaddress.ip_network("10.0.0.0/8")), 2**24 - 2)
        self.assertFalse(any(ipaddress.ip_address("10.0.0.0") in n or ipaddress.ip_address("10.255.255.255") in n for n in got))
        self.assertTrue(any(ipaddress.ip_address("10.0.0.1") in n for n in got))

    def test_the_same_address_twice_is_one_hole(self):
        self.assertEqual(deny_cidrs(DEFAULTS, ["10.11.1.64/32", "10.11.1.64/32"]), deny_cidrs(DEFAULTS, ["10.11.1.64/32"]))

    def test_rejections(self):
        for entry, why in (
            ("nonsense", "no prefix"),
            ("nonsense/32", "not an address"),
            ("10.11.1.0/24", "not one address"),
            ("10.0.0.0/8", "not one address"),
            ("8.8.8.8/32", "no deny range"),
            ("2001:db8::1/128", "no deny range"),
            ("::ffff:10.11.1.64/128", "no deny range"),
            ("10.11.1.64", "no prefix"),
            ("10.11.1.65/24", "not an address"),
            ("127.0.0.1/32", "loopback"),
            ("169.254.169.254/32", "loopback, link-local"),
            ("0.0.0.0/32", "unspecified"),
            ("::1/128", "loopback"),
        ):
            with self.subTest(entry=entry):
                with self.assertRaisesRegex(AnsibleFilterError, why):
                    deny_cidrs(DEFAULTS, [entry])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Test the filters of the egress-proxy codegen."""

import copy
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
instance = egress_proxy.egress_proxy_instance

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


def document(**spec):
    base = {
        "apiVersion": "egress-proxy.hogs.tswn.us/v1alpha1",
        "kind": "EgressProxy",
        "metadata": {"name": "example"},
        "spec": {"client": {"namespace": "example"}, "rules": [{"host": "example.com"}]},
    }
    base["spec"].update(spec)
    return base


class Instance(unittest.TestCase):
    def test_a_valid_spec_gets_its_directory(self):
        spec = {"service": {"clusterIP": "172.17.0.21"}, "upstream": {"allow": ["10.11.1.64/32"], "traefik": True}, "warn": True}
        got = instance(document(**spec), "example")
        self.assertEqual(got, {**document(**spec), "directory": "example"})

    def test_rejections(self):
        for changes, why in (
            ({"rules": [{"methods": ["GET"]}]}, "spec.rules\\[0\\].host None must be a name"),
            ({"rules": [{"host": 5}]}, "spec.rules\\[0\\].host 5 must be a name"),
            ({"upstream": {"allow": [1]}}, "list of addresses"),
            ({"rules": [{"host": "example.com", "port": 443}]}, "A rule can have only"),
            ({"rules": [{"host": "example.com", "methods": ["CONNECT"]}]}, "CONNECT method"),
            ({"rules": []}, "Add at least one rule"),
            ({"upstream": {"allow": "10.11.1.64/32"}}, "list of addresses"),
            ({"upstream": {"deny": []}}, "allow and traefik only"),
            ({"upstream": {"traefik": "true"}}, "spec.upstream.traefik to true or false"),
            ({"service": {"type": "ClusterIP"}}, "clusterIP only"),
            ({"service": {"clusterIP": 1}}, "clusterIP 1 must be one IPv4 address"),
            ({"service": {"clusterIP": "172.17.0.0/24"}}, "must be one IPv4 address"),
            ({"service": {"clusterIP": "fd00::1"}}, "must be one IPv4 address"),
            ({"service": {"clusterIP": "None"}}, "must be one IPv4 address"),
            ({"warn": "yes"}, "true or false"),
            ({"client": {}}, "spec.client.namespace"),
            ({"proxy": {}}, "spec has proxy"),
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(AnsibleFilterError, f"example/egressproxy.yml is not valid.*{why}"):
                    instance(document(**changes), "example")

    def test_hosts(self):
        for host in ("example.com", "localhost", "a-b.example.com", "*.example.com", "*.a.example.com", "xn--bcher-kva.example"):
            with self.subTest(host=host):
                instance(document(rules=[{"host": host}]), "example")
        for host in (
            "",
            "*",
            "*example.com",
            "*.com",
            "**.example.com",
            "a.*.example.com",
            "https://example.com",
            "example.com:443",
            "example.com/path",
            "example.com ",
            " example.com",
            "exa mple.com",
            "example.com.",
            ".example.com",
            "-a.example.com",
            "a-.example.com",
            "Example.com",
            "a" * 64 + ".com",
        ):
            with self.subTest(host=host):
                with self.assertRaisesRegex(AnsibleFilterError, "must be a name in lower case"):
                    instance(document(rules=[{"host": host}]), "example")

    def test_methods_and_paths(self):
        instance(document(rules=[{"host": "example.com", "methods": ["GET", "POST"], "paths": ["/a", "/v1/*"]}]), "example")
        for rule, why in (
            ({"methods": "GET"}, "methods must be a list of methods"),
            ({"methods": None}, "methods must be a list of methods"),
            ({"methods": []}, "methods must be a list of methods"),
            ({"methods": [1]}, "methods must be a list of methods"),
            ({"methods": ["get"]}, "Write each method in upper case"),
            ({"methods": ["GET", "post"]}, "Write each method in upper case"),
            ({"methods": ["GET POST"]}, "Write each method in upper case"),
            ({"methods": ["connect"]}, "CONNECT method"),
            ({"methods": ["Connect"]}, "CONNECT method"),
            ({"methods": ["GET", "CONNECT"]}, "CONNECT method"),
            ({"paths": "/a"}, "paths must be a list of paths"),
            ({"paths": None}, "paths must be a list of paths"),
            ({"paths": []}, "paths must be a list of paths"),
            ({"paths": [1]}, "paths must be a list of paths"),
            ({"paths": ["a"]}, "Start each path with /"),
        ):
            with self.subTest(rule=rule):
                with self.assertRaisesRegex(AnsibleFilterError, why):
                    instance(document(rules=[{"host": "example.com", **rule}]), "example")

    def test_a_wrong_type_is_an_error_message_and_not_a_traceback(self):
        wrong = (None, 0, 1, True, "text", [], ["x"], {}, {"x": 1})
        valid = document(service={"clusterIP": "172.17.0.21"}, upstream={"traefik": True})
        paths = (
            ("metadata",),
            ("spec",),
            ("spec", "client"),
            ("spec", "client", "namespace"),
            ("spec", "rules"),
            ("spec", "rules", 0),
            ("spec", "rules", 0, "host"),
            ("spec", "service"),
            ("spec", "service", "clusterIP"),
            ("spec", "upstream"),
            ("spec", "upstream", "traefik"),
            ("spec", "warn"),
        )
        for path in paths:
            for value in wrong:
                bad = copy.deepcopy(valid)
                parent = bad
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = value
                with self.subTest(path=path, value=value):
                    try:
                        instance(bad, "example")
                    except AnsibleFilterError:
                        pass

    def test_the_deployment_name_stays_in_the_pod_name(self):
        # The longest allowed instance name makes a 58 character Deployment name.
        longest = "a" * (58 - len("-iron-proxy-deployment"))
        instance({**document(), "metadata": {"name": longest}}, longest)
        with self.assertRaisesRegex(AnsibleFilterError, "longer than 58 characters"):
            instance({**document(), "metadata": {"name": longest + "a"}}, longest + "a")

    def test_the_committed_instances_are_valid(self):
        specs = sorted((ROOT / "kustomization/overlays/prod/egress-proxy").glob("*/egressproxy.yml"))
        self.assertTrue(specs)
        for path in specs:
            with self.subTest(instance=path.parent.name):
                instance(yaml.safe_load(path.read_text()), path.parent.name)

    def test_envelope_rejections(self):
        for key, value, why in (
            ("apiVersion", "v1", "Set apiVersion"),
            ("kind", "Proxy", "Set kind"),
            ("metadata", {"name": "other"}, "Set metadata.name to example"),
        ):
            with self.subTest(key=key):
                bad = {**document(), key: value}
                with self.assertRaisesRegex(AnsibleFilterError, why):
                    instance(bad, "example")


if __name__ == "__main__":
    unittest.main()

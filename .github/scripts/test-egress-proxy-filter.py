#!/usr/bin/env python3
"""Test the filters of the egress-proxy codegen, and the instances it writes from the fixtures."""

import copy
import importlib.machinery
import importlib.util
import ipaddress
import pathlib
import shutil
import subprocess
import tempfile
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
FIXTURES = ROOT / ".github/scripts/fixtures/egress-proxy"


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


SNI_ONLY = {"mode": "sni-only"}
UDP = {"ports": ["50000-65535"], "relayPorts": "40000-40999"}
SECRET = {
    "header": "Authorization",
    "host": "example.com",
    "placeholder": "proxy-example-a",
    "secret": {"key": "api-key", "name": "example-a-secret"},
}


class Instance(unittest.TestCase):
    def test_defaults_are_mitm_and_no_udp(self):
        got = instance(document(), "example")
        self.assertEqual(got["directory"], "example")
        self.assertEqual(got["spec"]["tls"], {"mode": "mitm"})
        self.assertIsNone(got["spec"]["udp"])
        self.assertEqual(got["spec"]["rules"], [{"host": "example.com"}])
        self.assertEqual(got["spec"]["secrets"], [])

    def test_service_and_upstream_pass_through(self):
        service = {"clusterIP": "172.17.0.21"}
        upstream = {"allow": ["10.11.1.64/32"], "traefik": True}
        got = instance(document(service=service, upstream=upstream), "example")
        self.assertEqual((got["spec"]["service"], got["spec"]["upstream"]), (service, upstream))

    def test_udp_ports_become_ranges(self):
        got = instance(document(udp={"ports": [3478, "50000-65535"], "relayPorts": "40000-40999"}), "example")
        self.assertEqual(
            got["spec"]["udp"],
            {
                "ports": [{"first": 3478, "last": 3478}, {"first": 50000, "last": 65535}],
                "relayPorts": {"first": 40000, "last": 40999},
            },
        )

    def test_accepted_edges(self):
        for changes in (
            {"rules": [{"host": "*.example.com"}, {"cidr": "192.0.2.0/24"}], "tls": SNI_ONLY, "udp": UDP},
            {"rules": [{"host": "example.com", "methods": ["GET"]}, {"cidr": "192.0.2.0/24"}], "udp": UDP},
            {"rules": [{"cidr": "192.0.2.1/32"}, {"cidr": "10.0.0.0/8"}], "tls": SNI_ONLY, "udp": UDP},
            {"udp": {"ports": [1], "relayPorts": "1024-1087"}},
            {"udp": {"ports": ["65535"], "relayPorts": "65472-65535"}},
            {"udp": {"ports": ["1-65535"], "relayPorts": "8000-8100"}},
            {"udp": {"ports": ["1-65535"], "relayPorts": "9091-65535"}},
            {"upstream": {"allow": ["10.11.1.64/32"]}},
            {"service": {"clusterIP": "172.17.0.21"}, "tls": SNI_ONLY, "upstream": {"traefik": True}},
            {"secrets": [SECRET, {**SECRET, "placeholder": "proxy-example-b"}]},
            {"rules": [{"host": "*.example.com"}], "secrets": [{**SECRET, "host": "*.example.com"}]},
            {"secrets": [{**SECRET, "header": "X-Api-Key", "placeholder": "a.B_c-12"}]},
            {"secrets": []},
        ):
            with self.subTest(changes=changes):
                instance(document(**changes), "example")

    def test_secret_rejections(self):
        for secrets, why in (
            ({}, "Set spec.secrets to a list"),
            ([{**SECRET, "require": True}], "must hold exactly header, host, placeholder, secret"),
            ([{key: value for key, value in SECRET.items() if key != "header"}], "must hold exactly"),
            (["proxy-example-a"], "must hold exactly"),
            ([{**SECRET, "host": "example.org"}], "is the host of no rule"),
            ([{**SECRET, "host": ["example.com"]}], "is the host of no rule"),
            ([{**SECRET, "header": "Authorization: Bearer"}], "must be a header name"),
            ([{**SECRET, "header": ""}], "must be a header name"),
            ([{**SECRET, "placeholder": "short"}], "placeholder must be 8 or more"),
            ([{**SECRET, "placeholder": "proxy example"}], "placeholder must be 8 or more"),
            ([{**SECRET, "placeholder": 123456789}], "placeholder must be 8 or more"),
            ([SECRET, SECRET], "is inside 'proxy-example-a'"),
            ([SECRET, {**SECRET, "placeholder": "proxy-example-ab"}], "'proxy-example-a' is inside 'proxy-example-ab'"),
            ([{**SECRET, "secret": {"name": "example-a-secret"}}], "must hold exactly key and name"),
            ([{**SECRET, "secret": "example-a-secret"}], "must hold exactly key and name"),
            ([{**SECRET, "secret": {"key": "api-key", "name": "Example"}}], "must be the name of a Secret"),
            ([{**SECRET, "secret": {"key": "api/key", "name": "example-a-secret"}}], "must be a key of a Secret"),
            ([{**SECRET, "secret": {"key": "..", "name": "example-a-secret"}}], "must be a key of a Secret"),
        ):
            with self.subTest(secrets=secrets):
                with self.assertRaisesRegex(AnsibleFilterError, f"example/egressproxy.yml is not valid.*{why}"):
                    instance(document(secrets=secrets), "example")
        with self.assertRaisesRegex(AnsibleFilterError, "spec.secrets needs mitm mode"):
            instance(document(secrets=[SECRET], tls=SNI_ONLY), "example")

    def test_the_private_spoke_needs_the_whole_ipv4_range(self):
        # 0.0.0.0/0 is not a plain edge.  Discord names each voice server by an
        # IP address, so the private spoke needs a cidr rule that covers them.
        # The rule also lets plain HTTP and TLS with an IP-literal SNI reach
        # any address, so nothing else may use it without that reason.
        spoke = yaml.safe_load(
            (ROOT / "kustomization/overlays/prod/egress-proxy/hive-spoke-marinatedconcrete-private/egressproxy.yml").read_text()
        )
        self.assertIn({"cidr": "0.0.0.0/0"}, spoke["spec"]["rules"])
        instance(document(rules=[{"host": "example.com"}, {"cidr": "0.0.0.0/0"}], tls=SNI_ONLY, udp=UDP), "example")

    def test_a_cidr_is_normalized(self):
        got = instance(document(rules=[{"host": "example.com"}, {"cidr": "192.0.2.0/024"}], udp=UDP), "example")
        self.assertEqual(got["spec"]["rules"][1], {"cidr": "192.0.2.0/24"})

    def test_the_order_of_rules_does_not_matter(self):
        rules = [{"host": "example.com"}, {"cidr": "192.0.2.0/24"}, {"host": "example.org"}]
        for order in ((0, 1, 2), (1, 0, 2), (2, 1, 0)):
            with self.subTest(order=order):
                got = instance(document(rules=[rules[i] for i in order], udp=UDP), "example")
                self.assertEqual(got["spec"]["rules"], [rules[i] for i in order])

    def test_rejections(self):
        for changes, why in (
            ({"tls": {"mode": "passthrough"}}, "Set it to mitm or sni-only"),
            ({"tls": {"mode": "sni-only", "ca": "x"}}, "spec.tls can hold mode only"),
            ({"tls": SNI_ONLY, "rules": [{"host": "example.com", "methods": ["GET"]}]}, "sets methods, but in sni-only mode"),
            ({"tls": SNI_ONLY, "rules": [{"host": "example.com", "paths": ["/a"]}]}, "sets paths, but in sni-only mode"),
            ({"rules": [{"methods": ["GET"]}]}, "not both and not neither"),
            ({"rules": [{"host": "example.com", "cidr": "192.0.2.0/24"}], "udp": UDP}, "not both and not neither"),
            ({"rules": [{"host": 5}]}, "spec.rules\\[0\\].host 5 must be a name"),
            ({"upstream": {"allow": [1]}}, "list of addresses"),
            ({"rules": [{"host": "example.com", "port": 443}]}, "A rule can have only"),
            ({"rules": [{"host": "example.com", "methods": ["CONNECT"]}]}, "CONNECT method"),
            ({"rules": [{"cidr": "192.0.2.0/24"}], "udp": UDP}, "no host rule"),
            ({"rules": [{"cidr": "192.0.2.0/24"}, {"host": "a.example"}]}, "spec has no udp"),
            ({"rules": [{"cidr": "192.0.2.0/24", "methods": ["GET"]}, {"host": "a.example"}], "udp": UDP}, "A cidr rule matches an address only"),
            ({"rules": [{"cidr": "192.0.2.0/24", "paths": ["/a"]}, {"host": "a.example"}], "udp": UDP}, "sets paths beside cidr"),
            ({"upstream": {"allow": ["10.11.1.64/32"]}, "udp": UDP}, "cannot be used together"),
            ({"rules": []}, "Add at least one rule"),
            ({"udp": {"relayPorts": "40000-40999"}}, "spec.udp has no ports"),
            ({"udp": {"ports": [], "relayPorts": "40000-40999"}}, "spec.udp has no ports"),
            ({"udp": {"ports": ["50000-65535"]}}, "spec.udp has no relayPorts"),
            ({"udp": {**UDP, "relay": "40000-40999"}}, "ports and relayPorts only"),
            ({"udp": {"ports": ["abc"], "relayPorts": "40000-40999"}}, "is not a port"),
            ({"udp": {"ports": [True], "relayPorts": "40000-40999"}}, "is not a port"),
            ({"udp": {"ports": ["0"], "relayPorts": "40000-40999"}}, "must be in 1 to 65535"),
            ({"udp": {**UDP, "relayPorts": "1023-2000"}}, "starts below 1024"),
            ({"udp": {**UDP, "relayPorts": "40000-65536"}}, "must be in 1 to 65535"),
            ({"udp": {**UDP, "relayPorts": "40999-40000"}}, "lower port first"),
            ({"udp": {**UDP, "relayPorts": "40000-40062"}}, "fewer than 64 ports"),
            ({"udp": {**UDP, "relayPorts": 40000}}, "fewer than 64 ports"),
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

    def test_cidr_values(self):
        for cidr, why in (
            ("192.0.2.1", "must be a network with a prefix length"),
            ("192.0.2.0/255.255.255.0", "must be a network with a prefix length"),
            ("192.0.2.0/0.0.0.255", "must be a network with a prefix length"),
            ("192.0.2.0/", "must be a network with a prefix length"),
            ("192.0.2.0/\u00b2", "must be a network with a prefix length"),
            ("/24", "is not a network"),
            ("192.0.2.0/-1", "must be a network with a prefix length"),
            ("192.0.2.0/33", "is not a network"),
            ("192.0.2.1/24", "is not a network"),
            (" 192.0.2.0/24", "is not a network"),
            ("192.0.2.0/24 ", "must be a network with a prefix length"),
            ("nonsense/24", "is not a network"),
            ("2001:db8::/32", "is not IPv4"),
            ("::/0", "is not IPv4"),
            ("::ffff:192.0.2.0/120", "is not IPv4"),
            (5, "must be a network with a prefix length"),
            (True, "must be a network with a prefix length"),
            (None, "must be a network with a prefix length"),
            (["192.0.2.0/24"], "must be a network with a prefix length"),
        ):
            with self.subTest(cidr=cidr):
                with self.assertRaisesRegex(AnsibleFilterError, why):
                    instance(document(rules=[{"host": "example.com"}, {"cidr": cidr}], udp=UDP), "example")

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
        valid = document(secrets=[SECRET], service={"clusterIP": "172.17.0.21"}, upstream={"traefik": True})
        paths = (
            ("metadata",),
            ("spec",),
            ("spec", "client"),
            ("spec", "client", "namespace"),
            ("spec", "rules"),
            ("spec", "rules", 0),
            ("spec", "rules", 0, "host"),
            ("spec", "secrets"),
            ("spec", "secrets", 0),
            ("spec", "secrets", 0, "header"),
            ("spec", "secrets", 0, "host"),
            ("spec", "secrets", 0, "placeholder"),
            ("spec", "secrets", 0, "secret"),
            ("spec", "secrets", 0, "secret", "key"),
            ("spec", "secrets", 0, "secret", "name"),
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

    def test_each_secret_of_an_instance_comes_from_the_play(self):
        # A missing Secret or key keeps the new proxy Pods from starting.
        class Loader(yaml.SafeLoader):
            pass

        Loader.add_constructor("!vault", lambda loader, node: "vaulted")
        group_vars = yaml.load((ROOT / "group_vars/kairos_prod.yml").read_text(), Loader=Loader)
        made = {
            (entry["name"], key)
            for entry in group_vars["secrets"]
            if entry["namespace"] == "egress-proxy"
            for key in entry["stringData"]
        }
        checked = []
        for path in sorted((ROOT / "kustomization/overlays/prod/egress-proxy").glob("*/egressproxy.yml")):
            for entry in yaml.safe_load(path.read_text())["spec"].get("secrets", []):
                with self.subTest(instance=path.parent.name, placeholder=entry["placeholder"]):
                    self.assertIn((entry["secret"]["name"], entry["secret"]["key"]), made)
                checked.append(path.parent.name)
        self.assertIn("hermes-agent", checked)

    def test_the_client_patch_opens_the_relay_ports_of_the_instance(self):
        # Each client patch repeats `relayPorts` by hand.
        checked = []
        for patch in sorted((ROOT / "kustomization/overlays/prod").glob("*/patches/set_egress_proxy_instance.yml")):
            policy = yaml.safe_load(patch.read_text())
            name = policy["spec"]["podSelector"]["matchLabels"]["hogs.tswn.us/egress-proxy-client"]
            spec = yaml.safe_load((ROOT / f"kustomization/overlays/prod/egress-proxy/{name}/egressproxy.yml").read_text())
            udp = instance(spec, name)["spec"]["udp"]
            udp_ports = [port for port in policy["spec"]["egress"][0]["ports"] if port["protocol"] == "UDP"]
            with self.subTest(client=patch.parent.parent.name):
                if udp is None:
                    self.assertEqual(udp_ports, [])
                else:
                    self.assertEqual(
                        udp_ports,
                        [{"endPort": udp["relayPorts"]["last"], "port": udp["relayPorts"]["first"], "protocol": "UDP"}],
                    )
            checked.append(name)
        self.assertIn("hive-spoke-marinatedconcrete-private", checked)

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


def kustomize_build(path):
    out = subprocess.run(["kustomize", "build", str(path)], capture_output=True, check=True, text=True).stdout
    return {(doc["kind"], doc["metadata"]["name"]): doc for doc in yaml.safe_load_all(out)}


def run_codegen(spec_root, output_root):
    return subprocess.run(
        ["ansible-playbook", "plays/codegen/egress-proxy.yml", "--extra-vars", f"spec_root={spec_root} output_root={output_root}"],
        capture_output=True,
        cwd=ROOT,
        text=True,
    )


class Codegen(unittest.TestCase):
    """Run the play on the fixtures and build each instance it writes."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = pathlib.Path(cls.tmp.name)
        run = run_codegen(FIXTURES, out)
        if run.returncode != 0:
            raise AssertionError(f"the codegen failed on the fixtures:\n{run.stdout}{run.stderr}")
        components = out / "kustomization/components"
        shutil.copytree(ROOT / "kustomization/components/egress-proxy-instance", components / "egress-proxy-instance")
        cls.ca_resources = yaml.safe_load((components / "codegen-egress-proxy-ca-prod/kustomization.yml").read_text())["resources"]
        cls.built = {
            path.name: kustomize_build(path)
            for path in (components / "codegen-egress-proxy-prod").iterdir()
            if path.is_dir()
        }

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def resource(self, name, kind, suffix):
        return self.built[name].get((kind, f"{name}-{suffix}"))

    def deployment(self, name):
        return self.resource(name, "Deployment", "iron-proxy-deployment")["spec"]["template"]["spec"]

    def config(self, name):
        configmap = next(doc for (kind, _), doc in self.built[name].items() if kind == "ConfigMap")
        return yaml.safe_load(configmap["data"]["proxy.yaml"])

    def client_ports(self, name):
        policy = self.resource(name, "NetworkPolicy", "allow-from-client-networkpolicy")
        return policy["spec"]["ingress"][0]["ports"]

    def fixture_rules(self, name):
        return yaml.safe_load((FIXTURES / name / "egressproxy.yml").read_text())["spec"]["rules"]

    def test_every_fixture_is_built(self):
        self.assertEqual(sorted(self.built), sorted(path.name for path in FIXTURES.iterdir()))

    def test_sni_only_has_no_ca(self):
        for name in ("sni-only", "sni-only-udp"):
            with self.subTest(name=name):
                self.assertEqual([key for key in self.built[name] if key[0] == "Certificate"], [])
                pod = self.deployment(name)
                self.assertNotIn("ca", [volume["name"] for volume in pod["volumes"]])
                self.assertNotIn("/etc/iron-proxy/ca", [mount["mountPath"] for mount in pod["containers"][0]["volumeMounts"]])
                self.assertEqual(self.config(name)["tls"], {"mode": "sni-only"})
                self.assertEqual([resource for resource in self.ca_resources if f"/{name}-" in resource], [])

    def test_mitm_keeps_its_ca(self):
        certificate = self.resource("mitm-udp", "Certificate", "iron-proxy-ca-certificate")
        self.assertEqual(certificate["spec"]["nameConstraints"]["permitted"]["dnsDomains"], ["api.example.com", "example.org"])
        self.assertIn("ca", [volume["name"] for volume in self.deployment("mitm-udp")["volumes"]])
        self.assertEqual(self.config("mitm-udp")["tls"]["mode"], "mitm")
        self.assertEqual(
            self.ca_resources,
            [
                "certificate/mitm-iron-proxy-root-ca.yml",
                "certificate/mitm-udp-iron-proxy-root-ca.yml",
                "clusterissuer/mitm-iron-proxy-ca.yml",
                "clusterissuer/mitm-udp-iron-proxy-ca.yml",
            ],
        )

    def test_sni_only_lists_the_hosts_and_then_the_cidrs(self):
        for name in ("sni-only", "sni-only-udp"):
            with self.subTest(name=name):
                rules = self.fixture_rules(name)
                expected = [rule for rule in rules if "host" in rule] + [rule for rule in rules if "cidr" in rule]
                self.assertEqual(self.config(name)["transforms"][0]["config"]["rules"], expected)
        self.assertEqual(
            self.config("sni-only-udp")["transforms"][0]["config"]["rules"],
            [{"host": "example.com"}, {"host": "*.example.net"}, {"host": "*.example.org"}, {"cidr": "198.51.100.0/24"}],
        )

    def test_warn_comes_from_the_spec(self):
        self.assertTrue(self.config("sni-only")["transforms"][0]["config"]["warn"])
        for name in ("mitm", "mitm-udp", "sni-only-udp"):
            with self.subTest(name=name):
                self.assertFalse(self.config(name)["transforms"][0]["config"]["warn"])

    def test_plain_mitm_has_a_ca_and_no_udp(self):
        name = "mitm"
        certificate = self.resource(name, "Certificate", "iron-proxy-ca-certificate")
        self.assertEqual(certificate["spec"]["nameConstraints"]["permitted"]["dnsDomains"], ["api.example.com", "example.org"])
        self.assertIn("ca", [volume["name"] for volume in self.deployment(name)["volumes"]])
        self.assertEqual(self.config(name)["tls"]["mode"], "mitm")
        self.assertNotIn("udp", self.config(name)["proxy"])
        self.assertNotIn("sysctls", self.deployment(name)["securityContext"])
        self.assertEqual(self.client_ports(name), [{"port": "tunnel", "protocol": "TCP"}])
        self.assertIsNone(self.resource(name, "NetworkPolicy", "allow-udp-to-internet-networkpolicy"))
        self.assertEqual(
            self.config(name)["transforms"][0]["config"]["rules"],
            [
                {"host": "api.example.com", "methods": ["CONNECT"]},
                {"host": "api.example.com", "methods": ["GET"], "paths": ["/v1/*"]},
                {"host": "*.example.org", "methods": ["CONNECT"]},
                {"host": "*.example.org"},
            ],
        )
        self.assertIn("certificate/mitm-iron-proxy-root-ca.yml", self.ca_resources)

    def test_mitm_adds_connect_rules_for_hosts_only(self):
        self.assertEqual(
            self.config("mitm-udp")["transforms"][0]["config"]["rules"],
            [
                {"host": "api.example.com", "methods": ["CONNECT"]},
                {"host": "api.example.com", "methods": ["GET"], "paths": ["/v1/*"]},
                {"host": "*.example.org", "methods": ["CONNECT"]},
                {"host": "*.example.org"},
                {"cidr": "192.0.2.0/24"},
            ],
        )

    def test_udp_relay(self):
        for name, ports, relay, policy_ports in (
            ("sni-only-udp", ["50000-65535"], (40000, 40999), [{"endPort": 65535, "port": 50000, "protocol": "UDP"}]),
            (
                "mitm-udp",
                ["3478", "50000-50100"],
                (41000, 41999),
                [{"port": 3478, "protocol": "UDP"}, {"endPort": 50100, "port": 50000, "protocol": "UDP"}],
            ),
        ):
            with self.subTest(name=name):
                udp = self.config(name)["proxy"]["udp"]
                self.assertTrue(udp["enabled"])
                self.assertEqual(udp["ports"], ports)
                self.assertEqual(
                    self.deployment(name)["securityContext"]["sysctls"],
                    [{"name": "net.ipv4.ip_local_port_range", "value": f"{relay[0]} {relay[1]}"}],
                )
                self.assertEqual(
                    self.client_ports(name),
                    [{"port": "tunnel", "protocol": "TCP"}, {"endPort": relay[1], "port": relay[0], "protocol": "UDP"}],
                )
                egress = self.resource(name, "NetworkPolicy", "allow-udp-to-internet-networkpolicy")
                self.assertIsNotNone(egress, "the instance has a UDP egress NetworkPolicy")
                egress = egress["spec"]
                self.assertEqual(egress["egress"][0]["ports"], policy_ports)
                block = egress["egress"][0]["to"][0]["ipBlock"]
                self.assertEqual(block["cidr"], "0.0.0.0/0")
                self.assertEqual(
                    block["except"],
                    ["10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16"],
                )
                self.assertEqual(
                    egress["podSelector"]["matchLabels"],
                    {"app.kubernetes.io/instance": name, "app.kubernetes.io/name": "iron-proxy"},
                )

    def test_traefik_label_and_fixed_address(self):
        for name in self.built:
            with self.subTest(name=name):
                labels = self.resource(name, "Deployment", "iron-proxy-deployment")["spec"]["template"]["metadata"]["labels"]
                self.assertEqual(labels.get("hogs.tswn.us/traefik-client"), "true" if name == "sni-only" else None)
                service = self.resource(name, "Service", "iron-proxy-svc")["spec"]
                self.assertEqual(service.get("clusterIP"), "172.17.0.250" if name == "mitm-udp" else None)

    def test_secrets_swap_one_header_inside_tls_only(self):
        transforms = self.config("mitm-udp")["transforms"]
        self.assertEqual([transform["name"] for transform in transforms], ["allowlist", "secrets"])

        def entry(header, host, placeholder, path):
            return {
                "replace": {
                    "match_body": False,
                    "match_headers": [header],
                    "match_path": False,
                    "match_query": False,
                    "proxy_value": placeholder,
                },
                "rules": [{"host": host, "ports": [443], "require_tls": True}],
                "source": {"path": f"/etc/iron-proxy/secrets/{path}", "type": "file"},
            }

        self.assertEqual(
            transforms[1]["config"]["secrets"],
            [
                entry("Authorization", "api.example.com", "proxy-example-a", "example-a-secret/api-key"),
                entry("Authorization", "api.example.com", "proxy-example-b", "example-b-secret/api-key"),
                entry("X-Api-Key", "*.example.org", "proxy-example-org", "example-a-secret/org-key"),
                entry("Authorization", "*.example.org", "proxy-example-c", "example-a-secret/api-key"),
            ],
        )

    def test_each_secret_file_is_mounted_once(self):
        pod = self.deployment("mitm-udp")
        mount = next(mount for mount in pod["containers"][0]["volumeMounts"] if mount["name"] == "secrets")
        volume = next(volume for volume in pod["volumes"] if volume["name"] == "secrets")
        mounted = [
            f"{mount['mountPath']}/{item['path']}"
            for source in volume["projected"]["sources"]
            for item in source["secret"]["items"]
        ]
        self.assertEqual(
            [(source["secret"]["name"], source["secret"]["items"][0]["key"]) for source in volume["projected"]["sources"]],
            [("example-a-secret", "api-key"), ("example-b-secret", "api-key"), ("example-a-secret", "org-key")],
        )
        read = {entry["source"]["path"] for entry in self.config("mitm-udp")["transforms"][1]["config"]["secrets"]}
        self.assertEqual(sorted(mounted), sorted(read))
        self.assertTrue(mount["readOnly"])
        self.assertIn("ca", [volume["name"] for volume in pod["volumes"]])
        self.assertIn("sysctls", pod["securityContext"])

    def test_no_secrets_without_spec_secrets(self):
        for name in ("mitm", "sni-only", "sni-only-udp"):
            with self.subTest(name=name):
                self.assertEqual([transform["name"] for transform in self.config(name)["transforms"]], ["allowlist"])
                self.assertNotIn("secrets", [volume["name"] for volume in self.deployment(name)["volumes"]])

    def test_no_udp_without_spec_udp(self):
        self.assertNotIn("udp", self.config("sni-only")["proxy"])
        self.assertNotIn("sysctls", self.deployment("sni-only")["securityContext"])
        self.assertEqual(self.client_ports("sni-only"), [{"port": "tunnel", "protocol": "TCP"}])
        self.assertIsNone(self.resource("sni-only", "NetworkPolicy", "allow-udp-to-internet-networkpolicy"))

    def test_the_play_refuses_spec_root_without_output_root(self):
        committed = ROOT / "kustomization/components/codegen-egress-proxy-prod"
        before = sorted(str(path) for path in committed.rglob("*"))
        run = subprocess.run(
            ["ansible-playbook", "plays/codegen/egress-proxy.yml", "--extra-vars", f"spec_root={FIXTURES}"],
            capture_output=True,
            cwd=ROOT,
            text=True,
        )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("Set output_root when you set spec_root", run.stdout + run.stderr)
        self.assertEqual(sorted(str(path) for path in committed.rglob("*")), before)

    def test_the_play_rejects_an_invalid_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec = copy.deepcopy(yaml.safe_load((FIXTURES / "sni-only/egressproxy.yml").read_text()))
            spec["spec"]["rules"][0]["methods"] = ["GET"]
            (pathlib.Path(tmp) / "sni-only").mkdir()
            (pathlib.Path(tmp) / "sni-only/egressproxy.yml").write_text(yaml.safe_dump(spec))
            run = run_codegen(tmp, pathlib.Path(tmp) / "out")
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("sni-only/egressproxy.yml is not valid.  spec.rules[0] sets methods", run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()

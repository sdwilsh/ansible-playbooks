"""Filters for the egress-proxy codegen."""

import ipaddress
import re

from ansible.errors import AnsibleFilterError

DOCUMENTATION = """
  name: egress_proxy_deny_cidrs
  short_description: Remove the allowed addresses from the proxy deny list
  description:
    - Returns the networks that the deny list covers once the allowed addresses are out.
    - Each allowed entry must be one address, and it must lie inside a deny range.
  options:
    _input:
      description: The default deny ranges.
      type: list
      elements: str
      required: true
    allow:
      description: Single addresses, as `address/32` or `address/128`, except loopback, link-local, and unspecified ones.
      type: list
      elements: str
      default: []
"""

API_VERSION = "egress-proxy.hogs.tswn.us/v1alpha1"
SPEC_KEYS = {"client", "rules", "secrets", "service", "tls", "udp", "upstream", "warn"}
RULE_KEYS = {"cidr", "host", "methods", "paths"}
SECRET_KEYS = {"header", "host", "placeholder", "secret"}
TLS_MODES = ("mitm", "sni-only")
UDP_KEYS = {"ports", "relayPorts"}
# A DNS name in lower case.  A wildcard is `*.` and a name of two labels or more.
LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
HOST = re.compile(rf"(?:{LABEL}\.)*{LABEL}")
WILDCARD_HOST = re.compile(rf"\*\.(?:{LABEL}\.)+{LABEL}")
METHOD = re.compile(r"[A-Z]+")
# An HTTP field name, the key of a Secret, and a placeholder that no encoding
# changes in a header.
HEADER = re.compile(r"[A-Za-z0-9-]+")
SECRET_KEY = re.compile(r"[-._a-zA-Z0-9]{1,253}")
PLACEHOLDER = re.compile(r"[A-Za-z0-9._-]{8,}")
PREFIX_LENGTH = re.compile(r"[0-9]{1,3}")
# The apiserver cuts the pod generateName at 58 characters.  A longer
# Deployment name loses the end of `-iron-proxy-deployment` in the pod name,
# and the Loki alert then cannot find the instance.
DEPLOYMENT_SUFFIX = "-iron-proxy-deployment"
MAX_DEPLOYMENT_NAME = 58
# Linux refuses an `ip_local_port_range` that starts below
# `ip_unprivileged_port_start`, 1024 by default.  A runtime can lower it, so
# the check also keeps the relay off the well-known ports.
EPHEMERAL_FIRST = 1024
# An association binds 2 sockets.  The proxy allows 4 associations for each
# client, and a client uses 2 replicas.  That needs 2 x 4 x 2 = 16 ports.  The
# minimum leaves room for reuse of a port that has just closed.
MIN_RELAY_PORTS = 64
PORT_RANGE = re.compile(r"(\d+)(?:-(\d+))?")


def egress_proxy_instance(document, directory):
    """Validate one `egressproxy.yml` and fill in the defaults of its spec.

    The result has `directory`, `spec.secrets`, `spec.tls.mode`, and
    `spec.udp`.  `spec.udp` is None or holds `ports` and `relayPorts` as
    `{first, last}` ranges.
    """
    try:
        return _instance(document, directory)
    except ValueError as err:
        raise AnsibleFilterError(f"{directory}/egressproxy.yml is not valid.  {err}") from None


def _instance(document, directory):
    if not isinstance(document, dict):
        raise ValueError("It must be a mapping.")
    if document.get("apiVersion") != API_VERSION:
        raise ValueError(f"Set apiVersion to {API_VERSION}.")
    if document.get("kind") != "EgressProxy":
        raise ValueError("Set kind to EgressProxy.")
    metadata = document.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("name") != directory:
        raise ValueError(f"Set metadata.name to {directory}, the name of its directory.")
    if len(directory + DEPLOYMENT_SUFFIX) > MAX_DEPLOYMENT_NAME:
        raise ValueError(
            f"The Deployment name {directory}{DEPLOYMENT_SUFFIX} is longer than {MAX_DEPLOYMENT_NAME} characters.  "
            f"Use an instance name of {MAX_DEPLOYMENT_NAME - len(DEPLOYMENT_SUFFIX)} characters or fewer."
        )
    spec = document.get("spec")
    if not isinstance(spec, dict):
        raise ValueError("Add spec.")
    unknown = sorted(set(spec) - SPEC_KEYS)
    if unknown:
        raise ValueError(f"spec has {', '.join(unknown)}.  Use only {', '.join(sorted(SPEC_KEYS))}.")
    client = spec.get("client")
    if not isinstance(client, dict) or not isinstance(client.get("namespace"), str):
        raise ValueError("Set spec.client.namespace to the Namespace of the client.")
    if not isinstance(spec.get("warn", False), bool):
        raise ValueError("Set spec.warn to true or false.")
    _check_service(spec.get("service", {}))
    _check_upstream(spec.get("upstream", {}))
    mode = _tls_mode(spec.get("tls", {}))
    rules = spec.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("Add at least one rule to spec.rules.")
    udp = _udp(spec["udp"]) if "udp" in spec else None
    rules = [_check_rule(rule, f"spec.rules[{index}]", mode, udp is not None) for index, rule in enumerate(rules)]
    if mode == "mitm" and not any("host" in rule for rule in rules):
        raise ValueError(
            "spec.rules has no host rule, so the CA would permit no name.  Add a host rule, or set spec.tls.mode to sni-only."
        )
    secrets = _secrets(spec.get("secrets", []), rules, mode)
    if udp and spec.get("upstream", {}).get("allow"):
        raise ValueError(
            "spec.upstream.allow and spec.udp cannot be used together.  The UDP relay and its NetworkPolicy refuse "
            "the private ranges whatever spec.upstream.allow holds, so the entry would work for TCP only."
        )
    return {
        **document,
        "directory": directory,
        "spec": {**spec, "rules": rules, "secrets": secrets, "tls": {"mode": mode}, "udp": udp},
    }


def _secrets(entries, rules, mode):
    if not isinstance(entries, list):
        raise ValueError("Set spec.secrets to a list.")
    if entries and mode != "mitm":
        raise ValueError("spec.secrets needs mitm mode.  In sni-only mode the proxy cannot read a header.")
    hosts = {rule["host"] for rule in rules if "host" in rule}
    for index, entry in enumerate(entries):
        where = f"spec.secrets[{index}]"
        if not isinstance(entry, dict) or set(entry) != SECRET_KEYS:
            raise ValueError(f"{where} must hold exactly {', '.join(sorted(SECRET_KEYS))}.")
        if not isinstance(entry["host"], str) or entry["host"] not in hosts:
            raise ValueError(f"{where}.host {entry['host']!r} is the host of no rule.  The proxy would never send the secret.")
        if not isinstance(entry["header"], str) or not HEADER.fullmatch(entry["header"]):
            raise ValueError(f"{where}.header {entry['header']!r} must be a header name, for example Authorization.")
        if not isinstance(entry["placeholder"], str) or not PLACEHOLDER.fullmatch(entry["placeholder"]):
            raise ValueError(
                f"{where}.placeholder must be 8 or more letters, digits, dots, hyphens, or underscores, "
                "for example proxy-example-client."
            )
        secret = entry["secret"]
        if not isinstance(secret, dict) or set(secret) != {"key", "name"}:
            raise ValueError(f"{where}.secret must hold exactly key and name.")
        if not isinstance(secret["name"], str) or not HOST.fullmatch(secret["name"]):
            raise ValueError(f"{where}.secret.name {secret['name']!r} must be the name of a Secret in egress-proxy.")
        if not isinstance(secret["key"], str) or not SECRET_KEY.fullmatch(secret["key"]) or secret["key"] in (".", ".."):
            raise ValueError(f"{where}.secret.key {secret['key']!r} must be a key of a Secret, for example api-key.")
    # The proxy replaces each placeholder wherever it occurs in the header, so a
    # placeholder inside another one would put the wrong secret in part of it.
    placeholders = [entry["placeholder"] for entry in entries]
    for index, placeholder in enumerate(placeholders):
        for other in placeholders[:index] + placeholders[index + 1 :]:
            if placeholder in other:
                raise ValueError(f"The placeholder {placeholder!r} is inside {other!r}.  Make each placeholder unique and not part of another.")
    return entries


def _check_service(service):
    if not isinstance(service, dict) or set(service) - {"clusterIP"}:
        raise ValueError("spec.service can hold clusterIP only.")
    if "clusterIP" in service:
        address = service["clusterIP"]
        try:
            ipaddress.IPv4Address(address if isinstance(address, str) else "")
        except ValueError:
            raise ValueError(
                f"spec.service.clusterIP {address!r} must be one IPv4 address, for example 172.17.0.21."
            ) from None


def _check_upstream(upstream):
    if not isinstance(upstream, dict) or set(upstream) - {"allow", "traefik"}:
        raise ValueError("spec.upstream can hold allow and traefik only.")
    allow = upstream.get("allow", [])
    if not isinstance(allow, list) or not all(isinstance(entry, str) for entry in allow):
        raise ValueError("Set spec.upstream.allow to a list of addresses, for example [10.11.1.64/32].")
    if not isinstance(upstream.get("traefik", False), bool):
        raise ValueError("Set spec.upstream.traefik to true or false.")


def _tls_mode(tls):
    if not isinstance(tls, dict) or set(tls) - {"mode"}:
        raise ValueError("spec.tls can hold mode only.")
    mode = tls.get("mode", "mitm")
    if mode not in TLS_MODES:
        raise ValueError(f"spec.tls.mode is {mode!r}.  Set it to mitm or sni-only, or remove it for mitm.")
    return mode


def _check_rule(rule, where, mode, has_udp):
    if not isinstance(rule, dict):
        raise ValueError(f"{where} must be a mapping with host or cidr.")
    unknown = sorted(set(rule) - RULE_KEYS)
    if unknown:
        raise ValueError(f"{where} has {', '.join(unknown)}.  A rule can have only cidr, host, methods, and paths.")
    if ("host" in rule) == ("cidr" in rule):
        raise ValueError(f"{where} needs one of host and cidr, not both and not neither.  Write one rule for each.")
    limits = " and ".join(key for key in ("methods", "paths") if key in rule)
    if "cidr" in rule:
        if not has_udp:
            raise ValueError(
                f"{where} is a cidr rule, but spec has no udp.  A cidr rule exists for UDP.  "
                "Add spec.udp, or write the rule as a host."
            )
        if limits:
            raise ValueError(f"{where} sets {limits} beside cidr.  A cidr rule matches an address only, so remove {limits}.")
        rule = {**rule, "cidr": _check_cidr(rule["cidr"], f"{where}.cidr")}
    else:
        _check_host(rule["host"], f"{where}.host")
    if mode == "sni-only" and limits:
        raise ValueError(
            f"{where} sets {limits}, but in sni-only mode the proxy sees the host only.  "
            f"Remove {limits}, or remove spec.tls to use mitm."
        )
    if "methods" in rule:
        _check_methods(rule["methods"], f"{where}.methods")
    if "paths" in rule:
        _check_paths(rule["paths"], f"{where}.paths")
    return rule


def _check_host(host, where):
    if not isinstance(host, str) or not (HOST.fullmatch(host) or WILDCARD_HOST.fullmatch(host)):
        raise ValueError(
            f"{where} {host!r} must be a name in lower case, for example api.example.com, "
            "or *. and a name of two labels or more, for example *.example.com.  Write no scheme, port, or path."
        )


def _check_cidr(cidr, where):
    # The relay and its NetworkPolicy are IPv4 only.  Go `ParseCIDR` also takes
    # IPv6, and a netmask is not a prefix length, so the check is stricter.
    if not isinstance(cidr, str) or not PREFIX_LENGTH.fullmatch(cidr.partition("/")[2]):
        raise ValueError(f"{where} {cidr!r} must be a network with a prefix length, for example 192.0.2.0/24.")
    try:
        network = ipaddress.ip_network(cidr, strict=True)
    except ValueError as err:
        raise ValueError(f"{where} {cidr!r} is not a network ({err}).  Write it as 192.0.2.0/24.") from None
    if network.version != 4:
        raise ValueError(f"{where} {cidr!r} is not IPv4.  The relay sends IPv4 only.")
    return str(network)


def _string_list(value, where, kind):
    if not isinstance(value, list) or not value or not all(isinstance(entry, str) for entry in value):
        raise ValueError(f"{where} must be a list of {kind}, with at least one entry.")


def _check_methods(methods, where):
    _string_list(methods, where, "methods in upper case, for example [GET]")
    for method in methods:
        if method.upper() == "CONNECT":
            raise ValueError(f"{where} has the CONNECT method.  Remove it.  The codegen adds the CONNECT rule of each host.")
        if not METHOD.fullmatch(method):
            raise ValueError(f"{where} has {method!r}.  Write each method in upper case, for example GET.")


def _check_paths(paths, where):
    _string_list(paths, where, "paths that start with /, for example [/v1/*]")
    for path in paths:
        if not path.startswith("/"):
            raise ValueError(f"{where} has {path!r}.  Start each path with /.")


def _udp(udp):
    if not isinstance(udp, dict) or set(udp) - UDP_KEYS:
        raise ValueError("spec.udp can hold ports and relayPorts only.")
    ports = udp.get("ports")
    if not isinstance(ports, list) or not ports:
        raise ValueError(
            "spec.udp has no ports.  Add the destination ports that the relay may send to, for example ports: [1024-65535]."
        )
    if "relayPorts" not in udp:
        raise ValueError("spec.udp has no relayPorts.  Add the local ports of the relay, for example relayPorts: 40000-40999.")
    relay = _port_range(udp["relayPorts"], "spec.udp.relayPorts")
    if relay["first"] < EPHEMERAL_FIRST:
        raise ValueError(
            f"spec.udp.relayPorts {udp['relayPorts']} starts below {EPHEMERAL_FIRST}, in the well-known ports.  Linux "
            "refuses such a range by default, and the pod does not start.  Use a range such as 40000-40999."
        )
    if relay["last"] - relay["first"] + 1 < MIN_RELAY_PORTS:
        raise ValueError(
            f"spec.udp.relayPorts {udp['relayPorts']} holds fewer than {MIN_RELAY_PORTS} ports.  "
            "Use a range such as 40000-40999."
        )
    return {
        "ports": [_port_range(port, f"spec.udp.ports[{index}]") for index, port in enumerate(ports)],
        "relayPorts": relay,
    }


def _port_range(value, where):
    text = str(value) if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    match = PORT_RANGE.fullmatch(text)
    if not match:
        raise ValueError(f"{where} {value!r} is not a port or a range of ports.  Write 3478 or 1024-65535.")
    first = int(match[1])
    last = int(match[2] or first)
    if not 1 <= first <= last <= 65535:
        raise ValueError(f"{where} {value!r} must be in 1 to 65535, with the lower port first.")
    return {"first": first, "last": last}


def egress_proxy_deny_cidrs(deny, allow=None):
    ranges = [ipaddress.ip_network(cidr) for cidr in deny]
    holes = []
    for entry in allow or []:
        if "/" not in str(entry):
            raise AnsibleFilterError(f"upstream.allow entry {entry!r} has no prefix.  Write each address with /32 (IPv4) or /128 (IPv6).")
        try:
            hole = ipaddress.ip_network(entry)
        except ValueError as err:
            raise AnsibleFilterError(f"upstream.allow entry {entry!r} is not an address: {err}") from err
        if hole.prefixlen != hole.max_prefixlen:
            raise AnsibleFilterError(
                f"upstream.allow entry {entry!r} is not one address.  Write each address with /32 (IPv4) or /128 (IPv6)."
            )
        address = hole.network_address
        if address.is_loopback or address.is_link_local or address.is_unspecified:
            raise AnsibleFilterError(
                f"upstream.allow entry {entry!r} is a loopback, link-local, or unspecified address.  "
                "The proxy would reach its own listeners or the metadata service."
            )
        if not any(hole.version == net.version and hole.subnet_of(net) for net in ranges):
            raise AnsibleFilterError(f"upstream.allow entry {entry!r} is in no deny range, so it would change nothing.")
        holes.append(hole)

    remaining = ranges
    for hole in holes:
        remaining = [
            piece
            for net in remaining
            for piece in (net.address_exclude(hole) if hole.version == net.version and hole.subnet_of(net) else [net])
        ]
    # `address_exclude` returns the fewest networks, so there is nothing to
    # collapse.  Collapsing would also join ::/128 and ::1/128 into ::/127.
    return [str(net) for net in sorted(remaining, key=lambda net: (net.version, net.network_address, net.prefixlen))]


class FilterModule:
    def filters(self):
        return {
            "egress_proxy_deny_cidrs": egress_proxy_deny_cidrs,
            "egress_proxy_instance": egress_proxy_instance,
        }

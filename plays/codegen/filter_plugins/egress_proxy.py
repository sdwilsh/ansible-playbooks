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
SPEC_KEYS = {"client", "rules", "service", "upstream", "warn"}
RULE_KEYS = {"host", "methods", "paths"}
# A DNS name in lower case.  A wildcard is `*.` and a name of two labels or more.
LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
HOST = re.compile(rf"(?:{LABEL}\.)*{LABEL}")
WILDCARD_HOST = re.compile(rf"\*\.(?:{LABEL}\.)+{LABEL}")
METHOD = re.compile(r"[A-Z]+")
# The apiserver cuts the pod generateName at 58 characters.  A longer
# Deployment name loses the end of `-iron-proxy-deployment` in the pod name,
# and the Loki alert then cannot find the instance.
DEPLOYMENT_SUFFIX = "-iron-proxy-deployment"
MAX_DEPLOYMENT_NAME = 58


def egress_proxy_instance(document, directory):
    """Validate one `egressproxy.yml`, and add the name of its directory as `directory`."""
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
    rules = spec.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("Add at least one rule to spec.rules.")
    for index, rule in enumerate(rules):
        _check_rule(rule, f"spec.rules[{index}]")
    return {**document, "directory": directory}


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


def _check_rule(rule, where):
    if not isinstance(rule, dict):
        raise ValueError(f"{where} must be a mapping with host.")
    unknown = sorted(set(rule) - RULE_KEYS)
    if unknown:
        raise ValueError(f"{where} has {', '.join(unknown)}.  A rule can have only host, methods, and paths.")
    host = rule.get("host")
    if not isinstance(host, str) or not (HOST.fullmatch(host) or WILDCARD_HOST.fullmatch(host)):
        raise ValueError(
            f"{where}.host {host!r} must be a name in lower case, for example api.example.com, "
            "or *. and a name of two labels or more, for example *.example.com.  Write no scheme, port, or path."
        )
    if "methods" in rule:
        _check_methods(rule["methods"], f"{where}.methods")
    if "paths" in rule:
        _check_paths(rule["paths"], f"{where}.paths")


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

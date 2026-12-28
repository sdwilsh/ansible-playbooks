"""Filters for the egress-proxy codegen."""

import ipaddress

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
        return {"egress_proxy_deny_cidrs": egress_proxy_deny_cidrs}

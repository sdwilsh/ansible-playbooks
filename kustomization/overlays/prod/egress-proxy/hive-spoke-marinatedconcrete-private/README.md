# hive-spoke-marinatedconcrete-private

This instance of Iron Proxy serves Quorum in the private Hive spoke, in the
`hive-spoke-marinatedconcrete-private` `Namespace`.  Quorum uses it for Discord only.  `../README.md`
tells how an instance works.

## What the instance allows

The instance is in `sni-only` mode, so Quorum needs no CA.  A `host` rule matches the name only.  The
`cidr` rule matches an address (see below).

- `discord.com`, `*.discord.gg`, and `*.discord.media`: TLS tunnels.  A tunnel always goes to port
  `443`.
- UDP datagrams to each public address on ports `50000` to `65535`, through the
  [UDP relay](../README.md#udp-relay).  Discord names each voice server by IP address, so only the
  `cidr: 0.0.0.0/0` rule can match them.

The `cidr` rule is wider than Quorum needs, and it is not UDP only.  It also lets plain HTTP and TLS
with an IP-literal SNI go through the tunnel to each IPv4 address.  A test showed that plain HTTP
to 1.1.1.1 returned a 301, and a TLS handshake with SNI 1.1.1.1 completed.

Do not narrow the rule to the addresses of one voice join.  Discord moves its voice servers, so a
list of `/32` addresses breaks later joins.  Use the address prefixes that Discord publishes, or
keep the rule wide.

## The instance needs a build with the relay

An Iron Proxy release without the relay refuses the `proxy.udp` key, and the proxy does not start.
Upstream has no release with the relay yet.  So all instances run the fork build of the
`egress-proxy-instance` component, `ghcr.io/sdwilsh/iron-proxy-fork`.  The other instances, such as
`hermes-agent`, run it too.  [UDP relay](../README.md#udp-relay) tells when to return to the
upstream image.

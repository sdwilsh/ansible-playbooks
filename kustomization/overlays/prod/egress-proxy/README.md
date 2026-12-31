# egress-proxy

This overlay runs [Iron Proxy](https://github.com/paradigmxyz/iron-proxy) instances.  An instance
lets the `Pod`s of one client reach a short list of public hosts, methods and paths.  The proxy
blocks all other requests.  A `NetworkPolicy` can name an address but not a host, and most public
APIs have no fixed addresses.  Without the proxy, the client needs the
`networkpolicy-allow-to-internet` component, which opens the whole internet.

## How an instance works

Each client gets its own instance.  An instance has two proxy `Pod`s, an allowlist, a `Service`, an
ingress rule, and, in `mitm` mode, a CA chain.  The tunnel listener does not authenticate its
clients, so two clients of one instance would get the union of their lists.  The ingress rule
admits only the `Pod`s in the `Namespace` of the client that have the label
`hogs.tswn.us/egress-proxy-client: <instance>`.  A `Pod` has only one value for this label, so it
can use only one instance.

The two `Pod`s of an instance run on different nodes.  A rollout starts a new `Pod` before it
stops an old one, and a `PodDisruptionBudget` lets a drain evict one `Pod` at a time.  A `Pod` keeps
no state that the other `Pod` needs, so each `Pod` can serve each request.

`spec.tls.mode` selects how the proxy treats TLS.  The default is `mitm`.

In `mitm` mode, the proxy reads the requests inside each TLS connection, so that it can check the
method and the path.  To do this, it signs a certificate for each host with an intermediate CA.
The intermediate key stays in this `Namespace`.  The root CA of each instance and its
`ClusterIssuer` are in the `cert-manager` overlay, because a `ClusterIssuer` reads its CA from
that `Namespace` only.  The client gets a `Certificate` from the `ClusterIssuer`, and it trusts the
`ca.crt` key of its `Secret`.  Nobody copies a certificate.  The name constraints of the root and
of the intermediate permit only the allowlist hosts and no IP address.  So a leaked proxy key, or a
certificate that another `Namespace` gets from the `ClusterIssuer`, cannot act as another host to
the client.

In `sni-only` mode, the proxy does not terminate TLS.  It reads the host name in the TLS
ClientHello (the SNI), checks it against the rules, and passes the connection through to port 443
of that host.  The proxy ignores the port that the client asks for.  The client gets the
certificate of the real host, so it needs no extra CA.  The instance has no CA, no root CA, no
`ClusterIssuer`, and no client `Certificate`.  The proxy cannot see a method or a path, so a `host`
rule matches the name only.  A `cidr` rule matches an address, and it opens more than UDP (see
[Allowlist reference](#allowlist-reference)).  Use `sni-only` when the client cannot trust an extra
CA.

## Add an instance for a new client

The `disc-ripper/` instance is an example.

1. Write `<client>/egressproxy.yml`.  It has the shape of a Kubernetes resource, but no
   kustomization reads it.  Set `metadata.name` to `<client>`, `spec.client.namespace` to the
   `Namespace` of the client, and `spec.rules` to the allowlist.  Do not write the `CONNECT`
   rules.  Set `spec.tls.mode` for `sni-only` mode, `spec.udp` for a [UDP relay](#udp-relay), and
   `spec.secrets` to [keep a secret out of the client](#keep-a-secret-out-of-the-client).
   A client with no DNS needs a fixed address for the proxy.  Set `spec.service.clusterIP` to a
   free address in the static band 172.17.0.0/24, because dynamic allocation uses the rest of the
   range first.  The codegen writes the address into the `Service` of the instance.  Without the
   field, the `Service` gets a random address.
2. Run `just generate-egress-proxy`.  It writes the instance in
   `kustomization/components/codegen-egress-proxy-prod/<client>/`.  For a `mitm` instance, it
   also writes the root CA and the `ClusterIssuer` in
   `kustomization/components/codegen-egress-proxy-ca-prod/`.  It adds the instance to the
   `resources` of these components.  This overlay and the `cert-manager` overlay include these
   components.
3. In the client overlay, add the `networkpolicy-allow-to-egress-proxy` component and the label.
   For a `mitm` instance, also add the CA `Certificate`.  The README of the component gives each
   step.  For a UDP relay, also open the relay ports in the egress rule of the client.

An instance name can have at most 36 characters.  The apiserver cuts the name of a `Pod` at 58
characters, and the `Deployment` name `<instance>-iron-proxy-deployment` must stay whole in it.
The Loki alert reads the instance from that name.  The codegen refuses a longer name.

Do not edit the generated files.  CI runs `just egress-proxy-codegen-check`.  It fails when the
generated files are not the output of the codegen.

Merge the changes in this order.  First, deploy a client build that reads the proxy settings and
trusts the CA file.  A client that uses `HTTPS_PROXY` but does not trust the CA fails each TLS
connection through the proxy, and the proxy logs no blocked request.  Then merge the `cert-manager`
and `egress-proxy` changes, and wait until the proxy `Pod`s are ready.  Then merge the client
change.  The client `Pod` does not start before its CA `Secret` exists.

A `sni-only` instance has no CA, so the client needs no CA file.  Merge the `egress-proxy` change,
wait until the proxy `Pod`s are ready, then merge the client change.

## Reach an address in the network

The proxy does not connect to private, loopback, link-local, or carrier-grade NAT addresses.  A
public name that resolves into one of these ranges fails.  Some clients must reach one service in
the network by its public name, such as an API behind Traefik.  Two fields in `spec.upstream` allow
this:

- `allow` lists addresses that the proxy may connect to.  Write each as one address, such as
  `10.11.1.64/32`.  The codegen removes it from the deny list of this instance and leaves the
  other ranges as they are.  It stops with an error when an entry is not an address, is not one
  address (`/32` or `/128`), lies in no denied range, or is a loopback, link-local, or
  unspecified address.  The generated `proxy.yaml` names the allowed addresses.  An instance with
  `spec.udp` cannot use `allow` (see [UDP relay](#udp-relay)).
- `traefik: true` gives the proxy `Pod`s the label `hogs.tswn.us/traefik-client`.  The
  `networkpolicy-allow-to-traefik` component of this overlay then lets them reach Traefik.  Set it
  when an allowed address is the Traefik address.

The allowlist stays the boundary.  The rules still choose the host of each request, and in `mitm`
mode also the method and the path.  The CA name constraints still permit only the hosts of the
rules.

## Keep a secret out of the client

With `spec.secrets`, the client holds a placeholder and not the secret, such as an API key.  The
proxy puts the secret in place of the placeholder in one header of the requests to one host.  A
placeholder that leaks from the client is of no use without the proxy.

```yaml
spec:
  secrets:
    - header: Authorization
      host: api.example.com
      placeholder: proxy-example-client
      secret:
        key: api-key
        name: example-client-secret
```

- `header`: the header that holds the placeholder.  The proxy does not look in the body, the path,
  or the query string, so a placeholder there stays as it is.
- `host`: the host of a rule in `spec.rules`.  The proxy sends the secret only to port 443 of the
  names that this host matches.
- `placeholder`: the value that the client sends, of 8 or more letters, digits, `.`, `-`, or `_`.
  The proxy replaces it wherever it occurs in the header, so no placeholder can be part of another.
- `secret`: the name and the key of a `Secret` in the `egress-proxy` `Namespace`.  The proxy sends
  the exact value, so the value must not end in a newline.  The `Secret` comes from `secrets` in
  `group_vars/kairos_prod.yml`, like each other `Secret`.

The proxy puts the secret only in a request inside TLS (`require_tls`).  A plain `http://` request
to the host keeps the placeholder.  The proxy does not reject a request that has no placeholder
(`require`).  That check does not apply to plain HTTP, and the entry of one client would reject the
requests of each other client on the same host.

The proxy `Pod`s mount each key at `/etc/iron-proxy/secrets/<Secret>/<key>`.  A `Pod` reads the key
at the first request that needs it, and keeps the value until it stops.  After a change to the
`Secret`, restart the proxy `Deployment`.  A `Pod` does not start before each of its `Secret`s
exists, so run the play before you merge the change that names a new `Secret`.

The placeholders are not secret.  They are in this repository and in the configuration of the
proxy.  Each client of an instance can send each placeholder of the instance, so the clients of
one instance can use the secrets of each other.  A client that must not use the secret of another
needs its own instance.

`spec.secrets` needs `mitm` mode.  In `sni-only` mode the proxy cannot read a header.

## Reissue the CAs

This section applies to `mitm` instances only.  A `sni-only` instance has no CA, and
`just egress-proxy-reissue` refuses it.

The root and the intermediate CA last ten years, and they keep their key
(`rotationPolicy: Never`).  cert-manager does not issue a CA again when only its `nameConstraints`
change.  The client `Certificate` holds a copy of the root in `ca.crt`, from the time of its issue.
Go applies the name constraints of that copy.  The proxy and the client read the CAs at start only.
cert-manager does not correct these cases on its own:

- After you add a host or remove a host, the old CAs stay.  The proxy cannot sign a certificate
  for a new host, and the old constraints still permit a removed host.
- When the root `Secret` is lost, cert-manager issues a new root with a new key.  Nothing issues
  the intermediate or the client `Certificate` again.  The client continues to work until its
  `Certificate` renews, about 60 days later.  After the next restart of the client, each request
  through the proxy then fails.
- When a CA key leaks, nothing checks for revocation.  A leaked intermediate stays valid until the
  root gets a new key.

After a host change or a lost root, run this command after Argo CD syncs the change:

```
just egress-proxy-reissue <instance>
```

After a leaked key, run this command.  It deletes each `Secret` first, so each CA gets a new key:

```
just egress-proxy-reissue <instance> new
```

The recipe uses the current `kubectl` context.  It refuses an instance that has no `egressproxy.yml`
in this overlay, and it shows each step before it starts.  It issues the root, the intermediate and
each client `Certificate` of the instance again, in that order.  It waits until each one is Ready
and checks that each `ca.crt` holds the new root.  Then it restarts the proxy and each client
`Deployment`, `StatefulSet` or `DaemonSet`.  It does not restart a client `Job`, because a `Job`
reads the CA at start, so the next `Job` gets the new CA.  If no client pod runs, no client restart
is necessary.  It stops with an error at the first step that fails.

## UDP relay

With `spec.udp`, the instance relays UDP for its client.  The client opens a SOCKS5 UDP ASSOCIATE
on the tunnel port.  The proxy binds a relay port on the IP of its `Pod` and gives that address to
the client.  The client then sends each datagram to the `Pod` IP directly, not to the `Service`.

```yaml
spec:
  udp:
    ports:
      - 1024-65535
    relayPorts: 40000-40999
```

- `ports`: the destination ports that the relay can send to.  Each entry is a port, such as
  `3478`, or a range, such as `1024-65535`.  A `NetworkPolicy` of the instance opens these ports
  to the internet, except the private ranges.  The relay refuses each address that is not public
  unicast, which includes multicast and reserved ranges.  The deny list for TCP does not hold
  multicast or reserved ranges.
- `relayPorts`: the local ports of the relay.  The codegen sets the `net.ipv4.ip_local_port_range`
  sysctl of the `Pod` to this range, and the ingress rule opens it to the client.  The outbound
  TCP connections of the proxy also use this range.  The range must start at 1024 or above,
  because Linux refuses a lower range by default.  It must hold at least 64 ports.  An association
  binds 2 sockets, the proxy allows 4 associations for each client, and a client uses 2 replicas.
  The ports of the relay are UDP, so they cannot clash with the TCP listeners of the proxy.

`spec.upstream.allow` and `spec.udp` cannot be in one instance.  The relay and its `NetworkPolicy`
refuse the private ranges, so an allowed address would work for TCP only.  The codegen refuses
the pair.

The relay counts associations for each client IP.  A process in the same `Pod` as the client
shares that IP, so it can use the relay and use up the associations.  An agent that holds 4 idle
associations on each replica makes the next ASSOCIATE of the client fail.  The relay has no rate
limit for datagrams.

Each datagram must also match a rule.  A datagram to a name matches a `host` rule, and a datagram
to an address matches a `cidr` rule.  So add a `cidr` rule for the servers that the client sends
to by address.  The codegen refuses a `cidr` rule in an instance without `spec.udp`.  A `cidr`
rule is not UDP only (see [Allowlist reference](#allowlist-reference)).

The egress rule of the `networkpolicy-allow-to-egress-proxy` component opens the tunnel port only.
In the patch of the client, add the relay ports to that rule:

```yaml
      ports:
        - port: tunnel
          protocol: TCP
        - endPort: 40999
          port: 40000
          protocol: UDP
```

An Iron Proxy release without the UDP relay refuses the `proxy.udp` key, and the proxy does not
start.  Upstream has no release with the relay yet.  So the `egress-proxy-instance` component runs
a fork build with the relay, `ghcr.io/sdwilsh/iron-proxy-fork`, for all instances.  Instances
without `spec.udp` run it too.  Return to `docker.io/ironsh/iron-proxy` when a release has the
relay.

## Switch an instance from `mitm` to `sni-only`

1. In `egressproxy.yml`, set `spec.tls.mode` to `sni-only`.  Remove each `methods` and `paths`
   key, because the codegen refuses them in this mode.
2. Run `just generate-egress-proxy`.  It removes the root CA `Certificate` and the `ClusterIssuer`
   of the instance from the `cert-manager` components, and the settings patch deletes the CA
   `Certificate` of the instance and its volume.
3. Merge the `egress-proxy` change, and wait until the proxy `Pod`s are ready.  Then change the
   client: remove its CA `Certificate` and the settings that make it trust the CA file.
4. The CA key `Secret`s stay behind.  They are `<instance>-iron-proxy-root-ca-secret` in
   `cert-manager` and `<instance>-iron-proxy-ca-secret` in `egress-proxy`.  Keep them if you may
   switch back.  Otherwise delete them, because each one holds a CA key.

## Blocked requests

The `egress-proxy-blocked-request` alert names each request that an instance blocks.  It is in
`kustomization/overlays/prod/monitoring/configmap/loki/egress-proxy.yaml`.  It reads the instance
from the name of the `Pod`.  A UDP reject groups by instance and reason, because each datagram
destination would be its own series.

## Allowlist reference

`<instance>/egressproxy.yml` holds the allowlist.  The codegen writes the `host` rules into the
Iron Proxy configuration of the instance, and then the `cidr` rules.  In `mitm` mode, before the
first rule of each host, it adds a rule with `methods: [CONNECT]`.  It also writes each host in the name constraints of the
root and of the intermediate CA.  For `*.example.com`, it writes `example.com`, which also permits
each name below it.

`kustomization/components/egress-proxy-instance/` holds the resources of each instance.  kustomize
adds the `namePrefix` of an instance to each name.  Its `kustomizeconfig.yml` also adds it to the
names of the CA `Secret` and of the `ClusterIssuer`.  For a `sni-only` instance, the settings
patch of the instance deletes the CA `Certificate` and its volume.

A request must match one rule.  A rule can match these fields:

- `host`: a name in lower case, or `*.example.com` for `example.com` and each name below it.  A
  wildcard needs a name of two labels or more.
- `cidr`: an IPv4 network, such as `192.0.2.0/24`, in place of `host`.  It needs `spec.udp`.  It
  matches a request or a datagram to an address in the network.  It does not match a name.
- `methods`: a list of methods in upper case.  Without `methods`, the rule matches each method.
- `paths`: a list of patterns for the path, each with a `/` at the start.  Without `paths`, the rule matches each path.  A rule
  cannot match the query string, a header, or the body.

A `cidr` rule cannot have `methods` or `paths`.  In `sni-only` mode, no rule can have them.  The
codegen refuses such a rule.

A `cidr` rule is not UDP only.  In `sni-only` mode, it also lets plain HTTP and TLS with an
IP-literal SNI through the tunnel to each address in the network.  A test showed that plain HTTP to
1.1.1.1 returned a 301, and a TLS handshake with SNI 1.1.1.1 completed.  The deny list for TCP
covers the private ranges, but not multicast or reserved ranges.  Keep the network as small as the
client allows.  Removing the `internet-client` label of the client does not close this path,
because the client reaches the proxy and not the internet.

A path pattern uses these wildcards:

- `?*` matches one segment with one or more characters.  `/branches/?*` matches `/branches/v5`.
  It does not match `/branches/` or `/branches/a/b`.
- `*` at the end, after a `/`, matches the prefix and each path below it.  `/branches/*` matches
  `/branches`, `/branches/v5` and `/branches/a/b`.
- `*` at another position matches zero or more characters in one segment.

A client opens a tunnel with `CONNECT <host>:443`.  The proxy checks the `CONNECT` against the
rules with an empty path.  In `mitm` mode, each host thus needs its own rule with
`methods: [CONNECT]` and no `paths`, and the codegen adds it.  The proxy then checks each request
in the tunnel against the other rules.  In `sni-only` mode, each rule matches the `CONNECT`,
because no rule has `methods` or `paths`.

With `spec.warn: true` in `egressproxy.yml`, the proxy logs each request that no rule matches
with `"action":"warn"`, and it does not block the request.  Use it only for a short test to find
the requests of a new client.  Warn mode also lets a `CONNECT` go to any host.

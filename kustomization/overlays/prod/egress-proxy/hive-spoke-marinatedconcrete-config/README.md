# hive-spoke-marinatedconcrete-config

This instance of Iron Proxy serves the public Hive spoke in the
`hive-spoke-marinatedconcrete-config` `Namespace`.  `../README.md` tells how an instance works.

## What the instance allows

`egressproxy.yml` gives each method and path.

- On `api.github.com`: all requests.  The GitHub App token can write only to
  `marinatedconcrete/config`.
- On `github.com`: git fetch and push under `/marinatedconcrete/`.
- On `ghcr.io` and `pkg-containers.githubusercontent.com`: the reads of the Hive release channels.
- On `registry.npmjs.org`: the package downloads of `npm ci` and `npx`, and the audit `POST`.

The spoke sends the hub, Bifrost and the dashboard host to Traefik, not to the proxy.

## The instance is in warn mode

`egressproxy.yml` sets `warn: true`.  The proxy logs each request that no rule allows with
`"action":"warn"`.  The root CA permits only the listed hosts, so a client still rejects the
certificate of another host.  The log names the host.  To find the hosts that the spoke needs, read
the log for a few days, add each host that you accept, run
`just egress-proxy-reissue hive-spoke-marinatedconcrete-config`, and remove `warn`.

## Each process goes through the proxy

The hive process reads `HTTPS_PROXY` from the `Pod`.  The hive chains its GitHub clients, its
in-process git and the outbound `:443` traffic of each agent through the proxy.  Each agent keeps
`HTTPS_PROXY` set to the checking proxy of the hive, so no agent holds the URL of this instance.

## A new host restarts the agents

The root CA permits only the hosts of `egressproxy.yml`.  After you add a host, run
`just egress-proxy-reissue hive-spoke-marinatedconcrete-config`.  The recipe restarts the spoke
`StatefulSet`, and each agent session stops.

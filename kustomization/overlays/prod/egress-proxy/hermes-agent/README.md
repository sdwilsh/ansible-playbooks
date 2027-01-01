# hermes-agent

This instance of Iron Proxy serves each Hermes agent in the `hermes-agent` `Namespace`.  All of
the agents get the same access.  The `Pod` of an agent needs the label
`hogs.tswn.us/egress-proxy-client: hermes-agent`.  An agent that needs different access needs its
own instance.  `../README.md` tells how an instance works.

## What the instance allows

The agent has no other path to the internet.  The allowlist holds the model and MCP calls to
Bifrost, the sign-in checks of the Webapp at Authelia, and the git fetch of one plugin repository.
`egressproxy.yml` gives each method and path.

- On `bifrost.tswn.us`: `GET /v1/models` and `POST /v1/chat/completions`.  This configuration of
  Hermes lists the models and sends each turn with these two requests.
- On `bifrost.tswn.us`: `POST /v1/audio/transcriptions` and `POST /v1/audio/speech`.  Hermes turns
  voice into text and replies into speech with these two requests.
- On `bifrost.tswn.us`: `GET /v1/realtime`.  Live speech to text is a WebSocket on this path, and
  the proxy relays it after the key swap.
- On `bifrost.tswn.us`: `POST /mcp`, `GET /mcp`, and `DELETE /mcp`.  An MCP session sends its
  messages by `POST`, keeps a `GET` stream open for messages from Bifrost, and ends with `DELETE`.
  Nothing under `/mcp/` is open, and the management API of Bifrost stays closed.  The virtual key
  of the agent, not the path, limits which models and MCP tools the agent can use.
- On `auth.tswn.us`: `GET /.well-known/openid-configuration` and `GET /jwks.json`, and
  `POST /api/oidc/token` and `POST /api/oidc/revocation`.  The Webapp reads the discovery document
  and the signing keys, trades a code or a refresh token, and revokes a token at sign-out.  The
  sign-in pages and the rest of Authelia stay closed.  The name resolves to the same Traefik
  address as Bifrost.  cert-manager issues the CA again when a host joins its name constraints,
  but the proxy and the agent read the CA only at start.  After Argo CD syncs a new host, run
  `just egress-proxy-reissue hermes-agent`, which also restarts them.
- On `github.com`: `GET` `info/refs` and `POST` `git-upload-pack` under `/Cloeille/pstack/`,
  `/sdwilsh/hermes-pstack/`, and `/NousResearch/hermes-official-plugins/`.  These requests make a
  `git clone` and a `git fetch` of the pstack and `advanced-delegation` plugins.  Git sends no
  `.git` suffix here.
  Nothing allows `git-receive-pack`, so the agent cannot push.

## The path to Bifrost

`bifrost.tswn.us` resolves to the Traefik address `10.11.1.64`, which lies in `10.0.0.0/8`.  The
proxy denies that range, so `spec.upstream.allow` in `egressproxy.yml` removes this one address
from the deny list of this instance.  Each other address in the range stays denied.  The proxy
`Pod`s have the label `hogs.tswn.us/traefik-client` (`spec.upstream.traefik`), so the
`networkpolicy-allow-to-traefik` component lets them reach Traefik.  The proxy streams the
responses of Bifrost without a buffer.  A wait of 450 seconds with only heartbeat lines does not
close the connection.

## The Bifrost key of each agent

The proxy holds the Bifrost key of each agent, and the agent holds a placeholder,
`proxy-bifrost-<agent>`.  In each request to `bifrost.tswn.us` inside TLS, the proxy puts the key
in place of the placeholder in the `Authorization` header.  `spec.secrets` in `egressproxy.yml`
maps each placeholder to a `Secret` in the `egress-proxy` `Namespace`.  The proxy does not change
the body, so a placeholder in a tool argument reaches Bifrost as it is.  A plain `http://` request
also keeps the placeholder.

The placeholders are in this repository.  An agent can send the placeholder of another agent and
use the key of that agent.  An agent that must not do so needs its own instance.

To add an agent, add a `Secret` named `hermes-agent-<agent>-bifrost-secret` to `secrets` in
`group_vars/kairos_prod.yml`, with the key in `api-key`, and run the play.  Then add an entry to
`spec.secrets` and run `just generate-egress-proxy`.  The proxy `Pod`s do not start before the
`Secret` exists.  After a change to a key, restart the proxy `Deployment`, because a `Pod` reads
the key once.

## The allowlist is the boundary

The agent container and the `install-plugins` init container of the `HermesAgent` set
`HTTPS_PROXY` and trust the root CA of this instance.  The agent uses `SSL_CERT_FILE` and
`REQUESTS_CA_BUNDLE`, and `install-plugins` uses `GIT_SSL_CAINFO`.  The variables are a convenience
and not a control.  The `NetworkPolicy` selects `Pod`s, not containers, so the whole `Pod` can
reach the proxy.  A process in the agent container can use the proxy with certificate checks off.
A path that you add to the allowlist later also widens what the agent can reach.

## The allowed path leads into the agent

`sdwilsh/hermes-pstack` is a public fork of `Cloeille/pstack`.  `Cloeille/pstack` and
`NousResearch/hermes-official-plugins` are public repositories with forks.  GitHub can serve objects
of the whole fork network from `git-upload-pack`, and it serves `refs/pull/*`.  So any GitHub user
can put content where a compromised agent can fetch it.  The path is an inbound channel to the
agent.  It is not an outbound one, because nothing allows `git-receive-pack`.

## Update the plugin

The installs pin a commit of `sdwilsh/hermes-pstack` and a commit of
`NousResearch/hermes-official-plugins`.  A new commit needs only a new pin in the `HermesAgent`.
The allowlist does not change, because the paths name the repository and not a commit.

## DNS is closed

The agent has no DNS.  Its `Namespace` lacks the `networkpolicy-allow-to-coredns` component, so
no query leaves the `Pod`.  The agent reaches the proxy at the fixed `clusterIP`
`172.17.0.21` (`spec.service.clusterIP` in `egressproxy.yml`).  Do not change the address
while the agent uses it.  The proxy resolves `github.com` itself, so the `CONNECT` needs no name
lookup in the agent.

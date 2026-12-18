# hermes-agent

This overlay runs Hermes agents with the Hermes Agent Operator.  An agent has no path to the
internet.  It has one way out, an Iron Proxy instance.  The proxy carries the calls to the models
of Bifrost, through Traefik, and the install of one plugin.

## The agents

`patches/set_shared_agent_settings.yml` holds every setting that the agents share.  It targets
each `HermesAgent`, so all agents have the same access.  Its image, proxy, CA, init container,
labels, resources, storage, and model settings are there and nowhere else.

An agent file sets only `metadata.name`, `spec.hermes.workspace.dotEnv`, and
`spec.networking.ingress.hosts`.  A patch on a custom resource replaces a list and does not merge
it, so a list in an agent file would vanish, or would erase the shared one.  The patch starts with a
`test` for each field of the 0.12.0 `HermesAgentSpec` that changes what an agent runs, installs, or
reaches, such as `security`, `plugins`, `sidecars`, and `hermes.workspace.files`.  The last one
matters because the operator copies workspace files after it writes `config.yaml`, so a
`config.yaml` entry would overwrite the shared config.  The build fails when an agent file sets one
of them.  Two paths stay open on purpose: `spec.suspend`, because stopping one agent is a per-agent
choice, and `spec.hermes.workspace.dotEnv`.  After an operator upgrade, compare the `test`
operations with the CRD, and add one for each new field.  To give an agent something of its own,
take that path out of the shared patch and its `test`, and give the setting to each agent file.

`sdwilsh` is the first agent, named after its owner.  The operator names its `StatefulSet` and
`Service` `sdwilsh`, so its `Pod` is `sdwilsh-0`.  Its generated `Secret` is `sdwilsh-hermes`.

To add an agent:

1. Add a `HermesAgent` to `hermesagent.yml`, or to a new file in `resources`, with its own name,
   a `spec.hermes.workspace.dotEnv.secretRefs` entry for its own Secret, and its own API host
   under `spec.networking.ingress.hosts`.
2. Add that Secret to `secrets` in `group_vars/kairos_prod.yml`, named `<agent>-bifrost-secret`,
   with a new virtual key from Bifrost.  Each agent has its own key, so the key of one agent can
   change or end without the others.
3. Run `plays/k8s/prod.yml`, which creates the Secret and needs the vault password.  The `Pod`
   waits in `ContainerCreating` until the Secret exists.
4. After a change to a key, restart the `Pod`.  The operator writes `.env` only at start, so a new
   key takes effect after the restart.

## The network

The agent has one way out, the proxy, and the allowlist of the proxy is the boundary.  Each row
is one allowed path.  The `NetworkPolicy` of the `Namespace` drops all other traffic.

| Path | Egress side, in this `Namespace` | Ingress side |
| --- | --- | --- |
| Proxy tunnel, for Bifrost and the plugin repository | `networkpolicy-allow-to-egress-proxy` | The `hermes-agent` instance, in `egress-proxy/` |
| API, port `api-server` | Not needed | `networkpolicy-allow-from-traefik` |

The `HermesAgent` has no `spec.security.networkPolicy`.  A block there makes the operator add its
own rule for port 443 to any address, and that rule adds to ours.

A `NetworkPolicy` selects `Pod`s, not containers.  The whole `Pod`, and not only the agent
container, can reach the proxy.  A future entry in the allowlist widens the reach of the agent
too.  The proxy then goes on to Traefik, and only for the one address that its instance allows.

The `Pod` has no DNS.  CoreDNS recurses to public resolvers and nothing logs the queries, so DNS
would be a channel out and in.  The overlay does not have the `networkpolicy-allow-to-coredns`
component, and the `Pod` has the address of kube-dns in `resolv.conf` with no path to it.  The
agent uses one fixed address, the proxy `Service` (`172.17.0.21`), in `HTTPS_PROXY` and
`HTTP_PROXY`.  Do not change it while the agent uses it.  The operator has no `dnsPolicy`,
`dnsConfig`, or `hostAliases` field, so the `Pod` cannot lose the `resolv.conf` entry.  A client
that uses `HTTPS_PROXY` sends the host name in a `CONNECT` request, and the proxy resolves it.
`HTTP_PROXY` has the same address, so a plain `http://` request goes to the proxy, which refuses it
and logs it.  The request does not stall on DNS.  `NO_PROXY` names loopback, so a call to the agent
itself stays in the `Pod`.  No other call needs it.

## The models

`providers.bifrost.base_url` is `https://bifrost.tswn.us/v1`.  The agent reaches it through the
proxy, which resolves the name to Traefik, and Traefik routes `/v1` and `/mcp` to Bifrost.  The
allowlist holds `GET /v1/models` and `POST /v1/chat/completions`, the two calls that Hermes makes
to a custom provider, so the agent cannot reach `/mcp`.  The dashboard and the management API are
on `bifrost.hogs.tswn.us`, behind Authelia, and the allowlist has no rule for that host.  A chat
request cannot run Bifrost MCP tools.  `client.mcp_disable_auto_tool_inject` is `true` in
`kustomization/overlays/prod/bifrost/configmap/config.json`, no MCP client there sets
`tools_to_auto_execute`, and the allowlist has no rule for `POST /v1/mcp/tool/execute`.  The
virtual key decides which models the agent can use.

`HERMES_CUSTOM_BIFROST_API_KEY` is the virtual key of the agent.  It is in the Secret
`sdwilsh-bifrost-secret`, and the operator writes it to `/opt/data/.env` on the volume of the
agent.  The volume uses the `longhorn-encrypted` class, because the file holds the key in clear
text.  The proxy decrypts each request to check its path, so the key passes through the proxy
`Pod`s.

The agent container trusts the root CA of the proxy.  `SSL_CERT_FILE` adds it to the trust of the
HTTP clients of Hermes, and `REQUESTS_CA_BUNDLE` does the same for `requests`.  Both name
`/egress-proxy-ca/ca.crt`, which the `extraVolumeMounts` of the `HermesAgent` mount from the
`egress-proxy-ca` volume.  If the file is missing, Hermes ignores `SSL_CERT_FILE` without an
error, and each call to Bifrost fails with a certificate error.

`api_mode: chat_completions` pins the call path.  The allowlist permits `/chat/completions` and not
`/responses`, so a later image must not choose another path from the host name.

`stale_timeout_seconds: 900` stays, because the public name makes Hermes treat Bifrost as a cloud
endpoint, and a slow first token looks like a dead stream.  The proxy does not cut a stream.  A
wait of 450 seconds with only heartbeat lines went through it.

## The API

The gateway API server of the agent answers at `https://sdwilsh.hermes-api.hogs.tswn.us`.  A phone
app or a laptop client connects there.  The name resolves to Traefik.  The `Ingress` uses the
`websecure` entry point only, so the internet cannot reach it.  The `*.hermes-api.hogs.tswn.us`
certificate comes from the `traefik` overlay.

`spec.networking.ingress` makes the `Ingress`, and the operator points it at its own `Service`, on
port 8642.  Each agent file sets the host, and a file without `networking.ingress` fails the build
with a `missing path` error.  The shared patch sets the annotations, and the operator copies them
over as they are.  `spec.hermes.config.apiServer`, also in the shared patch, binds the server to all
interfaces, so Traefik can reach the `Pod`.  The `Namespace` and the `Pod` carry
`hogs.tswn.us/traefik-route`, and `patches/set_traefik_port.yml` opens only the `api-server` port to
Traefik.

`websecure` admits every `Pod`, the MAN VLAN, and the nodes, so the route needs its own limit.
`middleware.yml` holds an `ipAllowList` that admits only the HOME VLAN (`10.117.0.0/23`) and the
VPN (`10.117.2.0/24`).  The `Ingress` names it in `router.middlewares`.  The `Service` of Traefik
uses `externalTrafficPolicy: Local`, so Traefik sees the client address.  The route has no
forward-auth middleware.  After the allowlist, the only control is the API key.

A client sends the API key as `Authorization: Bearer <key>`.  The operator makes the key once, and
it keeps it across restarts.  The key is `API_SERVER_KEY` in the `Secret` `sdwilsh-hermes`:

```sh
kubectl -n hermes-agent get secret sdwilsh-hermes -o jsonpath='{.data.API_SERVER_KEY}' | base64 -d
```

The operator writes both keys, this one and the Bifrost key, to `/opt/data/.env` on the encrypted
volume of the agent, in clear text.

## The plugin

The `plugins` list of the `HermesAgent` cannot install the pstack plugin.  The operator gives that
step neither the CA of the proxy nor a way to mount it.  The `install-pstack` init container does
the install with the same image and user.  It sets `GIT_SSL_CAINFO` for git, and the agent container
sets `SSL_CERT_FILE` for Hermes.  Both use the same proxy and the same CA.

The container skips the network when `git rev-parse HEAD` equals `PSTACK_REV` and `git status
--porcelain --ignored` is empty.  A start with the proxy down therefore works after the first
install.  Any other state, such as a changed tracked file or an extra file, removes the plugin
directory and installs it again.  Python writes `__pycache__` directories when something imports
the plugin, and they are not part of the pin, so the container removes them before the check.  The
check lets a restart work with the proxy down.  It does not detect tampering, because the agent
owns the git state of the plugin.

The scanner of Hermes rates the plugin `caution`, and an install with no terminal refuses that
verdict without `--force`.  The install passes `--force`, and only the reviewed commit in
`PSTACK_REV` makes that safe.  To update the plugin, review the new commit, then change
`PSTACK_REV` to a commit of `sdwilsh/hermes-pstack`.  The allowlist does not change.

## Pod security

The `Namespace` enforces `baseline`.  The agent container starts as root, so that s6-overlay can
chown `/opt/data` and drop to the `hermes` user, and `restricted` refuses a root container.
`hostUsers: false` gives the `Pod` its own user namespace, so root in the container is not root
on the node.

With no `spec.security`, the operator runs the `Pod` as the `default` `ServiceAccount`, and it does
not set `automountServiceAccountToken` on the `Pod`.  `serviceaccount.yml` turns the token mount
off on that account, so the agent has no Kubernetes credential.

## Workarounds

The overlay works around these gaps.  Each line names the upstream fix.

- The `install-pstack` container exists because `spec.hermes.plugins` cannot go through a
  TLS-intercepting proxy.  Fix: a CA and proxy setting for install steps, or `extraVolumeMounts` on
  init containers.
- The `PSTACK_REV` check exists because the operator runs `hermes plugins install --force` at each
  start, so each restart needs the network.  Fix: skip the install when the pinned commit is there.
- There is no `spec.security.networkPolicy`, because any block there enables a rule that allows
  port 443 to any address.  Fix: an option for no default egress.
- `HERMES_DISABLE_LAZY_INSTALLS`, `security.allow_lazy_installs: false`, `updates.check: false`,
  and `plugins.auto_update_check_hours: 0` stop background calls to GitHub and the Hermes
  catalog.  Fix: one switch for offline use.

## Checks after a deploy

- The Secret of each agent exists, because the `Pod` stays in `ContainerCreating` without it.
- After a key change, the `Pod` has restarted, so `.env` has the new key.
- The `Pod` is Ready.
- A chat reply arrives through Bifrost.  The model list in `/model` shows `vllm/DeepSeek-V4.1-Flash`
  and `vllm/Qwen3.8-27B-Q8_K_XL`.
- The logs of the `hermes-agent-iron-proxy-deployment` `Pod`s in `egress-proxy` show
  `bifrost.tswn.us` requests, and none of them has `"action":"reject"`.
- `hermes plugins list` shows `pstack` as enabled.
- In the agent container, `getent hosts example.com` fails.
- In the agent container, `curl --cacert /egress-proxy-ca/ca.crt -x http://172.17.0.21:8080
  https://bifrost.tswn.us/` returns 403.  This is the proxy, and the management API is closed.
- In the agent container, `curl --cacert /egress-proxy-ca/ca.crt -x http://172.17.0.21:8080
  'https://github.com/sdwilsh/ansible-playbooks/info/refs?service=git-upload-pack'` returns 403.
- In the agent container, the same `curl` with `https://example.com` fails.
- In the agent container, `curl -x http://172.17.0.21:8080 http://example.com` fails at once, and
  the proxy log shows the request.
- In the agent container, `/var/run/secrets/kubernetes.io/serviceaccount` does not exist.
- `curl https://sdwilsh.hermes-api.hogs.tswn.us/health` answers from the HOME VLAN and from the VPN.
- A `curl` to `https://sdwilsh.hermes-api.hogs.tswn.us/health` from a `Pod` in another `Namespace`
  returns 403, because the allowlist refuses it.
- `curl -H "Authorization: Bearer <key>" https://sdwilsh.hermes-api.hogs.tswn.us/v1/models` answers,
  and the same request without the header answers 401.

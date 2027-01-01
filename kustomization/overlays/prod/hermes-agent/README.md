# hermes-agent

This overlay runs Hermes agents with the Hermes Agent Operator.  An agent has no path to the
internet.  It has one way out, an Iron Proxy instance.  The proxy carries the calls to the models
and the MCP tools of Bifrost, through Traefik, the sign-in checks of the Webapp at Authelia, and the
install of one plugin.

## The agents

`patches/set_shared_agent_settings.yml` holds every setting that the agents share.  It targets
each `HermesAgent`, so all agents have the same access.  Its image, proxy, CA, init container,
labels, resources, storage, model, and MCP settings are there and nowhere else.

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

1. Make a new virtual key in Bifrost, and give it the models and the MCP servers that the agent
   can use.  Each agent has its own key, so the key of one agent can change or end without the
   others.
2. Give the key to the egress proxy, as "The Bifrost key of each agent" in
   `../egress-proxy/hermes-agent/README.md` tells.  Merge that change first.
3. In `kustomization.yml`, add a ConfigMap `<agent>-bifrost-configmap` to `configMapGenerator`,
   with `HERMES_CUSTOM_BIFROST_API_KEY=proxy-bifrost-<agent>`.
4. Add a `HermesAgent` to `hermesagent.yml`, or to a new file in `resources`, with its own name,
   a `spec.hermes.workspace.dotEnv.configMapRefs` entry for that ConfigMap, and its own API host
   under `spec.networking.ingress.hosts`.

## The network

The agent has one way out, the proxy, and the allowlist of the proxy is the boundary.  Each row
is one allowed path.  The `NetworkPolicy` of the `Namespace` drops all other traffic.

| Path | Egress side, in this `Namespace` | Ingress side |
| --- | --- | --- |
| Proxy tunnel, for Bifrost, Authelia, and the plugin repository | `networkpolicy-allow-to-egress-proxy` | The `hermes-agent` instance, in `egress-proxy/` |
| API, port `api-server` | Not needed | `networkpolicy-allow-from-traefik` |
| Webapp, port `webapp` | Not needed | `networkpolicy-allow-from-traefik` |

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
proxy, which resolves the name to Traefik, and Traefik routes `/v1` and `/mcp` to Bifrost.  Under
`/v1`, the allowlist holds `GET /v1/models` and `POST /v1/chat/completions`, the two calls that
Hermes makes to a custom provider, and the voice calls in "Voice".  The dashboard and the
management API are on `bifrost.hogs.tswn.us`, behind Authelia, and the allowlist has no rule for
that host.  The virtual key decides which models the agent can use.

`HERMES_CUSTOM_BIFROST_API_KEY` is the placeholder `proxy-bifrost-sdwilsh`, and not the virtual
key of the agent.  It is in the ConfigMap `sdwilsh-bifrost-configmap`, and the operator writes it to
`/opt/data/.env` on the volume of the agent.  The egress proxy holds the key, and it puts the key in
place of the placeholder in the `Authorization` header of each request to `bifrost.tswn.us`.  So
the terminal of the agent can read `.env`, and a steered agent can send out only the placeholder.
`../egress-proxy/hermes-agent/README.md` tells how the swap works.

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

## Voice

`stt` and `tts` send voice to Bifrost, with the same placeholder key as the model calls.  Speech
to text is `localASR/Qwen3-ASR-1.7B`, and speech is `localTTS/Qwen3-TTS-12Hz-1.7B-CustomVoice`.
Both are custom providers in Bifrost.  The `npu-tts` server in `local-llm` lists its voices at
`GET /v1/audio/voices`.  That path is not on the allowlist, so ask the server from inside the
cluster.

The Webapp and Ares play replies through `/api/audio/speak-stream`, which asks for `pcm`.  The
TTS server returns only `wav` and `pcm`.  So `/api/audio/speak`, which asks for `mp3`, fails.
When `speak-stream` gives no audio, the Webapp falls back to `/api/audio/speak`, and that fails
too.  The `text_to_speech` tool asks for `mp3` or `opus` by default.

`voice.streaming_stt` is `"on"`, so Voice Chat and dictation show text while you speak.  Hermes
opens a WebSocket to `/v1/realtime` on Bifrost with `stt.openai.streaming_model`.  Bifrost routes
realtime only to a provider of the OpenAI type, such as `localASR`, and it needs a key on that
provider to open the socket.  `localASR` has a placeholder key, which the `npu-asr` server does
not check.  `voice.voice_chat_mode` is `chained`.  With `auto`, a later OpenAI key or Nous sign-in
would start a live voice session at a host that the proxy refuses.

## The MCP tools

`mcp_servers.bifrost` connects the agent to `https://bifrost.tswn.us/mcp`, the MCP gateway of
Bifrost.  The agent sends its virtual key in the `Authorization` header, as
`Bearer ${HERMES_CUSTOM_BIFROST_API_KEY}`.  Hermes expands the variable from `.env`.  The MCP client
of Hermes uses the same `HTTPS_PROXY` and `SSL_CERT_FILE` as the model calls.

The virtual key decides which MCP servers and tools the agent gets.  This overlay sets no limit of
its own, so a change in Bifrost changes the tools of the agent at once.  With code mode, the agent
sees `listToolFiles`, `readToolFile`, `getToolDocs`, and `executeToolCode`.  `executeToolCode` can
call each tool of each code-mode server that the key reaches, and some of these tools change
things.  Anyone who can talk to the agent, and any page or file that the agent reads, can steer it
to those tools.  To limit the agent, limit its key in Bifrost.

A server with `per_user_headers` or `per_user_oauth` in
`kustomization/overlays/prod/bifrost/configmap/config.json` needs a credential for each key.  The
first call of one of its tools under a new key returns a link.  The owner of the key opens the link
and gives the credential.

An MCP session sends its messages by `POST /mcp`, keeps a `GET /mcp` stream open for messages from
Bifrost, and ends with `DELETE /mcp`.  The allowlist holds these three requests and nothing under
`/mcp/`.  `skip_preflight: true` turns off a check that Hermes makes before it connects.  The check
sends `HEAD /mcp`, which the proxy refuses, and then waits 5 seconds on a `GET` stream.

Tools run only when the agent calls them through `/mcp`.  `client.mcp_disable_auto_tool_inject` is
`true` in the Bifrost config, and no MCP client there sets `tools_to_auto_execute`.  So Bifrost
does not add tools to a chat request, and it does not run them for one.  The allowlist has no rule
for `POST /v1/mcp/tool/execute`.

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

The operator writes this key to `/opt/data/.env` on the encrypted volume of the agent, in clear
text.

## The Webapp

The Webapp of the agent answers at `https://sdwilsh.hermes.hogs.tswn.us`.  The Ares phone app
connects there.  The name resolves to Traefik, and the `*.hermes.hogs.tswn.us` certificate comes
from the `traefik` overlay.  The `Ingress` has a second host for port 9120, and it shares the
annotations of the API host, so the same `ipAllowList` admits only the HOME VLAN and the VPN.
`spec.hermes.ports` and `spec.networking.service.ports`, both in the shared patch, add the `webapp`
port to the container and the `Service`.  `patches/set_traefik_port.yml` opens it to Traefik by
name.  Each `Pod` has one number for the name, so kube-router keeps one ipset for it.

Sign-in goes through Authelia and needs no password in the agent:

1. The app opens the Webapp, which sends it to `https://auth.tswn.us`.  The Authelia client
   `hermes-sdwilsh` is public and uses PKCE.  The agent has no client secret.
2. Authelia checks the `hermes-sdwilsh` authorization policy.  Only members of the
   `HermesSdwilshUsers` group pass, and each needs two-factor.  Other users are refused.
3. The browser returns to `/auth/callback` with a code.  The Webapp trades it for tokens through
   the egress proxy, which allows `GET /.well-known/openid-configuration` and `/jwks.json`, and
   `POST /api/oidc/token` and `/api/oidc/revocation` at `auth.tswn.us`.  Nothing else of Authelia
   is open to the agent.
4. The access and ID tokens last one hour.  The refresh token lasts seven days, which is the
   `phone` lifespan in the Authelia config.

Hermes makes every user who signs in the owner of the agent.  It does no user check of its own.
The Authelia policy is the only guard, so the group must hold only the owner.
`dashboard.trusted_proxies` is the pod range `172.16.0.0/16`, so Hermes trusts the forwarded
headers of Traefik.  A restart of the `Pod` loses the settings that a user changes in the app,
because the operator writes `config.yaml` again at each start.

`HERMES_WEBAPP_CLIENT_ID` and `HERMES_WEBAPP_PUBLIC_URL` are in the ConfigMap
`sdwilsh-webapp-configmap`.  The operator writes them to `.env` at each start, and Hermes expands
`${HERMES_WEBAPP_CLIENT_ID}` and `${HERMES_WEBAPP_PUBLIC_URL}` in the shared config from it.  A
change to the ConfigMap takes effect after a restart of the `Pod`.

Each agent needs its own Authelia client, authorization policy, and group, so a user of one agent
cannot sign in to another.  The `claims_policies` entry and the `phone` lifespan are shared.  The
`HermesSdwilshUsers` group must exist in the user directory, with the owner in it, before sign-in
works.  A sign-in with no group membership gets an Authelia refusal.

To add a Webapp for another agent:

1. In the user directory, create the group `Hermes<Agent>Users` and add the owner.
2. In `auth/configmap/authelia/config.yml`, add an `authorization_policies` entry for
   `hermes-<agent>` with the group, and a client with the `client_id` `hermes-<agent>`, the same
   `claims_policy` and `lifespan`, and the redirect
   `https://<agent>.hermes.hogs.tswn.us/auth/callback`.
3. In `dns/configmap/blocky/config.yml`, add the CNAME of `<agent>.hermes.hogs`.
4. In `egress-proxy/hermes-agent/egressproxy.yml`, nothing changes.  The `auth.tswn.us` rules are
   shared.
5. In `kustomization.yml`, add a ConfigMap to `configMapGenerator` with `HERMES_WEBAPP_CLIENT_ID`
   and `HERMES_WEBAPP_PUBLIC_URL`.  In the agent file, name it in `dotEnv.configMapRefs`, and add a
   host for port 9120.

## What the agent knows

The agent cannot tell that it has no internet, and a refused request alerts the operator.  The
shared patch gives it files through `spec.hermes.workspace.files`.  The agent works in
`/opt/data`, and Hermes injects `.hermes.md` from there into every session.  It says that the `Pod`
has no network and sends the agent to the `bifrost-mcp` skill.  The skill names the Bifrost servers
and the code-mode traps, such as Starlark in place of Python.  Keep both short, because they cost
prompt space at every turn.  Bifrost code mode is the only way out, so its tools must always be in
the prompt.  `tools.tool_search.enabled: "off"` does that.  With it on, Hermes hides the MCP tools
behind `tool_search`, and the agent did not find `executeToolCode`.

The patch also ships the `cluster-alarms` skill.  It holds the facts that an alarm check needs: the
Grafana datasource uids, the place of the rule files, and what the `kubernetes` server can read.
Update it when one of those changes, such as the RBAC in `../kubernetes-mcp/rbac.yml`.  The operator
copies the files over the old ones at each start, so an edit by the agent lasts only until the next
restart.  `hermes curator lock <skill>` stops the agent and the curator from changing a skill.  The
lock is in `skills/.usage.json` on the volume, so run it once for each shipped skill of a new agent.

`skills.disabled` and `agent.disabled_toolsets` turn off what cannot work without a network, a
desktop, or an account.  The bundled `blocked-page-recovery` skill is in that list, because it
sends the agent to mirrors and archives.  A new bundled skill shows up in the prompt until it is
added to the list.

Compression runs on `vllm/DeepSeek-V4.1-Flash`.  A session of 268K tokens overran the Qwen model
and aborted after 600 seconds.  The Qwen `context_length` is the `--context` of its server in
`local-llm/group-a`.

## The plugins

The `plugins` list of the `HermesAgent` cannot install a plugin.  The operator gives that step
neither the CA of the proxy nor a way to mount it.  The `install-plugins` init container does the
installs with the same image and user.  It sets `GIT_SSL_CAINFO` for git, and the agent container
sets `SSL_CERT_FILE` for Hermes.  Both use the same proxy and the same CA.  It installs two
plugins, and `plugins.enabled` in the config lists both.

**pstack.**  The container skips the network when `git rev-parse HEAD` equals `PSTACK_REV` and
`git status --porcelain --ignored` is empty.  A start with the proxy down therefore works after
the first install.  Any other state, such as a changed tracked file or an extra file, removes the
plugin directory and installs it again.  Python writes `__pycache__` directories when something
imports the plugin, and they are not part of the pin, so the container removes them before the
check.  The check lets a restart work with the proxy down.  It does not detect tampering, because
the agent owns the git state of the plugin.

The scanner of Hermes rates the plugin `caution`, and an install with no terminal refuses that
verdict without `--force`.  The install passes `--force`, and only the reviewed commit in
`PSTACK_REV` makes that safe.  To update the plugin, review the new commit, then change
`PSTACK_REV` to a commit of `Cloeille/pstack`.  The allowlist does not change.  The install names
the URL and not the catalog entry, because the catalog in the image pins an older commit.  Hermes
still links the install to the catalog entry `pstack`, so `hermes plugins update pstack` would move
it to that older commit.  It refuses today only because the live catalog is out of reach.  Change
`PSTACK_REV` instead.  After an image bump, check that `plugin-catalog/removed.yaml` does not list
pstack.

**advanced-delegation.**  This is the official plugin of Nous Research from
`NousResearch/hermes-official-plugins`.  The install uses the catalog name, which the image
resolves to that repository and the `advanced-delegation` directory, and `--ref` sets the commit
from `ADVANCED_DELEGATION_REV`.  A subdirectory install has no `.git`, so the container skips the
network when `plugin.yaml` exists and `plugins/.install-metadata.json` records that commit as the
`revision` of the plugin.  That record is the one Hermes keeps.  The check does not detect a
changed or extra file in the plugin.  The scanner accepts the plugin without `--force`.  To update
it, read `plugin-catalog/advanced-delegation.yaml` in the new image, or review a newer commit of
`NousResearch/hermes-official-plugins`.  Then change `ADVANCED_DELEGATION_REV`.  The allowlist does
not change.  After an image bump, check that the catalog still has the name, that its
`requires_hermes` fits the image, and that `plugin-catalog/removed.yaml` does not list it.  The
live catalog, with newer removals, is out of reach.

### Model routes

`delegation.backend: model_map` gives `delegate_task` an `option` for each subagent.  The enum is
the `name` of each route in `delegation.backends.model_map.options`, and the model reads the
`description`.  It never sees the provider or the model.  A task with no `option` runs on
`default`, which is `deepseek`.  Routes cover each chat model that the key of the agent reaches
(`vllm/*`).  `Clef-2`, the ASR model, and the embedding model are not chat models.  A new chat
model on Bifrost needs a route and a `context_length` under `providers.bifrost.models`.

The number of `--sessions` of a server is how many tasks it runs at once, and gufo queues the rest.
`delegation.max_concurrent_children` stays at the default of 10.  It is one cap for all routes,
and the plugin cannot limit a single route.  A queued request gets no token, and after
`stale_timeout_seconds` Hermes drops it and sends it again.  So each description tells the model
how many tasks to send at a time.  The `qwen-27b` route shares its server with every helper task in
`auxiliary`, such as approvals, so its description sends the model to another route.

The bundled `model-routing` skill reads the order of `options` as weakest to strongest, so the
list is in that order and not by name.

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

- The `install-plugins` container exists because `spec.hermes.plugins` cannot go through a
  TLS-intercepting proxy.  Fix: a CA and proxy setting for install steps, or `extraVolumeMounts` on
  init containers.
- The `PSTACK_REV` and `ADVANCED_DELEGATION_REV` checks exist because the operator runs
  `hermes plugins install --force` at each start, so each restart needs the network.  Fix: skip
  the install when the pinned commit is there.
- There is no `spec.security.networkPolicy`, because any block there enables a rule that allows
  port 443 to any address.  Fix: an option for no default egress.
- `HERMES_DISABLE_LAZY_INSTALLS`, `security.allow_lazy_installs: false`, `updates.check: false`,
  and `plugins.auto_update_check_hours: 0` stop background calls to GitHub and the Hermes
  catalog.  Fix: one switch for offline use.
- The Webapp calls `hermes-assets.nousresearch.com` and `hermes-agent.nousresearch.com` for the
  plugin catalog and the skills index, and it calls GitHub, `skills.sh`, `clawhub.ai`,
  `chat-agents.lobehub.com`, and `browse.sh` for skills search.  Hermes has no setting for them, so
  `NO_PROXY` names the hosts.  The call then fails on the missing DNS after 5 seconds and the proxy
  sees nothing.  Each plugin install also reads the catalog, so `install-plugins` sets `NO_PROXY`
  for the two Nous hosts.  The install then uses the catalog in the image.  Fix: a setting for the
  live catalog and the hub sources.
- The `/model` page calls `models.dev`.  `models_dev.url` points at a closed loopback port, which
  `NO_PROXY` keeps off the proxy.  Fix: a setting that turns the registry off.

## Secrets that leave the play

`plays/k8s/prod.yml` creates and updates each `Secret` in `secrets`, and it never deletes one.  When
an entry leaves `secrets`, delete its `Secret` by hand after no `Pod` uses it:

```sh
kubectl -n <namespace> delete secret <name>
```

## Checks after a deploy

- The ConfigMaps of each agent exist, because the `Pod` stays in `ContainerCreating` without them.
- In the agent container, `grep -c proxy-bifrost- /opt/data/.env` gives 1.
- After a key change, the proxy `Pod`s have restarted, so they hold the new key.
- The `Pod` is Ready.
- After the proxy `Pod`s have restarted with the voice paths, a voice message in the Webapp turns
  into text, and a spoken reply plays.  A voice request to an old proxy `Pod` is refused.
- A chat reply arrives through Bifrost.  The model list in `/model` shows `vllm/DeepSeek-V4.1-Flash`
  and `vllm/Qwen3.8-27B-Q8_K_XL`.
- The logs of the `hermes-agent-iron-proxy-deployment` `Pod`s in `egress-proxy` show
  `bifrost.tswn.us` requests, and none of them has `"action":"reject"`.
- In the agent container, `hermes mcp test bifrost` connects and lists `listToolFiles`,
  `readToolFile`, `getToolDocs`, and `executeToolCode`.
- `hermes plugins list` shows `pstack` as enabled.
- The prompt of a new session holds the `.hermes.md` text, lists `bifrost-mcp` and `cluster-alarms`
  as skills, and has the `mcp__bifrost__executeToolCode` tool.
- `hermes curator status` shows `bifrost-mcp` and `cluster-alarms` as locked.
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
- The group `HermesSdwilshUsers` exists, and only the owner is in it.
- `curl https://sdwilsh.hermes.hogs.tswn.us/` answers from the HOME VLAN and from the VPN, and
  fails from a `Pod` in another `Namespace`.
- In the browser, the Webapp sends a signed-out visitor to `auth.tswn.us`.  A user outside the group
  is refused there, and the owner returns to the Webapp after two-factor.
- The logs of the `hermes-agent-iron-proxy-deployment` `Pod`s show `auth.tswn.us` requests to
  `/api/oidc/token`, and none has `"action":"reject"`.  If the exchange fails with a certificate
  error, run `just egress-proxy-reissue hermes-agent`.  The proxy and the agent read the CA of the
  instance only at start, and the CA must cover `auth.tswn.us`.
- In the agent container, `grep HERMES_WEBAPP /opt/data/.env` shows both values.

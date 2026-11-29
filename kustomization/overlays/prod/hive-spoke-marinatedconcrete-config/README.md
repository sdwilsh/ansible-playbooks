# hive-spoke-marinatedconcrete-config

Runs a [Hive](https://github.com/hivecommons/hive) spoke for the GitHub repository
`marinatedconcrete/config`.  The spoke runs the agents.  It sends heartbeats to the hub in
`../hive-hub` at `https://hive.tswn.us`.  It serves its dashboard at
`https://marinatedconcrete-hive.tswn.us`.

The hub sends users to the `dashboard_url` that the spoke reports in its heartbeat, which
`hive.yaml` sets under `hub.dashboard_url`.  The hub also sends login redirects back to that
host, because the host is in its registry.  The host is not under `HIVE_HUB_SPOKE_DOMAIN`.  Cloudflare
proxies the host, and its certificate covers only one label under `tswn.us`, so the host cannot
be `marinatedconcrete.hive.tswn.us`.

Traefik serves the host with the `*.tswn.us` wildcard certificate.  The dashboard has no URL
path prefix setting.  Its page, scripts and API calls all use absolute paths, so it lives at the
root of that host, not under a path such as `/config`.

## Why the namespace enforces `privileged`

The spoke cannot run under the `restricted` or the `baseline` Pod Security level.  The container
starts as root.  The entrypoint installs an `iptables` rule that sends all outbound `:443` traffic
through the hive's checking proxy, so an agent cannot reach GitHub around it.  Then it drops to
the `dev` user, and starts each agent under its own uid through a setuid `su-exec`.  The
`StatefulSet` adds only the capabilities that upstream proves it needs
(`src/deploy/k8s/deployment.yaml` and `src/deploy/test_manifest_caps_runtime.sh`), and drops
everything else.

These fields break `restricted`:

- `runAsNonRoot` is not set.  The entrypoint must start as uid 0.
- `allowPrivilegeEscalation: true`.  With `false`, the kernel sets `no_new_privs` and the setuid
  `su-exec` stops working, so no agent can start.
- `capabilities.add` holds `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `FSETID`, `NET_ADMIN`, `SETGID`,
  `SETPCAP` and `SETUID`.  `restricted` allows only `NET_BIND_SERVICE`.

`baseline` allows every capability in that list except `NET_ADMIN`.  The proxy rule needs
`NET_ADMIN`, so the namespace enforces `privileged` and warns at `restricted`.  The `Pod` is the
only workload in the namespace.  It has no service account token, and no RBAC, so it cannot create
other pods there.

## Why the pod runs under Kata

The `StatefulSet` sets `runtimeClassName: kata-qemu-runtime-rs`.  The pod runs as root with
`NET_ADMIN` and a setuid helper, and it runs LLM agents.  Under Kata those privileges apply to a
throwaway guest kernel, not to the node's kernel.  The guest kernel in the pinned Kata release
(4.4.0) builds in `nf_tables`, `xt_mark`, `xt_owner` and `xt_REDIRECT`, so the proxy rule does not
depend on modules on the node.

`hostUsers: false` is the fallback, not an addition.  The Kata nodes report `userNamespaces: false`,
so the kubelet refuses a pod that asks for both.  Delete `runtimeClassName` and add
`hostUsers: false` to use it.

Costs of Kata:

- The pod reserves 250m CPU and 768Mi memory more than it requests, for the VM.  The `RuntimeClass`
  sets the overhead.  The guest gets the memory limit (3Gi) plus 32Mi.  The host cgroup holds the
  guest memory, `virtiofsd` and its kernel slab, so a limit that is too small for the overhead
  makes the host kernel kill `qemu`.  At 2Gi, the container itself hit its limit and the kernel in
  the guest killed it.
- The guest does not enforce `seccompProfile: RuntimeDefault`.
- Kata runs only on `node01`, `worker01`, `worker02` and `worker03`.

Nobody has run this pod on the cluster yet.  Before the first deploy, run a probe pod on
`kata-qemu-runtime-rs` that installs the proxy rule, runs `su-exec` and chowns a file on a
`longhorn-encrypted` volume.  Check that the hive log shows the proxy rule installed, and that
agents can start.

To run under `baseline` instead, remove `NET_ADMIN`, set `HIVE_PROXY_ADVISORY_OK=true`, and use
`pod-security-enforce-baseline`.  Agents can then bypass the proxy.  Upstream calls this mode
advisory-only.

## How sign-in works

The spoke does not use Authelia forward-auth.  A user signs in to the hub, and opens the hive from
the hub.  The hub sends the browser to
`https://marinatedconcrete-hive.tswn.us/sso?token=...`.  The spoke checks the token with
`HIVE_SSO_PUBLIC_KEY`, then checks the user against
`HIVE_AUTHORIZED_USERS`, and sets its own `hive_session` cookie.  Without an entry in
`HIVE_AUTHORIZED_USERS`, the spoke refuses the user even with a valid hub token.  The `StatefulSet`
reads `HIVE_AUTHORIZED_USERS` without `optional`, so the `Pod` does not start without it.  With an
empty list and no dashboard token, the dashboard would be open to anyone.

The hub's `auth-check` proxy mode is not available.  It reads each spoke's dashboard token with
`kubectl` from a `hive-hosted-<id>` namespace, and the hub has no Kubernetes access.

## Where the internet traffic goes

The `Pod` has no route to the internet.  It reaches CoreDNS, Traefik and the Iron Proxy instance
`hive-spoke-marinatedconcrete-config` (see `../egress-proxy/hive-spoke-marinatedconcrete-config/`).
The hive process reads `HTTPS_PROXY`.  It sends its GitHub calls, its in-process git and the tunnel
of each agent through the proxy.  `NO_PROXY` keeps `tswn.us` (the hub, Bifrost and the dashboard
host) on Traefik.

The proxy signs a certificate for each host with its own CA.  An init container copies the system
CA files and adds the root of that CA, so Go, git, curl, Node and `claude` trust it.  The
read-only mount keeps `update-ca-certificates` from writing a bundle without the proxy CA.

The proxy instance runs in warn mode until the allowlist is complete.  Its README tells how to
read the log.

## Deploy

1. Create a GitHub App for `marinatedconcrete`, as `src/docs/github-app-setup.md` in the hive
   repository describes.  Install it on `marinatedconcrete/config` only.  The App is
   `site-super`.  Give it Metadata, Checks and Actions read-only, Contents, Issues and Pull
   requests read and write, Administration read-only, and the organization permission Members
   read-only.  Leave out Commit statuses write, because the repository does not run Prow.  Leave
   out Workflows and Dependabot alerts until an agent needs them.  `hive.yaml` sets
   `governor.ci.auto_approve_workflows: false`, so the App needs no Actions write.
2. `configmap/hive/hive.yaml` already holds the App id (`5895824`) and the slug (`site-super`).
3. In `group_vars/kairos_prod.yml`, fill in the `hive-spoke-marinatedconcrete-config-secret` entry:
   - Set `HIVE_AUTHORIZED_USERS` to `custom:<your Authelia sub>:owner`.  Use the same `sub` as
     `HIVE_HUB_ADMINS` on the hub.  To let more people in, add `custom:<sub>:<role>` entries,
     separated by commas.  The role is `owner`, `read-write` or `read`.
   - Add the App private key as `gh-app-key.pem`, vaulted with
     `ansible-vault encrypt_string --stdin-name gh-app-key.pem`.
   - Set the six derived hub keys: `HIVE_CUSTOMER_MATCH_KEY`, `HIVE_HEARTBEAT_KEY`,
     `HIVE_INVITE_KEY`, `HIVE_TERMINAL_KEY`, `HIVE_SESSION_PUBLIC_KEY` and `HIVE_SSO_PUBLIC_KEY`.
     Run `just hive-spoke-keys marinatedconcrete`.  It reads the master from the hub `Pod`,
     vaults the four secret values, and prints YAML to paste into the entry.  The spoke holds no
     master secret.  Until the six are set, the `Pod` does not start.
4. Run `plays/k8s/prod.yml` to create the `Secret`.
5. Publish `marinatedconcrete-hive.tswn.us` in public DNS, the same way as `hive.tswn.us`.  The
   Blocky record in `../dns` covers only the home network.
6. Merge, and let Argo CD sync the `hive-spoke-marinatedconcrete-config` application.
7. Sign in to the hub, and open `https://hive.tswn.us/api/saas/hives/marinatedconcrete/open`.  The
   spoke registers itself with its first heartbeat.  The hub's hive list links a self-registered
   spoke to its dashboard directly, which skips the SSO handoff.  `dashboard.github_sign_in` is
   `false`, so a direct visit shows a link to the hub's open URL, not the GitHub sign-in.
8. Set the backend and the model of each agent in the dashboard.  `hive.yaml` has no `agents`
   block, so the dashboard overlay on the `/data` volume holds them.  The overlay holds a full
   copy of the settings, and it wins over this file for each key it holds.  To change such a key
   after the first boot, change it in the dashboard.

## Cookie scope on the hub

The spoke does not need the hub's `hive_hub_user` cookie to sign people in.  Without an override,
the hub scopes that cookie to `tswn.us`, so the browser sends it to every service on `tswn.us`.
The hub sets `HIVE_HUB_SESSION_COOKIE_DOMAIN=hive.tswn.us`, which narrows the scope
(hivecommons/hive#19581, in v5.359.0).  Keep `HIVE_HUB_SPOKE_DOMAIN` equal to it, or under it.
Both are `hive.tswn.us`.

## Known gaps

- Nothing here proves that the proxy rule, `su-exec` and the volume ownership work inside the
  Kata guest.  If the proxy rule fails, the container exits with code 77 and names the missing
  module.
- Every derived key depends only on the master of the hub and the hive ID.  A new master changes
  the keys of every spoke at once, and the heartbeats fail with 401 until the new values are in
  the `Secret` and the `Pod` restarts.  Set `HIVE_HEARTBEAT_KEY_PREVIOUS` to the old heartbeat key
  for that restart, or the keystore cannot open the secrets that it sealed under the old key.
- Agents run inside the spoke `Pod`.  `sandbox.runtime: job` is off.  It needs an agent image, a
  `ReadWriteMany` workspace claim, and a `Role` that can create `Job`s.
- Upgrades come from the image pin in `kustomization.yml`.  `hub.auto_upgrade` is `false`.

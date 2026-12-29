# hive-spoke-marinatedconcrete-private

Runs a [Hive](https://github.com/hivecommons/hive) spoke for two private repositories of the
`marinatedconcrete` organization on `https://code.tswn.us`.  `hive.yaml` names them.  The spoke
has no GitHub App and no GitHub token.  It sends heartbeats to the hub in `../hive-hub` at
`https://hive.tswn.us`.  It serves its dashboard at `https://marinatedconcrete-private-hive.tswn.us`.

The pod, the namespace and the Kata runtime work as in `../hive-spoke-marinatedconcrete-config`.
Read that README for the reasons.  Only the differences are here.

## Why the spoke has no master secret

The first spoke holds the master `HIVE_HUB_SECRET` of the hub.  With the master, a spoke can
derive the keys of every other spoke, mint SSO tokens for any hive, and mint the hub session
cookie of any user.  This spoke holds private code, so it holds only the six values that the hub
derives for its own hive ID:

- `HIVE_HEARTBEAT_KEY` signs the heartbeat.  The hub accepts it only for this ID.  The keystore
  also uses it to encrypt the secrets that the dashboard stores in `/data`.
- `HIVE_TERMINAL_KEY` and `HIVE_INVITE_KEY` sign terminal assertions and invites.  Only this spoke
  uses them.
- `HIVE_CUSTOMER_MATCH_KEY` salts the hashes of the Customers import.
- `HIVE_SSO_PUBLIC_KEY` verifies the SSO token that the hub sends.  `HIVE_SESSION_PUBLIC_KEY`
  verifies the hub session cookie.  Both are public keys, so the spoke can verify but not mint.

The hub derives all six from its master and the hive ID.  The hub needs no change.

## How the spoke reaches Forgejo

`hive.yaml` sets `project.forge: forgejo` and `forgejo.forgejo_url: https://code.tswn.us`.
The URL must use `https`, because Hive refuses to clone or push over plain `http`.  Do not
point it at the in-cluster `forgejo` service.  The `forgejo` namespace admits only Traefik.

Inside the cluster, `code.tswn.us` resolves to the Traefik address.  The `traefik-client`
label on the `Pod` lets it reach that address through `networkpolicy-allow-to-traefik`.
Authelia bypasses `code.tswn.us` except for `/user/login`, so calls with a token pass.

Hive polls Forgejo.  It has no Forgejo webhook receiver, so do not create a webhook, and the
`Pod` has no `GITHUB_WEBHOOK_SECRET`.

## What the spoke can do

`hive.yaml` seeds ACMM level 4, the level that the dashboard runs.  The level pack sets the
mode of each agent, and the dashboard can change it.  Since v5.371.0, Hive serves push-branch
requests for a hive that has only Forgejo repositories, so an agent that may open pull requests
can ask Hive to push a branch (hivecommons/hive#19916).  Hive also creates a missing label and
applies it, so a pull request opens with its `ready-for-review` hold (hivecommons/hive#19910).
The release notes and the Forgejo page of the Hive docs say this.  Nobody has run it against
these repositories.

Hive removes `FORGEJO_TOKEN` from agent sessions, and its proxy adds no credential for a Forgejo
host.  Both repositories are private, so check that an agent in the `Pod` can clone them before
you count on code work.  If it cannot, the agents work from issue and pull request text.

`sandbox.runtime: job` is off.  It needs an agent image, a `ReadWriteMany` workspace claim and
a `Role` that can create `Job`s, and nobody has tested it on Forgejo.

Hive does not merge below level 6.  Merge in the Forgejo UI.

## Create the identity on Forgejo

Registration on Forgejo is external only, so create the user from the command line.

1. Create a local user for Hive, for example `hive`, with `forgejo admin user create`.
2. Add the user to a team that has write access to both repositories.  For repo admin, which
   close-on-merge for pull requests from people and automerge need (hivecommons/hive#19914),
   use an admin team.
3. Create a personal access token for the user with the scopes `write:repository`,
   `write:issue` and `read:user`.  Hive makes no organization calls, so it does not need
   `read:organization`.  A token limited to the two repositories cannot have `read:user`, and
   Hive needs `read:user` to find its own user.
4. Labels need no setup.  Hive creates the labels that it uses (`decision-needed`, `hold`,
   `needs-human` and `ready-for-review`) in each repository when it first applies them.

## Give git a short-lived token for each tier

The spoke signs a one-hour token for each clone and push, and serves the key list that Forgejo
needs to check it.  `hive.yaml` sets `issuer` to the dashboard origin and `serve_key_list` to
`true`.  The ingress passes `/.well-known/openid-configuration` and `/jwks.json` with no login.
The spoke must run before you create the integrations, because Forgejo fetches the key list
when it saves each one.

1. Make the signing key, and vault it as the `forgejo-jwt.pem` entry of the spoke secret:
   `openssl genrsa 2048 | ansible-vault encrypt_string --stdin-name forgejo-jwt.pem`.
2. After the pod runs, check that both paths answer on the dashboard origin with no login.
3. Forgejo reaches the issuer through the Traefik address, which is private.  The `forgejo`
   overlay sets `ALLOWED_DOMAINS` for that host, or Forgejo refuses the issuer.
4. For each tier, run `forgejo admin user create-authorized-integration` as in the Hive docs
   (`--username hive --name hive-<tier> --issuer https://marinatedconcrete-private-hive.tswn.us`,
   `--claim-eq sub=hive:<tier>`, one `--repo` per repository, and an explicit `--scope`).
5. Put the audience of each integration under `forgejo.integration.audiences` in `hive.yaml`.
   Hive refuses to start with no audience, so the first boot needs a placeholder.  Delete
   `/data/hive.yaml.runtime` and `/data/hive.yaml.bak` after you replace it, or the pod keeps the
   old values.

## Deploy

1. Make the six derived values for the hive ID `marinatedconcrete-private`.  Run
   `just hive-spoke-keys marinatedconcrete-private`.  It reads the master from the hub `Pod`,
   vaults the four secret values, and prints YAML to paste into the entry.
2. In `group_vars/kairos_prod.yml`, fill in the `hive-spoke-marinatedconcrete-private-secret`
   entry:
   - Set `FORGEJO_TOKEN` to the token, vaulted with
     `ansible-vault encrypt_string --stdin-name FORGEJO_TOKEN`.
   - Paste the six derived values from step 1.  The four secret ones are already vaulted.  The
     two public keys, `HIVE_SESSION_PUBLIC_KEY` and `HIVE_SSO_PUBLIC_KEY`, are not secret.
   - `HIVE_AUTHORIZED_USERS` holds the same two `custom:<sub>:owner` entries as the first
     spoke.  Change them to limit who can sign in.
   Until the six derived values are set, the `Pod` does not start.  The proxy refuses to start
   without `HIVE_SESSION_PUBLIC_KEY`, because the spoke has no master.
3. Run `plays/k8s/prod.yml` to create the `Secret`.
4. Publish `marinatedconcrete-private-hive.tswn.us` in public DNS, the same way as
   `marinatedconcrete-hive.tswn.us`.  The Blocky record in `../dns` covers the home network.
5. Merge, and let Argo CD sync the `hive-spoke-marinatedconcrete-private` application.
6. Sign in to the hub, and open `https://hive.tswn.us/api/saas/hives/marinatedconcrete-private/open`.
   The spoke registers itself with its first heartbeat.
7. Set the backend and the model of each agent in the dashboard, and unpause it.  `hive.yaml`
   seeds two paused agents, `guide` and `scanner`, because Hive refuses to start with none.  The
   `ConfigMap` is only the seed for the first boot.  After that, the runtime config on the
   `/data` volume is the boot input, so a later change to `hive.yaml` needs that file deleted.

## Quorum reaches Discord through the egress proxy

Quorum is the child process of Hive that joins meetings.  Discord voice audio is UDP, and the
`Pod` has no UDP route to the internet.  `QUORUM_EGRESS_PROXY` sends Quorum to the
`hive-spoke-marinatedconcrete-private` instance in `../egress-proxy`, which relays the UDP.  Hive
does not use this proxy.  The agents share the IP of the `Pod`, so each agent can use the proxy and
its relay too (see Known gaps).

`NO_PROXY` keeps the cluster names, the `Service` range, and the `tswn.us` hosts off the proxy.  The
ASR server is a Bifrost route, so transcription goes to Traefik directly.  The container sets no
`HTTP_PROXY` and no `HTTPS_PROXY`, and each agent gets its own `NO_PROXY`, so `NO_PROXY` changes no
other process.

The instance sets two values that matter here:

- `relayPorts: 40000-40999` is the range of the relay ports on the proxy `Pod`.  Quorum sends each
  datagram to the proxy `Pod` IP on one of these ports.  The patch of
  `allow-to-egress-proxy-networkpolicy` opens this range.  The patch repeats the range by hand.
  `just egress-proxy-filter-test` fails when the two differ.
- `cidr: 0.0.0.0/0` lets the relay send to each public address on UDP `1024` to `65535`.  Discord
  names each voice server by IP address, so a host rule cannot match it.  Keep the rule wide, or use
  the prefixes that Discord publishes.  The rule also opens TCP (see Known gaps).

Read the proxy log with
`kubectl -n egress-proxy logs --tail=-1 -l app.kubernetes.io/instance=hive-spoke-marinatedconcrete-private`.
Each record has `"msg":"request"` and an `audit` object.  Look at `audit.method`:

- `CONNECT`: a TLS tunnel.  `audit.sni` is the Discord host.  A second record with no method gives
  the result of the SNI check.
- `UDP`: the first datagram to one destination.  `audit.host` is the voice server address and port.
  `"action":"reject"` with the reason `port_not_allowed` or `denied_address` means that the relay
  dropped the datagram.
- `UDP_ASSOCIATE`: the end of one relay session.  Its annotations give the relay address and the
  counts of datagrams and bytes in each direction.

## Known gaps

- Code pull requests from agents in the `Pod` are not proven.  See above.
- Git clone and push use a one-hour token for each tier, from `forgejo.integration`.  Work
  discovery, labels, comments and merges still use `FORGEJO_TOKEN`, which never expires and can
  write to both repositories.  `rest_audience` would move these calls to short-lived tokens too.
  Nobody has run the integration against this Forgejo yet.
- The dashboard has no Forgejo sign-in, and some of its links point to `github.com`.
- Nobody has checked whether an agent in the `Pod` can clone the private repositories.
- Nothing proves that the proxy handles `code.tswn.us` inside the Kata guest.  If the first
  heartbeat works and Forgejo calls fail, check the hive log for the proxy host list.
- The egress proxy label is on the whole `Pod`.  Each process in it, each agent too, can use the
  UDP relay to send to any public address on any UDP port from `1024` up.  The relay has no rate limit.
  An agent that holds 4 idle associations on each replica makes the ASSOCIATE of Quorum fail, so
  an agent can stop Quorum from joining a voice channel.
- The `cidr` rule lets plain HTTP, and TLS with an IP-literal SNI, go through the proxy to any IPv4
  address.  A test showed that plain HTTP to 1.1.1.1 returned a 301, and a TLS handshake with SNI
  1.1.1.1 completed.  Each agent in the `Pod` can use the proxy for this.
- The internet label on the `Pod` lets agents reach any host on `:443`.  Removing
  `hogs.tswn.us/internet-client` does not close that path.  The `cidr` rule of the proxy opens it
  again, for each IPv4 address.
- Every derived value depends only on the master and the hive ID.  To rotate the keys of this
  spoke alone, change the hive ID.  A new master changes the keys of every spoke at once.  The
  heartbeats then fail with 401 until the new values are in the `Secret` and the `Pod` restarts.
  Set `HIVE_HEARTBEAT_KEY_PREVIOUS` to the old heartbeat key for that restart, or the keystore
  cannot open the secrets that it sealed under the old key.
- `HIVE_CUSTOMER_MATCH_KEY` is not on the list of variables that Hive removes from agent
  sessions.  Do not add `HIVE_SECRETS_KEY` as an environment variable.

# hive-hub

This instance of Iron Proxy serves the Hive hub in the `hive-hub` `Namespace`.  `../README.md`
tells how an instance works.

## What the instance allows

The allowlist holds only the GitHub link flow.  A signed-in user links a GitHub login to an OIDC
sign-in.  `egressproxy.yml` gives each method and path.

- On `github.com`: `POST /login/oauth/access_token`.  The hub changes the OAuth code for a token.
- On `api.github.com`: `GET /user`.  The hub reads the login of the token.

The token request puts the client secret and the code in the query string.  The proxy logs only
the path, so the secret is not in the audit log.

The hub makes these calls with no flag to stop them.  The list does not allow them, because they
are cosmetic:

- The reading list.  This is a `CONNECT` to `hivecommons.substack.com`.  The hub tries it on each
  view of `/`, `/learn` or `/reading`, and then shows its built-in list.
- The release notes that a spoke asks for.  These are `GET /repos/hivecommons/hive/contents/...` on
  `api.github.com`, and a `CONNECT` to `raw.githubusercontent.com`.

The `egress-proxy-blocked-request` alert ignores these requests.

The hub overlay sets `HIVE_HUB_RELEASE_TRACKING_DISABLED` and `HIVE_HUB_MARKETPLACE_DISABLED`, and it
gives the hub no GitHub token and no GitHub App.  The proxy blocks the other GitHub calls of the
hub, and the alert names each one.  These calls occur only after an admin or owner action, a
sign-in with GitHub, or a spoke that runs a channel image tag.

## The hub side

The hub overlay sets `HTTPS_PROXY` and `HTTP_PROXY` to the `Service` of this instance.  Its
`NO_PROXY` is `tswn.us,.tswn.us,cluster.local,.cluster.local,svc,.svc,172.17.0.0/16`.  So Authelia,
the spokes and the cluster names do not use the proxy, and login continues to work when the proxy
stops.  `SSL_CERT_DIR` names the root CA of this instance.  Go then trusts the root and the system
CAs.

Merge the change that adds this instance first, and wait until the proxy `Pod`s are ready.  Then
merge the change that wires the hub.  The hub `Pod` does not start before its CA `Secret` exists.

## The proxy does not stop DNS queries

The `hive-hub` `Namespace` has the `networkpolicy-allow-to-coredns` component.  CoreDNS forwards a
query for a public name, so a compromised hub can put data in the names that it looks up.

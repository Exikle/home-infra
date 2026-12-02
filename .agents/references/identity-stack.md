# Identity Stack

This file explains how single sign-on (SSO) works on Artemis and how to add it to an app.

## Adding SSO to an app

New apps sign in through Zitadel at `https://sso.dcunha.io`. The `.agents/skills/add-oidc-app/SKILL.md`
skill has the steps. These rules hold:

- Add `kube/clusters/artemis/components/oidc/app` to the Flux Kustomization of the app. Set the
  `OIDC_*` values in `postBuild.substitute`. `components/oidc/app/inputprovider.yaml` lists each
  variable and its default.
- A per-namespace `ResourceSet` named `oidc-clients` renders the `ZitadelOIDCClient`. For a gateway
  app (`OIDC_GATEWAY: "true"`) it also renders the Envoy `SecurityPolicy`. Do not write either by
  hand.
- Separate the items of `OIDC_CALLBACKS`, `OIDC_LOGOUTS` and `OIDC_GROUPS` with semicolons. An item
  that starts with `https://` is used as it is. Any other item is a path on `https://OIDC_HOST`. An
  empty item means `https://OIDC_HOST` itself.
- Groups are defined in git in `apps/security/zitadel/groups/`: `app-admin`, `app-ops` and
  `app-users`. The role names in the token are `app_admin`, `app_ops` and `app_users`. The
  membership is not in git. Set it in Zitadel.
- The operator writes the credentials to the Secret `OIDC_SECRET` names (default
  `<APP>-zitadel-oidc`), with the keys `client_id` and `client_secret`. Zitadel client IDs are
  numeric. Pass them to the app with `secretKeyRef` env. Never pass them through Flux `postBuild`
  substitution or HelmRelease `valuesFrom` with `targetPath`, because both turn them into numbers.
- The client needs no `dependsOn`, because pods wait for the Secret. Use `dependsOn` only for CRDs.
- To move a Flux-managed object to a new owner without deleting it, suspend the old owner first, or
  make sure that the object carries `kustomize.toolkit.fluxcd.io/prune: disabled`. If the client is
  deleted, Zitadel deletes the app, and the next client gets new credentials.

## History

Pocket-ID, its operator, tinyauth and lldap were removed on 2026-12-02. Zitadel replaced them. Every app now signs in through Zitadel. Leftover data (databases, the lldap PVC and the pocketid CRDs) is tracked in [issue #3656](https://git.dcunha.io/exikle/home-infra/issues/3656).

### bazarr: own auth deliberately off

The gateway SecurityPolicy cannot hand a credential to the app. With the own `basic` auth of bazarr turned on,
users had to log in twice: first at Zitadel, then in a browser popup. On 2026-09-29 the
`auth.type` of bazarr was set to `null`. Users now log in once, at Zitadel. The accepted cost:
anything inside the cluster can reach the UI with no auth, and the UI page shows the API key. This
is possible because `media` has no NetworkPolicy.

- `auth.type` is not in git. It lives in `config.yaml` on the PVC of bazarr. To turn auth back on,
  use the API, not the file. Send `POST /api/system/settings` with `X-API-KEY`,
  `settings-auth-type=form` (no popup) or `basic`, `settings-auth-username`, and
  `settings-auth-password=<plaintext>`. bazarr hashes the password with MD5 on the server
  (`bazarr/app/config.py:748`).
- The probes work either way. Upstream declares `/api/system/ping` as unauthenticated
  (`bazarr/api/system/ping.py`, no `@authenticate`). Auth guards only the UI blueprint catch-all in
  `bazarr/app/ui.py`.

## Sonarr v5 and Radarr v7: native OIDC, one user

Sonarr v5 and Radarr v7 have their own OIDC login (`<APP>__AUTH__METHOD: Oidc`). Both are
pre-releases. Sonarr has it from `5.0.0.2569` (Sonarr PR #8950). Radarr has it from `7.0.0.10815`
(Radarr PR #11927). Both apps are wired the same way. The notes below use the Sonarr names. The
Radarr names are the same with a `RADARR` prefix (`RADARR_OIDC_USER_ID` on the `radarr` item,
`radarr-oidc-credentials`). Prowlarr has no OIDC. Do not copy this pattern to it.

- It admits exactly one user. Sonarr matches `SONARR__AUTH__OIDCUSERIDENTIFIER` against the `sub`
  claim, or against the email when `email_verified` is true. Sonarr ignores group claims. The
  `OIDC_GROUPS` of the client decides who can reach the login at all. The value is the
  Zitadel user ID (the `sub`). It is kept as `SONARR_OIDC_USER_ID` on the `sonarr` 1Password
  item, because gitleaks flags a literal UUID in a manifest as a generic API key. To recover it,
  read it in the Zitadel console.
- `SONARR__AUTH__REQUIRED` must be `Enabled`. Requests arrive through Envoy from a private address,
  and `DisabledForLocalAddresses` skips the login for a private address. So that value turns
  the login off completely.
- `SONARR__SERVER__TRUSTEDNETWORKS` must hold the pod CIDR. By default, Sonarr trusts
  `X-Forwarded-Proto` only from loopback. Behind Envoy, it then builds an `http://` redirect URI,
  and Zitadel rejects it ("redirect_uri ... is not registered"). You see this as a 500 on
  `/login/sso`.
- The API key still works. `X-Api-Key` and `?apikey=` are separate schemes that sit beside OIDC.
  So in-cluster callers keep working: Prowlarr, seerr, the arr MCP tools and `refresh-series.sh`.
  `/ping` stays anonymous for the probes.
- An incomplete configuration falls back to Forms login with a health warning, not an error. If the
  login page shows a username form, look at the four `OIDC*` environment variables and the
  `sonarr-oidc-credentials` Secret.
- "Correlation failed" on a later login is upstream issue #9099. The browser caches the
  `/login/sso` redirect. Clear the site cache.
- The callback is the ASP.NET default `/signin-oidc`. Sign-out returns to `/signout-callback-oidc`.

## Forgejo admin is driven by the `app_admin` group

The Forgejo OAuth2 source has `AdminGroup = app_admin` and `GroupClaimName = groups`. So on every
OIDC login, Forgejo calculates `is_admin` again from the groups claim. This can remove admin rights,
not only grant them. If the claim does not arrive, Forgejo sets `is_admin = 0`, and the next login
undoes any manual promotion.

If the `Scopes` field is empty, Forgejo never requests the `groups` scope, and the provider never sends
the claim. A correct configuration reads `Scopes = ["groups"]`. Forgejo stores it as a JSON array.

To read the current values, run:

```bash
ssh root@10.10.99.24 "sqlite3 /var/lib/forgejo/data/forgejo.db \
  \"SELECT json_extract(cfg,'\$.AdminGroup'), json_extract(cfg,'\$.GroupClaimName'), \
     json_extract(cfg,'\$.Scopes') FROM login_source;\""
```

This has two results:

- If you remove yourself from `app_admin` in Zitadel, Forgejo removes your admin rights at the
  next login. The local `administrator` account (`is_admin=1`, `login_type=0`) is the break-glass
  path.
- This setting lives in the database of Forgejo, not in `app.ini`. `ansible/roles/forgejo` cannot
  manage it and cannot stop the fault from coming back, because an auth source is API and UI state.

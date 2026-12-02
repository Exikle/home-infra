---
name: add-oidc-app
description: Add single sign-on to an app on Artemis through Zitadel and the oidc-clients ResourceSet. Use for "add SSO to X", "wire X into Zitadel", "set up OIDC for X", or "single sign-on for X". Scoped to the Artemis cluster.
compatibility: Requires Zitadel at `https://sso.dcunha.io` with the zitadel-operator running. The operator creates the client and its Secret.
---

# Skill: Add OIDC App (Zitadel)

This skill adds single sign-on to an app. Zitadel runs at `https://sso.dcunha.io`. The
zitadel-operator (API `zitadel.internal/v1alpha1`) manages it. You never create a client by hand in
the Zitadel console. You also never write a `ZitadelOIDCClient` in the manifests of an app.

Edit in a worktree. Run `mise run //:wt:new feat/<slug>` first (`AGENTS.md` rule 7). Read
`.agents/references/networking.md` before you add an HTTPRoute.

## How it works

1. The app adds the component `kube/clusters/artemis/components/oidc/app` to its Flux Kustomization.
   The component renders one `ResourceSetInputProvider` from the `OIDC_*` values of the Kustomization.
2. The namespace lists the component `components/oidc/clients` in its `kustomization.yaml`. It makes
   a `ResourceSet` named `oidc-clients`. The `ResourceSet` reads every input provider in the
   namespace.
3. For each input, the `ResourceSet` renders a `ZitadelOIDCClient`. For an app that is protected at
   the gateway, it also renders an Envoy `SecurityPolicy`.
4. The operator writes the client credentials to a Secret in the namespace of the app.

Read `kube/clusters/artemis/components/oidc/app/inputprovider.yaml` for every variable and its
default. Read `kube/clusters/artemis/components/oidc/clients/resourceset.yaml` for what it renders.
The namespace must list `components/oidc/clients` already. To see which namespaces do, run
`grep -rn 'components/oidc/clients' kube/clusters/artemis/apps --include=kustomization.yaml`. If your
namespace is missing, add `- ../../components/oidc/clients` to its `kustomization.yaml`.

## Groups

Three groups exist. They are defined in git in `kube/clusters/artemis/apps/security/zitadel/groups/`.

| Group name in `OIDC_GROUPS` | Role name in the token | Access level                   |
| --------------------------- | ---------------------- | ------------------------------ |
| `app-admin`                 | `app_admin`            | Full access to admin-tier apps |
| `app-ops`                   | `app_ops`              | Operational and infra apps     |
| `app-users`                 | `app_users`            | General apps                   |

`OIDC_GROUPS` takes the hyphenated name. An app that reads roles from the token sees the underscored
name. The membership of the groups is not in git. Set it in Zitadel with the API or the console.

## Step 1: Set the values in the ks.yaml of the app

Add the component and the `OIDC_*` values to the Flux Kustomization of the app. Keep only the values
that differ from the defaults. `APP` is required.

```yaml
components:
    - ../../../../components/oidc/app
postBuild:
    substitute:
        APP: *app
        OIDC_CALLBACKS: /login/oauth2/code/sso
        OIDC_GROUPS: app-users
```

| Variable            | Default              | Meaning                                     |
| ------------------- | -------------------- | ------------------------------------------- |
| `OIDC_CALLBACKS`    | `/oauth2/callback`   | Redirect URIs, separated by `;`             |
| `OIDC_LOGOUTS`      | `;/`                 | Post-logout URIs, separated by `;`          |
| `OIDC_GROUPS`       | `app-admin`          | Groups that can sign in, separated by `;`   |
| `OIDC_HOST`         | `<APP>.dcunha.io`    | Host that relative callback paths belong to |
| `OIDC_CLIENT`       | `<APP>`              | Name of the client resource                 |
| `OIDC_NAME`         | `<APP>`              | Display name in Zitadel                     |
| `OIDC_SECRET`       | `<APP>-zitadel-oidc` | Name of the Secret that the operator writes |
| `OIDC_ID_KEY`       | `client_id`          | Key of the client ID in the Secret          |
| `OIDC_SECRET_KEY`   | `client_secret`      | Key of the client secret in the Secret      |
| `OIDC_GATEWAY`      | `false`              | `"true"` renders the Envoy `SecurityPolicy` |
| `HTTP_ROUTE_TARGET` | `<APP>`              | HTTPRoute that the `SecurityPolicy` targets |

Rules for the list values:

- Separate the items with a semicolon.
- An item that starts with `https://` is used as it is.
- Any other item is a path on `https://OIDC_HOST`.
- An empty item means `https://OIDC_HOST` itself. So `;/` is the host root and the path `/`.
- Never put a comma in a Flux `${VAR:=default}` default.

Examples to copy:

- Native OIDC: `kube/clusters/artemis/apps/default/komga/ks.yaml`.
- Gateway: `kube/clusters/artemis/apps/media/bazarr/ks.yaml`.
- Two callbacks and a custom logout: `kube/clusters/artemis/apps/media/immich/ks.yaml`.
- Custom host and name: `kube/clusters/artemis/apps/kube-system/renovate-operator/ks.yaml`.

You do not need `dependsOn` for the client. The pods wait for the Secret on their own. Use
`dependsOn` only for CRDs.

## Step 2: Give the app its credentials

The operator writes the client ID and secret to the Secret that `OIDC_SECRET` names. The keys are
`client_id` and `client_secret`, unless `OIDC_ID_KEY` or `OIDC_SECRET_KEY` say otherwise.

Zitadel client IDs are numeric. Pass them to the app with `secretKeyRef` env, or use the Secret keys
directly. Never pass them through Flux `postBuild` substitution or through HelmRelease `valuesFrom`
with `targetPath`. Both turn the ID into a number and break it.

### Native OIDC (the app has its own OIDC login)

Set the issuer to `https://sso.dcunha.io`. Read the client ID and secret from the Secret:

```yaml
env:
    SPRING_SECURITY_OAUTH2_CLIENT_REGISTRATION_SSO_CLIENT_ID:
        valueFrom:
            secretKeyRef:
                name: komga-zitadel-oidc
                key: client_id
```

`kube/clusters/artemis/apps/default/komga/app/helmrelease.yaml` is the reference. For an app with
`envFrom`, a `secretRef` to the Secret works when the app accepts the key names as they are.

The Zitadel issuer, the discovery URL and the token endpoints come from
`https://sso.dcunha.io/.well-known/openid-configuration`. Read the docs of the app for the callback
path, and put that path in `OIDC_CALLBACKS`.

### Gateway (the app has no OIDC support)

Envoy Gateway runs the whole OIDC flow, so the app needs no sidecar. Do not use oauth2-proxy with
Envoy ExtAuth. Envoy does not forward `Set-Cookie` from the 302 of the auth service, and every
callback then fails with "CSRF cookie not found".

Set these values:

```yaml
OIDC_GATEWAY: "true"
OIDC_ID_KEY: client-id
OIDC_SECRET_KEY: client-secret
```

The `SecurityPolicy` is named `<client>-oidc`. It targets the HTTPRoute `HTTP_ROUTE_TARGET`. Its
redirect URL is `https://<host>/oauth2/callback` and its logout path is `/logout`. Envoy needs the
keys `client-id` and `client-secret` exactly, so the two key values above are required.

### Native apps that need more

`.agents/references/identity-stack.md` § Sonarr v5 and Radarr v7 has the traps of the Servarr native
login. Read it before you wire sonarr or radarr.

## Step 3: Test

1. Apply the change as `.agents/skills/modules/test-and-commit.md` describes, up to the
   confirmation of the user.
2. Make sure that the client exists and the Secret exists:

    ```bash
    kubectl get zitadeloidcclient -n <namespace> --context artemis
    ```

3. Go to `https://<app-hostname>`. It must redirect to the Zitadel login.
4. Commit only after the user confirms that the login works.

## Gotchas

- The generated objects carry the annotation `kustomize.toolkit.fluxcd.io/prune: disabled`. It is
  temporary. It was added so that moving clients from app Kustomizations to the `ResourceSet` could
  not delete them. The cleanup removes it.
- To move a Flux-managed object from one owner to another without deleting it, do one of two things
  before the old owner drops it. Suspend the old owner, or put `kustomize.toolkit.fluxcd.io/prune:
  disabled` on the object. Kustomize-controller deletes only the inventory objects whose owner labels
  match it, and it deletes nothing while it is suspended. If the `ZitadelOIDCClient` is deleted,
  Zitadel deletes the app, and the next client gets new credentials.
- PKCE: if the login fails with an invalid code verifier error, the client promised PKCE and the app
  sent no `code_challenge`. Make the app send one.
    - django-allauth (Paperless-NGX) supports PKCE, but it is off by default. Add
      `"oauth_pkce_enabled": true` to the `settings` block of the app in
      `PAPERLESS_SOCIALACCOUNT_PROVIDERS`.
    - Spring Security (Komga) 6.5.x sends a `code_challenge` only for public clients.
- Existing account linking (django-allauth): to link a local account by email, add
  `"EMAIL_AUTHENTICATION": true` to the `openid_connect` block in `PAPERLESS_SOCIALACCOUNT_PROVIDERS`.
- Grafana user conflict: if the existing user has `isExternal=false`, OAuth does not link it. Delete
  the user through the Grafana API, and let OAuth create it again.
- Home Assistant: HA core does not support an external OIDC auth provider.
- Pocket-ID, tinyauth and lldap were removed on 2026-12-02. See `identity-stack.md` § History.

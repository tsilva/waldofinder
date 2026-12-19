# Waldofinder production

- Domain: `waldofinder.tsilva.eu`; Cloudflare proxied CNAME
  `b3701aa7a29b126e.vercel-dns-017.com` (Auto TTL).
- Vercel project: `waldofinder`, `prj_9JcFTUe60qgFgxkAazfm01UcpXnA` in
  `team_eE2Iv7IMqPOx8ZVN2xNfR2f0`.
- Infisical: `waldofinder-production`, project
  `43228ca5-1edf-4c4c-bffe-e4c6194f4334`, `prod`, `/`.
  The sole runtime key is `OPENROUTER_API_KEY`; it is private, not Config.
- GitHub reader: `fa2d876f-5fa8-4ea8-8948-3b1a962f0128`, Viewer on only this
  production vault. OIDC pins repository ID `1427252678`, owner ID `26742`,
  `refs/heads/main`, the `Production` environment and this repository's exact
  `production-delivery.yml` caller. The reader also pins the exact reviewed
  shared job revision in `job_workflow_ref`. The subject pins GitHub’s immutable
  owner and repository IDs. Tokens expire after 900 seconds.
- GitHub `Production` allows deployments from `main`. The pinned broker reads
  `VERCEL_TOKEN` from Infisical project `waldofinder-vercel-broker` (`prod`, root) via OIDC.

Automatic delivery accepts only successful main-push CI from this repository,
for the same SHA as the delivery run and the current head of `main`. The CI
workflow path, immutable repository IDs, run ID and rerun attempt are checked
again against GitHub before secret access. Failed, cancelled, forked, stale or
superseded runs cannot deploy. Manual and secret-change relay dispatches remain
available, but fail immediately if the latest exact-commit CI is not already
successful. CI artifacts and caches are not imported into the trusted sync job.

CI runs Python 3.11/3.14 tests and Ruff. Committed-secret scanning gates delivery.
The shared `production-ci-check.yml` verifies the exact CI commit before invoking
the pinned shared sync job. That job checks out only its reviewed shared
implementation, reads Waldofinder's sole allowlisted key and synchronizes it as
a Vercel Production Secret. The separate shared `production-sentry-fleet-prebuilt.yml` entry point
builds that commit, stages the prebuilt deployment, and verifies it before promotion.
The entry point calls a reviewed, pinned prebuilt workflow.
Keep Require Separate Values enabled. Automatic Vercel Git deployments are disabled. The `waldofinder-github-production-delivery`
token is project-only, expires October 24, 2027, and is stored only in GitHub’s
main-only `Production` environment. No Preview/Development keys are populated here.

The app is public. Uploaded sources and received results stay in the visitor's
browser history; the active Function temporarily processes the source and sends
crops to OpenRouter. [Hosted lifecycle and limits](usage.md#hosted-vercel-app)
explain interruption, browser storage, byte provenance and billing boundaries.
No historical experiment folders or private local uploads are deployed.

## Maintained template reference

# Production delivery template

This is the maintained source for ordered Vercel Production delivery in
`tsilva/private-skills`. It includes the separation-policy fix verified in all
18 Vercel delivery repositories on 20 October 2026. Source changes and fresh
repository setup are checked by the `Production delivery template` workflow.

## Install in a new Vercel repository

Use the maintained [new-repository setup command](https://github.com/tsilva/private-skills/blob/main/docs/new-repository-setup.md)
to install these files with a reviewed metadata manifest and provenance hashes:

| Source file | Repository destination |
| --- | --- |
| `production_delivery.py` | `.github/scripts/production_delivery.py` |
| `test_production_delivery.py` | `.github/scripts/test_production_delivery.py` |
| `production-delivery.json.example` | `.github/scripts/production-delivery.json` |
| `production-delivery.yml` | `.github/workflows/production-delivery.yml` |
| `README.md` | `docs/production-delivery.md` |

Replace every manifest placeholder with verified repository, Infisical vault,
OIDC reader, Vercel team and project identifiers. Customize `secretNames` to the
exact source-key allowlist. Despite its legacy name, this list contains both
configuration keys and credentials; it never contains their values.

Set `configNames` explicitly to the public subset of `secretNames`. An empty
list is valid for a repository containing only private credentials. Omitting
the field is rejected before any Vercel request. Supported public names are
listed in `config_names()`; recognized public prefixes are `NEXT_PUBLIC_`,
`PUBLIC_`, and `VITE_`. Never put a credential in that list or give it a public
prefix to work around the policy. Unknown configuration names require a
reviewed change to the source allowlist.

Keep Vercel's **Require Separate Values** policy enabled. Public settings use
Config visibility; private credentials remain write-only Secrets. Actual
Production credentials must differ from Preview, Development and custom
environments. Obtain equivalent Production credentials from their provider and
save them in the isolated Infisical `prod` environment; do not copy development
credentials into Production. Provider rejection holds delivery until the named
key is repaired at its source.

The script checks the pinned repository, main commit, source allowlist and
Vercel destination before writing. Existing Production variables are updated
by their exact IDs. A legacy Secret explicitly listed as public configuration
is replaced only in Production because Vercel cannot convert it to Config in
place. Preview and Development variables are preserved. Provider response
bodies and secret values are suppressed from logs.

The copied workflow expects an existing `ci.yml` workflow named `CI`. Its
completed main-push event starts delivery only after success for the exact
current main commit; no runner waits for CI. Before enabling delivery,
configure the GitHub Production environment and the isolated Infisical binding, authorize its exact repository/main/workflow claims in the
Infisical OIDC reader, and assign only the required source access. Keep the
repository's committed-secret scanning checks enabled. Disable automatic
Vercel Git deployments only once the ordered delivery replacement is verified,
so deployments cannot race secret synchronization. Copying these files does
not provision credentials, change policy, register webhooks, or deploy anything.

Run the credential-free regression suite in the new repository:

```sh
python3 -m unittest discover -s .github/scripts -p test_production_delivery.py
```

Then run **Actions → Production delivery → Run workflow → main**. Count delivery
as verified only when the workflow succeeds and logs `Production READY` for the
expected commit. Existing Production remains live if synchronization or the
build fails. A new repository's live delivery still requires this verification;
template fixture tests do not establish a live deployment.

## Verify the source template

From this template directory, run:

```sh
python3 -m unittest discover -p 'test*delivery*.py'
```

`test_delivery_template.py` assembles an isolated new-repository fixture from
these source files, runs the copied regression suite, and exercises sync followed
by deployment with a mocked provider that enforces secret separation. It makes
no real network requests and changes no provider settings.

A READY build is not a completed release until Vercel confirms Production domain
assignment. Required integration checks, including Clerk DNS verification,
remain enforced. The workflow waits for assignment, fails on alias errors or
timeout, and rechecks the current main commit before reporting `Production
READY`. Never bypass a failed integration check to make delivery green.

## Staging a prebuilt deployment

Use **Actions → Production delivery → Run workflow → main** with **stage_prebuilt** selected to build and verify a Vercel deployment while production domains keep serving the live release. Leave the option clear for a production delivery.

## Sentry release monitoring

The Production build supplies `PUBLIC_SENTRY_DSN` from public Config. The shared workflow seals browser source maps, then uploads them to `tsilva/waldofinder` under the exact deployment commit using the trusted Production job. Promotion requires Sentry to confirm the upload. The app build and Vercel runtime never receive the upload key.

## Production analytics

The shared delivery workflow syncs `PUBLIC_GA_MEASUREMENT_ID` from the
Production vault root as Vercel Config. On `waldofinder.tsilva.eu`, visitors
can opt in to Google Analytics when the value is configured. GA4 loads after
opt-in and reports a page view for the site root.

## Protected delivery through Cloudflare

Keep Vercel Authentication enabled on `waldofinder.tsilva.eu`.
The repository is public, but the deployed app requires Vercel sign-in.
Set both `Cloudflare-CDN-Cache-Control` and `CDN-Cache-Control` to
`no-store` on every path in `vercel.json`, including static files.

After deployment or rollback, request `/` and a same-origin path twice without
cookies or redirect following. Both must redirect to Vercel SSO with
`Cache-Control: no-store`. Reject a cache hit, a challenge or public content.

## Public assets behind a protected application

Keep Vercel Authentication enabled on all deployments. The shared release
workflow publishes the following files to `assets-waldofinder.tsilva.eu`
using immutable release URLs. Browser modules and styles are public.
Keep reference material, bootstrap data and user images off this CDN.
The broker rewrites script, module preload and stylesheet links in
`src/waldofinder/static/index.html` after instrumentation and before Flask
packages the page. Keep those links in the template so the bootstrap step
preserves the release URLs.

Require matching asset hashes, CORS and cache headers before promotion.
After deployment or rollback, verify signed-in rendering and CDN cache hits.
Signed-out visits to the app must still redirect to Vercel SSO with
`no-store` and no shared cache hit. Retain prior assets for rollback.

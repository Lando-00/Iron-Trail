# IronTrail Azure Deployment Plan

> **Status:** Deployed — Stage C2, five-user ceiling, Microsoft owner plus one
> enrolled Google member, zero unused invites. Basic cross-account visibility
> isolation was accepted on 2026-08-21; the expanded sentinel data-action and
> suspend/restore matrix has not been executed.

Generated: 2026-07-11  
Last verified: 2026-08-21

---

## 1. Project Overview

**Goal:** Modernize the existing IronTrail Streamlit application into an
invite-only, multi-user Azure website without exposing one user's workout or
health data to another user and without using the owner's GitHub Copilot
account for hosted AI.

**Path:** Modernize Existing

**Initial URL:** Azure-provided `azurecontainerapps.io` hostname. No custom
domain in the first release.

### Development base (2026-12-20)

PR #17 merged the hosting branch into `main`. Use `main` for new work.
The separate-branch and no-merge instructions below describe the original
rollout. The merge did not deploy a revision or change the beta access rules.

### Operational snapshot (2026-08-21)

| Item | State |
|---|---|
| Development branch at the time | `feature/azure-hosting` |
| Tests | 301 passing on x64 Python 3.12 |
| Members | one Microsoft admin, one active Google member, zero active invites |
| Visibility isolation | owner accepted: Google member could not see owner's saved data |
| Expanded isolation matrix | sentinel list/load/cache/export/delete and suspend/restore not executed |
| Persistence | automatic per-user single-slot save; raw 30d, normalized 60d |
| Owner diagnostics | default-off Table Reader workflow; no standing Storage role or Blob access |
| Review model | `gpt-5-mini` `2025-08-07`, DataZoneStandard 20K TPM |
| Chat model | `gpt-5.6-luna` `2026-07-09`, DataZoneStandard 30K TPM, reasoning `high` |
| Model retries | OpenAI SDK maximum 2 |
| Web runtime | healthy Container App, min 0 / max 1 |

### Historical baseline (2026-07-11)

The table below records the starting point of the deployment project. It is
historical evidence, not current state.

| Item | State |
|---|---|
| Public remote | `origin/main` at `588eeb5` |
| Local branch | `main` at `334c530`, one commit ahead |
| Samsung Health | Parsing/summary foundation committed locally; not pushed |
| Samsung verification | 52 targeted tests pass; real export verification pending |
| Full test suite | 53 tests passing on the x64 Python 3.12 environment |
| Ruff | Clean |
| Untracked | Only the intentionally untouched `scripts/spike_copilot_sdk.py` and `scripts/test_pdf_output.pdf` |
| Streamlit runtime | Offline |
| Azure resource group | `rg-IronTrail` exists in Sweden Central |
| Foundry account | `irontrail-resource`, AIServices S0, provisioning succeeded |
| Foundry project | `irontrail` under `irontrail-resource` |
| Foundry network | Keep public endpoint for beta; Entra/RBAC only, no committed API keys |
| Model deployments | `gpt-5-mini` DataZoneStandard at 10K TPM; retained idle |
| Hosting branch | `feature/azure-hosting` |
| Stage A implementation | Complete and locally validated |
| Remote branch | Pushed at `462fb1e` without merging |

The Samsung commit was held locally during the original rollout. The
public repository must never contain a real Hevy, Samsung Health, Health
Connect, or other personal health export.

### Planning status

Completed:

- Product scope, privacy boundary, retention, authentication, model policy,
  regions, budget, architecture, quotas, cost controls, and Git boundaries.
- Existing Foundry account/project creation and read-only verification.
- Stage A task/dependency graph.

Implemented:

- `feature/azure-hosting` from public `origin/main`; the local Samsung commit
  remains excluded.
- Local/cloud runtime split, one-time invite authorization, isolated opt-in
  storage, retention metadata, user export/deletion, and cloud-safe downloads.
- Managed-identity Foundry provider, application usage ledger, bounded uploads,
  non-root container, telemetry, AZD, and pinned AVM Bicep.

Still deferred:

- Additional tester enrollment and the optional expanded sentinel/admin
  acceptance matrix.
- Samsung Health, Health Connect, Analytics Lab, a custom domain, and private
  networking.
- Merge to `main` or any public/tester rollout.

---

## 2. Requirements

| Attribute | Value |
|---|---|
| Classification | Development / invite-only private beta |
| Scale | Small: maximum 5 invited testers |
| Budget | Cost-optimized; target ceiling EUR 25/month before credits |
| Subscription | Visual Studio Enterprise Subscription (selected in the local AZD environment) |
| App/data location | North Europe |
| AI location | Sweden Central, EU Data Zone deployment |
| Resource group | Reuse existing `rg-IronTrail` |
| Authentication | Microsoft and Google |
| Persistence default | Automatic per-user single-slot save; configurable session-only fallback |
| Raw retention | 30 days after opt-in upload |
| Normalized retention | 60 days |
| AI budget behavior | Disable hosted AI until the next month when the hard cap is reached |
| Custom domain | Deferred |
| Current execution scope | Stage C2 real-credential validation is ready; provider-only deployment remains gated before canary enrollment |

### Policy constraints

- The management-group policy `sys.blockwesteurope` denies West Europe
  deployments. This invalidated the original West Europe AI choice.
- The subscription's Security Center policy assignment is audit-oriented and
  does not currently block the selected resources.

---

## 3. Components Detected

| Component | Type | Technology | Path |
|---|---|---|---|
| Dashboard | Web application | Python 3.12, Streamlit 1.57 | `streamlit_app.py`, `pages/` |
| Analytics | Application library | Pandas, Plotly, scikit-learn | `iron_trail/` |
| AI Coach | Application library | Provider abstraction, local Copilot SDK | `iron_trail/coach/` |
| Samsung Health | Data adapter | ZIP/CSV parser and Pandas summaries | `iron_trail/health/` |
| Local writeback | Local-only feature | Markdown/PDF filesystem export | `iron_trail/vault_notes.py`, `iron_trail/coach/export/` |
| Tests | Test suite | pytest | `tests/` |

### Hosting gaps found

- No authentication or authorization boundary.
- Uploaded data is session memory only and local file choices are shared at
  server scope.
- `st.cache_data` is global across Streamlit sessions.
- Vault path inputs write to the server filesystem, not a visitor's computer.
- The production Coach defaults to the owner's local Copilot authentication.
- There is no durable user/dataset model or per-user rate limiting.
- Samsung ZIP ingestion lacks explicit compressed-size, expanded-size,
  member-count, and compression-ratio limits.

---

## 4. Recipe Selection

**Selected:** Azure Developer CLI (AZD) with Bicep

**Rationale:**

- Azure-first, multi-resource deployment.
- One command can provision infrastructure and deploy the container.
- Bicep keeps the Azure architecture explicit and reviewable.
- The existing project has no IaC to preserve or convert.
- Deployment execution remains gated behind `azure-validate` and
  `azure-deploy`.

---

## 5. Architecture

**Stack:** Serverless containers with a user-assigned managed identity

```text
Microsoft / Google
        |
        v
Container Apps Easy Auth
        |
        v
IronTrail Streamlit container (North Europe, min 0 / max 1)
        |                 |
        | managed identity| review summaries and structured chat evidence
        v                 v
StorageV2             Microsoft Foundry (Sweden Central)
Blob + Tables         gpt-5-mini DataZoneStandard
        |
        v
Private per-user raw and normalized datasets
```

### Service mapping

| Component | Azure service | SKU / configuration |
|---|---|---|
| Streamlit website | Azure Container Apps | Consumption, 1 vCPU / 2 GiB, min 0, max 1, user-assigned identity |
| Container images | Azure Container Registry | Basic |
| Dataset files | Blob Storage | StorageV2, Standard_LRS, private containers |
| Invitations/metadata/usage | Azure Table Storage | Same StorageV2 account |
| Hosted AI account/project | Existing Microsoft Foundry resources | `irontrail-resource` / `irontrail`, Sweden Central |
| Hosted AI models | Azure OpenAI deployments | `gpt-5-mini` reviews at 20K TPM; `gpt-5.6-luna` chat at 30K TPM |
| Secrets | Azure Key Vault | Standard |
| Telemetry | Application Insights | Workspace-based |
| Logs | Log Analytics workspace | Pay-as-you-go, 30-day retention and low daily cap |
| Cost alerts | Azure Cost Management budget | Alerts at EUR 10, EUR 20, and EUR 25 |

### Authentication and authorization

- Container Apps Easy Auth handles Microsoft and Google OAuth and its secure
  session cookie. IronTrail will not invent its own session token.
- Multiple-provider mode exposes only a login landing page to unauthenticated
  visitors.
- A shared `require_invited_user()` guard runs before data loading on every
  Streamlit page.
- Authorization uses expiring, single-use invite codes stored only as hashes.
  The first code binds the owner as administrator; the owner can issue up to
  four additional codes. Successful redemption binds the immutable
  provider/principal identifier.
- Storage keys use an internal opaque user identifier derived from the
  provider and principal ID, never a filename or display name.
- Unknown or uninvited identities can authenticate but cannot enter the
  dashboard or access data.
- Stage C began with Microsoft owner-only login. Stage C2 now has Google OAuth,
  one invited member, and owner-accepted basic cross-account visibility
  isolation.

### User-data model

```text
Blob: datasets/{user_id}/{dataset_id}/raw/...         expires after 30 days
Blob: datasets/{user_id}/{dataset_id}/normalized/...  expires after 60 days
Table Invitations: hashed one-time code -> bound identity/status/expiry
Table Users: user preferences and consent state
Table Datasets: user-partitioned dataset metadata and expiry
Table AiUsage: per-user daily/monthly counters and actual token usage
```

- Hosted uploads automatically save into the signed-in user's single dataset
  slot by default. `IRONTRAIL_AUTO_PERSIST_UPLOADS=false` restores the
  session-only/explicit-save flow without changing local mode.
- Saved files remain private and are accessed only by the app's managed
  identity.
- Blob lifecycle rules remove active raw/normalized data after 30/60 days.
  Seven-day blob/container soft delete remains enabled for privileged recovery,
  so the effective maximum recoverable periods are 37/67 days. Expired table
  metadata is removed opportunistically and during administrative cleanup.
- Users receive explicit Download and Delete All Data controls.
- Hosted mode disables arbitrary server filesystem/Vault paths. Markdown and
  PDF remain browser downloads. Local mode keeps Obsidian writeback.

### AI Coach

- Local mode retains `CopilotProvider` for the owner.
- Hosted mode uses a new `AzureFoundryProvider`; the Copilot SDK is not
  installed or authenticated in the production container.
- Production authentication uses `ManagedIdentityCredential`; local Azure
  development uses `DefaultAzureCredential`.
- The project endpoint is configuration, not a secret. No API key is copied
  from the Foundry portal or committed; RBAC credentials are used.
- Chat sends the question, bounded conversation history, exercise catalog,
  summaries and requested structured evidence, including set details. It
  excludes workout titles, descriptions and exercise notes. Review summaries
  may include workout titles. Neither path sends raw CSVs, heart-rate samples
  or health export files.
- User-entered labels are treated as untrusted data, not model instructions.
- Per user:
  - Up to 3 generated reviews per day and 30 per month.
  - `IRONTRAIL_CHAT_DAILY_LIMIT` defaults to 45 provider calls and
    `IRONTRAIL_CHAT_MONTHLY_LIMIT` to 600. A question requires room for
    three calls and normally uses two. Each call still checks the ledger.
  - Bounded input/output tokens and timeouts.
- Global:
  - Estimated AI-spend hard cap of EUR 10/month.
  - Azure deployment TPM/RPM quota is a second backstop.
  - When the cap is reached, only the AI Coach is disabled; deterministic
    dashboards remain available.

### Model selection

The application provider must be deployment-name driven rather than
hard-coding a model.

**Confirmed launch default:** `gpt-5-mini`

- Generally Available.
- Supports DataZoneStandard in Sweden Central.
- Better fit for health-adjacent coaching where alignment and predictable
  content filtering matter.
- Its context window already exceeds IronTrail's deliberately small aggregate
  prompts.

**Confirmed synthetic-only candidate:** `DeepSeek-V4-Flash` version `2026-04-23`

- The live Foundry page and catalog identify it as a Preview, Direct-from-Azure
  serverless/pay-as-you-go model.
- The wizard targets the existing Visual Studio subscription, project
  `IronTrail`, resource `irontrail-resource`, resource group `rg-IronTrail`,
  and Sweden Central with public network access enabled.
- It offers text input/output, a one-million-token context, free playground
  access, and serverless deployment options.
- The page does not expose a complete input/output price split. The user saw
  an indicated USD 8 per one million tokens; the exact meter must be confirmed
  before comparison.
- Microsoft explicitly warns that the model is less aligned, has higher harmful
  output risk, and scores lower on safety/jailbreak benchmarks.
- Catalog metadata offers Sweden Central only under GlobalStandard.
  DataZoneStandard locations for this model are currently US regions, so it
  does not satisfy the current EU Data Zone requirement for real health data.

DeepSeek may be evaluated later with synthetic summaries in the free
playground. It cannot replace the launch default unless pricing, safety, and
data-residency decisions are explicitly revisited.

The existing public Foundry endpoint is accepted for the low-cost beta. Access
uses Entra ID/RBAC and HTTPS; application code does not use or persist portal
API keys. A private endpoint/VNet is deferred because it adds fixed cost and
complexity and is not required for the five-user development beta.

### Managed identity and RBAC

The Container App's user-assigned identity receives only:

- `AcrPull` on the registry.
- `Storage Blob Data Contributor` on the dataset storage account.
- `Storage Table Data Contributor` on the metadata storage account.
- `Cognitive Services OpenAI User` on the Foundry account.
- `Key Vault Secrets User` only where an auth provider secret reference
  requires it.

Using a pre-created user-assigned identity avoids the circular dependency
between a new Container App identity and the private ACR image it must pull.

Shared-key storage access and public blob access are disabled.

---

## 6. Provisioning Limit Checklist

Resource counts were queried with Azure Resource Graph. Container Apps quota
came from `az quota list`. Foundry quota came from the Foundry
`model_quota_list` operation. Unsupported count quotas use current Microsoft
service-limit documentation.

| Resource type | Deploy | Total after | Limit/quota | Result/source |
|---|---:|---:|---:|---|
| Resource groups | 0 | 9 | 980/subscription | Existing `rg-IronTrail`; official ARM limits |
| `Microsoft.App/managedEnvironments` | 1 | 1 | 20/region | Within limit; quota `ManagedEnvironmentCount` |
| `Microsoft.App/containerApps` | 1 | 1 | 800/type/resource group | Within limit; ARM resource limit |
| `Microsoft.ContainerRegistry/registries` | 1 | 1 | 100/subscription | Within limit; ACR service limits |
| `Microsoft.Storage/storageAccounts` | 1 | 2 | 250/region by default | Within limit; ARG + Storage limits |
| `Microsoft.KeyVault/vaults` | 1 | 1 | 800/type/resource group | Within limit; ARM resource limit |
| `Microsoft.OperationalInsights/workspaces` | 1 | 1 | 1,000/subscription | Within limit; Azure Monitor limits |
| `Microsoft.Insights/components` | 1 | 1 | 1,000/subscription | Within limit; Azure Monitor limits |
| `Microsoft.CognitiveServices/accounts` | 0 | 1 | 100 AI Services S0 accounts | Existing `irontrail-resource`; Foundry quota |
| `gpt-5-mini` DataZoneStandard | 1 at 10K TPM | 10K TPM | 300K TPM in Sweden Central | Within limit; current usage 0 |

**Status:** All planned resources are within current limits.

---

## 7. Cost Estimate and Controls

Indicative July 2026 retail pricing; actual billing remains authoritative.

| Item | Expected monthly cost |
|---|---:|
| Container Registry Basic | About EUR 4.45 fixed |
| Container Apps Consumption | About EUR 0 at beta usage if within the monthly free grant; allow EUR 0-2 contingency |
| Blob/Table Storage | Usually below EUR 0.50 for five testers and short retention |
| Key Vault + monitoring | About EUR 0-1 at low transaction/log volume |
| Foundry `gpt-5-mini` | About EUR 1-5 under normal beta use; app hard cap EUR 10 |
| **Expected total** | **About EUR 5.5-12/month** |
| **Planning ceiling** | **EUR 25/month** |

Cost controls:

- Container App scales to zero and cannot exceed one replica initially.
- Consumption free grant: 180,000 vCPU-seconds, 360,000 GiB-seconds, and
  2 million requests per subscription per month.
- Short storage lifecycle and no database/server minimum charge.
- Log retention and ingestion cap.
- AI per-user quotas plus a global fail-closed cap.
- Azure budget alerts are informational and do not replace application caps.
- A later optimization can publish a public image to GHCR and remove the
  roughly EUR 4.45 ACR fixed cost.

### Visual Studio credit and Foundry proof

- The selected Visual Studio Enterprise benefit is an individual Dev/Test
  credit subscription. Microsoft documentation lists a renewable monthly
  credit for eligible Enterprise Standard subscriptions and applies it to
  standard Azure consumption meters.
- Foundry models sold directly by Azure, including Azure OpenAI models, are
  Microsoft-billed token meters in Cost Management. The selected
  `gpt-5-mini` deployment is not a third-party Marketplace managed-compute
  model.
- A base-model DataZoneStandard deployment is pay-per-token rather than a
  fine-tuned-model hourly hosting commitment.
- The existing Foundry account/project has no model deployments, so there is
  currently no token usage from IronTrail.
- The subscription already exposes `gpt-5-mini` DataZoneStandard quota in
  Sweden Central, which confirms service eligibility but not the remaining
  credit balance.
- DeepSeek-V4-Flash is also Direct from Azure and Microsoft-billed, but its
  Preview status and GlobalStandard-only Sweden deployment make it a synthetic
  evaluation candidate rather than the health-data default.
- Azure MCP cannot prove the current Visual Studio credit balance. Before the
  website is provisioned, the later Azure stage must verify that the
  subscription spending limit is enabled, deploy only the minimal Foundry
  model, run the approved ten-call synthetic proof, and confirm the cost
  appears against this subscription.
- Visual Studio credits are for development/testing and do not provide a
  production SLA. They are appropriate for this five-user private beta, not a
  later public production service.

### Stage B verified baseline and result (2026-07-15)

| Check | Current state |
|---|---|
| Subscription | Visual Studio Enterprise Subscription, enabled |
| CLI spending-limit field | Not exposed (`null`); Azure billing portal check required |
| Foundry account/project | `irontrail-resource` / `irontrail`, Sweden Central, succeeded |
| Existing model deployments | One: `gpt-5-mini`, exact approved configuration, provisioning succeeded |
| Model | `gpt-5-mini`, version `2025-08-07`, OpenAI, Generally Available |
| Supported SKU | `DataZoneStandard` confirmed live |
| Subscription quota | 300K TPM allocated, 10K used by the retained deployment |
| Platform capacity | 300K TPM available in Sweden Central |
| Proof allocation | 10K TPM, leaving 290K TPM unallocated |
| RAI policy | `Microsoft.DefaultV2` exists |
| Invoking identity | Inherited `Foundry User` plus subscription `Owner` |
| Portal credit evidence | EUR 129.75 remaining immediately before deployment |
| Live token prices | EUR 0.2413/M input; EUR 1.9307/M output |
| Buffered ten-call ceiling | EUR 0.01274172 |
| `rg-IronTrail` month-to-date cost | EUR 0.000585690382 attributed to the exact Foundry account |
| Subscription month-to-date cost | About EUR 0.1027, entirely Cloud Shell Storage |

---

## 8. Stage B Foundry Credit-Proof Plan

### Scope

Stage B may mutate exactly one existing Azure resource surface:

- Create one deployment named `gpt-5-mini` under the existing
  `irontrail-resource` account.
- Run ten synthetic-only inference calls.

It must not provision Container Apps, ACR, Storage, Key Vault, monitoring,
identity, DNS, networking, or any other website resource. It must not merge a
branch or use real workout/health data.

### Confirmed deployment configuration

| Setting | Value |
|---|---|
| Account/project | `irontrail-resource` / `irontrail` |
| Region | Sweden Central |
| Deployment name | `gpt-5-mini` |
| Model/version | `gpt-5-mini` / `2025-08-07` |
| Format | OpenAI |
| SKU | DataZoneStandard |
| Capacity | 10 (10K TPM) |
| Content filter | `Microsoft.DefaultV2` |
| Version upgrade | `OnceCurrentVersionExpired` |
| Dynamic quota | Not applicable to DataZoneStandard |
| Spillover | Disabled |

The deployment is created with one explicit ARM `PUT` using API
`2024-10-01`, including the SKU, model version, RAI policy, and version-upgrade
option in the same idempotent request.

### Preflight gate

Before the deployment:

1. Use Browser Companion to inspect Azure Cost Management/Billing.
2. Match both subscription name and subscription ID to the deployment target.
3. Proceed only if the portal shows either:
   - an explicit **spending limit enabled/on** indicator for that subscription,
     or
   - an explicit remaining monthly credit amount greater than the EUR 0.05
     proof ceiling.
4. Record the exact qualifying indicator and remaining credit if visible.
5. Capture the current authoritative Azure input/output token rates for
   `gpt-5-mini` DataZoneStandard.
6. Calculate the ten-call worst case:
   `0.02 × input-price-per-million + 0.003 × output-price-per-million`,
   converted to EUR with a 20% safety buffer when Azure displays another
   currency. Stop unless the result is at most EUR 0.05.
7. Re-query model, quota, capacity, RAI policy, existing deployments, and
   `rg-IronTrail` cost immediately before mutation.
8. Stop if the target, SKU, model version, quota, pricing, or billing guardrail differs
   from this plan.

The billing inspection is read-only. Stage B must not remove or change the
spending limit, payment method, subscription offer, or billing settings.
If the qualifying billing indicator is not visible before deployment, stop
without creating the model deployment.

### Deployment and validation

1. Persist a deployment intent in the proof ledger before submitting the PUT.
2. Assert that deployment name `gpt-5-mini` still does not exist. Never
   overwrite or silently adopt an unexpected deployment.
3. Submit the exact deployment payload once.
4. Poll until `Succeeded` or the initial five-minute timeout.
5. On timeout or ambiguous response, do not repeat the PUT. Read the deployment
   back and continue bounded read-only state polling for up to 15 minutes.
   If state remains ambiguous, stop for manual review.
6. Read the deployed resource back and verify every configured field.
7. Verify quota usage moved from 0 to 10 units for
   `OpenAI.DataZoneStandard.gpt-5-mini`.
8. Allow bounded read-only quota convergence polling; do not run inference
   until the exact 10-unit delta is visible.
9. Confirm no other deployment or Azure resource appeared.

If creation fails, capture the Azure error and stop. Do not retry with another
region, SKU, model version, capacity, or content policy without a new plan.

### Synthetic proof protocol

- Add a small reusable proof script on `feature/azure-hosting`.
- Authenticate with `AzureCliCredential`, binding proof traffic to the exact
  CLI tenant/user context captured in preflight; never read or copy the portal
  API key.
- Use the existing `AzureFoundryProvider`.
- Create a persistent proof ledger outside the repository before call 1. It
  contains a random `proof_run_id`, deployment configuration, pricing snapshot,
  each call index/status, request ID when returned, token usage, timestamps,
  and cost estimate. It never stores prompt or response prose.
- On resume, continue from the ledger. A call with a returned request ID or an
  uncertain timeout counts as consumed and is never replayed merely to reach
  ten calls.
- Send ten sequential synthetic prompts containing no Hevy, health, identity,
  Vault, or user data.
- Give each prompt a unique synthetic nonce so the calls are independently
  metered.
- Bound each request to at most 2,000 input tokens and 300 output tokens;
  prompts should normally be much smaller.
- Use short factual formatting tasks rather than fitness or medical advice.
- Respect 429 retry guidance and stop after the first non-transient failure.
- Record deployment, request count, prompt/completion tokens, timestamps,
  response IDs where available, and estimated cost. Do not persist response
  prose.
- Hard proof-call ceiling: EUR 0.05. Stop before a request that could exceed it.

### Billing verification

Success requires both:

1. The preflight billing portal confirms the Visual Studio credit/spending
   guardrail.
2. A Microsoft Foundry/Azure OpenAI cost record attributable to
   `rg-IronTrail` appears in Cost Management within 24 hours.

Cost ingestion can be delayed. After the calls:

- Query immediately, then at bounded read-only checkpoints up to 24 hours.
- Filter Cost Management to `rg-IronTrail` (and the AIServices resource where
  supported), group by service/resource, and record the exact query filter.
  Do not treat unrelated subscription-level Cloud Shell Storage cost as proof.
- Compare against the zero-cost `rg-IronTrail` baseline and the captured token totals.
- Stop the checks as soon as the Foundry charge appears.
- Do not generate extra calls merely to make the cost more visible.
- If asynchronous execution is needed, create a read-only four-hour check
  schedule with the 24-hour deadline embedded in its prompt; stop that schedule
  immediately on success or deadline.

### Outcomes

**Success**

- Keep the `gpt-5-mini` deployment for Stage C.
- Stop all proof calls.
- Record the proof in this plan and the Vault project note.
- Unblock Stage C planning, but do not deploy the website automatically.

**Credits or spending guardrail cannot be confirmed**

- If this occurs before deployment, create nothing and stop.
- If it occurs after deployment/calls, keep the model deployment present but
  disabled by policy: make no further calls.
- Keep Stage C blocked.
- Record the unresolved billing evidence and stop.

**Unexpected direct charge, wrong subscription, or guardrail regression**

- Make no further calls.
- Keep Stage C blocked.
- Do not alter billing settings or proceed to website deployment.

### Stage B execution result (2026-07-15)

- Browser Companion showed EUR 129.75 remaining on the exact Visual Studio
  Enterprise subscription immediately before deployment.
- The runner fetched the exact Sweden Central EUR retail meters, authenticated
  Cost Management zero-row baseline, exact identity, model, version, SKU,
  capacity, RAI policy, empty deployment list, and 300K TPM capacity.
- One create-only ARM `PUT` deployed `gpt-5-mini` `2025-08-07` as
  DataZoneStandard capacity 10 with `Microsoft.DefaultV2` and
  `OnceCurrentVersionExpired`. Full readback succeeded.
- Quota converged from 0 to exactly 10 units before inference.
- Call 1 was accepted and returned Azure request/completion IDs, but no
  assistant text. The private ledger consumed the index as `uncertain` and
  stopped. Calls 2-10 were not sent and must not be replayed under this proof.
- Azure Monitor independently confirmed exactly one HTTP 200 request at
  04:51Z with 58 input tokens and 300 output tokens. The output ceiling was
  fully consumed, explaining the empty assistant text. Meter-rate cost is
  approximately EUR 0.00059321 before the 20% safety buffer.
- Cost Management later attributed EUR 0.000585690382 to the exact
  `irontrail-resource` account. Usage Details independently reported 0.000058M
  input tokens and 0.0003M output tokens, matching Azure Monitor's 58/300
  evidence and the live EUR meter calculation.
- The Visual Studio credit billing path is therefore confirmed. The original
  project question did not require ten successful calls; that was an extra
  confidence protocol, not an Azure or product requirement.
- One metered HTTP 200 request plus exact token metrics and exact-account Cost
  Management attribution is sufficient proof for Stage B.
- The deployment remains present and idle. Stage C validation is now eligible,
  but website provisioning still requires separate explicit approval.
- The provider now requests minimal reasoning and classifies a future
  accepted empty completion as terminal while preserving usage metadata.
  Any rerun requires a new plan and explicit approval.

---

## 9. Stage C Owner-Only Website Plan

### Approved decisions

| Area | Stage C decision |
|---|---|
| Scope | Validate, deploy, and test |
| AZD environment | `beta` |
| Azure target | Visual Studio Enterprise Subscription; existing `rg-IronTrail` |
| Regions | North Europe app/data; existing Sweden Central Foundry |
| Authentication | Dedicated single-tenant Entra web app; Microsoft owner only |
| Owner identity | One explicitly configured Entra object ID (kept outside Git) |
| Google | Deferred beyond Stage C; no tester invitations |
| User ceiling | `IRONTRAIL_MAX_USERS=1` |
| Foundry smoke | One synthetic logical call, exactly one HTTP attempt |
| Failure policy | Retain resources, disable public ingress, invite nobody |
| Deletion policy | Seven-day privileged Blob recovery; 37/67-day maximum |
| Entra secret | 90-day lifetime with rotation record |
| Budget | EUR 25 alert threshold; not a hard spending stop |

No custom domain, private networking, zone redundancy, Google OAuth, Samsung
Health, Health Connect, Analytics Lab, merge to `main`, or real
workout/health data is in Stage C.

### Preparation fixes

1. Verify account-relative Blob lifecycle prefixes remain
   `datasets/raw/` and `datasets/normalized/`, matching the `datasets`
   container plus application blob names.
2. Point Container Apps probes to `/_stcore/health`.
3. Configure hosted Foundry with environment-backed minimal reasoning, an
   explicit 1,200-token output ceiling, and zero SDK retries.
4. Bind first-admin bootstrap to provider `aad` and the approved owner object
   ID.
5. Set max users to one and retain AAD-only login.
6. Purge sensitive Streamlit state when authentication disappears or identity
   changes.
7. Document seven-day privileged Blob recovery and effective 37/67-day
   maximum retention.
8. Add static/runtime tests plus a machine-readable deployment what-if
   allowlist.

### Fail-closed identity rollout

1. Create or verify a dedicated `IronTrail Beta` single-tenant Entra web app
   by stable ID, with no Graph permissions, owner assignment, assignment
   required, and a 90-day secret captured without stdout.
2. Generate a private bootstrap code; store only its hash in AZD/Key Vault.
3. Create/select AZD `beta` with confirmed Azure/Foundry values and
   `authReady=false`.
4. Initial provisioning uses `Return401`, preventing access to the placeholder
   and real image before callback registration.
5. After `WEB_URL` exists, register
   `${WEB_URL}/.auth/login/aad/callback`, enable ID-token issuance, verify exact
   app/service-principal IDs, and then apply `authReady=true`.
6. `AllowAnonymous` exposes only the application login landing page;
   `require_invited_user()` remains the data boundary.

### Validation and deployment

1. Complete preparation fixes and set this plan to `Ready for Validation`.
2. Invoke `azure-validate`: full Ruff/pytest, production image/health/isolation,
   AZD schema/package/preview, Bicep, policy/quota, static RBAC, leak scan,
   baseline capture, and machine-enforced what-if.
3. Reject Delete, Replace, unexpected existing-resource modification,
   unapproved role assignments, extra resource types, or any Foundry
   account/project mutation.
4. Set `Validated` only when every proof row passes.
5. Invoke `azure-deploy`; never run deployment commands outside that skill.
6. Record resources, image digest, revision, URL, RBAC, probes, budget, quota,
   and cost baseline.

### Owner checkpoint and acceptance

Execution pauses at `WAITING_FOR_OWNER_BOOTSTRAP`. Resume only after the user
signs in and a UAMI-backed read proves one AAD admin with the approved principal
ID, `bootstrapClaimed=true`, and zero invitations.

Use only bundled/synthetic data to verify:

- anonymous/login/logout/relogin, all pages, downloads, websockets, probes, and
  sensitive session-state clearing;
- session-only uploads leave no durable records;
- opt-in Blob/Table partitioning, export, delete-selected, Delete All, and the
  seven-day recovery wording;
- one synthetic Coach call returns text with one HTTP request, atomic usage
  completion, no raw prompt/log data, and healthy cost caps;
- min 0/max 1, single revision, UAMI/RBAC, expected inventory, 0.25-GB/day log
  cap, 30-day logs, and EUR 10/20/25 alerts.

### Failure and completion

- Auth/privacy/isolation/cost/unexpected-resource failure disables external
  ingress; scale-to-zero alone is not containment.
- Remove the Entra redirect if authentication/privacy is unsafe.
- Retain resources for repair; never delete automatically.
- Keep max users one and invite nobody.
- Success is owner-only. Google plus live two-user isolation is Stage C2.
- Update plans, public-safe docs, Vault, SQL, and outputs; commit/push
  `feature/azure-hosting` without merging.

---

## 9A. Stage C2 Google OAuth and Tester-Access Plan

### Approved decisions

| Area | Stage C2 decision |
|---|---|
| Scope | Configure Google, enroll one retained canary, prove two-user isolation, then enable controlled tester-code generation |
| Google project | New dedicated `IronTrail Beta` project |
| Google audience | External, Testing mode, named canary test user |
| OAuth scopes | `openid`, `email`, `profile` only |
| Providers | Microsoft and Google |
| Identity binding | AAD object ID and Google OpenID Connect `sub`; no account linking |
| User rollout | 1 owner -> 5 total (flat ceiling, revised 2026-08-01); enrollment still gated by single-use invites |
| Access management | Owner-only reversible member suspension/restoration before codes are enabled |
| Canary | Retain as the first member |
| Final invite state | Generator visible, zero unused codes, no external tester invited |
| Release boundary | Push `feature/azure-hosting`; do not merge |

Google Testing mode and the anonymous landing puzzle are not authorization.
Easy Auth proves the external identity; IronTrail's active member record and
single-use invite remain the application boundary.

### Preparation

1. Prefer Google's immutable `sub` claim over mutable email/principal headers.
2. Add backward-compatible active/suspended member status, repository-enforced
   admin operations, capacity-safe restore logic, and owner controls.
3. Add conditional Google Easy Auth configuration with the exact Google client
   ID, secret reference, scopes, and allowed audience.
4. Promote the private landing reveal seed into Key Vault-backed IaC before a
   full provision.
5. Parameterize `IRONTRAIL_MAX_USERS` for the five-user ceiling and
   revalidate membership every five seconds.
6. Preserve AAD, the custom anonymous landing, all five existing UAMI roles,
   storage isolation, lifecycle, budget, and scale 0-1.

### Google registration

- Authorized JavaScript origin:
  `https://ca-irontrail-t5padq.ambitiousbush-1b702384.northeurope.azurecontainerapps.io`
- Authorized redirect URI:
  `https://ca-irontrail-t5padq.ambitiousbush-1b702384.northeurope.azurecontainerapps.io/.auth/login/google/callback`
- Store the client ID and secret only in the ignored private AZD environment
  and Key Vault-backed Container App secret path.
- Do not enable Google APIs, request offline access, or leave a downloaded
  client-secret file in either repository.

### Staged live acceptance

Revised 2026-08-01: the capacity ceiling is a flat five, so the former
"raise to two, then raise to five" steps are gone. **The acceptance gates
themselves are unchanged** — capacity is not permission, because every
non-owner member still needs a single-use invite.

1. Deploy Google at `maxUsers=5`; prove the owner still works and an unknown
   Google identity reaches only the invite gate with no durable app records.
2. Generate one private 72-hour code and enroll the Google canary.
3. With separate Microsoft and Google sessions, prove list/load/cache/export/
   delete/session isolation using distinct synthetic sentinels.
4. Suspend the canary, prove access denial after the bounded cache window,
   restore it without a new invite, and prove retained data is unchanged.
5. Clean all active synthetic data, leave owner plus canary active, leave zero
   unused invites, and issue no external tester code until steps 3 and 4 pass.

### Failure policy

- Any OAuth callback, immutable-identity, invite, suspension, isolation,
  secret, or unexpected-resource failure blocks tester access.
- Before enrollment, roll back to AAD-only and one user.
- After enrollment, suspend the canary before rolling back to AAD-only and one
  user. Preserve data and resources for diagnosis; never delete automatically.

### Current preparation state

- Application/IaC foundation: 107 tests pass; Ruff and Bicep are clean.
- The existing live reveal secret cannot be read back from Container Apps.
  A new private seed was generated that preserves the same target emoji/control
  pair and was stored only in the ignored AZD environment.
- Google-disabled AZD preview succeeds and applies no changes.
- The private configuration validator passes with Google disabled and refuses
  incomplete Google credentials when enabled.
- On 2026-07-25, the user created the dedicated `IronTrail Beta` External/
  Testing Google OAuth configuration and personally accepted the applicable
  Google terms and User Data Policy.
- The private `beta` AZD environment contains the Google web client ID and
  secret, Google is enabled, `maxUsers=5`, and narrow Stage C2 patch mode is
  enabled. The fail-closed validator verifies those values plus current AZD
  image/URL metadata without recording any credential value.
- The Stage C2 patch preserves the live image, traffic, registry, probes,
  existing secret references, owner settings, and budget. Budget changes are
  deliberately excluded from this auth-only rollout and require a separate
  approved infrastructure change.
- Provider-only deployment went live at `maxUsers=1`: Microsoft and Google are
  enabled, the retained Google canary reaches only the invite gate, and the
  Microsoft owner remains in the dashboard.

#### Canary enrolled — 2026-07-25, recorded 2026-08-01

The paragraph above stated "No invite was generated or redeemed". That was
written earlier the same day and was never updated. The live authorization
table shows otherwise, so the record is corrected here:

| Fact | Value |
|---|---|
| Google member enrolled | 2026-07-25 14:04 UTC, `role=member`, `status=active` |
| Invite used | one, redeemed, expired 2026-07-28 |
| Unused invites now | **zero** |
| Microsoft owner | `role=admin`, bootstrap claimed |
| Saved datasets | one, owned by the Microsoft owner; the Google member has none |

The invite was generated from the running app by the owner, so this is a
legitimate enrolment rather than a gap in the gate. Verified by reading
`IronTrailAuth` and `IronTrailData` directly.

**Consequence:** the beta has been running two real identities since
2026-07-25. On 2026-08-21 the owner accepted basic application visibility
isolation after the Google member could not see the owner's saved data. The
larger sentinel data-action and suspend/restore matrix below was not executed
and must not be represented as completed evidence.

#### User-ceiling revision (2026-08-01)

The staged `1 -> 2 -> 5` ceiling is replaced by a **flat ceiling of five**,
approved by the owner.

- The ceiling is not an enrollment. Every non-owner member still requires a
  single-use invite, and there are zero active invites, so raising it admits
  nobody by itself.
- The live Container App was found running `IRONTRAIL_MAX_USERS=2` while this
  plan still claimed `1`. `azd deploy` cannot change environment variables, so
  the drift predates the 2026-08-01 deployments and its origin is unknown.
  Moving to an explicit five supersedes the discrepancy rather than guessing
  which value was intended.
- The expanded sentinel, suspension, and restoration checks below remain
  available as optional hardening. Basic cross-account visibility is the
  accepted gate for the current two-member beta.

### Stage C2 validation checklist

- [x] All validation checks pass
  - [x] AZD installation, schema, environment, and authentication checks
  - [x] Private Stage C2 configuration guard with real Google values
  - [x] x64 Ruff and full pytest suite
  - [x] Bicep compilation and static least-privilege RBAC review
  - [x] AZD provision preview with the real private environment
  - [x] AZD package validation using the remote AMD64 build path
  - [x] Subscription template validation, what-if allowlist, policy, provider,
        and regional quota checks
  - [x] Tracked-file secret and personal-data scan

---

## 10. Health Integration Roadmap

### Samsung Health

The local Phase 3.1 foundation is useful but not production-ready:

- Parses Samsung ZIP data for heart rate, HRV, sleep, weight, steps, stress,
  and workouts.
- Builds daily and per-workout summaries plus recovery flags.
- Has 52 passing targeted tests and a synthetic sample.
- Is not wired into Streamlit, hosted storage, or the Coach.
- Has placeholders for workout reconciliation and Health Sync CSV.
- Has not been validated against a real Samsung export.
- Needs ZIP-bomb and memory-limit hardening before hosted upload.

Planned heart-rate surfaces:

- Recovery page with resting-HR, HRV, sleep, stress, and coverage trends.
- Per-workout average/max HR and time in zones.
- Time-overlap reconciliation between Hevy and wearable workouts.
- Relationships between recovery context and deterministic performance
  metrics.
- Aggregate recovery context in Coach reviews, with no raw samples.
- Observational language and a clear non-medical disclaimer.

### Google / Android Health Connect

- Do not build on the deprecated Google Fit APIs; support ends after 2026.
- Health Connect is an on-device Android API, not a cloud OAuth/REST service.
- After Samsung stabilizes the canonical health schema, design an Android
  companion that reads least-privilege Health Connect records and uploads
  normalized data through an authenticated API.
- A future small API service can run in the same Container Apps environment.
- Google Takeout may later provide manual legacy backfill.
- Google Health API is a separate future option for Fitbit/Pixel cloud data,
  not a substitute for arbitrary Health Connect data.

---

## 11. Autopilot Execution Contract

### Approved now: Stage A, code-first

Autopilot may proceed without further prompts to:

- Create `feature/azure-hosting` from `origin/main`, leaving local `main` and
  Samsung commit `334c530` untouched.
- Modify application code, tests, documentation, dependencies, Dockerfiles,
  AZD/Bicep definitions, and this plan.
- Run builds, linters, tests, container checks, Bicep compilation, and
  non-provisioning Azure validation.
- Make small logical commits.
- Push `feature/azure-hosting` after all code checks pass.

Autopilot must leave `scripts/spike_copilot_sdk.py` and
`scripts/test_pdf_output.pdf` untouched and uncommitted. It must not merge the
feature branch.

### Approved Stage B boundary

The user approved:

- The exact deployment configuration in
  [Confirmed deployment configuration](#confirmed-deployment-configuration).
- Ten bounded synthetic proof calls.
- Browser Companion billing inspection.
- Read-only Cost Management checks for up to 24 hours.
- Keeping the deployment after success.
- Keeping it deployed but making no further calls if the billing guardrail
  cannot be confirmed.

No website deployment is approved by this Stage B authority.

### Deferred: Stage C, website deployment

Only after the Foundry credit proof succeeds will the full Container Apps,
ACR, Storage, Key Vault, monitoring, auth, and budget deployment run.

### Hard stops

Autopilot must stop before:

- Creating any additional Azure resource during Stage A. The existing
  `rg-IronTrail`, `irontrail-resource`, and `irontrail` project are read-only
  dependencies during code work.
- Pushing Samsung Health code or real health/workout data.
- Exceeding the EUR 25/month plan.
- Bypassing a failed isolation, authentication, upload-safety, or AI-limit
  test.
- Changing repository visibility, adding a custom domain, merging to `main`,
  or deleting Azure resources.

---

## 12. Execution Checklist

### Phase 1: Planning

- [x] Analyze workspace and Git baseline.
- [x] Gather product, privacy, scale, budget, and retention requirements.
- [x] Confirm subscription and regions.
- [x] Check policy constraints.
- [x] Select AZD/Bicep recipe and architecture.
- [x] Validate resource limits and Foundry quota.
- [x] Estimate costs and define hard controls.
- [x] User approves Stage A code-first autopilot.

### Stage A: Code and deployment definitions

- [x] Establish a clean test/lint baseline.
- [x] Add local/cloud runtime modes and centralized auth guard.
- [x] Add per-user storage, retention, deletion, and export services.
- [x] Add Azure Foundry provider and enforce usage caps.
- [x] Harden uploaded CSV/ZIP handling.
- [x] Add Dockerfile, `azure.yaml`, and Bicep modules.
- [x] Configure Easy Auth, managed identity, RBAC, budgets, and monitoring.
- [x] Compile and validate Bicep/AZD without provisioning.
- [x] Push `feature/azure-hosting`; do not merge.

### Stage B: Foundry credit proof

- [x] Confirm remaining Visual Studio benefit.
- [x] Capture authoritative live token prices and prove the ten-call worst case is <= EUR 0.05.
- [x] Revalidate model, DataZoneStandard quota/capacity, RAI policy, and target.
- [x] Add and test the synthetic credit-proof script.
- [x] Validate the exact one-resource deployment payload.
- [x] Deploy `gpt-5-mini` at 10K TPM and verify its full configuration.
- [x] Verify quota changed by exactly 10K TPM.
- [x] Run a bounded synthetic call and record Azure request, token, quota, and
  billing evidence. The planned calls 2-10 were retired as unnecessary.
- [x] Check Cost Management and confirm the exact-account Foundry charge.
- [x] Record Stage B completion and make Stage C eligible for validation.

### Stage C: Full validation and website deployment - later explicit stage

- [x] Verify lifecycle prefixes; fix health probes, owner binding, session cleanup,
  Foundry minimal reasoning/zero retries, and owner-only settings.
- [x] Create the dedicated assigned Entra app and private bootstrap material.
- [x] Configure the private AZD `beta` environment.
- [x] Enforce the deployment preview allowlist.
- [x] Update this status to `Ready for Validation`.
- [x] Invoke `azure-validate` for the complete architecture.
- [x] Verify local and containerized application behavior.
- [x] Deploy fail-closed with Microsoft owner login; Google remains deferred.
- [x] Complete and verify the owner bootstrap checkpoint.
- [x] Keep automated two-identity isolation tests; defer live cross-user testing
  to Stage C2 before testers.
- [x] Verify opt-in persistence and 30/60-day expiry configuration.
- [x] Verify AI quotas, global disable behavior, and no Copilot credentials.
- [x] Record validation proof and set status to `Validated`.

- [x] Invoke `azure-deploy`.
- [x] Smoke-test the Azure-provided URL.
- [x] Confirm monitoring and cost alerts.
- [x] Record deployed endpoints and set status to `Deployed`.

### Final post-Stage-C landing-page revamp

- [x] Implement the private-beta landing page and server-side reveal state.
- [x] Add focused auth and reveal tests.
- [x] Verify desktop, mobile, keyboard, and reduced-motion behavior locally.
- [x] Revalidate Ruff, pytest, the production container, Bicep, AZD preview,
  packaging, providers, privacy boundaries, and live RBAC.
- [x] Deploy the `web` service only, preserving the manually managed reveal
  secret and environment reference.
- [x] Complete anonymous and authenticated live acceptance.
- [x] Record the final revision/image evidence, update project documentation,
  commit, and push without merging.

### Stage C2: Google OAuth and controlled tester access

- [x] Approve the Stage C2 design, user ceiling, canary, and access-management
  behavior.
- [x] Implement immutable Google identity binding and reversible member status.
- [x] Add conditional Google/reveal-seed IaC and staged user settings.
- [x] Pass the initial 93-test, Ruff, Bicep, and Google-disabled AZD preview
  baseline.
- [x] Accept Google Cloud Platform terms and create the dedicated OAuth client.
- [x] Run complete `azure-validate` checks with real private Google values.
- [x] Deploy provider-only mode at one user and prove the unknown-user gate.
- [x] Restore the lost private AZD environment and apply the five-user ceiling
  (2026-08-01).
- [x] Declare the owner Key Vault grant in IaC instead of a manual assignment.
- [x] Enrol the Google canary with a single private invite (2026-07-25, one
  invite redeemed, zero unused).
- [x] Accept basic live visibility isolation (2026-08-21): the signed-in Google
  member could not see the Microsoft owner's saved data.
- [ ] Optional expanded hardening — synthetic sentinel list/load/cache/export/
  delete checks and suspend/restore acceptance were not run.
- [x] Update evidence, commit, and push without merging to `main`.

---

## 13. Validation Proof

### Current operational verification (2026-08-21)

| Check | Result |
|---|---|
| Theme release | `aefa6a1` pushed/deployed; root and health HTTP 200; 273 tests passed |
| Basic two-account visibility | Owner accepted: active Google member could not see owner's saved data |
| Diagnostic RBAC | Exact temporary Storage Table Data Reader grant; no Blob role; assignment revoked after audit |
| Redacted beta audit | 2 active members, 0 invites, 1 dataset/profile; no identities or workout content emitted |
| Retention readback | Raw active through 2026-08-31; normalized active through 2026-09-30 |
| Coach capacity | `gpt-5-mini` 20K TPM; `gpt-5.6-luna` 30K TPM |
| Coach retries | Container App readback `IRONTRAIL_AI_MAX_RETRIES=2` |
| Live model smoke | One synthetic review and chat completed; one in-memory ledger outcome per logical call |
| Current suite | 301 tests passed; changed files Ruff-clean; Bicep and provider what-if passed |
| Runtime | Healthy revision, 100% latest traffic, min 0 / max 1 |

### Historical validation ledger

The rows below are retained as dated deployment evidence.

| Check | Command run | Result | Timestamp |
|---|---|---|---|
| Python lint | `ruff check .` | Pass | 2026-07-12 |
| Python tests | `python -m pytest -q` | 34 passed | 2026-07-12 |
| Container build | `docker build -t irontrail:stage-a .` | Pass | 2026-07-12 |
| Container health | Port 80 `/` and `/_stcore/health` | HTTP 200 | 2026-07-12 |
| Cloud image isolation | Non-root UID 10001; no `copilot` package | Pass | 2026-07-12 |
| Deployment architecture | AZD remote build targeting `amd64` | Schema pass | 2026-07-12 |
| Bicep compilation | `az bicep build --file infra/main.bicep` | Pass | 2026-07-12 |
| Azure template validation | `az deployment sub validate` with dummy auth values | Succeeded; no resources created | 2026-07-12 |
| AZD schema | `azd show --output json --no-prompt` | Pass | 2026-07-12 |
| Independent code review | Two review passes over auth, storage, AI limits, HTML, telemetry, container, and IaC | All findings resolved | 2026-07-12 |
| Privacy boundary | Raw data absent; Samsung code excluded; no introduced personal paths or credentials | Pass | 2026-07-12 |
| Stage B proof runner | `ruff check .`; `python -m pytest -q` | 53 passed | 2026-07-15 |
| Foundry deployment | Exact create-only ARM payload and full readback | Succeeded | 2026-07-15 |
| Foundry quota | `OpenAI.DataZoneStandard.gpt-5-mini` | 0 -> 10 of 300 | 2026-07-15 |
| Synthetic proof | Private resumable ledger | Stopped on accepted empty completion at call 1; no replay | 2026-07-15 |
| Azure Monitor call evidence | `AzureOpenAIRequests`, `InputTokens`, `OutputTokens` | HTTP 200; 1 request; 58 input; 300 output | 2026-07-15 |
| Foundry billing attribution | Authenticated Cost Management query filtered to `rg-IronTrail` | EUR 0.000585690382 on `irontrail-resource` | 2026-07-18 |
| Stage C final tests | `ruff check .`; `python -m pytest -q` | 68 passed | 2026-07-18 |
| Stage C Bicep | `az bicep build --file infra/main.bicep --stdout` | Pass | 2026-07-18 |
| Stage C production image | Docker build; root + `/_stcore/health`; UID/package inspection | HTTP 200; UID 10001; no Copilot SDK | 2026-07-18 |
| Stage C Entra app | Single tenant, assignment required, owner assigned, no Graph permissions | Pass; redirect intentionally absent | 2026-07-18 |
| AZD environment | Private `beta` values and secret-presence checks | Target/location/owner/authReady verified | 2026-07-18 |
| AZD auth/schema | `azd auth login --check-status`; `azd show --output json --no-prompt` | Pass | 2026-07-18 |
| AZD provision preview | `azd provision --preview --no-prompt` | Only approved web resources create; Foundry/RG skipped | 2026-07-18 |
| Subscription what-if | `az deployment sub what-if --no-pretty-print`; Stage C allowlist | Pass, including five exact symbolic UAMI roles | 2026-07-18 |
| Subscription template validation | `az deployment sub validate` | Succeeded | 2026-07-18 |
| AZD package | `azd package --no-prompt` | Pass | 2026-07-18 |
| Policy/provider/quota | Policy assignments, provider registration, North Europe Container Apps quota | Pass; West Europe-only restriction irrelevant; 20 environments available | 2026-07-18 |
| Static RBAC | UAMI role mapping for ACR, Blob, Table, Key Vault, Foundry | Five approved roles, one principal reference | 2026-07-18 |
| Privacy/secret boundary | Tracked-file scan, raw/processed inventory, ignored private AZD environment | No secret matches; only `.gitkeep` data tracked | 2026-07-18 |
| Predeployment baseline | Resources, RBAC, policy, provider, cost, Foundry deployment/quota | Two existing Foundry resources; one model; quota 10/300 | 2026-07-18 |
| First application publish | `azd deploy --no-prompt` | Stopped before publish: AZD requires canonical `linux/amd64`, not `amd64` | 2026-07-18 |
| Publish metadata fix | `linux/amd64`; Ruff/pytest; AZD schema/package/preview | 69 passed; package and preview pass | 2026-07-18 |
| First authenticated owner request | Microsoft login through Easy Auth | Failed closed: Storage firewall denied UAMI Table access | 2026-07-18 |
| Storage firewall correction | Public endpoint enabled; default action Allow; shared keys/public blobs remain disabled | 69 tests, Bicep, subscription validation pass | 2026-07-18 |
| Owner bootstrap identity normalization | Prefer immutable AAD object-ID claim over generic Easy Auth header | 70 tests; production image health passes | 2026-07-18 |
| Adherence slider live-UI fix | `ruff check .`; `python -m pytest -q`; synthetic Playwright interaction; Bicep; AZD preview/package; native container health | 74 passed; slider 16 -> 12 -> 8 with visible calendar contraction; Bicep/preview/package pass; HTTP 200, UID 10001, no Copilot SDK | 2026-07-18 |
| Application deployment | `azd deploy web --no-prompt` | Remote AMD64 build and publish succeeded; healthy revision received 100% traffic | 2026-07-18 |
| Live owner UI | Microsoft login, logout/re-login, page sweep, Adherence interaction | All seven routes rendered; session upload purged on logout; slider live-confirmed | 2026-07-18 |
| Live storage acceptance | Synthetic upload, managed-identity state checks, export, delete-selected, Delete All | Session-only wrote nothing; opt-in created one record/two blobs; export contained raw + normalized + manifest; final active state zero; four soft-deleted blobs | 2026-07-18 |
| Hosted Coach acceptance | Usage ledger plus Azure OpenAI metrics | Two manually initiated synthetic reviews completed with exactly two requests, 4,185 input and 1,381 output tokens; no additional automation call sent | 2026-07-18 |
| Live operations | Resource/RBAC/auth/storage/lifecycle/logging/budget/image checks | 11 approved resources; five UAMI roles; one healthy active revision; 0.25-GB/day logs; 30-day logs; EUR 25 budget at 40/80/100%; no recent log error/raw markers | 2026-07-18 |
| Landing-page code | x64 `ruff check .`; x64 `python -m pytest -q`; `git diff --check` | Ruff clean; 83 passed; diff clean | 2026-07-18 |
| Landing-page local UI | Headless Chromium against a managed temporary Streamlit server | Initial sign-in hidden; five fireworks; exact five-step reveal; mobile 390 px; reduced-motion animation disabled | 2026-07-18 |
| Landing-page production image | Native Docker build; root + `/_stcore/health`; UID/package inspection | HTTP 200; UID 10001; no Copilot SDK | 2026-07-18 |
| Landing-page AZD/Bicep | `azd show`; `az bicep build`; `azd provision --preview --no-prompt`; `azd package --no-prompt` | Schema/build/preview/package pass; no changes applied | 2026-07-18 |
| Landing-page release boundary | Live secret-reference, provider, tag, UAMI role, and `AcrPull` checks | Reveal secret remains referenced; one tagged web app; seven providers registered; five exact UAMI roles | 2026-07-18 |
| Landing-page application deployment | `azd deploy web --no-prompt` | Remote AMD64 build and publish succeeded in 2m26s | 2026-07-18 |
| Landing-page live anonymous UI | Fresh headless Chromium sessions against the Azure URL | Initial sign-in hidden; wrong sequence rejected; exact reveal succeeded; mobile 390 px; reduced motion disabled animation | 2026-07-18 |
| Landing-page live owner auth | Existing dedicated-browser Microsoft session through Easy Auth | Assigned owner reached the dashboard and account controls | 2026-07-18 |
| Landing-page live operations | Revision, traffic, probes, secret, image, RBAC, endpoint, and log checks | One healthy active revision at 100%; HTTP 200; seed reference preserved; five UAMI roles; zero error/privacy log markers | 2026-07-18 |
| Stage C2 authorization foundation | x64 `ruff check .`; x64 `python -m pytest -q`; `git diff --check` | Ruff clean; 100 passed; diff clean | 2026-07-18 |
| Stage C2 auth concurrency | Azure fake-table 409/412 retry, capacity, admin, legacy-row, suspension/restoration tests | Pass | 2026-07-18 |
| Stage C2 dual-provider local UI | Headless Chromium with `aad,google` | Both sign-in links reveal; mobile and reduced-motion behavior remain correct | 2026-07-18 |
| Stage C2 production image | Native Docker build; root + `/_stcore/health`; UID/package inspection | HTTP 200; UID 10001; no Copilot SDK | 2026-07-18 |
| Stage C2 disabled-provider IaC | Bicep build; private config validator; `azd provision --preview`; `azd package` | Pass; no changes applied | 2026-07-18 |
| Stage C2 independent review | Rubber-duck and bug-only diff review | Confirmation state, Azure parity/retries, actor revalidation, and disabled-secret validation findings resolved | 2026-07-18 |
| Stage C2 narrow patch | x64 Ruff; focused patch/config/what-if tests; Bicep build | Existing-resource patch preserves live image/traffic/registry/probes/secrets; 17 focused tests pass | 2026-07-25 |
| Stage C2 full quality suite | x64 `ruff check .`; x64 `python -m pytest -q`; `git diff --check` | Ruff clean; 108 passed; diff clean | 2026-07-25 |
| Stage C2 private configuration | Fail-closed private config validator; AZD image metadata/live-image comparison | Google credential presence, patch mode, `maxUsers=1`, HTTPS URL, and live image metadata all pass without printing values | 2026-07-25 |
| Stage C2 ARM validation | Direct ARM `deployments/validate` request using temporary private payload | Succeeded; no deployment applied; used because installed `az deployment sub validate` returned a response-consumption CLI error | 2026-07-25 |
| Stage C2 strict what-if | Provider-level `az deployment sub what-if`; `validate_stage_c2_whatif.py` | Pass; only Google secret/auth plus the intended Container App revision delta allowed | 2026-07-25 |
| Stage C2 AZD preview/package | `azd provision --preview --no-prompt`; `azd package --no-prompt` | Pass; all non-Container-App resources ignored; remote AMD64 package path passes | 2026-07-25 |
| Stage C2 policy/RBAC/quota | Policy/provider reads; North Europe quota; static role review; resource inventory | Providers registered; Security Center audit policy only; one of 20 managed environments used; no new roles or resources | 2026-07-25 |
| Stage C2 safety review | Two read-only rubber-duck passes | Narrow rollout, steady-state/capacity/rollback guard, and image preservation confirmed; budget intentionally immutable in this auth-only patch | 2026-07-25 |
| Stage C2 failed-provision recovery | Two failed `azd provision` attempts; live revision/auth/secret reads | Invalid reconstructed Key Vault URL and missing Key Vault reveal seed were fixed; neither failed attempt changed the live owner beta | 2026-07-25 |
| Stage C2 provider provision | `azd provision --no-prompt` | Narrow patch succeeded in 51 seconds; Google and reveal-seed secret references provisioned | 2026-07-25 |
| Stage C2 image publish | `azd deploy web --no-prompt` after `AcrPull` verification | Remote AMD64 deployment succeeded in 2m23s | 2026-07-25 |
| Stage C2 live provider acceptance | Anonymous root/health requests; Easy Auth inspection; Google canary and Microsoft owner browser sessions | HTTP 200; AAD + Google enabled with `openid email profile`; Google reached invite gate only; Microsoft owner dashboard retained; one healthy revision at 100% traffic | 2026-07-25 |
| Stage C2 live RBAC/logging | Managed-identity role reads; aggregate recent-log marker check | Exact AcrPull, Blob/Table Contributor, Key Vault Secrets User, and Foundry User roles present; zero severe log markers | 2026-07-25 |

---

The historical owner-beta full preview was not applied. Stage C2 instead uses a
narrow existing-resource patch that preserves the live Container App state and
adds only the Google secret/reference, provider configuration, bounded
revalidation setting, and staged user capacity. The existing cost budget is
intentionally not reconciled by this auth-only patch.

---

## 14. Stage C Deployment Result

| Item | Result |
|---|---|
| Website | `https://ca-irontrail-t5padq.ambitiousbush-1b702384.northeurope.azurecontainerapps.io` |
| Access | Microsoft-assigned owner only; bootstrap claimed; max users 5 (ceiling revised 2026-08-01; zero active invites) |
| Active revision | `ca-irontrail-t5padq--azd-1784384798` |
| Image | `crirontrailt5padq.azurecr.io/irontrail/web-beta:azd-deploy-1784384693` |
| Image digest | `sha256:85cc6220965746ad945ad4d913a8775b69973161eda7a0db228144d5b7ae60c7` |
| Scale | Consumption, min 0 / max 1, one healthy active revision |
| Storage final state | Zero active datasets and blobs; four synthetic test blobs soft-deleted for seven-day recovery proof |
| Foundry | `gpt-5-mini` `2025-08-07`, DataZoneStandard 10 of 300 quota |
| Cost visibility | EUR 0.000585690382 remains the latest attributed Cost Management row; website meters had not yet ingested |
| Release boundary | Feature branch only; Google, testers, Stage C2 isolation, and merge remain deferred |

The approved Coach smoke boundary was overtaken by manual acceptance: the owner
generated both weekly and monthly synthetic reviews before automation issued a
call. Both ledger rows completed and Azure Monitor recorded exactly two
requests. No retry or further model request was sent.

### Final private-beta landing release

| Item | Result |
|---|---|
| Website | `https://ca-irontrail-t5padq.ambitiousbush-1b702384.northeurope.azurecontainerapps.io` |
| Anonymous entry | Private-beta launch screen with five fireworks, mobile styling, and reduced-motion support |
| Discovery interaction | Five rotating emojis and a server-seeded secondary-control sequence; wrong sequences remain closed |
| Security boundary | The sequence reveals sign-in only; Easy Auth, owner assignment, application authorization, and invite validation remain server-side |
| Active revision | `ca-irontrail-t5padq--azd-1784390346` |
| Image | `crirontrailt5padq.azurecr.io/irontrail/web-beta:azd-deploy-1784390221` |
| Image digest | `sha256:17777a559907a64eefea83a84253cfc069f851e666e5ff5871b3449dddb40b5f` |
| Runtime | One healthy active revision, 100% traffic, min 0 / max 1, root and health HTTP 200 |
| Release boundary | Feature branch only; Google, testers, Stage C2 isolation, and merge remain deferred |

---

## 15. Files to Generate

| File/component | Purpose | Status |
|---|---|---|
| `.azure/deployment-plan.md` | Deployment source of truth | Complete |
| `azure.yaml` | AZD service definition | Complete |
| `infra/main.bicep` and modules | Azure resources, roles, lifecycle, budgets; reference existing Foundry resources | Complete |
| `Dockerfile`, `.dockerignore` | Reproducible Streamlit container | Complete |
| `iron_trail/auth.py` | Easy Auth identity normalization and invite guard | Complete |
| `iron_trail/beta_landing.py` | Private-beta launch page and cosmetic reveal state machine | Complete |
| `iron_trail/cloud_storage.py` | User-partitioned Blob/Table persistence | Complete |
| `iron_trail/coach/providers/azure_foundry.py` | Hosted AI provider | Complete |
| `scripts/foundry_credit_proof.py` | Private-ledger Stage B deployment, call, quota, and cost proof runner | Complete |
| `iron_trail/usage_limits.py` | Per-user/global AI reservation ledger | Complete |
| Tests | Auth, isolation, retention, uploads, AI limits | Complete |

---

## 16. Git and Release Boundary

- Do not push the Samsung commit yet.
- Do not amend or squash the existing Samsung commit.
- Do not commit the two old untracked diagnostic artifacts.
- Create `feature/azure-hosting` from `origin/main`, not from local `main`, so
  the paused Samsung commit is excluded.
- Push the validated feature branch, but do not merge it.
- Make Azure work in small logical commits.
- No force push.
- Any future Samsung push contains source, tests, lookups, and synthetic data
  only. Real exports remain local and ignored.

---

## 17. Next Step

**The canary is already enrolled.** A Google member has been active since
2026-07-25 alongside the Microsoft owner, with zero unused invites outstanding.
Basic live visibility isolation is accepted: the Google member could not see
the owner's saved data. Do not rewrite that observation as stronger evidence
than was collected.

Next operational work:

1. Monitor retention, member/invite state, usage, revision health, retries, and
   Foundry capacity with the default-off diagnostic workflow in
   `docs/agents/azure-operations.md`.
2. Back up the reconstructible non-secret AZD environment key names so another
   local `.azure/beta/.env` loss does not require manual archaeology.
3. Before a future higher-risk rollout, optionally run the synthetic
   list/load/cache/export/delete and suspend/restore matrix. Record it only if
   actually executed.

# Plans: NativeLink Self-Hosted Setup

Design only. There is no billing code and no Marketplace listing.

## Where this sits

| | Open Source | **Cache (this App)** | Fleet (Enterprise) |
|---|---|---|---|
| NativeLink | yes, self-hosted | yes, self-hosted | yes |
| Setup | by hand | **one pull request per repository** | assisted |
| Admin UI, build dashboards, SSO, autoscaling, MCP server, support | no | **no** | yes |
| Licence for one deployment shared by a team in production | no (needs Enterprise today) | **proposed: yes, one cache deployment, one region; no remote execution** | yes |
| Where certificates and checks run | customer | **customer's own Actions; the App never holds a CA key or client key** | customer or assisted |

The self-serve plans make a single self-hosted cache easy to adopt and keep running. They do not include anything on the Enterprise list. Customers who need dashboards, SSO, or autoscaling move to Enterprise.

## Free plan

For: a developer or small team trying a shared cache.

- The setup pull request: CI workflow, Copilot agent setup steps, `.bazelrc` settings.
- The build receipt on every pull request: hit rate, actions executed vs cached, wall time, and the measured wall-time difference against the repository's last cold build, for that build only. No estimates.
- "Test connection": a workflow in the customer's repository calls GetCapabilities with the repository's own client certificate. (The prototype runs this check from the App's server with a pasted bundle. That moves into the customer's workflow before any listing, so the App never receives a private key.)
- Any number of repositories.

## Cache plan ($250 a month or $2,500 a year)

For: the engineer who owns the build at a team on Bazel and GitHub Actions that must self-host its cache, without a platform team. Teams that need remote execution in production, more than one deployment or region, or air-gapped sites buy a Fleet tier, priced per vCPU from $10,625 a year, self-hosted or managed by NativeLink in the customer's cloud account (Task 1 pricing doc in the proposal repo).

**Phase 1 (Stage C): the licence alone.** The production licence for one deployment at a published price through Stripe, with no sales call. No operations are bundled: certificate renewal and health checks look like an SLA to a customer, and a 7-person team should not sell that before Gate B shows support under 4 hours a week.

**Phase 2, after Gate B, with an owner and an estimate.** What it adds, all delivered in GitHub (comments, check summaries, issues, email), never as an admin UI:

1. **Receipt history across pull requests.** The receipt compares this build with the last 30 builds on the default branch: hit-rate trend, regressions called out. Free receipts show one build only.
2. **Credential lifecycle.** A client certificate per repository and per agent platform, renewed before it expires (30-day lifetime today, `deploy/scripts/certs.sh`) and revoked on request. Issuance runs where the customer keeps the CA: a scheduled workflow with the CA key in the customer's own secret store, or a job on the cache host. The App opens the pull request that sets this up and reads its results. It never holds the CA key or a client key. Today an operator does this by hand with `make client` and a restart for revocation (`deploy/README.md`, Rotation).
3. **Cache health checks.** A scheduled workflow in the customer's repository calls GetCapabilities with the repository's client certificate and opens an issue when the cache is unreachable, its certificate is near expiry, or the hit rate on the default branch drops below a threshold. The App does not connect to the customer's cache.
4. **Configuration upkeep.** When the pinned nativelink-action, Bazel, or the receipt action has a new release, the App opens an update pull request.

Not in any self-serve plan: an admin UI, build dashboards, SSO, autoscaling, an MCP server, or a support SLA.

## Licence: the decision this plan depends on

NativeLink's pricing page says: "Metrics and remote persistent workers are Business Source Licensed, so sharing one deployment across a team in production needs an Enterprise licence" ([pricing](https://nativelink.com/pricing), read 2026-12-02). The licence page says the same modules in shared, production or commercial use need "NativeLink Enterprise or a separate commercial license", which it calls "intentionally very inexpensive", priced on request ([license](https://nativelink.com/license), read 2026-12-03). So the two pages disagree, and the cheaper option has no published price. A free App that sets up a team cache sits on that line.

**Proposal, for Trace Machina and counsel to decide:** the Cache plan becomes the published, self-serve way to buy that separate licence for caching: one shared cache deployment in one region. Remote execution in production, more deployments or more regions need Fleet. Any paying organization over 15 members is routed to sales, so a Fleet deal is not traded for a monthly plan. The free plan stays for evaluation and for single-developer use. Until this is decided, the App's setup PR should link the licence terms.

## Guardrails so self-serve does not replace an Enterprise deal

- **Relation to the existing licence:** the paid plan bundles the existing separate commercial licence for one deployment, with a published price, instead of a quote. Above the cap, teams buy the separate licence or Enterprise the way they do today.
- **Scope, not headcount:** one shared cache deployment of up to 2 TB in one region, caching only, no multi-entity use. The terms state the scope; a headcount cap would be unenforceable and blurs as agents author more commits.
- **Early signal, not after the fact:** at install, the App records the installing organization's public member count and whether it is on the Enterprise target list. Any paid team whose organization shows more than 15 members is flagged the same day.
- **Handoff:** flagged teams go to whoever quotes Enterprise today (the pricing page says quotes come from "the engineers who build NativeLink") within 2 business days, with the team's receipts as context.
- **Who decides:** the price, the cap and the bundle are the CEO's call with counsel. Product proposes them and owns the numbers above.
- **Gate:** Gate C (roadmap) passes only with zero Enterprise deals lost to self-serve, tracked by CRM tags on lost deals.

## Price hypothesis

To be tested, not decided:

- **Flat rate, $250 a month or $2,500 a year per organization**, with a 14-day free trial. It includes the production licence for one cache deployment. Test $100, $250 and $500 a month with stalled installs.
- **Why flat, not per seat:** the value scales with build volume and repository count, not with seats. GitHub Marketplace's per-unit pricing charges "for each user in an organization", which would tax hiring rather than usage.
- **Market, not anchor:** hosted caches are free (BuildBuddy, Aspect) or about $180–330 a month for a 25-engineer team at Aspect's list price. The one hand-sold licence ($6K, with onboarding and a Slack channel) shows teams pay for the licence; it is a data point, not the price. A monthly card price lets a team lead buy without procurement. The reference deployment costs about $25 a month to run (`deploy/README.md`), so the price is for the licence and the operator's time, not the infrastructure.
- **Validate before pricing:** whether teams value history (1) or credential lifecycle (2) more. If (2), the price can sit higher.

## How GitHub Marketplace would carry it

From docs.github.com, checked 2026-12-01 (docs/RECON.md Q7):

- **Plan types:** "free, flat rate, or per-unit". This design uses one free plan and one flat-rate plan. Trials are "a fixed length of 14 days".
- **Publisher:** paid apps "must be owned by an organization that is a verified publisher" (2FA and a verified domain). The listing would belong to Trace Machina's organization, not this prototype's account.
- **Billing work for the App:** handle `marketplace_purchase` events (purchase, upgrade, downgrade, cancellation, trial), support monthly and annual billing, and finish financial onboarding. GitHub bills the customer.
- **Fee:** GitHub keeps 5% and remits 95%. Payout follows a month with at least $500 in revenue.
- **Install count:** GitHub Apps "should have a minimum of 100 installations" before paid plans. The free plan is how the App gets there.

Plan enforcement would key off the installation's Marketplace plan, read from the purchase event, and gate features 1 to 4 above.

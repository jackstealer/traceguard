# TraceGuard User Guide

## Roles

| Role | Can |
|---|---|
| admin | Everything, including users, rule and scoring edits, dataset deletion, retention purge and the full audit log |
| investigator | Import data, generate synthetic data, run detection, create and manage investigations |
| reviewer | Review alerts (status, feedback), open investigations, add notes, record conclusions, generate reports |
| viewer | Read datasets, transactions, graphs, alerts and dashboards. No access to investigations |

On the sign-in page choose **Admin** for an admin account and **User** for every other role. The choice grants nothing: an
account signs in only through the form that matches its role.

The first account created becomes admin. Admins add other users under **Settings → Users & roles**.

## Typical workflow

1. **Get data.** Use **Datasets → Create & import** to upload CSV/Parquet, or the **Scenario Lab** to
   generate synthetic data. The dataset picker in the header selects the dataset that most pages use.
2. **Check quality.** On **Datasets**, click a dataset name to see field completeness, distributions,
   rejected rows and per-import validation reports (CSV download).
3. **Run detection.** In the **Alert Center**, choose a scope (whole dataset, date range or specific
   accounts) and click **Run detection**. The run records the rule versions and weights it used.
4. **Review alerts.** Open an alert. **Why was this flagged?** lists the triggered indicators (core and
   context-only), the four separate scores and their contributions, missing information, alternative
   explanations, supporting transactions and immutable evidence records. Set a status and give
   structured feedback. A false-positive verdict needs an explanation.
5. **Group work.** The Alert Center suggests groups of alerts whose flagged accounts overlap. Group
   them, or tick alerts and choose **Create investigation**. The original alerts stay traceable.
6. **Investigate.** The workspace shows the overview, an interactive graph (date filter, search, hide,
   PNG export), the transaction timeline, evidence explorer, notes (with transaction references),
   audit log, conclusion form and Copilot.
7. **Replay.** **Transaction Replay** animates money movement chronologically. Click any event to
   inspect the stored record and its provenance.
8. **Conclude and report.** Record a conclusion with reasoning. *Inconclusive* is a valid outcome,
   and you can mark that you disagree with the automated result. Export PDF, CSV or JSON.

## Importing your own files

Required canonical fields: `transaction_id`, `from_account_id`, `to_account_id`, `timestamp` and
`amount`. Optional fields: `currency` (otherwise a default you choose), `transaction_type`, `channel`
(UPI/IMPS/NEFT/RTGS/... are normalised), `status`, `device_id`, `merchant_id` and `reference`.

- Timestamps with an offset (`+05:30`, `Z`) keep it. Naive timestamps are read in the timezone you
  choose (default Asia/Kolkata). Everything is stored in UTC.
- Rejected rows are listed with their row number, field, error code and value. Nothing is silently
  dropped.
- Re-uploading the same file, or overlapping files, never duplicates transactions. Existing
  transaction IDs are skipped.
- A second upload of kind *Account attributes* adds account type, opening date, customer ID, country,
  institution and device. Account types matter: merchant and business accounts are excluded from
  several rules.
- Columns that look like ground-truth labels (`is_sar`, `isFraud`, `label`, ...) are excluded.

## Network Intelligence

The modes are: overview (most active accounts, optionally only accounts in alerts), account
neighbourhood, forward money tracing, and paths between two accounts. A path is marked when
time-ordered transfers along it exist. Double-click a node to expand it. Use **Collapse leaves** and
**Hide** to declutter the view. Each response is capped at 400 nodes so the browser stays responsive.

## Scenario Lab

Choose a preset or custom sizes, then set pattern counts and a seed. **Run detection + evaluate** runs
the current rules, then compares the results with the labels. Detection never sees the labels.
Metrics are computed per account. Accuracy is not reported. Use the export button to download the
generated data and the separate labels file.

## Copilot

The copilot answers from stored records only. Facts list their citations. Interpretations are
labelled as interpretations. Missing information is listed. It declines decisions such as
blocking an account or judging guilt.

## Your account and sign-in security

- **Settings → My account** lets you change your password (10–72 characters). Changing it signs out your other sessions.
- Turn on **two-factor authentication**: choose *Set up authenticator app*, add the shown key to an authenticator
  app (Google/Microsoft Authenticator, 1Password…), and confirm with the 6-digit code. From then on sign-in asks
  for a code after your password. If you lose the device, an admin can reset it.
- Five wrong passwords in a row lock the account for 15 minutes. An admin can unlock it sooner.

## Working the alert queue

- Detection runs in the background: after *Run detection* you can keep working; the result appears when it finishes.
  Only one run per dataset can be active at a time.
- Tick alerts (or the header box for the whole page) to **bulk** change status or assignee.
- **Assigned to me** shows your queue. **Overdue** shows open alerts past their review deadline: by default
  7 days for high, 14 for medium and 30 for low priority. The Overview shows the overdue count.
- Under **Settings → Automation** an investigator can make detection run automatically after every import.

## Watchlists

**Settings → Watchlists & screening** holds account identifiers to screen against (sanctions, internal
blocklists, law-enforcement requests). Add entries one by one or upload a CSV with an `identifier` column.
Each detection run checks every account in the dataset; a match becomes a high-priority "Watchlist match" alert,
or is added to an existing alert for that account. A match is on the identifier only: confirm who holds the
account before acting.

## Administration (admins)

- **Users & roles**: create users, change roles, disable/enable, reset passwords and two-factor. Role changes and
  disabling take effect immediately (the user is signed out). The last active admin cannot be removed.
- **Audit trail**: download the complete audit log as CSV.
- See [deployment.md](deployment.md) for TLS, backups, monitoring and retention scheduling.

## Teams and data access (admins)

**Settings → Teams & data access**: create a team and tick its members. Then, with a dataset selected, use
**Automation → Visible to** to restrict it to one team. Members and admins see it; everyone else gets "not found"
for the dataset and everything in it (alerts, transactions, investigations, reports). Datasets without a team are
visible to all users.

## Four-eyes closure

Closing a **high-priority** alert (configurable with `FOUR_EYES_PRIORITIES`) does not close it straight away: it is
marked *awaiting second approval*. Another reviewer opens the alert and chooses **Approve closure** or **Reject**.
The person who asked cannot approve their own request. Tick **awaiting approval** in the alert filters to see the queue.

## Same party in other datasets

An account profile shows **Same party elsewhere**: accounts in other datasets (that you can see) with the same
account identifier, the same customer identifier or a shared device, with a confidence and the reasons. Treat
these as leads and confirm identity before acting.

## Regulatory filing drafts

On an investigation, **STR draft (FIU-IND)** and **SAR draft (FinCEN)** download a pre-filled JSON draft organised
like the official form: narrative, indicators, accounts, transactions, an indicative filing deadline and a list of
`fields_to_complete` (customer identity, branch, officer details). Fill the reporting entity and principal officer
once in the server settings (`REPORTING_ENTITY_*`, `PRINCIPAL_OFFICER_*`). A compliance officer must review the
draft and file it through FINnet or BSA E-Filing; TraceGuard does not submit anything.

### E-filing files

**E-file** opens a form with the fields only your institution knows (filer TIN and TCC, subject identity, KYC
details, fund flow). Fields marked * are required. **Save progress** stores your entries, encrypted, with the
investigation. **Validate and download** lists anything missing; when the filing is complete it downloads:

- **FinCEN SAR**: a BSA E-Filing batch XML file, already checked against FinCEN's schema. Upload it in BSA
  E-Filing and keep the acknowledgement FinCEN returns.
- **FIU-IND STR**: a FINGate 2.0 pack (zip) with KC1/KC2 (KYC), GT1 (transactions in INR) and GS1 (grounds of
  suspicion and narration). Upload through FINGate; check the headers against your FINGate template the first time.

Each download is stored under the investigation's reports with its SHA-256 hash. After uploading a SAR in BSA
E-Filing, use **Import acknowledgement** in the same panel with the XML FinCEN sends back: TraceGuard records
the BSA ID, whether it was accepted, and any FinCEN error codes to correct.

## Real-time scoring (admins / integrators)

**Settings → Real-time scoring API keys** creates a key bound to the selected dataset (shown once). Systems then call:

```
POST /api/v1/score
X-API-Key: tg_...
{"transaction": {"from_account": "A1", "to_account": "B7", "amount": "95000", "currency": "INR"}}
```

The answer has `risk_score` (0–100), `risk_band`, `recommendation` (`review` or `no_action`) and the indicators
that added points. It is a triage signal, never a block decision.

## Directory provisioning (SCIM)

Admins can let the company directory (Okta, Entra ID) manage accounts: create an API key with use "SCIM
provisioning" in Settings and give it, with the address `https://<host>/api/scim/v2`, to your identity team.
Directory groups appear as teams. Admin rights are still granted in TraceGuard.

## Single sign-on

If your administrator configured OIDC, the sign-in page shows **Sign in with SSO**. New SSO users get the
default role (viewer unless changed) until an admin promotes them. Two-factor codes are then handled by your
identity provider, not by TraceGuard.

With Google sign-in, the page shows **Continue with Google** and a **Create account** tab. Your first Google sign-in
requests an account, which an administrator approves under **Users & roles**, or opens your existing TraceGuard account if it has the same email address. If you turned on
two-factor sign-in, you still enter your code.

## Saved filters and page size

In the Alert Center, set the filters you use often and click **Save current** to name them; pick them later
from **Saved filters**. Choose 25–200 alerts per page. Both are remembered in this browser only.

## Using TraceGuard on a phone or tablet

Below tablet width the menu moves behind the **☰** button at the top left and wide tables scroll sideways.
The network graph is easier to use on a larger screen.

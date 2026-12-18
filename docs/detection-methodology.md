# TraceGuard Detection Methodology

TraceGuard ranks **leads for human review**. A score is not a probability that anyone is
involved in crime, and no single indicator is treated as sufficient on its own.

## 1. Principles

1. **Explainable**: every alert lists the indicators that fired, the transactions behind
   each, the parameters used, and how each indicator contributed to the ranking.
2. **Reproducible**: a detection run stores the dataset version, every rule version and
   parameter set, the scoring-weight version and any model version. Re-running with the
   same inputs gives the same alerts.
3. **Versioned rules, not hard-coded thresholds**: rule parameters live in the
   `detection_rules` table. Editing a rule creates a new version; old runs keep pointing at
   the version they used.
4. **Corroboration over single signals**: relationship signals (shared device, shared
   identifier) are context. They raise evidence strength only when another, independent
   indicator also fires on the same accounts.
5. **Alternative explanations are shown**: each rule type declares benign explanations
   (payroll, family accounts, merchant settlement, shared office Wi-Fi, ...) that appear in
   the "Why was this flagged?" panel.
6. **No label leakage**: synthetic ground truth is only read by the evaluation service.

## 2. Rule types (initial release)

| Rule key | Category | What it looks at | Main parameters |
|---|---|---|---|
| `fan_in` | Network pattern | Many distinct senders into one account within a window | window_hours, min_counterparties, min_total |
| `fan_out` | Network pattern | One account paying many distinct receivers within a window | window_hours, min_counterparties, min_total |
| `pass_through` | Network pattern | Funds received then largely sent onward quickly (intermediary) | window_hours, min_ratio, min_amount |
| `chain` | Network pattern | Time-ordered multi-hop path A->B->C->D with similar amounts | max_hop_hours, min_hops, amount_tolerance |
| `cycle` | Network pattern | Funds returning to origin through a directed cycle in a window | max_length, window_hours, min_amount |
| `repeated_pair` | Account behaviour | Unusually many transfers between the same pair | min_count, window_days |
| `velocity_spike` | Temporal | Transaction count in a recent window far above the account's own baseline | baseline_days, recent_days, robust_z |
| `dormant_reactivation` | Temporal | Long inactivity followed by a burst | dormant_days, burst_count, burst_window_days |
| `counterparty_surge` | Temporal | Sudden rise in distinct counterparties vs baseline | baseline_days, recent_days, ratio |
| `shared_device` | Relationship (context) | Several accounts linked to one device or identifier | min_accounts |
| `new_connection_bridge` | Relationship | Previously separate components becoming connected | lookback_days |
| `statistical_outlier` | Anomaly | Isolation Forest / robust z-score on account features | contamination, features |

Baselines use the account's **own** history, with median and MAD (robust z-score) rather
than mean and standard deviation, so a few large payments do not distort them. Accounts
with too little history get a reduced completeness score instead of a guessed baseline.

## 3. Four separate measures per alert

| Measure | Meaning | How it is computed |
|---|---|---|
| Detection severity (0-100) | How far the pattern deviates from the rule's threshold | Per-rule severity function on the observed value vs threshold, capped |
| Evidence strength (0-100) | How many *independent* indicators agree | Weighted count of distinct indicator categories on the same account set; context-only signals add little unless corroborated |
| Data completeness (0-100) | How much of the data the rules need is present | Share of required fields populated and history length vs baseline window |
| Investigation priority | Ordering for the queue | Configurable weighted combination of the three above (weights versioned in `scoring_configs`) |

The UI always shows the four separately, plus the per-component breakdown.

## 4. Evidence records

Each `alert_evidence` row holds: rule key and version, indicator name, the transaction or
account it points at, a human-readable reason rendered from the rule's explanation
template, the computed values (`details`), and provenance (dataset ID and version, import
job, source record ID). Evidence rows are immutable; reviewer feedback is stored
separately.

## 5. Machine learning stages

1. **Statistical baseline** (Phase 7): rolling counts and amounts, robust z-scores,
   counterparty counts.
2. **Unsupervised** (Phase 7): Isolation Forest on account-level features (degree,
   in/out ratios, velocity, pass-through ratio, betweenness where affordable). Outputs a
   ranked outlier indicator with feature contributions approximated by per-feature
   deviation.
3. **Supervised** (Phase 10, synthetic data only): gradient-boosted trees with a
   **temporal** split and connected-component grouping so the same network never appears
   in both train and test. Feature importance shown. Only used for experiments in the
   Scenario Lab, never for production alerting without explicit enabling.

## 6. Evaluation

Accounts are the evaluation unit. Metrics: precision, recall, F1, PR-AUC, precision@K,
recall@K, confusion matrix, missed patterns, runtime. Accuracy is not reported as a primary
metric because the classes are heavily imbalanced. Results on synthetic data say nothing
about real-world performance; the UI states this next to every metric.

## 7. Implementation notes (as built)

- **Alert unit.** Findings are grouped by their *primary account* (for example the collection
  account in a fan-in, or the first receiver in a chain). An alert is created only if at least one
  non-context indicator fired. Context findings (shared device, new-connection bridge, Isolation
  Forest) attach to that account's alert, add evidence points and never set severity.
- **Flagged vs related accounts.** Each finding lists the accounts that exhibit the behaviour:
  pass-through onward recipients, fan-out receivers, chain hops, cycle members, and the onward
  counterparties of a dormant account's burst. Fan-in senders are *related*, not flagged, because
  they are usually the people paying in. Evaluation counts flagged accounts.
- **Type exclusions.** By default, fan-in/out, pass-through and the temporal rules ignore accounts
  whose type is `merchant` or `business`. Without this, monthly payroll and merchant takings look
  like spikes. These are rule parameters, editable and versioned like any other.
- **Split onward transfers.** Pass-through compares *cumulative* outflow with inflow over the
  window, so splitting an onward transfer into parts does not hide it.
- **Dormancy.** A long gap between the account's opening date and its first transaction counts as
  dormancy.
- **Tuning evidence.** With the defaults, the `normal_only` preset produces 0 alerts (enforced by a
  test). On the `small`/`medium`/`large` presets, account-level precision was 0.96–0.99 and recall
  0.89–0.99 (see README benchmarks). The labels were never used inside detection.

## 8. Known limitations

* Thresholds are illustrative defaults, not calibrated on real banking data.
* The synthetic generator encodes our own assumptions about patterns, so rules tuned on it
  can look better than they would on real data.
* Cross-currency totals are never combined without an explicit, dated conversion table;
  per-currency figures are shown instead.

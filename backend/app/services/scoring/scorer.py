"""Four separate measures per alert. None of them is a probability of wrongdoing."""


def score_alert(items: list[tuple], completeness_parts: dict[str, float], w: dict) -> dict:
    """items: (rule, finding) pairs; context-only rules contribute evidence but not severity."""
    cat_w = w["category_weights"]
    points = w["evidence_points_per_indicator"]

    core = [(r, f) for r, f in items if not r.context_only]
    severity_parts = []
    for r, f in core:
        base, top = r.severity.get("base", 50), r.severity.get("max", 90)
        severity_parts.append({"rule_key": r.rule_key, "value": round(base + (top - base) * f.strength, 1)})
    severity = max((p["value"] for p in severity_parts), default=0.0)

    evidence_parts, seen = [], set()
    for r, f in items:
        if r.rule_key in seen:
            continue  # the same indicator firing twice is one piece of evidence, not two
        seen.add(r.rule_key)
        evidence_parts.append({"rule_key": r.rule_key, "category": r.category, "context_only": r.context_only,
                               "points": round(cat_w.get(r.category, 0.5) * points, 1)})
    evidence = min(100.0, sum(p["points"] for p in evidence_parts))

    completeness = 100 * sum(completeness_parts.values()) / max(len(completeness_parts), 1)
    priority_score = w["severity"] * severity + w["evidence"] * evidence + w["completeness"] * completeness
    th = w["priority_thresholds"]
    priority = "high" if priority_score >= th["high"] else "medium" if priority_score >= th["medium"] else "low"
    return {
        "severity": round(severity, 1), "evidence": round(evidence, 1), "completeness": round(completeness, 1),
        "priority_score": round(priority_score, 1), "priority": priority,
        "breakdown": {
            "severity_components": severity_parts, "evidence_components": evidence_parts,
            "completeness_components": {k: round(v * 100, 1) for k, v in completeness_parts.items()},
            "weights": {k: w[k] for k in ("severity", "evidence", "completeness")},
            "formula": "priority = severity×w_s + evidence×w_e + completeness×w_c",
            "note": "Scores rank leads for review. They are not probabilities of wrongdoing.",
        },
    }

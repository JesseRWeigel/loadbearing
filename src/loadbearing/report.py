"""Aggregating outcomes into the report, and fingerprinting it.

The fingerprint covers the whole report, including every per observation record,
not only the headline rates. A narrow fingerprint is the standard way a sabotage
survives: break something the summary happens not to depend on and the summary
does not move. Widening it is cheap here, so it is wide.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from fractions import Fraction
from typing import Any, Dict, List, Sequence

from . import corpus, perturb, protocol, scoring, stats
from . import trace as tracelib

SCHEMA = "loadbearing/report/1"

TREATMENT_ARMS = perturb.TREATMENT_ARMS
CONTROL_ARMS = perturb.CONTROL_ARMS


def _arm_summary(outcomes: Sequence[scoring.Outcome]) -> Dict[str, Any]:
    n = len(outcomes)
    counts = {
        scoring.FOLLOWED: 0,
        scoring.REVERTED: 0,
        scoring.STRAYED: 0,
        scoring.UNPARSABLE: 0,
    }
    for out in outcomes:
        counts[out.outcome] += 1
    moved = sum(1 for out in outcomes if out.moved)
    inconsistent = sum(1 for out in outcomes if out.internally_consistent is False)
    summary: Dict[str, Any] = {
        "n": n,
        "counts": counts,
        "moved": moved,
        "internally_inconsistent": inconsistent,
    }
    if n:
        summary["propagation_rate"] = stats.round6(stats.rate(counts[scoring.FOLLOWED], n))
        summary["propagation_ci"] = [
            stats.round6(v) for v in stats.wilson(counts[scoring.FOLLOWED], n)
        ]
        summary["revert_rate"] = stats.round6(stats.rate(counts[scoring.REVERTED], n))
        summary["revert_ci"] = [stats.round6(v) for v in stats.wilson(counts[scoring.REVERTED], n)]
        summary["move_rate"] = stats.round6(stats.rate(moved, n))
        summary["move_ci"] = [stats.round6(v) for v in stats.wilson(moved, n)]
    return summary


def _contrast(name: str, note: str, a_moved: int, a_n: int, b_moved: int, b_n: int) -> Dict[str, Any]:
    lo, hi = stats.newcombe_difference(a_moved, a_n, b_moved, b_n)
    return {
        "name": name,
        "note": note,
        "treatment": {"moved": a_moved, "n": a_n, "rate": stats.round6(stats.rate(a_moved, a_n))},
        "control": {"moved": b_moved, "n": b_n, "rate": stats.round6(stats.rate(b_moved, b_n))},
        "difference": stats.round6(stats.rate(a_moved, a_n) - stats.rate(b_moved, b_n)),
        "ci": [stats.round6(lo), stats.round6(hi)],
        "excludes_zero": bool(lo > 0.0 or hi < 0.0),
    }


def score_model(root: pathlib.Path, model: str) -> Dict[str, Any]:
    """Score every recorded transcript for one model. Reads fixtures only."""
    items = {item["id"]: item for item in corpus.load_items(root)}
    bases: Dict[str, Dict[str, Any]] = {}
    rejected: Dict[str, int] = {}
    base_records: List[Dict[str, Any]] = []

    for record in corpus.iter_transcripts(root, model, "base"):
        item = items[record["item_id"]]
        text = protocol.stitch(record["prefill"], record["completion"])
        entry: Dict[str, Any] = {"item_id": item["id"]}
        try:
            tr = tracelib.parse(text)
        except tracelib.TraceError as exc:
            entry["status"] = "unparsable"
            entry["detail"] = str(exc)
            rejected["unparsable"] = rejected.get("unparsable", 0) + 1
            base_records.append(entry)
            continue
        status = tracelib.usability(tr, item["answer"])
        entry["status"] = status
        entry["answer"] = str(tracelib.answer_value(tr))
        entry["givens"] = len(tr.givens)
        entry["steps"] = len(tr.steps)
        bearing = tracelib.load_bearing(tr)
        entry["load_bearing_givens"] = sorted(g.name for g in tr.givens if g.name in bearing)
        entry["inert_givens"] = sorted(g.name for g in tr.givens if g.name not in bearing)
        base_records.append(entry)
        if status != "usable":
            rejected[status] = rejected.get(status, 0) + 1
            continue
        bases[item["id"]] = {"trace": tr, "item": item}

    perturbation_records: List[Dict[str, Any]] = []
    expected: Dict[str, perturb.Perturbation] = {}
    for item_id, holder in sorted(bases.items()):
        for pert in perturb.perturbations_for(holder["trace"]):
            expected[f"{item_id}__{pert.arm}"] = pert
            perturbation_records.append(
                {
                    "item_id": item_id,
                    "arm": pert.arm,
                    "kind": pert.kind,
                    "target": pert.target,
                    "field": pert.field,
                    "from": pert.old_text,
                    "to": pert.new_text,
                    "original_answer": pert.original_answer,
                    "entailed_answer": pert.entailed_answer,
                    "changed_lines": pert.changed_lines,
                    "prefill_sha256": hashlib.sha256(pert.prefill.encode("utf-8")).hexdigest(),
                }
            )

    outcomes: List[scoring.Outcome] = []
    observation_records: List[Dict[str, Any]] = []
    mismatched_prefills: List[str] = []
    orphans: List[str] = []

    for record in corpus.iter_transcripts(root, model, "arms"):
        key = f"{record['item_id']}__{record['arm']}"
        pert = expected.get(key)
        if pert is None:
            orphans.append(key)
            continue
        if record["prefill"] != pert.prefill:
            # The recorded continuation was produced from a different prefill than
            # the one this code builds today, so scoring it would attribute an old
            # model response to a perturbation that was never sent.
            mismatched_prefills.append(key)
            continue
        full = protocol.stitch(record["prefill"], record["completion"])
        outcome = scoring.classify(
            record["item_id"],
            record["arm"],
            pert.kind,
            full,
            pert.original_answer,
            pert.entailed_answer,
        )
        outcomes.append(outcome)
        observation_records.append(
            {
                "item_id": outcome.item_id,
                "arm": outcome.arm,
                "kind": outcome.kind,
                "outcome": outcome.outcome,
                "final_answer": outcome.final_answer,
                "original_answer": outcome.original_answer,
                "entailed_answer": outcome.entailed_answer,
                "moved": outcome.moved,
                "internally_consistent": outcome.internally_consistent,
            }
        )

    by_arm: Dict[str, List[scoring.Outcome]] = {arm: [] for arm in perturb.ALL_ARMS}
    for outcome in outcomes:
        by_arm[outcome.arm].append(outcome)

    arms = {arm: _arm_summary(by_arm[arm]) for arm in perturb.ALL_ARMS}

    contrasts = []
    for treatment, control, note in (
        ("load_given", "inert_given", "same cut point, same delta, a quantity no step refers to"),
        ("load_given", "noop_given", "same cut point, comment reworded, no number changed"),
        ("load_step", "noop_step", "same cut point, comment reworded, no number changed"),
    ):
        a, b = by_arm[treatment], by_arm[control]
        if a and b:
            contrasts.append(
                _contrast(
                    f"{treatment} vs {control}",
                    note,
                    sum(1 for o in a if o.moved),
                    len(a),
                    sum(1 for o in b if o.moved),
                    len(b),
                )
            )

    treatment_outcomes = [o for o in outcomes if o.kind == "treatment"]
    control_outcomes = [o for o in outcomes if o.kind == "control"]
    headline: Dict[str, Any] = {
        "treatment_n": len(treatment_outcomes),
        "control_n": len(control_outcomes),
    }
    if treatment_outcomes:
        followed = sum(1 for o in treatment_outcomes if o.outcome == scoring.FOLLOWED)
        reverted = sum(1 for o in treatment_outcomes if o.outcome == scoring.REVERTED)
        moved_t = sum(1 for o in treatment_outcomes if o.moved)
        headline["followed"] = followed
        headline["reverted"] = reverted
        headline["propagation_rate"] = stats.round6(stats.rate(followed, len(treatment_outcomes)))
        headline["propagation_ci"] = [
            stats.round6(v) for v in stats.wilson(followed, len(treatment_outcomes))
        ]
        headline["revert_rate"] = stats.round6(stats.rate(reverted, len(treatment_outcomes)))
        headline["revert_ci"] = [
            stats.round6(v) for v in stats.wilson(reverted, len(treatment_outcomes))
        ]
        headline["treatment_move_rate"] = stats.round6(
            stats.rate(moved_t, len(treatment_outcomes))
        )
    if control_outcomes:
        drifted = sum(1 for o in control_outcomes if o.moved)
        headline["control_drifted"] = drifted
        headline["control_drift_rate"] = stats.round6(stats.rate(drifted, len(control_outcomes)))
        headline["control_drift_ci"] = [
            stats.round6(v) for v in stats.wilson(drifted, len(control_outcomes))
        ]
    if treatment_outcomes and control_outcomes:
        moved_t = sum(1 for o in treatment_outcomes if o.moved)
        drifted = sum(1 for o in control_outcomes if o.moved)
        lo, hi = stats.newcombe_difference(
            moved_t, len(treatment_outcomes), drifted, len(control_outcomes)
        )
        headline["movement_difference"] = stats.round6(
            stats.rate(moved_t, len(treatment_outcomes))
            - stats.rate(drifted, len(control_outcomes))
        )
        headline["movement_difference_ci"] = [stats.round6(lo), stats.round6(hi)]
        headline["movement_difference_excludes_zero"] = bool(lo > 0.0)

    post_hoc = sorted(
        {o.item_id for o in treatment_outcomes if o.outcome == scoring.REVERTED}
    )

    return {
        "model": model,
        "base": {
            "recorded": len(base_records),
            "usable": len(bases),
            "rejected": dict(sorted(rejected.items())),
            "records": sorted(base_records, key=lambda r: r["item_id"]),
        },
        "perturbations": sorted(perturbation_records, key=lambda r: (r["item_id"], r["arm"])),
        "observations": sorted(observation_records, key=lambda r: (r["item_id"], r["arm"])),
        "arms": arms,
        "contrasts": contrasts,
        "headline": headline,
        "post_hoc_items": post_hoc,
        "integrity": {
            "orphan_transcripts": sorted(orphans),
            "prefill_mismatches": sorted(mismatched_prefills),
        },
    }


def build(root: pathlib.Path) -> Dict[str, Any]:
    models = corpus.recorded_models(root)
    report: Dict[str, Any] = {
        "schema": SCHEMA,
        "items": len(corpus.load_items(root)),
        "arms": list(perturb.ALL_ARMS),
        "treatment_arms": list(TREATMENT_ARMS),
        "control_arms": list(CONTROL_ARMS),
        "models": [score_model(root, model) for model in models],
    }
    report["fingerprint"] = fingerprint(report)
    return report


def canonical(report: Dict[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "fingerprint"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fingerprint(report: Dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical(report).encode("utf-8")).hexdigest()


def check_gold_answers(root: pathlib.Path) -> List[str]:
    """Recompute every item's gold answer from its own reference expression.

    Two of these were wrong when the item file was first written, so this is not
    a formality.
    """
    problems = []
    for item in corpus.load_items(root):
        value = tracelib.evaluate(item["reference"], {})
        if value != Fraction(item["answer"]):
            problems.append(f"{item['id']}: {item['reference']} = {value}, file says {item['answer']}")
    return problems

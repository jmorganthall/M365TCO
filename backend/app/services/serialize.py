"""Serialize EngineResult dataclasses to JSON-friendly dicts for the API."""

from __future__ import annotations

from decimal import Decimal

from tco_engine.engine import EngineResult


def _num(value) -> float:
    if isinstance(value, Decimal):
        return float(value)
    return value


def result_to_dict(result: EngineResult) -> dict:
    return {
        "scenarios": [
            {
                "scenario_id": s.scenario_id,
                "persona_id": s.persona_id,
                "persona_name": s.persona_name,
                "headcount": s.headcount,
                "target_sku_reference": s.target_sku_reference,
                "in_scope": s.in_scope,
                "current_spend_annual": _num(s.current_spend_annual),
                "target_spend_annual": _num(s.target_spend_annual),
                "delta_annual": _num(s.delta_annual),
                "current_microsoft_annual": _num(s.current_microsoft_annual),
                "current_third_party_offset_annual": _num(
                    s.current_third_party_offset_annual
                ),
                "move_incremental_delta_annual": _num(s.move_incremental_delta_annual),
                "target_services_annual": _num(s.target_services_annual),
                "offsets": [
                    {
                        "third_party_product_id": o.third_party_product_id,
                        "third_party_product_name": o.third_party_product_name,
                        "per_unit_annual_cost": _num(o.per_unit_annual_cost),
                        "credited_units": _num(o.credited_units),
                        "credited_offset_annual": _num(o.credited_offset_annual),
                        "redundant_today_annual": _num(o.redundant_today_annual),
                        "move_unlocked_annual": _num(o.move_unlocked_annual),
                    }
                    for o in s.offsets
                ],
            }
            for s in result.scenarios
        ],
        "dispositions": [
            {
                "third_party_product_id": d.third_party_product_id,
                "third_party_product_name": d.third_party_product_name,
                "covered_count": d.covered_count,
                "displaced_users": d.displaced_users,
                "disposition": d.disposition.value,
                "residual_count": d.residual_count,
                "residual_annual_cost": _num(d.residual_annual_cost),
                "per_unit_annual_cost": _num(d.per_unit_annual_cost),
                "effective_annual_cost": _num(d.effective_annual_cost),
                "is_managed": d.is_managed,
                "tooling_pct": _num(d.tooling_pct),
                "renewal_date": d.renewal_date,
                "population": [
                    {"persona_id": p.persona_id, "persona_name": p.persona_name,
                     "headcount": p.headcount, "status": p.status,
                     "missing_outcome_ids": list(p.missing_outcome_ids)}
                    for p in d.population
                ],
                "unassigned_count": d.unassigned_count,
                "uncovered_count": d.uncovered_count,
                "uncovered_annual": _num(d.uncovered_annual),
                "remaining_persona_count": d.remaining_persona_count,
                "replaced_count": d.replaced_count,
                "held_count": d.held_count,
                "over_licensed_only": d.over_licensed_only,
            }
            for d in result.dispositions
        ],
        "rollup": {
            "net_tco_delta_annual": _num(result.rollup.net_tco_delta_annual),
            "fully_eliminated_tools": result.rollup.fully_eliminated_tools,
            "eliminated_renewal_cycles": [
                {
                    "third_party_product_id": r.third_party_product_id,
                    "third_party_product_name": r.third_party_product_name,
                    "renewal_date": r.renewal_date,
                }
                for r in result.rollup.eliminated_renewal_cycles
            ],
            "residual_third_party_cost_annual": _num(
                result.rollup.residual_third_party_cost_annual
            ),
            "existing_microsoft_annual": _num(result.rollup.existing_microsoft_annual),
            "existing_third_party_annual": _num(
                result.rollup.existing_third_party_annual
            ),
            "target_microsoft_annual": _num(result.rollup.target_microsoft_annual),
            "freed_third_party": [
                {
                    "third_party_product_id": f.third_party_product_id,
                    "third_party_product_name": f.third_party_product_name,
                    "credited_annual": _num(f.credited_annual),
                    "already_covered": f.already_covered,
                    "redundant_today_annual": _num(f.redundant_today_annual),
                    "move_unlocked_annual": _num(f.move_unlocked_annual),
                }
                for f in result.rollup.freed_third_party
            ],
            "quick_win_savings_annual": _num(result.rollup.quick_win_savings_annual),
            "freed_redundant_today_annual": _num(
                result.rollup.freed_redundant_today_annual
            ),
            "move_incremental_delta_annual": _num(
                result.rollup.move_incremental_delta_annual
            ),
            # The extra seats retired with their tools (ENGINE_SPEC 6.0a, D32): their
            # own bridge row and headline item, in no persona's delta.
            "extra_seats_retired_annual": _num(result.rollup.extra_seats_retired_annual),
            "extra_seats_retired": [
                {"third_party_product_id": x.third_party_product_id,
                 "third_party_product_name": x.third_party_product_name,
                 "seats": x.seats, "per_unit_annual_cost": _num(x.per_unit_annual_cost),
                 "annual": _num(x.annual), "renewal_date": x.renewal_date}
                for x in result.rollup.extra_seats_retired
            ],
            "msft_uplift_annual": _num(result.rollup.msft_uplift_annual),
            "target_services_annual": _num(result.rollup.target_services_annual),
            "ecif_funding_low": _num(result.rollup.ecif_funding_low),
            "ecif_funding_high": _num(result.rollup.ecif_funding_high),
            "quick_wins": [
                {
                    "third_party_product_id": q.third_party_product_id,
                    "third_party_product_name": q.third_party_product_name,
                    "duplicated_outcome_ids": q.duplicated_outcome_ids,
                    "covered_count": q.covered_count,
                    "displaced_today": q.displaced_today,
                    "residual_today": q.residual_today,
                    "credited_annual": _num(q.credited_annual),
                    "covered_by": [
                        {"persona_id": c.persona_id, "persona_name": c.persona_name,
                         "sku_reference": c.sku_reference, "seats": c.seats}
                        for c in q.covered_by
                    ],
                }
                for q in result.rollup.quick_wins
            ],
            "population_check": {
                "in_scope_persona_headcount": result.rollup.in_scope_persona_headcount,
                "third_party_covered_population": result.rollup.third_party_covered_population,
            },
            "headline": _headline(result.rollup.headline),
        },
    }


def _headline(h) -> dict | None:
    """The headline (ENGINE_SPEC 6.11): the run rate first, then the ramp over the
    horizon. Savings-positive throughout."""
    if h is None:
        return None
    return {
        "horizon_months": h.horizon_months,
        "workshop_date": h.workshop_date,
        "run_rate_annual": _num(h.run_rate_annual),
        "duplicate_spend_annual": _num(h.duplicate_spend_annual),
        "consolidation_annual": _num(h.consolidation_annual),
        "overlicensing_annual": _num(h.overlicensing_annual),
        "direction": h.direction,
        "run_rate_horizon_amount": _num(h.run_rate_horizon_amount),
        "savings_shares": dict(h.savings_shares),
        "duplicate_spend_amount": _num(h.duplicate_spend_amount),
        "consolidation_amount": _num(h.consolidation_amount),
        "overlicensing_amount": _num(h.overlicensing_amount),
        "amount": _num(h.amount),
        "full_run_rate_month": h.full_run_rate_month,
        "years": [
            {"year": y.year, "amount": _num(y.amount), "cumulative": _num(y.cumulative)}
            for y in h.years
        ],
        "missing_dates": sum(1 for i in h.items if i.date_missing),
        "items": [
            {
                "item_key": i.item_key,
                "sub_line": i.sub_line,
                "kind": i.kind,
                "label": i.label,
                "annual_amount": _num(i.annual_amount),
                "start_month": i.start_month,
                "timed_by": i.timed_by,
                "date_missing": i.date_missing,
                "months_counted": i.months_counted,
                "amount": _num(i.amount),
                "persona_id": i.persona_id,
                "third_party_product_id": i.third_party_product_id,
                "license_id": i.license_id,
            }
            for i in h.items
        ],
        "unused_seat_lines": [
            {
                "license_id": u.license_id,
                "sku_reference": u.sku_reference,
                "unused_seats": u.unused_seats,
                "unit_price_annual": _num(u.unit_price_annual),
                "annual_value": _num(u.annual_value),
                "answer": u.answer,
            }
            for u in h.unused_seat_lines
        ],
    }

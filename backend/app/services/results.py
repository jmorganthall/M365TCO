"""The one read path for calculated results (TARGET_SCHEMA §1.2, §1.5, §7).

Every consumer of engine output — the Future state and Readout screens, the HTML,
xlsx and PDF readouts, snapshots, the AI sanity check and narrative, Review and
Workshop value — reads it from here, so they all see the same numbers built the
same way.

It is **pure**: it reads raw rows, runs the engine and returns the result. It never
writes. Viewing a readout therefore never changes stored data (D18), and every read
reflects every edit made so far — there is no separate "recompute" step to forget.

Until the calculated layer is stored (`c_*` tables, TARGET_SCHEMA §7), the result is
rebuilt on each read. That is the interim shape: nothing derived is persisted, so
nothing derived can go stale.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from tco_engine.engine import EngineResult
from tco_engine.engine import compute as engine_compute

from .. import models
from . import compute, limits, raw, readout_content
from . import personas as persona_order
from .serialize import result_to_dict


def engine_result(db: Session, engagement_id: str) -> EngineResult:
    """The engine's result for the engagement's current raw data. Writes nothing.

    Two presentation steps sit on top of the engine:

    * **Order.** Every carve-out directly after its parent, and the headline's
      timed items grouped by sub-line in that persona order (the engine itself is
      order-free).
    """
    eng = db.get(models.Engagement, engagement_id)
    if eng is None:
        raise ValueError(f"Engagement {engagement_id} not found")
    result = engine_compute(compute.hydrate(db, engagement_id))

    order = persona_order.rank(eng.personas)
    result.scenarios.sort(key=lambda r: order.get(r.persona_id, len(order)))
    if result.rollup.headline is not None:
        items = result.rollup.headline.items
        group: dict[str, int] = {}
        for i in items:
            group.setdefault(i.sub_line, len(group))
        items.sort(key=lambda i: (group[i.sub_line], order.get(i.persona_id, -1)))

    return result


def current_result(db: Session, engagement_id: str) -> dict:
    """The full calculated result every screen and export reads: the engine result
    plus the licence-limit check, the per-persona new and dropped outcomes, each
    scenario's composed target label and the stored business narratives. Writes
    nothing."""
    eng = db.get(models.Engagement, engagement_id)
    if eng is None:
        raise ValueError(f"Engagement {engagement_id} not found")
    result = result_to_dict(engine_result(db, engagement_id))
    result["license_limits"] = limits.evaluate(db, engagement_id)
    result["new_outcomes"] = compute.new_outcomes(db, engagement_id, result)
    result["dropped_capability"] = compute.dropped_capability(db, engagement_id, result)
    compute.attach_target_labels(db, engagement_id, result)
    result["narratives"] = narratives_view(eng)["narratives"]
    for lim in result["license_limits"]:
        lim["over_by"] = max(lim["current_over_by"], lim["target_over_by"])
    result["views"] = views(result)
    interp = raw.interpreted(db, engagement_id)
    result["views"]["personas"] = persona_view(interp, result)
    result["views"]["persona_totals"] = persona_totals(result["views"]["personas"])
    result["views"]["persona_ledgers"] = persona_ledgers(interp, result)
    result["views"]["seat_differences"] = seat_differences_view(interp, result)
    result["views"]["run_rate_parts"] = run_rate_parts(result)
    result["views"]["outcome_vendors"] = outcome_vendors_view(interp, result)
    result["views"]["sections"] = sections_view(interp, result)
    result["views"]["mdr"] = mdr_view(interp, result)
    # What the customer document says, section by section: the PDF prints it and the
    # Readout screen draws it, so both show the same words and figures.
    result["views"]["readout"] = readout_content.content(
        eng, interp, result, compute.persona_coverage_gaps(db, engagement_id))
    return result


SECTION_ORDER = ("Microsoft", "ManagedSecurity", "Calling", "Other")


def sections_view(i, result: dict) -> dict:
    """The result in sections (GUIDED_PLAN G15): Microsoft 365, and one per kind of
    practice service, each with its own cost after, what it retires and its change
    per year, plus the combined total.

    A tool a move retires is credited to Microsoft when the Microsoft plan alone
    delivers everything it does; otherwise to the kind of the practice service that
    delivers what Microsoft doesn't. G14: the managed share of a managed tool is a
    line of its own (ENGINE_SPEC 6.5) that only a managed-security service replaces;
    `managed_share_retired` is the part of `retired` that came from such lines. The
    sections add up exactly to the engine's net change."""
    from decimal import Decimal

    from tco_engine.rules import covers_tool

    zero = Decimal("0")
    raw_sc = {s.id: s for s in i.raw.scenarios}
    isc = {s.id: s for s in i.scenarios}
    tools = {t.id: t for t in i.tools}
    sec = {k: {"key": k, "cost_after": zero, "cost_today": zero, "retired": zero,
               "managed_share_retired": zero, "services": []} for k in SECTION_ORDER}
    named: dict[str, set] = {k: set() for k in SECTION_ORDER}
    tool_section: dict[str, str] = {}   # where each retired tool's credit went
    for s in result.get("scenarios") or []:
        if not s.get("in_scope") or s["scenario_id"] not in isc:
            continue
        sc, rs = isc[s["scenario_id"]], raw_sc[s["scenario_id"]]
        hc = Decimal(s["headcount"])
        services = Decimal(str(s.get("target_services_annual") or 0))
        sec["Microsoft"]["cost_after"] += Decimal(str(s["target_spend_annual"])) - services
        sec["Microsoft"]["cost_today"] += Decimal(str(s["current_microsoft_annual"]))
        for sv, price in zip(rs.services, sc.service_prices_annual):
            kind = sv.kind if sv.kind in sec else "Other"
            sec[kind]["cost_after"] += hc * price
            if sv.name not in named[kind]:
                named[kind].add(sv.name)
                sec[kind]["services"].append(sv.name)
        for o in s.get("offsets") or []:
            t = tools.get(o["third_party_product_id"])
            credit = Decimal(str(o["credited_offset_annual"]))
            if t is None or covers_tool(t.delivered_outcome_ids, sc.microsoft_outcome_ids):
                sec["Microsoft"]["retired"] += credit
                tool_section.setdefault(o["third_party_product_id"], "Microsoft")
                continue
            missing = set(t.delivered_outcome_ids) - set(sc.microsoft_outcome_ids)
            kind = next((sv.kind for sv in rs.services if sv.outcome_ids & missing), "Other")
            kind = kind if kind in sec else "Other"
            sec[kind]["retired"] += credit
            tool_section.setdefault(o["third_party_product_id"], kind)
            if t.managed_share_of:
                sec[kind]["managed_share_retired"] += credit
    # The extra seats retired with a tool (ENGINE_SPEC 6.0a, D32) go to the section
    # that retired the tool, so the sections still add up to the net change.
    for x in (result.get("rollup") or {}).get("extra_seats_retired") or []:
        kind = tool_section.get(x["third_party_product_id"], "Microsoft")
        annual = Decimal(str(x["annual"]))
        sec[kind]["retired"] += annual
        if (t := tools.get(x["third_party_product_id"])) is not None and t.managed_share_of:
            sec[kind]["managed_share_retired"] += annual
    out = []
    for k in SECTION_ORDER:
        x = sec[k]
        if k != "Microsoft" and not x["services"]:
            continue
        change = x["cost_after"] - x["cost_today"] - x["retired"]
        out.append({**{f: (float(v.quantize(Decimal("0.01"))) if isinstance(v, Decimal) else v)
                       for f, v in x.items()},
                    "retired_total": float(x["retired"].quantize(Decimal("0.01"))),
                    "change_annual": float(change.quantize(Decimal("0.01")))})
    return {"sections": out,
            "combined_change_annual": round(sum(x["change_annual"] for x in out), 2),
            "managed_share_retired_annual": round(sum(x["managed_share_retired"] for x in out), 2)}


def mdr_view(i, result: dict) -> dict | None:
    """"Replacing your MDR" (GUIDED_PLAN G14, G13a): the managed tools whose managed
    share a managed-security service retires, what of each the move retires (the
    software share by Microsoft or a service, the managed share by the service),
    and what the managed-security services cost after. None when no managed share
    is retired, i.e. no managed-security service replaces a managed tool."""
    from decimal import Decimal

    from tco_engine.interpret import MANAGED_PREFIX
    from tco_engine.rules import covers_tool

    zero = Decimal("0")
    q2 = lambda v: float(Decimal(v).quantize(Decimal("0.01")))  # noqa: E731
    isc = {s.id: s for s in i.scenarios}
    raw_sc = {s.id: s for s in i.raw.scenarios}
    tools = {t.id: t for t in i.tools}
    quotes = {q.service_id: q for q in i.service_quotes}
    by_tool: dict[str, dict] = {}
    services: dict[str, dict] = {}
    for s in result.get("scenarios") or []:
        if not s.get("in_scope") or s["scenario_id"] not in isc:
            continue
        sc, rs = isc[s["scenario_id"]], raw_sc[s["scenario_id"]]
        hc = Decimal(s["headcount"])
        for sv, price in zip(rs.services, sc.service_prices_annual):
            if sv.kind != "ManagedSecurity":
                continue
            row = services.setdefault(sv.id, {"service_id": sv.id, "name": sv.name, "annual": zero,
                                              "quoted": sv.id in quotes, "people": 0})
            row["annual"] += hc * price
            row["people"] += int(hc)
        for o in s.get("offsets") or []:
            t = tools.get(o["third_party_product_id"])
            if t is None:
                continue
            parent = t.managed_share_of or t.id
            row = by_tool.setdefault(parent, {"tool_id": parent, "software_retired": zero,
                                              "managed_retired": zero, "software_by_microsoft": True})
            credit = Decimal(str(o["credited_offset_annual"]))
            if t.managed_share_of:
                row["managed_retired"] += credit
            else:
                row["software_retired"] += credit
                if not covers_tool(t.delivered_outcome_ids, sc.microsoft_outcome_ids):
                    row["software_by_microsoft"] = False
    rows = []
    for tid, row in by_tool.items():
        if row["managed_retired"] <= 0:
            continue
        t, share = tools.get(tid), tools.get(MANAGED_PREFIX + tid)
        today = (t.effective_annual_cost if t else zero) + (share.effective_annual_cost if share else zero)
        outcomes = set(t.delivered_outcome_ids if t else ()) | set(share.delivered_outcome_ids if share else ())
        rows.append({"tool_id": tid, "name": t.name if t else "", "today_annual": q2(today),
                     "software_retired": q2(row["software_retired"]),
                     "software_by_microsoft": row["software_by_microsoft"],
                     "managed_retired": q2(row["managed_retired"]),
                     "retired_annual": q2(row["software_retired"] + row["managed_retired"]),
                     "outcome_ids": sorted(outcomes)})
    if not rows:
        return None
    svc = [{**x, "annual": q2(x["annual"]),
            "users_covered": quotes[x["service_id"]].users_covered if x["quoted"] else None,
            "per_user_monthly": q2(x["annual"] / x["people"] / 12) if x["people"] else 0.0}
           for x in services.values()]
    retired = sum(Decimal(str(r["retired_annual"])) for r in rows)
    after = sum(Decimal(str(x["annual"])) for x in svc)
    return {"tools": rows, "services": svc, "retired_annual": q2(retired),
            "services_annual": q2(after), "change_annual": q2(after - retired)}


def persona_view(i, result: dict) -> list[dict]:
    """Each persona today and after its move, per user per month (GUIDED_PLAN G3).
    Today is the interpreter's baseline. After = today + the scenario's delta: a
    kept tool sits on both sides and cancels (ENGINE_SPEC 6.0a), so the engine's
    delta is exactly the change in the persona's all-in cost. No plan = no change."""
    from decimal import Decimal

    by_persona = {s["persona_id"]: s for s in result.get("scenarios") or [] if s.get("in_scope")}
    years = int(i.raw.horizon_years or 3)
    out = []
    for b in i.baselines:
        s = by_persona.get(b.persona_id)
        delta = Decimal(str(s["delta_annual"])) if s else Decimal("0")
        after = b.total_annual + delta
        hc = Decimal(b.headcount) if b.headcount > 0 else None
        per = (lambda v: float((v / hc / 12).quantize(Decimal("0.01"))) if hc else 0.0)
        out.append({
            "persona_id": b.persona_id, "headcount": b.headcount,
            "has_plan": s is not None, "plan": (s or {}).get("target_label") or (s or {}).get("target_sku_reference"),
            "today_annual": float(b.total_annual), "after_annual": float(after), "delta_annual": float(delta),
            # The change per user is after − today as shown, so the columns subtract.
            "today_per_user_monthly": float(b.per_user_monthly),
            "after_per_user_monthly": per(after),
            "delta_per_user_monthly": round(per(after) - float(b.per_user_monthly), 2) if hc else 0.0,
            # Over the engagement's modelling horizon at the full yearly rate (the
            # headline times each saving from its renewal; this doesn't).
            "horizon_years": years, "delta_horizon": float(delta * years),
        })
    return out


def persona_totals(rows: list[dict]) -> dict:
    """The per-group table's total row, added here so no screen adds it up: the
    totals per year, and everyone's cost per user per month today and after."""
    from decimal import Decimal
    total = lambda k: sum((Decimal(str(r[k])) for r in rows), Decimal("0"))
    people = sum(r["headcount"] for r in rows)
    per = (lambda v: float((v / people / 12).quantize(Decimal("0.01"))) if people else 0.0)
    return {"delta_annual": float(total("delta_annual")), "delta_horizon": float(total("delta_horizon")),
            "horizon_years": rows[0]["horizon_years"] if rows else 3,
            "headcount": people, "today_annual": float(total("today_annual")),
            "after_annual": float(total("after_annual")),
            "today_per_user_monthly": per(total("today_annual")),
            "after_per_user_monthly": per(total("after_annual")),
            # after − today as shown, so the columns subtract.
            "delta_per_user_monthly": round(per(total("after_annual")) - per(total("today_annual")), 2)}


def persona_ledgers(i, result: dict) -> dict:
    """Each in-scope persona's cost, line by line, per user per month (GUIDED_PLAN
    phase 15, D32): today (each Microsoft licence and each tool, with whether the
    move retires it) and after (the plan, each practice service, each tool that
    stays). Every amount is a share the interpreter or engine already priced; the
    totals are the persona view's, so the page and the table always agree."""
    from decimal import Decimal

    from tco_engine.interpret import MANAGED_PREFIX
    from tco_engine.rules import covers_tool

    q2 = lambda v: float(Decimal(v).quantize(Decimal("0.01")))
    raw_lines = {l.id: l for l in i.raw.licence_lines}
    raw_sc = {s.id: s for s in i.raw.scenarios}
    isc = {s.id: s for s in i.scenarios}
    view = {v["persona_id"]: v for v in (result.get("views") or {}).get("personas") or []}
    out = {}
    for s in result.get("scenarios") or []:
        pid = s["persona_id"]
        if not s.get("in_scope") or not s.get("headcount") or pid not in view:
            continue
        hc = Decimal(s["headcount"])
        pm = lambda annual: q2(annual / hc / 12)
        retired = {o["third_party_product_id"] for o in s.get("offsets") or []
                   if Decimal(str(o["credited_offset_annual"])) > 0}
        today, after = [], []
        sc, rs = isc.get(s["scenario_id"]), raw_sc.get(s["scenario_id"])
        plan_label = s.get("target_label") or s.get("target_sku_reference") or ""
        ms_out = sc.microsoft_outcome_ids if sc is not None else frozenset()
        all_out = sc.covered_outcome_ids if sc is not None else frozenset()
        svcs = list(rs.services) if rs is not None else []
        moved: dict[str, dict] = {}     # outcome id → who delivers it today and after
        # Outcomes some Microsoft plan delivers, so a reason can say "no plan includes it".
        any_plan = set().union(*i.raw.microsoft_coverage.values()) if i.raw.microsoft_coverage else set()

        def move(outcomes, tool_name, by_microsoft):
            for o in outcomes:
                after_by = ([plan_label] if by_microsoft and o in ms_out else
                            [sv.name for sv in svcs if o in sv.outcome_ids] or [plan_label])
                row = moved.setdefault(o, {"outcome_id": o, "today": [], "after": []})
                for lst, names in ((row["today"], [tool_name]), (row["after"], after_by)):
                    lst.extend(n for n in names if n not in lst)

        for l in i.lines_for(pid):
            share = i.licence_shares.get((l.id, pid))
            if not share:
                continue
            today.append({"kind": "microsoft", "name": raw_lines[l.id].sku_reference or "Microsoft licence",
                          "annual": q2(share), "per_user_monthly": pm(share), "goes": True})
        # A managed tool and its managed part (G14) are one row today; after, the
        # parts the move keeps are one row, named for what stays.
        held = {t.id: t for t in i.tools_for(pid)}
        for t in held.values():
            if t.managed_share_of:
                continue
            m = held.get(MANAGED_PREFIX + t.id)
            sw = i.tool_shares.get((t.id, pid)) or Decimal("0")
            ms = (i.tool_shares.get((m.id, pid)) or Decimal("0")) if m else Decimal("0")
            if not sw and not ms:
                continue
            sw_goes, ms_goes = t.id in retired, (m is not None and m.id in retired)
            today.append({"kind": "tool", "tool_id": t.id, "name": t.name, "annual": q2(sw + ms),
                          "per_user_monthly": pm(sw + ms), "managed_annual": q2(ms),
                          "goes": sw_goes and (ms_goes or not ms),
                          "partly": (sw_goes or ms_goes) and not (sw_goes and (ms_goes or not ms))})
            if sw_goes:
                move(t.delivered_outcome_ids, t.name, covers_tool(t.delivered_outcome_ids, ms_out))
            if ms_goes:
                move(m.delivered_outcome_ids, t.name, False)
            stay = (Decimal("0") if sw_goes else sw) + (Decimal("0") if ms_goes or not ms else ms)
            if stay:
                name = (t.name if not sw_goes else f"{t.name}: the managed service")
                # Why it stays, in the plan's terms: what the future state doesn't
                # cover (the like-for-like test, ENGINE_SPEC 6.6), or that only a
                # managed service replaces the managed part (G14).
                missing = sorted(set(t.delivered_outcome_ids) - set(all_out)) if not sw_goes else []
                after.append({"kind": "tool", "tool_id": t.id, "name": name, "annual": q2(stay),
                              "per_user_monthly": pm(stay), "goes": False,
                              "missing_outcome_ids": missing, "managed_only": sw_goes,
                              # D33: the customer said there is nothing to compare;
                              # or no Microsoft plan at all delivers what it does.
                              "no_equivalent": t.comparison == "NoMicrosoftEquivalent",
                              "in_no_plan": bool(missing) and not (set(missing) & any_plan),
                              "unanswered": not t.delivered_outcome_ids and t.comparison is None})
        services = Decimal(str(s.get("target_services_annual") or 0))
        plan = Decimal(str(s["target_spend_annual"])) - services
        after.insert(0, {"kind": "plan", "name": plan_label,
                         "annual": q2(plan), "per_user_monthly": pm(plan)})
        if sc is not None and rs is not None:
            for n, (sv, price) in enumerate(zip(rs.services, sc.service_prices_annual), start=1):
                after.insert(n, {"kind": "service", "name": sv.name, "annual": q2(price * hc),
                                 "per_user_monthly": pm(price * hc)})
        v = view[pid]
        out[pid] = {"persona_id": pid, "headcount": s["headcount"], "today": today, "after": after,
                    "moved": sorted(moved.values(), key=lambda r: (r["today"], r["outcome_id"])),
                    **{k: v[k] for k in ("today_per_user_monthly", "after_per_user_monthly",
                                         "delta_per_user_monthly", "today_annual", "after_annual",
                                         "delta_annual", "delta_horizon", "horizon_years")}}
    return out


def seat_differences_view(i, result: dict) -> dict:
    """Every tool and per-user licence whose seats differ from the people in the
    groups that have it (TARGET_SCHEMA D32), and how that moves these figures away
    from what is bought. Seats beyond the people are priced the same per user, in no
    group: retired with the tool, staying, or carried forward, by the answer given
    in the GUI. Fewer seats than people prices every person per user, so the figures
    sit above the bill by the missing seats. `difference` = figures − bought, summed."""
    from decimal import Decimal

    from tco_engine.interpret import MANAGED_PREFIX

    q2 = lambda v: float(Decimal(v).quantize(Decimal("0.01")))
    zero = Decimal("0")
    retired = {x["third_party_product_id"]: Decimal(str(x["annual"])) for x in
               (result.get("rollup") or {}).get("extra_seats_retired") or []}
    tools = {t.id: t for t in i.tools}
    shares: dict[str, Decimal] = {}
    for (tid, _), v in i.tool_shares.items():
        shares[tid] = shares.get(tid, zero) + v
    rows = []
    for t in i.tools:
        if t.managed_share_of or t.stated_seats is None or t.stated_seats == t.people_held:
            continue
        m = tools.get(MANAGED_PREFIX + t.id)
        bought = t.annual_cost                                   # the full price, managed part included
        figures = (shares.get(t.id, zero) + t.extra_annual
                   + ((shares.get(m.id, zero) + m.extra_annual) if m else zero))
        per_user = t.cost_per_person + (m.cost_per_person if m else zero)
        extra = t.extra_seats
        state = ("short" if t.stated_seats < t.people_held else
                 "retired" if t.id in retired else
                 "waiting" if t.extra_seats_answer == "ExtraSeats" else
                 "kept" if t.extra_seats_answer == "PeopleWhoStay" else "assumed_kept")
        rows.append({"kind": "tool", "id": t.id, "name": t.name, "seats": t.stated_seats,
                     "people": t.people_held, "bought_annual": q2(bought), "figures_annual": q2(figures),
                     "difference_annual": q2(figures - bought),
                     "extra_seats": extra, "extra_annual": q2(per_user * extra),
                     "retired_annual": q2(retired.get(t.id, zero) + (retired.get(m.id, zero) if m else zero)),
                     "state": state})
    headcount = {p.id: p.headcount for p in i.raw.personas}
    raw_lines = {l.id: l for l in i.raw.licence_lines}
    for l in i.licence_lines:
        rl = raw_lines[l.id]
        if not l.in_scope or rl.coverage_scope == "TenantWide":
            continue
        people = sum(headcount.get(pid, 0) for pid in l.applies_to)
        seats = rl.quantity_assigned or 0
        if seats == people:
            continue
        bought = l.annual_cost
        extra = max(seats - people, 0)
        figures = (sum((v for (lid, _), v in i.licence_shares.items() if lid == l.id), zero)
                   + l.effective_price_annual * extra)
        rows.append({"kind": "licence", "id": l.id, "name": rl.sku_reference or "Microsoft licence",
                     "seats": seats, "people": people, "bought_annual": q2(bought),
                     "figures_annual": q2(figures), "difference_annual": q2(figures - bought),
                     "extra_seats": extra, "extra_annual": q2(l.effective_price_annual * extra),
                     "retired_annual": 0.0, "state": "short" if seats < people else "carried_forward"})
    diff = sum((Decimal(str(r["difference_annual"])) for r in rows), zero)
    return {"rows": rows, "difference_annual": q2(diff)}


def run_rate_parts(result: dict) -> dict:
    """How the groups' change adds up to the run rate, savings-positive: the change
    across the groups, the extra seats retired with their tools, tools today's
    licences already cover for groups with no change, and unused licences dropped.
    The parts sum to the headline's run rate (ENGINE_SPEC 6.8a, 6.11)."""
    from decimal import Decimal

    d = lambda v: Decimal(str(v or 0))
    r = result.get("rollup") or {}
    h = r.get("headline") or {}
    groups = -sum((d(s["delta_annual"]) for s in result.get("scenarios") or [] if s.get("in_scope")),
                  Decimal("0"))
    extra = d(r.get("extra_seats_retired_annual"))
    unused = d(h.get("overlicensing_annual"))
    run_rate = d(h.get("run_rate_annual"))
    # Quick wins no move touches (a tool's duplicate seats held by a group with no
    # plan): the quick wins less the part the moves already credit (6.8a).
    untouched = d(r.get("quick_win_savings_annual")) - d(r.get("freed_redundant_today_annual"))
    # The groups' change, split the way a person reads it (cost-positive): what the
    # moves retire of the tools, what they change on Microsoft, and the practice
    # services they add. tools + microsoft + services = Σ in-scope deltas.
    in_scope = [x for x in result.get("scenarios") or [] if x.get("in_scope")]
    tools = sum((d(o["credited_offset_annual"]) for x in in_scope for o in x.get("offsets") or []),
                Decimal("0"))
    services = sum((d(x.get("target_services_annual")) for x in in_scope), Decimal("0"))
    microsoft = sum((d(x["target_spend_annual"]) - d(x.get("target_services_annual"))
                     - d(x["current_microsoft_annual"]) for x in in_scope), Decimal("0"))
    totals = (result.get("views") or {}).get("persona_totals") or {}
    today = d(totals.get("today_annual"))
    q2 = lambda v: float(v.quantize(Decimal("0.01")))
    return {"groups_annual": q2(groups), "extra_seats_annual": q2(extra),
            "untouched_quick_wins_annual": q2(untouched), "unused_annual": q2(unused),
            "run_rate_annual": q2(run_rate),
            "today_annual": q2(today), "after_annual": q2(d(totals.get("after_annual"))),
            "tools_retired_annual": q2(tools), "microsoft_change_annual": q2(microsoft),
            "services_added_annual": q2(services),
            # The run rate as a share of what the groups cost today.
            "run_rate_pct_of_today": float((run_rate / today * 100).quantize(Decimal("0.1"))) if today else 0.0}


# The bridge's third-party groups: which products each draws on, and which of their
# amounts (ENGINE_SPEC 6.8, 6.8a). The offset field is the per-scenario counterpart.
_BRIDGE_GROUPS = (
    ("already_today", True, "redundant_today_annual", "redundant_today_annual"),
    ("already_rest", True, "move_unlocked_annual", "move_unlocked_annual"),
    ("replaced", False, "credited_annual", "credited_offset_annual"),
)


def views(result: dict) -> dict:
    """Totals and groupings every readout shows — the Summary screen, the HTML and
    PDF readout — computed once here so neither renderer adds anything up itself
    (TARGET_SCHEMA §1.5). Pure over the serialized result.

    - `bridge`: the third-party groups of the spend bridge, each with its products,
      every amount per in-scope scenario, and the totals. A product the move
      replaces but whose credit is $0 is kept, flagged `zero_credit` (its covered
      population isn't set); a renderer may show or drop it.
    - `new_outcome_count`: distinct outcomes any in-scope persona gains.
    - `consolidation_by_persona`: each persona's consolidation, yearly and as timed
      over the horizon (the headline's items, ENGINE_SPEC 6.11).
    - `quick_win_who`: per quick-win tool, who already holds its capability — one
      entry per persona, with its seats and the licences covering them, most seats
      first (ENGINE_SPEC 6.10 `covered_by`)."""
    in_scope = [s for s in result.get("scenarios") or [] if s.get("in_scope")]
    rollup = result.get("rollup") or {}

    def offset(s, pid, field):
        return next((float(o.get(field) or 0) for o in s.get("offsets") or []
                     if o["third_party_product_id"] == pid), 0.0)

    bridge = []
    for key, already, field, off_field in _BRIDGE_GROUPS:
        rows = []
        for f in rollup.get("freed_third_party") or []:
            if bool(f.get("already_covered")) != already:
                continue
            total = float(f.get(field) or 0)
            zero_credit = field == "credited_annual" and total == 0
            if not total and not zero_credit:
                continue
            rows.append({
                "third_party_product_id": f["third_party_product_id"],
                "third_party_product_name": f["third_party_product_name"],
                "total": total, "zero_credit": zero_credit,
                "by_scenario": {s.get("scenario_id"): offset(s, f["third_party_product_id"], off_field)
                                for s in in_scope},
            })
        bridge.append({
            "key": key, "field": field, "items": rows,
            "total": sum(r["total"] for r in rows),
            "by_scenario": {s.get("scenario_id"): sum(r["by_scenario"][s.get("scenario_id")] for r in rows)
                            for s in in_scope},
        })

    new_ids = {o["id"] for n in result.get("new_outcomes") or [] for o in n.get("outcomes") or []}

    consolidation: dict[str, dict] = {}
    for i in (rollup.get("headline") or {}).get("items") or []:
        if i.get("sub_line") == "consolidation" and i.get("persona_id"):
            c = consolidation.setdefault(i["persona_id"], {"annual": 0.0, "timed": 0.0})
            c["annual"] += float(i.get("annual_amount") or 0)
            c["timed"] += float(i.get("amount") or 0)

    who: dict[str, list[dict]] = {}
    for q in rollup.get("quick_wins") or []:
        by: dict[str, list[dict]] = {}
        for c in q.get("covered_by") or []:
            by.setdefault(c["persona_name"], []).append(c)
        who[q["third_party_product_id"]] = sorted(
            ({"persona_name": name, "seats": sum(c["seats"] for c in cs),
              "licences": [{"sku_reference": c.get("sku_reference") or "", "seats": c["seats"]} for c in cs]}
             for name, cs in by.items()),
            key=lambda w: -w["seats"])

    return {"bridge": bridge, "new_outcome_count": len(new_ids),
            "consolidation_by_persona": consolidation, "quick_win_who": who,
            # The tools a disposition table lists: not a $0 line (a contract part
            # with no amount yet says nothing; the contract's remainder carries it).
            "dispositions_shown": dispositions_shown(result)}


def dispositions_shown(result: dict) -> list[str]:
    """The tools a disposition table lists, in order: not a $0 line (a contract part
    with no amount yet says nothing; the contract's remainder carries it), and a
    managed tool's "(managed service)" line straight under its tool (G14)."""
    from tco_engine.interpret import MANAGED_PREFIX

    shown = [d["third_party_product_id"] for d in result.get("dispositions") or []
             if float(d.get("effective_annual_cost") or 0) > 0]
    parents = [t for t in shown if not t.startswith(MANAGED_PREFIX)]
    out = []
    for t in parents:
        out.append(t)
        if MANAGED_PREFIX + t in shown:
            out.append(MANAGED_PREFIX + t)
    return out + [t for t in shown if t not in out]


def narratives_view(eng: models.Engagement) -> dict:
    """The stored per-persona business narratives, as the API and readouts show them.

    Each is joined to its persona by id, so a renamed persona keeps its narrative
    and shows its current name. The name stored with the narrative is shown only
    when the persona is gone (or the row predates the link)."""
    current = {p.id: p.name for p in eng.personas}
    order = persona_order.rank(eng.personas)

    def name(n):
        return current.get(n.persona_id) or n.persona_name

    rows = sorted(eng.narratives, key=lambda n: (order.get(n.persona_id, len(order)), name(n)))
    return {
        "narratives": [
            {"id": n.id, "persona_id": n.persona_id if n.persona_id in current else None,
             "persona": name(n), "today": n.today,
             "whats_new": n.whats_new, "value": n.value,
             "source_tag": n.source_tag}
            for n in rows
        ],
        "generated_at": rows[0].generated_at.isoformat() if rows else None,
    }


def _vendor_name(i, tool_id: str) -> str:
    """Who supplies a tool: its vendor as entered, else its name without a trailing
    "(…)" ("Okta (MFA)" → "Okta"). A managed part belongs to its tool's vendor."""
    raw_tools = {t.id: t for t in i.raw.tools}
    t = i.tool(tool_id)
    base = raw_tools.get(t.managed_share_of or t.id)
    name = (base.name if base else t.name) or ""
    vendor = (base.vendor if base else "").strip()
    if vendor:
        return vendor
    if name.endswith(")") and " (" in name:
        name = name[:name.rindex(" (")]
    return name.strip() or "A tool"


def outcome_vendors_view(i, result: dict) -> dict:
    """Outcome by outcome, who delivers it today and with the plans, across every
    group (GUIDED_PLAN G28): Microsoft, a third-party vendor, or one of the
    practice's services. Only outcomes a third party delivers today or after are
    listed — the ones the analysis speaks for. `flows` is how each vendor's
    outcomes move (to itself when it keeps them), for the consolidation picture.
    Built from the interpreter's sources (`today_sources`, `proposed_sources`); a
    group without an in-scope plan keeps what it has."""
    MS = "Microsoft"
    planned = {s["persona_id"] for s in result.get("scenarios") or [] if s.get("in_scope")}
    raw_sc = {s.persona_id: s for s in i.raw.scenarios if s.in_scope}
    who_today: dict[str, set] = {}
    who_after: dict[str, set] = {}
    vendor_of = {}

    def src_vendor(src) -> str:
        if src.tool_id:
            if src.tool_id not in vendor_of:
                vendor_of[src.tool_id] = _vendor_name(i, src.tool_id)
            return vendor_of[src.tool_id]
        return MS

    today_by: dict[tuple, set] = {}
    for src in i.today_sources:
        today_by.setdefault((src.persona_id, src.outcome_id), set()).add(src_vendor(src))
    after_by: dict[tuple, set] = {}
    for src in i.proposed_sources:
        if src.persona_id in planned:
            after_by.setdefault((src.persona_id, src.outcome_id), set()).add(src_vendor(src))
    # A practice service delivers its outcomes in the groups whose future includes it.
    for pid in planned:
        for sv in getattr(raw_sc.get(pid), "services", ()) or ():
            for o in sv.outcome_ids:
                after_by.setdefault((pid, o), set()).add(sv.name)
    for (pid, o), vs in today_by.items():
        who_today.setdefault(o, set()).update(vs)
        if pid not in planned:
            who_after.setdefault(o, set()).update(vs)
    for (pid, o), vs in after_by.items():
        who_after.setdefault(o, set()).update(vs)

    rows = []
    for o in sorted(set(who_today) | set(who_after)):
        today, after = who_today.get(o, set()), who_after.get(o, set())
        if not ((today | after) - {MS}):
            continue                     # Microsoft before and after: nothing to tell
        rows.append({"outcome_id": o, "today": sorted(today, key=lambda v: (v != MS, v)),
                     "after": sorted(after, key=lambda v: (v != MS, v))})
    listed = {r["outcome_id"] for r in rows}
    # Flows group by group, so a vendor kept by one group and replaced in another
    # shows both: each (from, to) counts the distinct outcomes that move that way.
    moves: dict[tuple, set] = {}
    for (pid, o), today in today_by.items():
        if o not in listed:
            continue
        after = after_by.get((pid, o), set()) if pid in planned else today
        for t in today:
            for a in ([t] if t in after else sorted(after)):
                moves.setdefault((t, a), set()).add(o)
    flows = {k: len(v) for k, v in moves.items()}
    delivers = lambda side: {v: sum(1 for r in rows if v in r[side]) for r in rows for v in r[side]}
    today_n, after_n = delivers("today"), delivers("after")
    order = lambda n: sorted(n, key=lambda v: (v != MS, -n[v], v))
    # Each vendor's yearly spend, today and with the plans, to size it in the picture.
    # A tool's full price (its managed part included) is its vendor's today; what the
    # moves retire of it (their credits and any extra seats) is gone after. Microsoft
    # is the in-scope licences today and those plus the plans' change after; a
    # practice service is its price for the people who get it.
    from decimal import Decimal
    zero = Decimal("0")
    spend_today: dict[str, Decimal] = {}
    retired: dict[str, Decimal] = {}
    for t in i.tools:
        if t.comparison == "OutOfScope":
            continue
        name = _vendor_name(i, t.id)
        spend_today[name] = spend_today.get(name, zero) + t.effective_annual_cost
    rollup = result.get("rollup") or {}
    for sc in result.get("scenarios") or []:
        if not sc.get("in_scope"):
            continue
        for off in sc.get("offsets") or []:
            name = _vendor_name(i, off["third_party_product_id"])
            retired[name] = retired.get(name, zero) + Decimal(str(off["credited_offset_annual"]))
    for x in rollup.get("extra_seats_retired") or []:
        name = _vendor_name(i, x["third_party_product_id"])
        retired[name] = retired.get(name, zero) + Decimal(str(x["annual"]))
    spend_after = {v: max(spend_today[v] - retired.get(v, zero), zero) for v in spend_today}
    ms_today = sum((l.annual_cost for l in i.licence_lines if l.in_scope), zero)
    ms_change = sum((Decimal(str(sc["target_spend_annual"])) - Decimal(str(sc.get("target_services_annual") or 0))
                     - Decimal(str(sc["current_microsoft_annual"]))
                     for sc in result.get("scenarios") or [] if sc.get("in_scope")), zero)
    spend_today[MS], spend_after[MS] = ms_today, ms_today + ms_change
    isc = {s.persona_id: s for s in i.scenarios if s.in_scope}
    hc = {p.id: p.headcount for p in i.raw.personas}
    for pid in planned:
        rs, sc = raw_sc.get(pid), isc.get(pid)
        if rs is None or sc is None:
            continue
        for sv, price in zip(rs.services, sc.service_prices_annual):
            spend_after[sv.name] = spend_after.get(sv.name, zero) + price * hc.get(pid, 0)
    q0 = lambda d: {k: float(v.quantize(Decimal("0.01"))) for k, v in d.items()}
    # Names that came from a tool's name because no vendor was entered, so the
    # readout can say so (the team adds the vendor to group a vendor's tools).
    raw_tools = {t.id: t for t in i.raw.tools}
    unnamed = set()
    for t in i.tools:
        base = raw_tools.get(t.managed_share_of or t.id)
        if base is not None and not (base.vendor or "").strip():
            unnamed.add(_vendor_name(i, t.id))
    return {"rows": rows,
            "vendors_today": order(today_n), "vendors_after": order(after_n),
            "outcomes_today": today_n, "outcomes_after": after_n,
            "spend_today": q0({v: spend_today.get(v, zero) for v in today_n}),
            "spend_after": q0({v: spend_after.get(v, zero) for v in after_n}),
            "vendor_not_entered": sorted(v for v in unnamed if v in today_n or v in after_n),
            "flows": [{"from": a, "to": b, "outcomes": n} for (a, b), n in sorted(flows.items())]}

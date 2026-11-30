"""The customer readout (services/readout — the HTML readout and the PDF are one
document): no internal QA data, conditional sections, and the computed math
matches the /compute result the web app shows."""


def _outcome(client, eid, seed_key):
    return next(o for o in client.get(f"/api/engagements/{eid}/outcomes").json()
                if o["seed_key"] == seed_key)


def test_readout_minimal_omits_internal_and_inapplicable_sections(client):
    """A plain engagement (no third-party tools, no managed split, no eliminations):
    the population check is gone and the tool/elimination/appendix sections that
    don't apply are omitted rather than printed as 'None'."""
    eng = client.post("/api/engagements", json={"customer_name": "Clean Co"}).json()
    eid = eng["id"]
    p = client.post(f"/api/engagements/{eid}/personas",
                    json={"name": "Knowledge Worker", "headcount": 100}).json()
    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": p["id"], "target_sku_reference": "Microsoft 365 E3",
        "target_unit_price_annual": 400, "in_scope": True})

    html = client.get(f"/api/engagements/{eid}/readout.html").text

    # Internal / QA data is not in the customer document (the population-check
    # metric and its headcount/tool-seat counts are gone).
    assert "Population check" not in html
    assert "tool-seats" not in html
    assert "distinct-people count" not in html
    # Sections that don't apply are omitted (not shown as "None").
    assert "Third-Party Tools" not in html   # no third-party tools
    assert "Retired Completely" not in html          # nothing eliminated
    assert "bought as a managed service" not in html  # no managed tools
    assert "assumed fully retired" not in html
    assert "Quick Wins" not in html
    assert ">None<" not in html
    # The customer-facing core is present, and the persona/math pulled in: the
    # headline, the persona's own page and the bridge.
    assert "The Opportunity" in html
    assert "<h1>Knowledge Worker</h1>" in html
    assert "Spend Bridge" in html


def test_readout_conditionals_show_when_managed_and_eliminated(client):
    """A managed third-party tool that the target fully eliminates: the dispositions,
    'what this retires', and tooling-split sections all appear, and the readout's net
    delta matches the /compute result (the same math the web app renders)."""
    eng = client.post("/api/engagements", json={"customer_name": "Displace Co"}).json()
    eid = eng["id"]
    p = client.post(f"/api/engagements/{eid}/personas",
                    json={"name": "KW", "headcount": 100}).json()
    identity = _outcome(client, eid, "identity-sso")
    # A MANAGED IdP tool with a non-default tooling split (0.5 vs the 0.30 default).
    tool = client.post(f"/api/engagements/{eid}/third-party", json={
        "name": "Okta", "raw_cost": 50000, "covered_count_override": 100,
        "is_managed": True, "tooling_pct": 0.5}).json()
    client.post(f"/api/engagements/{eid}/coverage", json={
        "outcome_id": identity["id"], "product_kind": "ThirdParty",
        "third_party_product_id": tool["id"], "coverage": "Full", "ratified": True})
    # E3 covers identity-sso → Okta is fully eliminated.
    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": p["id"], "target_sku_reference": "Microsoft 365 E3",
        "target_unit_price_annual": 400, "in_scope": True})

    html = client.get(f"/api/engagements/{eid}/readout.html").text
    assert "Population check" not in html
    assert "Third-Party Tools" in html
    assert "<span class='tag retire'>Retire</span>" in html
    assert "Retired Completely" in html and "Okta" in html
    assert "bought as a managed service; 50% of its price" in html  # the tool's own split

    # The math from the web pulls into the readout: the net delta the /compute
    # endpoint returns appears verbatim in the HTML.
    result = client.post(f"/api/engagements/{eid}/compute").json()
    delta = result["rollup"]["net_tco_delta_annual"]
    # Savings plain, costs in brackets: the bridge's change is the delta, sign flipped.
    usd = f"(${abs(delta):,.0f})" if delta > 0 else f"${abs(delta):,.0f}"
    assert f"<td>Change from the new plans</td><td class='num '>{usd}</td>" in html


def test_readout_breaks_bridge_down_per_persona(client):
    """Two in-scope personas: the headline subtext tells the move story per persona
    ("we save you $X by moving Sales to E5 and Engineering to E3"), and the spend
    bridge gains one column per persona plus a Total — every line, including the
    per-tool freed-up sub-rows, split by persona from the per-scenario numbers."""
    eng = client.post("/api/engagements", json={"customer_name": "Split Co"}).json()
    eid = eng["id"]
    a = client.post(f"/api/engagements/{eid}/personas",
                    json={"name": "Sales", "headcount": 100}).json()
    b = client.post(f"/api/engagements/{eid}/personas",
                    json={"name": "Engineering", "headcount": 50}).json()
    identity = _outcome(client, eid, "identity-sso")
    # Okta renews at the workshop, so nothing waits and the timed headline equals
    # the untimed one (ENGINE_SPEC 6.11's run-rate identity).
    tool = client.post(f"/api/engagements/{eid}/third-party", json={
        "name": "Okta", "raw_cost": 30000, "covered_count_override": 150,
        "renewal_date": eng["workshop_date"]}).json()
    client.post(f"/api/engagements/{eid}/coverage", json={
        "outcome_id": identity["id"], "product_kind": "ThirdParty",
        "third_party_product_id": tool["id"], "coverage": "Full", "ratified": True})
    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": a["id"], "target_sku_reference": "Microsoft 365 E5",
        "target_unit_price_annual": 600, "in_scope": True})
    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": b["id"], "target_sku_reference": "Microsoft 365 E3",
        "target_unit_price_annual": 400, "in_scope": True})
    # The customer confirms nothing delivers the gaps today, so they are new (D21).
    for g in client.get(f"/api/engagements/{eid}/coverage-gaps").json()["personas"]:
        for o in g["uncovered_outcomes"]:
            client.put(f"/api/engagements/{eid}/coverage-gap-answers", json={
                "persona_id": g["persona_id"], "outcome_id": o["id"],
                "answer": "NotDeliveredToday"})

    html = client.get(f"/api/engagements/{eid}/readout.html").text

    # The hero: the run rate (per year once every contract has renewed) over one
    # compact move line per persona with its own annual amount. This engagement
    # has no current Microsoft spend, so the move is honestly a cost increase:
    # Sales +40k/yr (60k target − 20k freed Okta), Engineering +10k. With new
    # capabilities confirmed, the headline leads with what the investment buys.
    # 50,000 a year added × 3 years = 150,000 over the horizon at full run rate.
    assert "<div class='hero-figure added'>$150,000</div>" in html
    assert "investment over 36 months at full run rate, gaining" in html
    # Okta renews at the workshop, so the ramp lands the full run rate every year.
    assert "Within the first 36 months, $150,000 is added" in html
    # Each persona's move, with its own change per year, is on the per-person page
    # (the opportunity's sources no longer repeat it in different terms). Finance
    # notation: added expense in parentheses; savings plain green.
    per_person = html.split("<h1>What Each Person Costs</h1>")[1].split("</section>")[0]
    sales_row = per_person.split("<b>Sales</b>", 1)[1].split("</tr>", 1)[0]
    eng_row = per_person.split("<b>Engineering</b>", 1)[1].split("</tr>", 1)[0]
    assert "→ Microsoft 365 E5" in sales_row and sales_row.endswith("<td class='num'>($40,000)</td>")
    assert "→ Microsoft 365 E3" in eng_row and eng_row.endswith("<td class='num'>($10,000)</td>")
    assert "Move to the recommended plans" in html
    assert "<table class='moves'>" not in html
    # The bridge is a matrix: a column head per persona (→ its target) + Total.
    assert "Sales<div class='muted'>Microsoft 365 E5</div>" in html
    assert "Engineering<div class='muted'>Microsoft 365 E3</div>" in html
    assert "<th class='num'>Total</th>" in html
    # The freed-up tool sub-row splits per persona: Okta's per-unit cost is
    # 30000/150 = $200, credited 100 and 50 seats → $20k + $10k = $30k total.
    bridge = html.split("<h1>Spend Bridge</h1>")[1].split("</section>")[0]
    assert "<tr class='sub'><td>Okta</td><td class='num'>$20,000</td><td class='num'>$10,000</td>" \
           "<td class='num '>$30,000</td></tr>" in bridge
    # New capabilities: the targets cover far more than Okta (identity-sso)
    # delivers today, so each persona's page lists its newly-lit capabilities.
    sales_page = html.split("<h1>Sales</h1>")[1].split("<section")[0]
    eng_page = html.split("<h1>Engineering</h1>")[1].split("<section")[0]
    assert "New capabilities" in sales_page and "New capabilities" in eng_page
    # Each capability is a chip, with the outcome's description as hover text.
    assert "class='chip new'" in html
    # The engagement OWNS its outcome copy: editing a description in the GUI
    # (PATCH /outcomes) flows straight into the chip tooltip.
    edr = next(o for o in client.get(f"/api/engagements/{eid}/outcomes").json()
               if o["seed_key"] == "endpoint-edr")
    client.patch(f"/api/engagements/{eid}/outcomes/{edr['id']}",
                 json={"description": "Custom EDR wording for this customer"})
    html2 = client.get(f"/api/engagements/{eid}/readout.html").text
    assert 'title="Custom EDR wording for this customer"' in html2
    # Okta's outcome is delivered today, so it is NOT listed as new.
    outcomes = {o["seed_key"]: o["name"]
                for o in client.get(f"/api/engagements/{eid}/outcomes").json()}
    new_section = sales_page.split("New capabilities")[1].split("</div></div>")[0]
    assert outcomes["identity-sso"] not in new_section


def test_readout_renders_business_narrative_when_present(client, monkeypatch):
    """When per-persona narratives are attached to the result, each persona's page
    leads with its story (advisory; generation is wired separately)."""
    from app.services import branding, readout
    from app import models

    eng = models.Engagement(customer_name="Story Co")
    eng.personas, eng.third_party_products, eng.outcomes = [], [], []
    eng.coverage_entries, eng.current_licenses, eng.scenarios = [], [], []

    result = {
        "rollup": {
            "net_tco_delta_annual": -1000, "population_check": {},
            "existing_microsoft_annual": 0, "target_microsoft_annual": 0,
            "freed_third_party": [], "fully_eliminated_tools": [],
            "eliminated_renewal_cycles": [], "residual_third_party_cost_annual": 0,
            "quick_wins": [], "quick_win_savings_annual": 0,
        },
        "scenarios": [{
            "persona_id": "p1", "persona_name": "Knowledge Worker", "headcount": 10,
            "in_scope": True, "target_sku_reference": "Microsoft 365 E5",
            "target_spend_annual": 0, "current_microsoft_annual": 0, "delta_annual": 0,
            "move_incremental_delta_annual": 0, "offsets": []}],
        "dispositions": [],
        "narratives": [
            {"persona_id": "p1", "persona": "Knowledge Worker", "today": "On E3 + Okta.",
             "whats_new": "E5 consolidates identity.", "value": "Saves $45k/yr."}
        ],
    }
    html = readout.build_html(eng, result, [], branding.resolved(None))
    assert "<div class='narrative'>" in html
    assert "Knowledge Worker" in html and "Saves $45k/yr." in html
    assert "Population check" not in html


def test_readout_disclosures_soft_inputs_and_honest_currency(client):
    """Provenance (§9) reaches the customer document: inputs tagged as
    assumptions are listed in Assumptions & sources, hard inputs are not, and
    the header states the engagement's actual currency instead of a hard-coded
    'USD'. An all-hard engagement omits the assumptions block entirely."""
    eng = client.post("/api/engagements", json={"customer_name": "Prov Co"}).json()
    eid = eng["id"]
    p = client.post(f"/api/engagements/{eid}/personas",
                    json={"name": "KW", "headcount": 10, "source_tag": "Estimate"}).json()
    client.post(f"/api/engagements/{eid}/third-party", json={
        "name": "Okta", "raw_cost": 1000, "source_tag": "CustomerStated"})
    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": p["id"], "target_sku_reference": "Microsoft 365 E3",
        "target_unit_price_annual": 400, "in_scope": True})

    html = client.get(f"/api/engagements/{eid}/readout.html").text
    assert "Inputs carried as assumptions" in html
    assert "KW (persona: estimate)" in html
    assert "Okta (tool" not in html          # hard-tagged input is not disclosed
    assert "Figures in USD" in html  # the engagement's currency, printed live

    # All-hard engagement: the assumptions block is omitted, never a placeholder.
    eng2 = client.post("/api/engagements", json={"customer_name": "Hard Co"}).json()
    p2 = client.post(f"/api/engagements/{eng2['id']}/personas",
                     json={"name": "KW", "headcount": 5}).json()
    client.post(f"/api/engagements/{eng2['id']}/scenarios", json={
        "persona_id": p2["id"], "target_sku_reference": "Microsoft 365 E3",
        "target_unit_price_annual": 400, "in_scope": True})
    html2 = client.get(f"/api/engagements/{eng2['id']}/readout.html").text
    assert "Inputs carried as assumptions" not in html2


def test_engagement_currency_and_market_are_validated(client):
    """The engine never converts currency, so market/currency are validated soft
    refs against the loaded catalog (or the configured defaults with no
    catalog): unset values inherit the accepted pair, an explicit mismatch is
    rejected with a clear error instead of silently printing a readout header
    that contradicts its own numbers."""
    # An engagement created without market/currency inherits the accepted pair.
    eng = client.post("/api/engagements", json={"customer_name": "Ok Co"}).json()
    ok_market, ok_currency = eng["market"], eng["currency"]

    r = client.post("/api/engagements",
                    json={"customer_name": "Euro Co", "currency": ok_currency + "X"})
    assert r.status_code == 422
    assert "never converted" in r.json()["detail"]

    r = client.patch(f"/api/engagements/{eng['id']}", json={"market": ok_market + "X"})
    assert r.status_code == 422
    # Matching values round-trip.
    r = client.patch(f"/api/engagements/{eng['id']}",
                     json={"market": ok_market, "currency": ok_currency})
    assert r.status_code == 200


def test_readout_shows_what_each_person_costs_today(client):
    """The customer document leads with the per-person comparison (GUIDED_PLAN G3):
    one row per group with people, today's cost per person per month split into
    Microsoft + tools, as the interpreter computes it, and an Everyone row."""
    eid = client.post("/api/engagements", json={"customer_name": "Today Co"}).json()["id"]
    a = client.post(f"/api/engagements/{eid}/personas", json={"name": "Office staff", "headcount": 100}).json()
    b = client.post(f"/api/engagements/{eid}/personas", json={"name": "Frontline", "headcount": 40}).json()
    client.post(f"/api/engagements/{eid}/personas", json={"name": "Nobody yet", "headcount": 0})
    for p, price in ((a, 360), (b, 96)):
        client.post(f"/api/engagements/{eid}/current-licenses", json={
            "sku_reference": "Some plan", "quantity_purchased": p["headcount"],
            "quantity_assigned": p["headcount"], "unit_price_paid_annual": price,
            "price_override": True, "overridden_price_annual": price, "persona_ids": [p["id"]]})

    html = client.get(f"/api/engagements/{eid}/readout.html").text
    interp = client.get(f"/api/engagements/{eid}/interpreted").json()

    assert "What Each Person Costs" in html
    # It is the first page after the cover.
    assert html.index("What Each Person Costs") < html.index("The Opportunity")
    section = html.split("<h1>What Each Person Costs</h1>", 1)[1].split("</section>", 1)[0]
    by_pid = {r["persona_id"]: r for r in interp["baselines"]}
    for p in (a, b):
        row = section.split(f"<b>{p['name']}</b>", 1)[1].split("</tr>", 1)[0]
        base = by_pid[p["id"]]
        assert f"<b>${float(base['per_user_monthly']):,.2f}</b>" in row
        assert f"${float(base['microsoft_per_user_monthly']):,.2f} Microsoft" in row
        assert "no change modelled" in row          # no plan: after is today
    assert "Nobody yet" not in section      # a group with no people has no cost to show
    assert "<td>Everyone</td><td class='num'>140</td>" in section
    assert f"${float(interp['summary']['baseline_per_user_monthly']):,.2f}" in section
    # Counts all match the groups: nothing to flag.
    assert "Numbers That Don't Quite Square" not in html


def test_readout_flags_counts_that_dont_square_without_reconciling(client):
    """Seats vs users that don't line up are listed, each with how it is counted;
    no group's cost per person changes because of the list."""
    eng = client.post("/api/engagements", json={"customer_name": "Square Co"}).json()
    eid = eng["id"]
    client.patch(f"/api/engagements/{eid}", json={"supported_headcount": 160})
    a = client.post(f"/api/engagements/{eid}/personas", json={"name": "Office", "headcount": 100}).json()
    b = client.post(f"/api/engagements/{eid}/personas", json={"name": "Field", "headcount": 50}).json()
    client.post(f"/api/engagements/{eid}/current-licenses", json={
        "sku_reference": "Microsoft 365 E3", "quantity_purchased": 110, "quantity_assigned": 105,
        "unit_price_paid_annual": 432, "price_override": True, "overridden_price_annual": 432,
        "persona_ids": [a["id"]]})
    identity = _outcome(client, eid, "identity-sso")
    for name, seats, pids in (("Okta", 200, [a["id"], b["id"]]), ("AV", 120, [a["id"], b["id"]])):
        t = client.post(f"/api/engagements/{eid}/third-party", json={
            "name": name, "raw_cost": 12000, "covered_count_override": seats, "persona_ids": pids}).json()
        client.post(f"/api/engagements/{eid}/coverage", json={
            "outcome_id": identity["id"], "product_kind": "ThirdParty",
            "third_party_product_id": t["id"], "coverage": "Full", "ratified": True})
    client.post(f"/api/engagements/{eid}/scenarios", json={
        "persona_id": a["id"], "target_sku_reference": "Microsoft 365 E5",
        "target_unit_price_annual": 684, "in_scope": True})

    result = client.get(f"/api/engagements/{eid}/result").json()
    kinds = {m["kind"]: m for m in result["views"]["count_mismatches"]}
    assert kinds["groups_vs_supported"]["count"] == 160 and kinds["groups_vs_supported"]["people"] == 150
    lic = kinds["licence_seats"]
    assert (lic["count"], lic["bought"], lic["people"], lic["answer"]) == (105, 110, 100, None)
    assert kinds["tool_more_seats"]["subject"] == "Okta" and kinds["tool_more_seats"]["people"] == 150
    assert kinds["tool_fewer_seats"]["subject"] == "AV"

    html = client.get(f"/api/engagements/{eid}/readout.html").text
    box = html.split("Numbers That Don't Quite Square", 1)[1].split("</div>", 1)[0]
    assert "160 users IT supports; 150 people in the groups" in box
    assert "105 assigned, 110 bought; 100 people in Office" in box
    assert "The 5 unassigned seats ($2,160 a year) are left out until you confirm" in box
    assert "Not yet confirmed, so the other 50 are read as people who stay on it" in box
    assert "Its cost is shared by all 150 people." in box
    # Flagged, not spread: each group's cost per person is the interpreter's baseline.
    interp = client.get(f"/api/engagements/{eid}/interpreted").json()
    per = {r["persona_id"]: r for r in result["views"]["personas"]}
    for base in interp["baselines"]:
        assert per[base["persona_id"]]["today_per_user_monthly"] == float(base["per_user_monthly"])

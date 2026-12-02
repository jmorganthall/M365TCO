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
    assert "Your Third-Party Tools" not in html      # no third-party tools
    assert "Seats Outside These Groups" not in html  # no seat mismatches
    assert "Managed services, software share" not in html  # no managed tools
    assert ">None<" not in html
    # Gone from the customer document (GUIDED_PLAN phase 15): the quick-wins page,
    # the spend bridge and the item-by-item tables (now in the spreadsheet).
    for gone in ("Quick Wins", "Spend Bridge", "Run-Rate Timing", "Retired Completely"):
        assert gone not in html
    # The customer-facing core: the bottom line with every group per user, and
    # the group's own page.
    assert "<h1>The Bottom Line</h1>" in html
    assert "<h2>Per User, per Month</h2>" in html
    assert "<h1>Knowledge Worker</h1>" in html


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
    # The inventory: Okta, 100 users, $500 a user a year in full = $41.67 a month,
    # the managed part included.
    inventory = html.split("<h1>Your Third-Party Tools</h1>")[1].split("</section>")[0]
    # Users, the full yearly cost, then per user a month: 100 × $41.67 × 12 ≈ $50,000.
    assert "<b>Okta</b>" in inventory
    assert ("<td class='num'>100</td><td class='num'>$50,000*</td>"
            "<td class='num'>$41.67*</td>") in inventory
    assert "<td>All third-party tools</td><td></td><td class='num'>$50,000</td>" in inventory
    # Managed: the full price, marked, and one footnote for the software share.
    assert "* Managed service, full price. 50% is the software Microsoft can replace" in inventory
    assert "software share Microsoft can replace:</b> Okta 50%" in html  # the tool's own split
    # The group's page: SSO moves from Okta to E3; Okta's managed part stays, and
    # says why in a few words.
    page = html.split("<h1>KW</h1>")[1].split("</section>")[0]
    assert "<th>Moves to Microsoft 365 E3</th><th>From</th>" in page
    assert "<tr><td>Identity Provider &amp; SSO</td><td>Okta</td></tr>" in page
    assert ("Okta: the managed service <span class='muted small'>· stays: only a managed "
            "service replaces it</span>") in page

    # The math from the web pulls into the readout: the group's change per year is
    # the /compute delta (+ costs more, − saves).
    result = client.post(f"/api/engagements/{eid}/compute").json()
    delta = result["scenarios"][0]["delta_annual"]
    sign = "+" if delta > 0 else "−"
    assert f"{sign}${abs(delta):,.0f}" in page


def test_readout_shows_every_group_per_user(client):
    """Two in-scope groups: the bottom line shows each today, after and the change
    per user per month (views.personas), and each group's page itemises today's
    spend and its future spend per user (views.persona_ledgers, D32)."""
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
    assert "<div class='hero-figure added'>$50,000<span class='per'> a year</span></div>" in html
    # The governing sentence: what the customer does, and what it is worth.
    assert "Retire $30,000 of tools for $80,000 more on Microsoft:" in html
    assert "$150,000 over 36 months at full run rate" in html
    # Every year is the run rate, so the ramp is left out.
    assert "As Contracts Renew" not in html
    # Every group, per user per month: Sales today $16.67 (Okta, $200 a user a
    # year), $50.00 on E5, +$33.33; Engineering $16.67 → $33.33, +$16.66 (after − today, as shown).
    table = html.split("<h2>Per User, per Month</h2>")[1].split("</table>")[0]
    assert ("<td class='num'>100</td><td class='num'>$16.67</td><td class='num'>$50.00</td>"
            "<td class='num'><b><span>+$33.33</span></b></td>") in table
    assert ("<td class='num'>50</td><td class='num'>$16.67</td><td class='num'>$33.33</td>"
            "<td class='num'><b><span>+$16.66</span></b></td>") in table
    # The Sales page: today Okta $16.67 a user; the plan $50.00; the change +$33.33.
    sales = html.split("<h1>Sales</h1>")[1].split("</section>")[0]
    assert "<tr><td>Okta</td><td class='num'>$16.67</td>" in sales
    assert "<tr><td>Microsoft 365 E5</td><td class='num'>$50.00</td>" in sales
    assert "+$33.33</span> <span class='per'>per user per month · <span>+$40,000</span> a year" in sales
    # New capabilities: the targets cover far more than Okta (identity-sso)
    # delivers today, so each persona's page lists its newly-lit capabilities.
    sales_page = html.split("<h1>Sales</h1>")[1].split("<section")[0]
    eng_page = html.split("<h1>Engineering</h1>")[1].split("<section")[0]
    assert "Gains" in sales_page and "Gains" in eng_page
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
    new_section = sales_page.split("Gains")[1].split("</div></div>")[0]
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
    # The group's lines, as services/results.persona_ledgers gives them.
    from app.services.results import views
    result["views"] = {**views(result), "persona_ledgers": {"p1": {
        "persona_id": "p1", "headcount": 10, "today": [], "after": [],
        "today_per_user_monthly": 0, "after_per_user_monthly": 0, "delta_per_user_monthly": 0,
        "today_annual": 0, "after_annual": 0, "delta_annual": 0, "delta_horizon": 0,
        "horizon_years": 3}}}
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
    """The guided "what each person costs you today" table is in the customer
    document, with the interpreter's figures (GUIDED_PLAN G3) — one per group with
    people, and the Everyone row from the summary."""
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

    assert "What Each Person Costs Today" in html
    section = html.split("What Each Person Costs Today", 1)[1].split("</section>", 1)[0]
    by_pid = {r["persona_id"]: r for r in interp["baselines"]}
    for p in (a, b):
        row = section.split(f"<td>{p['name']}</td>", 1)[1].split("</tr>", 1)[0]
        assert f"${float(by_pid[p['id']]['per_user_monthly']):,.2f}" in row
    assert "Nobody yet" not in section      # a group with no people has no cost to show
    assert "<td>Everyone</td><td class='num'>140</td>" in section
    assert f"${float(interp['summary']['baseline_per_user_monthly']):,.2f}" in section

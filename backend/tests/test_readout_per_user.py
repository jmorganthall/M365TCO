"""The customer PDF's per-user views (GUIDED_PLAN phase 15, TARGET_SCHEMA D32):
each group's lines add up to its totals, how the groups' change adds up to the run
rate, and seats outside the groups reported with the answer given."""


def _setup(client):
    eid = client.post("/api/engagements", json={"customer_name": "Per User Co"}).json()["id"]
    outs = {o["seed_key"]: o["id"] for o in client.get(f"/api/engagements/{eid}/outcomes").json()}
    office = client.post(f"/api/engagements/{eid}/personas", json={"name": "Office", "headcount": 400}).json()
    field = client.post(f"/api/engagements/{eid}/personas", json={"name": "Field", "headcount": 900}).json()
    client.post(f"/api/engagements/{eid}/current-licenses", json={
        "sku_reference": "Office 365 E3", "quantity_assigned": 400, "quantity_purchased": 420,
        "unit_price_paid_annual": 253.20, "persona_ids": [office["id"]], "unused_seats_answer": "NotNeeded"})
    client.post(f"/api/engagements/{eid}/current-licenses", json={
        "sku_reference": "Office 365 F3", "quantity_assigned": 920, "quantity_purchased": 920,
        "unit_price_paid_annual": 43.92, "persona_ids": [field["id"]]})
    ids = {}
    for name, cost, seats, pids, keys, managed, answer in (
            ("Okta", 78000, 1500, [office["id"], field["id"]], ["identity-sso"], False, "ExtraSeats"),
            ("Awareness", 23000, 500, [office["id"]], ["security-awareness"], False, "PeopleWhoStay"),
            ("Device service", 9900, 1300, [office["id"], field["id"]], ["device-management"], True, None),
            ("Duo", 3600, 100, [field["id"]], ["identity-mfa"], False, None)):
        t = client.post(f"/api/engagements/{eid}/third-party", json={
            "name": name, "raw_cost": cost, "covered_count_override": seats, "persona_ids": pids,
            "is_managed": managed}).json()
        ids[name] = t["id"]
        for k in keys:
            client.post(f"/api/engagements/{eid}/coverage", json={
                "outcome_id": outs[k], "product_kind": "ThirdParty",
                "third_party_product_id": t["id"], "coverage": "Full", "ratified": True})
        if answer:
            client.patch(f"/api/engagements/{eid}/third-party/{t['id']}", json={"extra_seats_answer": answer})
    for pid, sku, price in ((office["id"], "Microsoft 365 E3", 433.20), (field["id"], "Microsoft 365 F3", 96)):
        client.post(f"/api/engagements/{eid}/scenarios", json={
            "persona_id": pid, "target_sku_reference": sku, "target_unit_price_annual": price, "in_scope": True})
    return eid, office, field, ids


def test_each_groups_lines_add_up_to_its_totals(client):
    eid, office, field, _ = _setup(client)
    views = client.get(f"/api/engagements/{eid}/result").json()["views"]
    by = {v["persona_id"]: v for v in views["personas"]}
    for pid in (office["id"], field["id"]):
        led = views["persona_ledgers"][pid]
        for side, total in (("today", "today_annual"), ("after", "after_annual")):
            rows = led[side]
            assert abs(sum(r["annual"] for r in rows) - led[total]) <= 0.01 * len(rows), (pid, side)
        # The page's totals are the table's (views.personas).
        for k in ("today_per_user_monthly", "after_per_user_monthly", "delta_per_user_monthly"):
            assert led[k] == by[pid][k]
    # Field: the device service's software goes with F3, its managed part stays.
    field_led = views["persona_ledgers"][field["id"]]
    device = next(r for r in field_led["today"] if r["name"] == "Device service")
    assert device["partly"] and not device["goes"]
    assert any(r["name"] == "Device service: the managed service" for r in field_led["after"])


def test_the_groups_change_adds_up_to_the_run_rate(client):
    eid, *_ = _setup(client)
    result = client.get(f"/api/engagements/{eid}/result").json()
    parts = result["views"]["run_rate_parts"]
    total = (parts["groups_annual"] + parts["extra_seats_annual"]
             + parts["untouched_quick_wins_annual"] + parts["unused_annual"])
    assert abs(total - parts["run_rate_annual"]) <= 0.01
    assert parts["run_rate_annual"] == result["rollup"]["headline"]["run_rate_annual"]
    # Okta's 200 extra seats at $52 a user go with it; 20 unused E3 seats are dropped.
    assert parts["extra_seats_annual"] == 10400.0
    assert parts["unused_annual"] == 5064.0


def test_seat_differences_report_each_answer_and_the_gap_to_what_is_bought(client):
    eid, _, _, ids = _setup(client)
    v = client.get(f"/api/engagements/{eid}/result").json()["views"]["seat_differences"]
    rows = {r["id"]: r for r in v["rows"]}
    assert rows[ids["Okta"]]["state"] == "retired" and rows[ids["Okta"]]["retired_annual"] == 10400.0
    assert rows[ids["Awareness"]]["state"] == "kept" and rows[ids["Awareness"]]["extra_annual"] == 4600.0
    licence = next(r for r in rows.values() if r["kind"] == "licence")
    assert (licence["name"], licence["extra_seats"], licence["state"]) == ("Office 365 F3", 20, "carried_forward")
    # Duo: 100 seats for 900 people, each priced at $36 a user: $28,800 above the
    # $3,600 bought — the only gap, since extra seats are priced the same per user.
    duo = rows[ids["Duo"]]
    assert duo["state"] == "short" and duo["difference_annual"] == 28800.0
    assert v["difference_annual"] == 28800.0
    html = client.get(f"/api/engagements/{eid}/readout.html").text
    section = html.split("<h2>Where Seats and People Differ</h2>")[1].split("</section>")[0]
    assert "200 extra seats go with it: saves $10,400" in section
    assert "These figures are $28,800 a year above what you buy" in section


def test_why_a_tool_stays_and_what_moves(client):
    eid, office, field, ids = _setup(client)
    led = client.get(f"/api/engagements/{eid}/result").json()["views"]["persona_ledgers"]
    # Office on E3: awareness training stays, because E3 has no security awareness.
    office_after = {r["name"]: r for r in led[office["id"]]["after"]}
    awareness = office_after["Awareness"]
    assert awareness["missing_outcome_ids"] and not awareness["managed_only"]
    # Field on F3: the device service's software goes; its managed part stays for
    # want of a managed service, and SSO moves from Okta to F3.
    field_after = {r["name"]: r for r in led[field["id"]]["after"]}
    assert field_after["Device service: the managed service"]["managed_only"] is True
    moved = {m["today"][0]: m["after"] for m in led[field["id"]]["moved"]}
    assert moved["Okta"] == ["Microsoft 365 F3"]


def test_the_waterfall_adds_up(client):
    eid, *_ = _setup(client)
    p = client.get(f"/api/engagements/{eid}/result").json()["views"]["run_rate_parts"]
    after = p["today_annual"] - p["tools_retired_annual"] + p["microsoft_change_annual"] + p["services_added_annual"]
    assert abs(after - p["after_annual"]) <= 0.01
    assert abs(p["today_annual"] - p["after_annual"] - p["groups_annual"]) <= 0.01


def test_outcome_vendors_show_who_delivers_each_outcome_before_and_after(client):
    """GUIDED_PLAN G28: outcome by outcome, the vendors today and with the plans,
    and how each vendor's outcomes move (group by group, so a vendor kept by one
    group and replaced in another shows both)."""
    eid, office, field, ids = _setup(client)
    client.patch(f"/api/engagements/{eid}/third-party/{ids['Okta']}", json={"name": "Okta (SSO)"})
    v = client.get(f"/api/engagements/{eid}/result").json()["views"]["outcome_vendors"]
    outcomes = {o["id"]: o["seed_key"] for o in client.get(f"/api/engagements/{eid}/outcomes").json()}
    rows = {outcomes[r["outcome_id"]]: r for r in v["rows"]}
    # "Okta (SSO)" is Okta: its trailing "(…)" is dropped when no vendor is entered.
    # Office 365 E3 already delivers SSO, so today it is Microsoft and Okta.
    assert rows["identity-sso"]["today"] == ["Microsoft", "Okta"]
    assert rows["identity-sso"]["after"] == ["Microsoft"]
    # Awareness: E3 (Office) keeps it; F3 (Field) doesn't hold it — so it stays.
    assert rows["security-awareness"]["after"] == ["Awareness"]
    flows = {(f["from"], f["to"]): f["outcomes"] for f in v["flows"]}
    assert flows[("Okta", "Microsoft")] == 1 and flows[("Duo", "Microsoft")] == 1
    assert "Okta" not in v["vendors_after"] and v["vendors_after"][0] == "Microsoft"
    # Each vendor's number is the outcomes it delivers on that side.
    assert v["outcomes_after"]["Microsoft"] == sum(1 for r in v["rows"] if "Microsoft" in r["after"])

    html = client.get(f"/api/engagements/{eid}/readout.html").text
    page = html.split("<div class='eyebrow'>Outcomes</div>")[1].split("</section>")[0]
    assert "<svg class='vendor-flow'" in page and "Identity Provider &amp; SSO" in page
    # Three pillars: one pill per outcome; today's third-party vendors; who with
    # the plans, Microsoft first, showing today's Microsoft spend beside it.
    assert page.count("rx='10.0'") == len(v["rows"])            # the outcome pills
    assert "Okta" in page and "/ yr · today $" in page
    assert page.index(">Microsoft<") < page.index(">Awareness*<", page.index(">Microsoft<"))
    assert "Become" in page.split("</h1>")[0]


def test_a_vendor_entered_names_the_tool(client):
    eid, _, _, ids = _setup(client)
    client.patch(f"/api/engagements/{eid}/third-party/{ids['Duo']}", json={"vendor": "Cisco"})
    v = client.get(f"/api/engagements/{eid}/result").json()["views"]["outcome_vendors"]
    assert "Cisco" in v["vendors_today"] and "Duo" not in v["vendors_today"]


def test_inventory_says_who_has_a_tool_in_the_fewest_words(client):
    eid = client.post("/api/engagements", json={"customer_name": "Held Co"}).json()["id"]
    ps = [client.post(f"/api/engagements/{eid}/personas", json={"name": n, "headcount": 10}).json()["id"]
          for n in ("A", "B", "C", "D")]
    client.post(f"/api/engagements/{eid}/third-party", json={
        "name": "Most", "raw_cost": 1200, "persona_ids": ps[:3]})
    client.post(f"/api/engagements/{eid}/third-party", json={
        "name": "Few", "raw_cost": 1200, "persona_ids": ps[:1]})
    inv = client.get(f"/api/engagements/{eid}/readout.html").text.split(
        "<h1>Your Third-Party Tools</h1>")[1].split("</section>")[0]
    assert "<b>Most</b><div class='muted small'>All groups except D" in inv
    assert "<b>Few</b><div class='muted small'>A" in inv


def test_a_name_from_the_tool_is_marked_vendor_not_entered(client):
    eid, _, _, ids = _setup(client)
    client.patch(f"/api/engagements/{eid}/third-party/{ids['Okta']}", json={"vendor": "Okta"})
    v = client.get(f"/api/engagements/{eid}/result").json()["views"]["outcome_vendors"]
    assert "Okta" not in v["vendor_not_entered"] and "Duo" in v["vendor_not_entered"]
    page = client.get(f"/api/engagements/{eid}/readout.html").text.split(
        "<div class='eyebrow'>Outcomes</div>")[1].split("</section>")[0]
    assert ">Duo*<" in page and ">Okta<" in page
    assert "* Tool name: vendor not entered." in page


def test_the_screen_and_the_document_say_the_same(client):
    """GUIDED_PLAN phase 20: every word and figure the Readout screen draws
    (`views.readout`) is in the document the PDF prints, section by section."""
    import html as h
    import re

    eid, office, _, ids = _setup(client)
    client.patch(f"/api/engagements/{eid}/third-party/{ids['Okta']}", json={"renewal_date": "2027-09-30"})
    readout = client.get(f"/api/engagements/{eid}/result").json()["views"]["readout"]
    assert [g["persona_id"] for g in readout["groups"]][0] == office["id"]
    for key in ("bottom_line", "outcomes", "tools", "today", "groups", "seats", "assumptions", "next_steps"):
        assert readout[key], key
    # Not drawn: shapes and styles, hover text, and the label of an empty list.
    skip = {"d", "kind", "tone", "persona_id", "alt", "description", "gains_label", "gives_up_label"}

    def texts(x, key=""):
        if isinstance(x, dict):
            return [t for k, v in x.items() if k not in skip for t in texts(v, k)]
        if isinstance(x, list):
            return [t for v in x for t in texts(v, key)]
        return [x] if isinstance(x, str) and x.strip() else []
    flat = lambda t: re.sub(r"\s+", "", t)
    page = flat(h.unescape(re.sub(r"<[^>]+>", "", client.get(f"/api/engagements/{eid}/readout.html").text)))
    said = texts(readout)
    assert len(said) > 100
    assert [t for t in said if flat(t) not in page] == []

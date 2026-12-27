"""The readout's words and figures, once (GUIDED_PLAN phase 20).

The customer PDF, the HTML readout and the Readout screen say the same thing. This
module writes what each section says: its headings, its formatted figures, its
tables and the geometry of its pictures, all plain text and numbers with no markup.
`services/readout.py` prints it as HTML and PDF; the screen draws it from
`result.views.readout`. A renderer chooses colours and layout, never a word or a
number, so the two can't drift apart.

It is pure and only displays what the engine, the interpreter and
`services/results` already worked out.

Shapes: a **cell** is `{text, tone, strong, muted, sub, note, num}` (`tone` "pos" is
a saving, `sub` a second line, `note` a short aside); a **table** is `{columns:
[{label, num}], rows: [{kind, cells}]}`, where kind is "", "subtotal" or "total";
**runs** are text split where the bold changes, `[{text, bold}]`.
"""

from __future__ import annotations

from decimal import Decimal

from .. import models
from . import help_text

_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
MS = "Microsoft"


# ---- Formatting --------------------------------------------------------------

def segment_label(segment: str | None) -> str:
    """Customer-facing segment name: the sheet's 'Charity' reads as 'Nonprofit'."""
    return "Nonprofit" if models.sheet_segment(segment) == "charity" else (segment or "Commercial")


def num(v) -> float:
    return float(v or 0)


def usd0(v) -> str:
    return f"${abs(num(v)):,.0f}"


def usd(v) -> str:
    v = num(v)
    return f"−${abs(v):,.0f}" if v < 0 else f"${v:,.0f}"


def usd2(v) -> str:
    """Per-person amounts keep their cents ($32.29), as the guided screen shows them."""
    v = num(v)
    return f"−${abs(v):,.2f}" if v < 0 else f"${v:,.2f}"


def short(name: str) -> str:
    """An outcome's abbreviation when its name carries one ("… (SIEM)" → SIEM)."""
    if name.endswith(")") and "(" in name:
        inner = name[name.rindex("(") + 1:-1]
        if inner and len(inner) <= 12:
            return inner
    return name


def pct(v) -> str:
    return f"{num(v) * 100:.0f}%"


def count(n: int) -> str:
    """A small count in words, as running text reads it ("three", not "3")."""
    return _WORDS[n] if 0 <= n < len(_WORDS) else f"{n:,}"


def plural(n: int, one: str, many: str | None = None) -> str:
    return one if n == 1 else (many or one + "s")


def ratio(v) -> str:
    d = Decimal(str(v or 0))
    d = d.to_integral_value() if d == d.to_integral_value() else d.normalize()
    return format(d, "f")


# ---- Cells, tables, runs -------------------------------------------------------

def cell(text, **kw) -> dict:
    return {"text": str(text), **kw}


def figure(text, **kw) -> dict:
    return cell(text, num=True, **kw)


def amount(v) -> dict:
    """Savings-positive finance notation: a saving plain (green), an added cost in
    brackets — never a minus sign next to the word savings."""
    v = num(v)
    if v > 0:
        return figure(usd0(v), tone="pos")
    return figure(f"({usd0(v)})" if v < 0 else "$0")


def change(v, places: int = 2, **kw) -> dict:
    """A change in cost, signed for a person to read: + costs more, − saves."""
    v = num(v)
    if round(v, places) == 0:
        return figure(f"${0:,.{places}f}", **kw)
    text = f"{'+' if v > 0 else '−'}${abs(v):,.{places}f}"
    return figure(text, **kw) if v > 0 else figure(text, tone="pos", **kw)


def row(*cells, kind: str = "") -> dict:
    return {"kind": kind, "cells": list(cells)}


def table(columns: list[str], rows: list[dict]) -> dict:
    """A label starting with "#" heads a column of figures."""
    return {"columns": [{"label": c.lstrip("#"), "num": c.startswith("#")} for c in columns],
            "rows": rows}


def run(text: str, bold: bool = False) -> dict:
    return {"text": text, "bold": bold}


# ---- The content ---------------------------------------------------------------

def content(eng: models.Engagement, interp, result: dict, gaps: list[dict]) -> dict:
    """Every section of the readout, in the order it is read. A section with
    nothing to say is None (or an empty list), and no renderer shows it."""
    return _Content(eng, interp, result, gaps).build()


def ramp(h: dict) -> dict | None:
    """The years to the full run rate, as bars from one shared zero line: a net cost
    to its left, a saving to its right, on one scale. None when every year is
    already the full run rate, which would say nothing."""
    years = h.get("years") or []
    if not years or ramp_is_flat(h):
        return None
    rr = num(h.get("run_rate_annual"))
    rows = [(f"Year {y['year']}", num(y["amount"]), num(y["cumulative"])) for y in years]
    rows.append(("Full run rate", rr, None))
    neg = max([-v for _, v, _ in rows if v < 0] + [0.0])
    span = (neg + max([v for _, v, _ in rows if v > 0] + [0.0])) or 1.0
    zero = round(neg / span * 100, 1)
    out = []
    for label, v, cum in rows:
        width = max(round(abs(v) / span * 100, 1), 0.5 if v else 0)
        out.append({"label": label, "full": cum is None, "tone": "pos" if v >= 0 else "neg",
                    "left": zero if v >= 0 else round(zero - width, 1), "width": width,
                    "amount": amount(v),
                    "to_date": f"{amount(cum)['text']} to date" if cum is not None else ""})
    return {"title": "As Contracts Renew", "zero": zero if neg else None, "rows": out}


def ramp_is_flat(h: dict) -> bool:
    rr = num(h.get("run_rate_annual"))
    return all(num(y["amount"]) == rr for y in h.get("years") or [])


class _Content:
    def __init__(self, eng, interp, result, gaps):
        self.eng, self.interp, self.result, self.gaps = eng, interp, result, gaps
        self.views = result.get("views") or {}
        self.rollup = result.get("rollup") or {}
        self.h = self.rollup.get("headline") or {}
        self.months = int(self.h.get("horizon_months") or 0)
        self.scenarios = result.get("scenarios") or []
        self.in_scope = [s for s in self.scenarios if s.get("in_scope")]
        self.new_by_pid = {n["persona_id"]: n for n in result.get("new_outcomes") or []}
        self.dropped_by_pid = {d["persona_id"]: d for d in result.get("dropped_capability") or []}
        self.personas = {p.id: p for p in eng.personas}
        self.products = {t.id: t for t in eng.third_party_products}
        self.outcome_name = {o.id: o.name for o in eng.outcomes}

    def build(self) -> dict:
        return {
            "bottom_line": self.bottom_line(),
            "outcomes": self.outcomes(),
            "tools": self.tools(),
            "today": self.today(),
            "groups": [g for s in self.in_scope if (g := self.group(s))],
            "seats": self.seats(),
            "sections": self.sections(),
            "mdr": self.mdr(),
            "assumptions": self.assumptions(),
            "next_steps": self.next_steps(),
        }

    def _name(self, outcome_id: str) -> str:
        return self.outcome_name.get(outcome_id, outcome_id)

    def _group_name(self, persona_id: str) -> str:
        return getattr(self.personas.get(persona_id), "name", "") or "Group"

    # ---- The bottom line: the answer, why, and every group ------------------------
    def no_date_contracts(self) -> list[str]:
        """The contracts with no renewal date, each once: the tool, the licence, or
        the Microsoft agreement whose missing date times an amount."""
        lic_names = {l.id: l.sku_reference for l in self.eng.current_licenses}
        return sorted({
            self.products[i["third_party_product_id"]].name
            if i.get("third_party_product_id") in self.products
            else lic_names.get(i.get("license_id")) or "the Microsoft agreement"
            for i in self.h.get("items") or [] if i.get("date_missing")})

    def bottom_line(self) -> dict:
        """Minto: the governing sentence, the waterfall that proves it, then every
        group. Every figure is the backend's (views.run_rate_parts, views.personas)."""
        h, parts = self.h, self.views.get("run_rate_parts") or {}
        rr = num(parts.get("run_rate_annual", h.get("run_rate_annual")))
        tools = num(parts.get("tools_retired_annual"))
        ms = num(parts.get("microsoft_change_annual"))
        svc = num(parts.get("services_added_annual"))
        share = num(parts.get("run_rate_pct_of_today"))

        # The governing sentence: what the customer does, and what it is worth.
        sentence = ""
        if tools or ms:
            gets = [f"Retire {usd0(tools)} of tools"] if tools else []
            if ms > 0:
                gets.append(f"{'for' if tools else 'Spend'} {usd0(ms)} more on Microsoft")
            elif ms < 0:
                gets.append(f"{'and spend' if tools else 'Spend'} {usd0(-ms)} less on Microsoft")
            if svc:
                gets.append(f"plus {usd0(svc)} of our services")
            verdict = (f"{abs(share):g}% less than today" if rr > 0 else
                       f"{abs(share):g}% more than today" if rr < 0 else "the same as today")
            sentence = " ".join(gets) + f": {verdict}."

        # The waterfall: today → what goes → what's added → with the plans → the
        # changes outside the groups → each year (+ costs more, − saves).
        rows = []
        if self.in_scope:
            rows.append(row(cell("Today"), figure(usd0(parts.get("today_annual"))), kind="subtotal"))
            if tools:
                rows.append(row(cell("Tools retired"), change(-tools, 0)))
            if ms:
                rows.append(row(cell("Microsoft"), change(ms, 0)))
            if svc:
                rows.append(row(cell("Our services"), change(svc, 0)))
            rows.append(row(cell("With the plans"), figure(usd0(parts.get("after_annual"))), kind="subtotal"))
        for label, key in (("Extra seats retired", "extra_seats_annual"),
                           ("Duplicate tools, groups with no plan", "untouched_quick_wins_annual"),
                           ("Unused licences dropped", "unused_annual")):
            if abs(num(parts.get(key))) >= 0.5:
                rows.append(row(cell(label), change(-num(parts.get(key)), 0)))
        rows.append(row(cell("Each year"), change(-rr, 0, strong=True), kind="total"))

        notes = []
        no_dates = self.no_date_contracts()
        if ramp_is_flat(h):
            notes.append("Full run rate from day one"
                         + (f": no renewal date for {count(len(no_dates))} "
                            f"{plural(len(no_dates), 'contract')}." if no_dates else "."))
        assumed = sum(1 for lic in self.eng.licenses_in_scope if lic.source_tag == "ListPrice")
        if assumed:
            notes.append(f"List prices assumed for {count(assumed)} {plural(assumed, 'licence')}.")
        n_drop = len(self.result.get("dropped_capability") or [])
        if n_drop:
            notes.append(f"Includes capability trade-offs for {count(n_drop)} {plural(n_drop, 'group')}.")
        return {
            "eyebrow": "Microsoft 365 · Licensing View", "title": "The Bottom Line",
            "saves": rr > 0, "figure": usd0(abs(rr)), "per": "a year", "sentence": sentence,
            "horizon": f"{usd0(h.get('run_rate_horizon_amount'))} over {self.months} months at full run rate",
            "waterfall": {"columns": [], "rows": rows}, "note": " ".join(notes),
            "groups": self._groups_table(), "ramp": ramp(h),
        }

    def _groups_table(self) -> dict | None:
        """Every group today and after, per user per month (views.personas and
        views.persona_totals). Nothing is added up here."""
        rows = [v for v in self.views.get("personas") or [] if v["headcount"] > 0]
        if not rows:
            return None
        t = self.views["persona_totals"]

        def figures(v, strong=False):
            return (figure(f"{v['headcount']:,}"), figure(usd2(v["today_per_user_monthly"])),
                    figure(usd2(v["after_per_user_monthly"])),
                    change(v["delta_per_user_monthly"], 2, strong=strong), change(v["delta_annual"], 0))
        return {"title": "Per User, per Month", **table(
            ["Group", "#People", "#Today", "#Future", "#Change", "#Per year"],
            [row(cell(self._group_name(v["persona_id"]), strong=True,
                      sub=(v["plan"] or "") if v["has_plan"] else "No change"), *figures(v, True)) for v in rows]
            + [row(cell("Everyone"), *figures(t), kind="total")])}

    # ---- Outcomes: who delivers what, today and with the plans ---------------------
    def outcomes(self) -> dict | None:
        """Three pillars (views.outcome_vendors, GUIDED_PLAN G28): each outcome a third
        party delivers; the third-party vendors that deliver them today; and who
        delivers them with the plans. Vendor boxes are as tall as their yearly spend.
        What moves to Microsoft is at the top and converges on one point; what stays
        is at the bottom, unchanged. The picture is given as shapes to draw."""
        v = self.views.get("outcome_vendors") or {}
        rows = v.get("rows") or []
        if not rows or not self.in_scope:
            return None
        spend_t, spend_a = v.get("spend_today") or {}, v.get("spend_after") or {}
        unnamed = set(v.get("vendor_not_entered") or [])
        name = self._name
        cut = lambda t, n: t if len(t) <= n else t[:n - 1] + "…"

        def pill_label(text: str) -> str:
            """Fit a pill: drop a trailing "(…)", else use it when it's an abbreviation."""
            if len(text) <= 34:
                return text
            if text.endswith(")") and " (" in text:
                head, abbr = text[:text.rindex(" (")], text[text.rindex("(") + 1:-1]
                return head if len(head) <= 34 else (abbr if len(abbr) <= 12 else cut(head, 34))
            return cut(text, 34)

        # Who each outcome leaves today (third parties only) and where it lands.
        third = lambda vs: [x for x in vs if x != MS]
        # An outcome moves when a third-party vendor that delivers it today goes.
        moves = lambda r: any(x not in r["after"] for x in third(r["today"]))
        to_ms = lambda r: MS in r["after"] and moves(r)

        # Middle: today's third-party vendors, those that go to Microsoft first.
        flows = [f for f in v.get("flows") or [] if f["from"] != MS]
        goes = lambda x: any(f["from"] == x and f["to"] != x for f in flows)
        stays = lambda x: any(f["from"] == x and f["to"] == x for f in flows)
        mids = []
        for r in rows:
            for x in third(r["today"]):
                if x not in mids:
                    mids.append(x)
        mids.sort(key=lambda x: (not goes(x), stays(x)))
        # Outcomes in the order of the vendor they leave, those moving to Microsoft
        # first, so lines cross as little as they can.
        first = lambda r: min((mids.index(x) for x in third(r["today"])), default=len(mids))
        rows = sorted(rows, key=lambda r: (not to_ms(r), not moves(r), first(r), name(r["outcome_id"])))
        rights = [MS] if any(f["to"] == MS for f in flows) or MS in {a for r in rows for a in r["after"]} else []
        rights += [x for r in rows for x in r["after"] if x != MS and x not in mids]
        rights += [x for x in mids if stays(x)]
        rights = list(dict.fromkeys(rights))

        # Geometry: outcome pills set the height; vendor boxes share one $/px scale.
        width, pill_w, pill_h = 640, 196, 20
        mid_x, mid_w, right_x = 258, 150, 470
        right_w = width - right_x
        # Fill the page: the outcomes spread over about 460px, 28–46px apart.
        pitch = min(max(460 / len(rows), 28), 46)
        pill_gap = pitch - pill_h
        height = len(rows) * pitch - pill_gap
        box_gap, min_h = 10, 30
        total = max(sum(spend_t.get(x, 0) for x in mids), sum(spend_a.get(x, 0) for x in rights), 1)

        def stack(names, spend):
            avail = height - box_gap * (len(names) - 1)
            scale = max(avail, len(names) * min_h) / total
            out, y = {}, 0.0
            for x in names:
                h = max(spend.get(x, 0) * scale, min_h)
                out[x] = (y, h)
                y += h + box_gap
            return out, y - box_gap
        mid_box, mid_h = stack(mids, spend_t)
        right_box, right_h = stack(rights, spend_a)

        # Line each middle block up with where it ends: the vendors consolidating
        # into one block are stacked as a group centred on it; a vendor that stays
        # (even partly) is centred on its own block, at the bottom.
        def lands(x):
            if x in right_box and stays(x):
                return x
            out = [f for f in flows if f["from"] == x and f["to"] in right_box]
            return max(out, key=lambda f: (f["to"] == MS, f["outcomes"]))["to"] if out else x
        placed, cursor = {}, 0.0
        for t in rights:
            group = [x for x in mids if lands(x) == t]
            if not group:
                continue
            group_h = sum(mid_box[x][1] for x in group) + box_gap * (len(group) - 1)
            ty, th = right_box[t]
            y = max(ty + th / 2 - group_h / 2, cursor)
            for x in group:
                placed[x] = (y, mid_box[x][1])
                y += mid_box[x][1] + box_gap
            cursor = y
        for x in mids:                      # anything that lands nowhere drawn: below
            if x not in placed:
                placed[x] = (cursor, mid_box[x][1])
                cursor += mid_box[x][1] + box_gap
        mid_box = placed
        mid_h = max((y + h for y, h in mid_box.values()), default=0)
        height = max(height, mid_h, right_h)

        lines, dots = [], []

        def line(x1, y1, x2, y2, moving, w=1.5, bend=None, opacity=0.8):
            a, b = (x1 + bend, x2 - bend) if bend else ((x1 + x2) / 2, (x1 + x2) / 2)
            lines.append({"d": f"M{x1},{y1} C{a},{y1} {b},{y2} {x2},{y2}", "moves": moving,
                          "width": w, "opacity": opacity})
        pill_y = {r["outcome_id"]: k * pitch for k, r in enumerate(rows)}
        # Outcome → today's vendor: one line per pair, spread down the vendor's box.
        slots = {x: [] for x in mids}
        for r in rows:
            for x in third(r["today"]):
                slots[x].append(r)
        for x, rs in slots.items():
            y0, h = mid_box[x]
            for k, r in enumerate(rs):
                line(pill_w, pill_y[r["outcome_id"]] + pill_h / 2,
                     mid_x, y0 + h * (k + 1) / (len(rs) + 1), moves(r), bend=30)
        # Outcomes no third party delivers today run straight to where they land.
        for r in rows:
            if not third(r["today"]):
                for a in r["after"]:
                    if a in right_box:
                        line(pill_w, pill_y[r["outcome_id"]] + pill_h / 2,
                             right_x, right_box[a][0] + right_box[a][1] / 2, True)
        # Today's vendor → with the plans: everything going to one vendor meets at
        # one point on its left edge — the simplification, drawn.
        for f in flows:
            if f["from"] not in mid_box or f["to"] not in right_box:
                continue
            y0, h = mid_box[f["from"]]
            ry, rh = right_box[f["to"]]
            y2, moving = ry + rh / 2, f["to"] != f["from"]
            line(mid_x + mid_w, y0 + h / 2, right_x, y2, moving,
                 w=round(min(1.5 + 1.2 * f["outcomes"], 8), 1), opacity=0.7)
            if moving:
                dots.append({"x": right_x, "y": y2})

        def box(x, spot, w, vendor, spend, kind, was=None):
            label = vendor + ("*" if vendor in unnamed else "")
            if len(label) > 26:
                bare = label.rstrip("*")
                label = cut(bare, 25) + label[len(bare):]
            return {"x": x, "y": spot[0], "w": w, "h": spot[1], "label": label, "kind": kind,
                    "sub": f"{usd0(spend)} / yr" + (f" · today {usd0(was)}" if was is not None else "")}
        boxes = [box(mid_x, mid_box[x], mid_w, x, spend_t.get(x, 0), "stays" if x in right_box else "goes")
                 for x in mids]
        boxes += [box(right_x, right_box[x], right_w, x, spend_a.get(x, 0),
                      "microsoft" if x == MS else "stays", spend_t.get(x) if x == MS else None)
                  for x in rights]

        n_from = len(mids) + (1 if MS in (v.get("vendors_today") or []) else 0)
        n_to = len(rights)
        return {
            "eyebrow": "Outcomes",
            "title": f"{count(n_from).capitalize()} {plural(n_from, 'Vendor')} Become {count(n_to).capitalize()}",
            "lede": "What moves to Microsoft is at the top; what stays is at the bottom. "
                    "Box height is yearly spend.",
            "heads": ["Outcome", "Today", "With the plans"],
            "alt": "Each outcome, the vendors that deliver it today, and who delivers it with the plans",
            "note": "* Tool name: vendor not entered." if unnamed & (set(mids) | set(rights)) else "",
            "picture": {
                "width": width, "height": height, "lines": lines, "dots": dots, "boxes": boxes,
                "pills": [{"x": 0, "y": pill_y[r["outcome_id"]], "w": pill_w, "h": pill_h,
                           "label": pill_label(name(r["outcome_id"]))} for r in rows]},
        }

    # ---- Third-party tool inventory ------------------------------------------------
    def tools(self) -> dict | None:
        """Every third-party tool: the users it covers, its price per user per month
        (D32; a managed tool's managed part included) and the outcomes it covers —
        as the interpreter reads them."""
        from tco_engine.interpret import MANAGED_PREFIX

        by_id = {t.id: t for t in self.interp.tools}
        # Out of scope (D33) is in no figure: named once in the appendix instead.
        tools = [t for t in self.interp.tools if not t.managed_share_of and t.comparison != "OutOfScope"]
        if not tools:
            return None
        # A tool missing its cost, users or uses is left out of the document (§5) —
        # the interpreter's `tool_incomplete` finding, the same one Review shows.
        left_out = {f.tool_id for f in self.interp.findings if f.code == "tool_incomplete"}
        names = {p.id: p.name for p in self.eng.personas}
        managed_pcts: set[str] = set()

        def tool_row(t):
            share = by_id.get(MANAGED_PREFIX + t.id)
            per_user = t.cost_per_person + (share.cost_per_person if share else 0)
            annual = t.effective_annual_cost + (share.effective_annual_cost if share else 0)
            outs = set(t.delivered_outcome_ids) | (set(share.delivered_outcome_ids) if share else set())
            uses = sorted(self.outcome_name[o] for o in outs if o in self.outcome_name)
            # Who has it, in the fewest words: all, the groups, or all but a few.
            has = [p for p in names if p in set(t.applies_to)]
            lacks = [p for p in names if p not in set(t.applies_to)]
            if t.assumed or (not lacks and len(names) > 1):
                held = "All groups"
            elif has and len(lacks) < len(has) and len(names) > 2:
                held = "All groups except " + ", ".join(names[p] for p in lacks)
            else:
                held = ", ".join(names[p] for p in has) or "No group"
            # A managed tool shows its full price, marked; the footnote says what share
            # counts as software Microsoft can replace (G14, ENGINE_SPEC 6.5).
            star = "*" if share else ""
            if share:
                managed_pcts.add(pct(t.tooling_pct))
            if t.id in left_out:
                held += " · left out: no cost or users"
            does = ("No Microsoft equivalent" if t.comparison == "NoMicrosoftEquivalent"
                    else ", ".join(uses) or "Uses not confirmed")
            return annual, row(cell(t.name, strong=True, sub=held), figure(f"{t.people_covered:,}"),
                               figure(usd0(annual) + star), figure(usd2(num(per_user) / 12) + star), cell(does))

        priced = sorted((tool_row(t) for t in tools), key=lambda x: -num(x[0]))
        note = ""
        if managed_pcts:
            share = " or ".join(sorted(managed_pcts))
            note = (f"* Managed service, full price. {share} is the software Microsoft "
                    "can replace; the rest is the provider's management, which stays unless a managed "
                    "service replaces it.")
        return {
            "eyebrow": "Today", "title": "Your Third-Party Tools",
            "lede": "Every tool in this review: its users, its cost, and what it does.",
            "table": table(["Tool", "#Users", "#Per year", "#Per user / mo", "Outcomes it covers"],
                           [r for _, r in priced]
                           + [row(cell("All third-party tools"), cell(""),
                                  figure(usd0(sum(num(a) for a, _ in priced))), cell(""), cell(""),
                                  kind="total")]),
            "note": note,
        }

    # ---- What each person costs today -----------------------------------------------
    def today(self) -> dict | None:
        """Each group's all-in cost today, per person per month: its share of its
        Microsoft licences and of every tool it has — the interpreter's baselines and
        summary, the same figures as the guided "what each person costs you today"
        screen (GUIDED_PLAN G3). Nothing is added up here."""
        rows = [b for b in self.interp.baselines if b.headcount > 0]
        if not rows:
            return None
        s = self.interp.summary
        standing = num(s.get("standing_annual"))
        return {
            "eyebrow": "Today", "title": "What Each Person Costs Today",
            "lede": "Each group's share of its Microsoft licences and of every tool it has, "
                    "per person per month.",
            "table": table(
                ["Group", "#People", "#Microsoft", "#Other tools", "#Per user / mo", "#Per year"],
                [row(cell(self._group_name(b.persona_id)), figure(f"{b.headcount:,}"),
                     figure(usd2(b.microsoft_per_user_monthly)), figure(usd2(b.tools_per_user_monthly)),
                     figure(usd2(b.per_user_monthly), strong=True), figure(usd(b.total_annual))) for b in rows]
                + [row(cell("Everyone"), figure(f"{int(s['groups_headcount']):,}"),
                       figure(f"{usd(s['baseline_microsoft_annual'])} / yr"),
                       figure(f"{usd(s['baseline_tools_annual'])} / yr"),
                       figure(usd2(s["baseline_per_user_monthly"])), figure(usd(s["baseline_total_annual"])),
                       kind="total")]),
            "note": (f"Plus {usd(standing)} a year for tool seats held by people outside these groups."
                     if standing > 0 else ""),
        }

    # ---- One per group ---------------------------------------------------------------
    def group(self, s) -> dict | None:
        """Today's spend → our recommendation (what moves, and to what) → future spend
        (why each tool stays) → the change. Per user per month (views.persona_ledgers)."""
        pid = s["persona_id"]
        led = (self.views.get("persona_ledgers") or {}).get(pid)
        if not led:
            return None
        desc = (getattr(self.personas.get(pid), "description", "") or "").strip()
        plan = s.get("target_label") or s.get("target_sku_reference") or "—"

        def why(r) -> str:
            if r["kind"] != "tool" or r.get("goes", True):
                return ""
            if r.get("no_equivalent"):
                return "stays: no Microsoft equivalent"
            if r.get("managed_only"):
                return "stays: only a managed service replaces it"
            if r.get("in_no_plan"):
                return "stays: no Microsoft 365 plan includes it"
            if r.get("missing_outcome_ids"):
                missing = ", ".join(short(self._name(o)) for o in r["missing_outcome_ids"])
                return f"stays: {missing} not in the plan"
            if r.get("unanswered"):
                return "stays: uses not confirmed"
            return ""

        def ledger(title, rows, total_label, total_pm, total_yr):
            return {"title": title, **table(
                ["", "#Per user / mo", "#Per year"],
                [row(cell(r["name"], note=f"· {text}" if (text := why(r)) else ""),
                     figure(usd2(r["per_user_monthly"])), figure(usd0(r["annual"]), muted=True)) for r in rows]
                + [row(cell(total_label), figure(usd2(total_pm)), figure(usd0(total_yr)), kind="total")])}

        moved, moves = led.get("moved") or [], None
        if moved:
            # When the plan delivers everything that moves, it is named once, above.
            by_plan = all(m["after"] == [plan] for m in moved)
            moves = table(
                [f"Moves to {plan if by_plan else 'Microsoft or our services'}", "From"]
                + ([] if by_plan else ["To"]),
                [row(cell(self._name(m["outcome_id"])), cell(", ".join(m["today"])),
                     *([] if by_plan else [cell(", ".join(m["after"]))])) for m in moved])

        # Only what the customer confirmed: capabilities gained, and any the plan
        # gives up. Nothing about what couldn't be read — that is for the team.
        def chips(found):
            return [{"name": o["name"], "description": (o.get("description") or "").strip()}
                    for o in (found.get(pid) or {}).get("outcomes") or []]
        return {
            "persona_id": pid, "eyebrow": "Group", "title": s["persona_name"],
            "meta": f"{s['headcount']:,} people" + (f" · {desc}" if desc else ""),
            "today": ledger("Today", led["today"], "Today",
                            led["today_per_user_monthly"], led["today_annual"]),
            "recommendation": f"Recommendation: {plan}", "moves": moves,
            "after": ledger("With the Plan", led["after"], "With the plan",
                            led["after_per_user_monthly"], led["after_annual"]),
            "change": change(led["delta_per_user_monthly"], 2),
            "change_per": "per user per month · ", "change_annual": change(led["delta_annual"], 0),
            "change_annual_per": " a year",
            "gains_label": "Gains", "gains": chips(self.new_by_pid),
            "gives_up_label": "Gives up (confirm not needed)", "gives_up": chips(self.dropped_by_pid),
        }

    # ---- Where seats and people differ -------------------------------------------------
    def seats(self) -> dict | None:
        """Each tool and licence whose seats differ from its groups' people, what
        that means, and how far these figures sit from what is bought (D32) —
        reported from the answers given in the GUI, never asked."""
        v = self.views.get("seat_differences") or {}
        rows = v.get("rows") or []
        if not rows:
            return None

        def what(r) -> str:
            n, a = f"{r['extra_seats']:,}", usd0(r["extra_annual"])
            return {
                "retired": f"{n} extra seats go with it: saves {usd0(r['retired_annual'])}",
                "waiting": f"{n} extra seats stay until every group moves off it ({a})",
                "kept": f"{n} seats for people outside these groups stay ({a})",
                "assumed_kept": f"{n} extra seats, not confirmed: counted as staying ({a})",
                "carried_forward": f"{n} seats outside any group, carried forward ({a})",
                "short": (f"{r['people'] - r['seats']:,} people over the seats, priced per user: "
                          f"{change(r['difference_annual'], 0)['text']} vs the bill"),
            }[r["state"]]
        diff = num(v.get("difference_annual"))
        return {
            "eyebrow": "Method", "title": "Where Seats and People Differ",
            "lede": "We price every person per user, so these never move a group's figures.",
            "table": table(["Tool or licence", "#Seats", "#People", "What it means"],
                           [row(cell(r["name"], strong=True), figure(f"{r['seats']:,}"),
                                figure(f"{r['people']:,}"), cell(what(r))) for r in rows]),
            "note": (f"These figures are {usd0(abs(diff))} a year {'above' if diff > 0 else 'below'} "
                     "what you buy, from the people over the seats." if abs(diff) >= 0.5 else ""),
        }

    # ---- Our services ------------------------------------------------------------------
    def sections(self) -> dict | None:
        """The result in sections (GUIDED_PLAN G15): Microsoft 365 and each kind of
        practice service, as `views.sections` computes them. Shown only when a
        practice service is in the future state."""
        v = self.views.get("sections") or {}
        rows = v.get("sections") or []
        if len(rows) < 2:
            return None
        label = {"Microsoft": "Microsoft 365", "ManagedSecurity": "Managed security",
                 "Calling": "Calling", "Other": "Other services"}
        managed = num(v.get("managed_share_retired_annual"))
        return {
            "eyebrow": "By section", "title": "Microsoft 365 and Our Services",
            "table": table(["Section", "#Cost after / yr", "#Retires / yr", "#Saving / yr"], [
                row(cell(label.get(x["key"], x["key"]), strong=True, sub=", ".join(x["services"])),
                    figure(usd0(x["cost_after"])), figure(usd0(x["retired_total"])),
                    amount(-x["change_annual"])) for x in rows]),
            "total": row(cell("Combined", strong=True), cell(""), cell(""),
                         {**amount(-num(v.get("combined_change_annual"))), "strong": True}, kind="total"),
            "note": (f"Managed security includes {usd0(managed)} a year of the managed part of "
                     "today's provider price, which only a managed service can replace.") if managed else "",
        }

    def mdr(self) -> dict | None:
        """"Replacing your MDR" (G14, G13a), as `views.mdr` computes it: today's
        managed tools and what the move retires of each, then the managed security
        services that replace them and what they cost."""
        v = self.views.get("mdr")
        if not v:
            return None
        return {
            "eyebrow": "Managed security", "title": "Replacing Your MDR",
            "lede": "Microsoft 365 replaces the software; the managed service replaces the people who "
                    "watch and respond around the clock.",
            "today": table(["Today", "#Costs today / yr", "#Retired / yr"], [
                row(cell(t["name"], strong=True, sub="Delivers " + ", ".join(
                        self.outcome_name[o] for o in t["outcome_ids"] if o in self.outcome_name)),
                    figure(usd0(t["today_annual"])), figure(usd0(t["retired_annual"]))) for t in v["tools"]]),
            "after": table(["After, with Microsoft 365", "", "#Costs / yr"], [
                row(cell(x["name"], strong=True, sub=(
                        (f"Quoted for {x['users_covered']:,} users; " if x.get("users_covered") is not None else "")
                        + f"{x['people']:,} people get it · {usd(x['per_user_monthly'])} per user per month")),
                    cell(""), figure(usd0(x["annual"]))) for x in v["services"]]),
            "total": row(cell("Saving", strong=True, note="(the Microsoft 365 plans are in their own section)"),
                         cell(""), {**amount(-num(v["change_annual"])), "strong": True}, kind="total"),
        }

    # ---- Assumptions, timing, method -----------------------------------------------------
    def assumptions(self) -> dict:
        eng, licences = self.eng, None
        if eng.licenses_in_scope:
            def lic_row(lic):
                il = self.interp.licence(lic.id)          # the interpreter's prices
                eff, base = num(il.effective_price_annual), num(il.list_price_annual)
                note = ""
                if lic.price_override:
                    note = ("(negotiated price"
                            + (f" · {pct((base - eff) / base)} below list {usd0(base)}" if base else "") + ")")
                elif lic.source_tag == "ListPrice":
                    note = "(list price assumed)"
                return row(cell(lic.sku_reference, note=note), figure(f"{lic.quantity_assigned or 0:,}"),
                           figure(f"${eff:,.2f}"), figure(usd0(eff * (lic.quantity_assigned or 0))))
            licences = {"title": "Current Licensing", **table(
                ["Licence", "#Seats assigned", "#Price / seat / yr", "#Per year"],
                [lic_row(l) for l in eng.licenses_in_scope])}

        notes: list[dict] = []
        note = lambda label, text: notes.append({"label": label, "text": text})
        term = {"P1Y": "1-year term", "P1M": "monthly term", "P3Y": "3-year term"}
        st = eng.effective_settings
        note("Plan prices:", f"{segment_label(st['default_segment'])} · "
             f"{term.get(st['default_term_duration'], st['default_term_duration'])} · "
             f"{st['default_billing_plan']} billing; list unless negotiated.")
        persona_name = {p.id: p.name for p in eng.personas}
        labels = {s["persona_id"]: s.get("target_label") or s.get("target_sku_reference") or "—"
                  for s in self.scenarios}
        # The plans' net and list prices are the interpreter's (what the engine costs).
        negotiated = [
            f"{persona_name.get(sc.persona_id, 'Persona')} → {labels.get(sc.persona_id, sc.target_sku_reference)}: "
            f"${num(sc.net_annual):,.2f} per seat per year"
            + (f" ({pct(num(sc.pct_off_list))} below list)" if num(sc.composed_list_annual) else "")
            for sc in self.interp.scenarios if sc.price_source == "override"]
        if negotiated:
            note("Negotiated plan prices:", "; ".join(negotiated) + ".")
        managed = [d for d in self.result.get("dispositions") or [] if d["is_managed"]
                   and (num(d.get("effective_annual_cost")) or num(d.get("residual_annual_cost")))]
        if managed:
            note("Managed services, software share Microsoft can replace:", ", ".join(
                f"{d['third_party_product_name']} {pct(d['tooling_pct'])}" for d in managed) + ".")
        no_dates = self.no_date_contracts()
        if no_dates:
            note("No renewal date, counted from today:", ", ".join(no_dates) + ".")
        in_scope_pids = {s["persona_id"] for s in self.in_scope}
        unread: dict[str, list[str]] = {}
        for g in self.gaps:
            if g["persona_id"] in in_scope_pids:
                for u in g.get("unmapped_current_licenses") or []:
                    unread.setdefault(u["sku_reference"], []).append(g["persona_name"])
        if unread:
            note("Contents unconfirmed, cost counted, capabilities not shown:",
                 "; ".join(f"{k} ({', '.join(v)})" for k, v in unread.items()) + ".")
        out_personas = [s["persona_name"] for s in self.scenarios if not s.get("in_scope")]
        if out_personas:
            note("Groups not included in the totals:", ", ".join(out_personas) + ".")
        out = [f"{l.sku_reference or 'a licence'} ({l.quantity_assigned or l.quantity_purchased or 0})"
               for l in eng.current_licenses if l.out_of_scope]
        out += [t.name for t in eng.third_party_products if t.comparison == "OutOfScope"]
        if out:
            note("Not in this review or any figure:", "; ".join(out) + ".")
        soft = {"ListPrice": "list price assumed", "Estimate": "estimate",
                "AISuggestedUnconfirmed": "suggested, not yet confirmed"}
        soft_inputs = ([(p.name, "persona", p.source_tag) for p in eng.personas if p.source_tag in soft]
                       + [(t.name, "tool", t.source_tag) for t in eng.third_party_products
                          if t.source_tag in soft])
        if soft_inputs:
            note("Inputs carried as assumptions:",
                 "; ".join(f"{n} ({k}: {soft[t]})" for n, k, t in soft_inputs) + ".")

        unused = self.h.get("unused_seat_lines") or []
        answer = {"NotNeeded": "not needed — counted as over-licensing",
                  "Intended": "kept on purpose — not counted", None: "not answered — left out"}
        return {
            "eyebrow": "The Basis", "title": "Assumptions & Sources",
            "licences": licences, "notes": notes,
            "unused": {"title": "Unused Licences", **table(
                ["Licence", "#Unused seats", "#Per year", "Your answer"],
                [row(cell(u["sku_reference"] or "—"), figure(f"{u['unused_seats']:,}"),
                     figure(usd0(u["annual_value"])), cell(answer.get(u.get("answer"), "")))
                 for u in unused])} if unused else None,
            "method_title": "Methodology",
            "method": [{"title": m["title"], "body": m["body"]} for m in help_text.method()],
        }

    # ---- Next steps ------------------------------------------------------------------------
    def next_steps(self) -> dict | None:
        r, eng = self.rollup, self.eng
        if not self.in_scope:
            return None
        n_retire = len(r.get("fully_eliminated_tools") or [])
        fund = [run("Fund.", True), run(" Microsoft co-investment programs may offset transition cost — "
                                        "quantified in the follow-on.")]
        if eng.managed_ms_account and num(r.get("msft_uplift_annual")) > 0:
            st = eng.effective_settings
            fund = [
                run("Fund.", True),
                run(" As a managed Microsoft account, this move lifts annual Microsoft "
                    f"spend by {usd0(r['msft_uplift_annual'])}. At Microsoft's usual investment ratios, "
                    "that uplift may unlock a one-time co-investment (ECIF) of roughly "),
                run(f"{usd0(r.get('ecif_funding_low'))}–{usd0(r.get('ecif_funding_high'))}", True),
                run(f" (≈ 1/{ratio(st['ecif_roi_conservative'])}–1/{ratio(st['ecif_roi_generous'])} of the "
                    "annual uplift) toward assessment, design, implementation and migration work. "
                    "Indicative only, to be scoped with the Microsoft account team.")]
        return {
            "eyebrow": "Recommended", "title": "Next Steps",
            "steps": [
                [run("Validate.", True), run(" Confirm licence counts, invoices and end dates for the "
                                             f"{(count(n_retire) + ' ') if n_retire > 1 else ''}"
                                             f"{plural(n_retire, 'tool')} to retire.")],
                [run("Sequence.", True), run(" Retire each tool at its renewal; fill in missing dates.")],
                fund,
                [run("Decide.", True), run(" A 30-day validation sprint makes this an "
                                           "invoice-verified business case.")]],
            "note": "Running licence costs only; implementation is scoped separately.",
        }

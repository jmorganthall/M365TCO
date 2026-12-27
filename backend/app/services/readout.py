"""The customer readout — one document, two renderings (TARGET_SCHEMA D26).

The HTML readout and the customer PDF are the same HTML: the browser shows it as a
page, and WeasyPrint prints it (paged media: a cover, running footer, page
numbers). Order (docs/GUIDED_PLAN.md phase 15, refining docs/WALKTHROUGH.md §7);
every cost is per user per month (TARGET_SCHEMA D32), and the document reports
answers, never asks:

1. Cover — the practice logo and the customer logo (or name) on white, a band in
   the practice's primary colour with the title and tagline.
2. The bottom line — the full run rate over the horizon (ENGINE_SPEC 6.11), then
   every group today and after per user per month, how the groups' change adds up
   to the run rate, and the ramp.
3. Outcomes — who delivers each outcome today and with the plans, and the vendors
   consolidating (GUIDED_PLAN G28).
3b. Your third-party tools — each tool's users, price per user and outcomes.
4. What each person costs today — each group's Microsoft and tools per user.
5. One page per group — today's spend, our recommendation, future spend, the
   change and capability changes, the narrative.
6. Where seats and people differ — each mismatch, the answer given, and the gap to what is bought.
7. Results by section and "Replacing your MDR", when practice services are used.
8. Assumptions and sources, how we calculated this.
9. Recommended next steps and the practice's closing block.

The item-by-item timing and each tool's disposition are in the spreadsheet export.
This module prints; it writes no words or figures of its own beyond the cover and
footer. What each section says comes from `services/readout_content`, which the
Readout screen draws from too. The practice's branding comes from PracticeBranding
(services/branding), the customer's logo from the engagement; nothing about either is hard-coded.
"""

from __future__ import annotations

import html
from datetime import date

from tco_engine.interpret import RawEngagement, interpret

from .. import models
from . import branding as branding_svc
from . import readout_content
from .readout_content import num as _f
from .readout_content import usd0 as _usd0

E = html.escape


# ---- Formatting --------------------------------------------------------------

def _date(iso) -> str:
    if not iso:
        return ""
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%-d %b %Y")
    except ValueError:
        return E(str(iso))


# ---- Content as HTML (services/readout_content's shapes) -----------------------

def _figure(c: dict) -> str:
    """A cell's text, green when it is a saving, bold when it is the row's point."""
    text = E(c["text"])
    if c.get("tone"):
        text = f"<span class='{c['tone']}'>{text}</span>"
    return f"<b>{text}</b>" if c.get("strong") else text


def _cell(c: dict, note_cls: str = "muted small") -> str:
    cls = " ".join(k for k in ("num", "muted") if c.get(k))
    note = f" <span class='{note_cls}'>{E(c['note'])}</span>" if c.get("note") else ""
    sub = f"<div class='muted small'>{E(c['sub'])}</div>" if c.get("sub") else ""
    attr = f" class='{cls}'" if cls else ""
    return f"<td{attr}>{_figure(c)}{note}{sub}</td>"


def _row(r: dict, note_cls: str = "muted small") -> str:
    kind = f" class='{r['kind']}'" if r["kind"] else ""
    return f"<tr{kind}>{''.join(_cell(c, note_cls) for c in r['cells'])}</tr>"


def _head(t: dict) -> str:
    th = lambda c: ("<th class='num'>" if c["num"] else "<th>") + f"{E(c['label'])}</th>"
    return f"<thead><tr>{''.join(map(th, t['columns']))}</tr></thead>"


def _body(t: dict, note_cls: str = "muted small") -> str:
    return "<tbody>" + "".join(_row(r, note_cls) for r in t["rows"]) + "</tbody>"


def _table(t: dict, cls: str = "data", note_cls: str = "muted small") -> str:
    return f"<table class='{cls}'>{_head(t) if t['columns'] else ''}{_body(t, note_cls)}</table>"


def _foot(r: dict) -> str:
    """A closing row of its own (each cell bold already where it matters)."""
    return f"<tfoot><tr>{''.join(_cell(c) for c in r['cells'])}</tr></tfoot>"


def _p(text: str, cls: str) -> str:
    return f"<p class='{cls}'>{E(text)}</p>" if text else ""


def _runs(runs: list[dict]) -> str:
    return "".join(f"<b>{E(r['text'])}</b>" if r["bold"] else E(r["text"]) for r in runs)


def _chips(label: str, found: list[dict], cls: str) -> str:
    """Capability chips; a description (the engagement's own, editable) rides as
    hover text on screen."""
    if not found:
        return ""
    chip = lambda o: (f"<span class='chip {cls}'"
                      + (f" title=\"{E(o['description'], quote=True)}\"" if o["description"] else "")
                      + f">{E(o['name'])}</span>")
    return f"<div class='label'>{E(label)}</div><div class='chips'>{''.join(map(chip, found))}</div>"


def _ramp(r: dict | None) -> str:
    if not r:
        return ""
    axis = f"<div class='zero' style='left:{r['zero']}%'></div>" if r["zero"] is not None else ""
    rows = "".join(
        f"<tr class='{'full' if x['full'] else ''}'><th>{E(x['label'])}</th>"
        f"<td class='track'><div class='lane'>{axis}<div class='bar {x['tone']}' "
        f"style='left:{x['left']}%;width:{x['width']}%'></div></div></td>"
        f"<td class='num'>{_figure(x['amount'])}"
        + (f"<span class='muted'> · {E(x['to_date'])}</span>" if x["to_date"] else "") + "</td></tr>"
        for x in r["rows"])
    return f"<div class='ramp-block'><h2>{E(r['title'])}</h2><table class='ramp'>{rows}</table></div>"


def _cover_art(b: dict) -> str:
    """Geometric slices for the cover band — the brand's diagonal motif, in the
    practice's colours (written in: the PDF renderer doesn't apply CSS variables
    inside SVG). The colours are validated hex values (services/branding)."""
    accent, hl = b["accent_color"], b["highlight_color"]
    return ("<svg class='cover-art' viewBox='0 0 400 260' preserveAspectRatio='xMaxYMax slice' "
            "xmlns='http://www.w3.org/2000/svg' aria-hidden='true'>"
            "<polygon points='170,260 310,0 400,0 400,260' fill='#ffffff' fill-opacity='0.05'/>"
            f"<polygon points='250,260 360,0 400,0 400,260' fill='{accent}' fill-opacity='0.85'/>"
            f"<polygon points='318,260 400,95 400,260' fill='{hl}' fill-opacity='0.9'/>"
            f"<line x1='150' y1='260' x2='290' y2='0' stroke='{hl}' stroke-width='1.2' "
            "stroke-opacity='0.8'/></svg>")


def _image(data_url: str | None) -> str:
    """A logo the readout can show: a valid image data URL whose picture actually
    decodes. A broken image is left off rather than failing the document."""
    if not branding_svc.is_logo(data_url):
        return ""
    head, _, payload = (data_url or "").partition(",")
    if "svg" in head:
        return data_url
    try:
        import base64
        import io

        from PIL import Image

        raw = base64.b64decode(payload)
        with Image.open(io.BytesIO(raw)) as im:
            im.verify()               # every chunk, as the PDF renderer will read it
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
    except Exception:  # noqa: BLE001 — any undecodable picture is simply left off
        return ""
    return data_url


# ---- The document ------------------------------------------------------------

def build_html(eng: models.Engagement, result: dict, gaps: list[dict],
               brand: dict, *, prepared: date | None = None, interpreted=None) -> str:
    """`result` is the readout result (services/results.current_result); `gaps` the
    capability comparison per persona (compute.persona_coverage_gaps); `brand` the
    resolved practice branding (services/branding.resolved); `interpreted` the
    engagement read through the rules (services/raw.interpreted) — what each persona
    holds, each tool's uses, each licence's price."""
    prepared = prepared or date.today()
    if interpreted is None:   # a document with no engagement data behind it
        interpreted = interpret(RawEngagement(id=getattr(eng, "id", "") or "", personas=(),
                                              licence_lines=(), tools=(), scenarios=()))
    ctx = _Context(eng, result, gaps, brand, prepared, interpreted)
    body = "".join([
        ctx.footer("running-footer"), ctx.cover(), ctx.bottom_line(), ctx.outcomes(), ctx.tools(),
        ctx.today(), ctx.groups(), ctx.seats(), ctx.sections(), ctx.mdr(),
        ctx.assumptions(), ctx.next_steps(), ctx.footer("screen-footer"),
    ])
    title = f"{eng.customer_name or 'Customer'} — Microsoft 365 TCO"
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{E(title)}</title><style>{_css(brand)}</style></head>"
            f"<body><main>{body}</main></body></html>")


def build_pdf(eng: models.Engagement, result: dict, gaps: list[dict], brand: dict,
              *, prepared: date | None = None, interpreted=None) -> bytes:
    from weasyprint import HTML  # imported here: only the PDF needs it

    doc = build_html(eng, result, gaps, brand, prepared=prepared, interpreted=interpreted)
    return HTML(string=doc).write_pdf()


class _Context:
    def __init__(self, eng, result, gaps, brand, prepared, interpreted):
        self.eng, self.brand, self.prepared = eng, brand, prepared
        self.logo = _image(brand.get("logo_data_url"))
        self.h = (result.get("rollup") or {}).get("headline") or {}
        self.months = int(self.h.get("horizon_months") or 0)
        # Narratives by persona id; a narrative whose persona is gone matches no group.
        self.narr_by_pid = {n["persona_id"]: n for n in result.get("narratives") or [] if n.get("persona_id")}
        # What every section says, the same for the screen (services/readout_content).
        self.content = ((result.get("views") or {}).get("readout")
                        or readout_content.content(eng, interpreted, result, gaps))

    # ---- 1. Cover --------------------------------------------------------------
    def cover(self) -> str:
        b, eng, h = self.brand, self.eng, self.h
        customer = eng.customer_name or "Customer"
        cust = _image(eng.brand_logo_data_url)
        # Logos sit on white, side by side, practice first; with one logo it
        # stands alone at the left, with none the row is left out.
        logos = [f"<img class='cover-logo' src='{E(src, quote=True)}' alt='{E(alt, quote=True)}'>"
                 for src, alt in ((self.logo, ""), (cust, customer)) if src]
        logo_row = ""
        if logos:
            logo_row = ("<div class='cover-logos'>"
                        + "<span class='cover-logo-divider'></span>".join(
                            f"<span class='cover-logo-cell'>{l}</span>" for l in logos)
                        + "</div>")
        # The headline on the cover, so the first page says what this is worth.
        rr = _f(h.get("run_rate_annual"))
        teaser = ""
        if rr and self.months:
            word = "saved" if rr > 0 else "added"
            teaser = (f"<div class='cover-figure {'saved' if rr > 0 else 'added'}'>"
                      f"<div class='cover-figure-value'>{_usd0(h.get('run_rate_horizon_amount'))}</div>"
                      f"<div class='cover-figure-label'>{word} over {self.months} months<br>"
                      f"at full run rate</div></div>")
        meta = [f"Prepared {_date(self.prepared.isoformat())}"]
        if eng.workshop_date:
            meta.append(f"Workshop {_date(eng.workshop_date)}")
        meta.append(f"Figures in {E(eng.currency or 'USD')}")
        tagline = f"<div class='cover-tagline'>{b['tagline']}</div>" if b["tagline"] else ""
        return (
            "<section class='cover'>"
            "<div class='cover-strip'></div>"
            f"<div class='cover-body'>{logo_row}"
            "<div class='cover-titles'>"
            "<div class='eyebrow'>TCO Readout</div>"
            f"<h1 class='cover-title'>{E(customer)}</h1>"
            f"<div class='cover-subtitle'>{b['cover_subtitle']}</div>"
            "<div class='cover-bar'></div>"
            f"{teaser}</div></div>"
            "<div class='cover-band'>" + _cover_art(b) +
            "<div class='cover-band-inner'><div class='brand-rule'><span></span><span></span></div>"
            f"<div class='cover-meta'>{' · '.join(meta)}</div>{tagline}</div>"
            "</div></section>"
        )

    # ---- 2. The bottom line: the answer, why, and every group --------------------
    def bottom_line(self) -> str:
        c = self.content["bottom_line"]
        groups = f"<h2>{E(c['groups']['title'])}</h2>{_table(c['groups'])}" if c["groups"] else ""
        return (
            f"<section class='page opportunity'>{self._heading(c)}"
            "<div class='hero-band'>"
            f"<div class='hero-figure {'saved' if c['saves'] else 'added'}'>{E(c['figure'])}"
            f"<span class='per'> {E(c['per'])}</span></div>"
            f"<div class='hero-word'>{E(c['sentence'])}</div>"
            f"<div class='hero-sub'>{E(c['horizon'])}</div></div>"
            f"{_table(c['waterfall'], 'ledger waterfall')}{_p(c['note'], 'caveat')}{groups}{_ramp(c['ramp'])}"
            "</section>")

    def _heading(self, c: dict, level: str = "h1") -> str:
        return (f"<div class='eyebrow'>{E(c['eyebrow'])}</div><{level}>{E(c['title'])}</{level}>"
                + _p(c.get("lede", ""), "lede"))

    # ---- 3. Outcomes: who delivers what, today and with the plans ------------------
    def outcomes(self) -> str:
        """The three pillars (GUIDED_PLAN G28) in the practice's colours: what moves in
        the accent, what stays in grey."""
        c = self.content["outcomes"]
        if not c:
            return ""
        primary = self.brand.get("primary") or "#0f2a44"
        accent, grey = self.brand.get("accent") or "#1a6fe0", "#b8c0cc"
        fills = {"microsoft": (primary, "#ffffff", primary), "goes": ("#ffffff", "#9aa3b2", "#d5dbe5"),
                 "stays": ("#f3f6fb", "#1b2433", "#d5dbe5")}
        pic = c["picture"]
        svg = [f"<path d='{x['d']}' fill='none' stroke='{accent if x['moves'] else grey}' "
               f"stroke-width='{x['width']}' stroke-opacity='{x['opacity']}'/>" for x in pic["lines"]]
        svg += [f"<circle cx='{x['x']}' cy='{x['y']}' r='4' fill='{accent}'/>" for x in pic["dots"]]
        svg += [f"<rect x='{x['x']}' y='{x['y']}' width='{x['w']}' height='{x['h']}' rx='{x['h'] / 2}' fill='{accent}'/>"
                f"<text x='{x['x'] + 9}' y='{x['y'] + 13.5}' font-size='8.5' font-weight='600' fill='#ffffff'>"
                f"{E(x['label'])}</text>" for x in pic["pills"]]
        for x in pic["boxes"]:
            fill, ink, line = fills[x["kind"]]
            svg.append(
                f"<rect x='{x['x']}' y='{x['y']}' width='{x['w']}' height='{x['h']}' rx='4' fill='{fill}' stroke='{line}'/>"
                f"<text x='{x['x'] + 8}' y='{x['y'] + 13}' font-size='9.5' font-weight='600' fill='{ink}'>"
                f"{E(x['label'])}</text>"
                f"<text x='{x['x'] + 8}' y='{x['y'] + 25}' font-size='8.5' fill='{ink}'>{E(x['sub'])}</text>")
        heads = "".join(f"<span>{E(x)}</span>" for x in c["heads"])
        return (
            f"<section class='page outcomes'>{self._heading(c)}<div class='flow-heads three'>{heads}</div>"
            f"<svg class='vendor-flow' viewBox='-1 -1 {pic['width'] + 2} {pic['height'] + 2}' width='100%' "
            f"xmlns='http://www.w3.org/2000/svg' role='img' aria-label='{E(c['alt'], quote=True)}'>{''.join(svg)}</svg>"
            f"{_p(c['note'], 'note')}</section>")

    # ---- 4. The tools, and what each person costs today ------------------------------
    def tools(self) -> str:
        c = self.content["tools"]
        return (f"<section class='page'>{self._heading(c)}{_table(c['table'])}{_p(c['note'], 'note')}</section>"
                if c else "")

    def today(self) -> str:
        c = self.content["today"]
        return (f"<section class='page'>{self._heading(c)}{_table(c['table'])}{_p(c['note'], 'muted small')}</section>"
                if c else "")

    # ---- 5. One page per group --------------------------------------------------
    def groups(self) -> str:
        return "".join(self._group(g) for g in self.content["groups"])

    def _group(self, g: dict) -> str:
        """Today's spend → our recommendation (what moves, and to what) → future spend
        (why each tool stays) → the change."""
        ledger = lambda t: f"<h3>{E(t['title'])}</h3>{_table(t, 'data compact')}"
        moves = _table(g["moves"], "data compact moves") if g["moves"] else ""
        chips = (_chips(g["gains_label"], g["gains"], "new")
                 + _chips(g["gives_up_label"], g["gives_up"], "drop"))
        tone = g["change"].get("tone", "")
        return (
            "<section class='page persona'>"
            f"<div class='persona-head'>{self._heading(g)}<div class='persona-meta'>{E(g['meta'])}</div></div>"
            f"{self._narrative(g['persona_id'])}{ledger(g['today'])}<h3>{E(g['recommendation'])}</h3>{moves}"
            f"{ledger(g['after'])}<div class='impact'><div class='change-figure {tone}'>{_figure(g['change'])} "
            f"<span class='per'>{E(g['change_per'])}{_figure(g['change_annual'])}{E(g['change_annual_per'])}</span>"
            "</div></div>" + (f"<div class='capabilities'>{chips}</div>" if chips else "") + "</section>")

    def _narrative(self, persona_id: str) -> str:
        n = self.narr_by_pid.get(persona_id)
        if not n or not any(n.get(k) for k in ("today", "whats_new", "value")):
            return ""
        body = "".join(f"<p><b>{label}</b> {E(n[key])}</p>"
                       for label, key in (("Today.", "today"), ("What's new.", "whats_new"),
                                          ("Value.", "value")) if n.get(key))
        return f"<div class='narrative'>{body}</div>"

    # ---- 6. Where seats and people differ ----------------------------------------
    def seats(self) -> str:
        c = self.content["seats"]
        return (f"<section class='block keep'>{self._heading(c, 'h2')}{_table(c['table'])}{_p(c['note'], 'note')}"
                "</section>" if c else "")

    # ---- 7. Our services ---------------------------------------------------------
    def sections(self) -> str:
        c = self.content["sections"]
        if not c:
            return ""
        return (f"<section class='block keep'>{self._heading(c)}<table class='data'>{_head(c['table'])}"
                f"{_body(c['table'])}{_foot(c['total'])}</table>{_p(c['note'], 'muted small')}</section>")

    def mdr(self) -> str:
        c = self.content["mdr"]
        if not c:
            return ""
        return (f"<section class='block keep'>{self._heading(c)}<table class='data'>"
                f"{_head(c['today'])}{_body(c['today'])}{_head(c['after'])}{_body(c['after'])}"
                f"{_foot(c['total'])}</table></section>")

    # ---- 8. Assumptions, timing, method ------------------------------------------
    def assumptions(self) -> str:
        c = self.content["assumptions"]
        titled = lambda t, note_cls="muted small": (
            f"<h3>{E(t['title'])}</h3>{_table(t, note_cls=note_cls)}" if t else "")
        notes = "".join(f"<li><b>{E(n['label'])}</b> {E(n['text'])}</li>" for n in c["notes"])
        method = "".join(f"<p class='method-item'><b>{E(m['title'])}.</b> {E(m['body'])}</p>" for m in c["method"])
        return (f"<section class='page'>{self._heading(c)}{titled(c['licences'], 'muted')}"
                f"<ul class='notes'>{notes}</ul>{titled(c['unused'])}"
                f"<h2>{E(c['method_title'])}</h2><div class='method'>{method}</div></section>")

    # ---- 9. Next steps and the close ---------------------------------------------
    def next_steps(self) -> str:
        c = self.content["next_steps"]
        if not c:
            return ""
        steps = "".join(f"<li>{_runs(s)}</li>" for s in c["steps"])
        closing = (f"<div class='closing'>{self.brand['closing_block']}</div>"
                   if self.brand["closing_block"] else "")
        return (f"<section class='block next'>{self._heading(c)}<ol class='steps'>{steps}</ol>"
                f"{_p(c['note'], 'note')}{closing}</section>")

    # ---- Running footer (every printed page; the end of the page on screen) -----
    def footer(self, cls: str) -> str:
        """The print copy is a running element (it must come first, so every page
        after the cover carries it); the screen copy closes the page."""
        b, eng = self.brand, self.eng
        logo = (f"<img src='{E(self.logo, quote=True)}' alt=''>" if self.logo else "")
        return (
            f"<footer class='doc-footer {cls}'>"
            f"<div class='footer-logo'>{logo}</div><div class='footer-text'>"
            f"<div>{E(eng.customer_name or '')} · Microsoft 365 TCO Readout · "
            f"prepared {_date(self.prepared.isoformat())}</div>"
            f"<div class='disclaimer'>{b['footer_disclaimer']}</div></div></footer>"
        )


# ---- Styles ------------------------------------------------------------------

def _css(b: dict) -> str:
    return """
:root{--primary:%(primary)s;--accent:%(accent)s;--hl:%(hl)s;--ink:#1b2433;--muted:#5d6778;
  --line:#e2e7ef;--soft:#f3f6fb;--pos:#127436;--warn:#9a6700;--now:#127436;--move:%(accent)s;
  --reduced:#C98500;--kept:#9aa3b2;--cost:#a34f97}
*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}
html{font-size:10pt}
body{margin:0;background:#fff;color:var(--ink);
  font-family:'TeX Gyre Heros','Helvetica Neue',Helvetica,Arial,sans-serif;line-height:1.42}
main{max-width:8.5in;margin:0 auto}
h1{font-size:22pt;line-height:1.1;margin:.1rem 0 .6rem;color:var(--primary);letter-spacing:-.01em}
h2{font-size:13pt;margin:1.4rem 0 .4rem;color:var(--primary)}
h3{font-size:10.5pt;margin:1rem 0 .35rem;color:var(--primary)}
h4{font-size:9.5pt;margin:.6rem 0 .1rem}
p{margin:.3rem 0}
.eyebrow{font-size:7.5pt;font-weight:700;letter-spacing:.22em;text-transform:uppercase;
  color:var(--accent);margin-bottom:.2rem}
.eyebrow.on-dark{color:var(--hl)}
.muted{color:var(--muted)} .small{font-size:8pt} .pos{color:var(--pos)}
.lede{color:var(--muted);font-size:10pt;max-width:6.6in}
.note{color:var(--muted);font-size:8.5pt}
section{padding:0 .1in}
section.page{break-before:page;padding-top:.05in}
section.block{margin-top:1.6rem}
section.block.keep{break-inside:avoid}
section.block.flow{margin-top:.45in}
.stack-block{break-inside:avoid}
h1,h2,h3,.eyebrow,.label{break-after:avoid}

/* Cover */
section.cover{padding:0;break-after:page;page:cover;position:relative;height:11in;overflow:hidden;background:#fff}
.cover-strip{height:.16in;background:var(--primary)}
.cover-body{padding:.75in .85in 0;height:7.5in}
.cover-logos{height:1.15in;white-space:nowrap}
.cover-logo-cell{display:inline-block;vertical-align:middle}
.cover-logo{max-height:.95in;max-width:3.1in;vertical-align:middle}
.cover-logo-divider{display:inline-block;width:1px;height:.75in;background:var(--line);
  margin:0 .32in;vertical-align:middle}
.cover-titles{margin-top:1.15in}
.cover-titles .eyebrow{font-size:9pt}
.cover-title{color:var(--primary);font-size:46pt;line-height:1.02;margin:.08in 0 .1in;letter-spacing:-.025em}
.cover-subtitle{font-size:17pt;color:var(--muted)}
.cover-bar{width:.75in;height:4px;background:var(--hl);margin:.3in 0 .32in}
.cover-figure{display:inline-block;border-left:4px solid var(--accent);padding:.02in 0 .02in .2in}
.cover-figure-value{font-size:30pt;font-weight:700;color:var(--primary);letter-spacing:-.02em;line-height:1}
.cover-figure-label{font-size:10pt;color:var(--muted);margin-top:.06in;line-height:1.3}
.cover-band{position:absolute;left:0;right:0;bottom:0;height:3.34in;background:var(--primary);overflow:hidden}
.cover-art{position:absolute;right:0;bottom:0;width:4.6in;height:3.34in}
.cover-band-inner{position:absolute;left:.85in;bottom:.7in;width:4.4in}
.brand-rule{display:table;width:100%%;height:2px;margin-bottom:.14in}
.brand-rule span{display:table-cell;height:2px}
.brand-rule span:first-child{width:22%%;background:var(--hl)}
.brand-rule span:last-child{background:var(--accent)}
.cover-meta{font-size:9.5pt;letter-spacing:.05em;color:#fff;opacity:.8}
.cover-tagline{margin-top:.16in;font-size:13pt;letter-spacing:.06em;color:#fff}
.cover-tagline .hl,.closing .hl,.disclaimer .hl{color:var(--hl);font-weight:700}
.cover-tagline a{color:#fff}

/* The opportunity */
.hero-band{background:var(--primary);color:#fff;border-radius:6px;padding:.28in .32in;margin:.15in 0 .18in}
.hero-figure{font-size:40pt;font-weight:700;line-height:1;letter-spacing:-.02em;margin:.06in 0 .04in}
.hero-figure.saved{color:var(--hl)} .hero-figure.added{color:#fff}
.hero-word{font-size:13pt;font-weight:700}
.hero-sub{margin-top:.1in;font-size:10pt;opacity:.85}
.sources{margin:.1in 0}
.source{display:table;width:100%%;border:1px solid var(--line);border-left:3px solid var(--accent);
  border-radius:5px;padding:.11in .16in;margin:.08in 0;break-inside:avoid;background:#fff}
.source.cost{border-left-color:var(--kept)}
.source-main{display:table-cell;vertical-align:top}
.source-label{font-size:9.5pt;font-weight:700}
.source-note{font-size:8pt;color:var(--muted);margin-top:.01in}
.source-value{font-size:15pt;font-weight:700;margin-top:.03in}
.source-value .per{font-size:9pt;font-weight:400;color:var(--muted)}
.share{display:table-cell;width:1.1in;text-align:right;vertical-align:middle;font-size:22pt;
  font-weight:700;color:var(--primary)}
.share span{display:block;font-size:7.5pt;font-weight:400;color:var(--muted);letter-spacing:.04em}
table.moves{border-collapse:collapse;margin-top:.05in;font-size:9pt}
table.moves td{padding:.02in .12in .02in 0}
table.moves td.num{width:1.05in;font-weight:700}
.caveat{font-size:8.5pt;color:var(--muted);margin-top:.06in}
.ramp-block{break-inside:avoid}
table.ramp{width:100%%;border-collapse:collapse;margin-top:.08in}
table.ramp th{text-align:left;width:1.1in;font-size:9pt;padding:.04in 0}
table.ramp td.track{padding:.04in .1in}
table.ramp td.num{width:2.6in;text-align:right;font-size:9pt;white-space:nowrap}
table.ramp tr.full th,table.ramp tr.full td{border-top:1px solid var(--line);padding-top:.07in}
table.ramp tr.total th{width:auto;white-space:nowrap}
.lane{position:relative;height:.15in}
.zero{position:absolute;top:-.03in;bottom:-.03in;width:0;border-left:1px solid var(--muted)}
.bar{position:absolute;top:0;height:.15in;border-radius:0 3px 3px 0;background:var(--now)}
.bar.neg{border-radius:3px 0 0 3px;background:var(--cost)}
tr.full .bar.pos{background:var(--primary)}

/* Tables */
table.data{width:100%%;border-collapse:collapse;margin:.08in 0 .12in;font-size:9pt}
table.data th{font-size:7pt;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);
  text-align:left;padding:.05in .07in;border-bottom:1.5px solid var(--primary)}
table.data td{padding:.06in .07in;border-bottom:1px solid var(--line);vertical-align:top}
table.data.compact td{padding:.04in .05in}
table.data tr{break-inside:avoid}
table.data tr.total td{border-top:1.5px solid var(--ink);font-weight:700}
table.data tr.qw-main td{border-bottom:none;padding-bottom:.02in}
table.data tr.qw-who td{padding-top:0;font-size:8pt}
table.data tr.qw-who .who-label{font-size:6.5pt;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);
  margin-bottom:.02in}
table.data tr.qw-who .who{margin:.01in 0}
.num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
th.num{text-align:right}
.chips{margin:.03in 0 .08in}
.chip{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:.02in .09in;
  margin:0 .04in .04in 0;font-size:8pt;font-weight:700;color:var(--ink);background:#fff}
.chip.plain{background:var(--soft)}
.chip.new{border-color:var(--pos);color:var(--pos)}
.chip.drop{border-color:var(--warn);color:var(--warn)}
.label{font-size:7pt;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);
  font-weight:700;margin:.1in 0 .03in}

/* Persona pages */
.persona-head{border-bottom:2px solid var(--line);padding-bottom:.08in;margin-bottom:.1in}
.persona h3{margin:.08in 0 .25rem}
.persona .label{margin:.07in 0 .02in}
.persona table.data.compact td{padding:.03in .05in;font-size:8.5pt}
.persona table.data.compact .muted{font-size:7.5pt}
.persona .chip{font-size:7.5pt;padding:.015in .08in}
.persona-head h1{margin-bottom:.04in}
.persona-meta{color:var(--muted)}
.cols{display:table;width:100%%;table-layout:fixed}
.col{display:table-cell;vertical-align:top;padding-right:.25in}
.col:last-child{padding-right:0;padding-left:.1in}
.plan{font-size:15pt;font-weight:700;color:var(--primary);margin:.02in 0}
.impact{background:var(--soft);border-radius:6px;padding:.08in .18in .1in;margin:.12in 0;break-inside:avoid}
.impact h3{margin-top:.04in}
.persona table.data.compact th.num,.persona table.data.compact td.num{width:1.3in}
.vendor-flow{display:block;margin:.02in 0 .1in}
.flow-heads.three span{flex:0 0 auto}
.flow-heads.three span:nth-child(2){margin-right:auto;padding-left:31%%}
.flow-heads{display:flex;justify-content:space-between;font-size:8pt;font-weight:700;letter-spacing:.08em;
  text-transform:uppercase;color:var(--muted);margin-top:.1in}
.outcome-table tr.area td{font-weight:700;padding-top:.08in;border-bottom:1px solid var(--line)}
.chip.ms{background:var(--primary);color:#fff;border-color:var(--primary)}
.change-figure{font-size:18pt;font-weight:700;margin:.02in 0 .04in}
.ledger.waterfall{width:60%%;margin:.12in 0 .04in}
.ledger tr.subtotal td{font-weight:600}
.moves td{font-size:8.5pt}
.ledger tr.total td{font-weight:700;border-top:2px solid var(--line);border-bottom:none}
table.ledger{width:100%%;border-collapse:collapse;font-size:9.5pt}
table.ledger td{padding:.035in 0;border-bottom:1px solid var(--line)}
table.ledger tr.sub td{color:var(--muted);font-size:8.5pt;padding-left:.18in}
table.ledger tr.subtotal td{border-bottom:2px solid var(--line)}
table.ledger tr.total td{border-top:1.5px solid var(--primary);border-bottom:none;font-weight:700;
  font-size:11pt;padding-top:.06in}
.capabilities{break-inside:avoid}
.narrative{border-left:3px solid var(--hl);padding:.02in .16in;margin:.02in 0 .1in;break-inside:avoid;font-size:9pt}
.narrative p{margin:.035in 0}

/* Bridge */
table.bridge{width:100%%;border-collapse:collapse;font-size:9pt;margin-top:.1in}
table.bridge th{font-size:8.5pt;text-align:right;padding:.05in .07in;border-bottom:1.5px solid var(--primary);
  vertical-align:bottom}
table.bridge td{padding:.05in .07in;border-bottom:1px solid var(--line)}
table.bridge tr.sub td{color:var(--muted);font-size:8.5pt}
table.bridge tr.sub td:first-child{padding-left:.25in}
table.bridge tr.group td{font-weight:700}
table.bridge tr.subtotal td{border-top:1.5px solid var(--primary);font-weight:700}
table.bridge tr.total td{border-top:2px solid var(--ink);border-bottom:none;font-weight:700;font-size:11pt;
  background:var(--soft)}
table.bridge tr{break-inside:avoid}

/* Third-party */
table.stack{width:100%%;border-collapse:separate;border-spacing:2px 0;margin:.16in 0 .08in;height:.32in}
table.stack td{height:.32in;padding:0}
td.seg.now,.swatch.now{background:var(--now)} td.seg.move,.swatch.move{background:var(--move)}
td.seg.reduced,.swatch.reduced{background:var(--reduced)} td.seg.kept,.swatch.kept{background:var(--kept)}
td.seg:first-child{border-radius:3px 0 0 3px} td.seg:last-child{border-radius:0 3px 3px 0}
.legend{display:table;width:100%%;margin-bottom:.12in}
.legend-item{display:table-cell;font-size:9pt;padding-right:.1in;vertical-align:top}
.legend-item .swatch{display:inline-block;width:.12in;height:.12in;border-radius:2px;margin-right:.05in;
  vertical-align:top;margin-top:.02in;float:left}
.tag{display:inline-block;border-radius:3px;padding:.015in .07in;font-size:7.5pt;font-weight:700;
  letter-spacing:.04em;color:#fff}
.tag.retire{background:var(--now)} .tag.reduce{background:var(--reduced)} .tag.keep{background:var(--kept)}
ul.retired{margin:.04in 0;padding-left:.2in}

/* Assumptions */
ul.notes{padding-left:.18in;margin:.1in 0}
ul.notes li{margin:.05in 0}
.method-item{break-inside:avoid}
.method p{font-size:9pt;color:var(--ink);margin:.03in 0}

/* Next steps */
ol.steps{padding-left:.22in}
ol.steps li{margin:.08in 0}
.closing{margin-top:.22in;border-top:3px solid var(--hl);padding-top:.12in;font-size:10.5pt;break-inside:avoid}
.closing a{color:var(--accent)}

/* Footer */
footer.doc-footer{display:table;width:100%%;margin-top:.4in;border-top:1px solid var(--line);
  padding-top:.07in;font-size:7pt;color:var(--muted);line-height:1.35}
.footer-logo{display:table-cell;width:.85in;vertical-align:middle}
.footer-logo img{max-height:.2in;max-width:.75in}
.footer-text{display:table-cell;vertical-align:middle}
.disclaimer{margin-top:.01in;font-size:6.5pt;opacity:.85}
.disclaimer a{color:var(--muted)}

@page{size:Letter;margin:.6in .7in .95in;
  @bottom-left{content:element(footer);width:6.7in;vertical-align:top;padding-top:.15in}
  @bottom-right{content:counter(page);font-family:'TeX Gyre Heros',Helvetica,Arial,sans-serif;
    font-size:8pt;color:#5d6778;vertical-align:top;padding-top:.28in}}
@page cover{margin:0;@bottom-left{content:none}@bottom-right{content:none}}
@media print{
  main{max-width:none}
  footer.running-footer{position:running(footer);margin:0}
  footer.screen-footer{display:none}
  section{padding:0}
}
@media screen{
  body{background:#eef1f6}
  main{background:#fff;box-shadow:0 1px 6px rgba(0,0,0,.08)}
  section.cover{height:auto;padding:0}
  .cover-body{height:auto;padding:.5in .6in .5in}
  .cover-titles{margin-top:.5in}
  .cover-band{position:relative;height:2.2in}
  .cover-band-inner{left:.6in;bottom:.4in}
  section{padding:.25in .6in}
  section.page{border-top:8px solid #eef1f6}
  footer.running-footer{display:none}
  footer.screen-footer{padding:.2in .6in .3in}
}
@media screen and (max-width:720px){
  html{font-size:9.5pt}
  section,.cover-body,footer.screen-footer{padding-left:16px;padding-right:16px}
  section.cover{padding:0}
  .cover-band-inner{left:16px;right:16px;width:auto}
  .cover-logo{max-width:40vw}
  .cover-art{opacity:.5}
  .cover-title{font-size:30pt} .hero-figure{font-size:28pt}
  .cols,.col{display:block;padding:0}
  table.data,table.bridge{display:block;overflow-x:auto}
  .legend,.legend-item{display:block}
}
""" % {"primary": b["primary_color"], "accent": b["accent_color"], "hl": b["highlight_color"]}

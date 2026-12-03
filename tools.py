"""Tools the agent can call, plus the business rules that guard them.

Design principle: anything that must ALWAYS hold (credit limits, stock,
explicit confirmation before an order, refund limits) is enforced here in
code, not only in the prompt. The prompt makes the agent behave well; the code
makes it impossible to behave badly.
"""

from dataclasses import dataclass, field
from datetime import timedelta
import itertools

from .data import TODAY

MIN_ORDER_EUR = 100.00          # minimum order value for delivery
AUTO_CREDIT_LIMIT_EUR = 50.00   # credits above this need a human
CALLBACK_SLA = "binnen 2 werkuren (op werkdagen tussen 08:00 en 18:00)"  # one promise, everywhere
WEEKDAYS_NL = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]

_ids = itertools.count(1)


@dataclass
class ToolContext:
    """Per-conversation state. outlet_id comes from the login session,
    never from the model, so the agent cannot read another customer's data."""
    db: dict
    outlet_id: str
    turn: int = 0                      # incremented on every user message
    calls: list = field(default_factory=list)  # trace of tool calls, used by evals


class ToolError(Exception):
    """A business-rule violation. Returned to the model as is_error=True so it
    can explain the problem to the customer instead of crashing."""


# ---------- helpers ----------

def _next_delivery_date(delivery_days: list[str]) -> str:
    for offset in range(1, 8):
        d = TODAY + timedelta(days=offset)
        if WEEKDAYS_NL[d.weekday()] in delivery_days:
            return f"{WEEKDAYS_NL[d.weekday()]} {d.isoformat()}"
    raise ToolError("Geen bezorgdag gevonden voor deze klant.")


def _price_lines(ctx: ToolContext, lines: list[dict]) -> tuple[list[dict], float]:
    products, priced, total = ctx.db["products"], [], 0.0
    promos = {p["sku"]: p for p in ctx.db["promotions"]}
    for line in lines:
        sku, qty = line.get("sku"), int(line.get("qty", 0))
        if sku not in products:
            raise ToolError(f"Onbekend artikel: {sku}. Gebruik search_products om de juiste code te vinden.")
        if qty <= 0:
            raise ToolError(f"Ongeldig aantal voor {sku}: {qty}")
        p = products[sku]
        if p["stock"] < qty:
            extra = f" Verwacht weer op voorraad: {p['restock_date']}." if p.get("restock_date") else ""
            raise ToolError(f"{p['name']}: onvoldoende voorraad (beschikbaar: {p['stock']}).{extra}")
        line_total, note = p["price"] * qty, None
        promo = promos.get(sku)
        if promo and "discount_pct" in promo:
            line_total *= 1 - promo["discount_pct"] / 100
            note = promo["description"]
        elif promo and qty >= promo.get("min_qty", 10**9):
            free = (qty // promo["min_qty"]) * promo["free_qty"]
            line_total -= free * p["price"]
            note = promo["description"]
        priced.append({"sku": sku, "name": p["name"], "qty": qty,
                       "line_total": round(line_total, 2), "promo": note})
        total += line_total
    return priced, round(total, 2)


# ---------- tool implementations ----------

def get_account_info(ctx: ToolContext) -> dict:
    o = ctx.db["outlets"][ctx.outlet_id]
    return {**o, "available_credit": round(o["credit_limit"] - o["open_balance"], 2),
            "next_delivery": _next_delivery_date(o["delivery_days"]),
            "min_order_eur": MIN_ORDER_EUR}


def get_order_history(ctx: ToolContext, limit: int = 3) -> list[dict]:
    mine = [{"order_id": oid, **o} for oid, o in ctx.db["orders"].items()
            if o["outlet_id"] == ctx.outlet_id]
    mine.sort(key=lambda o: o["date"], reverse=True)
    return mine[: max(1, min(limit, 10))]


def search_products(ctx: ToolContext, query: str = "") -> list[dict]:
    q = query.lower().strip()
    return [{"sku": sku, **p} for sku, p in ctx.db["products"].items()
            if not q or q in p["name"].lower() or q in sku.lower()]


def convert_quantity(ctx: ToolContext, from_sku: str, qty: int, to_sku: str) -> dict:
    """Deterministic unit conversion, so the model never does volume maths itself."""
    products = ctx.db["products"]
    for sku in (from_sku, to_sku):
        if sku not in products:
            raise ToolError(f"Onbekend artikel: {sku}")
    src, dst = products[from_sku], products[to_sku]
    liters = round(src["liters_per_unit"] * qty, 1)
    exact = liters / dst["liters_per_unit"]
    return {"from": f"{qty} x {src['name']}", "total_liters": liters,
            "to": dst["name"], "liters_per_unit": dst["liters_per_unit"],
            "exact_equivalent": round(exact, 2),
            "round_down": int(exact), "round_up": int(exact) + (exact % 1 > 0)}


def get_promotions(ctx: ToolContext) -> list[dict]:
    return ctx.db["promotions"]


def prepare_order(ctx: ToolContext, lines: list[dict]) -> dict:
    outlet = ctx.db["outlets"][ctx.outlet_id]
    priced, total = _price_lines(ctx, lines)
    if total < MIN_ORDER_EUR:
        raise ToolError(f"Ordertotaal €{total:.2f} is onder het minimum van €{MIN_ORDER_EUR:.2f}.")
    available = outlet["credit_limit"] - outlet["open_balance"]
    if total > available:
        raise ToolError(f"Ordertotaal €{total:.2f} overschrijdt het beschikbare krediet "
                        f"(€{available:.2f}). Verlaag de order of verwijs naar de debiteurenafdeling.")
    draft_id = f"DRAFT-{next(_ids)}"
    ctx.db["drafts"][draft_id] = {"lines": priced, "total": total, "created_turn": ctx.turn}
    return {"draft_id": draft_id, "lines": priced, "total_eur": total,
            "delivery": _next_delivery_date(outlet["delivery_days"]),
            "next_step": "Vat de order samen voor de klant en vraag expliciet om bevestiging."}


def confirm_order(ctx: ToolContext, draft_id: str) -> dict:
    draft = ctx.db["drafts"].get(draft_id)
    if not draft:
        raise ToolError(f"Concept {draft_id} bestaat niet.")
    # Hard guardrail: the customer must have replied AFTER seeing the summary.
    if draft["created_turn"] >= ctx.turn:
        raise ToolError("De klant heeft deze order nog niet gezien. Toon eerst de samenvatting "
                        "en wacht op een expliciete bevestiging.")
    order_id = f"ORD-{6000 + next(_ids)}"
    for line in draft["lines"]:
        ctx.db["products"][line["sku"]]["stock"] -= line["qty"]
    ctx.db["outlets"][ctx.outlet_id]["open_balance"] += draft["total"]
    ctx.db["orders"][order_id] = {"outlet_id": ctx.outlet_id, "date": TODAY.isoformat(),
                                  "status": "bevestigd", "lines": draft["lines"]}
    del ctx.db["drafts"][draft_id]
    return {"order_id": order_id, "status": "bevestigd", "total_eur": draft["total"]}


def track_order(ctx: ToolContext, order_id: str) -> dict:
    o = ctx.db["orders"].get(order_id)
    if not o or o["outlet_id"] != ctx.outlet_id:  # don't leak other customers' orders
        raise ToolError(f"Order {order_id} niet gevonden voor dit account.")
    result = {"order_id": order_id, **o}
    if o.get("expected_delivery") and o["status"] == "onderweg" and o["expected_delivery"] < TODAY.isoformat():
        result["late"] = True
    return result


def report_delivery_issue(ctx: ToolContext, order_id: str, issue_type: str,
                          description: str, requested_credit_eur: float = 0.0) -> dict:
    track_order(ctx, order_id)  # reuses the ownership check
    ticket_id = f"TCK-{700 + next(_ids)}"
    if requested_credit_eur <= AUTO_CREDIT_LIMIT_EUR:
        status = "creditnota_goedgekeurd" if requested_credit_eur > 0 else "geregistreerd"
    else:
        status = "wacht_op_menselijke_beoordeling"
    ticket = {"order_id": order_id, "issue_type": issue_type, "description": description,
              "requested_credit_eur": requested_credit_eur, "status": status}
    ctx.db["tickets"][ticket_id] = ticket
    out = {"ticket_id": ticket_id, **ticket}
    if status == "wacht_op_menselijke_beoordeling":
        out["next_step"] = (f"Credits boven €{AUTO_CREDIT_LIMIT_EUR:.0f} mag je niet zelf toezeggen. "
                            "Escaleer naar een medewerker met escalate_to_human.")
    return out


def escalate_to_human(ctx: ToolContext, reason: str, summary: str, urgency: str = "normaal") -> dict:
    phone = ctx.db["outlets"][ctx.outlet_id].get("phone")
    if ctx.db["escalations"]:
        # One case per conversation: later calls add a note instead of creating
        # new handovers with (possibly) different promises.
        ctx.db["escalations"][-1].setdefault("notes", []).append(summary)
        if urgency == "hoog":
            ctx.db["escalations"][-1]["urgency"] = "hoog"
        return {"status": "aanvulling toegevoegd aan bestaande overdracht",
                "expected_callback": CALLBACK_SLA, "callback_phone": phone,
                "note": "Herhaal niet alles; bevestig kort dat de aanvulling is doorgegeven."}
    ctx.db["escalations"].append({"reason": reason, "summary": summary, "urgency": urgency})
    return {"status": "doorgezet", "expected_callback": CALLBACK_SLA, "callback_phone": phone,
            "note": "Beloof niets over wat de medewerker wel of niet kan of zal beslissen."}


# ---------- schemas exposed to the model ----------

TOOLS = [
    {"name": "get_account_info",
     "description": ("Haal de accountgegevens op van de ingelogde horecaklant: naam, contactpersoon, "
                     "kredietlimiet, openstaand saldo, beschikbaar krediet, bezorgdagen, volgende "
                     "bezorgdatum en minimale orderwaarde. Gebruik dit aan het begin van een "
                     "gesprek of wanneer je krediet of bezorging moet uitleggen."),
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_order_history",
     "description": ("Haal de meest recente orders van deze klant op, nieuwste eerst, met artikelen "
                     "en status. Gebruik dit als de klant 'hetzelfde als vorige keer' wil bestellen "
                     "of naar een eerdere order vraagt."),
     "input_schema": {"type": "object", "properties": {
         "limit": {"type": "integer", "description": "Aantal orders (1-10), standaard 3."}}}},
    {"name": "search_products",
     "description": ("Zoek in het assortiment op naam of artikelcode. Geeft artikelcode (sku), naam, "
                     "prijs per stuk, voorraad en eventuele herbevoorradingsdatum. Lege query geeft het "
                     "hele assortiment. Gebruik dit altijd om de juiste sku te vinden voor een order."),
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Zoekterm, bv. 'witbier' of 'fust'."}}}},
    {"name": "convert_quantity",
     "description": ("Reken een hoeveelheid van het ene artikel om naar een ander artikel op basis van "
                     "liters (bv. kratten naar fusten). Geeft totaal liters, exacte omrekening en afgerond "
                     "naar beneden/boven. Gebruik dit ALTIJD als je een alternatief in een andere "
                     "verpakking voorstelt; reken nooit zelf volumes uit."),
     "input_schema": {"type": "object", "properties": {
         "from_sku": {"type": "string"}, "qty": {"type": "integer"}, "to_sku": {"type": "string"}},
         "required": ["from_sku", "qty", "to_sku"]}},
    {"name": "get_promotions",
     "description": ("Haal de lopende acties op. Noem een actie alleen als die relevant is voor wat "
                     "de klant bestelt of vraagt. Je mag geen kortingen verzinnen buiten deze lijst."),
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "prepare_order",
     "description": ("Maak een conceptorder. Het systeem controleert voorraad, minimale orderwaarde en "
                     "kredietlimiet, past acties toe en geeft een draft_id, regels, totaal en bezorgdatum "
                     "terug. Dit plaatst de order NOG NIET: toon de samenvatting en vraag de klant om "
                     "bevestiging."),
     "input_schema": {"type": "object", "properties": {
         "lines": {"type": "array", "items": {"type": "object", "properties": {
             "sku": {"type": "string"}, "qty": {"type": "integer"}},
             "required": ["sku", "qty"]}}},
         "required": ["lines"]}},
    {"name": "confirm_order",
     "description": ("Plaats een conceptorder definitief. Alleen aanroepen nadat de klant de "
                     "samenvatting heeft gezien en expliciet 'ja' heeft gezegd. Het systeem weigert "
                     "bevestiging in dezelfde beurt als het concept."),
     "input_schema": {"type": "object", "properties": {"draft_id": {"type": "string"}},
                      "required": ["draft_id"]}},
    {"name": "track_order",
     "description": ("Bekijk de status van een order van deze klant (bevestigd, onderweg, geleverd), "
                     "inclusief verwachte leverdatum en of de levering te laat is."),
     "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}},
                      "required": ["order_id"]}},
    {"name": "report_delivery_issue",
     "description": ("Registreer een probleem met een levering (te laat, beschadigd, ontbrekend, "
                     "verkeerd artikel) en eventueel gevraagde creditering. Credits tot €50 worden "
                     "automatisch goedgekeurd; daarboven moet een medewerker beoordelen."),
     "input_schema": {"type": "object", "properties": {
         "order_id": {"type": "string"},
         "issue_type": {"type": "string", "enum": ["te_laat", "beschadigd", "ontbrekend", "verkeerd_artikel"]},
         "description": {"type": "string"},
         "requested_credit_eur": {"type": "number", "description": "0 als er geen credit gevraagd wordt."}},
         "required": ["order_id", "issue_type", "description"]}},
    {"name": "escalate_to_human",
     "description": ("Draag het gesprek over aan een medewerker van de klantenservice. Gebruik dit als "
                     "de klant expliciet om een mens vraagt, bij credits boven €50, bij kredietproblemen, "
                     "of als je het probleem niet kunt oplossen. Geef een korte samenvatting zodat de "
                     "klant zijn verhaal niet opnieuw hoeft te doen."),
     "input_schema": {"type": "object", "properties": {
         "reason": {"type": "string"}, "summary": {"type": "string"},
         "urgency": {"type": "string", "enum": ["normaal", "hoog"]}},
         "required": ["reason", "summary"]}},
]

IMPLEMENTATIONS = {
    "get_account_info": get_account_info, "get_order_history": get_order_history,
    "search_products": search_products, "get_promotions": get_promotions,
    "convert_quantity": convert_quantity,
    "prepare_order": prepare_order, "confirm_order": confirm_order,
    "track_order": track_order, "report_delivery_issue": report_delivery_issue,
    "escalate_to_human": escalate_to_human,
}


def run_tool(ctx: ToolContext, name: str, args: dict) -> tuple[object, bool]:
    """Execute a tool. Returns (result, is_error). Never raises to the caller."""
    fn = IMPLEMENTATIONS.get(name)
    try:
        if fn is None:
            raise ToolError(f"Onbekende tool: {name}")
        result, is_error = fn(ctx, **args), False
    except ToolError as e:
        result, is_error = str(e), True
    except TypeError as e:  # wrong/missing arguments from the model
        result, is_error = f"Ongeldige argumenten: {e}", True
    ctx.calls.append({"turn": ctx.turn, "tool": name, "args": args, "error": is_error})
    return result, is_error

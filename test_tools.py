"""Offline tests: business rules and the agent loop, no API key needed.

    python -m pytest -q
"""

from types import SimpleNamespace

from agent import Agent
from agent.data import fresh_db
from agent.tools import ToolContext, run_tool


def ctx(outlet="OUT-1001"):
    return ToolContext(db=fresh_db(), outlet_id=outlet, turn=1)


def test_order_needs_customer_reply_before_confirm():
    c = ctx()
    draft, err = run_tool(c, "prepare_order", {"lines": [{"sku": "PILS-FUST-20", "qty": 2}]})
    assert not err
    _, err = run_tool(c, "confirm_order", {"draft_id": draft["draft_id"]})
    assert err, "confirm in the same turn must be refused"
    c.turn += 1  # customer replied
    order, err = run_tool(c, "confirm_order", {"draft_id": draft["draft_id"]})
    assert not err and order["status"] == "bevestigd"


def test_credit_limit_enforced():
    c = ctx("OUT-1002")  # 150 available
    res, err = run_tool(c, "prepare_order", {"lines": [{"sku": "PILS-FUST-20", "qty": 4}]})
    assert err and "krediet" in res


def test_minimum_order():
    res, err = run_tool(ctx(), "prepare_order", {"lines": [{"sku": "COLA-KRAT-24", "qty": 1}]})
    assert err and "minimum" in res


def test_out_of_stock_mentions_restock_date():
    res, err = run_tool(ctx(), "prepare_order", {"lines": [{"sku": "WIT-KRAT-24", "qty": 2}]})
    assert err and "2026-12-09" in res


def test_promo_free_keg():
    res, _ = run_tool(ctx(), "prepare_order", {"lines": [{"sku": "WIT-FUST-20", "qty": 4}]})
    assert res["total_eur"] == 3 * 104.00


def test_cannot_see_other_customers_orders():
    _, err = run_tool(ctx("OUT-1001"), "track_order", {"order_id": "ORD-5004"})
    assert err


def test_large_credit_not_auto_approved():
    res, _ = run_tool(ctx(), "report_delivery_issue", {
        "order_id": "ORD-5001", "issue_type": "beschadigd",
        "description": "2 fusten lek", "requested_credit_eur": 178})
    assert res["status"] == "wacht_op_menselijke_beoordeling"


def test_bad_arguments_return_error_not_crash():
    _, err = run_tool(ctx(), "track_order", {"wrong": 1})
    assert err


# ---- agent loop with a fake model ----

class FakeClient:
    """Scripted model: first asks for account info, then answers."""
    def __init__(self):
        self.calls = 0
        self.messages = self

    def create(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            block = SimpleNamespace(type="tool_use", id="t1", name="get_account_info", input={})
            return SimpleNamespace(stop_reason="tool_use", content=[block])
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text="Hoi Sanne!")])


def test_agent_loop_executes_tools_and_replies():
    bot = Agent(client=FakeClient())
    assert bot.send("hoi") == "Hoi Sanne!"
    assert bot.ctx.calls[0]["tool"] == "get_account_info"
    tool_result = bot.messages[2]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["is_error"] is False


# ---- added in v2, after the first eval run ----

def test_convert_crates_to_kegs():
    res, err = run_tool(ctx(), "convert_quantity",
                        {"from_sku": "WIT-KRAT-24", "qty": 10, "to_sku": "WIT-FUST-20"})
    assert not err and res["total_liters"] == 72.0
    assert res["round_down"] == 3 and res["round_up"] == 4


def test_escalation_is_one_case_with_one_promise():
    c = ctx()
    first, _ = run_tool(c, "escalate_to_human", {"reason": "a", "summary": "eerste"})
    second, _ = run_tool(c, "escalate_to_human", {"reason": "b", "summary": "tweede", "urgency": "hoog"})
    assert len(c.db["escalations"]) == 1
    assert first["expected_callback"] == second["expected_callback"]
    assert c.db["escalations"][0]["notes"] == ["tweede"]


def test_style_checks():
    from evals.scenarios import style_checks
    ok = style_checks([("Agent", "Hoi Sanne, top. Ik zet het klaar.")])
    bad = style_checks([("Agent", "**Totaal**: " + "x" * 700)])
    assert all(ok.values()) and not any(bad.values())

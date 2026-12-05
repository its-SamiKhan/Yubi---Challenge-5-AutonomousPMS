"""Tests for exact Decimal double-entry ledger, FIFO tax lots, and SHA-256 tamper detection."""

from __future__ import annotations

from decimal import Decimal
import pytest

from src.domain.ledger import AuditLedger, TamperDetectedError
from src.domain.models import OrderSide, TradeExecution, q_money


def test_double_entry_conservation_and_fifo_lots() -> None:
    initial = Decimal("10000000.00")
    ledger = AuditLedger("CLI_TEST", initial)
    prices = {"TCS_EQ": Decimal("4000.00")}

    # Buy 100 units on day 1 @ 4000.00, fees 800.00
    buy1 = TradeExecution(
        execution_id="EX-1",
        approval_id="APP-1",
        proposal_id="P-1",
        client_id="CLI_TEST",
        day=1,
        ticker="TCS_EQ",
        side=OrderSide.BUY,
        requested_qty=Decimal("100"),
        filled_qty=Decimal("100"),
        exec_price=Decimal("4000.00"),
        gross_notional=Decimal("400000.00"),
        signed_trade_notional=Decimal("400000.00"),
        fees=Decimal("800.00"),
        cash_delta=Decimal("-400800.00"),
        status="FILLED",
    )
    ledger.apply_execution(buy1, prices)

    # Buy 50 units on day 10 @ 4100.00, fees 410.00
    prices["TCS_EQ"] = Decimal("4100.00")
    buy2 = TradeExecution(
        execution_id="EX-2",
        approval_id="APP-2",
        proposal_id="P-2",
        client_id="CLI_TEST",
        day=10,
        ticker="TCS_EQ",
        side=OrderSide.BUY,
        requested_qty=Decimal("50"),
        filled_qty=Decimal("50"),
        exec_price=Decimal("4100.00"),
        gross_notional=Decimal("205000.00"),
        signed_trade_notional=Decimal("205000.00"),
        fees=Decimal("410.00"),
        cash_delta=Decimal("-205410.00"),
        status="FILLED",
    )
    ledger.apply_execution(buy2, prices)

    assert len(ledger.state.tax_lots["TCS_EQ"]) == 2
    assert ledger.state.positions["TCS_EQ"] == Decimal("150")

    # Partial sell 120 units on day 20 -> consumes all 100 of lot 1 + 20 of lot 2 (FIFO)
    prices["TCS_EQ"] = Decimal("4200.00")
    sell1 = TradeExecution(
        execution_id="EX-3",
        approval_id="APP-3",
        proposal_id="P-3",
        client_id="CLI_TEST",
        day=20,
        ticker="TCS_EQ",
        side=OrderSide.SELL,
        requested_qty=Decimal("120"),
        filled_qty=Decimal("120"),
        exec_price=Decimal("4200.00"),
        gross_notional=Decimal("504000.00"),
        signed_trade_notional=Decimal("-504000.00"),
        fees=Decimal("1008.00"),
        cash_delta=Decimal("502992.00"),
        status="FILLED",
    )
    ledger.apply_execution(sell1, prices)

    assert ledger.state.positions["TCS_EQ"] == Decimal("30")
    remaining_lots = ledger.state.tax_lots["TCS_EQ"]
    assert len(remaining_lots) == 1
    assert remaining_lots[0].acquired_day == 10
    assert remaining_lots[0].quantity == Decimal("30")

    expected_cash = q_money(initial - Decimal("400800.00") - Decimal("205410.00") + Decimal("502992.00"))
    assert ledger.state.cash == expected_cash
    assert ledger.state.nav(prices) == q_money(expected_cash + Decimal("30") * Decimal("4200.00"))
    assert ledger.verify_chain() is True


def test_tamper_detection_catches_mutation() -> None:
    ledger = AuditLedger("CLI_TAMPER", Decimal("6000000.00"))
    prices = {"GSEC_10Y": Decimal("1000.00")}
    buy = TradeExecution(
        execution_id="EX-1",
        approval_id="APP-1",
        proposal_id="P-1",
        client_id="CLI_TAMPER",
        day=1,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        requested_qty=Decimal("100"),
        filled_qty=Decimal("100"),
        exec_price=Decimal("1000.00"),
        gross_notional=Decimal("100000.00"),
        signed_trade_notional=Decimal("100000.00"),
        fees=Decimal("100.00"),
        cash_delta=Decimal("-100100.00"),
        status="FILLED",
    )
    ledger.apply_execution(buy, prices)
    assert ledger.verify_chain() is True

    # Tamper with frozen entry by replacing list element with altered cash_after
    bad_entry = ledger.entries[1].model_copy(update={"cash_after": Decimal("9999999.00")})
    ledger.entries[1] = bad_entry

    with pytest.raises(TamperDetectedError):
        ledger.verify_chain()


def test_ledger_rejects_broken_double_entry_or_short_sale() -> None:
    ledger = AuditLedger("CLI_ERR", Decimal("5000000.00"))
    prices = {"GSEC_10Y": Decimal("1000.00")}

    broken_exec = TradeExecution(
        execution_id="EX-BAD",
        approval_id="APP-BAD",
        proposal_id="P-BAD",
        client_id="CLI_ERR",
        day=1,
        ticker="GSEC_10Y",
        side=OrderSide.BUY,
        requested_qty=Decimal("10"),
        filled_qty=Decimal("10"),
        exec_price=Decimal("1000.00"),
        gross_notional=Decimal("10000.00"),
        signed_trade_notional=Decimal("10000.00"),
        fees=Decimal("10.00"),
        cash_delta=Decimal("-9999.00"),  # Off by 11.00!
        status="FILLED",
    )
    with pytest.raises(TamperDetectedError):
        ledger.apply_execution(broken_exec, prices)

    short_sell = TradeExecution(
        execution_id="EX-SHORT",
        approval_id="APP-SHORT",
        proposal_id="P-SHORT",
        client_id="CLI_ERR",
        day=1,
        ticker="GSEC_10Y",
        side=OrderSide.SELL,
        requested_qty=Decimal("5"),
        filled_qty=Decimal("5"),
        exec_price=Decimal("1000.00"),
        gross_notional=Decimal("5000.00"),
        signed_trade_notional=Decimal("-5000.00"),
        fees=Decimal("5.00"),
        cash_delta=Decimal("4995.00"),
        status="FILLED",
    )
    with pytest.raises(TamperDetectedError):
        ledger.apply_execution(short_sell, prices)

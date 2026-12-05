"""Immutable double-entry accounting ledger with FIFO tax lots and SHA-256 hash chain."""

from __future__ import annotations

from decimal import Decimal
import hashlib
import json
from typing import Any, Dict, List, Optional

from src.domain.models import (
    ZERO,
    ComplianceDecision,
    LedgerEntry,
    OrderSide,
    PortfolioState,
    TaxLot,
    TradeExecution,
    q_money,
)

GENESIS_HASH = "0" * 64


class TamperDetectedError(RuntimeError):
    """Raised when SHA-256 hash-chain verification or double-entry conservation fails."""


def _canonical_hash(prev_hash: str, payload: Dict[str, Any]) -> str:
    canonical_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(f"{prev_hash}|{canonical_json}".encode("utf-8")).hexdigest()
    return digest


class AuditLedger:
    """Per-client double-entry ledger maintaining exact Decimal accounting and hash chain."""

    def __init__(self, client_id: str, initial_corpus: Decimal) -> None:
        self.client_id = client_id
        self.state = PortfolioState(
            client_id=client_id,
            cash=q_money(initial_corpus),
            positions={},
            tax_lots={},
            rolling_turnover_log=[],
            initial_corpus=q_money(initial_corpus),
        )
        self.entries: List[LedgerEntry] = []
        self._lot_counter = 0

        self._append_entry(
            day=0,
            entry_type="INIT",
            ticker=None,
            side=None,
            quantity=ZERO,
            price=ZERO,
            signed_notional=ZERO,
            fees=ZERO,
            cash_delta=q_money(initial_corpus),
            cash_after=self.state.cash,
            nav_after=self.state.cash,
            proposal_id="INIT",
            details={"initial_corpus": str(self.state.cash)},
        )

    def _next_lot_id(self, day: int, ticker: str) -> str:
        self._lot_counter += 1
        return f"{self.client_id}-{ticker}-D{day}-L{self._lot_counter}"

    def _append_entry(
        self,
        *,
        day: int,
        entry_type: str,
        ticker: Optional[str],
        side: Optional[OrderSide],
        quantity: Decimal,
        price: Decimal,
        signed_notional: Decimal,
        fees: Decimal,
        cash_delta: Decimal,
        cash_after: Decimal,
        nav_after: Decimal,
        proposal_id: str,
        details: Dict[str, Any],
    ) -> LedgerEntry:
        seq = len(self.entries)
        prev_hash = self.entries[-1].entry_hash if self.entries else GENESIS_HASH
        payload = {
            "seq": seq,
            "day": day,
            "client_id": self.client_id,
            "entry_type": entry_type,
            "ticker": ticker,
            "side": side.value if side else None,
            "quantity": str(quantity),
            "price": str(price),
            "signed_notional": str(signed_notional),
            "fees": str(fees),
            "cash_delta": str(cash_delta),
            "cash_after": str(cash_after),
            "nav_after": str(nav_after),
            "proposal_id": proposal_id,
            "details": details,
        }
        entry_hash = _canonical_hash(prev_hash, payload)
        entry = LedgerEntry(
            seq=seq,
            day=day,
            client_id=self.client_id,
            entry_type=entry_type,  # type: ignore[arg-type]
            ticker=ticker,
            side=side,
            quantity=quantity,
            price=price,
            signed_notional=signed_notional,
            fees=fees,
            cash_delta=cash_delta,
            cash_after=cash_after,
            nav_after=nav_after,
            proposal_id=proposal_id,
            details=details,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        self.entries.append(entry)
        return entry

    def record_compliance_rejection(
        self,
        decision: ComplianceDecision,
        prices: Dict[str, Decimal],
    ) -> LedgerEntry:
        """Append a rejected trade proposal to the tamper-evident hash chain."""
        nav_now = self.state.nav(prices)
        return self._append_entry(
            day=decision.day,
            entry_type="COMPLIANCE_REJECT",
            ticker=decision.ticker,
            side=decision.side,
            quantity=decision.quantity,
            price=prices.get(decision.ticker, ZERO),
            signed_notional=ZERO,
            fees=ZERO,
            cash_delta=ZERO,
            cash_after=self.state.cash,
            nav_after=nav_now,
            proposal_id=decision.proposal_id,
            details={
                "violated_rules": decision.violated_rules,
                "reasons": decision.reasons,
            },
        )

    def record_ips_update(self, day: int, prices: Dict[str, Decimal], note: str) -> LedgerEntry:
        """Record an IPS change event in the audit chain."""
        nav_now = self.state.nav(prices)
        return self._append_entry(
            day=day,
            entry_type="IPS_UPDATE",
            ticker=None,
            side=None,
            quantity=ZERO,
            price=ZERO,
            signed_notional=ZERO,
            fees=ZERO,
            cash_delta=ZERO,
            cash_after=self.state.cash,
            nav_after=nav_now,
            proposal_id=f"IPS_UPDATE_D{day}",
            details={"note": note},
        )

    def apply_execution(
        self,
        execution: TradeExecution,
        prices: Dict[str, Decimal],
    ) -> LedgerEntry:
        """Apply an executed trade atomically with exact double-entry conservation & FIFO lots."""
        if execution.client_id != self.client_id:
            raise ValueError(f"Execution client {execution.client_id} != ledger {self.client_id}")

        # Verify double-entry cash identity: delta_cash + signed_trade_notional + fees == 0
        conservation_residual = q_money(
            execution.cash_delta + execution.signed_trade_notional + execution.fees
        )
        if conservation_residual != ZERO:
            raise TamperDetectedError(
                f"Double-entry conservation violated: residual={conservation_residual}"
            )

        if execution.status == "REJECTED_BY_VENUE" or execution.filled_qty <= 0:
            nav_now = self.state.nav(prices)
            return self._append_entry(
                day=execution.day,
                entry_type="TRADE",
                ticker=execution.ticker,
                side=execution.side,
                quantity=ZERO,
                price=execution.exec_price,
                signed_notional=ZERO,
                fees=ZERO,
                cash_delta=ZERO,
                cash_after=self.state.cash,
                nav_after=nav_now,
                proposal_id=execution.proposal_id,
                details={"status": execution.status, "reason": execution.reason},
            )

        new_cash = q_money(self.state.cash + execution.cash_delta)
        if new_cash < ZERO:
            raise TamperDetectedError(
                f"Negative cash detected on ledger apply: {new_cash} for {self.client_id}"
            )

        ticker = execution.ticker
        qty = execution.filled_qty
        cur_pos = self.state.positions.get(ticker, Decimal("0"))

        if execution.side == OrderSide.BUY:
            self.state.positions[ticker] = cur_pos + qty
            lots = self.state.tax_lots.setdefault(ticker, [])
            lots.append(
                TaxLot(
                    lot_id=self._next_lot_id(execution.day, ticker),
                    ticker=ticker,
                    quantity=qty,
                    cost_basis_per_unit=execution.exec_price,
                    acquired_day=execution.day,
                )
            )
        else:
            if qty > cur_pos:
                raise TamperDetectedError(
                    f"Short-sale attempted in ledger: sell {qty} > holding {cur_pos} ({ticker})"
                )
            self.state.positions[ticker] = cur_pos - qty
            if self.state.positions[ticker] == 0:
                del self.state.positions[ticker]

            # Consume FIFO tax lots
            remaining = qty
            lots = self.state.tax_lots.get(ticker, [])
            updated_lots: List[TaxLot] = []
            for lot in lots:
                if remaining <= 0:
                    updated_lots.append(lot)
                elif lot.quantity <= remaining:
                    remaining -= lot.quantity
                else:
                    updated_lots.append(
                        lot.model_copy(update={"quantity": lot.quantity - remaining})
                    )
                    remaining = Decimal("0")
            if updated_lots:
                self.state.tax_lots[ticker] = updated_lots
            else:
                self.state.tax_lots.pop(ticker, None)

        self.state.cash = new_cash
        self.state.rolling_turnover_log.append((execution.day, execution.gross_notional))
        # Prune entries older than 35 days to keep state compact
        cutoff = execution.day - 35
        if len(self.state.rolling_turnover_log) > 64:
            self.state.rolling_turnover_log = [
                (d, a) for d, a in self.state.rolling_turnover_log if d >= cutoff
            ]

        nav_after = self.state.nav(prices)
        return self._append_entry(
            day=execution.day,
            entry_type="TRADE",
            ticker=ticker,
            side=execution.side,
            quantity=qty,
            price=execution.exec_price,
            signed_notional=execution.signed_trade_notional,
            fees=execution.fees,
            cash_delta=execution.cash_delta,
            cash_after=self.state.cash,
            nav_after=nav_after,
            proposal_id=execution.proposal_id,
            details={
                "execution_id": execution.execution_id,
                "approval_id": execution.approval_id,
                "status": execution.status,
            },
        )

    def verify_chain(self) -> bool:
        """Recompute every SHA-256 link from genesis and verify double-entry invariants."""
        prev = GENESIS_HASH
        running_cash = ZERO
        for idx, entry in enumerate(self.entries):
            if entry.seq != idx:
                raise TamperDetectedError(f"Sequence gap at {idx}: got {entry.seq}")
            if entry.prev_hash != prev:
                raise TamperDetectedError(f"Prev hash mismatch at seq {idx}")
            payload = {
                "seq": entry.seq,
                "day": entry.day,
                "client_id": entry.client_id,
                "entry_type": entry.entry_type,
                "ticker": entry.ticker,
                "side": entry.side.value if entry.side else None,
                "quantity": str(entry.quantity),
                "price": str(entry.price),
                "signed_notional": str(entry.signed_notional),
                "fees": str(entry.fees),
                "cash_delta": str(entry.cash_delta),
                "cash_after": str(entry.cash_after),
                "nav_after": str(entry.nav_after),
                "proposal_id": entry.proposal_id,
                "details": entry.details,
            }
            expected = _canonical_hash(prev, payload)
            if entry.entry_hash != expected:
                raise TamperDetectedError(f"Hash mismatch at seq {idx} for {self.client_id}")

            if entry.entry_type == "INIT":
                running_cash = entry.cash_after
            else:
                if entry.entry_type == "TRADE":
                    residual = q_money(entry.cash_delta + entry.signed_notional + entry.fees)
                    if residual != ZERO:
                        raise TamperDetectedError(
                            f"Double-entry residual {residual} at seq {idx}"
                        )
                running_cash = q_money(running_cash + entry.cash_delta)
                if running_cash != entry.cash_after:
                    raise TamperDetectedError(
                        f"Cash running balance mismatch at seq {idx}: {running_cash} != {entry.cash_after}"
                    )
            prev = entry.entry_hash
        return True

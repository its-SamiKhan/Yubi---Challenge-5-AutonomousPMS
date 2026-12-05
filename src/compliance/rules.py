"""Modular SEBI (Portfolio Managers) Regulations 2026 & IPS compliance rules."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal
from enum import Enum
from typing import Dict

from src.config.settings import SimulationSettings
from src.config.universe import AssetClass, InstrumentSpec
from src.domain.models import ZERO, PortfolioState, q_money


class ComplianceRuleID(str, Enum):
    INV_01_CASH_RESERVE = "INV-01_CASH_RESERVE_AND_NO_LEVERAGE"
    INV_02_SEBI_CORPUS_AND_LOT = "INV-02_SEBI_PMS_CORPUS_AND_LOT_GRANULARITY"
    INV_03_ASSET_SUITABILITY = "INV-03_ASSET_RISK_SUITABILITY_CEILING"
    INV_04_PROHIBITED_AND_ESG = "INV-04_PROHIBITED_AND_ESG_EXCLUSION"
    INV_05_SINGLE_ISSUER_CAP = "INV-05_SINGLE_ISSUER_CONCENTRATION_CAP"
    INV_06_SECTOR_CAP = "INV-06_SECTOR_CONCENTRATION_CAP"
    INV_07_UNLISTED_DEBT_CAP = "INV-07_SEBI_UNLISTED_IG_DEBT_CAP"
    INV_08_ASSOCIATE_GROUP_CAP = "INV-08_SEBI_ASSOCIATE_GROUP_CAP"
    INV_09_TURNOVER_GUARDRAIL = "INV-09_ROLLING_30D_TURNOVER_GUARDRAIL"
    INV_10_DOUBLE_ENTRY_CONSERVATION = "INV-10_DOUBLE_ENTRY_CONSERVATION"
    INV_11_DATA_SANITY_CIRCUIT_BREAKER = "INV-11_DATA_SANITY_CIRCUIT_BREAKER"
    INV_12_TAMPER_EVIDENT_AUDIT = "INV-12_TAMPER_EVIDENT_AUDIT_CHAIN"


ALL_RULE_IDS: tuple[str, ...] = tuple(r.value for r in ComplianceRuleID)


def compute_worst_case_fees(
    notional: Decimal,
    spec: InstrumentSpec,
    settings: SimulationSettings,
) -> Decimal:
    """Compute conservative fee upper bound (brokerage + STT on equity) rounded up to paisa."""
    bps = settings.brokerage_bps
    if spec.asset_class == AssetClass.EQUITY:
        bps = bps + settings.stt_equity_bps
    raw = (notional * bps) / Decimal("10000")
    return raw.quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def compute_actual_fees(
    notional: Decimal,
    spec: InstrumentSpec,
    settings: SimulationSettings,
) -> Decimal:
    """Compute actual transaction fees quantized with banker's rounding."""
    if notional <= ZERO:
        return ZERO
    bps = settings.brokerage_bps
    if spec.asset_class == AssetClass.EQUITY:
        bps = bps + settings.stt_equity_bps
    raw = (notional * bps) / Decimal("10000")
    return raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def compute_exposures(
    state: PortfolioState,
    prices: Dict[str, Decimal],
    universe: Dict[str, InstrumentSpec],
) -> Dict[str, Dict[str, Decimal]]:
    """Compute non-sovereign issuer/associate-group, sector, and unlisted-debt exposures."""
    issuer_exp: Dict[str, Decimal] = {}
    sector_exp: Dict[str, Decimal] = {}
    group_exp: Dict[str, Decimal] = {}
    unlisted_exp = ZERO

    for ticker, qty in state.positions.items():
        if qty <= 0:
            continue
        spec = universe[ticker]
        val = q_money(qty * prices[ticker])
        if not spec.is_sovereign:
            issuer_exp[spec.issuer] = issuer_exp.get(spec.issuer, ZERO) + val
            group_exp[spec.associate_group] = group_exp.get(spec.associate_group, ZERO) + val
        sector_exp[spec.sector] = sector_exp.get(spec.sector, ZERO) + val
        if spec.is_unlisted:
            unlisted_exp += val

    return {
        "issuer": issuer_exp,
        "sector": sector_exp,
        "group": group_exp,
        "unlisted": {"UNLISTED_IG_DEBT": unlisted_exp},
    }

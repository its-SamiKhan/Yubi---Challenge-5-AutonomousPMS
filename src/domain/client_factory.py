"""Procedural generator for 50 genuinely heterogeneous client IPS profiles."""

from __future__ import annotations

from decimal import Decimal
import random
from typing import List

from src.domain.models import ClientIPS, RiskProfile, q_money


def generate_client_profiles(num_clients: int = 50, seed: int = 42) -> List[ClientIPS]:
    """Generate `num_clients` distinct IPS profiles conforming to SEBI PMS 2026 rules."""
    rng = random.Random(seed + 101)
    profiles: List[ClientIPS] = []

    archetypes = [
        RiskProfile.CONSERVATIVE,
        RiskProfile.MODERATE,
        RiskProfile.AGGRESSIVE,
        RiskProfile.HNI_INCOME,
        RiskProfile.ESG_BALANCED,
        RiskProfile.LIQUIDITY_SENSITIVE,
    ]

    optional_sector_bans = ["TobaccoConsumer", "Defense", "Energy", "Telecom"]
    optional_ticker_bans = ["ITC_EQ", "SMALLCAP_MOMENTUM_EQ", "RELIANCE_EQ", "MIDCAP_ALPHA_EQ"]

    for idx in range(num_clients):
        archetype = archetypes[idx % len(archetypes)]
        client_id = f"CLI_{idx + 1:03d}"

        # Corpus from ₹55L up to ₹12 Cr (always >= ₹50L SEBI PMS floor)
        corpus_lakhs = rng.randint(55, 1200)
        initial_corpus = q_money(Decimal(corpus_lakhs) * Decimal("100000"))

        excluded_sectors = set()
        restricted_tickers = set()

        if archetype == RiskProfile.CONSERVATIVE:
            min_cash = Decimal("0.08") + Decimal(rng.randint(0, 4)) * Decimal("0.01")
            max_risk = 5
            max_issuer = Decimal("0.12")
            max_sector = Decimal("0.30")
            unlisted_consent = rng.random() < 0.20
            max_unlisted = Decimal("0.05") if unlisted_consent else Decimal("0.00")
            max_group = Decimal("0.20")
            max_turnover = Decimal("0.25")
            esg_only = rng.random() < 0.30
            target_vol = 0.065 + rng.uniform(-0.01, 0.01)
            risk_aversion = 4.0 + rng.uniform(-0.4, 0.5)
        elif archetype == RiskProfile.MODERATE:
            min_cash = Decimal("0.04") + Decimal(rng.randint(0, 3)) * Decimal("0.01")
            max_risk = 7
            max_issuer = Decimal("0.14")
            max_sector = Decimal("0.32")
            unlisted_consent = rng.random() < 0.45
            max_unlisted = Decimal("0.08") if unlisted_consent else Decimal("0.00")
            max_group = Decimal("0.23")
            max_turnover = Decimal("0.35")
            esg_only = rng.random() < 0.25
            target_vol = 0.115 + rng.uniform(-0.015, 0.015)
            risk_aversion = 1.8 + rng.uniform(-0.3, 0.3)
        elif archetype == RiskProfile.AGGRESSIVE:
            min_cash = Decimal("0.02") + Decimal(rng.randint(0, 2)) * Decimal("0.01")
            max_risk = 10
            max_issuer = Decimal("0.15")
            max_sector = Decimal("0.35")
            unlisted_consent = rng.random() < 0.55
            max_unlisted = Decimal("0.10") if unlisted_consent else Decimal("0.00")
            max_group = Decimal("0.25")
            max_turnover = Decimal("0.55")
            esg_only = False
            target_vol = 0.175 + rng.uniform(-0.02, 0.02)
            risk_aversion = 0.9 + rng.uniform(-0.15, 0.2)
        elif archetype == RiskProfile.HNI_INCOME:
            min_cash = Decimal("0.05") + Decimal(rng.randint(0, 2)) * Decimal("0.01")
            max_risk = 6
            max_issuer = Decimal("0.12")
            max_sector = Decimal("0.30")
            unlisted_consent = True  # HNI Yield/Income mandates subscribe to IG unlisted debt
            max_unlisted = Decimal("0.10")
            max_group = Decimal("0.22")
            max_turnover = Decimal("0.30")
            esg_only = False
            target_vol = 0.085 + rng.uniform(-0.01, 0.01)
            risk_aversion = 2.6 + rng.uniform(-0.3, 0.3)
        elif archetype == RiskProfile.ESG_BALANCED:
            min_cash = Decimal("0.05")
            max_risk = 8
            max_issuer = Decimal("0.13")
            max_sector = Decimal("0.30")
            unlisted_consent = rng.random() < 0.35
            max_unlisted = Decimal("0.08") if unlisted_consent else Decimal("0.00")
            max_group = Decimal("0.22")
            max_turnover = Decimal("0.35")
            esg_only = True
            excluded_sectors.update(["TobaccoConsumer", "Defense"])
            target_vol = 0.110 + rng.uniform(-0.01, 0.01)
            risk_aversion = 2.0 + rng.uniform(-0.3, 0.3)
        else:  # LIQUIDITY_SENSITIVE
            min_cash = Decimal("0.12") + Decimal(rng.randint(0, 4)) * Decimal("0.01")
            max_risk = 6
            max_issuer = Decimal("0.12")
            max_sector = Decimal("0.28")
            unlisted_consent = False  # Liquidity-sensitive clients forbid unlisted debt
            max_unlisted = Decimal("0.00")
            max_group = Decimal("0.20")
            max_turnover = Decimal("0.25")
            esg_only = rng.random() < 0.25
            target_vol = 0.075 + rng.uniform(-0.01, 0.01)
            risk_aversion = 3.4 + rng.uniform(-0.4, 0.4)

        # Add idiosyncratic client-level restrictions for genuine heterogeneity
        if rng.random() < 0.30:
            excluded_sectors.add(rng.choice(optional_sector_bans))
        if rng.random() < 0.25:
            restricted_tickers.add(rng.choice(optional_ticker_bans))

        profiles.append(
            ClientIPS(
                client_id=client_id,
                name=f"PMS Account {idx + 1:02d} ({archetype.value})",
                risk_profile=archetype,
                initial_corpus=initial_corpus,
                min_cash_reserve_pct=min_cash,
                max_asset_risk_score=max_risk,
                max_single_issuer_pct=max_issuer,
                max_sector_pct=max_sector,
                unlisted_debt_consent=unlisted_consent,
                max_unlisted_debt_pct=max_unlisted,
                max_associate_group_pct=max_group,
                max_monthly_turnover_pct=max_turnover,
                excluded_sectors=frozenset(excluded_sectors),
                restricted_tickers=frozenset(restricted_tickers),
                esg_only=esg_only,
                allow_margin=False,
                target_volatility=round(target_vol, 4),
                risk_aversion=round(risk_aversion, 3),
                tax_sensitivity=round(rng.uniform(0.3, 0.95), 2),
            )
        )

    return profiles

"""Conversion rate must never exceed 100 %.

Regression for WashU Burbank T1 on 2026-12-17: four in-lane sign-ups were
each rung as a membership-only ticket (no wash item), and every car went
through on a separate member-redemption ticket.  Those redemptions are
member washes, so the sign-ups were in the numerator but not in the
eligible-wash denominator, and with 3 paid retail washes the report read
4 / 3 = 133 %.  Each counted sign-up whose sale ticket carries no wash is
now an eligible customer.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from sonnys_data_client._client import SonnysClient
from sonnys_data_client.resources._stats import StatsResource
from sonnys_data_client.types._transactions import TransactionV2ListItem


def _make_stats() -> StatsResource:
    client = SonnysClient("id", "key")
    client._rate_limiter.acquire = MagicMock(return_value=0.0)
    stats = StatsResource(client)
    stats._resolve_dates = MagicMock(return_value={"startDate": 0, "endDate": 1})
    return stats


def _v2(trans_id: str, total: float, *, sale: bool = False, redeem: bool = False):
    return TransactionV2ListItem(
        trans_number=int(trans_id.split(":")[0]),
        trans_id=trans_id,
        total=total,
        date="2026-12-17",
        customer_id=None,
        is_recurring_plan_sale=sale,
        is_recurring_plan_redemption=redeem,
        transaction_status="Completed",
    )


def _wire(stats: StatsResource, v2, wash_ids, genuine) -> None:
    stats._fetch_transactions_v2 = MagicMock(return_value=v2)
    stats._fetch_transactions_by_type = MagicMock(
        return_value=[SimpleNamespace(trans_id=t) for t in wash_ids]
    )
    stats._fetch_all_clock_entries = MagicMock(return_value=[])
    stats._client.transactions = MagicMock()
    stats._client.transactions.get = MagicMock(
        side_effect=lambda tid: SimpleNamespace(
            is_recurring_sale=tid in genuine, sales_device_name="POS1"
        )
    )


def _burbank_day():
    """3 paid retail washes, 4 sale-only sign-ups, each car redeemed after."""
    retail = [_v2(f"{n}:1", 15.0) for n in (1, 2, 3)]
    sales = [_v2(f"{n}:1", 10.0, sale=True) for n in (11, 12, 13, 14)]
    redemptions = [_v2(f"{n}:1", 10.0, redeem=True) for n in (21, 22, 23, 24)]
    members = [_v2(f"{n}:1", 0.0, redeem=True) for n in range(100, 170)]
    v2 = retail + sales + redemptions + members
    wash_ids = {t.trans_id for t in retail}
    genuine = {t.trans_id for t in sales}
    return v2, wash_ids, genuine


class TestSaleOnlySignups:
    def test_report_rate_capped(self) -> None:
        stats = _make_stats()
        _wire(stats, *_burbank_day())
        rpt = stats.report("2026-12-17", "2026-12-17", include_labor=False)

        assert rpt.new_memberships == 4
        # The wash breakdown itself is unchanged.
        assert rpt.washes.eligible_wash_count == 3
        assert rpt.conversion.eligible_washes == 7
        assert rpt.conversion.rate == pytest.approx(4 / 7)

    def test_conversion_rate_matches_report(self) -> None:
        stats = _make_stats()
        _wire(stats, *_burbank_day())
        conv = stats.conversion_rate("2026-12-17", "2026-12-17")
        rpt = stats.report("2026-12-17", "2026-12-17", include_labor=False)
        assert conv == rpt.conversion

    def test_signup_rung_with_wash_not_double_counted(self) -> None:
        stats = _make_stats()
        retail = [_v2("1:1", 15.0)]
        sale = [_v2("11:1", 25.0, sale=True)]  # membership + wash on one ticket
        _wire(stats, retail + sale, {"1:1", "11:1"}, {"11:1"})
        rpt = stats.report("2026-12-17", "2026-12-17", include_labor=False)

        assert rpt.conversion.eligible_washes == 2
        assert rpt.conversion.rate == pytest.approx(0.5)

    def test_all_signups_no_retail_is_100_percent(self) -> None:
        stats = _make_stats()
        sales = [_v2(f"{n}:1", 10.0, sale=True) for n in (11, 12)]
        _wire(stats, sales, set(), {"11:1", "12:1"})
        rpt = stats.report("2026-12-17", "2026-12-17", include_labor=False)
        assert rpt.conversion.rate == pytest.approx(1.0)

    def test_upgrade_without_wash_not_added(self) -> None:
        # A plan upgrade is not a new membership and must not inflate the
        # denominator.
        stats = _make_stats()
        retail = [_v2("1:1", 15.0)]
        upgrade = [_v2("11:1", 5.0, sale=True)]
        _wire(stats, retail + upgrade, {"1:1"}, set())
        rpt = stats.report("2026-12-17", "2026-12-17", include_labor=False)
        assert rpt.conversion.eligible_washes == 1
        assert rpt.conversion.rate == 0.0

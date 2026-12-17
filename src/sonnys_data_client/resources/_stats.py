"""Stats resource for business analytics."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sonnys_data_client._date_utils import build_date_chunks, parse_date_range
from sonnys_data_client._resources import BaseResource
from sonnys_data_client.types._employees import ClockEntry
from sonnys_data_client.types._recurring import RecurringStatusChange
from sonnys_data_client.types._stats import ConversionResult, CostPerCarResult, LaborCostResult, SalesResult, StatsReport, WashResult
from sonnys_data_client.types._transactions import (
    TransactionListItem,
    TransactionV2ListItem,
)

if TYPE_CHECKING:
    from sonnys_data_client._client import SonnysClient


# E-Comm (online) terminals across every site carry this marker in their
# ``salesDeviceName`` (e.g. "E-Comm 1", "MAIN E-Comm").  Used to optionally
# exclude online membership sales from conversion metrics.  Matched
# case-insensitively so casing variations are still recognized.
_ECOMM_DEVICE_MARKER = "e-comm"


def _is_ecomm_device(sales_device_name: str | None) -> bool:
    """Return ``True`` if a device name identifies an E-Comm terminal.

    Every site's E-Comm (online) terminal contains the ``"E-Comm"`` marker
    in its ``salesDeviceName``.  The match is case-insensitive.  A missing
    or empty device name is treated as *not* E-Comm.

    Args:
        sales_device_name: The ``salesDeviceName`` of a transaction (from
            the transaction detail / get-job-data payload), or ``None``.

    Returns:
        ``True`` when the name contains the E-Comm marker, else ``False``.
    """
    if not sales_device_name:
        return False
    return _ECOMM_DEVICE_MARKER in sales_device_name.casefold()


class StatsResource(BaseResource):
    """Access computed business analytics and KPIs.

    Unlike other resources that wrap REST endpoints directly,
    ``StatsResource`` computes analytics by fetching raw data and
    aggregating it locally.  Individual stat methods (total sales,
    total washes, conversion rate, etc.) will be added in Phases 21-25.

    All stat methods accept a date range and delegate to
    :meth:`_resolve_dates` for consistent parsing and validation.
    """

    def __init__(self, client: SonnysClient) -> None:
        super().__init__(client)

    def _resolve_dates(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> dict[str, int]:
        """Validate a date range and convert to Unix timestamp parameters.

        Delegates to :func:`~sonnys_data_client._date_utils.parse_date_range`
        for parsing and validation, then converts the resulting datetimes to
        integer Unix timestamps suitable for API query parameters.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A dict with ``startDate`` and ``endDate`` keys whose values are
            Unix timestamps (int), ready to pass as query parameters.

        Raises:
            ValueError: If *start* is after *end*, if the range exceeds
                31 days, or if a string cannot be parsed as a valid
                ISO-8601 date/datetime.
        """
        tz = self._client.site_timezone
        start_dt, end_dt = parse_date_range(start, end, tz=tz)
        # Cap end_dt at current time — the API rejects future timestamps
        # (timezone conversion can push end-of-day past midnight UTC)
        now = datetime.now(timezone.utc)
        if end_dt > now:
            end_dt = now
        # The API rejects date ranges exceeding 1 month
        if (end_dt - start_dt).days > 31:
            raise ValueError(
                f"Date range cannot exceed 31 days (got {(end_dt - start_dt).days} days). "
                "The Sonny's API requires startDate and endDate to be "
                "within 1 month of each other."
            )
        return {
            "startDate": int(start_dt.timestamp()),
            "endDate": int(end_dt.timestamp()),
        }

    def _fetch_transactions(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> list[TransactionListItem]:
        """Fetch all transactions within a date range.

        Delegates to :meth:`~sonnys_data_client.resources.Transactions.list`
        after converting the date range to Unix timestamp query parameters.

        Used by stat methods that need the full transaction list (e.g.
        total sales as the sum of transaction totals).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A list of :class:`TransactionListItem` instances for the range.
        """
        return self._client.transactions.list(**self._resolve_dates(start, end))

    def _fetch_transactions_by_type(
        self,
        start: str | datetime,
        end: str | datetime,
        item_type: str,
    ) -> list[TransactionListItem]:
        """Fetch all transactions of a specific type within a date range.

        Delegates to
        :meth:`~sonnys_data_client.resources.Transactions.list_by_type`
        after converting the date range to Unix timestamp query parameters.

        Used by stat methods that need type-filtered transactions (e.g.
        total washes, retail wash count).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.
            item_type: The transaction type to filter by (e.g. ``"wash"``,
                ``"recurring"``, ``"prepaid-wash"``).

        Returns:
            A list of :class:`TransactionListItem` instances matching the
            given type within the range.
        """
        return self._client.transactions.list_by_type(
            item_type, **self._resolve_dates(start, end)
        )

    def _fetch_transactions_v2(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> list[TransactionV2ListItem]:
        """Fetch all transactions using the enriched v2 endpoint.

        Delegates to
        :meth:`~sonnys_data_client.resources.Transactions.list_v2`
        after converting the date range to Unix timestamp query parameters.

        The v2 endpoint returns enriched records with
        ``is_recurring_plan_sale``, ``is_recurring_plan_redemption``, and
        ``transaction_status`` fields, enabling single-fetch efficiency for
        stat methods that need to classify transactions by multiple criteria
        (e.g. the full report method).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A list of :class:`TransactionV2ListItem` instances for the range.
        """
        return self._client.transactions.list_v2(**self._resolve_dates(start, end))

    def _fetch_recurring_status_changes(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> list[RecurringStatusChange]:
        """Fetch recurring account status change events within a date range.

        Delegates to
        :meth:`~sonnys_data_client.resources.RecurringAccounts.list_status_changes`
        after converting the date range to Unix timestamp query parameters.

        Each status change records a transition from ``old_status`` to
        ``new_status`` along with the date, employee, and site where the
        change occurred.  Used by stat methods that analyse membership
        activity (e.g. new memberships sold by filtering for activation
        transitions).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A list of :class:`RecurringStatusChange` instances for the range.
        """
        return self._client.recurring.list_status_changes(
            **self._resolve_dates(start, end)
        )

    def _fetch_all_clock_entries(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> list[ClockEntry]:
        """Bulk-fetch clock entries across all employees for a date range.

        Iterates every employee returned by ``employees.list()`` and
        fetches their clock entries in 14-day windows (the API's hard
        maximum per request).  All results are collected into a single
        flat list and optionally filtered to only the entries matching
        ``self._client.site_code``.

        **API cost:** 1 call (employee list) +
        N_employees x ceil(days / 14) calls (clock entries).

        Site-code filtering is applied locally after fetching, because
        the clock-entries endpoint does not support a site filter.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A flat list of :class:`ClockEntry` instances for the range.
        """
        # --- Resolve to YYYY-MM-DD strings (no timezone conversion) ---
        start_str = start.isoformat()[:10] if isinstance(start, datetime) else start
        if "T" in start_str:
            start_str = start_str.split("T")[0]
        end_str = end.isoformat()[:10] if isinstance(end, datetime) else end
        if "T" in end_str:
            end_str = end_str.split("T")[0]

        chunks = build_date_chunks(start_str, end_str)
        employees = self._client.employees.list()

        all_entries: list[ClockEntry] = []
        for emp in employees:
            for chunk_start, chunk_end in chunks:
                entries = self._client.employees.get_clock_entries(
                    emp.employee_id,
                    start_date=chunk_start,
                    end_date=chunk_end,
                )
                all_entries.extend(entries)

        # --- Filter by site_code locally ---
        site_code = self._client.site_code
        if site_code is not None:
            return [e for e in all_entries if e.site_code == site_code]
        return all_entries

    def _genuine_plan_sale_ids(
        self,
        v2_transactions: list[TransactionV2ListItem],
        *,
        exclude_ecomm: bool = False,
    ) -> set[str]:
        """Identify genuine new membership sales from v2 plan sale candidates.

        The v2 ``is_recurring_plan_sale`` flag includes both genuine new
        membership sales and plan upgrades/switches (e.g. Express → Clean).
        This method calls :meth:`~sonnys_data_client.resources.Transactions.get`
        on each candidate to check the v1 ``is_recurring_sale`` flag, which
        is ``True`` only for genuine new sales.

        When *exclude_ecomm* is ``True``, sales made on an E-Comm (online)
        terminal are dropped as well.  The terminal is identified from the
        detail record's ``sales_device_name`` (see :func:`_is_ecomm_device`),
        which is already fetched for every candidate — so the exclusion adds
        no additional API calls.

        Args:
            v2_transactions: The full v2 transaction list for the date range.
            exclude_ecomm: When ``True``, exclude sales whose
                ``sales_device_name`` identifies an E-Comm terminal.

        Returns:
            A set of ``trans_id`` values for genuine new membership sales
            (excluding plan upgrades/switches, and — when *exclude_ecomm*
            is set — E-Comm terminal sales).
        """
        genuine_ids: set[str] = set()
        for txn in v2_transactions:
            if not txn.is_recurring_plan_sale:
                continue
            detail = self._client.transactions.get(txn.trans_id)
            if not getattr(detail, "is_recurring_sale", False):
                continue
            if exclude_ecomm and _is_ecomm_device(
                getattr(detail, "sales_device_name", None)
            ):
                continue
            genuine_ids.add(txn.trans_id)
        return genuine_ids

    @staticmethod
    def _conversion(
        eligible_wash_count: int,
        sale_ids: set[str],
        wash_ids: set[str],
    ) -> ConversionResult:
        """Build the conversion KPI so that every counted sign-up is eligible.

        ``eligible_wash_count`` (paid retail washes + plan-sale washes) only
        holds a sign-up when the plan sale was rung on a ticket that also
        carries a wash.  Cashiers often ring the membership on its own
        ticket and send the car through on a separate member-redemption
        ticket; that redemption is a member wash, so the sign-up landed in
        the numerator but never the denominator, and a day with few paid
        retail washes could read well over 100 %.  Each counted sign-up
        whose sale ticket is not a wash is therefore added to the
        denominator.  A sign-up whose ticket *is* a wash is already in
        ``eligible_wash_count`` and is not counted twice, so the rate
        never exceeds 1.0.
        """
        eligible = eligible_wash_count + len(sale_ids - wash_ids)
        new_memberships = len(sale_ids)
        return ConversionResult(
            rate=new_memberships / eligible if eligible > 0 else 0.0,
            new_memberships=new_memberships,
            eligible_washes=eligible,
        )

    def retail_wash_count(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> int:
        """Count retail wash transactions for a date range.

        A retail wash is a ``type=wash`` transaction (v1) that is neither
        a recurring plan sale nor a recurring redemption (v2 flags).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            The number of retail wash transactions in the date range.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            count = client.stats.retail_wash_count("2026-01-01", "2026-01-31")
            print(f"Retail washes: {count}")
        """
        wash_ids = {
            t.trans_id
            for t in self._fetch_transactions_by_type(start, end, "wash")
        }
        return sum(
            1 for t in self._fetch_transactions_v2(start, end)
            if t.trans_id in wash_ids
            and not t.is_recurring_plan_sale
            and not t.is_recurring_plan_redemption
        )

    def new_memberships_sold(
        self,
        start: str | datetime,
        end: str | datetime,
        *,
        exclude_ecomm: bool = False,
    ) -> int:
        """Count new membership sales for a date range.

        Fetches enriched v2 transactions and identifies those flagged as
        ``is_recurring_plan_sale``, then verifies each via the v1 detail
        endpoint to exclude plan upgrades/switches.  Only transactions
        where the v1 ``is_recurring_sale`` flag is ``True`` are counted.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.
            exclude_ecomm: When ``True``, exclude memberships sold on an
                E-Comm (online) terminal — any sale whose
                ``salesDeviceName`` contains ``"E-Comm"``.  Defaults to
                ``False`` (online sales are counted).  Adds no extra API
                calls: the device name is read from the detail record
                already fetched to verify each sale.

        Returns:
            The number of genuine new membership sales in the date range.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            count = client.stats.new_memberships_sold("2026-01-01", "2026-01-31")
            print(f"New memberships sold: {count}")

            # Exclude online (E-Comm) sign-ups
            in_lane = client.stats.new_memberships_sold(
                "2026-01-01", "2026-01-31", exclude_ecomm=True
            )
        """
        transactions = self._fetch_transactions_v2(start, end)
        return len(
            self._genuine_plan_sale_ids(transactions, exclude_ecomm=exclude_ecomm)
        )

    def total_sales(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> SalesResult:
        """Compute revenue breakdown for a date range.

        Fetches all transactions via the enriched v2 endpoint and
        categorizes them into three buckets: recurring plan sales,
        recurring redemptions, and retail.  Returns a
        :class:`~sonnys_data_client.types.SalesResult` with per-bucket
        breakdowns.

        The ``total`` and ``count`` fields **exclude** membership
        redemptions (``is_recurring_plan_redemption=True``), since
        redemptions are $0-value usage events that do not generate
        revenue.  Redemption data is still available in the
        ``recurring_redemptions`` and ``recurring_redemptions_count``
        breakdown fields.

        .. note::

           The ``total`` may be slightly higher than the Sonny's Back
           Office *Transaction Total* due to customer overpayments.  The
           API includes overpaid amounts in transaction totals, while
           Back Office tracks them as a separate line item.  The typical
           difference is <1%.  Correcting for this would require
           fetching full transaction details for every transaction to
           compute the overpaid delta, which is not practical given the
           API rate limit.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A :class:`~sonnys_data_client.types.SalesResult` containing
            the grand total (excluding redemptions), transaction count,
            and per-category breakdowns.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            result = client.stats.total_sales("2026-01-01", "2026-01-31")
            print(f"Total: ${result.total:.2f}")
            print(f"Memberships: ${result.recurring_plan_sales:.2f}")
        """
        transactions = self._fetch_transactions_v2(start, end)

        recurring_plan_sales = 0.0
        recurring_plan_sales_count = 0
        recurring_redemptions = 0.0
        recurring_redemptions_count = 0
        retail = 0.0
        retail_count = 0

        for txn in transactions:
            if txn.is_recurring_plan_sale:
                recurring_plan_sales += txn.total
                recurring_plan_sales_count += 1
            elif txn.is_recurring_plan_redemption:
                recurring_redemptions += txn.total
                recurring_redemptions_count += 1
            else:
                retail += txn.total
                retail_count += 1

        total = recurring_plan_sales + retail
        count = recurring_plan_sales_count + retail_count

        return SalesResult(
            total=total,
            count=count,
            recurring_plan_sales=recurring_plan_sales,
            recurring_plan_sales_count=recurring_plan_sales_count,
            recurring_redemptions=recurring_redemptions,
            recurring_redemptions_count=recurring_redemptions_count,
            retail=retail,
            retail_count=retail_count,
        )

    def total_washes(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> WashResult:
        """Compute wash volume breakdown for a date range.

        Fetches v2 transactions (for membership flags), v1 ``type=wash``
        (to identify car washes), and v1 ``type=recurring`` (to identify
        recharges).  Classification priority: redemption > plan sale >
        wash.  Transactions matching none of these (e.g. recurring
        recharges, prepaid gift-card sales, prepaid membership sales)
        are excluded from the wash count, matching the BackOffice
        "Sales Overview V2 Report" Total Cars figure.

        ``eligible_wash_count`` is derived as
        ``total - member_wash_count - free_wash_count``.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A :class:`~sonnys_data_client.types.WashResult` containing the
            total wash count and per-category breakdowns.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            result = client.stats.total_washes("2026-01-01", "2026-01-31")
            print(f"Total washes: {result.total}")
            print(f"Retail: {result.retail_wash_count}")
            print(f"Member: {result.member_wash_count}")
            print(f"Eligible: {result.eligible_wash_count}")
            print(f"Free: {result.free_wash_count}")
        """
        wash_ids = {
            t.trans_id
            for t in self._fetch_transactions_by_type(start, end, "wash")
        }
        v2_transactions = self._fetch_transactions_v2(start, end)
        return self._classify_washes(v2_transactions, wash_ids)

    @staticmethod
    def _classify_washes(
        v2_transactions: list[TransactionV2ListItem],
        wash_ids: set[str],
    ) -> WashResult:
        """Classify a range's transactions into a :class:`WashResult`."""
        member_wash_count = 0
        retail_wash_count = 0
        free_wash_count = 0
        plan_sale_wash_count = 0

        for txn in v2_transactions:
            if txn.is_recurring_plan_redemption:
                member_wash_count += 1
            elif txn.is_recurring_plan_sale:
                if txn.trans_id in wash_ids:
                    plan_sale_wash_count += 1
            elif txn.trans_id in wash_ids:
                retail_wash_count += 1
                if txn.total == 0:
                    free_wash_count += 1
            # Anything else (recurring recharges, prepaid gift-card sales,
            # prepaid membership sales, etc.) is not a car wash.

        total = member_wash_count + retail_wash_count + plan_sale_wash_count
        eligible_wash_count = total - member_wash_count - free_wash_count

        return WashResult(
            total=total,
            retail_wash_count=retail_wash_count,
            member_wash_count=member_wash_count,
            eligible_wash_count=eligible_wash_count,
            free_wash_count=free_wash_count,
        )

    def conversion_rate(
        self,
        start: str | datetime,
        end: str | datetime,
        *,
        exclude_ecomm: bool = False,
    ) -> ConversionResult:
        """Compute the membership conversion rate for a date range.

        Measures how effectively a site converts eligible wash customers
        into membership sign-ups.  The rate is computed as
        ``new_memberships / eligible_washes``.

        Eligible washes are paid retail washes (``total > 0``), plan sale
        washes, and every counted sign-up whose sale ticket carries no
        wash (the car went through on a separate member-redemption
        ticket).  Each counted sign-up is thus in the denominator exactly
        once, so the rate is never above ``1.0``.  When there are zero
        eligible washes the rate is ``0.0`` (division-by-zero safe).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.
            exclude_ecomm: When ``True``, exclude E-Comm (online)
                membership sales from the numerator.  These are sign-ups
                whose ``salesDeviceName`` contains ``"E-Comm"`` — online
                purchases that are not the result of in-lane conversion.
                An excluded sign-up is also not added to the denominator,
                since it is not an in-lane customer.  Defaults to
                ``False``.  Adds no extra API calls.

        Returns:
            A :class:`~sonnys_data_client.types.ConversionResult` containing
            the conversion rate and component counts.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            result = client.stats.conversion_rate("2026-01-01", "2026-01-31")
            print(f"Conversion rate: {result.rate:.1%}")
            print(f"Memberships: {result.new_memberships}")
            print(f"Eligible washes: {result.eligible_washes}")

            # In-lane conversion only (exclude online sign-ups)
            in_lane = client.stats.conversion_rate(
                "2026-01-01", "2026-01-31", exclude_ecomm=True
            )
        """
        wash_ids = {
            t.trans_id
            for t in self._fetch_transactions_by_type(start, end, "wash")
        }
        v2_transactions = self._fetch_transactions_v2(start, end)
        washes = self._classify_washes(v2_transactions, wash_ids)
        genuine_ids = self._genuine_plan_sale_ids(
            v2_transactions, exclude_ecomm=exclude_ecomm
        )
        return self._conversion(washes.eligible_wash_count, genuine_ids, wash_ids)

    def total_labor_cost(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> LaborCostResult:
        """Compute labor cost breakdown for a date range.

        Fetches all clock entries via
        :meth:`_fetch_all_clock_entries` and aggregates regular and
        overtime costs in a single pass.  Each entry's cost is computed
        as ``rate * hours`` for the corresponding pay type.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A :class:`~sonnys_data_client.types.LaborCostResult` containing
            the total cost, regular/overtime breakdowns, hours, and entry
            count.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            result = client.stats.total_labor_cost("2026-01-01", "2026-01-31")
            print(f"Total: ${result.total_cost:.2f}")
            print(f"Regular: ${result.regular_cost:.2f} ({result.regular_hours:.1f}h)")
            print(f"Overtime: ${result.overtime_cost:.2f} ({result.overtime_hours:.1f}h)")
        """
        entries = self._fetch_all_clock_entries(start, end)

        regular_cost = 0.0
        overtime_cost = 0.0
        regular_hours = 0.0
        overtime_hours = 0.0

        for entry in entries:
            regular_cost += entry.regular_rate * entry.regular_hours
            overtime_cost += entry.overtime_rate * entry.overtime_hours
            regular_hours += entry.regular_hours
            overtime_hours += entry.overtime_hours

        total_cost = regular_cost + overtime_cost
        total_hours = regular_hours + overtime_hours

        return LaborCostResult(
            total_cost=total_cost,
            regular_cost=regular_cost,
            overtime_cost=overtime_cost,
            regular_hours=regular_hours,
            overtime_hours=overtime_hours,
            total_hours=total_hours,
            entry_count=len(entries),
        )

    def cost_per_car(
        self,
        start: str | datetime,
        end: str | datetime,
    ) -> CostPerCarResult:
        """Compute labor cost per car for a date range.

        Divides total labor cost by total wash volume to measure labor
        efficiency.  A value of ``4.25`` means the site spent $4.25 in
        labor for each car washed.  When there are zero washes the
        result is ``0.0`` (division-by-zero safe).

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.

        Returns:
            A :class:`~sonnys_data_client.types.CostPerCarResult` containing
            the cost per car, total labor cost, and total wash count.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            result = client.stats.cost_per_car("2026-01-01", "2026-01-31")
            print(f"Cost per car: ${result.cost_per_car:.2f}")
            print(f"Labor cost: ${result.total_labor_cost:.2f}")
            print(f"Total washes: {result.total_washes}")
        """
        labor = self.total_labor_cost(start, end)
        washes = self.total_washes(start, end)
        cpc = labor.total_cost / washes.total if washes.total > 0 else 0.0
        return CostPerCarResult(
            cost_per_car=cpc,
            total_labor_cost=labor.total_cost,
            total_washes=washes.total,
        )

    def report(
        self,
        start: str | datetime,
        end: str | datetime,
        *,
        exclude_ecomm: bool = False,
        include_labor: bool = True,
    ) -> StatsReport:
        """Compute all KPIs for a date range in a single call.

        Fetches v2 transactions, v1 ``type=wash``, clock entries for
        all employees, and verifies each plan sale candidate via
        ``get()`` to exclude plan upgrades/switches.  Makes
        **3 bulk API calls** (2 transaction + 1 employee list) plus
        **N_employees x ceil(days/14) clock-entry calls** and
        **~N detail calls** (one per v2 plan sale candidate, typically
        ~15/day), then computes every KPI locally.

        The ``sales.total`` field **excludes** membership redemptions
        to align with the Sonny's Back Office *Transaction Total*.  See
        :meth:`total_sales` for details.

        Args:
            start: Range start as an ISO-8601 string (e.g. ``"2026-01-01"``)
                or :class:`~datetime.datetime`.
            end: Range end as an ISO-8601 string or
                :class:`~datetime.datetime`.
            exclude_ecomm: When ``True``, exclude E-Comm (online)
                membership sales from ``new_memberships`` and the
                ``conversion`` KPI (any sign-up whose ``salesDeviceName``
                contains ``"E-Comm"``).  The ``sales`` and ``washes``
                breakdowns are unaffected.  Defaults to ``False``.  Adds
                no extra API calls.
            include_labor: When ``False``, skip the clock-entry fetch and
                return ``labor``/``cost_per_car`` as ``None``.  This removes
                the ``1 + N_employees x ceil(days/14)`` clock-entry requests
                and nothing else: the 2 bulk transaction calls and the
                per-candidate ``transactions.get()`` detail calls described
                above still happen, because sales, washes and conversion
                need them.  For a single business date at a 40-employee
                site with the typical ~15 plan-sale candidates, that is
                roughly 58 requests down to 17.  Use it when labor is
                sourced elsewhere (for example the Back Office "Gross Daily
                Labor Costs" report).  Defaults to ``True``.

        Returns:
            A :class:`~sonnys_data_client.types.StatsReport` containing
            ``sales``, ``washes``, ``new_memberships``, ``conversion``,
            ``labor``, ``cost_per_car``, ``period_start``, and
            ``period_end``.  ``labor`` and ``cost_per_car`` are ``None``
            when ``include_labor=False``.

        Raises:
            ValueError: If *start* is after *end*, or if a string cannot
                be parsed as a valid ISO-8601 date/datetime.

        Example::

            rpt = client.stats.report("2026-01-01", "2026-01-31")
            print(f"Revenue: ${rpt.sales.total:.2f}")
            print(f"Washes: {rpt.washes.total}")
            print(f"New members: {rpt.new_memberships}")
            print(f"Conversion: {rpt.conversion.rate:.1%}")
            print(f"Labor cost: ${rpt.labor.total_cost:.2f}")
            print(f"Cost per car: ${rpt.cost_per_car.cost_per_car:.2f}")

        Example (labor sourced elsewhere)::

            rpt = client.stats.report(
                "2026-01-01", "2026-01-31", include_labor=False
            )
            print(f"Washes: {rpt.washes.total}")
            assert rpt.labor is None
        """
        # --- 1. Fetch data (2 bulk transaction calls + ~N get() calls) ---
        v2_transactions = self._fetch_transactions_v2(start, end)
        wash_ids = {
            t.trans_id
            for t in self._fetch_transactions_by_type(start, end, "wash")
        }
        # Verify plan sales via v1 get() to exclude upgrades/switches
        # (and, when requested, E-Comm online sign-ups).
        genuine_sale_ids = self._genuine_plan_sale_ids(
            v2_transactions, exclude_ecomm=exclude_ecomm
        )
        # Fetch clock entries for labor cost computation. This is the largest
        # single component of the report's cost -- N_employees x ceil(days/14)
        # calls -- so a caller that sources labor elsewhere can skip it. Note
        # this is the only thing include_labor skips: the bulk transaction
        # fetches above and the per-candidate detail calls in
        # _genuine_plan_sale_ids are needed for sales/washes/conversion and
        # still happen.
        entries = self._fetch_all_clock_entries(start, end) if include_labor else []

        # --- 2. Single-pass classification ---
        recurring_plan_sales = 0.0
        recurring_plan_sales_count = 0
        recurring_redemptions = 0.0
        recurring_redemptions_count = 0
        retail = 0.0
        retail_count = 0
        retail_wash_count = 0
        free_wash_count = 0
        plan_sale_wash_count = 0

        for txn in v2_transactions:
            if txn.is_recurring_plan_sale:
                recurring_plan_sales += txn.total
                recurring_plan_sales_count += 1
                if txn.trans_id in wash_ids:
                    plan_sale_wash_count += 1
            elif txn.is_recurring_plan_redemption:
                recurring_redemptions += txn.total
                recurring_redemptions_count += 1
            else:
                retail += txn.total
                retail_count += 1
                if txn.trans_id in wash_ids:
                    retail_wash_count += 1
                    if txn.total == 0:
                        free_wash_count += 1
                # Anything else (recurring recharges, prepaid gift-card sales,
                # prepaid membership sales, etc.) is not a car wash.

        sales_total = recurring_plan_sales + retail
        sales_count = recurring_plan_sales_count + retail_count

        # --- 3. SalesResult ---
        sales = SalesResult(
            total=sales_total,
            count=sales_count,
            recurring_plan_sales=recurring_plan_sales,
            recurring_plan_sales_count=recurring_plan_sales_count,
            recurring_redemptions=recurring_redemptions,
            recurring_redemptions_count=recurring_redemptions_count,
            retail=retail,
            retail_count=retail_count,
        )

        # --- 4. WashResult ---
        member_wash_count = recurring_redemptions_count
        new_memberships = len(genuine_sale_ids)
        total_washes = member_wash_count + retail_wash_count + plan_sale_wash_count
        # Eligible = total minus member washes minus free washes
        eligible_wash_count = total_washes - member_wash_count - free_wash_count
        washes = WashResult(
            total=total_washes,
            retail_wash_count=retail_wash_count,
            member_wash_count=member_wash_count,
            eligible_wash_count=eligible_wash_count,
            free_wash_count=free_wash_count,
        )

        # --- 5. ConversionResult ---
        # Its eligible_washes also holds sign-ups rung without a wash on the
        # sale ticket, so it can exceed washes.eligible_wash_count.
        conversion = self._conversion(eligible_wash_count, genuine_sale_ids, wash_ids)

        # --- 6. LaborCostResult (single-pass over clock entries) ---
        # Left as None when labor was skipped, rather than a zeroed result: a
        # caller reading $0 of labor as though it were real would silently
        # corrupt any cost-per-car it derived.
        labor: LaborCostResult | None = None
        cpc: CostPerCarResult | None = None

        if include_labor:
            regular_cost = overtime_cost = regular_hours = overtime_hours = 0.0
            for entry in entries:
                regular_cost += entry.regular_rate * entry.regular_hours
                overtime_cost += entry.overtime_rate * entry.overtime_hours
                regular_hours += entry.regular_hours
                overtime_hours += entry.overtime_hours
            labor_total_cost = regular_cost + overtime_cost
            labor_total_hours = regular_hours + overtime_hours

            labor = LaborCostResult(
                total_cost=labor_total_cost,
                regular_cost=regular_cost,
                overtime_cost=overtime_cost,
                regular_hours=regular_hours,
                overtime_hours=overtime_hours,
                total_hours=labor_total_hours,
                entry_count=len(entries),
            )

            # --- 7. CostPerCarResult ---
            cpc_value = labor_total_cost / total_washes if total_washes > 0 else 0.0
            cpc = CostPerCarResult(
                cost_per_car=cpc_value,
                total_labor_cost=labor_total_cost,
                total_washes=total_washes,
            )

        # --- 8. Resolve period dates from original inputs ---
        period_start = start if isinstance(start, str) else start.date().isoformat()
        period_end = end if isinstance(end, str) else end.date().isoformat()
        if "T" in period_start:
            period_start = period_start.split("T")[0]
        if "T" in period_end:
            period_end = period_end.split("T")[0]

        # --- 9. Return unified report ---
        return StatsReport(
            sales=sales,
            washes=washes,
            new_memberships=new_memberships,
            conversion=conversion,
            labor=labor,
            cost_per_car=cpc,
            period_start=period_start,
            period_end=period_end,
        )

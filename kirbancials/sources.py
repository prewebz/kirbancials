"""Expense and income source registry.

Add a card by appending one ExpenseSource. Accounts listed here are owned by
that source. Any other Account value found in the data still becomes its own
profit-and-loss row.

Add a cash-income row by appending one IncomeSource. Deposits come from
FINANCE_INCOME_CSV, matched on Source. A Source id that is not listed here
still becomes its own row, labeled with that raw id.

Amortization-schedule loans are not listed in EXPENSE_SOURCES. Each Loan ID
in FINANCE_LOAN_SCHEDULE_CSV becomes one ExpenseSource at runtime, with
data_type "schedule", via scheduled_loan_source. When that variable is
missing or blank, no schedule source is added.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExpenseSource:
    id: str
    name: str
    data_type: str  # "transactions", "statements", "loan", or "schedule"
    accounts: tuple[str, ...]
    apr: float | None = None


@dataclass(frozen=True)
class IncomeSource:
    """One cash-income source on the profit and loss page.

    `id` matches the Source column in FINANCE_INCOME_CSV. `frequency` is a
    short label shown beside the name, such as Monthly or Quarterly.
    """

    id: str
    name: str
    frequency: str
    # When True, expected next-month income uses this source only if a payment
    # has already posted in the current calendar month.
    expect_only_if_paid_this_month: bool = False


EXPENSE_SOURCES: tuple[ExpenseSource, ...] = (
    ExpenseSource(
        id="citi",
        name="Citibank - 7690",
        data_type="transactions",
        accounts=("Citi AAdvantage card ending 7690",),
    ),
    ExpenseSource(
        id="citi_platinum",
        name="Citibank Platinum - 3590",
        data_type="transactions",
        accounts=("Citi AAdvantage Platinum card ending 3590",),
    ),
    ExpenseSource(
        id="bofa",
        name="Bank of America - 5225",
        data_type="transactions",
        accounts=("Bank of America card ending 5225",),
    ),
    ExpenseSource(
        id="bofa_pw_corp_2238",
        name="Premium Web Corp - 2238",
        data_type="transactions",
        accounts=("Premium Web Corp card ending 2238",),
    ),
    ExpenseSource(
        id="bofa_pw_8330",
        name="Premium Web - 8330",
        data_type="transactions",
        accounts=("Premium Web card ending 8330",),
    ),
    ExpenseSource(
        id="bofa_vwh_6484",
        name="VWH - 6484",
        data_type="transactions",
        accounts=("VWH card ending 6484",),
    ),
    ExpenseSource(
        id="bofa_seinom_6315",
        name="Seinom LLC WD - 6315",
        data_type="transactions",
        accounts=("Seinom LLC WD card ending 6315",),
    ),
    ExpenseSource(
        id="capital_one",
        name="Capital One - 2391",
        data_type="transactions",
        accounts=("Capital One card ending 2391",),
    ),
    ExpenseSource(
        id="amex_gold",
        name="Amex Business Gold - 2003",
        data_type="transactions",
        accounts=("Amex Business Gold card ending 2003",),
    ),
    ExpenseSource(
        id="morgan_stanley",
        name="Morgan Stanley - 3008",
        data_type="transactions",
        accounts=("Morgan Stanley card ending 3008",),
    ),
    ExpenseSource(
        id="amex_bonvoy_1004",
        name="Marriott Bonvoy - 1004",
        data_type="transactions",
        accounts=("Marriott Bonvoy Amex card ending 1004",),
    ),
    ExpenseSource(
        id="amex_bonvoy_biz_2009",
        name="Bonvoy Business - 2009",
        data_type="transactions",
        accounts=("Bonvoy Business Amex card ending 2009",),
    ),
    ExpenseSource(
        id="nordstrom",
        name="Nordstrom - 5488",
        data_type="statements",
        accounts=("Nordstrom card ending 5488",),
    ),
    ExpenseSource(
        id="wf_auto_7635",
        name="Wells Fargo Auto - 7635",
        data_type="loan",
        accounts=("Wells Fargo Auto Loan ending 7635",),
        apr=7.49,
    ),
    ExpenseSource(
        id="wf_auto_8492",
        name="Wells Fargo Auto - 8492",
        data_type="loan",
        accounts=("Wells Fargo Auto Loan ending 8492",),
        apr=4.90,
    ),
    ExpenseSource(
        id="truist_auto_1001",
        name="Truist Auto - 1001",
        data_type="loan",
        accounts=("Truist Auto Loan ending 1001",),
        apr=7.56,
    ),
    ExpenseSource(
        id="jeep_0001",
        name="Stellantis Jeep - 0001",
        data_type="loan",
        accounts=("Stellantis Jeep Loan ending 0001",),
        apr=5.99,
    ),
    # Variable rate: WSJ Prime 7.00% (effective 2026-09-17) + 1.50%. Update apr when prime changes.
    ExpenseSource(
        id="ks_statebank_805_loc_1279",
        name="KS StateBank 805 LOC - 1279 (Prime + 1.5%)",
        data_type="loan",
        accounts=("KS StateBank 805 LOC - 1279 (Prime + 1.5%)",),
        apr=8.50,
    ),
    ExpenseSource(
        id="morpho_loan",
        name="Morpho - Loan (4.5%, BTC-backed)",
        data_type="loan",
        accounts=("Morpho - Loan (4.5%, BTC-backed)",),
        apr=4.50,
    ),
)

INCOME_SOURCES: tuple[IncomeSource, ...] = (
    IncomeSource(
        id="chipotle_nnn",
        name="Chipotle NNN",
        frequency="Monthly",
    ),
    IncomeSource(
        id="waterleaf_pem",
        name="Waterleaf Apts (PEM Residential)",
        frequency="Quarterly",
    ),
    IncomeSource(
        id="mf3distro",
        name="MF3Distro",
        frequency="Irregular",
    ),
    IncomeSource(
        id="nexus_ffb_loan",
        name="Nexus Academy - FFB loan cover",
        frequency="Monthly",
        expect_only_if_paid_this_month=True,
    ),
    IncomeSource(
        id="nexus_distributions",
        name="Nexus Academy - Profit distributions",
        frequency="Irregular",
    ),
    IncomeSource(
        id="nexus_wc_loan",
        name="Nexus Academy - Working capital loan repayment",
        frequency="Irregular",
    ),
    IncomeSource(
        id="vwh_kline",
        name="VWH rents",
        frequency="Monthly",
    ),
    IncomeSource(
        id="LBSF Interest",
        name="LBSF Interest",
        frequency="Monthly",
    ),
    IncomeSource(
        id="LBSF Principal (LTCG)",
        name="LBSF Principal (LTCG)",
        frequency="Monthly",
    ),
)

UNMAPPED_PREFIX = "account:"
SCHEDULE_SOURCE_PREFIX = "schedule:"


def expense_source_by_id(source_id: str) -> ExpenseSource | None:
    for source in EXPENSE_SOURCES:
        if source.id == source_id:
            return source
    return None


def income_source_by_id(source_id: str) -> IncomeSource | None:
    for source in INCOME_SOURCES:
        if source.id == source_id:
            return source
    return None


def expense_source_for_account(account: str) -> ExpenseSource | None:
    for source in EXPENSE_SOURCES:
        if account in source.accounts:
            return source
    return None


def loan_accounts() -> set[str]:
    names: set[str] = set()
    for source in EXPENSE_SOURCES:
        if source.data_type == "loan":
            names.update(source.accounts)
    return names


def mapped_accounts() -> set[str]:
    names: set[str] = set()
    for source in EXPENSE_SOURCES:
        names.update(source.accounts)
    return names


def unmapped_source_id(account: str) -> str:
    return f"{UNMAPPED_PREFIX}{account}"


def account_from_unmapped_id(source_id: str) -> str | None:
    if not source_id.startswith(UNMAPPED_PREFIX):
        return None
    account = source_id[len(UNMAPPED_PREFIX) :]
    return account or None


def schedule_source_id(loan_id: str) -> str:
    return f"{SCHEDULE_SOURCE_PREFIX}{loan_id}"


def loan_id_from_schedule_source(source_id: str) -> str | None:
    if not source_id.startswith(SCHEDULE_SOURCE_PREFIX):
        return None
    loan_id = source_id[len(SCHEDULE_SOURCE_PREFIX) :]
    return loan_id or None


def scheduled_loan_source(loan_id: str, lender: str, loan_name: str, rate: float) -> ExpenseSource:
    """One fixed schedule loan. The display name is `Lender - Loan Name`.

    The rate suffix `(5.9% sched.)` is added when the row is labeled. The
    loan is not part of EXPENSE_SOURCES, because the schedule arrives at
    runtime and must be absent when the environment variable is unset.
    """
    return ExpenseSource(
        id=schedule_source_id(loan_id),
        name=f"{lender} - {loan_name}",
        data_type="schedule",
        accounts=(),
        apr=rate,
    )

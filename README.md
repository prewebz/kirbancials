# Kirbancials

Personal finance dashboard for credit card statement summaries and other expenses. It is a [Streamlit](https://streamlit.io/) app meant to run as a free Python web service on [Render](https://render.com/).

After login the landing page is **Profit & Loss**, the overview. **Alerts** is the next page in the sidebar. **Balance Sheet** follows Alerts. **Vehicles** follows Balance Sheet. **Bills** follows Vehicles. **CF Planning** follows Bills. **CF Analysis** follows CF Planning. **Recurring** follows CF Analysis. **VWH P&L** follows Recurring. **JD** follows VWH P&L. Profit & Loss totals cash income and expenses for a period you pick. Each expense name links to that source, and each income total links to that income source. **Daily spending** and **Monthly statements** stay available from the sidebar.

Expense sources are registered in `kirbancials/sources.py`. Citibank - 7690 reads transactions for `Citi AAdvantage card ending 7690`. Nordstrom reads statement months for `Nordstrom card ending 5488`. Any other Account in the data is still listed under its own name. See [Adding sources](#adding-sources).

Real statements, transactions, and income deposits never belong in git. The repository includes only fake round numbers under `sample_data/` for local development. Income tests use fake CSV text in the test file, not a data file.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export APP_PASSWORD='choose-a-password'
export AUTH_COOKIE_SECRET='choose-a-long-random-secret'
streamlit run app.py
```

Open the URL Streamlit prints and log in with that password. **Refresh data** is at the top of the sidebar, and a smaller **Refresh** is in the page header. Both clear Streamlit's `st.cache_data` and `st.cache_resource` caches, read the env vars and files again, and rerun. You stay logged in. The `Last refreshed:` caption uses America/Phoenix.

A browser reload keeps the login for 30 days. The `kirbancials_auth` cookie is an HMAC-SHA256 token, not the password. The signing key comes from `APP_PASSWORD` and `AUTH_COOKIE_SECRET`, and the signed payload includes the expiry time. On load the app reads `st.context.cookies` and skips the password when the token is valid. Changing either value makes old cookies fail. **Log out** clears the cookie.

The cookie is `SameSite=Lax`. It is `Secure` on HTTPS, which is how Render serves the app. Local HTTP omits `Secure` so the browser will store the cookie. It is not `HttpOnly`: the password check runs in the Streamlit session, and a page script cannot set `HttpOnly`. If `AUTH_COOKIE_SECRET` is unset, login still lasts until the tab session ends, and the sidebar says remembered login is off.

If `APP_PASSWORD` is unset, the app shows an error and stops. It does not render balances, charts, or tables until the password matches. The comparison uses `hmac.compare_digest`. There is no separate password for Balance Sheet, Bills, Alerts, or any other page.

With no data configured, the app loads the bundled samples and shows a banner that the numbers are fake.

## Data sources

### Statements

On each run the app picks the first source that exists:

1. `FINANCE_DATA_CSV` — the raw CSV text in an environment variable.
2. `/etc/secrets/statement_summary_combined.csv` — a Render secret file.
3. `FINANCE_DATA_PATH` — path to a CSV on the machine running the app. Useful locally. Render's disk is ephemeral, so this is not how production data should be stored.
4. `sample_data/example_statements.csv` — fake sample. A banner says so.

The statement CSV upload on the Monthly statements page replaces that choice for the current session only. The file is not written to disk and is not committed.

`.gitignore` ignores `*.csv` except `sample_data/`, plus `*.xlsx`, `*.xls`, `*.gz`, `.streamlit/secrets.toml`, and `data/`.

### Card transactions

An outside job syncs Plaid transactions once a day. The app reads the first source that exists:

1. `FINANCE_TRANSACTIONS_CSV_GZ` — base64 of gzip-compressed CSV text. Use this when the plain CSV is too large for an environment variable.
2. `FINANCE_TRANSACTIONS_CSV` — the raw CSV text.
3. `/etc/secrets/transactions.csv` — a Render secret file named `transactions.csv`.
4. `sample_data/transactions.csv` — fake sample. A banner says so.

If none of those exist, the Daily spending tab says `No transaction data yet`.

Amount sign: positive is a charge, negative is a payment, refund, or credit. Rows are deduped on `Transaction ID`. When a pending row and a posted row share an ID, the posted row is kept.

| Column | Role |
| --- | --- |
| Transaction ID | Stable id from the sync. Used for dedupe. |
| Date | `YYYY-MM-DD`. |
| Account | Card name. Blank becomes `Nordstrom card ending 5488`. |
| Merchant | Merchant name. |
| Description | Stored, not shown in the table. |
| Amount | Positive charge or negative payment/credit. |
| Pending | `true` or `false`. |
| Category | Category label. |

### JD cards

JD tracks one person's cards, a store card, and ATM withdrawals. The app reads `FINANCE_JD_CARDS_CSV` (plain CSV text) or `FINANCE_JD_CARDS_CSV_GZ` (base64 of gzip-compressed CSV; `_GZ` wins when both are set), then `/etc/secrets/jd_cards.csv`, then `sample_data/jd_cards.csv`. Columns, in order: Transaction ID, Date, Card, Kind, Merchant, Description, Amount, Pending, Category, Source. Date is `YYYY-MM-DD` in America/Phoenix. Kind is Charge, Credit, Payment, or ATM. Amount uses the Plaid sign: positive is money out for a charge or an ATM withdrawal, and negative is a credit or a payment. Net spend is charges plus ATM plus credits. Payments are not spend. A card labeled `Citi 7690` is split on the By card table into Airlines and Other. Airlines means a travel category such as `Travel:Airlines`, `Airlines`, or `Airfare`, or a merchant or description that names a common airline. Airline credits reduce that total. Do not commit the CSV. On Render, set the variable on the service **Environment** page.

### CF Planning

CF Planning is the sidebar page after Bills. It is a forward plan of income, bills, and one-off costs, and how far a shortfall would draw on other assets. The page opens with **This month**: usual income, then each bill on its due date, and the cash left. That month defaults to today in America/Phoenix, and the month menu can show any other month in the plan. The 12-month and 24-month plan stays below it, starting at `plan_start`. Logging in once covers it.

The app reads the first source that exists:

1. `FINANCE_CF_PLAN_CSV_GZ` — base64 of gzip-compressed text. This wins when both variables are set. Keep the base64 text under 60 KB.
2. `FINANCE_CF_PLAN_CSV` — the same text, plain.
3. `/etc/secrets/cf_plan.csv` — a Render secret file.
4. `sample_data/cf_plan.csv` — fake sample. A banner says so.

If none of those exist, the page says `No CF Planning data is configured. Set FINANCE_CF_PLAN_CSV_GZ to load this page.` Do not commit the live file. On Render, set the variable on the service **Environment** page. Leave both unset and the page uses the fake sample.

The file is several CSV tables. Each table starts with a marker row `CF_PLAN_TABLE,<name>`, then a header row, then data rows. The tables are `months`, `income_sources`, `due_items`, `fixed_bills`, `cards`, `actuals`, and `meta`. `months` and `meta` are required. The others may be empty. `income_sources` and `fixed_bills` are optional. When they are missing, This month still loads.

`months` has one row per calendar month. `Month` is `YYYY-MM`. The monthly table shows Expected income, Recurring / other, One-off, Card payment, Net, and Cumulative. It does not show a BS drain column. Peak balance-sheet drain and the chart shading still read `bs_drain_*`. The page does not rebuild those rows from bank transactions. Include `income`, `income_excl_lbsf`, `exp_card_everyday`, `exp_cards_full`, `exp_cards_min`, `exp_cards_deferred`, `exp_one_off`, `exp_other`, `exp_other_excl_lbsf`, `exp_loc_interest`, `exp_loc_interest_excl_lbsf`, `expenses_full`, `expenses_min`, `net_full`, `net_min`, `net_full_excl_lbsf`, `net_min_excl_lbsf`, and the matching `cumulative_*` and `bs_drain_*` columns. `exp_checking_unobserved` may stay `0` until checking-paid bills (HOA, utilities, and similar) are known. When `meta` has `checking_gap`, that caption is shown.

`income_sources` header: `Month,Source,Amount`. `Month` is `YYYY-MM`. Optional column: `Date` (`YYYY-MM-DD`), the day that income lands. This month starts with Cura plus Chipotle. PEM is added in January, April, July, and October, the month after each quarter. A Source that contains `pem`, such as `PEM` or `PEM Fund I`, is labeled `PEM` and listed after Chipotle. A PEM amount of 0 adds nothing. Cura is the note payment (on the dashboard this is the LBSF note, the amount that lands in the KS account). Label that row `Cura`. A row named for the note, such as `LBSF Principal` or `Harbor Note`, is shown as Cura and included. `LBSF Interest` is not Cura. Chipotle is the Chipotle row. Do not put VWH in place of Cura. VWH and any other source name are not added to this starting income. When the table is missing, or the month has no rows, Cura is `lbsf_receipt` when that column exists, and `income_excl_lbsf` is shown as the rest of the usual income.

`due_items` header: `Date,Description,Amount,Category,Status,Notes`. A `$0` row stays on the list. The page does not save edits. Send a new due item and the CSV is updated separately. One-off rows in the selected month are bills on This month.

`fixed_bills` uses the same header as `due_items`. These are the dated fixed bills: checking-paid bills, tuition, loan payments, line-of-credit interest, and similar. When a month has any row here, those rows replace the recurring, checking, and interest lumps for that month. Put every fixed bill for the month in the table, including a `$0` checking row when that amount is not known yet. One-off items stay in `due_items`. Card payments stay in `cards`. When the month has no `fixed_bills` rows, This month still lists every `due_items` row on its own date, including checking-paid rows whose Category is `Fixed expenses (9554)`. It does not add `exp_checking_unobserved` again when those rows are already in the month. Recurring bills that are not in `due_items` (auto loans, the First Fidelity loan, and scheduled tuition) stay one line from `exp_recurring`, or from `exp_other` minus interest, checking, and the note paydown when `exp_recurring` is absent. Line-of-credit interest stays one line from `exp_loc_interest`. Those lumps are counted on the 1st and the note says the due date is not on file. Checking uses `exp_checking_unobserved` on the 1st only when the month has no `Fixed expenses (9554)` rows. The note receipt is Cura and stays in the starting income. The principal paydown is not one of the lumps.

This month lists those fixed bills, the one-off due items, and the card payments for the month, soonest due date first. A line-of-credit principal paydown stays on the list when that payment is in `due_items` for the month. It is marked Note and is not subtracted. Cash left starts at Cura plus Chipotle, plus PEM in January, April, July, and October, and drops after each unpaid bill. A row with status `Paid` stays on the list and does not change the cash left. A `$0` row stays on the list. Card amounts are the statement (`FullPayAmount`, or `exp_cards_full` when no card has a due date in that month). A card with no statement stays on the list and does not change the cash left. A card whose due date is before the current month stays on this month's list, with its original due date. Later months do not repeat it. The shortfall or surplus is starting income minus the bills that still count. The page does not rank which bill to pay. The Include LBSF note switch and the card minimum switch apply to the 12-month and 24-month plan, not to This month. That longer plan still sets the note aside for the line of credit.

`cards` header: `Card,DueDate,StatementBalance,MinimumDue,FullPayAmount,MinimumPayAmount,StatementSource,MinSource,Notes`. A missing statement or minimum stays on the list.

`actuals` header: `Month,Income,Expenses,Net,PlanIncome,PlanExpenses,PlanNet,FrozenOn,Scenario`. It may be empty. A month that is present is plan versus actual. The plan freezes on the 1st (`FrozenOn` and `meta.frozen_on`). A later due item does not rewrite a frozen month.

`meta` is `Key,Value`. Keys include `as_of`, `timezone`, `plan_start`, `plan_end`, `frozen_on`, `default_scenario`, `everyday_card_spend`, `card_rule`, and `lbsf_rule`.

Include LBSF note is on by default. Those columns keep the earmarked receipt and the matching principal paydown. Off uses the `*_excl_lbsf` columns: both the receipt and the paydown are left out, and line-of-credit interest stays at the starting level. The receipt does not cover living or operating shortfalls. The only cash benefit is lower interest over time. Pay card statements in full is the default and uses the `*_full` columns. Pay card minimums only uses the `*_min` columns. That lowers cash out in the current month. The difference, `exp_cards_deferred`, is still owed. It is not a 12-month saving, and interest on the unpaid balance is not modeled. Everyday card spend is not added on top of the current month's statement. Later months use that run-rate as the next statement, paid in full under both choices.

`CF_SAMPLE_TODAY=YYYY-MM-DD` is read only when the bundled sample is the source. It pins the this-month marker and the This month default for a test or a screenshot. Every other source uses the America/Phoenix clock.

### CF Analysis

CF Analysis is the sidebar page after CF Planning. The address stays `/cf2`. It is a month-over-month burn view: personal versus business, and fixed versus variable versus one-offs. Core burn is fixed plus variable. One-offs stay out of that total. Logging in once covers it.

The app reads the first source that exists:

1. `FINANCE_CF2_CSV_GZ` — base64 of gzip-compressed text. This wins when both variables are set. Keep the base64 text under 60 KB.
2. `FINANCE_CF2_CSV` — the same text, plain.
3. `/etc/secrets/cf2.csv` — a Render secret file.
4. `sample_data/cf2.csv` — synthetic sample. A banner says so.

If none of those exist, the page says `No CF2 data is configured. Set FINANCE_CF2_CSV_GZ to load this page.` Do not commit the live file. On Render, set the variable on the service **Environment** page. Leave both unset and the page uses the synthetic sample.

The file is several CSV tables. Each table starts with a marker row `CF2_TABLE,<name>`, then a header row, then data rows. The tables are `meta`, `month_status`, `mom_summary`, `category_mom`, `top_movers`, `recurring_audit`, `oneoffs_log`, and `checking_summary`. `meta`, `month_status`, and `mom_summary` are required. The others may be empty.

`month_status` is `month,status,note`. Status is `complete`, `low_coverage`, or `partial_mtd`. Only complete months enter the trailing average and closed-month comparisons. A low-coverage month is understated because the feed history is partial. A partial month is the open month-to-date. The page can show those months on the chart and in the tables, and the averages still ignore them. Low-coverage months are hidden until that toggle is on.

`mom_summary` is `month,side,entity,layer,amount,txn_count`. Side is `Personal` or `Business`. Layer is `Fixed`, `Variable`, or `One-Off`.

### Recurring

Recurring is the sidebar page after CF Analysis. The address is `/recurring`. It is a cancel audit of personal and business subscriptions, with fixed bills available when you want them. Logging in once covers it.

The app reads the first source that exists:

1. `FINANCE_RECURRING_CSV_GZ` — base64 of gzip-compressed text. This wins when both variables are set. Keep the base64 text under 60 KB.
2. `FINANCE_RECURRING_CSV` — the same text, plain.
3. `/etc/secrets/recurring.csv` — a Render secret file.
4. `sample_data/recurring.csv` — synthetic sample. A banner says so.

If none of those exist, the page says `No recurring data is configured. Set FINANCE_RECURRING_CSV_GZ to load this page.` Do not commit the live file. On Render, set the variable on the service **Environment** page. Leave both unset and the page uses the synthetic sample.

The file is several CSV tables. Each table starts with a marker row `RECURRING_TABLE,<name>`, then a header row, then data rows. The tables are `meta`, `items`, and `summary_by_owner`. All three are required.

`meta` is `key,value`.

`items` is `id,side,owner_or_entity,kind,category,merchant,account,frequency,months_seen,txn_count,last_date,last_amount,monthly_avg,annualized_est,review_flag,notes`. Side is `Personal` or `Business`. Kind is `Subscription` or `Recurring Bill`. Frequency is `Monthly`, `Quarterly`, `Annual`, or `Irregular`. Review flag is `Review` or `Core`. Notes carry duplicate-card warnings and stale or possibly canceled charges.

`summary_by_owner` is `side,owner_or_entity,kind,item_count,monthly_total,annualized_total`.

Subscriptions only is on by default, so fixed bills stay out of the totals until that toggle is off. Flagged for Review only and the merchant search narrow the same totals. Personal, Business, and All each list the rows with a Cancel checkbox. The savings figure is the annualized and monthly amount of the checked rows.

### Current balances

1. `FINANCE_BALANCES_CSV` — raw CSV text.
2. `sample_data/balances.csv` — fake sample.

| Column | Role |
| --- | --- |
| Account | Card name. |
| As Of | ISO datetime. The latest value is shown as `Data last synced`. |
| Current Balance | Amount. |
| Available Credit | Amount. May be blank. |
| Credit Limit | Amount. May be blank. |

One row is kept per account, the row with the latest `As Of`.

`Account Type` is optional. The file does not have it unless you add the column. Without it, an account registered as an auto loan is a loan, and every other account is a credit card. There is no way to tell a checking or savings account from a card. The Balance Sheet uses these values when the column is present:

| Account Type | Balance sheet group |
| --- | --- |
| `depository`, `cash`, `checking`, or `savings` | Cash |
| `loan`, `mortgage`, `auto`, or `auto loan` | Other loans |
| `credit`, `credit card`, `credit_card`, `card`, or blank | Credit cards, unless the account is a registered auto loan |

A recognized value wins over the auto-loan name list. See [Balance Sheet](#balance-sheet).

### Income

Profit & Loss reads cash income from `FINANCE_INCOME_CSV`: the raw CSV text, not gzipped. If that variable is missing or blank, every income total is `$0.00` and the page says `No income data yet`. This file is not part of card spend or statement spend.

| Column | Role |
| --- | --- |
| Transaction ID | Stable id. A repeated id is kept once. A blank id is kept. |
| Date | `YYYY-MM-DD`. The deposit counts on this date. |
| Source | Income source id, such as `chipotle_nnn`. An id that is not registered still gets a row, labeled with the raw id. |
| Description | Shown on the source detail page. |
| Amount | Dollars received. |

Sources are registered in `kirbancials/sources.py` as `IncomeSource` (`id`, display name, frequency). Chipotle NNN is monthly. Nexus Academy - FFB loan cover is monthly. Waterleaf Apts (PEM Residential) is quarterly. MF3Distro, Nexus Academy - Profit distributions, and Nexus Academy - Working capital loan repayment are irregular. Append another `IncomeSource` to add a row. The registry does not store an expected dollar amount. The main page lists each source with its frequency beside the name, like a loan APR, and the total received in the selected period. That total links to `?source=<id>`, which lists the deposits in the period (date, description, amount) and a total.

Do not commit the CSV. On Render, set `FINANCE_INCOME_CSV` on the service **Environment** page the same way as the other CSV variables. Leave it unset until there is data.

### Loan schedules

Profit & Loss reads fixed amortization schedules from `FINANCE_LOAN_SCHEDULE_CSV`: the raw CSV text, not gzipped. If that variable is missing or blank, scheduled loans are left out and the page matches a run with no schedule. Do not commit the CSV. On Render, set it on the service **Environment** page the same way as the other CSV variables.

The header row is exactly:

`Loan ID,Lender,Loan Name,Collateral,Rate,Payment Number,Payment Date,Payment,Interest,Principal,Remaining Balance`

| Column | Role |
| --- | --- |
| Loan ID | Groups rows into one expense. |
| Lender | First half of the expense name. |
| Loan Name | Second half of the expense name. |
| Collateral | Shown on the source detail page. |
| Rate | Annual percent, such as `5.9`. The row is labeled `Lender - Loan Name (5.9% sched.)`. |
| Payment Number | One row per scheduled payment. `0` may be prepaid interest at closing and counts like any other row on that date. |
| Payment Date | `YYYY-MM-DD`. Interest counts when this date falls in the selected period. |
| Payment | Scheduled payment amount. Not an expense. Shown on the detail page and as the next payment on the debt snapshot. |
| Interest | The expense for the period. Principal is not included. |
| Principal | Not an expense. Shown on the detail page. |
| Remaining Balance | Balance after that payment. |

Each Loan ID is one expense row, for example `First Fidelity Bank - Chipotle cash-out loan (5.9% sched.)`. The period amount is the sum of Interest for payment dates in that period. That total is part of total expenses, net, the monthly run rate, and the six-month chart, for every period choice. The detail page lists the schedule rows in the period: date, payment, interest, principal, and remaining balance.

The debt snapshot keeps the credit-card total. Its loan-interest figure adds this month's scheduled interest to the existing balance-and-APR estimate. Each scheduled loan is listed there with its remaining balance and its next payment date and amount. The remaining balance is the Remaining Balance of the latest payment dated on or before today. When today is before every payment, it is that first row's balance before the payment (remaining balance plus principal).

A CSV that cannot be read shows a warning and leaves scheduled loans out. The rest of the page still loads. The warning does not include cells from the file.

### Assets

The Balance Sheet reads manually entered assets from `FINANCE_ASSETS_CSV`: the raw CSV text, not gzipped. If that variable is missing or blank, the page still loads. It shows cash and liabilities from the other files, and says `No assets are configured.` Do not commit the CSV. On Render, set it on the service **Environment** page the same way as the other CSV variables.

The header row is exactly:

`Asset ID,Asset Name,Category,Acquired Date,Cost Basis,Market Value,Valuation Date,Valuation Source,Linked Loan ID,Income Source ID,Notes`

| Column | Role |
| --- | --- |
| Asset ID | Stable id for the row. A repeated id makes the file unreadable. |
| Asset Name | Shown on the card. |
| Category | Group on the assets table. Examples: `Real Estate`, `Note Receivable`, `Investment`, `Vehicles`, `Other`. |
| Acquired Date | `YYYY-MM-DD`. May be blank. |
| Cost Basis | Plain decimal, such as `1000.00` or `1000`. May be blank. No dollar sign and no thousands separator. |
| Market Value | Plain decimal. May be blank. A blank value is left out of the totals and shown as `n/a`. |
| Valuation Date | `YYYY-MM-DD`. May be blank. |
| Valuation Source | Where the value came from, such as an appraisal. May be blank. |
| Linked Loan ID | `Loan ID` from `FINANCE_LOAN_SCHEDULE_CSV`. Blank when nothing is linked. |
| Income Source ID | Income source id, such as `chipotle_nnn`. Blank when the asset has no income row. |
| Notes | Free text. May be blank. |

A CSV that cannot be read shows a warning and leaves the assets off the page. The warning does not include cells from the file. Cash and liabilities still show.

### Balance Sheet

The page is the second sidebar entry, after Profit & Loss. Logging in once covers it. The line under the title is `As of` today's date.

Three cards sit under that line: total assets, total liabilities, and net worth. Net worth is total assets minus total liabilities. It is green when positive and red when negative.

Total assets are cash plus each asset's market value. Total liabilities are the loan schedule's current remaining balances, plus other loans, plus credit cards.

Under the cards, one bordered card per asset shows the market value with its valuation date and source, the cost basis, and the gain or loss versus cost. The linked loan is the schedule's current remaining balance for that Loan ID. Equity is the market value minus that balance. With no linked loan, equity is the market value and the loan is `n/a`. LTV is the loan divided by the market value. When an income source id is set, the card also shows trailing-12-month cash income for that source, the yield (that income divided by market value), and cash on equity (that income minus the linked loan's trailing-12-month scheduled payments, divided by equity). A missing input is `n/a`.

The assets table lists cash, then each asset, once. An asset category with two or more rows has a subtotal, the same rule as the liability groups. A category with one row does not, so the subtotal does not repeat that amount. Total assets is a line under the table. When the Vehicles category has any rows, a link under the table opens the Vehicles page. Cash is the current balance of accounts labeled `depository`, `cash`, `checking`, or `savings`. The liabilities table lists mortgages and other property loans from the schedule, other loans (auto loans and balance rows typed as loans), and credit cards. A group with two or more rows has a subtotal under the table. A group with one row does not. Dollar, percent, and date columns stay numbers, so clicking a header sorts by value. The cells still show `$` with commas, percents, and dates. A balance row whose account is a scheduled loan's Loan ID, or that loan's `Lender - Loan Name`, is not listed again. The schedule's remaining balance is the one that counts. The match ignores capitals.

The bottom of the page says `Market values are entered manually from appraisals; update when a new valuation is available.`

### Vehicles

Vehicles is the sidebar page after Balance Sheet. Logging in once covers it. The page reads the same `FINANCE_ASSETS_CSV` as the balance sheet and keeps rows whose Category is exactly `Vehicles`. Boats and other vehicles stay in that same table. If the variable is missing or blank, the page says `No assets are configured.` A file that cannot be read shows the same warning as the balance sheet and no rows. Do not commit the CSV.

The asset name is `YYYY Make Model Trim`, for example `2021 Sample Hauler EX`. A two-word make such as `Land Rover` stays together. A name that does not start with a year is shown in Model/Trim.

Notes are free text. The page reads what it can:

| Piece | Example | Column |
| --- | --- | --- |
| Miles | `42,300 miles (owner, Nov 22, 2026)` | Miles `42,300` |
| Estimated miles | `~17,500 miles estimate` | Miles `~17,500 est.` |
| Hours | `120 hours` or `~80 hours estimate` | Miles `120 hours` or `~80 hours est.` |
| VIN last 6 | `VIN AB12CD` or `VIN last 6: AB12CD` | VIN, when any row has one |
| Loan | `Loan: <Lender> ending <4 digits>` | Loan |

The loan line is that shape only. The notes use `Loan: Wells Fargo ending 7635`, `Loan: Wells Fargo ending 8492`, `Loan: Truist ending 1001`, and `Loan: Stellantis ending 0001`. A vehicle with no loan has no loan line. A loan line that is not lender-plus-four-digits is shown raw, and Loan Balance stays blank.

An estimate is marked with `~` or `est.` A vehicle with neither miles nor hours shows `—` in Miles. A note that does not match these pieces is shown in a Notes column, and any miles or loan that did match are still filled in.

**Total value** at the top is the sum of market values. The table sorts by that value, highest first. Loan Balance is the latest balance-file amount when those four digits match exactly one loan account. The two Wells Fargo loans stay apart because `7635` and `8492` are different masks. Lender words break a tie and reject a contradictory name. A credit card that happens to end in the same four digits is not used. Equity is the estimated value minus that balance. With no loan line, equity is the estimated value. When a loan line does not match a balance, Loan Balance and Equity are left blank.

### Bills

Bills is its own sidebar page, after Vehicles. Logging in once covers it. The page has three tabs: **Bills**, **Property Taxes**, and **Entity Fees**. Each tab reads its own environment variable. The value is the raw CSV text, not gzipped. If that variable is missing or blank, the tab says so and the rest of the page still loads. Do not commit these CSVs. On Render, set them on the service **Environment** page the same way as the other CSV variables.

Real rows stay out of git. Tests use fake round numbers in the test file.

**Export to Excel** downloads one workbook, `kirbancials-bills.xlsx`, with three sheets: `Bills`, `Property Taxes`, and `Entity Fees`. Each sheet has a totals row when it has any data rows. Dates are real dates. Dollar columns use a currency format. Interest rate uses a percent format. The workbook includes every bill, not only the type selected on screen. The on-screen Bills tab groups rows into sections. The workbook and the CSV stay one list and do not include the Section column. **Download CSV** on a tab downloads that tab. On Bills, the CSV follows the type filter. The CSV's last row is `Total` when the tab has rows. Dates in the CSV are `YYYY-MM-DD`. Money and the interest rate are plain numbers. The interest rate stays in percent points, such as `19.99`.

A CSV that cannot be read shows a warning and no rows for that tab. The warning does not include cells from the file.

#### Bills (`FINANCE_BILLS_CSV`)

The header row is exactly:

`Description,Type,Current Balance,Statement Balance,Amount Paid,Amount Still Due,Interest Rate,Statement Ending Date,Due Date,Paid Date,Notes`

`Account Match` is optional. Leave the column off when every current balance is typed in. `Section` is optional and comes last. Leave it off and every row is inferred from Description.

| Column | Role |
| --- | --- |
| Description | Required. The row name. |
| Type | Free text, such as `Personal`, `Business`, `Other`, `VWH`, or `Both`. The page filters on the values in the file. A blank type is listed as `(No type)`. |
| Current Balance | Plain decimal. May be blank. See amounts below. |
| Statement Balance | Plain decimal. May be blank. |
| Amount Paid | Plain decimal. May be blank. |
| Amount Still Due | Plain decimal. May be blank. The totals row adds this column as entered. It is not recomputed from the other amounts. |
| Interest Rate | Percent points, such as `19.99` or `19.99%`. Both mean 19.99%. Do not use a fraction such as `0.1999`. May be blank. |
| Statement Ending Date | `YYYY-MM-DD`. `M/D/YYYY` is also accepted. May be blank. |
| Due Date | Same date forms. Each section sorts by this date. A blank due date sorts last. |
| Paid Date | Same date forms. May be blank. |
| Notes | Free text. May be blank. |
| Account Match | Optional. The `Account` name from `FINANCE_BALANCES_CSV`. Capitals and surrounding spaces are ignored. When it names a credit card or a loan, Current Balance on the page is that account's latest balance. A checking or savings account is not used. A name that is not in the balance file keeps the Current Balance cell. |
| Section | Optional, last column. One of `Credit Cards`, `Lines of Credit`, `Car Payments`, `Property Taxes`, or `Other`. Capitals and extra spaces are ignored. A blank or unrecognized value is inferred from Description. The column is not shown. Leave it off and every row is inferred. |

Amounts are plain decimals, such as `1000.00` or `1000`. A leading `$`, thousands separators, and parentheses for a negative (`($12.00)`) are also accepted. Any other text makes the file unreadable.

The page compares due dates with today's date, the same clock as the Balance Sheet `As of` line. A row is red when the due date is before today and Amount Still Due is greater than zero. A row is amber when the due date is today or at most 7 days later, whether or not it is paid. A blank due date is neither. A paid row whose due date is already past is uncolored. Those two colors are the only ones on the page. A one-line legend sits on the same row as the page title, to its right: a red swatch labeled `Past due, still owed` and an amber swatch labeled `Due within 7 days`. Property taxes and entity fees are not colored, so they do not add a legend.

The Bills tab groups the filtered rows into five sections, in this order: Credit Cards, Lines of Credit, Car Payments, Property Taxes, and Other. Each section has a compact subheader. A section with no rows says `None yet` and has no table. A section with rows sorts by due date and has a subtotal of Current Balance, Statement Balance, Amount Paid, and Amount Still Due. The grand total under the sections adds the same columns for every row in the type filter. A blank amount counts as zero in those totals.

When Section is blank, missing, or not one of those five names, the description decides the section. The match ignores capitals. `Property Tax` is Property Taxes. `Line of Credit` or `LOC` as its own word is Lines of Credit. `Auto Loan` or `Jeep Loan` is Car Payments. Those phrases win over a card name in the same description, so `BOA Auto Loan` is a car payment. Otherwise `Amex`, `Citi`, `Citibank`, `BOA`, `Bank of America`, `Capital One`, `Nordstrom`, `Neiman`, or `Bonvoy` is Credit Cards. Anything else is Other. An explicit Section value wins over the description.

#### Property taxes (`FINANCE_PROP_TAXES_CSV`)

The header row is exactly:

`Property,Total Amount Due,1st Half,Amount Paid,Remaining Due,Notes`

| Column | Role |
| --- | --- |
| Property | Required. |
| Total Amount Due | Plain decimal. May be blank. |
| 1st Half | Plain decimal. May be blank. |
| Amount Paid | Plain decimal. May be blank. |
| Remaining Due | Plain decimal. May be blank. Not recomputed. |
| Notes | Free text. May be blank. |

The totals row adds Total Amount Due, 1st Half, Amount Paid, and Remaining Due. Rows stay in file order.

#### Entity fees (`FINANCE_ENTITY_FEES_CSV`)

LLC registered agent fees and franchise taxes. The header row is exactly:

`LLC,State,Tax File Number,Registered Agent,Status,Reg Agent Fee,Reg Agent Due Date,Franchise Tax,Franchise Tax Due Date,Paid From,Notes`

| Column | Role |
| --- | --- |
| LLC | Required. |
| State | Free text. May be blank. |
| Tax File Number | Free text. May be blank. |
| Registered Agent | Free text. May be blank. |
| Status | Free text. May be blank. |
| Reg Agent Fee | Plain decimal. May be blank. |
| Reg Agent Due Date | `YYYY-MM-DD`, or `M/D/YYYY`. May be blank. |
| Franchise Tax | Plain decimal. May be blank. |
| Franchise Tax Due Date | Same date forms. May be blank. |
| Paid From | The account the fee was paid from. Free text. May be blank. |
| Notes | Free text. May be blank. |

The totals row adds Reg Agent Fee and Franchise Tax only. Rows stay in file order.

## Alerts

Alerts is its own sidebar page, immediately after Profit & Loss. Logging in once covers it. The page reads `FINANCE_ALERTS_CSV`: the raw CSV text, not gzipped. If that variable is missing or blank, the page says `No alerts` and the other pages still load. Do not commit the CSV. On Render, set it on the service **Environment** page the same way as the other CSV variables.

Real rows stay out of git. Tests use fake titles in the test file.

The header row is exactly:

`id,type,title,detail,date,status`

| Column | Role |
| --- | --- |
| id | Required. Stable id. A repeated id makes the file unreadable. |
| type | `past_due`, `due_soon`, `watch`, or `info`. Capitals are ignored. |
| title | Required. The row text. |
| detail | Short text on the right, such as `due Nov 28` or `21 days`. May be blank. |
| date | `YYYY-MM-DD`. May be blank. A blank date sorts last inside its group. |
| status | `open` or `dismissed`. Capitals are ignored. Only `open` rows are shown. |

A CSV that cannot be read shows a warning and no rows. The warning does not include cells from the file.

The title line is `Alerts` with a count of the open alerts still visible in this session, and a one-line legend on that same line: Past due (red), Due within 7 days (amber), Watch (blue), and Info (gray). Under that is `As of` today's date. Groups follow in that same order. A group with no open rows is left out. Each group has a small uppercase header and a count. A row has a colored left border and a light tint of that color, an icon, the title, the detail on the right, and a small Complete link.

Complete hides that alert for good. Three things keep it hidden: the session, a browser cookie of short hashes (same browser, survives refresh, Render restarts and the free-tier sleep, because nothing is stored on the server), and one log line per click (`ALERT_COMPLETED id=<id> at=<UTC time>`). The box daily sync reads those lines back from the Render logs and writes the alert as `dismissed` in the CSV, so it also stays hidden on other browsers and after the daily sync rewrites `FINANCE_ALERTS_CSV`.

Bill alerts (`past_due`, `due_soon`) are recurring: the id is the bill plus its due date, and `due-soon-` and `past-due-` for the same bill and due date count as one alert. Completing one hides that due date only; the next due date is a new id and shows again. `watch` and `info` alerts are one-time and stay hidden. The line under the date says this.

The sidebar Alerts link shows a red count of those same open alerts when the count is greater than zero.

Profit & Loss shows a compact list at the top when any open alert is past due or due soon: those two types only, past due first, at most five rows. Watch and info stay on the Alerts page. The list is omitted when there is nothing in those two types.

## Profit & Loss

When an open alert is past due or due within 7 days, that short list is the first thing on the page. The period picker follows it, and is at the top when that list is empty. The choices are This month (the default), Last month, Quarter to date, Year to date, and Last 12 months. The exact dates are shown under the selector. This month, quarter to date, year to date, and the last 12 months end today. Last month is the previous calendar month, from the 1st through the last day. Quarter to date starts on the first day of the current calendar quarter. The last 12 months start the day after the same date a year ago.

For the selected period, four figures sit under the picker: total income, total expenses, net, and a monthly run rate. Net is green when positive and red when negative. The run rate is the average net per calendar month. A period shorter than a month is scaled to 30 days, and the card says so. Under that, a debt snapshot shows the total current credit card balance and estimated loan interest for this month (current balance and APR, labeled est.). When a loan schedule is configured, that interest figure also includes scheduled interest for payment dates this month, and each scheduled loan is listed with its remaining balance and next payment. Next to it, expected income for the next calendar month uses each source's frequency and last payment: monthly sources repeat the last amount, quarterly sources count only when the last payment plus three months falls in that next month, and irregular sources are excluded and named. A bar chart shows income and expenses for the last six months, with net as a line. The current month runs through today.

Card transactions only cover a short recent window. When the selected period or the chart starts before the earliest transaction, the page says `Expense data available from <date>` instead of treating the missing months as zero spend. Months before that date with no statement or loan expense are left off the expense bars.

The income and expense rows below the chart are unchanged.

Income is cash received on the deposit date. With `FINANCE_INCOME_CSV` unset or empty, the section shows `No income data yet` and total income `$0.00`. With a CSV, each registered source is one row: the name, the frequency beside it, and the total received in the period. A Source id that is not in the registry is still listed under that raw id. Total income is the sum of those rows. Income is not added into any expense total.

Expenses are one row per source: description, total spend, and data through. Total spend links to `?source=<id>` on the source detail page. The period is carried in the same query string. Logging in once covers every page in the session.

Transaction sources (such as Citibank - 7690) sum charges and subtract refunds. Pending charges are included. A negative row is a card payment, and is left out, when its category looks like `Loan Payments`, `Transfer In`, or `Transfer Out`, or when the merchant or description contains `PAYMENT`, `PYMT`, `AUTOPAY`, or `AUTO PAY`. A positive charge is still spend even if the text contains those words. That rule is `is_card_payment` in `kirbancials/spend.py`.

Statement sources (Nordstrom) sum `Net Spend` plus interest and fees for months whose statement closing date falls in the period. If the closing date is blank, the first day of `Month` is used so the row is not dropped. Quarter and year total rows are not added again.

Auto loans are listed after the cards. Their rows are estimated interest: current balance times APR divided by 365, times the number of days in the period. Loan payments in the transaction file are not spend. A missing balance shows `$0` and a note. The detail page shows the APR, balance, monthly and daily estimates, and the payment table.

Scheduled loans from `FINANCE_LOAN_SCHEDULE_CSV` are listed with that loan interest. The amount is scheduled Interest for payment dates in the period, including a payment number 0 row. Principal is not an expense. The detail page shows the rate, remaining balance, next payment, and the schedule rows in the period. With the variable unset or empty, those rows are absent.

Net profit / (loss) is total income minus total expenses. A loss is shown as `-$1,234.56`.

`python -m unittest discover` checks the payment rule, month boundaries, the sample expense totals, cash income, the run rate, expected next-month income, loan schedules, period ranges, and balance sheet totals.

Daily spending and Monthly statements are unchanged secondary pages.

Amounts are shown as stored. Negatives render as `-$1,234.56`.

### Statement CSV columns

| Column | Role |
| --- | --- |
| Year | Calendar year. Monthly rows are re-derived from `Month`. |
| Month | `YYYY-MM` for a statement month. Anything else is a period total, for example `Q4 2024 Total`, `2025 Total`, `2026 YTD Total`, or `Grand Total`. |
| Statement Closing Date | Optional date text. |
| Previous Balance | Amount. |
| New Charges (Purchases) | Amount. |
| Payments | Amount, kept with the sign stored in the file. |
| Credits/Returns | Amount. |
| Net Spend | Amount. |
| Fees | Amount. |
| Interest | Amount. |
| Statement Balance | Amount. |
| Credit Limit | Amount. |
| Available Credit | Amount. |
| Minimum Payment Due | Amount. |
| Payment Due Date | Optional date text. |
| Account | Optional. Blank or missing values become `Nordstrom card ending 5488`. |
| Source Kind | Optional. `credit_card` (default), `expense`, or `income`. |
| Income | Optional amount used when `Source Kind` is `income`. |

### VWH P&L

VWH P&L is the sidebar page after Balance Sheet. It is the monthly profit and loss for the VWH houses in Indianapolis, managed by Kline Property Management.

The page reads `FINANCE_VWH_PL_CSV`: the raw CSV text, not gzipped. If that variable is missing or blank, the page says `No VWH P&L data yet` and the other pages still load. Do not commit the CSV. On Render, set it on the service **Environment** page the same way as the other CSV variables.

The header row is exactly:

`Month,Property ID,Address,Section,Account Number,Account Name,Amount,Source`

| Column | Role |
| --- | --- |
| Month | `YYYY-MM`. The page opens on the latest month. The month list is newest first. |
| Property ID | House key, such as `VWH720`. |
| Address | Name in the house table. |
| Section | `Income`, `Expense`, or `Below the line`. |
| Account Number | Account key. A missing account for a house is zero. |
| Account Name | Line on the statement. |
| Amount | Plain decimal, such as `1000.00`, `1000`, or `-50.00`. No dollar sign and no thousands separator. A negative income amount is a refund and reduces income. |
| Source | `Kline P&L` or `Bank`. |

Net income is income minus expense. Below-the-line rows are left out of that net. Account `BANK-TAX-PEN`, named `Tax Penalties (excluded)`, is the below-the-line row. It is shown as a memo line when the amount is not zero. A house with no income still appears when it has any row in the month.

Under the month list, the totals choice is This month (the default), Year to date, or Trailing 12 months. The range ends on the month you picked. Three cards show income, expense, and net income. Expense is listed by account under the cards. The label starts with the account number, such as `5000 Property Management Expenses`, so account 5000 and account 6400 stay apart even though both are named Property Management Expenses. The house page uses the same labels. The house table shows address, income, expense, and net. Choose an address to open that house: its income lines, its expense lines, net income, and the memo line when there is one. Back to portfolio returns to the table. Net is green when positive and red when negative. A loss is shown as `-$1,234.56`.

Below the house table, Trending uses the latest months in the file. Property taxes read `FINANCE_VWH_TAX_CSV`: the raw CSV text, not gzipped. One row is one pay year and one house, joined to the profit and loss on Property ID. Indianapolis bills the tax in two installments, spring due May 10 and fall due November 10. The amounts are the tax only. Penalties are already left out. If that variable is missing or blank, Trending still shows the run rate and says `Property tax data isn't loaded yet`. Do not commit the CSV.

The header row is exactly:

`Pay Year,Property ID,Address,Parcel,Spring Tax,Fall Tax,Annual Tax,Spring Status,Fall Status`

The tax table lists each house for the pay year: address, spring, fall, annual, the status of each installment, and the change from the prior pay year in dollars and percent. The newest pay year opens first. A pay year list appears when the file has more than one year. The last row is the portfolio total. Change is blank when that house has no row for the prior year.

Estimated annual run rate is one row per house, plus a total: income, operating expense, property tax, insurance, net, and net per month. Income is every Kline P&L row in the Income section. Operating expense is every Kline P&L row in the Expense section, whichever account number Kline used. Each of those two is the average month over the latest 12 months in the file, or fewer when the file has fewer months, times 12. A month that is in the file but has no row for that house counts as zero. The note under the table names the months. Property tax is that house's annual tax for the latest pay year. When the house has no tax bill, property tax is the sum of account `BANK-TAX` over those same months. Insurance is account `BANK-INS` in the latest of those months, times 12. Prior-year tax (`BANK-TAX-PY`) and penalties (`BANK-TAX-PEN`) are left out of the run rate. Net is income minus operating expense, property tax, and insurance.

The monthly chart shows income, expense, and net for each month in the file. Expense matches the rest of the page. Choose one house to chart that house. On a house page, Trending shows that house's tax row and run rate.

A property-tax CSV that cannot be read shows a warning. The run rate still shows, using tax paid in the profit and loss. The warning does not include cells from the file.

A profit-and-loss CSV that cannot be read shows a warning and no figures. The warning does not include cells from the file.

## Adding sources

- Another card: add one `ExpenseSource` in `kirbancials/sources.py` (`id`, display name, `transactions` or `statements`, and the Account values it owns), then put those Account values in the CSV. Accounts that are not listed still show up on Profit & Loss under their raw name.
- Other expenses: set `Source Kind` to `expense`. Statement-only columns can be left blank.
- Cash income: append one `IncomeSource` in `kirbancials/sources.py` (`id`, display name, and a frequency label such as `Monthly` or `Quarterly`). Use that id in the `Source` column of `FINANCE_INCOME_CSV`. Ids that are not listed still show under the raw id. The next-month estimate uses that frequency and the last deposit. It does not read a stored expected amount.
- A fixed amortization loan: put one row per payment in `FINANCE_LOAN_SCHEDULE_CSV`. Each Loan ID becomes an expense. Do not add it to `EXPENSE_SOURCES`, and do not commit the schedule.
- Statement-file income: set `Source Kind` to `income` and put the amount in `Income` (or in `Net Spend` if that column is the amount). That stays on the statement summary. It does not change Profit & Loss cash income.
- A new kind with its own total rules: add one `SourceKind` entry in `kirbancials/schema.py`.

Statement loading lives in `kirbancials/data.py`. Transactions and balances live in `kirbancials/activity.py`. Asset rows live in `kirbancials/assets.py`. The balance sheet lives in `kirbancials/balance_sheet.py`. Bills, property taxes, and entity fees live in `kirbancials/bills.py`. Finance alerts live in `kirbancials/alerts.py`. The VWH portfolio lives in `kirbancials/vwh.py`. Trending math lives in `kirbancials/vwh_trend.py`. The JD page lives in `kirbancials/jd.py`. The CF Planning page lives in `kirbancials/cf_plan.py`. The CF Analysis page lives in `kirbancials/cf2.py`. The Recurring page lives in `kirbancials/recurring.py`.

## Deploy on Render

`render.yaml` defines one web service:

- Name: `kirbancials`
- Runtime: Python
- Plan: `free` (spins down after about 15 minutes without traffic)
- Region: Oregon
- Build: `pip install -r requirements.txt`
- Start: Streamlit on `0.0.0.0:$PORT`, headless, usage stats off
- Health check: `/_stcore/health`
- `PYTHON_VERSION`: `3.11.9`
- `APP_PASSWORD`: `sync: false`, so the Blueprint prompts for it instead of storing it in the repo
- `AUTH_COOKIE_SECRET`: `sync: false`. A long random string that signs the remembered-login cookie. Set it on the service **Environment** page. Changing it signs everyone out of remembered sessions.

Create the service from the Blueprint:

[https://dashboard.render.com/blueprint/new?repo=https://github.com/prewebz/kirbancials](https://dashboard.render.com/blueprint/new?repo=https://github.com/prewebz/kirbancials)

Apply it from the `main` branch. On first create, Render asks for `APP_PASSWORD` and `AUTH_COOKIE_SECRET`. That prompt does not run again on later Blueprint syncs; set or change them on the service **Environment** page, then redeploy.

The service will not show the dashboard until `APP_PASSWORD` is set.

### Where to put the statement CSV

Do not commit it. Pick one of these after the service exists:

1. **Secret file (best fit for the existing export).** On the service **Environment** page, add a secret file named `statement_summary_combined.csv` and paste the CSV. Render mounts it at `/etc/secrets/statement_summary_combined.csv`. Secret files on a service share a 1 MB limit, which is enough for a statement summary. Save so Render redeploys.
2. **Environment variable.** Add `FINANCE_DATA_CSV` on the **Environment** page and paste the raw CSV as the value. This overrides the secret file when it is non-empty. Treat it as a secret. Very large files belong in the secret file instead.

`FINANCE_DATA_PATH` is not set in the Blueprint. Use it only for a local file.

### Where to put transactions and balances

Do not commit them. On the service **Environment** page:

- **Transactions.** Prefer a secret file named `transactions.csv` (mounted at `/etc/secrets/transactions.csv`). Or set `FINANCE_TRANSACTIONS_CSV` to the raw CSV. If the text is large, gzip it, base64-encode the bytes, and set `FINANCE_TRANSACTIONS_CSV_GZ`. That variable is checked first. Secret files on a service share a 1 MB limit.
- **Balances.** Set `FINANCE_BALANCES_CSV` to the raw CSV (`Account`, `As Of`, `Current Balance`, `Available Credit`, `Credit Limit`). To show checking and savings on the Balance Sheet, add an `Account Type` column. Use `depository`, `cash`, `checking`, or `savings` for cash. Use `loan` for a loan that is not already a registered auto loan. Use `credit` for a card. Leave the column off and every unlabeled account that is not a registered auto loan stays a credit card.
- **Income.** Set `FINANCE_INCOME_CSV` to the raw CSV (`Transaction ID`, `Date`, `Source`, `Description`, `Amount`). Plain text, not gzipped. Leave it unset to show income as `$0.00`.
- **Loan schedule.** Set `FINANCE_LOAN_SCHEDULE_CSV` to the raw CSV. The header is `Loan ID,Lender,Loan Name,Collateral,Rate,Payment Number,Payment Date,Payment,Interest,Principal,Remaining Balance`. Plain text, not gzipped. Leave it unset to leave scheduled loans out.
- **Assets.** Set `FINANCE_ASSETS_CSV` to the raw CSV. The header is `Asset ID,Asset Name,Category,Acquired Date,Cost Basis,Market Value,Valuation Date,Valuation Source,Linked Loan ID,Income Source ID,Notes`. Plain text, not gzipped. Leave it unset to show cash and liabilities only.
- **Bills.** Set `FINANCE_BILLS_CSV` to the raw CSV. The header is `Description,Type,Current Balance,Statement Balance,Amount Paid,Amount Still Due,Interest Rate,Statement Ending Date,Due Date,Paid Date,Notes`. Optional columns: `Account Match` and `Section`. Plain text, not gzipped. Leave it unset and the Bills tab says no bills are configured. Leave `Section` off and the page infers each row from Description.
- **Property taxes.** Set `FINANCE_PROP_TAXES_CSV` to the raw CSV. The header is `Property,Total Amount Due,1st Half,Amount Paid,Remaining Due,Notes`. Plain text, not gzipped. Leave it unset and that tab says no property taxes are configured.
- **Entity fees.** Set `FINANCE_ENTITY_FEES_CSV` to the raw CSV. The header is `LLC,State,Tax File Number,Registered Agent,Status,Reg Agent Fee,Reg Agent Due Date,Franchise Tax,Franchise Tax Due Date,Paid From,Notes`. Plain text, not gzipped. Leave it unset and that tab says no entity fees are configured.
- **Alerts.** Set `FINANCE_ALERTS_CSV` to the raw CSV. The header is `id,type,title,detail,date,status`. Plain text, not gzipped. Leave it unset and the Alerts page says `No alerts`. Dismiss on the page lasts for the session. The daily sync is what sets `status` to `dismissed`.
- **VWH P&L.** Set `FINANCE_VWH_PL_CSV` to the raw CSV. The header is `Month,Property ID,Address,Section,Account Number,Account Name,Amount,Source`. Plain text, not gzipped. Leave it unset and the page says `No VWH P&L data yet`.
- **VWH property tax.** Set `FINANCE_VWH_TAX_CSV` to the raw CSV. The header is `Pay Year,Property ID,Address,Parcel,Spring Tax,Fall Tax,Annual Tax,Spring Status,Fall Status`. Plain text, not gzipped. Leave it unset and Trending still shows the run rate, and says property tax data isn't loaded yet.
- **JD.** Set `FINANCE_JD_CARDS_CSV` to the raw CSV, or `FINANCE_JD_CARDS_CSV_GZ` to base64 of gzip CSV. The header is `Transaction ID,Date,Card,Kind,Merchant,Description,Amount,Pending,Category,Source`. Leave both unset and the page uses the fake sample.
- **CF Planning.** Set `FINANCE_CF_PLAN_CSV_GZ` to base64 of gzip text, or `FINANCE_CF_PLAN_CSV` to the raw text. The file is marker tables (`CF_PLAN_TABLE,<name>`), not one header. Leave both unset and the page uses the fake sample.
- **CF Analysis.** Set `FINANCE_CF2_CSV_GZ` to base64 of gzip text, or `FINANCE_CF2_CSV` to the raw text. The file is marker tables (`CF2_TABLE,<name>`), not one header. Leave both unset and the page uses the synthetic sample.
- **Recurring.** Set `FINANCE_RECURRING_CSV_GZ` to base64 of gzip text, or `FINANCE_RECURRING_CSV` to the raw text. The file is marker tables (`RECURRING_TABLE,<name>`), not one header. Leave both unset and the page uses the synthetic sample.

Until those are set, the deployed app shows the fake samples and a banner. If the transaction sample file is missing as well, Daily spending says `No transaction data yet`. VWH P&L says `No VWH P&L data yet` until `FINANCE_VWH_PL_CSV` is set.

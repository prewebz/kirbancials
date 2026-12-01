"""CF Planning page.

Login runs in app.py before this page. The cash-flow plan comes from
FINANCE_CF_PLAN_CSV_GZ or FINANCE_CF_PLAN_CSV.
"""

from kirbancials.cf_plan import render_cf_planning
from kirbancials.page_title import render_page_title

render_page_title("CF Planning")
render_cf_planning()

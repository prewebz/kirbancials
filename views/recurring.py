"""Recurring subscriptions and bills.

Login runs in app.py before this page. Live data comes from
FINANCE_RECURRING_CSV_GZ.
"""

from kirbancials.page_title import render_page_title
from kirbancials.recurring import render_recurring

render_page_title("Recurring")
render_recurring()

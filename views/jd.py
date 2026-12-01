"""JD page.

Login runs in app.py before this page. Cards, the store card, and ATM
withdrawals come from FINANCE_JD_CARDS_CSV.
"""

from kirbancials.jd import render_jd_page
from kirbancials.page_title import render_page_title

render_page_title("JD")
render_jd_page()

"""CF2 month-over-month burn.

Login runs in app.py before this page. Live data comes from
FINANCE_CF2_CSV_GZ.
"""

from kirbancials.cf2 import render_cf2
from kirbancials.page_title import render_page_title

render_page_title("CF Concept (2)")
render_cf2()

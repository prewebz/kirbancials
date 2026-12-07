"""Finance alerts loaded from FINANCE_ALERTS_CSV.

The value is plain CSV text, the same pattern as FINANCE_BILLS_CSV. A missing
or blank variable leaves the page empty. A file that cannot be read shows a
warning and no rows. The warning does not include any cell from the file.
Real alerts stay out of git.

Complete on the page hides an alert and keeps it hidden. Three layers hold it:

1. Streamlit session state (instant, lost on refresh).
2. A browser cookie of short hashes (same browser, survives refresh, a Render
   restart, and the free-tier idle sleep, because nothing is stored on the
   server).
3. One log line per click, ``ALERT_COMPLETED id=<alert id> at=<time>``. The box
   daily sync reads these back from the Render logs and writes the completion
   into FINANCE_ALERTS_CSV (status dismissed), so it also holds on other
   browsers and after the cookie is cleared.

Recurring bill alerts (past_due, due_soon) are keyed by bill and due date, so a
completion only hides that due date. A later due date is a new id and returns.
Watch and info alerts are one-time: the id stays hidden for good.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone

import pandas as pd

from kirbancials.clock import phoenix_today
import streamlit as st

from kirbancials.data import FinanceDataError

ALERTS_ENV = "FINANCE_ALERTS_CSV"
DISMISSED_KEY = "dismissed_alert_ids"
STRIP_LIMIT = 5

PAST_DUE = "past_due"
DUE_SOON = "due_soon"
WATCH = "watch"
INFO = "info"
OPEN = "open"
DISMISSED = "dismissed"

ALERT_COLUMNS = ("id", "type", "title", "detail", "date", "status")
ALERT_HEADER = ",".join(ALERT_COLUMNS)

NO_ALERTS = "No alerts"
COMPLETE_LABEL = "Complete"
COMPLETE_NOTE = (
    "Complete clears an alert for good. Bill alerts come back only for the next due date."
)
LOG_PREFIX = "ALERT_COMPLETED"
COOKIE_NAME = "kirbancials_alerts_done"
COOKIE_MAX_AGE_SECONDS = 365 * 24 * 60 * 60
COOKIE_MAX_ITEMS = 300
_COOKIE_OP = "alerts_cookie_op"
_HASH_RE = re.compile(r"^[0-9a-f]{10}$")
_BILL_PREFIXES = ("past-due-", "due-soon-")
RECURRING_KINDS = (PAST_DUE, DUE_SOON)

# (CSS color declaration for the title-line swatch, label). Same line as the title.
ALERT_LEGEND: tuple[tuple[str, str], ...] = (
    ("background-color: #c62828", "Past due"),
    ("background-color: #e6a000", "Due within 7 days"),
    ("background-color: #1565c0", "Watch"),
    ("background-color: #9e9e9e", "Info"),
)

_TYPE_LABELS: tuple[tuple[str, str], ...] = (
    (PAST_DUE, "Past due"),
    (DUE_SOON, "Due within 7 days"),
    (WATCH, "Watch"),
    (INFO, "Info"),
)
_TYPES = {kind for kind, _label in _TYPE_LABELS}
_URGENT = (PAST_DUE, DUE_SOON)
_STATUSES = {OPEN, DISMISSED}
_ICONS = {
    PAST_DUE: ":material/error:",
    DUE_SOON: ":material/schedule:",
    WATCH: ":material/visibility:",
    INFO: ":material/info:",
}

_MISSING_COLUMN = "The alerts CSV is missing a required column."
_UNREADABLE = "The alerts CSV has a row that could not be read."
_UNPARSED = "The alerts CSV could not be parsed."
_OMITTED = "The alerts CSV could not be read."

_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_ZERO_TIME = (" 00:00:00", "T00:00:00", "T00:00:00Z")
_MARKDOWN = ("\\", "$", "*", "_", "`", "[", "]")

# One horizontal row is the box. The marker only carries the type so the
# row can be tinted; it does not take space. Rows are about 38px, 6px apart.
_ROW_HEIGHT = 38
_ROW_GAP = 6
_STYLES = """
<style>
  .alert-group {
    font-size: 0.7rem;
    font-weight: 650;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: rgba(49, 51, 63, 0.62);
    margin: 0.7rem 0 0.1rem 0;
    padding: 0;
  }
  .alert-group-count {
    margin-left: 0.4rem;
    letter-spacing: 0;
  }
  [data-testid="stHorizontalBlock"]:has(.alert-marker) {
    box-sizing: border-box;
    height: 38px !important;
    min-height: 38px !important;
    max-height: 38px !important;
    align-items: center !important;
    border-left-width: 4px;
    border-left-style: solid;
    border-radius: 6px;
    padding: 0 0.55rem 0 0.7rem !important;
    margin: 0 !important;
    overflow: hidden;
  }
  [data-testid="stHorizontalBlock"]:has(.alert-past_due) {
    border-left-color: #c62828;
    background: rgba(198, 40, 40, 0.12);
  }
  [data-testid="stHorizontalBlock"]:has(.alert-due_soon) {
    border-left-color: #e6a000;
    background: rgba(230, 160, 0, 0.18);
  }
  [data-testid="stHorizontalBlock"]:has(.alert-watch) {
    border-left-color: #1565c0;
    background: rgba(21, 101, 192, 0.1);
  }
  [data-testid="stHorizontalBlock"]:has(.alert-info) {
    border-left-color: #9e9e9e;
    background: rgba(120, 120, 120, 0.12);
  }
  [data-testid="stHorizontalBlock"]:has(.alert-marker) > [data-testid="stElementContainer"]:has(.alert-marker) {
    width: 0 !important;
    min-width: 0 !important;
    max-width: 0 !important;
    flex: 0 0 0px !important;
    padding: 0 !important;
    margin: 0 !important;
    overflow: hidden !important;
  }
  [data-testid="stHorizontalBlock"]:has(.alert-marker) [data-testid="stElementContainer"] {
    min-height: 0 !important;
    display: flex !important;
    align-items: center !important;
  }
  [data-testid="stHorizontalBlock"]:has(.alert-marker) [data-testid="stMarkdown"] p {
    margin: 0;
    line-height: 1.2;
  }
  [data-testid="stHorizontalBlock"]:has(.alert-marker) [data-testid^="stBaseButton"] {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    min-height: 0 !important;
    height: 24px !important;
    padding: 0 0.1rem !important;
    line-height: 24px !important;
    color: rgba(49, 51, 63, 0.62) !important;
    font-size: 0.75rem !important;
    font-weight: 500 !important;
    text-decoration: underline;
  }
</style>
"""


@dataclass(frozen=True)
class AlertRecord:
    alert_id: str
    kind: str
    title: str
    detail: str
    day: date | None
    status: str


@dataclass(frozen=True)
class AlertLoad:
    """Parsed alerts, a safe warning, and whether the env var was set."""

    records: tuple[AlertRecord, ...]
    warning: str | None
    configured: bool


def resolve_alerts(environ: Mapping[str, str] | None = None) -> AlertLoad:
    """Return alerts from FINANCE_ALERTS_CSV. Blank means nothing is configured."""
    env = os.environ if environ is None else environ
    raw = env.get(ALERTS_ENV)
    if raw is None or str(raw).lstrip("\ufeff").strip() == "":
        return AlertLoad((), None, False)
    try:
        return AlertLoad(tuple(parse_alerts(str(raw))), None, True)
    except FinanceDataError as exc:
        return AlertLoad((), str(exc), True)
    except Exception:
        return AlertLoad((), _OMITTED, True)


def parse_alerts(text: str) -> list[AlertRecord]:
    """Parse alert CSV text. Raises FinanceDataError when the file is unusable."""
    try:
        frame = pd.read_csv(io.StringIO(text.lstrip("\ufeff")), dtype=str, keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        raise FinanceDataError(_UNPARSED) from exc
    except pd.errors.ParserError as exc:
        raise FinanceDataError(_UNPARSED) from exc
    frame.columns = [str(column).strip() for column in frame.columns]
    missing = [column for column in ALERT_COLUMNS if column not in frame.columns]
    if missing:
        raise FinanceDataError(_MISSING_COLUMN)
    records: list[AlertRecord] = []
    seen: set[str] = set()
    for raw in frame.to_dict("records"):
        if _blank_row(raw):
            continue
        parsed = _parse_record(raw)
        if parsed is None or parsed.alert_id in seen:
            raise FinanceDataError(_UNREADABLE)
        seen.add(parsed.alert_id)
        records.append(parsed)
    return records


def visible_alerts(
    records: Sequence[AlertRecord],
    dismissed: Sequence[str],
) -> tuple[AlertRecord, ...]:
    """Open alerts that have not been completed. File order."""
    hidden = set(dismissed)
    return tuple(
        record
        for record in records
        if record.status == OPEN and not is_completed(record.alert_id, hidden)
    )


def grouped_alerts(
    records: Sequence[AlertRecord],
    dismissed: Sequence[str],
) -> tuple[tuple[str, str, tuple[AlertRecord, ...]], ...]:
    """Open alerts in Past due, Due within 7 days, Watch, Info order.

    Each group is sorted by date, then title. Empty groups are left out.
    """
    chosen = visible_alerts(records, dismissed)
    buckets: dict[str, list[AlertRecord]] = {kind: [] for kind, _label in _TYPE_LABELS}
    for record in chosen:
        buckets[record.kind].append(record)
    groups: list[tuple[str, str, tuple[AlertRecord, ...]]] = []
    for kind, label in _TYPE_LABELS:
        rows = tuple(sorted(buckets[kind], key=_sort_key))
        if rows:
            groups.append((kind, label, rows))
    return tuple(groups)


def strip_alerts(
    records: Sequence[AlertRecord],
    dismissed: Sequence[str],
    limit: int = STRIP_LIMIT,
) -> tuple[AlertRecord, ...]:
    """Open past-due and due-soon alerts, past due first, capped at `limit`."""
    hidden = set(dismissed)
    picked: list[AlertRecord] = []
    for kind in _URGENT:
        rows = [
            record
            for record in records
            if record.kind == kind and record.status == OPEN and not is_completed(record.alert_id, hidden)
        ]
        picked.extend(sorted(rows, key=_sort_key))
    if limit < 0:
        return tuple(picked)
    return tuple(picked[:limit])


def alerts_nav_label(count: int) -> str:
    """Sidebar label. The red count badge appears when an alert is open."""
    if count > 0:
        return f"Alerts :red-badge[{count}]"
    return "Alerts"


def open_alert_count() -> int:
    """Open alerts still visible in this session."""
    loaded = resolve_alerts()
    return len(visible_alerts(loaded.records, session_dismissed_ids()))


def completion_key(alert_id: str) -> str:
    """The id a completion is stored under.

    A bill is first due_soon and later past_due, with the same bill and due date.
    Both map to one key, so completing it early keeps it hidden after the due
    date passes. A new due date is a different key, so the next cycle returns.
    """
    for prefix in _BILL_PREFIXES:
        if alert_id.startswith(prefix):
            return alert_id[len(prefix):]
    return alert_id


def id_hash(key: str) -> str:
    """Ten hex characters, short enough to keep hundreds in one cookie."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]


def is_completed(alert_id: str, hidden: Sequence[str] | frozenset[str] | set[str]) -> bool:
    """True when the alert's key, or its short hash, is in `hidden`."""
    key = completion_key(alert_id)
    return key in hidden or id_hash(key) in hidden


def is_recurring(record: AlertRecord) -> bool:
    """Bill alerts recur each due date. Everything else is one-time."""
    return record.kind in RECURRING_KINDS


def parse_cookie_hashes(raw: object) -> tuple[str, ...]:
    """Hashes from the cookie text. Anything malformed is dropped."""
    if not isinstance(raw, str):
        return ()
    seen: dict[str, None] = {}
    for part in raw.split(","):
        part = part.strip()
        if _HASH_RE.fullmatch(part):
            seen[part] = None
    return tuple(seen)


def read_cookie_hashes() -> tuple[str, ...]:
    try:
        cookies = st.context.cookies
    except Exception:
        return ()
    raw = cookies.get(COOKIE_NAME) if hasattr(cookies, "get") else None
    return parse_cookie_hashes(raw)


def _session_keys() -> tuple[str, ...]:
    raw = st.session_state.get(DISMISSED_KEY, ())
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return ()
    return tuple(str(item) for item in raw)


def session_dismissed_ids() -> frozenset[str]:
    """Completion keys from this session plus hashes from the browser cookie."""
    return frozenset(_session_keys()) | frozenset(read_cookie_hashes())


def cookie_value(cookie_hashes: Sequence[str], keys: Sequence[str]) -> str:
    """Cookie text: old hashes first, new ones last, newest kept when over the cap."""
    ordered: dict[str, None] = {}
    for item in (*cookie_hashes, *(id_hash(key) for key in keys)):
        ordered.pop(item, None)
        ordered[item] = None
    return ",".join(list(ordered)[-COOKIE_MAX_ITEMS:])


def completion_log_line(alert_id: str, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"{LOG_PREFIX} id={alert_id} at={stamp}"


def complete_alert(alert_id: str) -> None:
    """Hide one alert for good. The box sync reads the log line back."""
    current = set(_session_keys())
    current.add(completion_key(alert_id))
    st.session_state[DISMISSED_KEY] = tuple(sorted(current))
    st.session_state[_COOKIE_OP] = True
    print(completion_log_line(alert_id), file=sys.stdout, flush=True)


def dismiss_key(alert_id: str) -> str:
    """Stable widget key. The id itself can contain characters keys dislike."""
    digest = hashlib.sha256(alert_id.encode("utf-8")).hexdigest()[:12]
    return f"dismiss_alert_{digest}"


def cookie_script(value: str) -> str:
    spec = {"name": COOKIE_NAME, "value": value, "maxAge": COOKIE_MAX_AGE_SECONDS}
    return f"""<script>
(function () {{
  var spec = {json.dumps(spec)};
  var secure = window.location.protocol === "https:" ? "; Secure" : "";
  document.cookie = spec.name + "=" + encodeURIComponent(spec.value)
    + "; Max-Age=" + String(spec.maxAge)
    + "; Path=/; SameSite=Lax" + secure;
}})();
</script>
"""


def render_completion_cookie() -> None:
    """Write the cookie after a Complete click. No visible content."""
    if not st.session_state.get(_COOKIE_OP):
        return
    value = cookie_value(read_cookie_hashes(), _session_keys())
    if value:
        st.html(cookie_script(value), unsafe_allow_javascript=True, width="content")


def render_alerts() -> None:
    """Draw the alerts page. Login has already run in the entrypoint."""
    today = phoenix_today()
    loaded = resolve_alerts()
    st.caption(f"As of {today.isoformat()}")
    if loaded.warning:
        st.warning(loaded.warning)
    groups = grouped_alerts(loaded.records, session_dismissed_ids())
    render_completion_cookie()
    if not groups:
        st.info(NO_ALERTS)
        return
    st.caption(COMPLETE_NOTE)
    _styles()
    with st.container(gap=_ROW_GAP):
        for kind, label, rows in groups:
            count = len(rows)
            st.html(
                '<p class="alert-group">'
                f'<span class="alert-group-name">{_escape(label)}</span>'
                f'<span class="alert-group-count">{count}</span>'
                "</p>"
            )
            for record in rows:
                _render_row(record, dismiss=True)


def render_alert_strip() -> None:
    """Compact past-due and due-soon rows. Nothing when there are none."""
    loaded = resolve_alerts()
    if loaded.warning or not loaded.configured:
        return
    dismissed = session_dismissed_ids()
    urgent = strip_alerts(loaded.records, dismissed, limit=-1)
    rows = urgent[:STRIP_LIMIT]
    if not rows:
        return
    _styles()
    with st.container(gap=_ROW_GAP):
        st.html('<p class="alert-group">Alerts</p>')
        for record in rows:
            _render_row(record, dismiss=False)
        extra = len(urgent) - len(rows)
        if extra:
            st.caption(f"{extra} more on Alerts")


def _render_row(record: AlertRecord, *, dismiss: bool) -> None:
    with st.container(horizontal=True, vertical_alignment="center", height=_ROW_HEIGHT, gap="small"):
        st.html(f'<span class="alert-marker alert-{record.kind}"></span>')
        st.markdown(_ICONS[record.kind], width="content")
        st.markdown(_plain(record.title), width="stretch")
        if record.detail:
            st.markdown(_plain(record.detail), text_alignment="right", width="content")
        if dismiss:
            st.button(
                COMPLETE_LABEL,
                key=dismiss_key(record.alert_id),
                type="tertiary",
                on_click=complete_alert,
                args=(record.alert_id,),
            )


def _styles() -> None:
    st.html(_STYLES)


def _sort_key(record: AlertRecord) -> tuple[bool, date, str, str]:
    return (record.day is None, record.day or date.min, record.title.casefold(), record.alert_id)


def _parse_record(raw: Mapping[str, object]) -> AlertRecord | None:
    alert_id = _required_text(raw.get("id"))
    title = _required_text(raw.get("title"))
    kind = _token(raw.get("type"))
    status = _token(raw.get("status"))
    day, day_ok = _optional_date(raw.get("date"))
    if alert_id is None or title is None or not day_ok:
        return None
    if kind not in _TYPES or status not in _STATUSES:
        return None
    return AlertRecord(
        alert_id=alert_id,
        kind=kind,
        title=title,
        detail=_optional_text(raw.get("detail")),
        day=day,
        status=status,
    )


def _blank_row(raw: Mapping[str, object]) -> bool:
    return all(_optional_text(raw.get(column)) == "" for column in ALERT_COLUMNS)


def _token(value: object) -> str:
    return _optional_text(value).casefold()


def _required_text(value: object) -> str | None:
    text = _optional_text(value)
    return text or None


def _optional_text(value: object) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except TypeError:
        return str(value).strip()
    return str(value).strip()


def _optional_date(value: object) -> tuple[date | None, bool]:
    text = _optional_text(value)
    if text == "":
        return None, True
    for suffix in _ZERO_TIME:
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    match = _ISO_DATE.fullmatch(text)
    if match is None:
        return None, False
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3))), True
    except ValueError:
        return None, False


def _plain(text: str) -> str:
    """Show the cell as typed. Markdown and math markers stay literal."""
    escaped = text
    for char in _MARKDOWN:
        escaped = escaped.replace(char, "\\" + char)
    return escaped


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )

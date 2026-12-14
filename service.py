"""Cache + refresh loop + renew-with-verification. No web code here (see server.py)."""
from __future__ import annotations

import dataclasses
import json
import threading
import time
from datetime import date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from client import BiblioCommonsClient

MIN_MANUAL_GAP = 30  # seconds between manual refreshes
DEFAULT_RECORD_URL = "https://{library}.bibliocommons.com/v2/record/{id}"


def _plain(obj):
    """Make dataclass-derived data JSON-friendly (dates -> ISO strings)."""
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, date):
        return obj.isoformat()
    return obj


def _iso(d):
    return d.isoformat() if d else None


class Service:
    def __init__(self, cards, due_soon_days=3, refresh_minutes=720, stale_minutes=180,
                 timezone="America/Toronto", client_factory=None, pause_between_cards=1.0,
                 record_url_template=DEFAULT_RECORD_URL):
        self.record_url_template = record_url_template
        self.tz = ZoneInfo(timezone)
        self.soon = int(due_soon_days)
        self.interval = max(5, int(refresh_minutes)) * 60   # background backstop
        self.stale = max(0.0, float(stale_minutes)) * 60    # refresh-on-open threshold
        self.pause_cards = pause_between_cards
        factory = client_factory or (
            lambda c: BiblioCommonsClient(c["library"], c["name"], c["pin"],
                                          account_id=c.get("account_id")))
        self.cards, self.clients, self.locks = {}, {}, {}
        self.holds, self.checkouts, self.status = {}, {}, {}
        self._attempted = {}   # label -> epoch seconds of the last refresh *attempt*
        for c in cards:
            label = c["label"]
            self.cards[label] = c
            self.clients[label] = factory(c)
            self.locks[label] = threading.Lock()  # one operation per card session at a time
            self._attempted[label] = None
            self.status[label] = {"label": label, "library": c["library"],
                                  "ok": None, "error": None, "refreshed_at": None,
                                  "state": "idle", "progress": None, "warnings": []}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self.refreshing = False
        self._pending = False   # a refresh has been requested but has not started yet
        self._last_start = 0.0

    # ---------- refreshing ----------
    def _now(self):
        return datetime.now(self.tz)

    def _set_status(self, label, ok, error):
        with self._lock:
            s = self.status[label]
            s["ok"], s["error"] = ok, error
            if ok:
                s["refreshed_at"] = self._now().isoformat(timespec="seconds")

    def _set_state(self, label, state, progress=None):
        with self._lock:
            self.status[label]["state"] = state
            self.status[label]["progress"] = progress

    def refresh_card(self, label):
        with self.locks[label]:
            client = self.clients[label]
            with self._lock:
                self._attempted[label] = time.time()
            client.on_progress = lambda kind, page, pages: self._set_state(
                label, "loading", f"{kind} page {page} of {pages}")
            self._set_state(label, "loading", "connecting")
            client.warnings = []
            try:
                checkouts = client.checkouts(label)
                holds = client.holds(label)
            except Exception as e:  # keep the last good data for this card
                self._set_status(label, False, str(e))
                self._set_state(label, "error")
                return False
            with self._lock:
                self.checkouts[label], self.holds[label] = checkouts, holds
                self.status[label]["warnings"] = list(getattr(client, "warnings", []))
            self._set_status(label, True, None)
            self._set_state(label, "done")
            return True

    def refresh_all(self):
        with self._lock:
            self.refreshing = True
            self._pending = False
            self._last_start = time.time()
            for s in self.status.values():
                s["state"], s["progress"] = "queued", None
        try:
            for i, label in enumerate(self.cards):
                if i:
                    time.sleep(self.pause_cards)
                self.refresh_card(label)
        finally:
            with self._lock:
                self.refreshing = False

    def request_refresh(self):
        with self._lock:
            if self.refreshing or self._pending:
                return {"started": False, "reason": "already refreshing"}
            if time.time() - self._last_start < MIN_MANUAL_GAP:
                return {"started": False, "reason": "refreshed moments ago"}
            self._pending = True
        self._wake.set()
        return {"started": True}

    def maybe_refresh(self):
        """Refresh-on-open: called whenever the page asks for data.

        Starts a refresh only if the oldest *attempt* is older than stale_minutes. Attempts
        (not successes) are what count, so a card that keeps failing is retried once per
        stale window instead of on every page load.
        """
        with self._lock:
            if self.refreshing or self._pending:
                return False
            attempts = list(self._attempted.values())
            if any(a is None for a in attempts):
                return False  # the startup refresh hasn't run yet
            if time.time() - min(attempts) < self.stale:
                return False
        return self.request_refresh()["started"]

    def _loop(self):
        while not self._stop.is_set():
            self.refresh_all()
            self._wake.wait(self.interval)
            self._wake.clear()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="refresh").start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    # ---------- renew ----------
    def renew(self, label, ids):
        if label not in self.cards:
            raise KeyError(label)
        ids = [str(i) for i in ids]
        if not ids:
            raise ValueError("no checkout ids given")
        with self.locks[label]:
            with self._lock:
                known = {c.checkout_id: c for c in self.checkouts.get(label, [])}
            if any(i not in known for i in ids):
                raise ValueError("unknown checkout id(s); refresh and try again")
            before = {i: known[i].due for i in ids}
            error, raw = None, None
            try:
                raw = self.clients[label].renew(ids)
            except Exception as e:
                error = str(e)
            # Re-read this card's checkouts: the verdict comes from the new due dates,
            # not from guessing at the renew response format.
            try:
                fresh = self.clients[label].checkouts(label)
                with self._lock:
                    self.checkouts[label] = fresh
                after = {c.checkout_id: c for c in fresh}
            except Exception as e:
                after = {}
                error = error or f"could not re-read checkouts: {e}"
            results = []
            for i in ids:
                a = after.get(i)
                new_due = a.due if a else None
                renewed = bool(new_due and before[i] and new_due > before[i])
                detail = None
                if not renewed and raw is not None:  # whatever the library said, so we can learn its wording
                    detail = json.dumps(raw, default=str)[:300]
                results.append({
                    "id": i, "title": known[i].title,
                    "old_due": _iso(before[i]), "new_due": _iso(new_due),
                    "renewed": renewed, "holds_waiting": known[i].holds_waiting, "detail": detail,
                })
            return {"ok": all(r["renewed"] for r in results), "error": error,
                    "results": results, "response": raw}

    def _record_url(self, library, metadata_id):
        """Catalog page for an item, from the configurable template ({library} and {id})."""
        if not metadata_id:
            return None
        try:
            url = self.record_url_template.format(library=library, id=quote(metadata_id, safe=""))
        except (KeyError, IndexError, ValueError):
            return None
        return url if url.startswith(("https://", "http://")) else None

    # ---------- snapshot for the UI ----------
    def snapshot(self):
        today = self._now().date()
        with self._lock:
            holds = [h for lst in self.holds.values() for h in lst]
            checkouts = [c for lst in self.checkouts.values() for c in lst]
            cards = [dict(s) for s in self.status.values()]
            refreshing = self.refreshing or self._pending
        out_checkouts = []
        for c in checkouts:
            d = _plain(dataclasses.asdict(c))
            left = c.days_left(today)
            d["days_left"] = left
            d["state"] = ("unknown" if left is None else "overdue" if left < 0
                          else "soon" if left <= self.soon else "ok")
            d["renewable"] = c.renewable
            d["url"] = self._record_url(self.cards[c.card]["library"], c.metadata_id)
            out_checkouts.append(d)
        out_holds = []
        for h in holds:
            d = _plain(dataclasses.asdict(h))
            dl = h.deadline
            d["is_ready"] = h.is_ready
            d["deadline"] = _iso(dl)
            d["days_to_deadline"] = (dl - today).days if dl else None
            d["url"] = self._record_url(self.cards[h.card]["library"], h.metadata_id)
            out_holds.append(d)
        return {
            "generated_at": self._now().isoformat(timespec="seconds"),
            "today": today.isoformat(),
            "due_soon_days": self.soon,
            "refreshing": refreshing,
            "cards": cards,
            "checkouts": out_checkouts,
            "holds": out_holds,
        }

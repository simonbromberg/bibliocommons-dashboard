"""Thin BiblioCommons client: log in, list checkouts and holds (all pages), renew.

Uses the same flow as the library websites:
  1. GET the login page, read the CSRF token.
  2. POST the login form; the response sets session_id and bc_access_token cookies.
  3. Call gateway.bibliocommons.com with x-access-token / x-session-id headers.
These are undocumented endpoints and may change without notice.
"""
from __future__ import annotations

import html
import re
import time

import httpx

from parsing import parse_checkouts, parse_holds

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)
PAGE_SIZE = 25
MAX_PAGES = 40

_CSRF_PATTERNS = [
    r'<meta[^>]+name="csrf-token"[^>]+content="([^"]+)"',
    r'<meta[^>]+content="([^"]+)"[^>]+name="csrf-token"',
    r'name="authenticity_token"[^>]*value="([^"]+)"',
    r'value="([^"]+)"[^>]*name="authenticity_token"',
]


class BiblioCommonsError(RuntimeError):
    pass


def _find_csrf(page_html: str):
    for pattern in _CSRF_PATTERNS:
        m = re.search(pattern, page_html)
        if m:
            return html.unescape(m.group(1))
    return None


class BiblioCommonsClient:
    def __init__(self, library, name, pin, account_id=None, pause=0.4, http=None):
        self.library = library
        self.base = f"https://{library}.bibliocommons.com"
        self.gateway = f"https://gateway.bibliocommons.com/v2/libraries/{library}"
        self._name = name
        self._pin = pin
        self.account_id = int(account_id) if account_id else None
        self.account_id_derived = False
        self.pause = pause
        self.http = http or httpx.Client(
            headers={"user-agent": USER_AGENT}, follow_redirects=True, timeout=30
        )
        self._session_id = None
        self._access_token = None
        self.on_progress = None  # optional callback(kind, page, pages) after each page
        self.warnings = []       # integrity problems noticed during the last fetch

    # ---------- auth ----------
    def _cookie(self, cname):
        for ck in self.http.cookies.jar:  # iterate: avoids CookieConflict across domains
            if ck.name == cname:
                return ck.value
        return None

    def login(self):
        login_url = f"{self.base}/user/login"
        params = {"destination": "/user_dashboard"}
        page = self.http.get(login_url, params=params)
        page.raise_for_status()
        token = _find_csrf(page.text)
        if not token:
            raise BiblioCommonsError(f"{self.library}: CSRF token not found on login page")
        resp = self.http.post(
            login_url,
            params=params,
            headers={
                "accept": "application/json, text/javascript, */*; q=0.01",
                "origin": self.base,
                "referer": f"{login_url}?destination=%2Fuser_dashboard",
                "x-csrf-token": token,
                "x-requested-with": "XMLHttpRequest",
                "x-responsive-page": "true",
            },
            data={
                "utf8": "\u2713",
                "authenticity_token": token,
                "name": self._name,
                "user_pin": self._pin,
                "local": "false",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("logged_in"):
            msgs = [m.get("key") for m in data.get("messages", [])]
            raise BiblioCommonsError(f"{self.library}: login failed {msgs}")
        self._session_id = self._cookie("session_id")
        self._access_token = self._cookie("bc_access_token")
        if not (self._session_id and self._access_token):
            raise BiblioCommonsError(f"{self.library}: login did not issue gateway tokens")
        if self.account_id is None:
            suffix = self._session_id.rsplit("-", 1)[-1]
            if not suffix.isdigit():
                raise BiblioCommonsError(
                    f"{self.library}: cannot derive accountId; set account_id in config"
                )
            self.account_id = int(suffix) + 1  # pattern observed at Vaughan; verify per library
            self.account_id_derived = True

    def _ensure_login(self):
        if not (self._access_token and self._session_id and self.account_id):
            self.login()

    # ---------- gateway ----------
    def _gw_headers(self):
        return {
            "accept": "application/json",
            "origin": self.base,
            "referer": self.base + "/",
            "x-access-token": self._access_token,
            "x-session-id": self._session_id,
        }

    def _gw(self, method, path, *, params=None, json=None, _retry=True):
        if self._access_token is None:
            self.login()
        resp = self.http.request(
            method, f"{self.gateway}/{path}", params=params, json=json,
            headers=self._gw_headers(),
        )
        if resp.status_code in (401, 403) and _retry:
            self.http.cookies.clear()
            self.login()
            return self._gw(method, path, params=params, json=json, _retry=False)
        if resp.status_code >= 400:
            hint = " (accountId was derived; try setting account_id)" if self.account_id_derived else ""
            body = (resp.text or "")[:300].replace("\n", " ")
            raise BiblioCommonsError(
                f"{self.library}: {method} {path} -> {resp.status_code}{hint} {body}".strip()
            )
        return resp.json()

    def _fetch_all_pages(self, path, extra, parse):
        """One pass over every page. Returns (records, count the library says it has)."""
        out, expected = [], None
        for page in range(1, MAX_PAGES + 1):
            params = {"accountId": self.account_id, "size": PAGE_SIZE, "page": page,
                      "locale": "en-CA", **extra}
            data = self._gw("GET", path, params=params)
            records, _cur, pages = parse(data)
            out.extend(records)
            if expected is None:
                pg = ((data.get("borrowing") or {}).get(path) or {}).get("pagination") or {}
                expected = pg.get("count")
            if self.on_progress:
                self.on_progress(path, page, pages)
            if page >= pages:
                break
            time.sleep(self.pause)
        return out, expected

    def _paged(self, path, extra, parse, id_of):
        """Fetch everything, and check we got as many items as the library says exist.

        Offset paging can skip an item if the list shifts between page requests, so when the
        counts disagree we fetch again and merge (by id). If it still disagrees, record a
        warning instead of silently showing an incomplete list.
        """
        self._ensure_login()  # accountId is needed to build the request, so log in first
        merged, expected = {}, None
        for _attempt in (1, 2):
            got, expected = self._fetch_all_pages(path, extra, parse)
            for rec in got:
                merged.setdefault(id_of(rec), rec)
            if expected is None or len(merged) >= int(expected):
                break
        if expected is not None and len(merged) < int(expected):
            self.warnings.append(
                f"{path}: the library reports {expected} but only {len(merged)} were received")
        return list(merged.values())

    def checkouts(self, card):
        return self._paged(
            "checkouts",
            # status "" = every status. Filtering to OUT hid COMING_DUE (and possibly overdue) items,
            # which are exactly the ones this dashboard exists to show.
            {"status": "", "sort": "status", "materialType": ""},
            lambda d: parse_checkouts(d, card, self.library),
            lambda r: r.checkout_id,
        )

    def holds(self, card):
        return self._paged("holds", {}, lambda d: parse_holds(d, card, self.library),
                           lambda r: r.hold_id)

    def renew(self, checkout_ids):
        """Renew one or more checkouts. Returns the raw response; re-fetch checkouts after."""
        self._ensure_login()
        return self._gw(
            "PATCH", "checkouts",
            params={"locale": "en-CA"},
            json={"accountId": self.account_id,
                  "checkoutIds": [str(i) for i in checkout_ids],
                  "renew": True},
        )

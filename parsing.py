"""Pure parsing of BiblioCommons gateway payloads. No network, no secrets."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

# Keys we have seen on records. Anything else is surfaced as "extra" so that fields
# which only appear in some states (e.g. a ready-for-pickup deadline) are not lost.
KNOWN_CHECKOUT_KEYS = {
    "actions", "barcode", "bibTitle", "branch", "callNumber", "checkInEnabled",
    "checkoutId", "copy", "digitalId", "downloadUrl", "downloadable", "dueDate",
    "fines", "format", "materialType", "metadataId", "status",
    "thirdPartyReaderUrl", "timesRenewed", "volume",
}
KNOWN_HOLD_KEYS = {
    "actions", "bibTitle", "expiryDate", "holdsId", "holdsPosition", "materialType",
    "metadataId", "pickupLocation", "status", "suspendEndDate",
    "holdPlacedDate", "itemId", "pickupByDate", "suspendStartDate",
}


def parse_date(value: Any) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _name(obj: Any) -> Optional[str]:
    return obj.get("name") if isinstance(obj, dict) else None


def _paging(block: dict) -> tuple[int, int]:
    pg = block.get("pagination") or {}
    return int(pg.get("page", 1) or 1), int(pg.get("pages", 1) or 1)


@dataclass
class Checkout:
    card: str
    library: str
    checkout_id: str
    title: str
    authors: list
    due: Optional[date]
    times_renewed: int
    actions: list
    material_type: str
    branch: Optional[str]
    fines: int
    extra_keys: list = field(default_factory=list)
    metadata_id: str = ""
    # Title-level numbers from the library's availability data (not per physical item).
    holds_waiting: Optional[int] = None   # the "heldCopies" figure: holds placed on this title
    copies_total: Optional[int] = None
    copies_available: Optional[int] = None
    status: str = ""   # the library's own label, e.g. OUT, COMING_DUE (others may exist)

    @property
    def renewable(self) -> bool:
        # Assumption: the server lists a renew action when renewing is possible.
        return any("renew" in a.lower() for a in self.actions)

    def days_left(self, today: date) -> Optional[int]:
        return None if self.due is None else (self.due - today).days


@dataclass
class Hold:
    card: str
    library: str
    hold_id: str
    title: str
    authors: list
    status: str
    position: Optional[int]
    pickup_location: Optional[str]
    expiry: Optional[date]
    suspend_end: Optional[date]
    suspend_start: Optional[date]
    pickup_by: Optional[date]
    placed: Optional[date]
    actions: list
    copies_total: Optional[int]
    copies_held: Optional[int]
    extra: dict = field(default_factory=dict)
    material_type: str = ""
    metadata_id: str = ""

    @property
    def is_ready(self) -> bool:
        return "READY" in self.status.upper()

    @property
    def deadline(self) -> Optional[date]:
        """The date that matters: pickup-by for ready holds, otherwise the hold's expiry."""
        return (self.pickup_by or self.expiry) if self.is_ready else self.expiry


def _records(payload: dict, kind: str) -> tuple[list, dict, dict]:
    ents = payload.get("entities") or {}
    recs = ents.get(kind) or {}
    bibs = ents.get("bibs") or {}
    block = (payload.get("borrowing") or {}).get(kind) or {}
    pairs = [(k, recs[k]) for k in (block.get("items") or []) if k in recs]
    if not pairs:  # fall back to whatever is in the entity store
        pairs = list(recs.items())
    return pairs, bibs, block


def parse_checkouts(payload: dict, card: str, library: str):
    pairs, bibs, block = _records(payload, "checkouts")
    out = []
    for key, rec in pairs:
        bib = bibs.get(rec.get("metadataId")) or {}
        info = bib.get("briefInfo") or {}
        avail = bib.get("availability") or {}
        out.append(Checkout(
            card=card,
            library=library,
            checkout_id=str(rec.get("checkoutId") or key),
            title=rec.get("bibTitle") or info.get("title") or "(untitled)",
            authors=list(info.get("authors") or []),
            due=parse_date(rec.get("dueDate")),
            times_renewed=int(rec.get("timesRenewed") or 0),
            actions=[str(a) for a in rec.get("actions") or []],
            material_type=rec.get("materialType") or "",
            branch=_name(rec.get("branch")),
            fines=int(rec.get("fines") or 0),
            extra_keys=sorted(set(rec) - KNOWN_CHECKOUT_KEYS),
            metadata_id=str(rec.get("metadataId") or bib.get("id") or ""),
            holds_waiting=avail.get("heldCopies"),
            copies_total=avail.get("totalCopies"),
            copies_available=avail.get("availableCopies"),
            status=str(rec.get("status") or ""),
        ))
    page, pages = _paging(block)
    return out, page, pages


def parse_holds(payload: dict, card: str, library: str):
    pairs, bibs, block = _records(payload, "holds")
    out = []
    for key, rec in pairs:
        bib = bibs.get(rec.get("metadataId")) or {}
        info = bib.get("briefInfo") or {}
        avail = bib.get("availability") or {}
        pos = rec.get("holdsPosition")
        out.append(Hold(
            card=card,
            library=library,
            hold_id=str(rec.get("holdsId") or key),
            title=rec.get("bibTitle") or info.get("title") or "(untitled)",
            authors=list(info.get("authors") or []),
            status=str(rec.get("status") or "UNKNOWN"),
            position=int(pos) if isinstance(pos, (int, float)) else None,
            pickup_location=_name(rec.get("pickupLocation")),
            expiry=parse_date(rec.get("expiryDate")),
            suspend_end=parse_date(rec.get("suspendEndDate")),
            suspend_start=parse_date(rec.get("suspendStartDate")),
            pickup_by=parse_date(rec.get("pickupByDate")),
            placed=parse_date(rec.get("holdPlacedDate")),
            actions=[str(a) for a in rec.get("actions") or []],
            copies_total=avail.get("totalCopies"),
            copies_held=avail.get("heldCopies"),
            extra={k: v for k, v in rec.items() if k not in KNOWN_HOLD_KEYS},
            material_type=rec.get("materialType") or "",
            metadata_id=str(rec.get("metadataId") or bib.get("id") or ""),
        ))
    page, pages = _paging(block)
    return out, page, pages

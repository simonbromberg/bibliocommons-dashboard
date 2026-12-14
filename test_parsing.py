"""Run with:  python test_parsing.py   (no network, no httpx needed)."""
from datetime import date

from parsing import parse_checkouts, parse_holds

CHECKOUTS = {
    "entities": {
        "bibs": {
            "B1": {"briefInfo": {"title": "Dune", "authors": ["Frank Herbert"]},
                   "availability": {"heldCopies": 3, "totalCopies": 5, "availableCopies": 0}},
            "B2": {"briefInfo": {"title": "Emma", "authors": ["Jane Austen"]}},
        },
        "checkouts": {
            "-111": {"checkoutId": "-111", "metadataId": "B1", "bibTitle": "Dune",
                     "dueDate": "2026-12-10", "timesRenewed": 1, "actions": ["renew"],
                     "materialType": "PHYSICAL", "branch": None, "fines": 0,
                     "status": "COMING_DUE", "surprise": 1},
            "-222": {"checkoutId": "-222", "metadataId": "B2", "bibTitle": "Emma",
                     "dueDate": "2026-12-01", "timesRenewed": 0, "actions": [],
                     "materialType": "PHYSICAL", "branch": {"name": "Maple"}, "fines": 0},
        },
    },
    "borrowing": {"checkouts": {"items": ["-222", "-111"],
                                "pagination": {"page": 1, "pages": 2, "count": 3, "limit": 2}}},
}

HOLDS = {
    "entities": {
        "bibs": {"B1": {"briefInfo": {"title": "Dune", "authors": []},
                        "availability": {"totalCopies": 5, "heldCopies": 9}}},
        "holds": {
            "h1": {"holdsId": "h1", "metadataId": "B1", "bibTitle": "Dune",
                   "status": "NOT_YET_AVAILABLE", "holdsPosition": 4, "materialType": "DIGITAL",
                   "pickupLocation": {"name": "Pierre Berton"}, "expiryDate": "2027-01-05",
                   "actions": ["cancel"]},
            "h2": {"holdsId": "h2", "metadataId": "B1", "bibTitle": "Dune",
                   "status": "READY_FOR_PICKUP", "pickupLocation": {"name": "Maple"},
                   "pickupByDate": "2026-12-12", "mystery": 7},
        },
    },
    "borrowing": {"holds": {"items": ["h1", "h2"], "pagination": {"page": 1, "pages": 1}}},
}


def test_checkouts():
    recs, page, pages = parse_checkouts(CHECKOUTS, "Card A", "vaughanpl")
    assert [r.checkout_id for r in recs] == ["-222", "-111"]  # order follows items[]
    emma, dune = recs
    assert dune.authors == ["Frank Herbert"] and dune.due == date(2026, 12, 10)
    assert dune.renewable and not emma.renewable
    assert dune.days_left(date(2026, 12, 8)) == 2 and emma.days_left(date(2026, 12, 8)) == -7
    assert emma.branch == "Maple" and dune.branch is None
    assert dune.extra_keys == ["surprise"]
    assert dune.status == "COMING_DUE" and emma.status == ""
    assert dune.metadata_id == "B1" and emma.metadata_id == "B2"
    assert (dune.holds_waiting, dune.copies_total, dune.copies_available) == (3, 5, 0)
    assert (emma.holds_waiting, emma.copies_total) == (None, None)  # no availability data -> unknown, not 0
    assert (page, pages) == (1, 2)


def test_holds():
    recs, page, pages = parse_holds(HOLDS, "Card A", "vaughanpl")
    h1, h2 = recs
    assert h1.metadata_id == "B1"
    assert h1.material_type == "DIGITAL" and h2.material_type == ""
    assert h1.position == 4 and h1.pickup_location == "Pierre Berton"
    assert h1.expiry == date(2027, 1, 5) and (h1.copies_total, h1.copies_held) == (5, 9)
    assert h2.position is None and h2.status == "READY_FOR_PICKUP"
    assert h2.pickup_by == date(2026, 12, 12) and h2.is_ready and h2.deadline == date(2026, 12, 12)
    assert h1.deadline == date(2027, 1, 5) and not h1.is_ready
    assert h2.extra == {"mystery": 7}  # unknown fields are surfaced, known ones promoted
    assert (page, pages) == (1, 1)


def test_empty_and_odd_payloads():
    assert parse_checkouts({}, "c", "l") == ([], 1, 1)
    assert parse_holds({"entities": {}, "borrowing": {}}, "c", "l") == ([], 1, 1)


if __name__ == "__main__":
    test_checkouts()
    test_holds()
    test_empty_and_odd_payloads()
    print("all parsing tests passed")

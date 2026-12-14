#!/usr/bin/env python3
"""Print holds and checkouts for every card in config.toml.

    python cli.py                 # report (suspended holds summarised)
    python cli.py --all           # also list every suspended hold
    python cli.py --vocab-only    # only status/action vocabulary (safe to paste)
    python cli.py --card "Label"  # a single card
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from client import BiblioCommonsClient
from config import load_config

HOLD_RANKS = {"IN_TRANSIT": 2, "NOT_YET_AVAILABLE": 3, "SUSPENDED": 4}


def hold_rank(h):
    return 0 if h.is_ready else HOLD_RANKS.get(h.status.upper(), 1)  # unknown sorts high


def d(x):
    return x.isoformat() if x else "?"


def print_holds(holds, show_suspended):
    suspended = [h for h in holds if h.status == "SUSPENDED"]
    shown = holds if show_suspended else [h for h in holds if h.status != "SUSPENDED"]
    print(f"\n=== HOLDS ({len(holds)} total, {len(suspended)} suspended) ===")
    shown = sorted(shown, key=lambda h: (hold_rank(h), h.deadline or date.max,
                                         h.position or 9999, h.title.lower()))
    last = None
    for h in shown:
        if h.status != last:
            print(f"\n-- {h.status} --")
            last = h.status
        pos = f"#{h.position}" if h.position else "-"
        if h.is_ready:
            when = f"PICK UP BY {d(h.deadline)}"
        elif h.status == "SUSPENDED":
            when = f"paused until {d(h.suspend_end)}"
        else:
            when = f"expires {d(h.expiry)}"
        extra = f"  extra={h.extra}" if h.extra else ""
        print(f"  [{h.card}] {h.title[:55]}  pos {pos}  pickup: {h.pickup_location or '?'}  {when}{extra}")
    if suspended and not show_suspended:
        print(f"\n({len(suspended)} suspended holds hidden; use --all to list them)")


def print_checkouts(checkouts, today, soon):
    print(f"\n=== CHECKED OUT ({len(checkouts)}) ===")
    for c in sorted(checkouts, key=lambda c: c.due or date.max):
        left = c.days_left(today)
        if left is None:
            flag, when = "", "?"
        else:
            flag = "OVERDUE" if left < 0 else ("DUE SOON" if left <= soon else "")
            when = f"{d(c.due)} ({left:+d}d)"
        renew = "can renew" if c.renewable else "no renew"
        wait = f"  WAITING: {c.holds_waiting}" if c.holds_waiting else ""
        wait += f"  [{c.status}]" if c.status and c.status != "OUT" else ""
        print(f"  {flag:<9}{when:<20}[{c.card}] {c.title[:50]}  renewed {c.times_renewed}x, {renew}{wait}")


def print_vocabulary(holds, checkouts):
    print("\n--- vocabulary (safe to paste) ---")
    print("hold statuses:", dict(Counter(h.status for h in holds)))
    print("hold actions:", sorted({a for h in holds for a in h.actions}))
    print("hold extra keys:", sorted({k for h in holds for k in h.extra}))
    print("checkout actions:", sorted({a for c in checkouts for a in c.actions}))
    print("checkout statuses:", dict(Counter(c.status for c in checkouts)))
    print("checkout extra keys:", sorted({k for c in checkouts for k in c.extra_keys}))
    print("checkout material types:", dict(Counter(c.material_type for c in checkouts)))
    print("checkout renewable:", dict(Counter(c.renewable for c in checkouts)))
    import re
    with_holds = sum(1 for x in checkouts if x.holds_waiting)
    print(f"checkouts with holds waiting: {with_holds} of {len(checkouts)}")
    # Sanity check on what the 'heldCopies' number means: if it is the queue length for the title,
    # every waiting hold's position must be <= it.
    pairs = [(h.position, h.copies_held) for h in holds if h.position and h.copies_held is not None]
    ok = sum(1 for p, n in pairs if p <= n)
    print(f"hold position <= title hold count: {ok} of {len(pairs)}")
    print("record id shapes:", dict(Counter(re.sub(r"\d", "d", x.metadata_id) for x in [*holds, *checkouts])))
    print("checkout times renewed:", dict(sorted(Counter(c.times_renewed for c in checkouts).items())))


def find_mode(cards, text, only=None):
    """Compare what the library returns raw against what we parse, looking for one title."""
    needle = text.lower()
    for card in cards:
        if only and card["label"] != only:
            continue
        print(f"\n=== {card['label']} ({card['library']}) ===")
        try:
            cl = BiblioCommonsClient(card["library"], card["name"], card["pin"], account_id=card.get("account_id"))
            cl.login()
            for status in ("OUT", ""):
                ids_seen, item_ids, ent_ids, expected, hits = [], [], [], None, []
                for page in range(1, 30):
                    data = cl._gw("GET", "checkouts", params={
                        "accountId": cl.account_id, "size": 25, "page": page, "locale": "en-CA",
                        "status": status, "sort": "status", "materialType": ""})
                    block = data["borrowing"]["checkouts"]
                    recs = data["entities"]["checkouts"]
                    expected = expected or block["pagination"].get("count")
                    items = list(block.get("items") or [])
                    item_ids += items; ent_ids += list(recs)
                    for pos, key in enumerate(items):
                        rec = recs.get(key) or {}
                        ids_seen.append(key)
                        if needle in str(rec.get("bibTitle", "")).lower():
                            hits.append((page, pos, key in recs, rec))
                    if page >= block["pagination"].get("pages", 1):
                        break
                label = f"status={status or '(all)'}"
                print(f"{label}: library says {expected} | items listed {len(item_ids)} "
                      f"({len(set(item_ids))} unique) | records {len(ent_ids)} ({len(set(ent_ids))} unique)")
                print(f"   listed but no record: {len(set(item_ids) - set(ent_ids))} | "
                      f"record but not listed: {len(set(ent_ids) - set(item_ids))}")
                for page, pos, has_rec, rec in hits:
                    print(f"   MATCH page {page} #{pos}: {rec.get('bibTitle')!r} status={rec.get('status')} "
                          f"material={rec.get('materialType')} due={rec.get('dueDate')} record_present={has_rec}")
                if not hits:
                    print(f"   no title containing {text!r} in this response")
            # and what our normal path returns for this card
            mine = [x for x in cl.checkouts(card["label"]) if needle in x.title.lower()]
            print(f"our normal fetch: {len(mine)} match(es)" + "".join(
                f" | {x.title!r} {x.material_type} due {x.due}" for x in mine), "| warnings:", cl.warnings or "none")
        except Exception as e:
            print("ERROR", e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--card", help="only this card label")
    ap.add_argument("--all", action="store_true", help="list suspended holds too")
    ap.add_argument("--vocab-only", action="store_true")
    ap.add_argument("--find", metavar="TITLE", help="diagnose a missing checkout by title (checks every card)")
    args = ap.parse_args()

    cfg, cards = load_config(args.config)
    if args.find:
        return find_mode(cards, args.find, args.card)
    soon = int(cfg.get("due_soon_days", 3))
    today = datetime.now(ZoneInfo(cfg.get("timezone", "America/Toronto"))).date()

    holds, checkouts, errors = [], [], []
    for c in cards:
        if args.card and c["label"] != args.card:
            continue
        try:
            client = BiblioCommonsClient(c["library"], c["name"], c["pin"],
                                         account_id=c.get("account_id"))
            client.login()
            checkouts += client.checkouts(c["label"])
            holds += client.holds(c["label"])
            print(f"ok: {c['label']} ({c['library']})"
                  + (" [accountId derived]" if client.account_id_derived else ""))
        except Exception as e:  # keep going: one bad card shouldn't hide the others
            errors.append(f"{c['label']}: {e}")

    if not args.vocab_only:
        print_holds(holds, args.all)
        print_checkouts(checkouts, today, soon)
    print_vocabulary(holds, checkouts)
    for e in errors:
        print("ERROR", e, file=sys.stderr)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()

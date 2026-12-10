"""Load config.toml (cards + options)."""
from __future__ import annotations

import os
import sys
import tomllib


def load_config(path):
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cards, seen = [], set()
    for c in cfg.get("cards", []):
        label = c.get("label")
        if not label or label in seen:
            sys.exit(f"Each card needs a unique label (problem with {label!r})")
        seen.add(label)
        pin = c.get("pin") or os.environ.get(c.get("pin_env", ""), "")
        if not pin:
            sys.exit(f"Card {label!r}: set pin or pin_env (and export it)")
        cards.append({**c, "pin": pin})
    if not cards:
        sys.exit("No [[cards]] found in the config")
    return cfg, cards

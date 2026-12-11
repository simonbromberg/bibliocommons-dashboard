# Library dashboard

One page showing the holds and checkouts for every BiblioCommons library card you own
(Vaughan, Toronto, or any other BiblioCommons library): what's ready to pick up, what's due
soon, and one-click renew.

It logs in to each library the same way the library's website does, using undocumented
endpoints. They can change without notice. Personal, low-volume use only.

## Setup

    cp config.example.toml config.toml
    chmod 600 config.toml        # it holds your PINs
    # edit config.toml: one [[cards]] block per card

`config.toml` is git-ignored. Never commit it.

## Run locally

    python3 -m venv .venv
    ./.venv/bin/python -m pip install -r requirements.txt
    ./.venv/bin/python server.py          # http://127.0.0.1:8787

Command-line report instead of the web page: `./.venv/bin/python cli.py`
(`--vocab-only` prints only statuses/actions, which is safe to paste into a bug report).

## Run in Docker (home server)

    docker compose up -d --build
    docker compose logs -f

The port is published on 127.0.0.1 only. There is no login, so do not expose it any wider.

### Remote access with Tailscale

    sudo tailscale serve --bg 8787
    tailscale serve status

Needs HTTPS enabled for your tailnet in the Tailscale admin console. The page is then at the
`https://<machine>.<tailnet>.ts.net` address that `tailscale serve status` prints.

## Updating

    git pull
    docker compose up -d --build

## Refresh behaviour

- On startup, then every `refresh_minutes` (default 720) as a backstop.
- When you open the page and the data is older than `stale_minutes` (default 180).
- "Refresh now" at any time (minimum 30 s between manual refreshes).

Each title links to its catalog page via `record_url_template` (see `config.example.toml`).

A card that fails to log in is retried at most once per stale window, not on every page load.

## Tests (no network needed)

    python3 test_parsing.py

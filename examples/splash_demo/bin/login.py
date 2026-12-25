"""One-time Globus logins for the laptop that drives SPLASH.

SPLASH needs two separate Globus tokens:
  1. Globus Compute (submits agent tasks to the endpoints)
  2. Academy cloud exchange (message passing between laptop and agents)

Each prompts for an auth code only if no valid token is cached. Then the
script lists your endpoints as a smoke test.

    python examples/splash_demo/bin/login.py
"""

from __future__ import annotations


def main() -> None:
    from globus_compute_sdk import Client

    print("== Globus Compute login ==")
    gcc = Client()
    endpoints = gcc.get_endpoints()
    print(f"OK: {len(endpoints)} endpoint(s) visible to this identity")
    for ep in endpoints:
        name = ep.get("name") or ep.get("display_name")
        print(f"  {ep.get('uuid')}  {name}  {ep.get('status', '')}")

    print("\n== Academy cloud exchange login ==")
    from academy.exchange.cloud.login import get_auth_headers

    headers = get_auth_headers("globus")
    print("OK: exchange token acquired" if headers.get("Authorization") else "FAILED: no token")


if __name__ == "__main__":
    main()

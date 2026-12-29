"""Measure the bid list through the real HTTP API. Needs the demo data (10,000 bids).

python scripts/benchmark.py http://127.0.0.1:3000
"""

import statistics
import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:3000"
CASES = {
    "default list": {},
    "all 10,000, by value": {"closing": "all", "sort": "estimated_value", "descending": "true"},
    "last page": {"closing": "all", "page": 200},
    "search 'chair'": {"q": "chair", "closing": "all"},
    "search 'स्कूल'": {"q": "स्कूल", "closing": "all"},
    "several filters": {"state": "Gujarat", "bid_type": "product", "status": "NEW", "closing": "7d"},
    "200 rows": {"closing": "all", "page_size": 200},
}

with httpx.Client(base_url=BASE, headers={"X-Requested-With": "gem-bids"}, timeout=30) as client:
    login = {"email": "executive@example.com", "password": "demo-password-123"}
    client.post("/api/auth/login", json=login).raise_for_status()
    total = client.get("/api/bids", params={"closing": "all"}).json()["total"]
    print(f"{total:,} bids at {BASE}\n{'case':<24}{'matches':>9}{'median ms':>11}{'p95 ms':>9}{'max ms':>9}")
    worst = 0.0
    for name, params in CASES.items():
        times = []
        for _ in range(40):
            start = time.perf_counter()
            response = client.get("/api/bids", params={"page_size": 50, **params})
            times.append((time.perf_counter() - start) * 1000)
            response.raise_for_status()
        times.sort()
        worst = max(worst, times[-1])
        median, p95 = statistics.median(times), times[int(len(times) * 0.95) - 1]
        print(f"{name:<24}{response.json()['total']:>9,}{median:>11.0f}{p95:>9.0f}{times[-1]:>9.0f}")
    print(f"\nSlowest request: {worst:.0f} ms. Target: under 500 ms. {'PASS' if worst < 500 else 'FAIL'}")
    sys.exit(worst >= 500)

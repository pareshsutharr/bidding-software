"""A stand-in for Apify in browser tests: `python -m tests.fake_apify 4010`, and APIFY_URL=http://127.0.0.1:4010.

It costs nothing and invents the bids. A keyword with "slow" in it goes on until it is stopped, and one with
"blocked" in it ends like a run that GeM did not let in. When asked for one bid number (Tender Tracker), its
last digit says at which stage the bid is, see STAGES.
"""

import gzip
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from typing import Any
from urllib.parse import parse_qs, urlsplit

RUNS: dict[str, dict[str, Any]] = {}
NUMBERS = count(int(time.time() * 10) % 10**9 * 10)
STAGES = {"1": "Technical evaluation", "2": "Financial evaluation", "3": "Awarded"}  # 5: it is not found
SECONDS = 4  # one run, with a new bid every second


def bid(word: str, index: int) -> dict[str, Any]:
    ends = datetime.now(UTC).replace(microsecond=0) + timedelta(days=9 + index)
    number = next(NUMBERS)
    return {
        "bidNumber": f"GEM/2026/B/{number}",
        "bidKind": "bid",
        "items": f"{word} model {index + 1}",
        "quantity": 10 * (index + 1),
        "ministry": "Ministry of Testing",
        "department": "Department of Tests",
        "startAt": "2026-12-20T17:00:00+05:30",
        "endAt": ends.isoformat(),
        "status": "open",
        "url": f"https://bidplus.gem.gov.in/showbidDocument/{number}",
        "detailsParsed": True,
        "emdRequired": True,
        "emdAmount": 18960,
        "requiredDocumentsText": "Experience Criteria,Bidder Turnover,Certificate (Requested in ATC)",
        "boqLineItems": [{"itemNumber": "1", "title": word, "quantity": "10", "unit": "pieces"}],
    }


def one_bid(number: str) -> list[dict[str, Any]]:
    stage = STAGES.get(number[-1], "Not evaluated")
    return [] if number[-1] == "5" else [{"bidNumber": number, "status": "closed", "evaluationStage": stage}]


def rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    if run["number"]:
        run["rows"] = one_bid(run["number"])
        return run["rows"]
    if "blocked" in run["word"]:
        return []
    due = min(3, int(time.time() - run["at"])) if run["status"] == "RUNNING" else len(run["rows"])
    while len(run["rows"]) < due:
        run["rows"].append(bid(run["word"], len(run["rows"])))
    return run["rows"]


def shown(run_id: str) -> dict[str, Any]:
    run = RUNS[run_id]
    if run["status"] == "RUNNING" and "slow" not in run["word"] and time.time() - run["at"] > SECONDS:
        rows(run)
        run["status"] = "SUCCEEDED"
    started = datetime.fromtimestamp(run["at"], UTC).isoformat()
    counts = {"bid": len(run["rows"])}
    return {
        "id": run_id,
        "actId": "act",
        "userId": "user",
        "startedAt": started,
        "status": run["status"],
        "meta": {"origin": "API"},
        "stats": {"restartCount": 0, "resurrectCount": 0, "computeUnits": 0},
        "options": {"build": "latest", "timeoutSecs": 3600, "memoryMbytes": 1024, "diskMbytes": 2048},
        "buildId": "build",
        "defaultKeyValueStoreId": run_id,
        "defaultDatasetId": run_id,
        "defaultRequestQueueId": run_id,
        "buildNumber": "0.0.1",
        "containerUrl": "https://example.com",
        "usageTotalUsd": 0.005 + 0.004 * len(run["rows"]),
        "chargedEventCounts": counts,
        "accountedChargedEventCounts": counts,
    }


class Handler(BaseHTTPRequestHandler):
    def answer(self, body: Any, code: int = 200, **headers: int) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Apify-Pagination-Desc", "false")
        for name, value in headers.items():
            self.send_header(f"X-Apify-Pagination-{name.title()}", str(value))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        parts = urlsplit(self.path).path.split("/")
        if parts[-1] == "runs":
            if self.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            run_id = f"run{next(NUMBERS)}"
            asked = json.loads(body)
            RUNS[run_id] = {"word": asked.get("keyword", ""), "number": asked.get("bidNumber")}
            RUNS[run_id] |= {"at": time.time(), "status": "RUNNING", "rows": []}
            return self.answer({"data": shown(run_id)}, 201)
        RUNS[parts[3]]["status"] = "ABORTED"
        return self.answer({"data": shown(parts[3])})

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        kind, run_id = url.path.split("/")[2:4]
        if kind == "actor-runs":
            return self.answer({"data": shown(run_id)})
        if kind == "key-value-stores":
            blocked = "blocked" in RUNS[run_id]["word"]
            return self.answer({"reasonCode": "sourceBlocked"} if blocked else {"stopReason": "complete"})
        query = parse_qs(url.query)
        offset, limit = int(query.get("offset", ["0"])[0]), int(query.get("limit", ["50"])[0])
        found = rows(RUNS[run_id])
        page = found[offset : offset + limit]
        return self.answer(page, total=len(found), offset=offset, count=len(page), limit=limit)

    def log_message(self, *args: object) -> None: ...


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()

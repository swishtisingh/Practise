"""Streaming API access-log parser, summaries, latency percentiles, and alerts."""

import io
import re
from collections import Counter, defaultdict, deque
from datetime import datetime
from itertools import islice

import numpy as np


_LOG_PATTERN = re.compile(
    r"^(?P<timestamp>\S+)\s+(?P<method>\S+)\s+(?P<path>\S+)\s+"
    r"(?P<status>\d{3})\s+(?P<latency>\d+)ms\s+client=(?P<client>\S+)\s*$"
)
_CLAIM_ID_PATTERN = re.compile(r"^(/api/claims)/\d+$")


def parse_line(line):
    """Parse one access-log line, returning None if any field is malformed."""
    match = _LOG_PATTERN.fullmatch(line.strip())
    if match is None:
        return None
    try:
        timestamp_text = match.group("timestamp")
        timestamp = datetime.strptime(timestamp_text, "%Y-%m-%dT%H:%M:%SZ")
        status = int(match.group("status"))
        latency = int(match.group("latency"))
    except (ValueError, OverflowError):
        return None
    return {
        "timestamp": timestamp,
        "method": match.group("method"),
        "path": match.group("path"),
        "status": status,
        "latency_ms": latency,
        "client": match.group("client"),
    }


def iter_requests(stream):
    """Yield valid parsed requests from a text stream, one line at a time."""
    for line in stream:
        record = parse_line(line)
        if record is not None:
            yield record


def chunked(iterable, size):
    """Yield successive lists of up to size items from an iterable."""
    if size <= 0:
        raise ValueError("size must be a positive integer")
    iterator = iter(iterable)
    while chunk := list(islice(iterator, size)):
        yield chunk


class ApiLogAnalyser:
    def __init__(self, stream):
        self._total_lines = 0
        self._parsed_lines = 0
        self._status_counts = Counter()
        self._latencies = defaultdict(list)
        self._burst_alerts = []
        windows = defaultdict(deque)
        alert_active = defaultdict(bool)

        for line in stream:
            self._total_lines += 1
            record = parse_line(line)
            if record is None:
                continue

            self._parsed_lines += 1
            self._status_counts[record["status"]] += 1
            endpoint = _CLAIM_ID_PATTERN.sub(r"\1/{id}", record["path"])
            self._latencies[endpoint].append(record["latency_ms"])

            client = record["client"]
            window = windows[client]
            timestamp = record["timestamp"]
            while window and (timestamp - window[0]).total_seconds() >= 10:
                window.popleft()
            window.append(timestamp)
            if len(window) > 5 and not alert_active[client]:
                self._burst_alerts.append(
                    {"client": client, "timestamp": timestamp, "requests_in_window": len(window)}
                )
                alert_active[client] = True
            elif len(window) <= 5:
                alert_active[client] = False

    def stats(self):
        return {
            "total_lines": self._total_lines,
            "parsed_lines": self._parsed_lines,
            "malformed_lines": self._total_lines - self._parsed_lines,
        }

    def top_status_codes(self, n):
        return self._status_counts.most_common(n)

    def p95_latency_by_endpoint(self):
        return {
            endpoint: float(np.percentile(values, 95))
            for endpoint, values in sorted(self._latencies.items())
        }

    def burst_alerts(self):
        return list(self._burst_alerts)


def main():
    demo_stream = io.StringIO(
        "2026-11-18T10:00:01Z GET /api/claims 200 123ms client=10.0.0.5\n"
        "this line is broken\n"
        "2026-11-18T10:00:02Z GET /api/claims/17 404 12ms client=10.0.0.9\n"
    )
    print("StringIO iter_requests demo:", list(iter_requests(demo_stream)))

    with open("section_b/api_access.log", encoding="utf-8") as log_file:
        analyser = ApiLogAnalyser(log_file)
    print("Stats:", analyser.stats())
    print("Top status codes:", analyser.top_status_codes(5))
    print("P95 latency by endpoint:", analyser.p95_latency_by_endpoint())
    print("Burst alerts:", analyser.burst_alerts())


if __name__ == "__main__":
    main()

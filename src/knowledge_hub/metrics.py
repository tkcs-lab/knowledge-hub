"""A tiny Prometheus text exposition (plan 3.2). Labels come from fixed sets only.

Never put a sub, audience, email or document id in a label. Tool names are the registered ones;
every other label value is checked against a closed set and falls back to ``other``.
"""

from __future__ import annotations

import re
import threading

TOOL_OUTCOMES = frozenset({"ok", "error", "internal", "rate_limited", "denied", "budget"})
TOOL_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
REJECTION_CODES = frozenset(
    {
        "bearer_unknown", "bearer_resource", "missing_credentials", "bad_body", "bad_content_length",
        "too_large", "disconnected",
    }
)  # fmt: skip
WRITE_FAILURE_REASONS = frozenset({"refused"})
RENDITION_STATES = frozenset({"passed", "degraded", "failed"})
RECOVERY_OUTCOMES = frozenset({"recovered", "not_recovered"})
ENRICHMENT_STATUSES = frozenset({"none", "complete", "limited", "failed"})
ENRICHMENT_OUTCOMES = frozenset(
    {
        "described", "too_small", "no_image", "not_attempted", "budget", "forbidden_destination",
        "unreachable", "timeout", "bad_response", "model_mismatch", "upstream_status", "truncated", "empty",
    }
)  # fmt: skip
ENRICHMENT_TOKEN_KINDS = frozenset({"prompt", "completion"})
ENRICHMENT_BUCKETS = (1.0, 2.0, 5.0, 10.0, 20.0, 40.0, 80.0, 160.0)
UPLOAD_RESULTS = frozenset({"ok", "refused", "too_large", "unsupported", "busy", "unavailable"})
SIGNIN_RESULTS = frozenset({"ok", "refused", "no_access", "error"})
DOWNLOAD_RESULTS = frozenset({"ok", "not_found", "limited"})
ROUTE_RE = re.compile(r"^/api/v1/[a-z0-9_/{}]*$")
JOB_STATES = ("queued", "running", "done", "failed")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._calls: dict[tuple[str, str], int] = {}
            self._rejections: dict[str, int] = {}
            self._write_failures: dict[tuple[str, str], int] = {}
            self._usage_dropped = 0
            self._directory_age: float | None = None
            self._seconds: dict[str, list[float]] = {}  # tool -> [sum, count]
            self._buckets: dict[str, list[int]] = {}
            self._renditions: dict[str, int] = {}
            self._recoveries: dict[str, int] = {}
            self._conversion = [0.0, 0]  # [sum, count]
            self._enrichments: dict[str, int] = {}
            self._enrichment_pictures: dict[str, int] = {}
            self._enrichment_tokens: dict[str, int] = {}
            self._enrichment_seconds = [0.0, 0]  # [sum, count]
            self._enrichment_buckets = [0] * len(ENRICHMENT_BUCKETS)
            self._uploads: dict[str, int] = {}
            self._keyword_fallback = 0
            self._signins: dict[str, int] = {}
            self._downloads: dict[str, int] = {}
            self._web_requests: dict[tuple[str, int], int] = {}

    def tool_call(self, tool: str, outcome: str, seconds: float) -> None:
        outcome = outcome if outcome in TOOL_OUTCOMES else "error"
        with self._lock:
            self._calls[(tool, outcome)] = self._calls.get((tool, outcome), 0) + 1
            acc = self._seconds.setdefault(tool, [0.0, 0])
            acc[0] += seconds
            acc[1] += 1
            counts = self._buckets.setdefault(tool, [0] * len(TOOL_BUCKETS))
            for i, bound in enumerate(TOOL_BUCKETS):
                if seconds <= bound:
                    counts[i] += 1

    def auth_rejection(self, code: str) -> None:
        code = code if code in REJECTION_CODES else "other"
        with self._lock:
            self._rejections[code] = self._rejections.get(code, 0) + 1

    def agent_write_failure(self, tool: str, reason: str) -> None:
        reason = reason if reason in WRITE_FAILURE_REASONS else "other"
        with self._lock:
            self._write_failures[(tool, reason)] = self._write_failures.get((tool, reason), 0) + 1

    def rendition_final(self, state: str) -> None:
        state = state if state in RENDITION_STATES else "other"
        with self._lock:
            self._renditions[state] = self._renditions.get(state, 0) + 1

    def text_recovery(self, outcome: str) -> None:
        outcome = outcome if outcome in RECOVERY_OUTCOMES else "other"
        with self._lock:
            self._recoveries[outcome] = self._recoveries.get(outcome, 0) + 1

    def conversion_seconds(self, seconds: float) -> None:
        with self._lock:
            self._conversion[0] += max(0.0, float(seconds))
            self._conversion[1] += 1

    def enrichment_final(self, status: str) -> None:
        status = status if status in ENRICHMENT_STATUSES else "other"
        with self._lock:
            self._enrichments[status] = self._enrichments.get(status, 0) + 1

    def enrichment_picture(self, outcome: str, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        """One picture of an answer: its outcome and the tokens the model used."""
        outcome = outcome if outcome in ENRICHMENT_OUTCOMES else "other"
        with self._lock:
            self._enrichment_pictures[outcome] = self._enrichment_pictures.get(outcome, 0) + 1
            for kind, n in (("prompt", prompt_tokens), ("completion", completion_tokens)):
                if kind in ENRICHMENT_TOKEN_KINDS and n > 0:
                    self._enrichment_tokens[kind] = self._enrichment_tokens.get(kind, 0) + int(n)

    def enrichment_seconds(self, seconds: float) -> None:
        """Seconds of one described or failed picture."""
        seconds = max(0.0, float(seconds))
        with self._lock:
            self._enrichment_seconds[0] += seconds
            self._enrichment_seconds[1] += 1
            for i, bound in enumerate(ENRICHMENT_BUCKETS):
                if seconds <= bound:
                    self._enrichment_buckets[i] += 1

    def upload_result(self, result: str) -> None:
        result = result if result in UPLOAD_RESULTS else "other"
        with self._lock:
            self._uploads[result] = self._uploads.get(result, 0) + 1

    def search_keyword_fallback(self) -> None:
        with self._lock:
            self._keyword_fallback += 1

    def web_signin(self, result: str) -> None:
        result = result if result in SIGNIN_RESULTS else "error"
        with self._lock:
            self._signins[result] = self._signins.get(result, 0) + 1

    def download(self, result: str) -> None:
        """An original download attempt: ``ok``, ``not_found`` or ``limited`` (slots taken)."""
        result = result if result in DOWNLOAD_RESULTS else "not_found"
        with self._lock:
            self._downloads[result] = self._downloads.get(result, 0) + 1

    def web_request(self, route: str, status: int) -> None:
        """A REST answer; ``route`` is the registered path template (never a concrete id)."""
        route = route if ROUTE_RE.fullmatch(route) else "other"
        with self._lock:
            self._web_requests[(route, status)] = self._web_requests.get((route, status), 0) + 1

    def usage_dropped(self, n: int) -> None:
        with self._lock:
            self._usage_dropped += n

    def directory_age(self) -> float | None:
        with self._lock:
            return self._directory_age

    def directory_snapshot_age(self, seconds: float) -> None:
        with self._lock:
            self._directory_age = max(0.0, float(seconds))

    def render(self, job_states: dict[str, int] | None = None) -> str:
        out: list[str] = []

        def block(name: str, kind: str, help_: str, rows: list[tuple[str, float | int]]) -> None:
            out.append(f"# HELP {name} {help_}")
            out.append(f"# TYPE {name} {kind}")
            out.extend(f"{label} {value}" for label, value in rows)

        with self._lock:
            calls = sorted(self._calls.items())
            rejections = sorted(self._rejections.items())
            seconds = sorted(self._seconds.items())
            buckets = {t: list(c) for t, c in self._buckets.items()}
            failures = sorted(self._write_failures.items())
            renditions = sorted(self._renditions.items())
            recoveries = sorted(self._recoveries.items())
            conv_sum, conv_count = self._conversion
            uploads = sorted(self._uploads.items())
            enrichments = sorted(self._enrichments.items())
            enrichment_pictures = sorted(self._enrichment_pictures.items())
            enrichment_tokens = sorted(self._enrichment_tokens.items())
            enr_sum, enr_count = self._enrichment_seconds
            enr_buckets = list(self._enrichment_buckets)
            dropped = self._usage_dropped
            fallback = self._keyword_fallback
            signins = sorted(self._signins.items())
            downloads = sorted(self._downloads.items())
            web_requests = sorted(self._web_requests.items())
            directory_age = self._directory_age
        block(
            "kh_tool_calls_total",
            "counter",
            "Tool calls by tool and outcome.",
            [(f'kh_tool_calls_total{{tool="{_escape(t)}",outcome="{o}"}}', n) for (t, o), n in calls],
        )
        block(
            "kh_auth_rejections_total",
            "counter",
            "Refused requests by reason.",
            [(f'kh_auth_rejections_total{{code="{c}"}}', n) for c, n in rejections],
        )
        block(
            "kh_agent_write_failures_total",
            "counter",
            "Failed agent writes by tool and reason.",
            [
                (f'kh_agent_write_failures_total{{tool="{_escape(t)}",reason="{r}"}}', n)
                for (t, r), n in failures
            ],
        )
        block(
            "kh_usage_events_dropped_total",
            "counter",
            "Usage events dropped before they were stored.",
            [("kh_usage_events_dropped_total", dropped)],
        )
        block(
            "kh_search_keyword_fallback_total",
            "counter",
            "Searches answered by keyword only because the embedder failed.",
            [("kh_search_keyword_fallback_total", fallback)],
        )
        out.append("# HELP kh_tool_seconds Tool call latency.")
        out.append("# TYPE kh_tool_seconds histogram")
        for t, a in seconds:
            for bound, n in zip(TOOL_BUCKETS, buckets.get(t, [0] * len(TOOL_BUCKETS)), strict=True):
                out.append(f'kh_tool_seconds_bucket{{tool="{_escape(t)}",le="{bound!r}"}} {n}')
            out.append(f'kh_tool_seconds_bucket{{tool="{_escape(t)}",le="+Inf"}} {int(a[1])}')
        out.extend(f'kh_tool_seconds_sum{{tool="{_escape(t)}"}} {round(a[0], 6)}' for t, a in seconds)
        out.extend(f'kh_tool_seconds_count{{tool="{_escape(t)}"}} {int(a[1])}' for t, a in seconds)
        block(
            "kh_renditions_total",
            "counter",
            "Finished renditions by final state.",
            [(f'kh_renditions_total{{state="{s}"}}', n) for s, n in renditions],
        )
        block(
            "kh_text_recovery_total",
            "counter",
            "Conversions that read broken PDF pages by OCR, by outcome.",
            [(f'kh_text_recovery_total{{outcome="{o}"}}', n) for o, n in recoveries],
        )
        block(
            "kh_conversion_seconds_sum",
            "counter",
            "Seconds spent in converter calls.",
            [("kh_conversion_seconds_sum", round(conv_sum, 6))],
        )
        block(
            "kh_conversion_seconds_count",
            "counter",
            "Converter calls timed.",
            [("kh_conversion_seconds_count", int(conv_count))],
        )
        block(
            "kh_enrichment_total",
            "counter",
            "Picture description runs by status.",
            [(f'kh_enrichment_total{{status="{s}"}}', n) for s, n in enrichments],
        )
        block(
            "kh_enrichment_pictures_total",
            "counter",
            "Pictures of description runs by outcome.",
            [(f'kh_enrichment_pictures_total{{outcome="{o}"}}', n) for o, n in enrichment_pictures],
        )
        block(
            "kh_enrichment_tokens_total",
            "counter",
            "Model tokens used by picture descriptions.",
            [(f'kh_enrichment_tokens_total{{kind="{k}"}}', n) for k, n in enrichment_tokens],
        )
        out.append("# HELP kh_enrichment_seconds Seconds per described or failed picture.")
        out.append("# TYPE kh_enrichment_seconds histogram")
        for bound, n in zip(ENRICHMENT_BUCKETS, enr_buckets, strict=True):
            out.append(f'kh_enrichment_seconds_bucket{{le="{bound!r}"}} {n}')
        out.append(f'kh_enrichment_seconds_bucket{{le="+Inf"}} {int(enr_count)}')
        out.append(f"kh_enrichment_seconds_sum {round(enr_sum, 6)}")
        out.append(f"kh_enrichment_seconds_count {int(enr_count)}")
        block(
            "kh_uploads_total",
            "counter",
            "Upload requests by result.",
            [(f'kh_uploads_total{{result="{r}"}}', n) for r, n in uploads],
        )
        block(
            "kh_web_signins_total",
            "counter",
            "Browser sign-ins by result.",
            [(f'kh_web_signins_total{{result="{r}"}}', n) for r, n in signins],
        )
        block(
            "kh_downloads_total",
            "counter",
            "Original downloads of the browser application by result.",
            [(f'kh_downloads_total{{result="{r}"}}', n) for r, n in downloads],
        )
        block(
            "kh_web_requests_total",
            "counter",
            "REST answers of the browser application by route and status.",
            [
                (f'kh_web_requests_total{{route="{_escape(r)}",status="{st}"}}', n)
                for (r, st), n in web_requests
            ],
        )
        if directory_age is not None:
            block(
                "kh_directory_snapshot_age_seconds",
                "gauge",
                "Age of the adopted directory snapshot in seconds.",
                [("kh_directory_snapshot_age_seconds", round(directory_age, 3))],
            )
        if job_states is not None:
            block(
                "kh_index_jobs",
                "gauge",
                "Index jobs by state.",
                [(f'kh_index_jobs{{state="{s}"}}', job_states.get(s, 0)) for s in JOB_STATES],
            )
        return "\n".join(out) + "\n"


METRICS = Metrics()

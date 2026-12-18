"""OpenTelemetry for the Platform API and the Connector Hub.

Turned on by the standard OTel environment variables the chart sets when
observability is enabled (OTEL_EXPORTER_OTLP_ENDPOINT, OTEL_SERVICE_NAME,
OTEL_RESOURCE_ATTRIBUTES). Without them everything here is a cheap no-op, so
tests and development run without a collector.

What it sets up:
- traces for every API request (FastAPI) and every outgoing HTTP call (httpx),
  exported over OTLP/HTTP;
- metrics over OTLP/HTTP (the gateway spend gauges in observability.py);
- W3C trace context in and out. Baggage is read from incoming requests (so
  posterra.* entries become span attributes) but never injected into outgoing
  calls, because those include SaaS systems and model providers;
- one JSON log line per record with trace_id and span_id, so logs and traces
  join up in Loki or the AIOps platform;
- an X-Posterra-Trace-Id response header, so a support ticket can quote it.

Posterra span attributes follow docs/observability.md §3. Identities are never
written as-is: people appear as posterra.user.pseudo_id (an HMAC of their name).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
from collections.abc import Iterator
from typing import Any

from opentelemetry import baggage, context, trace
from opentelemetry.baggage.propagation import W3CBaggagePropagator
from opentelemetry.propagate import set_global_textmap
from opentelemetry.propagators.composite import CompositePropagator
from opentelemetry.propagators.textmap import CarrierT, Setter, default_setter
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor
from opentelemetry.trace import Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

TRACER_NAME = "posterra"
TRACE_HEADER = "X-Posterra-Trace-Id"
# Baggage keys copied onto spans. Only posterra.* keys, and only known ones.
BAGGAGE_KEYS = (
    "posterra.workspace.id",
    "posterra.agent.id",
    "posterra.agent.version",
    "posterra.agent.stage",
    "posterra.user.pseudo_id",
)
_EXCLUDED_URLS = "healthz,/metrics"

_enabled = False
_salt = b""


class ExtractOnlyBaggage(W3CBaggagePropagator):
    """Reads baggage from incoming requests, never writes it to outgoing ones."""

    def inject(self, carrier: CarrierT, context: Any = None, setter: Setter[CarrierT] = default_setter) -> None:
        """Send no baggage on: Posterra reads it from callers, never passes it on."""
        return None


class BaggageAttributes(SpanProcessor):
    """Copies the allowed posterra.* baggage entries onto every span as it starts."""

    def on_start(self, span: Span, parent_context: context.Context | None = None) -> None:
        """Copy the known baggage keys onto the span as attributes, cut to 200
        characters.
        """
        for key in BAGGAGE_KEYS:
            value = baggage.get_baggage(key, parent_context)
            if value:
                span.set_attribute(key, str(value)[:200])

    def on_end(self, span: ReadableSpan) -> None:
        """Nothing to do when a span ends."""
        return None


def enabled() -> bool:
    """Whether tracing was set up for this process."""
    return _enabled


def _otlp_configured() -> bool:
    """Whether an OTLP endpoint is set and the OpenTelemetry SDK isn't turned off."""
    return (
        any(os.environ.get(v) for v in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))
        and os.environ.get("OTEL_SDK_DISABLED", "").lower() != "true"
    )


def setup(service_name: str, salt: str = "") -> bool:
    """Install the OTLP providers once per process. Returns True when exporting."""
    global _enabled, _salt
    _salt = (salt or os.environ.get("POSTERRA_TELEMETRY_SALT", "")).encode()
    set_global_textmap(CompositePropagator([TraceContextTextMapPropagator(), ExtractOnlyBaggage()]))
    configure_logging()
    if _enabled or not _otlp_configured():
        return _enabled
    from opentelemetry import metrics
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    from . import __version__

    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)
    resource = Resource.create({"service.namespace": "posterra", "service.version": __version__})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BaggageAttributes())
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    metrics.set_meter_provider(
        MeterProvider(
            resource=resource,
            metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=30_000)],
        )
    )
    HTTPXClientInstrumentor().instrument()
    _setup_log_export(resource)
    _enabled = True
    logging.getLogger("posterra").info(
        "exporting traces and metrics to %s", os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    )
    return True


def instrument_app(app: Any) -> None:
    """Server spans for every request, and the X-Posterra-Trace-Id response header."""
    if _enabled:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls=_EXCLUDED_URLS)

    @app.middleware("http")
    async def trace_id_header(request: Any, call_next: Any) -> Any:
        """Put the trace id on every response, so a caller can quote it when reporting
        a problem.
        """
        response = await call_next(request)
        tid = current_trace_id()
        if tid:
            response.headers[TRACE_HEADER] = tid
        return response


def tracer() -> trace.Tracer:
    """Posterra's tracer."""
    return trace.get_tracer(TRACER_NAME)


def current_trace_id() -> str:
    """The current trace id as 32 hex characters, or an empty string outside a span."""
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else ""


def current_span_id() -> str:
    """The current span id as 16 hex characters, or an empty string outside a span."""
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.span_id, "016x") if ctx.is_valid else ""


def pseudo_id(name: str) -> str:
    """Stable pseudonym for a person (HMAC-SHA256, first 16 hex characters).
    The Platform API can match it back for an authorised investigation; the
    telemetry pipeline and AIOps platforms only ever see the pseudonym."""
    if not name:
        return ""
    return hmac.new(_salt or b"posterra", name.strip().lower().encode(), hashlib.sha256).hexdigest()[:16]


@contextlib.contextmanager
def span(
    name: str,
    attributes: dict[str, Any] | None = None,
    kind: trace.SpanKind = trace.SpanKind.INTERNAL,
    carrier: dict[str, str] | None = None,
) -> Iterator[trace.Span]:
    """A span with Posterra attributes. Exceptions mark it as an error and re-raise.

    With no current span, `carrier` (incoming traceparent/tracestate headers)
    gives the parent, so the span joins the caller's trace."""
    attrs = {k: v for k, v in (attributes or {}).items() if v is not None and v != ""}
    parent = None
    if carrier and not trace.get_current_span().get_span_context().is_valid:
        parent = TraceContextTextMapPropagator().extract(carrier)
    with tracer().start_as_current_span(name, context=parent, kind=kind, attributes=attrs, record_exception=True) as s:
        yield s


def set_error(s: trace.Span, message: str) -> None:
    """Mark a span as failed, with the first 200 characters of the message."""
    s.set_status(Status(StatusCode.ERROR, message[:200]))


# ------------------------------------------------------------------ logging
def _setup_log_export(resource: Any) -> None:
    """Send the "posterra" loggers over OTLP as well (Loki, the SIEM). Records carry
    the trace context, and an audit record's fields as attributes."""
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

    provider = LoggerProvider(resource=resource)
    provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(provider)
    logging.getLogger("posterra").addHandler(LoggingHandler(level=logging.INFO, logger_provider=provider))


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with trace and span ids when there is a span."""

    def format(self, record: logging.LogRecord) -> str:
        """The record as one JSON line: time, level, logger, message, service, the
        trace and span ids, any posterra.* fields passed as extra, and the exception if
        there is one.
        """
        out: dict[str, Any] = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service.name": os.environ.get("OTEL_SERVICE_NAME", ""),
        }
        tid, sid = current_trace_id(), current_span_id()
        if tid:
            out["trace_id"], out["span_id"] = tid, sid
        # Structured fields passed as extra={"posterra.audit.action": ...}
        out.update({k: v for k, v in record.__dict__.items() if k.startswith("posterra.")})
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def configure_logging() -> None:
    """JSON logs on stdout when POSTERRA_LOG_FORMAT=json (the chart sets it with
    observability on); the plain format otherwise."""
    root = logging.getLogger("posterra")
    if getattr(root, "_posterra_configured", False):
        return
    handler = logging.StreamHandler()
    if os.environ.get("POSTERRA_LOG_FORMAT", "").lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    root.propagate = False
    root._posterra_configured = True  # type: ignore[attr-defined]

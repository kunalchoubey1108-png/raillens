"""One place that wires traces, metrics and logs to the OpenTelemetry Collector."""
import logging
import os

import httpx
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

# Seconds. The default OTel buckets jump from 0 to 5, which hides the 5 s alert line.
TIME_TO_TICKET_BUCKETS = [0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4, 5, 6, 8, 10, 15]


def setup(service: str):
    resource = Resource.create({"service.name": service, "deployment.environment": "demo"})
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
    trace.set_tracer_provider(tracer_provider)

    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=endpoint, insecure=True), export_interval_millis=5000)
    views = [View(instrument_name="raillens_time_to_ticket",
                  aggregation=ExplicitBucketHistogramAggregation(TIME_TO_TICKET_BUCKETS))]
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader], views=views))

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=endpoint, insecure=True)))
    set_logger_provider(logger_provider)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(LoggingHandler(logger_provider=logger_provider))
    stdout = logging.StreamHandler()
    stdout.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    root.addHandler(stdout)
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    return trace.get_tracer(service), metrics.get_meter(service), logging.getLogger(service)


def instrument(app) -> None:
    FastAPIInstrumentor.instrument_app(app, excluded_urls="flags,ledger,healthz,status,reset")


def traced_client(**kwargs) -> httpx.AsyncClient:
    client = httpx.AsyncClient(**kwargs)
    HTTPXClientInstrumentor.instrument_client(client)
    return client


def bid(booking_id: str) -> dict:
    """`extra=` for log calls: becomes the booking_id attribute in Loki."""
    return {"booking_id": booking_id}

-- Meridian ClickHouse Analytics Schema (Section 27.2)
CREATE DATABASE IF NOT EXISTS meridian;

CREATE TABLE IF NOT EXISTS meridian.requests (
  ts DateTime64(3) CODEC(Delta, ZSTD),
  request_id UUID,
  trace_id UUID,
  span_id UUID,
  parent_span_id Nullable(UUID),
  org_id UUID,
  project_id UUID,
  key_id UUID,
  end_user LowCardinality(String),
  alias LowCardinality(String),
  provider LowCardinality(String),
  model LowCardinality(String),
  prompt_name LowCardinality(String),
  prompt_version UInt32,
  status_code UInt16,
  error_code LowCardinality(String),
  stream UInt8,
  cache_status LowCardinality(String),
  tokens_in UInt32,
  tokens_out UInt32,
  cost_usd Decimal(12, 6),
  latency_ms UInt32,
  ttft_ms UInt32,
  retries UInt8,
  fallback_used UInt8,
  guardrail_actions Array(String),
  request_body String CODEC(ZSTD(3)),
  response_body String CODEC(ZSTD(3))
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (project_id, ts, request_id)
TTL toDateTime(ts) + INTERVAL 90 DAY;

CREATE MATERIALIZED VIEW IF NOT EXISTS meridian.requests_hourly
ENGINE = SummingMergeTree
ORDER BY (project_id, model, provider, hour)
AS SELECT
  project_id,
  model,
  provider,
  toStartOfHour(ts) AS hour,
  count() AS requests,
  sum(tokens_in) AS tokens_in,
  sum(tokens_out) AS tokens_out,
  sum(cost_usd) AS cost_usd,
  sum(status_code >= 500) AS errors,
  sum(cache_status = 'hit') AS cache_hits
FROM meridian.requests
GROUP BY project_id, model, provider, hour;

CREATE TABLE IF NOT EXISTS meridian.spans (
  ts DateTime64(3),
  trace_id UUID,
  span_id UUID,
  parent_id Nullable(UUID),
  project_id UUID,
  kind LowCardinality(String),
  name String,
  tool LowCardinality(String),
  duration_ms UInt32,
  cost_usd Decimal(12, 6),
  attributes String
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(ts)
ORDER BY (project_id, trace_id, ts, span_id);

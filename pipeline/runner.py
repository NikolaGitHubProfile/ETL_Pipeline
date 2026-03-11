"""Single-supplier ETL pipeline runner.

Extracted from main.py so this logic can be imported programmatically
without depending on the CLI entry point.
"""

from __future__ import annotations

import csv
import ftplib
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

import structlog
import yaml

from pipeline.registry import get_adapter, load_config
from pipeline.state import get_supplier_state, update_supplier_state

logger = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# FTP semaphore — limits simultaneous writeback connections to the internal FTP
# ---------------------------------------------------------------------------

_FTP_SEMAPHORE: threading.Semaphore | None = None
_FTP_SEMAPHORE_LOCK = threading.Lock()


def _get_ftp_semaphore(max_concurrent: int = 2) -> threading.Semaphore:
    """Return (and lazily create) the module-level FTP semaphore."""
    global _FTP_SEMAPHORE
    with _FTP_SEMAPHORE_LOCK:
        if _FTP_SEMAPHORE is None:
            _FTP_SEMAPHORE = threading.Semaphore(max_concurrent)
    return _FTP_SEMAPHORE


def _load_pipeline_settings() -> dict[str, Any]:
    """Read the ``pipeline`` section from configs/settings.yaml."""
    settings_path = Path("configs/settings.yaml")
    if settings_path.exists():
        with open(settings_path, encoding="utf-8") as f:
            return (yaml.safe_load(f) or {}).get("pipeline", {})
    return {}


def _load_alerts_settings() -> dict[str, Any]:
    """Read the ``alerts`` section from configs/settings.yaml."""
    settings_path = Path("configs/settings.yaml")
    if settings_path.exists():
        with open(settings_path, encoding="utf-8") as f:
            return (yaml.safe_load(f) or {}).get("alerts", {})
    return {}


def get_max_parallel_suppliers() -> int:
    """Return the configured max_parallel_suppliers (default 3)."""
    return int(_load_pipeline_settings().get("max_parallel_suppliers", 3))


def get_max_ftp_connections() -> int:
    """Return the configured max_ftp_connections (default 2)."""
    return int(_load_pipeline_settings().get("max_ftp_connections", 2))


def get_max_fetch_parallel() -> int:
    """Return the configured max_fetch_parallel (default 10).

    Used by the two-phase fetch/transform split to control how many concurrent
    I/O-bound fetch operations are allowed.
    """
    return int(_load_pipeline_settings().get("max_fetch_parallel", 10))


# ---------------------------------------------------------------------------
# Timing metrics
# ---------------------------------------------------------------------------

def _append_timing_metrics(
    supplier: str,
    country: str | None,
    rows_extracted: int,
    rows_valid: int,
    t_fetch: float,
    t_transform: float,
    t_validate: float,
    t_merge: float,
    t_write: float,
    t_total: float,
) -> None:
    """Append one row to logs/metrics/timing_YYYY-MM.csv.

    The CSV is created if absent; rows are appended so history accumulates.
    Opening Excel with the monthly file gives a quick visual overview of
    per-phase timing trends without requiring a database.

    Args:
        supplier: Supplier identifier.
        country: Country code (may be None for single-supplier runs).
        rows_extracted: Number of raw rows from the feed.
        rows_valid: Number of rows that passed validation.
        t_fetch: Seconds spent in the FETCH phase.
        t_transform: Seconds spent in the TRANSFORM phase.
        t_validate: Seconds spent in the VALIDATE phase.
        t_merge: Seconds spent in the MERGE phase.
        t_write: Seconds spent in the WRITE phase.
        t_total: Total wall-clock seconds for the run.
    """
    metrics_dir = Path("logs/metrics")
    metrics_dir.mkdir(parents=True, exist_ok=True)
    month_str = datetime.now().strftime("%Y-%m")
    csv_path = metrics_dir / f"timing_{month_str}.csv"

    headers = [
        "date", "time", "supplier", "country",
        "rows_extracted", "rows_valid",
        "t_fetch", "t_transform", "t_validate", "t_merge", "t_write", "t_total",
    ]
    write_header = not csv_path.exists()

    now = datetime.now()
    row = [
        now.strftime("%Y-%m-%d"),
        now.strftime("%H:%M:%S"),
        supplier,
        country or "",
        rows_extracted,
        rows_valid,
        t_fetch,
        t_transform,
        t_validate,
        t_merge,
        t_write,
        t_total,
    ]

    try:
        with open(csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(headers)
            writer.writerow(row)
    except OSError as exc:
        logger.warning("timing_metrics_write_failed", error=str(exc))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ftp_credentials(config: dict[str, Any]) -> tuple[str, str, str, int]:
    """Read FTP output credentials from config.

    Reads from the ``ftp`` section if present, otherwise falls back to ``source``.
    This allows suppliers whose feed is not fetched via FTP (e.g. HTTP REST API)
    to have a separate ``ftp`` section for the output server credentials.

    Args:
        config: Parsed supplier YAML config.

    Returns:
        Tuple of (host, user, password, port).
    """
    ftp_cfg = config.get("ftp") or config.get("source", {})
    return (
        _env(ftp_cfg["host_env"]),
        _env(ftp_cfg["user_env"]),
        _env(ftp_cfg["pass_env"]),
        int(ftp_cfg.get("port", 21)),
    )


def _env(var_name: str) -> str:
    """Read an environment variable; exit clearly if missing.

    Args:
        var_name: Name of the environment variable.

    Returns:
        The variable's value.

    Raises:
        SystemExit: With a human-readable message if the variable is not set.
    """
    value = os.environ.get(var_name)
    if value is None:
        logger.error("missing_env_var", var=var_name)
        sys.exit(f"Error: required environment variable '{var_name}' is not set.")
    return value


def _classify_error(exc: BaseException) -> str:
    """Return a short error-type label for the given exception.

    Used to populate alert email subjects and state file entries.

    Args:
        exc: The caught exception.

    Returns:
        Short CamelCase string (e.g. "FetchTimeout", "ZeroProducts").
    """
    name = type(exc).__name__
    msg = str(exc).lower()

    if "timeout" in name.lower() or "timeout" in msg:
        return "FetchTimeout"
    if "ssl" in name.lower():
        return "SSLError"
    if "perm" in name.lower() or "error_perm" in name.lower():
        return "FTPPermError"
    if "pipelineaborted" in name.lower():
        return "ValidationAborted"
    if "connectionrefused" in msg or "connectionerror" in name.lower():
        return "ConnectionError"
    if "401" in msg or "403" in msg:
        return "AuthError"
    return name


# ---------------------------------------------------------------------------
# Result builder
# ---------------------------------------------------------------------------

def _build_run_result(
    supplier: str,
    country: str | None,
    dry_run: bool,
    raw_rows: list,
    transformed: list,
    valid_rows: list,
    rows_in_final: int,
    merge_stats: Any,
    t_fetch: float,
    t_transform: float,
    t_validate: float,
    t_merge: float,
    t_write: float,
    t_total: float,
) -> dict[str, Any]:
    """Build a unified result dict for both dry-run and live pipeline runs.

    Args:
        supplier: Supplier identifier.
        country: Country code (may be None).
        dry_run: True if no FTP writeback was performed.
        raw_rows: Raw rows from the fetch phase.
        transformed: Rows after transform phase.
        valid_rows: Rows after validation phase.
        rows_in_final: Count of locked (approved) articles in merged output.
        merge_stats: MergeStats dataclass from the merge phase.
        t_*: Phase timing in seconds.

    Returns:
        Result dict suitable for logging and batch summary.
    """
    return {
        "event": "pipeline_dry_run_complete" if dry_run else "pipeline_complete",
        "supplier": supplier,
        "country": country,
        "status": "success",
        "dry_run": dry_run,
        "rows_extracted": len(raw_rows),
        "rows_transformed": len(transformed),
        "rows_valid": len(valid_rows),
        "rows_invalid": len(transformed) - len(valid_rows),
        "rows_new": len(merge_stats.new_products),
        "rows_updated": len(merge_stats.price_changes),
        "rows_in_final_output": rows_in_final,
        "duration_fetch_sec": t_fetch,
        "duration_transform_sec": t_transform,
        "duration_validate_sec": t_validate,
        "duration_merge_sec": t_merge,
        "duration_write_sec": t_write,
        "duration_total_sec": t_total,
    }


# ---------------------------------------------------------------------------
# Fetch-only phase (used by --fetch-only and --two-phase)
# ---------------------------------------------------------------------------

def run_fetch_only(
    supplier: str,
    country: str | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Execute only the FETCH phase for one supplier and save to _latest file.

    The adapter's fetch() always writes to ``data/raw/<country>/<supplier>/
    <supplier>_latest.<ext>`` so a subsequent ``--skip-fetch`` run can use it.

    This function is used in the two-phase mode: first all suppliers are fetched
    in parallel (high I/O concurrency), then all are transformed sequentially at
    normal parallelism.

    Args:
        supplier: Supplier identifier (e.g. "msan").
        country: Country code (e.g. "hr").
        config_path: Direct path to YAML config; located by rglob when omitted.

    Returns:
        Dict with keys: supplier, country, status, rows_extracted, duration_fetch_sec.
    """
    run_log = structlog.get_logger(__name__).bind(
        supplier=supplier, country=country, phase="fetch_only"
    )
    t_start = time.monotonic()

    config = load_config(supplier, config_path=config_path)
    if country is None:
        country = config.get("country")

    run_log.info("fetch_only_start")
    try:
        adapter = get_adapter(supplier, config)
        raw_rows = adapter.fetch(skip_fetch=False)
        duration = round(time.monotonic() - t_start, 3)
        run_log.info(
            "fetch_only_complete",
            rows_extracted=len(raw_rows),
            duration_fetch_sec=duration,
        )
        return {
            "supplier": supplier,
            "country": country,
            "status": "success",
            "rows_extracted": len(raw_rows),
            "duration_fetch_sec": duration,
        }
    except Exception as exc:
        duration = round(time.monotonic() - t_start, 3)
        run_log.error(
            "fetch_only_failed",
            error=str(exc),
            duration_fetch_sec=duration,
        )
        return {
            "supplier": supplier,
            "country": country,
            "status": "failed",
            "rows_extracted": 0,
            "duration_fetch_sec": duration,
            "error": str(exc),
        }


# ---------------------------------------------------------------------------
# Single-supplier pipeline
# ---------------------------------------------------------------------------

def run_supplier(
    supplier: str,
    dry_run: bool = False,
    skip_fetch: bool = False,
    country: str | None = None,
    config_path: Path | None = None,
    run_mode: str = "",
) -> dict[str, Any]:
    """Execute the full ETL pipeline for one supplier.

    Steps:
        1. Load YAML config
        2. Fetch raw data via adapter
        3. Map fields + apply transforms (TransformRunner)
        4. Validate rows (RowValidator) — aborts if > 10 % invalid
        5. Load settings table (from FTP or local in dry-run)
        6. Merge feed into settings table (SettingsTableMerger)
        7. Write updated settings table back to FTP  [skipped in dry-run]
        8. Write final output XLSX to FTP           [skipped in dry-run]

    Args:
        supplier: Supplier identifier (e.g. "msan").
        dry_run: When True, skip all FTP write-back steps.
        skip_fetch: When True, read from the cached _latest snapshot instead of
            fetching from the remote source.
        country: Country code (e.g. "hr").  Used only for structured logging.
        config_path: Direct path to the YAML config.  When omitted, the file is
            located via rglob.
        run_mode: CLI mode string passed to alert emails (e.g. "--all").

    Returns:
        Dict with pipeline statistics for structured logging and batch summary.

    Raises:
        PipelineAborted: If validation fails the 10 % threshold.
        Any exception from the adapter, FTP client, or file I/O.
    """
    from ftp.client import FTPClient
    from notifications.commercial import CommercialNotifier
    from notifications.email import AlertEmailer
    from outputs.xlsx_writer import FinalXlsxWriter
    from settings_table.loader import SettingsTableLoader
    from settings_table.merger import SettingsTableMerger
    from settings_table.params_loader import ParamsLoader
    from settings_table.writer import SettingsTableWriter
    from transforms.runner import TransformRunner
    from validators.rules import RowValidator

    run_log = structlog.get_logger(__name__).bind(
        supplier=supplier, country=country, dry_run=dry_run, skip_fetch=skip_fetch
    )
    alerter = AlertEmailer()
    t_start = time.monotonic()

    # 1. Config
    config = load_config(supplier, config_path=config_path)
    # Resolve country from config if not explicitly provided (e.g. single --supplier run)
    if country is None:
        country = config.get("country")

    # Load prior state for alert context
    prior_state = get_supplier_state(supplier)
    prev_success = prior_state.get("last_success")
    prev_row_count = prior_state.get("last_row_count")

    _country = country or "unknown"
    raw_subdir = Path("data/raw") / _country / supplier

    try:
        # 2. Fetch
        t_fetch_start = time.monotonic()
        run_log.info("pipeline_fetch_start", skip_fetch=skip_fetch)
        adapter = get_adapter(supplier, config)
        raw_rows = adapter.fetch(skip_fetch=skip_fetch)
        t_fetch = round(time.monotonic() - t_fetch_start, 3)
        run_log.info(
            "pipeline_fetch_complete",
            rows_extracted=len(raw_rows),
            duration_fetch_sec=t_fetch,
        )

        # 3. Load settings table + Params sheet (needed before transform for dynamic params)
        loader = SettingsTableLoader(config)
        params_loader = ParamsLoader()
        ftp_paths = config.get("ftp_paths", {})

        if dry_run:
            local_postavke = Path("data") / _country / f"{supplier}_postavke.xlsx"
            if local_postavke.exists():
                settings_rows = loader.load_from_local(local_postavke)
                params_rows = params_loader.load_from_local(local_postavke)
            else:
                run_log.info("pipeline_dry_run_no_settings_file", path=str(local_postavke))
                settings_rows = []
                params_rows = []
        else:
            host, user, pass_, port = _ftp_credentials(config)
            with FTPClient(host, user, pass_, port) as ftp:
                try:
                    settings_rows = loader.load_from_ftp(ftp)
                    params_rows = params_loader.load_from_ftp(ftp, ftp_paths["postavke"])
                except ftplib.error_perm:
                    run_log.info("pipeline_no_settings_file_on_ftp", supplier=supplier)
                    settings_rows = []
                    params_rows = []

        # 4. Transform
        t_transform_start = time.monotonic()
        runner = TransformRunner(config, params_rows=params_rows)
        transformed = runner.run(raw_rows)
        t_transform = round(time.monotonic() - t_transform_start, 3)

        # 5. Validate
        t_validate_start = time.monotonic()
        validator = RowValidator(supplier, country=country)
        valid_rows, error_log_path = validator.validate(transformed)
        t_validate = round(time.monotonic() - t_validate_start, 3)

        if len(valid_rows) == 0 and len(raw_rows) > 0:
            alerter.send_alert(
                supplier=supplier, country=country, step="VALIDATE",
                error_type="ZeroProducts",
                message=f"0 valid products after validation (feed had {len(raw_rows)} rows)",
                run_mode=run_mode,
                prev_success=prev_success,
                prev_row_count=prev_row_count,
            )

        # 6. Merge
        t_merge_start = time.monotonic()
        auto_lock = config.get("auto_lock_new_products", False)
        sort_config = config.get("sort") or []
        merger = SettingsTableMerger(supplier, auto_lock=auto_lock, sort_config=sort_config)
        merged_rows, merge_stats = merger.merge(settings_rows, valid_rows)
        t_merge = round(time.monotonic() - t_merge_start, 3)

        # Check for drastic row-count drop (> 30% compared to prior run)
        if prev_row_count and prev_row_count > 0:
            pct_drop = (prev_row_count - len(valid_rows)) / prev_row_count * 100
            if pct_drop > 30:
                alerter.send_alert(
                    supplier=supplier, country=country, step="MERGE",
                    error_type="DrasticRowDrop",
                    message=(
                        f"Row count dropped {pct_drop:.1f}% "
                        f"({prev_row_count} → {len(valid_rows)})"
                    ),
                    run_mode=run_mode,
                    prev_success=prev_success,
                    prev_row_count=prev_row_count,
                )

        rows_in_final = sum(
            1 for r in merged_rows
            if str(r.get("ZakljucajArtikl", "")).strip().lower() == "x"
        )

        # Commercial notifications
        alerts_cfg = _load_alerts_settings()
        commercial_notifier = CommercialNotifier(config, alerts_cfg)
        commercial_notifier.notify(merge_stats, merged_rows)

        # 7. Write updated settings table (dry-run: local only; live: local + FTP)
        # 8. Write final output XLSX (same)
        t_write_start = time.monotonic()
        settings_writer = SettingsTableWriter(config)

        if dry_run:
            write_path = raw_subdir / f"{supplier}_dry_run.xlsx"
            settings_writer.write_local(merged_rows, write_path, params_rows=params_rows)
            run_log.info("pipeline_dry_run_saved", path=str(write_path))
        else:
            local_postavke_out = raw_subdir / f"{supplier}_postavke_out.xlsx"
            settings_writer.write_local(merged_rows, local_postavke_out, params_rows=params_rows)

            final_writer = FinalXlsxWriter(config)
            local_output = raw_subdir / f"{supplier}_output.xlsx"
            final_writer.write_local(merged_rows, local_output)

            host, user, pass_, port = _ftp_credentials(config)
            max_ftp = get_max_ftp_connections()
            with _get_ftp_semaphore(max_ftp):
                with FTPClient(host, user, pass_, port) as ftp:
                    ftp_dirs = {
                        str(PurePosixPath(p).parent)
                        for p in config.get("ftp_paths", {}).values()
                    }
                    for d in ftp_dirs:
                        ftp.ensure_dir(d)

                    settings_writer.upload_to_ftp(local_postavke_out, ftp)
                    final_writer.upload_to_ftp(local_output, ftp)

        t_write = round(time.monotonic() - t_write_start, 3)
        t_total = round(time.monotonic() - t_start, 3)

        stats: dict[str, Any] = _build_run_result(
            supplier=supplier,
            country=country,
            dry_run=dry_run,
            raw_rows=raw_rows,
            transformed=transformed,
            valid_rows=valid_rows,
            rows_in_final=rows_in_final,
            merge_stats=merge_stats,
            t_fetch=t_fetch,
            t_transform=t_transform,
            t_validate=t_validate,
            t_merge=t_merge,
            t_write=t_write,
            t_total=t_total,
        )
        run_log.info(**stats)

        _append_timing_metrics(
            supplier, country,
            len(raw_rows), len(valid_rows),
            t_fetch, t_transform, t_validate, t_merge, t_write, t_total,
        )

        update_supplier_state(supplier, {
            "last_run": datetime.now().isoformat(timespec="seconds"),
            "last_success": datetime.now().isoformat(timespec="seconds"),
            "status": "success",
            "last_row_count": len(valid_rows),
        })
        return stats

    except Exception as exc:
        t_total = round(time.monotonic() - t_start, 3)
        error_type = _classify_error(exc)
        run_log.error(
            "pipeline_failed",
            error=str(exc),
            error_type=error_type,
            duration_total_sec=t_total,
        )
        update_supplier_state(supplier, {
            "last_run": datetime.now().isoformat(timespec="seconds"),
            "status": "failed",
            "last_error": str(exc),
            "last_error_type": error_type,
        })

        # Resolve suppressed count BEFORE sending alert (send_alert resets it)
        suppressed = alerter._suppressed_count(supplier, error_type)  # noqa: SLF001
        alerter.send_alert(
            supplier=supplier, country=country, step="PIPELINE",
            error_type=error_type, message=str(exc), exc=exc,
            run_mode=run_mode,
            prev_success=prev_success,
            prev_row_count=prev_row_count,
        )
        raise

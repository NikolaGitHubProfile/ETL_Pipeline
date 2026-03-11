"""Multi-supplier orchestration and logging setup.

Extracted from main.py so web app and other callers can import orchestration
logic without pulling in the CLI entry point (argparse).
"""

from __future__ import annotations

import logging
import logging.handlers
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import structlog
import yaml

from pipeline.runner import (
    get_max_fetch_parallel,
    get_max_parallel_suppliers,
    run_fetch_only,
    run_supplier,
)
from pipeline.state import get_supplier_state

logger = structlog.get_logger(__name__)


def _configure_logging() -> None:
    """Configure structlog with pretty console output + rotating JSON log file.

    Reads the ``logging`` section from configs/settings.yaml.  Falls back to
    sane defaults (INFO, logs/pipeline.log, 30-day rotation) if the file is
    absent or the section is missing.
    """
    settings_path = Path("configs/settings.yaml")
    log_cfg: dict = {}
    if settings_path.exists():
        with open(settings_path, encoding="utf-8") as f:
            settings = yaml.safe_load(f) or {}
        log_cfg = settings.get("logging", {})

    level_name = str(log_cfg.get("level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    log_file = Path(log_cfg.get("file", "logs/pipeline.log"))
    backup_count = int(log_cfg.get("backup_count", 30))

    pre_chain = [
        structlog.processors.TimeStamper(fmt="%Y-%m-%d %H:%M:%S"),
        structlog.processors.add_log_level,
        structlog.stdlib.add_logger_name,
    ]

    structlog.configure(
        processors=pre_chain + [structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=pre_chain,
            processor=structlog.dev.ConsoleRenderer(),
        )
    )

    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.TimedRotatingFileHandler(
        log_file, when="midnight", backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=pre_chain,
            processor=structlog.processors.JSONRenderer(),
        )
    )

    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(console_handler)
    root.addHandler(file_handler)


def _run_multi(
    entries: list[tuple[str, str, Path]],
    dry_run: bool,
    skip_fetch: bool,
    run_mode: str,
    max_workers: int,
) -> list[dict[str, Any]]:
    """Submit all entries to a ThreadPoolExecutor and collect results.

    Args:
        entries: List of (country, supplier, config_path) tuples to run.
        dry_run: Passed through to run_supplier().
        skip_fetch: Passed through to run_supplier().
        run_mode: CLI mode string for alert context.
        max_workers: Thread pool size.

    Returns:
        List of result dicts (one per supplier, including failed runs).
    """
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(
                run_supplier,
                supplier,
                dry_run,
                skip_fetch,
                country,
                config_path,
                run_mode,
            ): (country, supplier)
            for country, supplier, config_path in entries
        }
        for future in as_completed(futures):
            country, supplier = futures[future]
            exc = future.exception()
            if exc:
                error_type = type(exc).__name__
                logger.error(
                    "pipeline_failed",
                    supplier=supplier,
                    country=country,
                    error=str(exc),
                    traceback=traceback.format_exc(),
                )
                state = get_supplier_state(supplier)
                suppressed = state.get("alert_suppressed_count", {}).get(error_type, 0)
                results.append({
                    "supplier": supplier,
                    "country": country,
                    "status": "failed",
                    "error_type": error_type,
                    "alerts_suppressed": suppressed,
                })
            else:
                results.append(future.result())

    return results


def _run_two_phase(
    entries: list[tuple[str, str, Path]],
    dry_run: bool,
    run_mode: str,
) -> list[dict[str, Any]]:
    """Two-phase fetch+transform run.

    Phase 1 — fetch all feeds with high I/O concurrency (max_fetch_parallel).
    Phase 2 — transform+merge+write with normal concurrency (max_parallel_suppliers).

    Suppliers whose Phase 1 fetch fails are still attempted in Phase 2 using a
    cached _latest file from a previous run (if one exists), so that commercialist
    changes to postavke.xlsx are not skipped.

    Args:
        entries: List of (country, supplier, config_path) to run.
        dry_run: Skip FTP writes in Phase 2.
        run_mode: CLI mode string.

    Returns:
        List of Phase 2 result dicts.
    """
    max_fetch = min(get_max_fetch_parallel(), len(entries))
    logger.info(
        "two_phase_fetch_start",
        suppliers=len(entries),
        max_fetch_parallel=max_fetch,
    )

    # Phase 1 — fetch only
    fetch_results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_fetch) as pool:
        futures = {
            pool.submit(run_fetch_only, supplier, country, config_path): supplier
            for country, supplier, config_path in entries
        }
        for future in as_completed(futures):
            supplier = futures[future]
            exc = future.exception()
            if exc:
                fetch_results[supplier] = {
                    "supplier": supplier,
                    "status": "failed",
                    "error": str(exc),
                }
            else:
                fetch_results[supplier] = future.result()

    ok_count = sum(1 for r in fetch_results.values() if r.get("status") == "success")
    fail_count = len(fetch_results) - ok_count
    logger.info(
        "two_phase_fetch_complete",
        ok=ok_count,
        failed=fail_count,
        total=len(entries),
    )
    if fail_count:
        failed_names = [s for s, r in fetch_results.items() if r.get("status") != "success"]
        logger.warning(
            "two_phase_fetch_partial_failure",
            failed=failed_names,
            note="Phase 2 will attempt to use cached _latest files for these suppliers.",
        )

    # Phase 2 — transform + write (skip_fetch=True so adapters use _latest files)
    max_workers = min(get_max_parallel_suppliers(), len(entries))
    logger.info("two_phase_transform_start", max_workers=max_workers)
    return _run_multi(entries, dry_run, skip_fetch=True, run_mode=run_mode, max_workers=max_workers)

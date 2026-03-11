"""CLI entry point for the ETL pipeline.

Usage:
    python main.py --supplier msan
    python main.py --country hr
    python main.py --countries hr,rs
    python main.py --all
    python main.py --supplier msan --dry-run
    python main.py --all --two-phase
    python main.py --all --fetch-only
    python main.py --all --ignore-schedule
"""

import argparse
import sys
import traceback

import structlog
from dotenv import load_dotenv

load_dotenv()  # loads .env from the current working directory (silently ignored if absent)

from pipeline.orchestrator import _configure_logging, _run_multi, _run_two_phase
from pipeline.registry import discover_suppliers
from pipeline.runner import get_max_fetch_parallel, get_max_parallel_suppliers, run_fetch_only, run_supplier
from pipeline.scheduler import _filter_by_schedule
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Build and return the argument parser."""
    parser = argparse.ArgumentParser(
        description="ETL pipeline for ekupi.hr supplier feeds.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py --supplier msan
  python main.py --supplier msan --dry-run
  python main.py --country hr
  python main.py --countries hr,rs
  python main.py --all
  python main.py --all --two-phase
  python main.py --all --fetch-only
  python main.py --all --ignore-schedule
        """,
    )

    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--supplier",
        metavar="NAME",
        help="Run the pipeline for a single supplier (e.g. msan, apollo).",
    )
    group.add_argument(
        "--country",
        metavar="CODE",
        help="Run the pipeline for all suppliers in one country (e.g. hr).",
    )
    group.add_argument(
        "--countries",
        metavar="CODES",
        help="Run the pipeline for all suppliers in multiple countries, comma-separated (e.g. hr,rs).",
    )
    group.add_argument(
        "--all",
        action="store_true",
        help="Run the pipeline for all configured suppliers in parallel.",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Extract and transform only — no writeback to FTP.",
    )

    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help=(
            "Skip remote fetch — read from data/raw/<supplier>/<supplier>_latest.<ext> "
            "instead of connecting to the supplier source. Requires a prior successful run."
        ),
    )

    parser.add_argument(
        "--ignore-schedule",
        action="store_true",
        help=(
            "Ignore pipeline.schedule from supplier YAMLs and run all suppliers "
            "regardless of when they last ran. Useful for manual full-runs."
        ),
    )

    parser.add_argument(
        "--fetch-only",
        action="store_true",
        help=(
            "Phase 1 only: fetch all feeds and save _latest files. "
            "No transform, validate, merge, or write. Incompatible with --skip-fetch."
        ),
    )

    parser.add_argument(
        "--two-phase",
        action="store_true",
        help=(
            "Run Phase 1 (fetch all, high parallelism) then Phase 2 "
            "(transform+write all, normal parallelism). "
            "Optimal when feeds are slow and transforms are CPU-bound."
        ),
    )

    return parser


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    """Parse CLI arguments and dispatch to the appropriate pipeline run."""
    _configure_logging()
    parser = build_parser()
    args = parser.parse_args()

    # Validate incompatible flag combinations
    if args.fetch_only and args.skip_fetch:
        sys.exit("Error: --fetch-only and --skip-fetch are mutually exclusive.")
    if args.fetch_only and args.two_phase:
        sys.exit("Error: --fetch-only and --two-phase are mutually exclusive.")

    # Resolve the list of (country, supplier, config_path) entries to run.
    if args.supplier:
        all_entries = discover_suppliers()
        entry = next((e for e in all_entries if e[1] == args.supplier), None)
        if entry is None:
            sys.exit(f"Unknown supplier: {args.supplier}")
        entries = [entry]
        # --ignore-schedule and --two-phase have no effect for single-supplier runs
        ignore_schedule = True
    elif args.country:
        entries = discover_suppliers(country=args.country.lower())
        if not entries:
            sys.exit(f"No suppliers found for country '{args.country}'")
        ignore_schedule = args.ignore_schedule
    elif args.countries:
        codes = {c.strip().lower() for c in args.countries.split(",")}
        entries = [e for e in discover_suppliers() if e[0] in codes]
        if not entries:
            sys.exit(f"No suppliers found for countries '{args.countries}'")
        ignore_schedule = args.ignore_schedule
    else:  # --all
        entries = discover_suppliers()
        if not entries:
            sys.exit("No supplier configs found in configs/suppliers/")
        ignore_schedule = args.ignore_schedule

    # Determine run_mode string for alert emails
    if args.supplier:
        run_mode = f"--supplier {args.supplier}"
    elif args.country:
        run_mode = f"--country {args.country}"
    elif args.countries:
        run_mode = f"--countries {args.countries}"
    else:
        run_mode = "--all"

    # Apply schedule filter for multi-supplier modes
    is_multi = not args.supplier
    if is_multi:
        entries, skipped = _filter_by_schedule(entries, ignore_schedule)
        if skipped:
            logger.info(
                "schedule_filter_applied",
                skipped=skipped,
                note="Use --ignore-schedule to override.",
            )
        if not entries:
            logger.info("all_suppliers_skipped_by_schedule")
            return

    # Single-supplier fast path
    if len(entries) == 1 and not args.two_phase:
        country, supplier, config_path = entries[0]
        try:
            run_supplier(
                supplier,
                dry_run=args.dry_run,
                skip_fetch=args.skip_fetch,
                country=country,
                config_path=config_path,
                run_mode=run_mode,
            )
        except Exception as exc:
            logger.error(
                "pipeline_failed",
                supplier=supplier,
                country=country,
                error=str(exc),
                traceback=traceback.format_exc(),
            )
            sys.exit(1)
        return

    # --fetch-only: only Phase 1
    if args.fetch_only:
        max_fetch = min(get_max_fetch_parallel(), len(entries))
        logger.info("fetch_only_start", suppliers=len(entries), max_fetch_parallel=max_fetch)
        with ThreadPoolExecutor(max_workers=max_fetch) as pool:
            futures = {
                pool.submit(run_fetch_only, supplier, country, config_path): supplier
                for country, supplier, config_path in entries
            }
            failed_fetch = []
            for future in as_completed(futures):
                supplier = futures[future]
                exc = future.exception()
                if exc or future.result().get("status") == "failed":
                    failed_fetch.append(supplier)
        if failed_fetch:
            logger.warning("fetch_only_some_failed", failed=failed_fetch)
        return

    # --two-phase: fetch all → transform all
    if args.two_phase:
        results = _run_two_phase(entries, dry_run=args.dry_run, run_mode=run_mode)
    else:
        max_workers = min(get_max_parallel_suppliers(), len(entries))
        results = _run_multi(
            entries, args.dry_run, args.skip_fetch, run_mode, max_workers
        )

    # Batch summary email
    try:
        from notifications.email import AlertEmailer
        AlertEmailer().send_batch_summary(results, run_mode=run_mode)
    except Exception as exc:  # noqa: BLE001
        logger.warning("batch_summary_send_failed", error=str(exc))

    failed = [r["supplier"] for r in results if r.get("status") == "failed"]
    if failed:
        sys.exit(f"Pipeline failed for: {', '.join(failed)}")


if __name__ == "__main__":
    main()

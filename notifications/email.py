"""Developer email alerts for pipeline errors.

Sends plain-text alerts via smtplib (standard library — no new dependencies).

Anti-spam: each (supplier, error_type) pair is throttled via pipeline_state.json.
Repeated errors within ``suppress_repeat_hours`` produce no individual email, but
ARE included in the batch summary at the end of every --all / --country run so
developers know problems are persisting.

Configuration (configs/settings.yaml — alerts: section):

    alerts:
      enabled: true
      smtp_host_env: SMTP_HOST          # env var name for SMTP server hostname
      smtp_port: 587
      smtp_user_env: SMTP_USER
      smtp_pass_env: SMTP_PASS
      from_addr: pipeline@ekupi.hr
      developer_emails:
        - dev@ekupi.hr
      suppress_repeat_hours: 6

Usage::

    emailer = AlertEmailer()
    emailer.send_alert(
        supplier="apollo", country="hr", step="FETCH",
        error_type="FetchTimeout", message="timed out after 60s",
        exc=exc, run_mode="--all",
    )
    emailer.send_batch_summary(results, run_mode="--all")
"""

from __future__ import annotations

import os
import smtplib
import traceback as tb_module
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

import structlog

from pipeline.state import get_supplier_state, update_supplier_state

logger = structlog.get_logger(__name__)


def _load_alerts_cfg() -> dict[str, Any]:
    """Read the ``alerts`` section from configs/settings.yaml."""
    import yaml
    path = Path("configs/settings.yaml")
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return (yaml.safe_load(f) or {}).get("alerts", {})
    return {}


class AlertEmailer:
    """Send developer alerts for pipeline errors and batch summaries.

    Instantiate once per run; the config is loaded lazily on first use.
    Silently degrades when SMTP is not configured — errors are logged but never
    raised, so a broken SMTP setup cannot break the pipeline itself.
    """

    def __init__(self) -> None:
        self._cfg: dict[str, Any] | None = None

    @property
    def cfg(self) -> dict[str, Any]:
        if self._cfg is None:
            self._cfg = _load_alerts_cfg()
        return self._cfg

    @property
    def enabled(self) -> bool:
        """True when alerts.enabled is set to true in settings.yaml."""
        return bool(self.cfg.get("enabled", False))

    # ------------------------------------------------------------------
    # Anti-spam helpers
    # ------------------------------------------------------------------

    def _is_suppressed(self, supplier: str, error_type: str) -> bool:
        """Return True if this (supplier, error_type) was alerted recently."""
        hours = float(self.cfg.get("suppress_repeat_hours", 6))
        state = get_supplier_state(supplier)
        last_str = state.get("last_alert", {}).get(error_type)
        if last_str:
            try:
                last_dt = datetime.fromisoformat(last_str)
                if datetime.now() - last_dt < timedelta(hours=hours):
                    return True
            except ValueError:
                pass
        return False

    def _suppressed_count(self, supplier: str, error_type: str) -> int:
        """Return how many times this alert was suppressed since last send."""
        state = get_supplier_state(supplier)
        return int(state.get("alert_suppressed_count", {}).get(error_type, 0))

    def _record_alert_sent(self, supplier: str, error_type: str) -> None:
        """Record that an individual alert was just sent; reset suppression counter."""
        state = get_supplier_state(supplier)
        last_alert = state.get("last_alert", {})
        last_alert[error_type] = datetime.now().isoformat(timespec="seconds")
        counts = state.get("alert_suppressed_count", {})
        counts[error_type] = 0
        update_supplier_state(supplier, {
            "last_alert": last_alert,
            "alert_suppressed_count": counts,
        })

    def _record_alert_suppressed(self, supplier: str, error_type: str) -> None:
        """Increment the suppression counter (for batch summary reporting)."""
        state = get_supplier_state(supplier)
        counts = state.get("alert_suppressed_count", {})
        counts[error_type] = counts.get(error_type, 0) + 1
        update_supplier_state(supplier, {"alert_suppressed_count": counts})

    # ------------------------------------------------------------------
    # SMTP transport
    # ------------------------------------------------------------------

    def _smtp_send(self, subject: str, body: str) -> bool:
        """Send a plain-text email via SMTP.

        Returns True on success, False on failure.  Never raises.
        """
        smtp_host = os.environ.get(self.cfg.get("smtp_host_env", "SMTP_HOST"), "")
        smtp_port = int(self.cfg.get("smtp_port", 587))
        smtp_user = os.environ.get(self.cfg.get("smtp_user_env", "SMTP_USER"), "")
        smtp_pass = os.environ.get(self.cfg.get("smtp_pass_env", "SMTP_PASS"), "")
        from_addr = self.cfg.get("from_addr", smtp_user)
        to_addrs: list[str] = self.cfg.get("developer_emails", [])

        if not smtp_host or not to_addrs:
            logger.warning("alert_smtp_not_configured", subject=subject)
            return False

        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = ", ".join(to_addrs)
        msg.attach(MIMEText(body, "plain", "utf-8"))

        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as srv:
                srv.ehlo()
                if smtp_port != 25:
                    srv.starttls()
                    srv.ehlo()
                if smtp_user and smtp_pass:
                    srv.login(smtp_user, smtp_pass)
                srv.sendmail(from_addr, to_addrs, msg.as_string())
            logger.info("alert_sent", subject=subject)
            return True
        except Exception as exc:
            logger.error("alert_smtp_failed", error=str(exc), subject=subject)
            return False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def send_alert(
        self,
        supplier: str,
        country: str | None,
        step: str,
        error_type: str,
        message: str,
        exc: BaseException | None = None,
        run_mode: str = "",
        prev_success: str | None = None,
        prev_row_count: int | None = None,
    ) -> bool:
        """Send an individual developer error alert.

        Applies anti-spam suppression: if the same (supplier, error_type) was
        alerted within ``suppress_repeat_hours``, no email is sent, but the
        suppression counter is incremented so the batch summary can report it.

        Args:
            supplier: Supplier identifier (e.g. "apollo").
            country: Country code for display (e.g. "hr").
            step: Pipeline step name ("FETCH", "TRANSFORM", "VALIDATE", ...).
            error_type: Short error class name (e.g. "FetchTimeout", "ZeroProducts").
            message: Human-readable error description.
            exc: Original exception, used to include a traceback in the email body.
            run_mode: CLI invocation mode (e.g. "--all", "--supplier apollo").
            prev_success: ISO timestamp of the last successful run (for context).
            prev_row_count: Row count from the last successful run (for context).

        Returns:
            True if an email was sent, False if suppressed, unconfigured, or failed.
        """
        if not self.enabled:
            return False

        if self._is_suppressed(supplier, error_type):
            self._record_alert_suppressed(supplier, error_type)
            logger.info(
                "alert_suppressed",
                supplier=supplier,
                error_type=error_type,
            )
            return False

        country_str = (country or "").upper()
        display = f"{supplier} ({country_str})"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        tb_str = ""
        if exc is not None:
            tb_str = (
                "\nTraceback:\n"
                + "".join(tb_module.format_exception(type(exc), exc, exc.__traceback__))
            )

        context_lines = ""
        if prev_success:
            context_lines += f"Prethodni uspješni run: {prev_success}\n"
        if prev_row_count is not None:
            context_lines += f"Zadnji poznati broj redova: {prev_row_count:,}\n"

        body = (
            f"Dobavljač:  {display}\n"
            f"Korak:      {step}\n"
            f"Tip greške: {error_type}\n"
            f"Poruka:     {message}\n"
            f"\n"
            f"Datum/vrijeme: {now_str}\n"
            f"Mod pokretanja: {run_mode}\n"
            f"{tb_str}"
            f"\n---\n"
            f"{context_lines}"
            f"Log datoteka: logs/pipeline.log\n"
        )
        subject = f"[PIPELINE ALERT] {display} — {error_type}"

        sent = self._smtp_send(subject, body)
        if sent:
            self._record_alert_sent(supplier, error_type)
        return sent

    def send_batch_summary(
        self,
        results: list[dict[str, Any]],
        run_mode: str = "--all",
    ) -> None:
        """Send a run summary email after a multi-supplier run.

        Always sent regardless of suppression — includes ALL suppliers that
        errored in this run (even ones whose individual alert was suppressed),
        so developers know persistent problems are still active.

        Args:
            results: List of result dicts from run_supplier() calls.  Each must
                have keys: supplier, country, status ("success" | "failed"),
                error_type (on failure), alerts_suppressed (optional).
            run_mode: CLI mode string for the subject/body.
        """
        if not self.enabled:
            return

        errors = [r for r in results if r.get("status") == "failed"]
        successes = [r for r in results if r.get("status") == "success"]

        if not results:
            return

        now_str = datetime.now().strftime("%d.%m.%Y. u %H:%M")
        total = len(results)
        n_err = len(errors)

        lines = [
            f"Run završen: {now_str} ({run_mode})",
            "",
        ]

        if errors:
            lines.append(f"GREŠKE ({n_err}):")
            for r in errors:
                sup = r.get("supplier", "?")
                cty = (r.get("country") or "").upper()
                err = r.get("error_type", "Error")
                sup_count = r.get("alerts_suppressed", 0)
                note = f"  [ponavlja se, {sup_count}× preskočeno]" if sup_count else "  [novo]"
                lines.append(f"  - {sup:<12} ({cty})  {err}{note}")
        else:
            lines.append("Greške: nema")

        lines.append("")

        if successes:
            success_names = ", ".join(r.get("supplier", "?") for r in successes)
            lines.append(f"USPJEŠNO ({total - n_err}):")
            lines.append(f"  {success_names}")

        lines.append("")
        lines.append("Detalji u: logs/pipeline.log")

        body = "\n".join(lines)
        subject = f"[PIPELINE SUMMARY] {n_err}/{total} grešaka — {now_str}"
        self._smtp_send(subject, body)

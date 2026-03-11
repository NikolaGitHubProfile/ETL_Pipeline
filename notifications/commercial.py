"""Email notifications for commercial staff.

Sends notifications about business-relevant events discovered during the merge
step: new products available for listing, locked products removed from the feed,
significant price changes, and availability drops.

Configuration per supplier (in the supplier's .yaml file):

    notifications:
      recipients:
        - ana.horvat@ekupi.hr
      events:
        new_products: true
        removed_products: true
        price_change_pct: 5.0           # min % change to trigger alert; 0 = disabled
        availability_change: false
        low_stock_threshold: 0          # 0 = disabled; alert when kolicina <= N

SMTP credentials are shared with the developer alerts (alerts: section in
configs/settings.yaml).  No separate SMTP config is needed.

Usage::

    from notifications.commercial import CommercialNotifier
    from settings_table.merger import MergeStats

    notifier = CommercialNotifier(supplier_config, smtp_cfg)
    notifier.notify(merge_stats, merged_rows)
"""

from __future__ import annotations

import os
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import structlog

from settings_table.merger import MergeStats

logger = structlog.get_logger(__name__)


class CommercialNotifier:
    """Send email notifications to commercial staff based on MergeStats.

    Args:
        supplier_config: Parsed supplier YAML config.
        smtp_cfg: The ``alerts`` section from configs/settings.yaml (provides
            SMTP credentials shared with developer alerts).
    """

    def __init__(
        self,
        supplier_config: dict[str, Any],
        smtp_cfg: dict[str, Any],
    ) -> None:
        self.supplier = supplier_config.get("supplier", "unknown")
        self.display_name = supplier_config.get("display_name", self.supplier)
        self.notif_cfg: dict[str, Any] = supplier_config.get("notifications", {})
        self.smtp_cfg = smtp_cfg
        self.recipients: list[str] = self.notif_cfg.get("recipients", [])
        self.events: dict[str, Any] = self.notif_cfg.get("events", {})
        self.logger = structlog.get_logger(__name__).bind(supplier=self.supplier)

    def notify(
        self,
        stats: MergeStats,
        merged_rows: list[dict[str, Any]],
    ) -> None:
        """Send all relevant notifications based on MergeStats content.

        Args:
            stats: Populated MergeStats from SettingsTableMerger.merge().
            merged_rows: Final merged settings rows (for low_stock computation).
        """
        if not self.recipients or not self.notif_cfg:
            return

        now_str = datetime.now().strftime("%d.%m.%Y. u %H:%M")

        if self.events.get("new_products") and stats.new_products:
            self._send_new_products(stats.new_products, now_str)

        if self.events.get("removed_products") and stats.removed_locked:
            self._send_removed_products(stats.removed_locked, now_str)

        price_threshold = float(self.events.get("price_change_pct", 0))
        if price_threshold > 0 and stats.price_changes:
            significant = [
                c for c in stats.price_changes
                if abs(c.get("change_pct", 0)) >= price_threshold
            ]
            if significant:
                self._send_price_changes(significant, now_str, price_threshold)

        if self.events.get("availability_change") and stats.availability_changes:
            self._send_availability_changes(stats.availability_changes, now_str)

        low_threshold = int(self.events.get("low_stock_threshold", 0))
        if low_threshold > 0:
            low_stock = [
                r for r in merged_rows
                if str(r.get("ZakljucajArtikl", "")).strip().lower() == "x"
                and _parse_qty(str(r.get("Količina", ""))) is not None
                and (_parse_qty(str(r.get("Količina", ""))) or 0) <= low_threshold
            ]
            if low_stock:
                self._send_low_stock(low_stock, now_str, low_threshold)

    # ------------------------------------------------------------------
    # Private — SMTP transport
    # ------------------------------------------------------------------

    def _send(self, subject: str, body: str) -> None:
        """Send a plain-text email. Silently logs errors; never raises."""
        smtp_host = os.environ.get(self.smtp_cfg.get("smtp_host_env", "SMTP_HOST"), "")
        smtp_port = int(self.smtp_cfg.get("smtp_port", 587))
        smtp_user = os.environ.get(self.smtp_cfg.get("smtp_user_env", "SMTP_USER"), "")
        smtp_pass = os.environ.get(self.smtp_cfg.get("smtp_pass_env", "SMTP_PASS"), "")
        from_addr = self.smtp_cfg.get("from_addr", smtp_user)

        if not smtp_host or not self.recipients:
            self.logger.warning("commercial_smtp_not_configured", subject=subject)
            return

        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = ", ".join(self.recipients)
        msg.attach(MIMEText(body, "plain", "utf-8"))

        try:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as srv:
                srv.ehlo()
                if smtp_port != 25:
                    srv.starttls()
                    srv.ehlo()
                if smtp_user and smtp_pass:
                    srv.login(smtp_user, smtp_pass)
                srv.sendmail(from_addr, self.recipients, msg.as_string())
            self.logger.info("commercial_email_sent", subject=subject)
        except Exception as exc:
            self.logger.error("commercial_email_failed", error=str(exc), subject=subject)

    # ------------------------------------------------------------------
    # Private — per-event email builders
    # ------------------------------------------------------------------

    def _send_new_products(
        self, products: list[dict[str, Any]], now_str: str
    ) -> None:
        n = len(products)
        lines = [
            f"Dobavljač: {self.display_name}",
            f"Datum runa: {now_str}",
            "",
            f"Pronađeno {n} novih proizvoda:",
            "",
            f"  {'ŠifraOriginal':<16} {'Naziv':<35} {'Kat.1':<18} Nabavna",
            f"  {'-' * 78}",
        ]
        for p in products[:50]:
            sifra = str(p.get("sifra_original", ""))[:16]
            naziv = str(p.get("naziv", ""))[:35]
            kat = str(p.get("kategorija1", ""))[:18]
            cijena = str(p.get("nabavna_cijena", ""))
            lines.append(f"  {sifra:<16} {naziv:<35} {kat:<18} {cijena}")
        if n > 50:
            lines.append(f"\n  ... i još {n - 50} proizvoda.")
        lines += [
            "",
            f"Nisu automatski aktivirani — za listing otvorite "
            f"{self.supplier}_postavke.xlsx",
            "i postavite ZakljucajArtikl = x.",
        ]
        self._send(
            subject=f"[{self.display_name}] {n} novih proizvoda — {now_str}",
            body="\n".join(lines),
        )

    def _send_removed_products(
        self, products: list[dict[str, Any]], now_str: str
    ) -> None:
        n = len(products)
        lines = [
            f"Dobavljač: {self.display_name}",
            f"Datum runa: {now_str}",
            "",
            f"{n} zaključanih proizvoda nije pronađeno u novom feedu:",
            "",
        ]
        for p in products[:50]:
            sifra = str(p.get("ŠifraOriginal", ""))[:16]
            naziv = str(p.get("Naziv", ""))[:45]
            lines.append(f"  {sifra:<16} {naziv}")
        if n > 50:
            lines.append(f"\n  ... i još {n - 50} proizvoda.")
        lines += [
            "",
            "Preporučujemo provjeru statusa ovih artikala kod dobavljača.",
        ]
        self._send(
            subject=(
                f"[{self.display_name}] {n} zaključanih proizvoda "
                f"nije u feedu — {now_str}"
            ),
            body="\n".join(lines),
        )

    def _send_price_changes(
        self,
        changes: list[dict[str, Any]],
        now_str: str,
        threshold: float,
    ) -> None:
        n = len(changes)
        lines = [
            f"Dobavljač: {self.display_name}",
            f"Datum runa: {now_str}",
            "",
            f"{n} zaključanih proizvoda s promjenom cijene > {threshold}%:",
            "",
            f"  {'Šifra':<13} {'Naziv':<30} {'Polje':<22} {'Staro':>10} {'Novo':>10} {'%':>7}",
            f"  {'-' * 90}",
        ]
        for c in changes[:50]:
            sifra = str(c.get("sifra_original", ""))[:13]
            naziv = str(c.get("naziv", ""))[:30]
            fld = str(c.get("field", ""))[:22]
            old = str(c.get("old_value", ""))
            new = str(c.get("new_value", ""))
            pct = c.get("change_pct", 0)
            sym = "▲" if pct > 0 else "▼"
            lines.append(
                f"  {sifra:<13} {naziv:<30} {fld:<22} {old:>10} {new:>10} "
                f"{sym}{abs(pct):>5.1f}%"
            )
        if n > 50:
            lines.append(f"\n  ... i još {n - 50} promjena.")
        self._send(
            subject=f"[{self.display_name}] {n} promjena cijena > {threshold}% — {now_str}",
            body="\n".join(lines),
        )

    def _send_availability_changes(
        self, products: list[dict[str, Any]], now_str: str
    ) -> None:
        n = len(products)
        lines = [
            f"Dobavljač: {self.display_name}",
            f"Datum runa: {now_str}",
            "",
            f"{n} zaključanih proizvoda postalo nedostupno (količina = 0):",
            "",
        ]
        for p in products[:50]:
            sifra = str(p.get("ŠifraOriginal", p.get("sifra_original", "")))[:16]
            naziv = str(p.get("Naziv", p.get("naziv", "")))[:45]
            lines.append(f"  {sifra:<16} {naziv}")
        if n > 50:
            lines.append(f"\n  ... i još {n - 50} proizvoda.")
        self._send(
            subject=f"[{self.display_name}] {n} zaključanih proizvoda nedostupno — {now_str}",
            body="\n".join(lines),
        )

    def _send_low_stock(
        self,
        products: list[dict[str, Any]],
        now_str: str,
        threshold: int,
    ) -> None:
        n = len(products)
        lines = [
            f"Dobavljač: {self.display_name}",
            f"Datum runa: {now_str}",
            "",
            f"{n} zaključanih proizvoda s zalihom ≤ {threshold}:",
            "",
            f"  {'Šifra':<16} {'Naziv':<40} {'Zaliha':>8}",
            f"  {'-' * 66}",
        ]
        for p in products[:50]:
            sifra = str(p.get("ŠifraOriginal", ""))[:16]
            naziv = str(p.get("Naziv", ""))[:40]
            qty = str(p.get("Količina", ""))
            lines.append(f"  {sifra:<16} {naziv:<40} {qty:>8}")
        if n > 50:
            lines.append(f"\n  ... i još {n - 50} proizvoda.")
        self._send(
            subject=(
                f"[{self.display_name}] {n} proizvoda s niskom "
                f"zalihom (≤{threshold}) — {now_str}"
            ),
            body="\n".join(lines),
        )


def _parse_qty(value: str) -> float | None:
    """Parse a quantity string (European or dot decimal) to float.

    Returns None when empty or non-numeric.

    Args:
        value: String like "100" or "0,00".

    Returns:
        Parsed float, or None.
    """
    s = value.strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None

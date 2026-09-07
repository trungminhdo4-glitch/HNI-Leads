"""
OLF-Export: Ziel-Spalten A–S (sichtbar A–E), drei Worksheets HOT/WARM/POOL.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable

import gspread

from legal_osint_tracker.config.config_loader import get_olf_settings
from legal_osint_tracker.integrations.google_sheets import get_sheets_client
from legal_osint_tracker.integrations.sheet_rate_limiter import default_sheet_rate_limiter
from legal_osint_tracker.models.hni_profile import HNIProfile
from legal_osint_tracker.pipelines.call_priority import call_priority_key
from legal_osint_tracker.pipelines.hinweis_generator import HinweisGenerator, primary_source_url
from legal_osint_tracker.pipelines.olf_classifier import OLFTier

logger = logging.getLogger(__name__)

_VISIBLE_COLS: list[tuple[str, Callable[[HNIProfile], str]]] = [
    ("Name", lambda p: p.name or ""),
    ("Telefonnummer", lambda p: p.kontakt_telefon or ""),
    ("Quelle", lambda p: primary_source_url(p)),
    ("Typ", lambda p: HinweisGenerator.get_typ(p)),
    ("Hinweis", lambda p: _hinweis_cell(p)),
]


def _hinweis_cell(p: HNIProfile) -> str:
    """Hinweis-Spalte ohne ``None``-Strings."""
    gen = HinweisGenerator()
    raw = (p.hinweis or "").strip() or gen.generate(p)
    return raw if raw else ""


def _hidden_vals(p: HNIProfile, tier: OLFTier) -> list[str]:
    """Spalten F–S als Strings."""
    er = p.created_at
    er_s = er.strftime("%Y-%m-%d") if isinstance(er, datetime) else str(er)[:10]
    return [
        tier.value,
        f"{p.confidence:.2f}",
        f"{p.liquidity_score:.2f}",
        f"{p.luxury_score:.2f}",
        f"{p.ba_intent_score:.2f}",
        "Ja" if p.has_ma_listing else "Nein",
        "Ja" if p.insolvenz_flag else "Nein",
        p.kontakt_email or "",
        p.linkedin_url or "",
        p.register_nr or "",
        er_s,
        "; ".join(p.evidence_ids),
        "; ".join(f"{k}={v:.2f}" for k, v in sorted(p.score_components.items())),
        "; ".join(p.discovery_keywords),
    ]


def _full_row(p: HNIProfile, tier: OLFTier) -> list[Any]:
    """Eine Zeile A–R."""
    vis = [fn(p) for _, fn in _VISIBLE_COLS]
    return vis + _hidden_vals(p, tier)


def _match_key(row: list[str]) -> tuple[str, str]:
    """Schlüssel für Duplikat-Erkennung: Name + Register, sonst Name + Erstellt."""
    name = (row[0] or "").strip()
    reg = (row[14] or "").strip() if len(row) > 14 else ""
    er = (row[15] or "").strip()[:10] if len(row) > 15 else ""
    if reg:
        return (name, f"reg:{reg}")
    return (name, f"d:{er}")


class OLFExporter:
    """Schreibt klassifizierte Profile auf drei Tabs; blendet Spalten F–S aus."""

    def export(
        self,
        profiles_with_tiers: list[tuple[HNIProfile, OLFTier]],
        spreadsheet_id: str,
        worksheet_name: str | None = None,
    ) -> dict[str, int]:
        """
        Verteilt Zeilen auf HOT/WARM/POOL; ``worksheet_name`` bleibt aus Kompatibilität ungenutzt.

        Rückgabe: geschriebene Zeilen pro Tabellenblatt.
        """
        _ = worksheet_name
        if not (spreadsheet_id or "").strip():
            logger.warning("OLF-Export: keine spreadsheet_id — übersprungen.")
            return {}
        if not profiles_with_tiers:
            return {}

        o = get_olf_settings()
        ws_map = o.get("worksheets") or {}
        titles = {
            "hot": str(ws_map.get("hot") or "OLF_HOT"),
            "warm": str(ws_map.get("warm") or "OLF_WARM"),
            "pool": str(ws_map.get("pool") or "OLF_POOL"),
        }

        buckets: dict[str, list[tuple[HNIProfile, OLFTier]]] = {"hot": [], "warm": [], "pool": []}
        for p, t in profiles_with_tiers:
            if t == OLFTier.HOT:
                buckets["hot"].append((p, t))
            elif t == OLFTier.WARM:
                buckets["warm"].append((p, t))
            elif t == OLFTier.POOL:
                buckets["pool"].append((p, t))

        default_sheet_rate_limiter.wait_if_needed()
        gc = get_sheets_client()
        sh = gc.open_by_key(str(spreadsheet_id).strip())
        counts: dict[str, int] = {}

        headers = [h for h, _ in _VISIBLE_COLS] + [
            "OLF-Tier",
            "Confidence",
            "Liquiditäts-Score",
            "Luxus-Score",
            "BA-Intent-Score",
            "M&A-Listing",
            "Insolvenz-Flag",
            "Kontakt-Email",
            "LinkedIn-Suche",
            "Register-Nr",
            "Erstellt",
            "Beleg-IDs",
            "Score-Komponenten",
            "Discovery-Keywords",
        ]

        for key in ("hot", "warm", "pool"):
            title = titles[key]
            # Call-Prioritaet: Broker ruft von oben nach unten ab
            # (kontaktierbar > belegt > Score; Schema unveraendert).
            tier_list = sorted(buckets[key], key=lambda pt: call_priority_key(pt[0]))
            if not tier_list:
                counts[title] = 0
                continue
            try:
                ws = sh.worksheet(title)
            except gspread.exceptions.WorksheetNotFound:
                default_sheet_rate_limiter.wait_if_needed()
                ws = sh.add_worksheet(title=title, rows=3000, cols=19)

            existing_rows = ws.get_all_values() or []
            seen: set[tuple[str, str]] = set()
            for r in existing_rows[1:]:
                if len(r) >= 16:
                    seen.add(_match_key(r))

            to_add: list[list[Any]] = []
            hot_offsets: list[int] = []
            warm_offsets: list[int] = []
            for i, (p, tier) in enumerate(tier_list):
                row = _full_row(p, tier)
                mk = _match_key([str(x) for x in row])
                if mk in seen:
                    continue
                seen.add(mk)
                to_add.append(row)
                if tier == OLFTier.HOT:
                    hot_offsets.append(len(to_add) - 1)
                if tier == OLFTier.WARM:
                    warm_offsets.append(len(to_add) - 1)

            if not to_add:
                counts[title] = 0
                continue

            nrow_before = len(existing_rows)
            if (
                not existing_rows
                or [str(x) for x in (existing_rows[0] or [])[: len(headers)]] != headers
            ):
                default_sheet_rate_limiter.wait_if_needed()
                ws.update("A1", [headers], value_input_option="USER_ENTERED")
                nrow_before = max(nrow_before, 1)

            first_new_row = nrow_before + 1

            default_sheet_rate_limiter.wait_if_needed()
            ws.append_rows(to_add, value_input_option="USER_ENTERED")

            sheet_id = ws.id
            try:
                default_sheet_rate_limiter.wait_if_needed()
                sh.batch_update(
                    {
                        "requests": [
                            {
                                "updateDimensionProperties": {
                                    "range": {
                                        "sheetId": sheet_id,
                                        "dimension": "COLUMNS",
                                        "startIndex": 5,
                                        "endIndex": 19,
                                    },
                                    "properties": {"hiddenByUser": True},
                                    "fields": "hiddenByUser",
                                }
                            }
                        ]
                    }
                )
            except Exception as e:
                logger.debug("Spalten ausblenden %s: %s", title, e)

            for off in hot_offsets:
                r = first_new_row + off
                try:
                    default_sheet_rate_limiter.wait_if_needed()
                    ws.format(
                        f"A{r}:E{r}",
                        {"textFormat": {"bold": True}},
                    )
                except Exception as e:
                    logger.debug("HOT Bold %s: %s", r, e)

            for off in warm_offsets:
                r = first_new_row + off
                try:
                    default_sheet_rate_limiter.wait_if_needed()
                    ws.format(
                        f"A{r}",
                        {"textFormat": {"italic": True}},
                    )
                except Exception as e:
                    logger.debug("WARM Italic %s: %s", r, e)

            counts[title] = len(to_add)

        return counts

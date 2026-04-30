import logging
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any, Dict, List, Optional, TypedDict

from legal_osint_tracker.config.config_loader import get_settings
from legal_osint_tracker.models.entities import (
    AnnouncementRecord,
    CompanyRecord,
    LiquidityScore,
    ScoreKomponenten,
)

logger = logging.getLogger(__name__)


def _default_liquidity_scoring() -> Dict[str, Any]:
    """Fallback identisch zu settings.yaml-Standard (keine Magie im Scorer)."""
    return {
        "exit_zeitfenster_monate": 12,
        "weight_kapitalerhoehung": 0.5,
        "weight_gesellschafterwechsel": 0.3,
        "weight_anzahl_meldungen": 0.2,
        "max_meldungen_cap": 5,
        "umsatz_schwellen_eur": [5_000_000, 10_000_000, 50_000_000],
        "umsatz_schwellen_bonus": [0.0, 0.02, 0.04, 0.08],
        "branchen_bonus": {
            "immobilien": 0.05,
            "bau": 0.04,
            "architektur": 0.03,
            "projektentwicklung": 0.05,
        },
        # Bilanzfelder (CompanyRecord): gleiche Skalierung wie Demo-Seed, als Zusatzsignal
        "financial_ek_cap_eur": 15_000_000.0,
        "financial_um_cap_eur": 22_000_000.0,
        "financial_ek_weight": 0.7,
        "financial_um_weight": 0.3,
        "financial_max_add": 0.55,
    }


# Gleiche HRB/HRA wie seed_demo_data / lead_sheet DEMO_COMPANY_REGISTER_NR (nur für Diagnose-Logs)
_DEMO_REGISTER_FOR_SCORE_LOG: frozenset[str] = frozenset(
    {
        "HRB 200001 B",
        "HRB 200002 B",
        "HRB 200003 B",
        "HRA 200004 B",
        "HRB 200005 B",
        "HRB 200006 B",
        "HRB 200007 B",
        "HRB 200008 B",
        "HRB 200009 B",
        "HRB 200010 B",
    }
)


def _load_liquidity_cfg(override: Optional[dict] = None) -> dict:
    base = _default_liquidity_scoring()
    from_yaml = (get_settings().get("liquidity_scoring") or {}) if get_settings() else {}
    merged = {**base, **from_yaml}
    if override:
        merged = {**merged, **override}
    return merged


class LiquidityScorer:
    """Liquiditätsscore nur aus Konfiguration (settings.yaml / .env JSON / Test-Override)."""

    def __init__(self, liquidity_config: Optional[dict] = None):
        self._cfg = _load_liquidity_cfg(liquidity_config)

    def _window_cutoff(self, today: date) -> date:
        months = int(self._cfg.get("exit_zeitfenster_monate", 12))
        return today - timedelta(days=int(round(30.437 * months)))

    def _branchen_bonus(self, company: CompanyRecord) -> float:
        text = f"{company.firmenname} {company.rechtsform}".lower()
        bonus_map: dict = self._cfg.get("branchen_bonus") or {}
        total = 0.0
        for key, b in bonus_map.items():
            if str(key).lower() in text:
                try:
                    total += float(b)
                except (TypeError, ValueError):
                    continue
        cap = float(self._cfg.get("branchen_bonus_cap", 0.12))
        return min(total, cap)

    def _financial_statement_add(self, company: CompanyRecord) -> float:
        """Skaliert Eigenkapital/Umsatz aus Bilanz (0 … financial_max_add)."""
        ek = float(company.eigenkapital_eur or 0.0)
        um = float(company.umsatz_eur or 0.0)
        cap_ek = float(self._cfg.get("financial_ek_cap_eur") or 15_000_000.0)
        cap_um = float(self._cfg.get("financial_um_cap_eur") or 22_000_000.0)
        w_ek = float(self._cfg.get("financial_ek_weight") or 0.7)
        w_um = float(self._cfg.get("financial_um_weight") or 0.3)
        mx = float(self._cfg.get("financial_max_add") or 0.55)
        ek_n = min(1.0, ek / cap_ek) if cap_ek > 0 else 0.0
        um_n = min(1.0, um / cap_um) if cap_um > 0 else 0.0
        blend = w_ek * ek_n + w_um * um_n
        return max(0.0, min(mx, mx * blend))

    def _umsatz_tier_bonus(self, max_sum: float) -> float:
        schwellen = self._cfg.get("umsatz_schwellen_eur") or []
        bonuses = self._cfg.get("umsatz_schwellen_bonus") or []
        if not schwellen or not bonuses:
            return 0.0
        tier = 0
        for i, s in enumerate(schwellen):
            try:
                if max_sum >= float(s):
                    tier = i + 1
            except (TypeError, ValueError):
                continue
        if tier < len(bonuses):
            try:
                return float(bonuses[tier])
            except (TypeError, ValueError, IndexError):
                return 0.0
        try:
            return float(bonuses[-1])
        except (TypeError, ValueError, IndexError):
            return 0.0

    def _hr_base_score(self, company: CompanyRecord) -> float:
        """
        Minimaler Score nur aus Handelsregister-/Stammfeldern wenn keine BA-Meldungen.
        Deckel 0.25 — kein künstliches Aufblasen.
        """
        # UG = Kleinstkapital — kein HNI-Signal (früh ausfiltern)
        EXCLUDED_RECHTSFORMEN = ("UG (haftungsbeschränkt)", "UG(haftungsbeschränkt)")
        rf_raw = company.rechtsform or ""
        if any(ex in rf_raw for ex in EXCLUDED_RECHTSFORMEN):
            return 0.0
        if "UG" in rf_raw and "haftungsbeschr" in rf_raw.lower():
            return 0.0
        if company.status == "geloescht":
            return 0.05
        score = 0.0
        rf = (company.rechtsform or "").strip()
        if rf and "GmbH" in rf:
            score += 0.10
        if company.status != "geloescht":
            score += 0.05
        holding_terms = ["holding", "beteiligung", "investment", "capital", "kapital"]
        fn = (company.firmenname or "").lower()
        if any(t in fn for t in holding_terms):
            score += 0.10
        return min(0.25, score)

    def score(
        self,
        company: CompanyRecord,
        announcements: List[AnnouncementRecord],
        *,
        cross_reference_hit: bool = False,
    ) -> LiquidityScore:
        if not announcements:
            base = self._hr_base_score(company)
            cr_cfg = get_settings().get("cross_reference") or {}
            cr_bonus_points = float(cr_cfg.get("score_bonus", 30))
            cr_bonus = (cr_bonus_points / 100.0) if cross_reference_hit else 0.0
            final_hr = max(0.0, min(1.0, base + cr_bonus))
            komponenten = ScoreKomponenten(
                kapitalerhoehung_detected=False,
                kapitalerhoehung_summe=None,
                gesellschafterwechsel_detected=False,
                presse_exit_signal=False,
                anzahl_meldungen_12m=0,
                cross_reference_hit=bool(cross_reference_hit),
            )
            return LiquidityScore(
                firmen_id=company.register_nr,
                score=round(final_hr, 4),
                komponenten=komponenten,
                letzte_aktivitaet=None,
                berechnet_am=datetime.now(UTC),
            )

        cfg = self._cfg
        w_kap = float(cfg["weight_kapitalerhoehung"])
        w_ges = float(cfg["weight_gesellschafterwechsel"])
        w_cnt = float(cfg["weight_anzahl_meldungen"])
        cap_n = int(cfg["max_meldungen_cap"])

        now = date.today()
        cutoff = self._window_cutoff(now)
        recent_announcements = [
            a
            for a in announcements
            if a.publikationsdatum is not None and a.publikationsdatum >= cutoff
        ]

        kap_erhoehung = any("Kapitalerhöhung" in a.kategorie for a in recent_announcements)
        gesell_wechsel = any(
            ("Gesellschafterliste" in a.kategorie or "Gesellschafterwechsel" in a.kategorie)
            for a in recent_announcements
        )

        max_sum = 0.0
        for a in recent_announcements:
            if "Kapitalerhöhung" in a.kategorie and a.betrag_eur:
                max_sum = max(max_sum, float(a.betrag_eur))

        v_kap = 1.0 if kap_erhoehung else 0.0
        v_gesell = 1.0 if gesell_wechsel else 0.0

        count = len(recent_announcements)
        if count == 0:
            v_count = 0.0
        else:
            capped_count = min(count, cap_n)
            v_count = math.log1p(capped_count) / math.log1p(cap_n)

        base_score = (w_kap * v_kap) + (w_ges * v_gesell) + (w_cnt * v_count)
        cr_cfg = get_settings().get("cross_reference") or {}
        cr_bonus_points = float(cr_cfg.get("score_bonus", 30))
        cr_bonus = (cr_bonus_points / 100.0) if cross_reference_hit else 0.0
        fin_add = self._financial_statement_add(company)
        extra = (
            self._umsatz_tier_bonus(max_sum)
            + self._branchen_bonus(company)
            + cr_bonus
            + fin_add
        )
        final_score = max(0.0, min(1.0, base_score + extra))

        reg = (company.register_nr or "").strip()
        if reg in _DEMO_REGISTER_FOR_SCORE_LOG:
            ek = float(company.eigenkapital_eur or 0.0)
            um = float(company.umsatz_eur or 0.0)
            cap_ek = float(self._cfg.get("financial_ek_cap_eur") or 15_000_000.0)
            cap_um = float(self._cfg.get("financial_um_cap_eur") or 22_000_000.0)
            w_ek = float(self._cfg.get("financial_ek_weight") or 0.7)
            w_um = float(self._cfg.get("financial_um_weight") or 0.3)
            mx = float(self._cfg.get("financial_max_add") or 0.55)
            ek_n = min(1.0, ek / cap_ek) if cap_ek > 0 else 0.0
            um_n = min(1.0, um / cap_um) if cap_um > 0 else 0.0
            blend = w_ek * ek_n + w_um * um_n
            logger.info(
                "liquidity demo %s | EK=%.0f EUR (norm=%.4f, cap=%.0f) | "
                "Umsatz=%.0f EUR (norm=%.4f, cap=%.0f) | blend=%.4f | fin_add=%.4f | "
                "base(BA)=%.4f (kap=%s ges=%s cnt=%d/%d) | branche+%.4f | cr+%.4f | "
                "tier_kap_max=%.0f -> final=%.4f",
                company.firmenname[:60],
                ek,
                ek_n,
                cap_ek,
                um,
                um_n,
                cap_um,
                blend,
                fin_add,
                base_score,
                v_kap,
                v_gesell,
                count,
                cap_n,
                self._branchen_bonus(company),
                cr_bonus,
                max_sum,
                final_score,
            )

        last_date = None
        dated = [a.publikationsdatum for a in announcements if a.publikationsdatum is not None]
        if dated:
            last_date = max(dated)

        komponenten = ScoreKomponenten(
            kapitalerhoehung_detected=kap_erhoehung,
            kapitalerhoehung_summe=max_sum if max_sum > 0 else None,
            gesellschafterwechsel_detected=gesell_wechsel,
            presse_exit_signal=False,
            anzahl_meldungen_12m=count,
            cross_reference_hit=bool(cross_reference_hit),
        )

        return LiquidityScore(
            firmen_id=company.register_nr,
            score=round(final_score, 4),
            komponenten=komponenten,
            letzte_aktivitaet=last_date,
            berechnet_am=datetime.now(UTC),
        )


class AggregatedPersonDetail(TypedDict):
    total_score: float
    firmen: List[str]
    anzahl_firmen: int


def _coerce_float(v: Any) -> float:
    if v is None:
        return 0.0
    if hasattr(v, "item"):
        try:
            return float(v.item())
        except (TypeError, ValueError):
            pass
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def compute_aggregated_person_detail(person_id: str, kuzu_conn: Any) -> AggregatedPersonDetail:
    """
    Summiert Liquiditäts-Scores aller Firmen, an die eine Person per Geschäftsführer
    oder Gesellschafter-Kante gebunden ist. Zwei getrennte MATCH-Queries (Kùzu: kein [:A|B]).
    """
    pid = (person_id or "").strip()
    q_gf = """
    MATCH (p:Person {id: $pid})-[:IST_GESCHAEFTSFUEHRER]->(c:Company)
    RETURN c.register_nr AS reg, c.firmenname AS name, coalesce(c.liquiditaet_score, 0.0) AS s
    """
    q_ges = """
    MATCH (p:Person {id: $pid})-[:IST_GESELLSCHAFTER]->(c:Company)
    RETURN c.register_nr AS reg, c.firmenname AS name, coalesce(c.liquiditaet_score, 0.0) AS s
    """
    by_reg: dict[str, dict[str, Any]] = {}
    for row in kuzu_conn.run(q_gf, {"pid": pid}) + kuzu_conn.run(q_ges, {"pid": pid}):
        reg = str(row.get("reg") or "").strip()
        if not reg:
            continue
        by_reg[reg] = {
            "name": str(row.get("name") or "").strip(),
            "s": _coerce_float(row.get("s")),
        }
    total = sum(v["s"] for v in by_reg.values())
    names = [v["name"] for v in by_reg.values() if v["name"]]
    return AggregatedPersonDetail(
        total_score=round(total, 4),
        firmen=names,
        anzahl_firmen=len(by_reg),
    )


def compute_aggregated_person_score(person_id: str, kuzu_conn: Any) -> float:
    return float(compute_aggregated_person_detail(person_id, kuzu_conn)["total_score"])

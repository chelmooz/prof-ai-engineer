#!/usr/bin/env python3
"""Qualification des Compute Units de la BC-250 pour la charge Prof IA Engineer.

ADR-002 §5 — le déblocage des CU (24 → 40) est une couche runtime, distincte
du flash BIOS (8 cœurs + ACPI + 512 Mo VRAM). Certaines CU désactivées usine
sont défectueuses : la qualification est individuelle, WGP par WGP, progressive
(36 → 38 → 40), avec blacklist des groupes instables. Repères communautaires
(Old Lamer, mesurés en jeu) : +25 à +30 % à fréquence identique — repères,
pas des seuils (règle AGENTS.md : mesurer, ne pas seuiller).

La mesure Prof IA Engineer est llama-bench sur le candidat Qwen2.5-7B-Instruct-Q6_K
(charge LLM réelle), pas FurMark.

Outils :
  - bc250-cu-live-manager (WinnieLV) — table WGP on-the-fly, mode custom +
    GPU_CU_DISABLE_LIST ; orchestré par bc250-beast module 04.
  - llama-bench (llama.cpp) — pp/tg tokens/s.

Modes :
  --dry-run          afficher le plan sans rien toucher (défaut implicite)
  --ghost            simuler les résultats (T0.-1 : la machine ment au script) —
                     prouve la logique et le JSON sans matériel
  --run-on-target    qualification réelle : root + BC-250 + umr requis

Sortie : bc250_optimal_config.json — mode custom, WGP stables, blacklist,
mesures, provenance. À consommer par bc250-beast (GPU_CU_DISABLE_LIST).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_TOOL = Path.home() / "Projects/AMD-BC-250-at-his-Best/vendor/bc250-cu-live-manager/bc250-cu-live-manager.sh"
DEFAULT_MODEL = Path.home() / "Work/prof_ai_engineer-g1/models/Qwen2.5-7B-Instruct-Q6_K.gguf"
DEFAULT_BENCH = Path("/opt/llama.cpp/build/bin/llama-bench")

# 20 WGP = 40 CU ; progression documentée (guide Old Lamer §5) : 36 → 38 → 40.
PROGRESSIONS = [18, 19, 20]  # WGP actives testées successivement


@dataclass
class RésultatWGP:
    wgp: str
    stables: bool = True
    tg_tokens_s: float | None = None
    pp_tokens_s: float | None = None
    incident: str | None = None


@dataclass
class Profiler:
    tool: Path
    model: Path
    bench: Path
    wgp_liste: list[str]
    duree_max_s: float = 120.0
    journal: list[RésultatWGP] = field(default_factory=list)
    mode: str = "dry-run"

    # ── Préconditions (réel) ─────────────────────────────────────────────
    def preflight(self) -> None:
        """REQUIS CIBLE — root, umr, outil, modèle, binaire bench."""
        if self.mode == "ghost":
            return
        if sys.platform != "linux" or Path("/sys/class/drm/card0").exists() is False:
            raise SystemExit("aucune carte AMD détectée — ce script cible la BC-250")
        if not self.tool.is_file():
            raise SystemExit(f"outil introuvable : {self.tool}")
        if not self.model.is_file():
            raise SystemExit(f"modèle introuvable : {self.model}")
        if not self.bench.is_file():
            raise SystemExit(f"llama-bench introuvable : {self.bench}")

    # ── Intégrations matérielles (points d'entrée bc250-cu-live-manager) ──
    def statut_wgp(self) -> str:
        """Table WGP courante : `bc250-cu-live-manager.sh status`."""
        if self.mode == "ghost":
            return "GHOST: 24 CU actives (stock)"
        return subprocess.run(
            [str(self.tool), "status"], capture_output=True, text=True, check=True
        ).stdout

    def activer_wgp(self, n: int) -> None:
        """Active les n premières WGP — progression, jamais 40 direct."""
        if self.mode == "ghost":
            print(f"    [GHOST] activation {n} WGP simulée")
            return
        # Point d'intégration : l'outil expose l'édition WGP une à une ;
        # la séquence exacte (enable all + masquage, comme le module 04
        # custom) est laissé à l'appelant — voir bc250-beast module 04.
        raise SystemExit("intégration réelle à câbler contre bc250-cu-live-manager (module 04)")

    def restaurer_stock(self) -> None:
        if self.mode == "ghost":
            return
        subprocess.run([str(self.tool), "--yes", "stock-dispatch"], check=False)

    def lire_dmesg_neuf(self) -> str:
        """Erreurs amdgpu apparues depuis le début de la campagne."""
        if self.mode == "ghost":
            return ""
        sortie = subprocess.run(
            ["dmesg", "--since", self._depuis], capture_output=True, text=True
        ).stdout
        return "\n".join(
            ligne for ligne in sortie.splitlines()
            if "amdgpu" in ligne and any(m in ligne.lower() for m in ("error", "fault", "hang"))
        )

    # ── Mesure ────────────────────────────────────────────────────────────
    def mesurer_llama_bench(self, wgp: str) -> tuple[float, float]:
        """tg (génération) et pp (prompt eval) tokens/s sur le candidat."""
        if self.mode == "ghost":
            # Scénario fantôme : harvest map asymétrique du guide (§5) —
            # la WGP 0.1.3 freeze, toutes les autres tiennent. C'est ce
            # scénario qui prouve le chemin blacklist du JSON.
            if wgp == "0.1.3":
                raise TimeoutError("freeze simulé — WGP défaillante (guide §5)")
            return 8.0, 60.0
        chrono = time.monotonic()
        proc = subprocess.run(
            [str(self.bench), "-m", str(self.model), "-p", "128", "-n", "64"],
            capture_output=True, text=True, timeout=self.duree_max_s,
        )
        if time.monotonic() - chrono > self.duree_max_s or proc.returncode != 0:
            raise TimeoutError(f"llama-bench instable (rc={proc.returncode})")
        tg = pp = None  # parsing de la table llama-bench — point d'intégration
        for ligne in proc.stdout.splitlines():
            pass  # TODO(cible) : parser les colonnes tg/pp de llama-bench
        if tg is None:
            raise SystemExit("parsing llama-bench non câblé — squelette")
        return tg, pp

    # ── Campagne ──────────────────────────────────────────────────────────
    def campagne(self) -> dict:
        self._depuis = time.strftime("%Y-%m-%d %H:%M:%S")
        self.preflight()
        print(f"  état initial : {self.statut_wgp().strip()}")
        blacklist: list[str] = []
        for cible in PROGRESSIONS:
            print(f"  → progression {cible * 2} CU ({cible} WGP)")
            self.activer_wgp(cible)
            for wgp in self.wgp_liste:
                try:
                    tg, pp = self.mesurer_llama_bench(wgp)
                    incidents = self.lire_dmesg_neuf()
                    if incidents:
                        raise RuntimeError(f"dmesg amdgpu : {incidents.splitlines()[0]}")
                    self.journal.append(RésultatWGP(wgp, True, tg, pp))
                except (TimeoutError, RuntimeError, subprocess.SubprocessError) as exc:
                    self.journal.append(RésultatWGP(wgp, False, incident=str(exc)))
                    blacklist.append(wgp)
        self.restaurer_stock()
        stables = [r.wgp for r in self.journal if r.stables]
        return {
            "mode": "custom",
            "source": "scripts/hardware/profile_bc250_cus.py",
            "pas": PROGRESSIONS,
            "wgp_stables": sorted(set(stables)),
            "wgp_blacklistees": sorted(set(blacklist)),
            "cu_stables_estimees": 2 * len(set(stables) - set(blacklist)),
            "mesures": [
                {"wgp": r.wgp, "stable": r.stables,
                 "tg_tokens_s": r.tg_tokens_s, "pp_tokens_s": r.pp_tokens_s,
                 "incident": r.incident}
                for r in self.journal
            ],
            "provenance": {
                "outil": str(self.tool),
                "modele": str(self.model),
                "bench": str(self.bench),
                "adr": "ADR-002 §5 — repères Old Lamer : +25-30 % (40 vs 24 CU, fréquence identique)",
                "regle": "mesurer, ne pas seuiller (AGENTS.md n°3)",
            },
        }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tool", type=Path, default=DEFAULT_TOOL)
    p.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    p.add_argument("--bench", type=Path, default=DEFAULT_BENCH)
    p.add_argument("--wgps", default="0.0.0,0.0.1,0.1.0,0.1.1,0.1.2,0.1.3")
    p.add_argument("--out", type=Path, default=Path("bc250_optimal_config.json"))
    g = p.add_mutually_exclusive_group()
    g.add_argument("--ghost", action="store_true", help="simulation déterministe, sans matériel")
    g.add_argument("--run-on-target", action="store_true", help="qualification réelle (root + BC-250)")
    args = p.parse_args()

    mode = "ghost" if args.ghost else ("réel" if args.run_on_target else "dry-run")
    print(f"Prof IA Engineer — qualification CU BC-250 ({mode})")
    if mode == "dry-run":
        print("  plan : status → progression 36→38→40 → llama-bench par WGP → dmesg → JSON")
        print("  relance avec --ghost (logique) ou --run-on-target (matériel)")
        return 0

    prof = Profiler(
        tool=args.tool, model=args.model, bench=args.bench,
        wgp_liste=[w.strip() for w in args.wgps.split(",") if w.strip()],
        mode=mode,
    )
    rapport = prof.campagne()
    args.out.write_text(json.dumps(rapport, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  rapport : {args.out}")
    print(f"  WGP blacklistées : {rapport['wgp_blacklistees'] or 'aucune'}")
    print(f"  → reporter la blacklist dans bc250-beast : GPU_CU_DISABLE_LIST={','.join(rapport['wgp_blacklistees'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

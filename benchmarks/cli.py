"""Command line of the benchmark harness."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

from benchmarks.environment import REPO_ROOT
from benchmarks.harness import Options

DEFAULT_RESULTS = REPO_ROOT / "benchmarks" / "results"
OFFLINE_ORDER = (
    "startup",
    "prepare",
    "scroll",
    "interactions",
    "edition",
    "pdf",
    "session",
    "memory",
)
# Offline variants left out of « all », so that its duration stays the same.
EXTRA_OFFLINE = ("prepare-rich",)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m benchmarks",
        description=(
            "Banc de performance de l’application Tk. Scénarios hors ligne : "
            + ", ".join((*OFFLINE_ORDER, *EXTRA_OFFLINE))
            + " ; « all » les lance tous. « moxfield <url> » mesure un vrai deck "
            "avec le vrai réseau (une seule requête Moxfield)."
        ),
    )
    parser.add_argument(
        "scenario", choices=[*OFFLINE_ORDER, *EXTRA_OFFLINE, "all", "moxfield"]
    )
    parser.add_argument(
        "url", nargs="?", help="URL du deck Moxfield (scénario moxfield)"
    )
    parser.add_argument("--repeat", type=int, default=3, help="tours mesurés (3)")
    parser.add_argument(
        "--warmup", type=int, default=1, help="tours d’échauffement (1)"
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_RESULTS, help="dossier des résultats"
    )
    parser.add_argument(
        "--profile", action="store_true", help="cProfile : .prof et top 40 en texte"
    )
    parser.add_argument(
        "--attribute",
        action="store_true",
        help="PHYREXIAN_PERF=1 : nomme le callback responsable de chaque blocage",
    )
    parser.add_argument(
        "--smoke", action="store_true", help="tailles minuscules (test de fumée)"
    )
    parser.add_argument(
        "--latency-ms",
        type=float,
        default=0.0,
        help="latence simulée de chaque image hors ligne (0)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.scenario == "moxfield" and not args.url:
        _parser().error("le scénario moxfield demande l’URL du deck")
    if args.repeat < 1 or args.warmup < 0:
        _parser().error("--repeat doit valoir au moins 1, --warmup au moins 0")
    if args.attribute:
        os.environ["PHYREXIAN_PERF"] = "1"

    # Before anything imports gui: it reads PHYREXIAN_DATA_DIR at import.
    from benchmarks.isolation import isolate

    isolation = isolate()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir: Path = args.out / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    options = Options(
        repeat=args.repeat,
        warmup=args.warmup,
        smoke=args.smoke,
        profile=args.profile,
        out_dir=out_dir,
        latency_ms=args.latency_ms,
    )

    from benchmarks import environment, report
    from benchmarks.harness import ScenarioResult, run_scenario, write_results
    from benchmarks.scenarios import scenario_named
    from benchmarks.tk_runtime import fine_timer_resolution

    def log(message: str) -> None:
        print(message, flush=True)

    names = list(OFFLINE_ORDER) if args.scenario == "all" else [args.scenario]
    results: list[ScenarioResult] = []
    try:
        with fine_timer_resolution():
            for name in names:
                scenario = scenario_named(name, args.url)
                results.append(run_scenario(scenario, options, isolation, log))
    finally:
        isolation.remove()
    described = environment.describe()
    json_path, summary_path = write_results(
        out_dir, stamp, described, options, results, report.render(described, results)
    )
    log(f"Résultats : {json_path}")
    log(f"Résumé : {summary_path}")
    return 0 if all(result.status == "ok" for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())

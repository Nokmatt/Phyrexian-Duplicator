"""Readable Markdown summary of a benchmark run."""

from __future__ import annotations

import json

from benchmarks.harness import ScenarioResult
from benchmarks.jsontypes import JsonObject, JsonValue
from benchmarks.stats import summarize

STEP_FIELDS = ("calls", "busy_ms", "longest_ms", "end_ms")
LIST_ROWS = 10


def _number(value: float | None) -> str:
    if value is None:
        return "—"
    if abs(value) >= 100:
        return f"{value:.0f}"
    if abs(value) >= 10:
        return f"{value:.1f}"
    return f"{value:.2f}"


def _short(value: JsonValue) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 160 else text[:157] + "…"


def _part(environment: JsonObject, key: str) -> JsonObject:
    value = environment.get(key)
    return value if isinstance(value, dict) else {}


def _environment(environment: JsonObject) -> list[str]:
    os_info, cpu = _part(environment, "os"), _part(environment, "cpu")
    memory, python = _part(environment, "memory"), _part(environment, "python")
    tcl, git = _part(environment, "tcl_tk"), _part(environment, "git")
    state = "modifié" if git.get("dirty") else "propre"
    perf = _part(environment, "flags").get("PHYREXIAN_PERF") or "désactivé"
    return [
        f"- Date : {environment.get('date')}",
        f"- OS : {os_info.get('platform')}",
        f"- CPU : {cpu.get('name')} ({cpu.get('logical_cores')} cœurs logiques)",
        f"- Mémoire : {memory.get('total_mb')} Mo "
        f"(libre {memory.get('available_mb')} Mo)",
        f"- Python {python.get('version')} · Tcl {tcl.get('tcl')} · Tk {tcl.get('tk')}",
        f"- Commit : {git.get('commit')} ({git.get('branch')}, {state})",
        f"- PHYREXIAN_PERF : {perf}",
    ]


def _split_steps(
    metrics: dict[str, list[float]],
) -> tuple[dict[str, list[float]], dict[str, dict[str, float]]]:
    """Separate ``…step.<name>.<field>`` metrics into a step table (medians)."""
    plain: dict[str, list[float]] = {}
    steps: dict[str, dict[str, float]] = {}
    for name, values in metrics.items():
        head, _, field = name.rpartition(".")
        if values and ".step." in f".{head}" and field in STEP_FIELDS:
            step = head.split("step.", 1)[1]
            steps.setdefault(step, {})[field] = summarize(values).median
        elif values:
            plain[name] = values
    return plain, steps


def _metric_table(metrics: dict[str, list[float]]) -> list[str]:
    lines = [
        "| Mesure | n | médiane | p95 | p99 | min | max |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name in sorted(metrics):
        stats = summarize(metrics[name])
        lines.append(
            f"| {name} | {stats.count} | {_number(stats.median)} | "
            f"{_number(stats.p95)} | {_number(stats.p99)} | "
            f"{_number(stats.min)} | {_number(stats.max)} |"
        )
    return [*lines, ""]


def _step_table(steps: dict[str, dict[str, float]]) -> list[str]:
    lines = [
        "Étapes (médianes) : appels, temps cumulé dans l’étape (tous threads), "
        "appel le plus long, fin de l’étape depuis le clic.",
        "",
        "| Étape | appels | cumul (ms) | plus long (ms) | fin à (ms) |",
        "|---|---:|---:|---:|---:|",
    ]
    for step in sorted(steps):
        values = steps[step]
        cells = " | ".join(_number(values.get(field)) for field in STEP_FIELDS)
        lines.append(f"| {step} | {cells} |")
    return [*lines, ""]


def _blocks(result: ScenarioResult) -> list[str]:
    blocks = result.context.blocks.as_json()
    lines = [
        f"Blocages de l’UI : {blocks['over_16ms']} au-delà de 16,7 ms, "
        f"{blocks['over_50ms']} au-delà de 50 ms, pire {blocks['worst_ms']} ms."
    ]
    worst = blocks.get("worst")
    if isinstance(worst, dict):
        inner = f" · dont {worst['inner']}" if worst.get("inner") else ""
        lines.append(f"Pire blocage : {worst['callback']}{inner}")
    culprits = blocks.get("top_callbacks")
    if isinstance(culprits, list) and culprits:
        lines += [
            "",
            "| Responsable | blocages | retard cumulé (ms) | pire (ms) |",
            "|---|---:|---:|---:|",
        ]
        for entry in culprits:
            if isinstance(entry, dict):
                lines.append(
                    f"| {entry['callback']} | {entry['count']} | "
                    f"{entry['total_late_ms']} | {entry['worst_ms']} |"
                )
    return lines


def _pivot(title: str, table: JsonObject) -> list[str]:
    """A ``{column: {row: value}}`` mapping as a Markdown table."""
    columns = [name for name, values in table.items() if isinstance(values, dict)]
    rows: list[str] = []
    for name in columns:
        values = table[name]
        if isinstance(values, dict):
            rows += [row for row in values if row not in rows]
    lines = ["", f"{title} :", "", "| | " + " | ".join(columns) + " |"]
    lines.append("|---|" + "---:|" * len(columns))
    for row in rows:
        cells: list[str] = []
        for name in columns:
            values = table[name]
            value = values.get(row) if isinstance(values, dict) else None
            cells.append(
                _number(float(value)) if isinstance(value, int | float) else "—"
            )
        lines.append(f"| {row} | " + " | ".join(cells) + " |")
    return [*lines, ""]


def _is_pivot(value: JsonValue) -> bool:
    return (
        isinstance(value, dict)
        and bool(value)
        and all(isinstance(inner, dict) for inner in value.values())
    )


def _info(info: JsonObject) -> list[str]:
    lines = ["", "Détails :"]
    for key, value in info.items():
        if isinstance(value, dict) and _is_pivot(value):
            lines += _pivot(key, value)
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f"- {key} :")
            lines += [f"  - {_short(entry)}" for entry in value[:LIST_ROWS]]
        else:
            lines.append(f"- {key} : {_short(value)}")
    return lines


def _scenario(result: ScenarioResult) -> list[str]:
    lines = [
        f"## {result.name} — {result.title}",
        "",
        f"Statut : **{result.status}** · durée {result.duration_s:.1f} s",
        "",
    ]
    if result.error:
        lines += [f"Erreur : `{result.error.strip().splitlines()[-1]}`", ""]
    plain, steps = _split_steps(result.context.metrics)
    if plain:
        lines += _metric_table(plain)
    if steps:
        lines += _step_table(steps)
    lines += _blocks(result)
    if result.context.info:
        lines += _info(result.context.info)
    if result.profile_files:
        files = ", ".join(f"`{path}`" for path in result.profile_files)
        lines += ["", f"Profil : {files}"]
    return [*lines, ""]


def render(environment: JsonObject, results: list[ScenarioResult]) -> str:
    lines = [
        "# Banc de performance Phyrexian Duplicator",
        "",
        *_environment(environment),
        "",
        "Unités : `_ms` millisecondes, `_mb` mégaoctets, `_kb` kilooctets ; "
        "« n » compte les échantillons des tours mesurés (hors échauffement).",
        "",
    ]
    for result in results:
        lines += _scenario(result)
    return "\n".join(lines)

import json
from pathlib import Path

from src.utils import telemetry_line


def _money(value):
    return f"{value:,.0f}" if value is not None else "?"


def _salary_line(band):
    if band.get("min") is None and band.get("max") is None:
        return "Not enough salary data to recommend a band"
    return f"{_money(band.get('min'))} - {_money(band.get('max'))} {band.get('currency', '')} per year"


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def to_markdown(brief: dict, role, location, errors=None) -> str:
    rec = brief["recommendations"]
    notes = brief["run_notes"]

    lines = [
        f"# Talent Market Brief: {role}, {location}",
        "",
        "## Summary",
        brief["summary"],
        "",
        "## Hiring outlook",
        f"**{brief['hiring_outlook']}**: {brief['outlook_reason']}",
        "",
        "## Insights",
        "| Dimension | Insight | Confidence | Postings |",
        "|---|---|---|---|",
    ]
    for i in brief["insights"]:
        lines.append(f"| {i['dimension']} | {_cell(i['text'])} | {i['confidence']} | {i['postings_count']} |")

    lines += [
        "",
        "## Recommendations",
        f"- **Job title:** {rec['job_title']}",
        f"- **Salary band:** {_salary_line(rec['salary_band'])}",
        "- **Lead skills:**",
    ]
    lines += [f"  - {s}" for s in rec["lead_skills"]]

    lines += ["", "## Run notes"]
    if notes["answers"]:
        lines.append("**Questions asked:**")
        lines += [f"- {q} -> {a}" for q, a in notes["answers"].items()]
    lines.append(f"\n**Postings analysed:** {notes['postings_analysed']}")
    if notes["assumptions"]:
        lines.append("\n**Assumptions and steps:**")
        lines += [f"- {a}" for a in notes["assumptions"]]
    grounding = brief.get("grounding")
    if grounding:
        lines.append(f"\n**Grounding:** {grounding['grounded']}/{grounding['checked']} numbers verified against computed stats"
                     + (f", {grounding['fixed']} fixed" if grounding.get("fixed") else ""))
    if brief.get("telemetry"):
        lines.append(f"\n**Run cost:** {telemetry_line(brief['telemetry']).removeprefix('Telemetry: ')}")
    if errors:
        lines.append("\n**Errors:**")
        lines += [f"- {e}" for e in errors]

    return "\n".join(lines) + "\n"


def save_run(brief, state, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    answers = state.get("answers", {})
    md = to_markdown(brief, state.get("role", ""), state.get("location", ""), state.get("errors"))

    (out / "brief.json").write_text(json.dumps(brief, indent=2), encoding="utf-8")
    (out / "brief.md").write_text(md, encoding="utf-8")
    (out / "questions.json").write_text(
        json.dumps({"questions": list(answers), "answers": answers}, indent=2), encoding="utf-8"
    )
    return out

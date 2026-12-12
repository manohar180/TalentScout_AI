"""Generate only real, completed runs. Exports stay local until separately reviewed."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .graph import start_state
from .report import markdown
from .runtime import configuration, live_runner
from .schema import MarketBrief

CASES = {"clear_request": "Data Analyst, Bangalore", "ambiguous_request": "Engineer, Texas"}


def generate(runner, case, dest):
    if dest.exists():
        raise ValueError(f"Output already exists at {dest}. Choose an empty output directory.")
    run = uuid4().hex
    state = runner.run(run, initial=start_state(CASES[case]))
    if case == "ambiguous_request":
        if not state.interrupts or state.interrupts[0].value["kind"] != "clarification":
            raise ValueError("The model did not ask for the expected clarification.")
        state = runner.run(
            run,
            interrupt_id=state.interrupts[0].id,
            reply={"action": "continue", "answer": "Mechanical engineer in Houston, Texas."},
        )
    if state.interrupts or not state.values.get("brief"):
        raise ValueError(
            "Sample did not produce a completed brief. Outcome: "
            + state.values.get("status", "unknown")
        )
    b = MarketBrief.model_validate(state.values["brief"])
    if not b.notes.searches or any(log.error for log in b.notes.searches):
        raise ValueError("A failed provider page makes this run unsuitable as a submission sample.")
    lines = [f"# {b.notes.original}", f"Run date · {b.as_of.isoformat()}"]
    for e in b.notes.exchanges:
        lines.extend(e.questions + [e.answer])
    if not b.notes.exchanges:
        lines.append("The request proceeded without clarification.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as staging:
        output = Path(staging) / "case"
        output.mkdir()
        (output / "brief.json").write_text(b.model_dump_json(indent=2), encoding="utf-8")
        (output / "brief.md").write_text(markdown(b), encoding="utf-8")
        (output / "request.md").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
        output.rename(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[*CASES, "all"], default="all")
    parser.add_argument("--output", type=Path, default=Path("samples"))
    args = parser.parse_args()
    try:
        runner = live_runner(configuration())
        for case in CASES if args.case == "all" else [args.case]:
            generate(runner, case, args.output / case)
    except ValueError as e:
        parser.exit(1, str(e) + "\n")


if __name__ == "__main__":
    main()

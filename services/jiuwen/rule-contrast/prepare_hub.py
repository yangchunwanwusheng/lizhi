"""Build a standalone Agentic Hub Skill from the same selector used by Studio."""

import argparse
from pathlib import Path
from shutil import copyfile


def prepare(parent: Path) -> None:
    root = Path(__file__).resolve().parent
    project = root.parents[2]
    target = parent / "rule-contrast"
    target.mkdir(parents=True, exist_ok=False)
    for name in ("SKILL.md", "scripts/select_input.py", "references/example.json"):
        (target / name).parent.mkdir(exist_ok=True)
        copyfile(root / "hub" / name, target / name)
    copyfile(project / "backend/proofpilot/domain/counterfactual/contrast.py", target / "scripts/contrast.py")
    copyfile(project / "LICENSE", target / "LICENSE")
    copyfile(root / "NOTICE", target / "NOTICE")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    prepare(parser.parse_args().output)

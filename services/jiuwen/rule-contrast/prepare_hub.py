"""把产品正在用的选题函数单独拿出来，确认它离开后端也能运行。已上架的1.0.0源码在hub目录。"""

import argparse
from pathlib import Path
from shutil import copyfile


def prepare(parent: Path) -> None:
    root = Path(__file__).resolve().parent
    project = root.parents[2]
    target = parent / "rule-contrast"
    (target / "scripts").mkdir(parents=True, exist_ok=False)
    (target / "references").mkdir()
    copyfile(root / "studio/select_input.py", target / "scripts/select_input.py")
    copyfile(root / "studio/example.json", target / "references/example.json")
    copyfile(project / "backend/proofpilot/domain/counterfactual/contrast.py", target / "scripts/contrast.py")
    copyfile(project / "LICENSE", target / "LICENSE")
    copyfile(root / "NOTICE", target / "NOTICE")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    prepare(parser.parse_args().output)

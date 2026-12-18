"""从白名单源文件生成独立的Agentic Hub Skill，运行前需安装openjiuwen。"""

import argparse
from pathlib import Path
from shutil import copyfile


def prepare(parent: Path) -> None:
    """输出到新目录，生产工作流与Skill使用同一份回执复核节点。"""
    root = Path(__file__).resolve().parent
    target = parent / "execution-receipt-review"
    target.mkdir(parents=True, exist_ok=False)
    for file in ("SKILL.md", "references/contract.md", "references/example.json", "scripts/review.py"):
        (target / file).parent.mkdir(exist_ok=True)
        copyfile(root / "hub" / file, target / file)
    copyfile(root.parent / "workflows/receipt_review.py", target / "scripts/receipt_review.py")
    copyfile(root.parents[2] / "LICENSE", target / "LICENSE")
    copyfile(root / "NOTICE", target / "NOTICE")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("output", type=Path)
    prepare(cli.parse_args().output)

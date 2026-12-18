"""Prepare the standalone source tree from the production component via an explicit file list."""

import argparse
from pathlib import Path
from shutil import copyfile


def prepare(target: Path) -> None:
    """Only create a new directory so builds cannot overwrite a checkout or collect unrelated files."""
    meta = Path(__file__).resolve().parent
    service = meta.parent
    target.mkdir(parents=True, exist_ok=False)
    package = target / "src/jiuwen_receipt_review"
    package.mkdir(parents=True)
    copyfile(service / "workflows/receipt_review.py", package / "__init__.py")
    copyfile(service / "probes/receipt_review_example.py", package / "demo.py")
    copyfile(service.parents[1] / "LICENSE", target / "LICENSE")
    for name in ("README.md", "NOTICE", "pyproject.toml"):
        copyfile(meta / name, target / name)
    copyfile(meta / "contract_checks.py", target / "test_component.py")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    prepare(parser.parse_args().target)

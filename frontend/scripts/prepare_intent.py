"""Install the optional Pipecat ONNX detector for local browser inference."""

import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

REVISION = "4896f4774cdf1a9c5b581b0cd4a0c4000e8bb854"
SOURCE = f"https://huggingface.co/pipecat-ai/backchannel-detector/resolve/{REVISION}/backchannel-fp32.onnx"
SHA256 = "3e5d47740e5f75211cc78c5df701be9afe7b76c4115144212a18598766909240"
OUTPUT = Path(__file__).resolve().parents[1] / "public" / "voice" / "pipecat-backchannel-fp32.onnx"


def prepare(model: Path | None) -> None:
    if model is None:
        with urlopen(SOURCE, timeout=60) as response:
            data = response.read(4_000_000)
    else:
        data = model.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Pipecat模型与固定版本的SHA-256不符")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(data)
    print(OUTPUT)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", type=Path)
    prepare(cli.parse_args().model)

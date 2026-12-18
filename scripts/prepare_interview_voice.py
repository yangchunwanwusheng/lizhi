"""为面试服务准备可选的本地中英文神经音色。模型归属及许可见NOTICE。"""

import argparse
import hashlib
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

# Pinned SHA-256 for archives from https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models.
# Kokoro digests are also published by the release API. The older Melo digest is from the verified local archive.
ARCHIVES = {
    "melo": ("vits-melo-tts-zh_en", "e58351ed7149f290a54534538badd4077cdbe6fddc964b24d0bee870415d1514"),
    "fp32": ("kokoro-multi-lang-v1_1", "b78e1ac42b852e839cceaafbe88f66806bf5860992d1d7b9a3f2ad1198427aed"),
    "int8": ("kokoro-int8-multi-lang-v1_1", "259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c"),
}
BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models"


def prepare(output: Path, variant: str, archive: Path | None) -> Path:
    name, expected = ARCHIVES[variant]
    target = output / name
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"已存在目标路径，不自动替换：{target}")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        stage = Path(temp)
        if archive is None:
            archive = stage / f"{name}.tar.bz2"
            with urllib.request.urlopen(f"{BASE}/{archive.name}", timeout=90) as source, archive.open("xb") as dest:
                shutil.copyfileobj(source, dest)
        with archive.open("rb") as package:
            if hashlib.file_digest(package, "sha256").hexdigest() != expected:
                raise ValueError("模型压缩包未通过SHA-256校验。")
            package.seek(0)
            with tarfile.open(fileobj=package, mode="r:bz2") as tar:
                for entry in tar:
                    path = Path(entry.name)
                    if (
                        path.is_absolute()
                        or ".." in path.parts
                        or path.parts[:1] != (name,)
                        or not (entry.isdir() or entry.isfile())
                    ):
                        raise ValueError("模型压缩包包含异常路径或链接。")
                    if entry.isfile():
                        dest = stage / path
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with tar.extractfile(entry) as content, dest.open("xb") as out:
                            shutil.copyfileobj(content, out)
        (stage / name).rename(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="模型存放目录，建议位于仓库外")
    parser.add_argument("--archive", type=Path, help="已下载的官方tar.bz2，不提供则访问发布页")
    parser.add_argument("--variant", choices=ARCHIVES, default="melo")
    args = parser.parse_args()
    print(prepare(args.output, args.variant, args.archive))

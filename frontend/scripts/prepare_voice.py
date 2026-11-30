"""将固定的Vosk中文模型准备为Studio使用的本地静态文件。"""

import argparse
import gzip
import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile


MODEL = "vosk-model-small-cn-0.22"
SHA256 = "3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba"
SOURCE = f"https://alphacephei.com/vosk/models/{MODEL}.zip"
OUTPUT = Path(__file__).resolve().parents[1] / "public" / "voice" / f"{MODEL}.tar.gz"


def prepare(archive: Path | None) -> None:
    """校验上游压缩包后生成可原子替换的浏览器模型。"""
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as tmp:
        work = Path(tmp)
        if archive is None:
            archive = work / "source.zip"
            with urlopen(SOURCE, timeout=120) as response, archive.open("wb") as destination:
                shutil.copyfileobj(response, destination)
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
                raise ValueError("中文模型与固定版本的SHA-256不符")
        packed = work / "model.tar.gz"
        with ZipFile(archive) as source, packed.open("wb") as raw:
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
                with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.USTAR_FORMAT) as output:
                    for path in sorted(source.namelist()):
                        info = tarfile.TarInfo("model/" + path.removeprefix(MODEL + "/"))
                        if path.endswith("/"):
                            info.type = tarfile.DIRTYPE
                            info.mode = 0o755
                            output.addfile(info)
                            continue
                        info.size = source.getinfo(path).file_size
                        with source.open(path) as contents:
                            output.addfile(info, contents)
        packed.replace(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--archive", type=Path, help="已下载的官方ZIP")
    prepare(args.parse_args().archive)

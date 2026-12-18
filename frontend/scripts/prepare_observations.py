"""准备临场练习的两个本机视觉模型，支持已下载文件和固定版本下载。"""

import argparse
import hashlib
import shutil
import tempfile
import urllib.request
from pathlib import Path

DESTINATION = Path(__file__).resolve().parents[1] / "public" / "observations"
BASE = "https://storage.googleapis.com/mediapipe-models"
ASSETS = {
    "face_landmarker": (
        "face_landmarker",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    ),
    "pose_landmarker_lite": (
        "pose_landmarker",
        "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
    ),
}


def digest(file: Path) -> str:
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(destination: Path, source: Path | None = None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as folder:
        verified = []
        for name, (family, expected) in ASSETS.items():
            filename = f"{name}.task"
            target = destination / filename
            if target.exists() and digest(target) == expected:
                continue
            pending = Path(folder) / filename
            if source is not None:
                shutil.copyfile(source / filename, pending)
            else:
                url = f"{BASE}/{family}/{name}/float16/1/{filename}"
                with urllib.request.urlopen(url, timeout=90) as response, pending.open("xb") as dest:
                    shutil.copyfileobj(response, dest)
            if digest(pending) != expected:
                raise ValueError(f"{filename} 的SHA-256不符，未更新模型。")
            verified.append((pending, target))
        for pending, target in verified:
            pending.replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="已有两个.task文件的目录，不访问网络")
    parser.add_argument("--output", type=Path, default=DESTINATION)
    args = parser.parse_args()
    install(args.output, args.source)
    print(f"已核实{len(ASSETS)}个视觉模型。")


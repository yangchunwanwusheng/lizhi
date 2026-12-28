"""检查中英文安装说明里的可复制命令。"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("path", ["README.en.md", "docs/deployment.md"])
def test_build_can_clear_inherited_proxies(path):
    text = (ROOT / path).read_text("utf-8")
    assert "Cannot connect to proxy" in text
    assert "docker compose build --build-arg HTTP_PROXY= --build-arg HTTPS_PROXY= --build-arg http_proxy= --build-arg https_proxy=" in text


@pytest.mark.parametrize(("path", "where", "duration"), [
    ("README.en.md", "submission package", "4 to 10 minutes"),
    ("docs/contest/README.md", "提交包", "4到10分钟"),
])
def test_first_time_readers_can_find_the_video_and_clone_before_starting(path, where, duration):
    text = (ROOT / path).read_text("utf-8")
    assert where in text and "demo/demo_video.mp4" in text and duration in text
    assert text.index("git clone https://github.com/yangchunwanwusheng/lizhi.git") < text.index("cd lizhi") < text.index("docker compose up -d --wait")

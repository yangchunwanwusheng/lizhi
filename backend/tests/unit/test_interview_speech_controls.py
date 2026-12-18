"""面试语音的可用性、限流和纯内存输出。"""

import io
import sys
import wave

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from proofpilot.api.routers import interview_speech as voice


def test_capabilities_never_advertise_an_incomplete_voice(tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "_system_voices", lambda: (False, True))
    monkeypatch.setenv("INTERVIEW_KOKORO_DIR", str(tmp_path))
    monkeypatch.setenv("INTERVIEW_MELO_DIR", str(tmp_path))
    (tmp_path / "model.onnx").write_bytes(b"0")
    assert voice.speech_voices() == {"native": False, "english": True, "neural": False, "melo": False}
    with pytest.raises(HTTPException) as failure:
        voice.render_question(voice.RenderRequest(text="请继续。", voice="neural"))
    assert failure.value.status_code == 503


def test_busy_voice_never_opens_a_second_engine(monkeypatch):
    def forbidden(_):
        pytest.fail("synthesizer called despite active request")

    monkeypatch.setattr(voice, "_synthesize_neural", forbidden)
    with voice._neural_slot, pytest.raises(HTTPException) as failure:
        voice.render_question(voice.RenderRequest(text="请继续。", voice="neural"))
    assert failure.value.status_code == 429


def test_speech_output_and_limits(monkeypatch):
    monkeypatch.setattr(voice, "_synthesize_native", lambda _: (16000, b"\x01\x00" * 1600))
    res = voice.render_question(voice.RenderRequest(text="请继续。"))
    assert res.media_type == "audio/wav" and res.headers["cache-control"] == "no-store"
    with wave.open(io.BytesIO(res.body), "rb") as stream:
        assert (stream.getframerate(), stream.getnchannels(), stream.getnframes()) == (16000, 1, 1600)
    for invalid in [
        dict(text="  "),
        dict(text="?" * 1501),
        dict(text="hello", speed="10"),
        dict(text="a", voice="remote"),
    ]:
        with pytest.raises(ValidationError):
            voice.RenderRequest(**invalid)
    monkeypatch.setattr(voice, "_neural_files", lambda **_: True)
    with pytest.raises(HTTPException) as failure:
        voice.render_question(voice.RenderRequest(text="说" * 241, voice="neural"))
    assert failure.value.status_code == 422


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows SAPI")
def test_sapi_outputs_speech_to_a_private_stream_without_playing_audio():
    if not voice.speech_voices()["native"]:
        pytest.skip("no local Chinese voice")
    response = voice.render_question(voice.RenderRequest(text="能不能举一个例子？", speed="fast"))
    with wave.open(io.BytesIO(response.body), "rb") as stream:
        assert stream.getframerate() == 16000
        assert stream.getsampwidth() == 2 and stream.getnchannels() == 1
        assert stream.getnframes() > 1600 and any(stream.readframes(stream.getnframes()))


def test_tempo_changes_duration_without_pitch_shifting():
    np = pytest.importorskip("numpy")
    rate = 24000
    wave_data = np.sin(np.arange(rate * 2) * 2 * np.pi * 180 / rate).astype(np.float32)
    results = [voice._change_tempo(wave_data, rate, key) for key in ("slow", "normal", "fast")]
    assert len(results[0]) > len(results[1]) > len(results[2])
    for samples in results:
        peak = np.argmax(np.abs(np.fft.rfft(samples)))
        assert abs(peak * rate / len(samples) - 180) < 1


@pytest.mark.parametrize(("choice", "expected"), [("melo", 0), ("neural", 7), ("steady", 58)])
def test_voice_choice_uses_allowlisted_speaker_only(monkeypatch, choice, expected):
    from types import SimpleNamespace

    np = pytest.importorskip("numpy")
    got = []

    def generate(text, sid, speed):
        got.append(sid)
        return SimpleNamespace(samples=np.sin(np.arange(3200) * 0.2) * 0.32, sample_rate=16000)

    monkeypatch.setattr(voice, "_neural_files", lambda **_: True)
    monkeypatch.setattr(voice, "_neural_model", lambda *args: SimpleNamespace(generate=generate, num_speakers=103))
    rate, pcm = voice._synthesize_neural(voice.RenderRequest(voice=choice, text="请说说你的项目。"))
    assert got == [expected] and rate == 16000 and len(pcm) == 6400

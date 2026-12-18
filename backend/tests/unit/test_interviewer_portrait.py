"""The rendered interviewer is driven by playback and not by user media."""

from PIL import ImageChops

from proofpilot.api.routers.interview_video import Interviewer
from proofpilot.domain.interviewer_portrait import SIZE, portrait


def test_render_reference_drives_discrete_mouth_and_returns_to_rest():
    host = Interviewer()
    host.update_speech("opening:0")
    assert host.speaking and host.opening == 0
    closed = portrait(0.12, host.speaking, host.opening)
    host.update_speech("opening:3")
    host.update_speech("opening:99")
    assert host.opening == 3
    opened = portrait(0.12, host.speaking, host.opening)
    assert ImageChops.difference(closed, opened).getbbox()
    host.update_speech("listening")
    assert not host.speaking and host.opening is None
    host.update_speech("speaking")
    assert host.speaking and host.opening is None


def test_pose_cache_never_returns_a_shared_frame():
    clean = portrait(0, False)
    frame = portrait(0, False)
    assert frame.mode == "RGB" and frame.size == SIZE == (320, 224)
    frame.putpixel((0, 0), (0, 0, 0))
    assert portrait(0, False).tobytes() == clean.tobytes()
    assert frame.tobytes() != clean.tobytes()


def test_speaking_and_blink_change_the_face_not_the_background():
    listening = portrait(0.12, False)
    speaking = portrait(0.12, True)
    blink = portrait(1.05, False)
    assert ImageChops.difference(listening, speaking).crop((143, 120, 180, 140)).getbbox()
    assert ImageChops.difference(listening, blink).crop((127, 93, 146, 108)).getbbox()
    for frame in (speaking, blink):
        assert frame.crop((0, 0, 80, 130)).tobytes() == listening.crop((0, 0, 80, 130)).tobytes()


def test_appearance_is_an_explicit_render_choice_and_retains_lip_control():
    standard = portrait(0.12, False)
    auburn = portrait(0.12, False, auburn=True)
    speaking = portrait(0.12, True, 3, auburn=True)
    assert standard.tobytes() != auburn.tobytes()
    assert standard.tobytes() == portrait(0.12, False).tobytes()
    assert ImageChops.difference(auburn, speaking).crop((143, 120, 180, 140)).getbbox()

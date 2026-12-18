"""Original illustrated WebRTC host. Only the interviewer's playback state drives expression."""

from functools import lru_cache
from math import sin

from PIL import Image, ImageDraw

SIZE = (320, 224)
_SCALE = 3
_INK = "#213a40"


def portrait(seconds: float, speaking: bool, opening: int | None = None, *, auburn: bool = False) -> Image.Image:
    """Return a fresh RGB frame. The pose is not inferred from the candidate's camera."""
    blink = abs(((seconds + 1.1) % 4.3) - 2.15)
    eyes = 0 if blink < 0.055 else 1 if blink < 0.10 else 2
    # Small rest breaks in a speaking animation. No phoneme timestamps in the current protocol.
    mouth = 0
    if speaking and opening is not None:
        mouth = opening
    elif speaking:
        mouth = round(3 * abs(sin(seconds * 12.6)) * (0.78 + 0.22 * sin(seconds * 6.3)))
    frame = _studio().copy()
    lift = round(1.35 * sin(seconds * 1.79))
    if auburn:
        hair = _back_hair()
        frame.paste(hair, (81, 19 + lift), hair)
    torso = _jacket(auburn)
    frame.paste(torso, (0, 141 + lift), torso)
    face = _head(eyes, mouth, auburn)
    nod = 1.4 * sin(seconds * 3.5) if speaking else 0
    frame.paste(face, (80 + round(sin(seconds * 0.96)), round(nod + lift * 0.65)), face)
    return frame


class _Art:
    """Draw at three times the target resolution; the small set of poses is cached."""

    def __init__(self, width, height, offset=(0, 0), background=None):
        self.size = (width, height)
        self.origin = offset
        self.image = Image.new("RGBA", (width * _SCALE, height * _SCALE), background)
        self.draw = ImageDraw.Draw(self.image)

    def points(self, coords):
        return tuple(round((n - self.origin[i % 2]) * _SCALE) for i, n in enumerate(coords))

    def shape(self, color, *coords):
        self.draw.polygon(self.points(coords), fill=color)

    def oval(self, color, *coords):
        self.draw.ellipse(self.points(coords), fill=color)

    def box(self, color, *coords, radius=0, outline=None, width=1):
        self.draw.rounded_rectangle(
            self.points(coords), radius * _SCALE, fill=color, outline=outline, width=round(width * _SCALE)
        )

    def line(self, color, width, *coords):
        self.draw.line(self.points(coords), fill=color, width=round(width * _SCALE), joint="curve")

    def finish(self):
        return self.image.resize(self.size, Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def _studio():
    art = _Art(*SIZE, background="#e7ede4")
    art.shape("#f2f2e9", 0, 0, 203, 0, 93, 224, 0, 224)
    # Window with receding ridges and a low sun.
    art.box("#f9f9f0", 10, -7, 119, 165)
    art.box("#d8e8e1", 17, -4, 112, 156)
    art.oval("#efbb7d", 40, 30, 74, 64)
    art.shape("#b0cfc2", 17, 77, 41, 58, 65, 72, 93, 46, 112, 64, 112, 156, 17, 156)
    art.shape("#84b3a6", 17, 91, 38, 83, 51, 86, 79, 66, 112, 88, 112, 156, 17, 156)
    art.shape("#61968c", 17, 91, 58, 111, 101, 92, 112, 101, 112, 156, 17, 156)
    art.box("#f9f9f0", 80, 0, 85, 160)
    art.box("#f9f9f0", 17, 118, 112, 123)
    art.box("#d9ddd1", 6, 163, 126, 170)
    # A shelf and a potted plant, kept away from the face and the video captions.
    for x, height, width, color in [
        (243, 39, 12, "#8aa99b"),
        (256, 47, 8, "#457671"),
        (265, 43, 14, "#fffdf4"),
        (280, 48, 10, "#cb9764"),
    ]:
        art.box(color, x, 102 - height, x + width, 102, radius=1)
        art.line("#d9dbc5", 1, x + 2, 96, x + width - 2, 96)
    art.box("#bfac90", 227, 102, 320, 108, radius=1)
    art.box("#d8ddcf", 234, 108, 320, 113)
    art.line("#658d7d", 2, 267, 185, 264, 146, 250, 129)
    art.line("#658d7d", 2, 267, 177, 283, 135)
    art.shape("#388074", 265, 155, 249, 149, 236, 124, 255, 134)
    art.shape("#589b85", 273, 163, 278, 138, 294, 122, 290, 146)
    art.shape("#24665f", 271, 171, 286, 155, 304, 154, 292, 167)
    art.box("#cf946c", 249, 173, 291, 210, radius=5)
    art.box("#e2ad80", 246, 170, 294, 178, radius=2)
    art.box("#bca58b", 0, 205, 320, 224)
    return art.finish().convert("RGB")


@lru_cache(maxsize=1)
def _back_hair():
    art = _Art(158, 164, (81, 19))
    art.oval("#543737", 93, 21, 226, 161)
    art.shape("#543737", 93, 86, 226, 86, 228, 138, 236, 161, 209, 174, 111, 174, 86, 162, 92, 133)
    art.shape("#734742", 100, 80, 102, 129, 96, 159, 104, 148, 108, 130, 105, 80)
    art.shape("#734742", 221, 85, 221, 139, 227, 156, 216, 145, 212, 111)
    return art.finish()


@lru_cache(maxsize=2)
def _jacket(auburn):
    art = _Art(320, 88, (0, 141))
    art.shape(
        "#7d4753" if auburn else "#245b59",
        58,
        229,
        66,
        201,
        74,
        188,
        87,
        180,
        141,
        158,
        179,
        158,
        231,
        179,
        245,
        188,
        254,
        201,
        262,
        229,
    )
    shade = "#583743" if auburn else "#164344"
    art.shape(shade, 58, 229, 66, 201, 79, 186, 88, 229)
    art.shape(shade, 262, 229, 254, 201, 240, 186, 233, 229)
    art.box("#e3a17e", 139, 141, 181, 189, radius=5)
    art.shape("#ba735f", 139, 152, 181, 150, 181, 160, 150, 174, 139, 170)
    art.shape("#f6f5ed", 132, 164, 160, 183, 188, 164, 183, 229, 136, 229)
    art.shape("#bbd5ce", 132, 160, 160, 183, 142, 199, 128, 168)
    art.shape("#bbd5ce", 188, 160, 160, 183, 178, 199, 192, 168)
    art.shape("#fffdf4", 136, 155, 160, 183, 143, 194, 121, 165)
    art.shape("#fffdf4", 184, 155, 160, 183, 177, 194, 199, 165)
    for side in (-1, 1):
        art.shape(
            "#9b5863" if auburn else "#367771",
            160 + side * 28,
            159,
            160 + side * 49,
            170,
            160 + side * 44,
            185,
            160 + side * 52,
            190,
            160 + side * 22,
            229,
            160 + side * 15,
            229,
        )
    art.line("#d1ddd7", 1, 160, 185, 160, 228)
    art.oval("#b3c9c2", 165, 202, 169, 206)
    art.oval("#eeba73", 200, 184, 206, 190)
    return art.finish()


@lru_cache(maxsize=24)
def _head(eyes, mouth, auburn):
    art = _Art(160, 169, (80, 0))
    if auburn:
        art.oval("#543737", 95, 16, 221, 140)
    else:
        art.oval(_INK, 101, 24, 220, 145)
        art.oval(_INK, 109, 17, 190, 81)
        art.oval(_INK, 158, 24, 218, 90)
    for x in (107, 213):
        art.oval("#eca681", x - 10, 90, x + 10, 118)
        art.oval("#cc8066", x - 6, 96, x + 6, 111)
    art.box("#f3b890", 108, 41, 212, 149, radius=39)
    art.oval("#f3b890", 110, 68, 210, 161)
    art.shape("#de9877", 109, 88, 118, 76, 120, 121, 126, 140, 137, 154, 122, 143, 112, 130)
    art.oval("#f8c49e", 122, 52, 209, 150)
    if auburn:
        art.shape("#543737", 98, 69, 113, 42, 137, 24, 183, 24, 210, 41, 218, 80, 211, 99,
                  205, 76, 190, 62, 178, 43, 164, 56, 142, 67, 117, 73, 109, 102)
        art.shape("#845149", 105, 57, 123, 33, 144, 25, 166, 25, 137, 36, 121, 50)
        art.shape("#986052", 111, 64, 150, 46, 170, 32, 154, 50, 131, 61)
        for x in (104, 216):
            art.oval("#fae4ac", x-3, 112, x+3, 118)
    else:
        _fringe(art)
    for x in (137, 183):
        art.oval("#eaa686", x - 11, 113, x + 10, 119)
        art.line("#493e39", 2.6, x - 11, 84, x - 5, 81, x + 4, 80, x + 10, 82)
        if eyes:
            h = 2.6 * eyes
            art.oval(_INK, x - 4, 100 - h, x + 4, 100 + h)
            art.oval("white", x, 98 - h / 2, x + 2, 100 - h / 2)
        else:
            art.line(_INK, 2, x - 5, 100, x, 102, x + 5, 100)
        if not auburn:
            art.box(None, x - 18, 89, x + 18, 112, radius=10, outline="#30494a", width=2.2)
    if not auburn:
        art.line(_INK, 2, 155, 96, 160, 95, 165, 96)
        art.line(_INK, 2, 109, 94, 119, 96)
        art.line(_INK, 2, 201, 96, 211, 94)
    art.line("#c67d60", 1.6, 160, 102, 157, 114, 161, 116)
    if mouth:
        art.oval("#884e47", 150, 126 - mouth, 170, 128 + mouth * 2)
        art.oval("#e58d7d", 155, 127 + mouth, 165, 128 + mouth * 2)
    else:
        art.line("#894e43", 2, 149, 126, 154, 129, 160, 130, 166, 129, 171, 126)
    return art.finish()


def _fringe(art):
    art.shape(
        _INK,
        101,
        62,
        112,
        39,
        148,
        23,
        190,
        32,
        209,
        45,
        217,
        76,
        211,
        99,
        205,
        83,
        201,
        64,
        188,
        52,
        171,
        65,
        150,
        72,
        132,
        71,
        144,
        62,
        124,
        70,
        116,
        85,
        109,
        97,
    )
    art.shape("#355157", 112, 57, 126, 33, 149, 26, 171, 27, 146, 33, 130, 44)
    art.shape("#476166", 131, 55, 152, 38, 179, 32, 163, 41)

"""Rewrites a text so that the voice reads it as a person would: « 16 h 48 » -> « 16 heures 48 ».

No Home Assistant here, so the rules are tested offline (tests/test_spoken.py).
"""
import re

# « Heure » and the unsaid « minute » are feminine; the voice would say « vingt et un heures ».
FEMININE = {1: "une", 21: "vingt et une", 31: "trente et une", 41: "quarante et une", 51: "cinquante et une"}

ROUND_THE_CLOCK = re.compile(r"\b24\s*h(?:eures)?\s*/\s*24\b", re.IGNORECASE)
# 16 h 48, 16h48, 16 heures 48, 21 h, 16:48; not 3,21 h nor 1:02:03.
TIME = re.compile(
    r"(?<![\d:.,])([01]?\d|2[0-4])"
    r"(?:\s*(?:heures?|h)(?:\s*([0-5]\d)(?![\d:]|[.,]\d))?(?![^\W\d_])|:([0-5]\d)(?![\d:]|[.,]\d))",
    re.IGNORECASE,
)
HOURS = re.compile(r"(?<=\d)\s*h\b(?!\s*/)", re.IGNORECASE)  # what is left: 48 h, 1,5 h
DEGREES = re.compile(r"(\d+(?:[.,]\d+)?)\s*°(?:\s*C\b)?(?!\s*F\b)")
NUMBER = re.compile(r"\bn[°º]\s*(?=\d)", re.IGNORECASE)
END_OF_SENTENCE = re.compile(r"[.!?…]\s+|\n+")


def spoken(text):
    """The text as it should be read aloud."""
    text = ROUND_THE_CLOCK.sub("24 heures sur 24", text)
    text = TIME.sub(_time, text)
    text = HOURS.sub(" heures", text)
    text = DEGREES.sub(_degrees, text)
    return NUMBER.sub("numéro ", text)


async def spoken_stream(chunks):
    """Same for a text arriving in pieces, cut anywhere: whole sentences are passed on."""
    waiting = ""
    async for chunk in chunks:
        waiting += chunk
        ends = [m.end() for m in END_OF_SENTENCE.finditer(waiting)]
        if ends:
            yield spoken(waiting[: ends[-1]])
            waiting = waiting[ends[-1] :]
    if waiting:
        yield spoken(waiting)


def _time(match):
    hour, minute = int(match[1]), int(match[2] or match[3] or 0)
    said = f"{FEMININE.get(hour, hour)} {'heure' if hour < 2 else 'heures'}"
    return f"{said} {FEMININE.get(minute, minute)}" if minute else said


def _degrees(match):
    return f"{match[1]} {'degré' if float(match[1].replace(',', '.')) < 2 else 'degrés'}"

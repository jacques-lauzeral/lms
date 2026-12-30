"""How the voice assistant reads times, degrees and numbers aloud (friendly_assist/spoken.py)."""
import asyncio
import importlib.util
import pathlib
import unittest

PATH = pathlib.Path(__file__).parent.parent / "homeassistant/custom_components/friendly_assist/spoken.py"
spec = importlib.util.spec_from_file_location("spoken", PATH)  # not the package: it needs Home Assistant
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Spoken(unittest.TestCase):
    def check(self, cases):
        for written, said in cases.items():
            with self.subTest(written):
                self.assertEqual(module.spoken(written), said)

    def test_times(self):
        self.check({
            "Il est 16 h 48.": "Il est 16 heures 48.",
            "Il est 16h48": "Il est 16 heures 48",
            "Il est 16\u202fh\u00a048.": "Il est 16 heures 48.",
            "Il est 16:48": "Il est 16 heures 48",
            "Il est 09:05": "Il est 9 heures 5",
            "Il est 9 heures 05.": "Il est 9 heures 5.",
            "À 21 h, puis 21 heures.": "À vingt et une heures, puis vingt et une heures.",
            "Il est 1 h 21.": "Il est une heure vingt et une.",
            "Il est 00:10": "Il est 0 heure 10",
            "De 8 h à 12:00.": "De 8 heures à 12 heures.",
            "De 14h-16h": "De 14 heures-16 heures",
        })

    def test_durations(self):
        self.check({
            "Dans 48 h.": "Dans 48 heures.",
            "Environ 1,5 h.": "Environ 1,5 heures.",
            "Ouvert 24h/24.": "Ouvert 24 heures sur 24.",
        })

    def test_degrees_and_numbers(self):
        self.check({
            "Il fait 20 °C.": "Il fait 20 degrés.",
            "Il fait -3,5°C dehors": "Il fait -3,5 degrés dehors",
            "Il fait 1°.": "Il fait 1 degré.",
            "Épisode n° 3, N°4": "Épisode numéro 3, numéro 4",
        })

    def test_left_alone(self):
        for text in ("Je mets France Inter.", "Le son est à 30.", "Il y a 3 hommes et 12 histoires.",
                     "Il a gagné 3:2.", "Durée 1:02:03.", "Le 12 mars 2026.", "À 130 km/h.",
                     "Il a dormi 2 heures 30 minutes.", "Vers 13 heures.", "Il fait 68 °F."):
            with self.subTest(text):
                self.assertEqual(module.spoken(text), text)

    def test_text_arriving_in_pieces(self):
        async def said(pieces):
            async def stream():
                for piece in pieces:
                    yield piece
            return [text async for text in module.spoken_stream(stream())]

        text = "Il est 16 h 48. Il fait 20 °C ! Bonne soirée"
        expected = "Il est 16 heures 48. Il fait 20 degrés ! Bonne soirée"
        for size in range(1, len(text) + 1):
            pieces = [text[i:i + size] for i in range(0, len(text), size)]
            self.assertEqual("".join(asyncio.run(said(pieces))), expected)
        self.assertEqual(len(asyncio.run(said(list(text)))), 3)  # sentence by sentence, not all at the end
        self.assertEqual(asyncio.run(said([])), [])


if __name__ == "__main__":
    unittest.main()

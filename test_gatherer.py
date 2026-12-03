import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from gatherer import ApiLogger, GathererCatalog, _card_objects, _normalise_card, choose_from_printings


class GathererParserTests(unittest.TestCase):
    def test_extracts_card_data_from_next_stream(self):
        """Les objets carte intégrés au flux React sont récupérés une seule fois."""
        stream = '0:' + json.dumps({
            "cards": {
                "items": [{"resourceId": "card-1", "instanceName": "Cosse de gestation",
                           "languageCode": "fr", "setCode": "NPH"}]
            }
        }, ensure_ascii=False, separators=(",", ":"))
        html = f"<script>self.__next_f.push([1,{json.dumps(stream)}])</script>"
        cards = _card_objects(html)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["resourceId"], "card-1")
        self.assertEqual(cards[0]["instanceName"], "Cosse de gestation")

    def test_normalises_gatherer_image_and_language_fields(self):
        """Les champs bruts Gatherer deviennent des URI et identifiants utilisables."""
        card = _normalise_card({
            "resourceId": "fr-1", "instanceName": "Cosse de gestation", "oracleName": "Birthing Pod",
            "languageCode": "fr", "language": {"code": "fr-fr"}, "setCode": "NPH",
            "cardNumber": "104", "nameKebab": "birthing-pod", "imageUrls": {
                "default": "https://gatherer-static.wizards.com/Cards/medium/fr-1.png",
                "medium": "https://gatherer-static.wizards.com/Cards/medium/fr-1.webp"},
        })
        self.assertEqual(card["lang"], "fr")
        self.assertEqual(card["set"], "NPH")
        self.assertEqual(card["image_uris"]["png"].rsplit("/", 1)[-1], "fr-1.png")
        self.assertIn("gatherer.wizards.com/NPH/fr-fr/104/birthing-pod", card["gatherer_uri"])

    def test_french_is_preferred_even_when_english_is_newer(self):
        """La préférence linguistique française passe avant la date de parution."""
        french = {"lang": "fr", "released_at": "2011-01-01", "image_uris": {"png": "fr.png"}}
        english = {"lang": "en", "released_at": "2026-01-01", "image_uris": {"png": "en.png"}}
        selected, warning = choose_from_printings([english, french])
        self.assertIs(selected, french)
        self.assertEqual(warning, "")


class ApiLoggerTests(unittest.TestCase):
    def test_writes_request_to_file_and_callback(self):
        """Le journal écrit une ligne persistante et notifie le panneau de logs."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "api.log"
            emitted = []
            logger = ApiLogger(path, emitted.append)
            logger.request("Gatherer", "GET", "https://gatherer.wizards.com/search?searchTerm=Birthing+Pod",
                           200, 0.25, 1234)
            self.assertIn("Gatherer GET gatherer.wizards.com/search?searchTerm=Birthing+Pod", path.read_text(encoding="utf-8"))
            self.assertEqual(len(emitted), 1)
            self.assertIn("HTTP 200", emitted[0])

    def test_gatherer_search_retries_a_temporary_502(self):
        """Un 502 est journalisé puis retenté jusqu’à une réponse valide."""
        class FakeResponse:
            def __init__(self, status, body):
                self.status_code = status
                self.content = body
                self.text = body.decode("utf-8")
                self.headers = {}

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            emitted = []
            logger = ApiLogger(callback=emitted.append)
            catalog = GathererCatalog(Path(directory), logger)
            catalog.session.get = unittest.mock.Mock(side_effect=[
                FakeResponse(502, b"Bad Gateway"), FakeResponse(200, b"page")])
            with patch("gatherer.time.sleep"):
                body = catalog._get("https://gatherer.wizards.com/search?searchTerm=Test")
            self.assertEqual(body, "page")
            self.assertEqual(catalog.session.get.call_count, 2)
            self.assertIn("HTTP 502", emitted[0])
            self.assertIn("HTTP 200", emitted[-1])


if __name__ == "__main__":
    unittest.main()

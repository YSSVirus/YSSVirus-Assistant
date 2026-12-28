"""Words and rules for translating, in any language (wordstore.py)."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wordstore as W  # noqa: E402


class Words(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)

    def add(self, src, dst, *pairs, who="a", rules=()):
        W.add(self.d, who, src, dst, [{"term": a, "said": b, "note": n} for a, b, n in ((*p, "")[:3] for p in pairs)], rules)

    def find(self, text, *langs, who="a"):
        return W.for_text(self.d, who, text, list(langs))

    def test_only_what_occurs_in_the_text(self):
        self.add("English", "Spanish (Mexico)", ("car", "carro", "everyday"), ("tree", "\u00e1rbol"), ("ice cream", "nieve"))
        got = self.find("Translate to Spanish: The CARS and the ice-cream", "Spanish")
        self.assertIn("car = carro (everyday)", got)
        self.assertIn("ice cream = nieve", got)
        self.assertNotIn("tree", got)
        self.assertEqual(self.find("nothing here", "Spanish"), "")

    def test_both_directions(self):
        self.add("English", "Spanish", ("car", "carro"))
        self.assertIn("Spanish > English: carro = car", self.find("mi carro es rojo", "English"))

    def test_every_script(self):
        for lang, word, text in (("Japanese", "\u51b7\u8535\u5eab", "\u65b0\u3057\u3044\u51b7\u8535\u5eab\u3092\u8cb7\u3063\u305f"), ("Thai", "\u0e15\u0e39\u0e49\u0e40\u0e22\u0e47\u0e19", "\u0e09\u0e31\u0e19\u0e0b\u0e37\u0e49\u0e2d\u0e15\u0e39\u0e49\u0e40\u0e22\u0e47\u0e19\u0e43\u0e2b\u0e21\u0e48"),
                                 ("Hindi", "\u0939\u093f\u0928\u094d\u0926\u0940", "\u092f\u0939 \u0939\u093f\u0928\u094d\u0926\u0940 \u0939\u0948"), ("Arabic", "\u0633\u064a\u0627\u0631\u0629", "\u0647\u0630\u0647 \u0633\u064a\u0627\u0631\u0629 \u062c\u062f\u064a\u062f\u0629"),
                                 ("French", "l'eau", "Je bois de l\u2019eau."), ("Hawaiian", "\u02bb\u014dlelo", "ka \u02bb\u014dlelo Hawai\u02bbi"), ("Cherokee", "\u13e3\u13b3\u13a9", "\u13e3\u13b3\u13a9 \u13a6\u13ec\u13c2\u13af\u13cd\u13d7")):
            self.add(lang, "English", (word, f"x-{lang}"))
            self.assertIn(f"x-{lang}", self.find(text, "English"), lang)

    def test_regions(self):
        self.add("English", "Spanish (Mexico)", ("car", "carro"))
        self.add("English", "Spanish (Spain)", ("car", "coche"))
        self.assertNotIn("coche", self.find("the car", "Spanish (Mexico)"))
        both = self.find("the car", "Spanish")
        self.assertTrue("coche" in both and "carro" in both)
        self.assertEqual(self.find("the car", "German"), "")

    def test_rules(self):
        self.add("", "German", rules=["Say du [always]"])
        self.assertEqual(self.find("hello", "German"), "Rule for German: Say du (always)")
        self.assertEqual(self.find("hello", "French"), "")

    def test_a_correction_replaces_and_known(self):
        i = [{"term": "Car", "said": "coche"}]
        W.add(self.d, "a", "english", "spanish", i)
        self.assertTrue(W.known(self.d, "a", "English", "Spanish", i))
        self.assertFalse(W.known(self.d, "a", "English", "Spanish", [{"term": "car", "said": "carro"}]))
        self.add("English", "Spanish", ("car", "carro"))
        got = W.listing(self.d, "a")
        self.assertEqual([(w["term"], w["said"]) for w in got["words"]], [("car", "carro")])

    def test_everyone_has_their_own(self):
        self.add("English", "Spanish", ("car", "carro"))
        self.assertEqual(self.find("car", "Spanish", who="b"), "")
        W.remove(self.d, "b", word=W.listing(self.d, "a")["words"][0]["id"])
        self.assertEqual(len(W.listing(self.d, "a")["words"]), 1)
        W.remove(self.d, "a", pair=("English", "Spanish"))
        self.assertEqual(W.listing(self.d, "a")["pairs"], [])

    def test_lists_in_and_out(self):
        self.assertEqual(W.bring(self.d, "a", "\ufeffterm;translation\ncar;carro\n\nhouse;casa;note\n;x\n", "English", "Spanish"), 2)
        out = W.export(self.d, "a")
        self.assertEqual(W.bring(self.d, "b", out), 2)
        self.assertEqual(W.export(self.d, "b"), out)
        for bad in ("", "just text", None):
            with self.assertRaises(W.WordsError):
                W.bring(self.d, "a", bad, "English", "Spanish")
        with self.assertRaises(W.WordsError):
            W.bring(self.d, "a", "car,carro")

    def test_search(self):
        self.add("English", "Spanish", ("car", "carro"), ("100%_x", "cien"))
        self.assertEqual(W.listing(self.d, "a", "CARR")["found"], 1)
        self.assertEqual(W.listing(self.d, "a", "%")["found"], 2)   # no letters in it: everything

    def test_a_long_list_stays_quick(self):
        W.bring(self.d, "a", "\n".join(f"word{i} thing,wort{i}" for i in range(60000)), "English", "German")
        t = time.time()
        got = self.find("say word59999 thing " + "and more text " * 3000, "German")
        self.assertIn("wort59999", got)
        self.assertLess(time.time() - t, 3)

    def test_nothing_kept_makes_no_file(self):
        self.assertEqual(self.find("x", "German"), "")
        W.listing(self.d, "a")
        self.assertFalse((self.d / "words.db").exists())


if __name__ == "__main__":
    unittest.main()

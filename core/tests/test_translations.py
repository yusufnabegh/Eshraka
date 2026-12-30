"""Every text in the code and the templates must have an Arabic translation."""

import ast
import re
from pathlib import Path

import polib
from django.conf import settings
from django.test import SimpleTestCase

APPS = [app for app in settings.INSTALLED_APPS if not app.startswith("django.")]
ROOT = Path(settings.BASE_DIR)


def texts_in_code():
    for app in APPS:
        for path in (ROOT / app).rglob("*.py"):
            if "migrations" in path.parts or "tests" in path.parts:
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_" and node.args \
                        and isinstance(node.args[0], ast.Constant):
                    yield node.args[0].value, path.name
    for path in (ROOT / "templates").rglob("*.html"):
        for _quote, text in re.findall(r"""{% translate (["'])(.+?)\1""", path.read_text()):
            yield text, path.name


class TranslationTests(SimpleTestCase):
    def test_every_text_has_arabic_and_keeps_its_placeholders(self):
        entries = {e.msgid: e.msgstr for e in polib.pofile(str(ROOT / "locale/ar/LC_MESSAGES/django.po"))}
        compiled = {e.msgid for e in polib.mofile(str(ROOT / "locale/ar/LC_MESSAGES/django.mo"))}
        missing, broken = {}, []
        for text, where in texts_in_code():
            if not entries.get(text) or text not in compiled:
                missing[text] = where
                continue
            names = re.findall(r"%\(\w+\)[sd]", text)
            if sorted(names) != sorted(re.findall(r"%\(\w+\)[sd]", entries[text])):
                broken.append(text)
        self.assertEqual(missing, {})
        self.assertEqual(broken, [])

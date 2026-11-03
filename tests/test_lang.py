"""The CLI speaks the system's language, and never breaks when it cannot."""
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import terminalui  # noqa: E402
from terminalui import Output, tr  # noqa: E402


class LanguageCase(unittest.TestCase):
    def spanish(self):
        return mock.patch.dict(os.environ, {'W4VE_LANG': '', 'LC_ALL': '', 'LC_MESSAGES': '', 'LANG': 'es_CR.UTF-8'})

    def test_the_system_language_decides(self):
        with self.spanish():
            self.assertEqual(terminalui.language(), 'es')
        with mock.patch.dict(os.environ, {'W4VE_LANG': 'en', 'LANG': 'es_CR.UTF-8'}):
            self.assertEqual(terminalui.language(), 'en')
        with mock.patch.dict(os.environ, {'W4VE_LANG': '', 'LC_ALL': '', 'LC_MESSAGES': '', 'LANG': 'C.UTF-8'}):
            self.assertEqual(terminalui.language(), 'en')

    def test_exact_and_template_lines(self):
        with self.spanish():
            self.assertEqual(tr('Next step:'), 'Siguiente paso:')
            self.assertEqual(tr('Minecraft is ready. Connect to 1.2.3.4:25565'),
                             'Minecraft está listo. Conéctate a 1.2.3.4:25565')
            self.assertEqual(tr('Finding Fabric for Minecraft 1.21.1'), 'Buscando Fabric para Minecraft 1.21.1')

    def test_unknown_text_and_commands_stay_as_they_are(self):
        with self.spanish():
            self.assertEqual(tr('w4ve run'), 'w4ve run')
            self.assertEqual(tr('something nobody translated yet'), 'something nobody translated yet')

    def test_english_systems_see_english(self):
        with mock.patch.dict(os.environ, {'W4VE_LANG': 'en'}):
            self.assertEqual(tr('Next step:'), 'Next step:')

    def test_machine_output_is_never_translated(self):
        with self.spanish(), mock.patch.object(terminalui.Style, 'machine', True):
            self.assertEqual(tr('Next step:'), 'Next step:')

    def test_a_card_comes_out_in_spanish_with_the_command_intact(self):
        stream = io.StringIO()
        with self.spanish():
            Output(stream).card('Server configuration saved', 'w4ve run')
        text = stream.getvalue()
        self.assertIn('Configuración del server guardada', text)
        self.assertIn('Siguiente paso:', text)
        self.assertIn('w4ve run', text)

    def test_every_template_fills_its_placeholders(self):
        # A Spanish line with a different number of {} than its English one
        # would raise at the worst moment: while showing an error.
        for english, spanish in terminalui.SPANISH.items():
            self.assertEqual(english.count('{}'), spanish.count('{}'), english)


if __name__ == '__main__':
    unittest.main()

import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yassno_radio_packs as packs


class VoiceDownloadTests(unittest.TestCase):
    def test_selected_archive_only(self):
        data = b"example"
        entry = ("test.zip", len(data), hashlib.sha256(data).hexdigest())
        with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
                patch.dict(packs.CATALOG, katya=entry), patch.object(packs, "import_pack") as install, \
                patch.object(packs.urllib.request, "urlopen", return_value=io.BytesIO(data)) as get:
            packs.install_voice("katya")
            get.assert_called_once()
            self.assertTrue(get.call_args.args[0].endswith("/test.zip"))
            self.assertEqual(install.call_args.kwargs["expected_id"], "katya")

    def test_invalid_archive_never_installed(self):
        with patch.object(packs, "import_pack") as install, patch.object(Path, "is_file", return_value=False):
            for data in (b"a", b"xx", b"abc"):
                with patch.dict(packs.CATALOG, katya=("test.zip", 2, hashlib.sha256(b"ab").hexdigest())), \
                        patch.object(packs.urllib.request, "urlopen", return_value=io.BytesIO(data)):
                    with self.assertRaises(ValueError):
                        packs.install_voice("katya")
            install.assert_not_called()

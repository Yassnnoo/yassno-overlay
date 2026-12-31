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

    def test_auto_download_continues_after_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(packs, "voices_dir", return_value=Path(tmp)), \
                patch.object(packs, "install_voice", side_effect=[OSError() if k=="katya" else None for k in packs.CATALOG]) as install, \
                patch.dict(packs.download_errors, clear=True):
            packs.sync_voices()
            self.assertEqual([c.args[0] for c in install.call_args_list], list(packs.CATALOG))
            self.assertEqual(list(packs.download_errors), ["katya"])

    def test_only_older_official_versions_update(self):
        with patch.object(Path, "exists", return_value=True), patch.object(Path, "is_symlink", return_value=False), \
                patch.object(Path, "is_file", return_value=True), patch.object(packs, "read_pack") as read:
            for version, author, expected in [("0.6.1", "Yassno", True), (packs.PACK_VERSION, "Yassno", False),
                                              ("0.10.0", "Yassno", False), ("0.5.0", "Custom", False)]:
                read.return_value.meta = dict(id="katya", version=version, author=author)
                self.assertEqual(packs.needs_voice("katya"), expected)
            read.return_value.meta = dict(id="pizdabol",version="0.6.6",author="Yassno")
            self.assertTrue(packs.needs_voice("pizdabol"))
            read.return_value.meta["version"] = packs.pack_version("pizdabol")
            self.assertFalse(packs.needs_voice("pizdabol"))

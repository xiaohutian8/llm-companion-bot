"""Validate the import archives without installing AstrBot or contacting a service."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import package_plugins as packages


class PluginUploads(unittest.TestCase):
    def test_reproducible_uploads_with_reviewed_files_only(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            archives = packages.build(output)
            self.assertEqual([p.stem for p in archives], ["companion_core", "file_reader", "video_digest"])
            for path in archives:
                name = path.stem
                self.assertEqual(path.read_bytes(), packages.archive(name))
                with ZipFile(path) as bundle:
                    self.assertIsNone(bundle.testzip())
                    wanted = [*packages.FILES[name], "LICENSE", "README.md"]
                    self.assertCountEqual(bundle.namelist(), [f"{name}/{f}" for f in wanted])
                    for f in packages.FILES[name]:
                        source = packages.ROOT / "plugins" / name / f
                        self.assertEqual(
                            bundle.read(f"{name}/{f}"), source.read_text("utf8").encode("utf8")
                        )

    def test_downloads_match_source_file_for_file(self):
        # Compare the members, not compression bytes, across Python and zlib versions.
        for name in packages.FILES:
            path = packages.ROOT / "downloads" / f"{name}.zip"
            with (
                self.subTest(name=name),
                ZipFile(path) as published,
                ZipFile(io.BytesIO(packages.archive(name))) as rebuilt,
            ):
                self.assertEqual(published.namelist(), rebuilt.namelist())
                self.assertFalse(published.comment)
                for filename in rebuilt.namelist():
                    self.assertEqual(published.read(filename), rebuilt.read(filename))
                    self.assertEqual(
                        published.getinfo(filename).external_attr, rebuilt.getinfo(filename).external_attr
                    )

    def test_dirty_directory_and_missing_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            name = "companion_core"
            source = root / "plugins" / name
            source.mkdir(parents=True)
            (root / "LICENSE").write_text("license", encoding="utf8")
            for filename in packages.FILES[name]:
                (source / filename).write_text(f"name: {name}\n", encoding="utf8")
            (source / "state.json").write_text("private-example", encoding="utf8")
            (source / "extra.py").write_text("private-example", encoding="utf8")
            with patch.object(packages, "ROOT", root):
                path = root / "test.zip"
                path.write_bytes(packages.archive(name))
                with ZipFile(path) as bundle:
                    self.assertFalse(any(b"private-example" in bundle.read(f) for f in bundle.namelist()))
                (source / "metadata.yaml").write_text("name: wrong\n", encoding="utf8")
                with self.assertRaises(ValueError):
                    packages.archive(name)
                (source / "metadata.yaml").write_text(f"name: {name}\n", encoding="utf8")
                self.assertEqual(packages.archive(name), path.read_bytes())
                with self.assertRaisesRegex(ValueError, "file_reader"):
                    packages.build(root / "output")
                self.assertFalse((root / "output").exists())

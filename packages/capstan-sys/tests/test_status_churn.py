#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""capstan-sys /run/capstan/system.json and radio.json are written only when their content changes (the same
helper as capstan-audio-route's audio.json, see its test_status_churn). A missing or replaced file is rewritten.
No fsync on the tmpfs status files. Box only."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("capstan_sys_churn", str(HERE / "capstan-sys"))
m = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(m)


class WriteStatusFile(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.p = Path(self._t.name) / "system.json"
        p = mock.patch.dict(m._STATUS_WRITTEN, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def stamp(self):
        st = os.stat(self.p)
        return st.st_ino, st.st_mtime_ns

    def test_identical_content_is_not_rewritten(self):
        self.assertTrue(m.write_status_file(str(self.p), '{"a": 1}\n'))
        before = self.stamp()
        for _ in range(3):
            self.assertFalse(m.write_status_file(str(self.p), '{"a": 1}\n'))
        self.assertEqual(self.stamp(), before)

    def test_changed_content_is_written(self):
        m.write_status_file(str(self.p), '{"a": 1}\n')
        self.assertTrue(m.write_status_file(str(self.p), '{"a": 2}\n'))
        self.assertEqual(self.p.read_text(), '{"a": 2}\n')

    def test_missing_or_replaced_file_is_rewritten(self):
        m.write_status_file(str(self.p), '{"a": 1}\n')
        os.rename(self.p, str(self.p) + ".aside")
        self.assertTrue(m.write_status_file(str(self.p), '{"a": 1}\n'))
        tmp = Path(str(self.p) + ".other")
        tmp.write_text("{}\n")
        os.rename(tmp, self.p)                          # another writer's atomic replace
        self.assertTrue(m.write_status_file(str(self.p), '{"a": 1}\n'))
        self.assertEqual(self.p.read_text(), '{"a": 1}\n')

    def test_status_files_skip_fsync_state_files_keep_it(self):
        with mock.patch.object(m.os, "fsync") as fsync:
            m.write_status_file(str(self.p), '{"a": 3}\n')
            self.assertEqual(fsync.call_count, 0)
            m.atomic_write(str(Path(self._t.name) / "brightness"), "120\n")
            self.assertEqual(fsync.call_count, 1)

    def test_daemon_writers_use_it(self):
        src = (HERE / "capstan-sys").read_text()
        self.assertNotIn("atomic_write(STATUS_FILE", src)
        self.assertNotIn("atomic_write(RADIO_JSON", src)
        self.assertGreaterEqual(src.count("write_status_file(RADIO_JSON"), 4)


if __name__ == "__main__":
    unittest.main()

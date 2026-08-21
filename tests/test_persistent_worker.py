#!/usr/bin/env python3
"""Checks for the checkpoint worker's pure input handling.

The emulator paths are covered by the differential run against fresh-process
references; what is checked here is the logic that decides whether a shard is
allowed to start at all.
"""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controller"))

from ota_controller import ControllerError  # noqa: E402
import persistent_worker  # noqa: E402


def write_checkpoint(directory: Path, prefix_operations: int = 10165,
                     corrupt: str | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    files = {
        "checkpoint.save": b"snapshot-bytes",
        "prefix-trace.log": b"op=1 type=program address=0x00082000 length=4\n",
        "prefix-uart.log": b"FIRMWARE_VERSION=1.0.0\n",
    }
    manifest = {
        "schema": "ota.proof.checkpoint",
        "version": 1,
        "prefix_operations": prefix_operations,
        "checkpoint_sha256": hashlib.sha256(files["checkpoint.save"]).hexdigest(),
        "prefix_trace_sha256":
            hashlib.sha256(files["prefix-trace.log"]).hexdigest(),
        "prefix_uart_sha256":
            hashlib.sha256(files["prefix-uart.log"]).hexdigest(),
    }
    for name, payload in files.items():
        if name == corrupt:
            payload = payload + b"tampered"
        (directory / name).write_bytes(payload)
    (directory / "checkpoint.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return directory


class ParseCutsTest(unittest.TestCase):
    def test_accepts_lists_and_ranges(self):
        self.assertEqual(persistent_worker.parse_cuts("10166"), [10166])
        self.assertEqual(persistent_worker.parse_cuts("1,3 5"), [1, 3, 5])
        self.assertEqual(persistent_worker.parse_cuts("10166-10169"),
                         [10166, 10167, 10168, 10169])
        self.assertEqual(persistent_worker.parse_cuts("2-3,9"), [2, 3, 9])

    def test_rejects_empty_and_duplicate_requests(self):
        # A duplicated cut would publish two rows for one case, which the
        # matrix validator would only notice much later.
        with self.assertRaises(ControllerError):
            persistent_worker.parse_cuts("   ")
        with self.assertRaises(ControllerError):
            persistent_worker.parse_cuts("7,7")
        with self.assertRaises(ControllerError):
            persistent_worker.parse_cuts("4-6,5")


class LoadCheckpointTest(unittest.TestCase):
    def test_accepts_a_consistent_checkpoint(self):
        with tempfile.TemporaryDirectory() as scratch:
            directory = write_checkpoint(Path(scratch) / "checkpoint")
            manifest = persistent_worker.load_checkpoint(directory)
            self.assertEqual(manifest["prefix_operations"], 10165)

    def test_rejects_a_tampered_file(self):
        for name in ("checkpoint.save", "prefix-trace.log", "prefix-uart.log"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as scratch:
                directory = write_checkpoint(
                    Path(scratch) / "checkpoint", corrupt=name)
                with self.assertRaises(ControllerError):
                    persistent_worker.load_checkpoint(directory)

    def test_rejects_a_missing_file(self):
        with tempfile.TemporaryDirectory() as scratch:
            directory = write_checkpoint(Path(scratch) / "checkpoint")
            (directory / "prefix-uart.log").unlink()
            with self.assertRaises(ControllerError):
                persistent_worker.load_checkpoint(directory)

    def test_rejects_a_foreign_manifest(self):
        with tempfile.TemporaryDirectory() as scratch:
            directory = write_checkpoint(Path(scratch) / "checkpoint")
            (directory / "checkpoint.json").write_text(
                json.dumps({"schema": "something.else"}), encoding="utf-8")
            with self.assertRaises(ControllerError):
                persistent_worker.load_checkpoint(directory)


if __name__ == "__main__":
    unittest.main()

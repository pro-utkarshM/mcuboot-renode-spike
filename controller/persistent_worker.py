#!/usr/bin/env python3
"""Produce many cut points from one checkpoint in one long-lived emulator.

Each cut still executes the real fault hook, the real recovery, and the real
confirmation boots, and still produces the complete artifact set the existing
verifier consumes.  What is not repeated is the emulator start and the clean
OTA prefix, which are identical for every cut and are replaced by restoring a
pre-fault checkpoint.

This produces evidence; it does not verify or grade it.  Run
tests/verify_cutpoint.sh over each output directory exactly as the
fresh-process path does.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from ota_controller import (ControllerError, PersistentRenodeSession,
                            run_checkpoint_cutpoint)

REQUIRED_ARTIFACTS = (
    "final-flash.bin", "uart.log", "flash-operations.log",
    "mcumgr-image-list.txt", "fault-operation.txt",
    "fault-committed-flash.bin",
)


def load_checkpoint(directory: Path) -> dict:
    manifest_path = directory / "checkpoint.json"
    if not manifest_path.is_file():
        raise ControllerError(f"checkpoint manifest is missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "ota.proof.checkpoint":
        raise ControllerError(f"not a proof checkpoint: {manifest_path}")
    # The manifest is the only thing binding this snapshot to a lineage, so a
    # tampered or truncated checkpoint must be rejected before it can produce
    # evidence that looks ordinary.
    for name, field in (("checkpoint.save", "checkpoint_sha256"),
                        ("prefix-trace.log", "prefix_trace_sha256"),
                        ("prefix-uart.log", "prefix_uart_sha256")):
        path = directory / name
        if not path.is_file():
            raise ControllerError(f"checkpoint file is missing: {path}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != manifest[field]:
            raise ControllerError(
                f"{path} does not match its recorded {field}")
    return manifest


def parse_cuts(text: str) -> list[int]:
    cuts: list[int] = []
    for token in text.replace(",", " ").split():
        if "-" in token.lstrip("-"):
            start, _, end = token.partition("-")
            cuts.extend(range(int(start), int(end) + 1))
        else:
            cuts.append(int(token))
    if not cuts:
        raise ControllerError("no cut points were requested")
    if len(set(cuts)) != len(cuts):
        raise ControllerError("a cut point was requested more than once")
    return cuts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint-dir", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True,
                        help="per-cut artifact directories are created here")
    parser.add_argument("--cuts", required=True,
                        help="cut points as a list or ranges, e.g. 10166-10200")
    parser.add_argument("--timing-output", type=Path)
    arguments = parser.parse_args()

    # Renode's monitor resolves an @path against its own working directory, so
    # every path handed to it has to be absolute.
    arguments.checkpoint_dir = arguments.checkpoint_dir.resolve()
    arguments.run_root = arguments.run_root.resolve()
    manifest = load_checkpoint(arguments.checkpoint_dir)
    cuts = parse_cuts(arguments.cuts)
    prefix_operations = int(manifest["prefix_operations"])
    behind = [cut for cut in cuts if cut <= prefix_operations]
    if behind:
        raise ControllerError(
            f"cuts {behind[0]}..{behind[-1]} are at or before checkpoint "
            f"operation {prefix_operations}; they must run from a checkpoint "
            "that precedes them")

    arguments.run_root.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    cases = []
    with PersistentRenodeSession(
            arguments.checkpoint_dir / "checkpoint.save", prefix_operations,
            arguments.checkpoint_dir / "prefix-trace.log",
            arguments.checkpoint_dir / "prefix-uart.log") as session:
        for cut in cuts:
            case_started = time.monotonic()
            output_dir = arguments.run_root / str(cut)
            final_image = run_checkpoint_cutpoint(session, cut, output_dir)
            missing = [name for name in REQUIRED_ARTIFACTS
                       if not (output_dir / name).is_file()]
            if missing:
                raise ControllerError(
                    f"cut {cut} did not produce {', '.join(missing)}")
            cases.append({
                "cut": cut,
                "final_image": final_image,
                "wall_seconds": round(time.monotonic() - case_started, 3),
            })

    summary = {
        "checkpoint_sha256": manifest["checkpoint_sha256"],
        "prefix_operations": prefix_operations,
        "case_count": len(cases),
        "wall_seconds": round(time.monotonic() - started, 3),
        "cases": cases,
    }
    if arguments.timing_output is not None:
        arguments.timing_output.write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ControllerError as error:
        raise SystemExit(f"error: {error}")

#!/usr/bin/env python3
"""Build a pre-fault native checkpoint that many cut points can branch from.

The checkpoint is the clean OTA prefix frozen at a completed flash operation:
a Renode snapshot plus the trace and UART bytes produced up to that point.  A
worker restoring it pays the emulator start and the prefix once instead of
once per cut, and stitches its suffix back onto these files so the graded
evidence stays whole-run evidence.

The snapshot is only usable by a worker whose flash model reports exactly the
recorded operation count, so a checkpoint from a different image, trace, or
lineage cannot silently be branched from.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import ota_controller as controller
from ota_controller import (BOOT_SCRIPT, ControllerError, require_file,
                            wait_for)

POST_UPLOAD = "post-upload"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def count_operations(trace: Path) -> int:
    return sum(line.startswith("op=") for line in read(trace).splitlines())


def mcumgr(pty: Path, *arguments: str, timeout: float = 180.0) -> str:
    result = subprocess.run([
        "mcumgr", "--conntype", "serial", "--connstring",
        f"dev={pty},baud=115200,mtu=256", *arguments,
    ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
       timeout=timeout)
    if result.returncode or re.search(r"(?m)^Error(?:\s+response)?:",
                                      result.stdout):
        raise ControllerError(result.stdout)
    return result.stdout


def build(output_dir: Path, source_flash: Path, image: Path,
          after_operation: int) -> dict:
    require_file(source_flash)
    require_file(image)
    require_file(BOOT_SCRIPT)
    # Renode's monitor resolves an @path against its own working directory, so
    # every path handed to it has to be absolute.
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshot = output_dir / "checkpoint.save"
    prefix_trace = output_dir / "prefix-trace.log"
    prefix_uart = output_dir / "prefix-uart.log"
    for stale in (snapshot, prefix_trace, prefix_uart):
        if stale.exists():
            raise ControllerError(f"refusing to overwrite {stale}")

    runtime = Path(tempfile.mkdtemp(prefix="ota-checkpoint-"))
    home = runtime / "home"
    (home / ".config" / "renode").mkdir(parents=True)
    (home / ".config" / "renode" / "config").write_text(
        "[general]\nserialization-mode = Reflection\n", encoding="utf-8")
    pty = runtime / "mcumgr-uart"
    flash = runtime / "ota-flash.bin"
    shutil.copyfile(source_flash, flash)

    env = os.environ.copy()
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["FAULT_AFTER_OPERATION"] = "0"
    # A named operation pauses the machine precisely at that boundary. The
    # post-upload point needs no hook: the clean upload and image test simply
    # end there.
    env["CHECKPOINT_AFTER_OPERATION"] = str(
        after_operation if after_operation > 0 else 0)

    log_stream = (output_dir / "renode-process.log").open("wb")
    process = subprocess.Popen([
        "renode", "--disable-gui", "--console", "--plain", "--hide-log",
        str(BOOT_SCRIPT),
        "-e", f'emulation CreateUartPtyTerminal "checkpoint_term" "{pty}" true',
        "-e", "connector Connect sysbus.uart0 checkpoint_term",
        "-e", f"sysbus.flash LoadFlash @{flash}",
        "-e", f"uart0 CreateFileBackend @{prefix_uart} true",
        "-e", f"sysbus.flash BeginTraceFromEnvironment @{prefix_trace}",
        "-e", "start",
    ], stdin=subprocess.PIPE, stdout=log_stream, stderr=subprocess.STDOUT,
       env=env)

    def send(command: str) -> None:
        if process.poll() is not None:
            raise ControllerError("Renode exited while building the checkpoint")
        process.stdin.write((command + "\n").encode())
        process.stdin.flush()

    started = time.monotonic()
    try:
        wait_for(lambda: pty.exists()
                 and "FIRMWARE_VERSION=1.0.0" in read(prefix_uart),
                 "initial v1 boot", controller.OTA_BOOT_TIMEOUT)
        if after_operation > 0:
            # Drive the upload in the background: the model pauses the machine
            # mid-command at the requested boundary, so the client cannot be
            # waited on.
            upload = subprocess.Popen([
                "mcumgr", "--conntype", "serial", "--connstring",
                f"dev={pty},baud=115200,mtu=256", "image", "upload", str(image),
            ], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
            try:
                wait_for(lambda: f"op={after_operation} " in read(prefix_trace),
                         f"checkpoint operation {after_operation}",
                         controller.OTA_BOOT_TIMEOUT)
            finally:
                upload.terminate()
                upload.wait(timeout=10)
        else:
            mcumgr(pty, "image", "upload", str(image))
            listing = mcumgr(pty, "image", "list", timeout=30)
            match = re.search(r"version:\s*2\.0\.0.*?hash:\s*([0-9a-fA-F]+)",
                              listing, re.S)
            if match is None:
                raise ControllerError(
                    "uploaded image is not listed in the secondary slot")
            mcumgr(pty, "image", "test", match.group(1), timeout=30)
            send("pause")

        # Let the paused machine settle before the trace is counted; the model
        # flushes its writer at the boundary, not at the pause command.
        time.sleep(0.5)
        operations = count_operations(prefix_trace)
        if after_operation > 0 and operations != after_operation:
            raise ControllerError(
                f"checkpoint overshot: trace has {operations} operations, "
                f"expected {after_operation}")

        send(f"uart0 CloseFileBackend @{prefix_uart}")
        send('emulation RemoveHostExternal "checkpoint_term"')
        time.sleep(0.25)
        send(f"Save @{snapshot}")
        wait_for(lambda: snapshot.is_file() and snapshot.stat().st_size > 0,
                 "checkpoint snapshot", 120.0)
        # Save streams the snapshot out; wait for its size to stop growing
        # rather than racing a partial file into the manifest.
        previous = -1
        stable = 0
        while stable < 5:
            current = snapshot.stat().st_size
            stable = stable + 1 if current == previous else 0
            previous = current
            time.sleep(0.1)
        send("sysbus.flash CloseHostResources")
    finally:
        if process.poll() is None:
            try:
                send("quit")
                process.wait(timeout=10)
            except (ControllerError, subprocess.TimeoutExpired, OSError):
                process.kill()
                process.wait()
        log_stream.close()
        shutil.rmtree(runtime, ignore_errors=True)

    manifest = {
        "schema": "ota.proof.checkpoint",
        "version": 1,
        "prefix_operations": operations,
        "build_seconds": round(time.monotonic() - started, 3),
        "boot_script": str(BOOT_SCRIPT),
        "source_flash_sha256": sha256(source_flash),
        "image_sha256": sha256(image),
        "checkpoint_sha256": sha256(snapshot),
        "checkpoint_bytes": snapshot.stat().st_size,
        "prefix_trace_sha256": sha256(prefix_trace),
        "prefix_uart_sha256": sha256(prefix_uart),
    }
    (output_dir / "checkpoint.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-flash", type=Path,
                        default=controller.BASELINE_FLASH)
    parser.add_argument("--image", type=Path,
                        default=controller.FIXTURES / "v2-auto-confirm-signed.bin")
    parser.add_argument(
        "--after-operation", default=POST_UPLOAD,
        help="completed operation to freeze at, or 'post-upload' for the "
             "clean boundary after upload and image test")
    arguments = parser.parse_args()
    after = (0 if arguments.after_operation == POST_UPLOAD
             else int(arguments.after_operation))
    if after < 0:
        raise SystemExit("--after-operation must be positive")
    manifest = build(arguments.output_dir, arguments.source_flash,
                     arguments.image, after)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ControllerError as error:
        raise SystemExit(f"error: {error}")

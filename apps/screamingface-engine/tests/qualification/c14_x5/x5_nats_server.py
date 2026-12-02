"""The pinned `nats-server` the C14 X5 qualification runs against (milestone zero).

FEATURE: C14 X5 claim-fault qualification — a real JetStream broker, never a mock, so a fault
schedule measures the broker's behaviour rather than a model of it.

INVARIANT: only the pinned release runs. The archive's sha256 is checked on the exact bytes the
tar reader then parses, before any parse; exactly one member is read, a regular file, written
with `open("xb")`; and `--version` must print the pinned line exactly.
"""

from __future__ import annotations

import hashlib
import io
import platform
import shutil
import socket
import subprocess
import sys
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path

VERSION = "v2.10.18"
# The sha256 of each official release archive (the release's SHA256SUMS, cross-checked against
# the downloaded bytes).
ARCHIVE_SHA256 = {
    ("darwin", "arm64"): "93a392c5de1f8722b33a39817e578faf7be9abae9acfda4dac261c6b3c71cb9e",
    ("darwin", "amd64"): "7151be89511bb283f8950f348e4babd4a657b7fa331f813d57ec70337816110f",
    ("linux", "amd64"): "7760fe7347ba8e8daf4474811cf7fc301713aa8f3d4e0787d3e79a496dd537b2",
    ("linux", "arm64"): "3f026443e902a21e787382ca10e1446bf02a8bb779224b1b7b33ea6483f76b02",
}
_ARCH = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}
_MAX_BINARY = 64 * 1024 * 1024
_READY_TIMEOUT_S = 10.0


class BrokerPinError(RuntimeError):
    """The archive or the binary is not the pinned release. The run fails; it never skips."""


def platform_key(system: str | None = None, machine: str | None = None) -> tuple[str, str]:
    """The release's (os, arch) for this host, or for the given `system` and `machine`."""
    system = sys.platform if system is None else system
    machine = platform.machine() if machine is None else machine
    os_name = "darwin" if system == "darwin" else "linux" if system.startswith("linux") else ""
    arch = _ARCH.get(machine.lower(), "")
    if not os_name or not arch:
        raise BrokerPinError(f"no pinned nats-server {VERSION} for {system}/{machine}")
    return os_name, arch


def member_name(key: tuple[str, str]) -> str:
    return f"nats-server-{VERSION}-{key[0]}-{key[1]}/nats-server"


def unpack_server(archive: Path, dest: Path, key: tuple[str, str] | None = None) -> Path:
    """Write the pinned binary from `archive` into `dest` and return its path.

    WHY the bytes are read once: hashing the file and then reopening it for the tar reader
    would let a different file be parsed than the one that was hashed.
    """
    key = platform_key() if key is None else key
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != ARCHIVE_SHA256[key]:
        raise BrokerPinError(f"{archive.name}: sha256 is not the pinned {VERSION} archive")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        try:
            member = tar.getmember(member_name(key))
        except KeyError:
            raise BrokerPinError(f"{archive.name}: no member {member_name(key)}") from None
        # INVARIANT: a symlink, a directory or an oversized entry is refused, never followed.
        if not member.isfile() or member.size > _MAX_BINARY:
            raise BrokerPinError(f"{member.name}: not a regular file of at most 64 MiB")
        source = tar.extractfile(member)
        if source is None:
            raise BrokerPinError(f"{member.name}: unreadable")
        binary = dest / "nats-server"
        with binary.open("xb") as out:
            out.write(source.read())
    binary.chmod(0o755)
    return binary


def check_version(binary: Path) -> str:
    """The binary's version line, which must be exactly the pinned one."""
    out = subprocess.run(
        [str(binary), "--version"], capture_output=True, text=True, timeout=10, check=True
    ).stdout.strip()
    if out != f"nats-server: {VERSION}":
        raise BrokerPinError(f"{binary.name} --version printed {out!r}, not {VERSION}")
    return out


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass
class NatsServer:
    """One `-js` server on a local port, with its own store directory under `root`.

    The port is chosen once and kept across `restart`, so every proxy keeps its upstream.
    """

    binary: Path
    root: Path
    port: int = 0
    _proc: subprocess.Popen[bytes] | None = None

    @property
    def url(self) -> str:
        return f"nats://127.0.0.1:{self.port}"

    @property
    def store(self) -> Path:
        return self.root / "store"

    def start(self) -> None:
        self.port = self.port or _free_port()
        self.store.mkdir(parents=True, exist_ok=True)
        with (self.root / "server.log").open("ab") as log:
            self._proc = subprocess.Popen(
                [str(self.binary), "-js", "-a", "127.0.0.1", "-p", str(self.port)]
                + ["-sd", str(self.store)],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        self._wait_ready()

    def _wait_ready(self) -> None:
        """WHY the INFO line: an open port alone can be the previous process's socket."""
        deadline = time.monotonic() + _READY_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise RuntimeError(f"nats-server exited with {self._proc.returncode}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=1) as sock:
                    if sock.recv(5) == b"INFO ":
                        return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError(f"nats-server not ready on port {self.port}")

    def stop(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            self._proc.wait(timeout=10)
            self._proc = None

    def restart(self) -> None:
        self.stop()
        self.start()

    def wipe(self) -> None:
        """Stop and remove the store: the next `start` begins with no streams."""
        self.stop()
        shutil.rmtree(self.store, ignore_errors=True)

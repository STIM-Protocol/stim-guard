"""Stage 1 Live Hardware Sysfs Telemetry Poller for STIM.

Samples real Linux hwmon/powercap/thermal sensors via ``sample_sysfs_telemetry``,
signs each frame with an ephemeral HMAC-SHA256 key, publishes owner-only (0600)
frames over an AF_UNIX stream socket and optional POSIX ``/dev/shm`` path, and
provides a verified client poll helper.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import signal
import socket
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .telemetry_sidecar import (
    sample_sysfs_telemetry,
    sign_telemetry_frame,
    verify_telemetry_frame,
)

MAX_SOCKET_FRAME_BYTES = 65536


def _write_owner_only_shm(frame: Dict[str, Any], shm_path: Path) -> None:
    """Atomically write an owner-only (0600) signed telemetry frame without race windows."""
    shm_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = shm_path.with_suffix(f"{shm_path.suffix}.tmp.{os.getpid()}")
    payload = json.dumps(frame, sort_keys=True).encode("utf-8")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.chmod(tmp_path, 0o600)
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp_path, shm_path)


def _enforce_owner_only_mode(path: Path) -> None:
    """Enforce owner-only 0600 permissions on a socket or regular file."""
    os.chmod(path, 0o600)
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        raise PermissionError(f"Refusing insecure permissions {oct(mode)} on {path}")


def poll_telemetry_socket(
    socket_path: Path,
    hmac_key: Optional[bytes] = None,
    min_sequence: int = 1,
    timeout: float = 2.0,
) -> Dict[str, Any]:
    """Poll one HMAC-signed telemetry frame from an owner-only AF_UNIX socket."""
    path = Path(socket_path)
    if not path.exists():
        raise FileNotFoundError(f"Telemetry socket does not exist: {path}")

    st = os.stat(path)
    if not stat.S_ISSOCK(st.st_mode):
        raise RuntimeError(f"Path is not an AF_UNIX socket: {path}")
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise PermissionError(
            f"Telemetry socket {path} has insecure permissions {oct(stat.S_IMODE(st.st_mode))}"
        )

    chunks = []
    total_read = 0
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(path))
        while total_read < MAX_SOCKET_FRAME_BYTES:
            data = client.recv(4096)
            if not data:
                break
            chunks.append(data)
            total_read += len(data)
            if b"\n" in data:
                break

    raw = b"".join(chunks).split(b"\n", 1)[0].strip()
    if not raw:
        raise ValueError(f"Telemetry socket {path} returned empty frame")

    frame = json.loads(raw.decode("utf-8"))
    if not isinstance(frame, dict):
        raise ValueError("Telemetry frame payload must be a JSON object")

    if hmac_key is not None:
        ok, reason = verify_telemetry_frame(frame, key=hmac_key, min_sequence=min_sequence)
        if not ok:
            raise ValueError(f"Telemetry HMAC/sequence verification failed: {reason}")

    return frame


class TelemetryPoller:
    """Background daemon polling live sysfs sensors and serving 0600 signed frames."""

    def __init__(
        self,
        hmac_key: bytes,
        socket_path: Optional[Path] = None,
        shm_path: Optional[Path] = None,
        sysfs_root: Path = Path("/sys"),
        geothermal_sink_path: Optional[Path] = None,
        interval_seconds: float = 0.25,
        enable_nvml: bool = False,
        on_frame: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        if not isinstance(hmac_key, (bytes, bytearray)) or len(hmac_key) < 16:
            raise ValueError("hmac_key must be bytes of at least 16 bytes")
        if interval_seconds <= 0.0:
            raise ValueError("interval_seconds must be positive")

        self.hmac_key = bytes(hmac_key)
        self.socket_path = Path(socket_path) if socket_path is not None else None
        self.shm_path = Path(shm_path) if shm_path is not None else None
        self.sysfs_root = Path(sysfs_root)
        self.geothermal_sink_path = Path(geothermal_sink_path) if geothermal_sink_path is not None else None
        self.interval_seconds = float(interval_seconds)
        self.enable_nvml = bool(enable_nvml)
        self.on_frame = on_frame

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._sequence = 0
        self._prev_rapl: Dict[str, Any] = {}
        self._latest_frame: Optional[Dict[str, Any]] = None
        self._server_sock: Optional[socket.socket] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._cleanup_socket = False

    def poll_once(self) -> Dict[str, Any]:
        """Collect one hardware sample, sign it, update caches, and write SHM if set."""
        with self._lock:
            sample = sample_sysfs_telemetry(
                sysfs_root=self.sysfs_root,
                prev_rapl=self._prev_rapl,
                geothermal_sink_path=self.geothermal_sink_path,
                enable_nvml=self.enable_nvml,
            )
            self._prev_rapl = dict(sample.get("rapl_readings", {}))
            self._sequence += 1
            frame = sign_telemetry_frame(sample, key=self.hmac_key, sequence=self._sequence)
            self._latest_frame = frame
            if self.shm_path is not None:
                _write_owner_only_shm(frame, shm_path=self.shm_path)

        if self.on_frame is not None:
            self.on_frame(frame)
        return frame

    def get_latest_frame(self) -> Optional[Dict[str, Any]]:
        """Return the most recently signed telemetry frame, or sample once if needed."""
        with self._lock:
            if self._latest_frame is not None:
                return dict(self._latest_frame)
        return None

    def _serve_client(self, conn: socket.socket) -> None:
        try:
            frame = self.get_latest_frame()
            if frame is None:
                frame = self.poll_once()
            payload = (json.dumps(frame, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
            conn.sendall(payload)
        except OSError:
            pass
        finally:
            conn.close()

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception:
                # Keep polling loop alive on transient sensor read hiccups.
                pass
            self._stop_event.wait(self.interval_seconds)

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._serve_client(conn)

    def start(self) -> "TelemetryPoller":
        """Take an initial sample, bind the AF_UNIX socket if set, and spawn loops."""
        self._stop_event.clear()
        self.poll_once()

        if self.socket_path is not None:
            self.socket_path.parent.mkdir(parents=True, exist_ok=True)
            if self.socket_path.exists():
                st = os.lstat(self.socket_path)
                if stat.S_ISSOCK(st.st_mode):
                    self.socket_path.unlink()
                else:
                    raise FileExistsError(f"Non-socket exists at {self.socket_path}")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(self.socket_path))
            _enforce_owner_only_mode(self.socket_path)
            srv.settimeout(0.2)
            srv.listen(16)
            self._server_sock = srv
            self._cleanup_socket = True
            self._accept_thread = threading.Thread(
                target=self._accept_loop, name="stim-telemetry-accept", daemon=True
            )
            self._accept_thread.start()

        self._poll_thread = threading.Thread(
            target=self._poll_loop, name="stim-telemetry-poll", daemon=True
        )
        self._poll_thread.start()
        return self

    def stop(self) -> None:
        """Stop background threads, close socket, and unlink socket path cleanly."""
        self._stop_event.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
            self._poll_thread = None
        if self._cleanup_socket and self.socket_path is not None and self.socket_path.exists():
            try:
                st = os.lstat(self.socket_path)
                if stat.S_ISSOCK(st.st_mode):
                    self.socket_path.unlink()
            except OSError:
                pass
            self._cleanup_socket = False

    def __enter__(self) -> "TelemetryPoller":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="STIM Stage 1 Live Hardware Telemetry Daemon")
    parser.add_argument("--socket", default="/tmp/stim_telemetry.sock", help="AF_UNIX stream socket path")
    parser.add_argument("--shm", default=None, help="Optional POSIX SHM/file path for 0600 latest frame")
    parser.add_argument("--sysfs-root", default="/sys", help="Sysfs root path (default: /sys)")
    parser.add_argument("--geothermal-sink", default=None, help="Optional geothermal sink file path")
    parser.add_argument("--hmac-key-hex", default=None, help="Hex-encoded HMAC key (ephemeral if omitted)")
    parser.add_argument("--interval", type=float, default=0.5, help="Poll interval seconds")
    parser.add_argument("--once", action="store_true", help="Sample once, print frame JSON, and exit")
    args = parser.parse_args(argv)

    key = bytes.fromhex(args.hmac_key_hex) if args.hmac_key_hex else secrets.token_bytes(32)
    poller = TelemetryPoller(
        hmac_key=key,
        socket_path=None if args.once else Path(args.socket),
        shm_path=Path(args.shm) if args.shm else None,
        sysfs_root=Path(args.sysfs_root),
        geothermal_sink_path=Path(args.geothermal_sink) if args.geothermal_sink else None,
        interval_seconds=args.interval,
    )

    if args.once:
        frame = poller.poll_once()
        print(json.dumps(frame, indent=2, sort_keys=True))
        return 0

    stop_requested = threading.Event()

    def _handle_sig(_signum: int, _frame: Any) -> None:
        stop_requested.set()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    with poller:
        while not stop_requested.is_set():
            stop_requested.wait(0.25)
    return 0


if __name__ == "__main__":
    sys.exit(main())

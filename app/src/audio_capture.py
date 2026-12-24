"""Real-time Android audio activity monitor backed by scrcpy-server over ADB.

Streams raw 48 kHz stereo 16-bit PCM directly from the device's `output` audio
source into an in-memory rolling RMS buffer (no window, no PC audio playback).
"""

from collections import deque
import os
from pathlib import Path
import random
import re
import shutil
import socket
import subprocess
import threading
import time
from typing import Callable, Optional, Tuple

import numpy as np

SAMPLE_RATE = 48000
CHANNELS = 2
BYTES_PER_SAMPLE = 2
CHUNK_MS = 50
CHUNK_BYTES = (SAMPLE_RATE * CHUNK_MS // 1000) * CHANNELS * BYTES_PER_SAMPLE  # 9600 bytes
REMOTE_SERVER_PATH = "/data/local/tmp/scrcpy-server.jar"


class AudioActivityBuffer:
    """Thread-safe rolling buffer of recent (timestamp, rms, peak) audio chunks."""

    def __init__(self, max_entries: int = 400):
        self._entries: deque[Tuple[float, float, float]] = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    def push_pcm(self, pcm_bytes: bytes, now: Optional[float] = None) -> float:
        """Compute RMS/peak from little-endian int16 PCM bytes and record it."""
        if not pcm_bytes:
            return 0.0
        usable = len(pcm_bytes) - (len(pcm_bytes) % BYTES_PER_SAMPLE)
        if usable <= 0:
            return 0.0
        samples = np.frombuffer(pcm_bytes[:usable], dtype="<i2").astype(np.float32)
        rms = float(np.sqrt(np.mean(samples * samples)))
        peak = float(np.max(np.abs(samples)))
        self.push_rms(rms, peak=peak, now=now)
        return rms

    def push_rms(self, rms: float, peak: float = 0.0, now: Optional[float] = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._entries.append((ts, float(rms), float(peak)))

    def last_sound_time(self, threshold: float) -> Optional[float]:
        """Return monotonic timestamp of the latest chunk with rms >= threshold."""
        with self._lock:
            for ts, rms, _ in reversed(self._entries):
                if rms >= threshold:
                    return ts
        return None

    def had_sound_since(self, since_ts: float, threshold: float) -> bool:
        """Return True if any chunk with ts >= since_ts has rms >= threshold."""
        with self._lock:
            for ts, rms, _ in reversed(self._entries):
                if ts < since_ts:
                    break
                if rms >= threshold:
                    return True
        return False

    def silence_duration(self, now: float, threshold: float) -> float:
        """Return continuous silence elapsed up to `now` (0.0 if buffer is empty)."""
        with self._lock:
            if not self._entries:
                return 0.0
            first_ts = self._entries[0][0]
            for ts, rms, _ in reversed(self._entries):
                if rms >= threshold:
                    return max(0.0, now - ts)
            return max(0.0, now - first_ts)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def find_scrcpy_server() -> Tuple[Optional[Path], str]:
    """Locate scrcpy-server jar and determine its matching CLI version string."""
    candidates = []
    env_path = os.environ.get("SCRCPY_SERVER_PATH")
    if env_path:
        candidates.append(Path(env_path))
    scrcpy_bin = shutil.which("scrcpy")
    if scrcpy_bin:
        candidates.append(Path(scrcpy_bin).resolve().parent / "scrcpy-server")
    candidates.append(Path(r"C:\ProgramData\chocolatey\lib\scrcpy\tools\scrcpy-server"))

    server_path: Optional[Path] = None
    for cand in candidates:
        if cand.is_file():
            server_path = cand
            break

    version = "4.1"
    if scrcpy_bin:
        try:
            proc = subprocess.run(
                [scrcpy_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            m = re.search(r"scrcpy\s+(\d+\.\d+(?:\.\d+)?)", proc.stdout or "")
            if m:
                version = m.group(1)
        except Exception:
            pass
    return server_path, version


class ScrcpyAudioMonitor:
    """Streams raw Android output PCM into AudioActivityBuffer with no PC playback."""

    def __init__(self, device_provider: Callable, logger=None):
        self._device_provider = device_provider
        self._log = logger
        self.buffer = AudioActivityBuffer()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._sock: Optional[socket.socket] = None
        self._shell_conn = None
        self._local_port: Optional[int] = None
        self._scid: Optional[str] = None
        self._device = None
        self._lock = threading.Lock()

    def _log_info(self, msg: str) -> None:
        if self._log is not None:
            self._log.info(msg)

    def _log_warning(self, msg: str) -> None:
        if self._log is not None:
            self._log.warning(msg)

    def _log_debug(self, msg: str) -> None:
        if self._log is not None:
            self._log.debug(msg)

    @property
    def is_running(self) -> bool:
        return bool(
            self._running
            and self._thread is not None
            and self._thread.is_alive()
        )

    def start(self, timeout: float = 6.0) -> bool:
        with self._lock:
            if self.is_running:
                return True
            resources = self._detach_resources_locked()
        self._release_resources(resources)

        with self._lock:
            self._stop_event.clear()
            device = self._device_provider()
            if device is None:
                self._log_warning("Audio monitor: no ADB device connected")
                return False

            server_path, version = find_scrcpy_server()
            if server_path is None:
                self._log_warning("Audio monitor: scrcpy-server not found; falling back to visual settle")
                return False

            try:
                device.sync.push(str(server_path), REMOTE_SERVER_PATH)
                scid = f"{random.randint(1, 0x7FFFFFFF):08x}"
                remote_spec = f"localabstract:scrcpy_{scid}"
                local_port = device.forward_port(remote_spec)
                cmd = (
                    f"CLASSPATH={REMOTE_SERVER_PATH} app_process / com.genymobile.scrcpy.Server "
                    f"{version} scid={scid} video=false audio=true audio_codec=raw "
                    f"audio_source=output control=false tunnel_forward=true "
                    f"send_device_meta=false send_stream_meta=false send_frame_meta=false "
                    f"send_dummy_byte=true cleanup=true"
                )
                self._log_debug(f"Starting scrcpy audio server: version={version}, port={local_port}")
                shell_conn = device.shell(cmd, stream=True)

                sock = self._connect_with_retry(local_port, timeout)
                if sock is None:
                    self._log_shell_output(shell_conn)
                    self._safe_close(shell_conn)
                    self._remove_forward(device, local_port, scid)
                    if not self._stop_event.is_set():
                        self._log_warning("Audio monitor: timed out waiting for scrcpy-server handshake")
                    return False

                # Verify the device actually streams PCM bytes before marking running.
                sock.settimeout(1.5)
                try:
                    first_chunk = sock.recv(CHUNK_BYTES)
                except Exception as ex:
                    self._log_warning(f"Audio monitor: no initial audio data received: {ex}")
                    self._log_shell_output(shell_conn)
                    self._safe_close(sock)
                    self._safe_close(shell_conn)
                    self._remove_forward(device, local_port, scid)
                    return False

                if not first_chunk or self._stop_event.is_set():
                    if not first_chunk:
                        self._log_warning("Audio monitor: scrcpy-server closed stream immediately")
                        self._log_shell_output(shell_conn)
                    self._safe_close(sock)
                    self._safe_close(shell_conn)
                    self._remove_forward(device, local_port, scid)
                    return False

                sock.settimeout(0.5)
                self.buffer.clear()
                self.buffer.push_pcm(first_chunk, time.monotonic())

                self._device = device
                self._scid = scid
                self._local_port = local_port
                self._shell_conn = shell_conn
                self._sock = sock
                self._running = True
                self._thread = threading.Thread(
                    target=self._reader_loop,
                    args=(sock,),
                    daemon=True,
                )
                self._thread.start()
                self._log_info(
                    f"Audio monitor started (scrcpy {version}, raw 48kHz PCM, port={local_port}, no PC playback)"
                )
                return True
            except Exception as ex:
                self._log_warning(f"Audio monitor failed to start: {ex}")
                resources = self._detach_resources_locked()
        self._release_resources(resources)
        return False

    def _connect_with_retry(self, local_port: int, timeout: float) -> Optional[socket.socket]:
        """Retry connect + 1-byte dummy handshake until scrcpy-server finishes binding."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._stop_event.is_set():
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            try:
                sock.connect(("127.0.0.1", local_port))
                dummy = sock.recv(1)
                if len(dummy) == 1:
                    return sock
                self._safe_close(sock)
            except OSError:
                self._safe_close(sock)
            if self._stop_event.wait(0.1):
                break
        return None

    def _log_shell_output(self, shell_conn) -> None:
        if shell_conn is None:
            return
        try:
            raw_sock = getattr(shell_conn, "conn", None)
            if raw_sock is not None:
                raw_sock.settimeout(0.3)
                out = raw_sock.recv(4096)
                if out:
                    text = out.decode("utf-8", errors="replace").strip()
                    if text:
                        self._log_warning(f"scrcpy-server output: {text}")
        except Exception:
            pass

    def _reader_loop(self, sock: socket.socket) -> None:
        pending = bytearray()
        try:
            while not self._stop_event.is_set():
                try:
                    data = sock.recv(CHUNK_BYTES)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    break
                pending.extend(data)
                while len(pending) >= CHUNK_BYTES:
                    chunk = bytes(pending[:CHUNK_BYTES])
                    del pending[:CHUNK_BYTES]
                    self.buffer.push_pcm(chunk, time.monotonic())
        finally:
            self._running = False
            self._log_debug("Audio monitor reader loop exited")

    def stop(self) -> None:
        # Signal stop BEFORE taking _lock so in-progress connect/recv unblocks immediately.
        self._stop_event.set()
        self._running = False
        with self._lock:
            resources = self._detach_resources_locked()
        self._release_resources(resources)

    def _detach_resources_locked(self):
        self._stop_event.set()
        self._running = False
        resources = (
            self._sock,
            self._shell_conn,
            self._thread,
            self._device,
            self._local_port,
            self._scid,
        )
        self._sock = None
        self._shell_conn = None
        self._thread = None
        self._device = None
        self._local_port = None
        self._scid = None
        return resources

    def _release_resources(self, resources) -> None:
        sock, shell_conn, thread, device, local_port, scid = resources
        self._safe_close(sock)
        self._safe_close(shell_conn)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        if device is not None and local_port is not None and scid is not None:
            self._remove_forward(device, local_port, scid)

    @staticmethod
    def _safe_close(obj) -> None:
        if obj is not None:
            if isinstance(obj, socket.socket):
                try:
                    obj.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
            try:
                obj.close()
            except Exception:
                pass

    @staticmethod
    def _remove_forward(device, local_port: int, scid: str) -> None:
        try:
            conn = device._client.make_connection(timeout=2.0)
            try:
                conn.send_command(f"host-serial:{device.serial}:killforward:tcp:{local_port}")
                conn.check_okay()
            finally:
                conn.close()
        except Exception:
            pass

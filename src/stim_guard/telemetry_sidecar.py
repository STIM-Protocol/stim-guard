"""Stage 1 Privileged Read-Only OS and Geothermal Telemetry Sidecar (<200 LOC).

Reads Linux powercap/RAPL (wraparound-safe), hwmon, thermal_zone, optional NVML,
and geothermal T_sink(t) thermistors, emitting HMAC-SHA256 monotonic frames.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Dict, Optional, Tuple


def compute_rapl_delta_uj(prev_uj: int, curr_uj: int, max_energy_range_uj: int) -> int:
    """Compute wraparound-safe energy delta in microjoules for RAPL counters."""
    if curr_uj < 0 or prev_uj < 0:
        raise ValueError("RAPL energy counters must be non-negative integers.")
    if curr_uj >= prev_uj:
        return curr_uj - prev_uj
    if max_energy_range_uj <= 0:
        raise ValueError("max_energy_range_uj must be > 0 when counter wraps.")
    if curr_uj >= max_energy_range_uj or prev_uj >= max_energy_range_uj:
        return (curr_uj - prev_uj) % max_energy_range_uj
    return (max_energy_range_uj - prev_uj) + curr_uj


def _read_geothermal_sink_c(sink_path: Optional[Path]) -> Optional[float]:
    if sink_path is None or not sink_path.is_file():
        return None
    raw = sink_path.read_text(encoding="utf-8").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "t_sink_c" in parsed:
            return float(parsed["t_sink_c"])
        return float(parsed)
    except Exception:
        return float(raw)


def sample_sysfs_telemetry(
    sysfs_root: Path = Path("/sys"),
    prev_rapl: Optional[Dict[str, Tuple[int, float]]] = None,
    geothermal_sink_path: Optional[Path] = None,
    now_mono: Optional[float] = None,
    enable_nvml: bool = False,
) -> Dict[str, Any]:
    """Sample powercap/RAPL, hwmon, thermal_zone, optional NVML, and geothermal T_sink."""
    ts_mono = float(now_mono if now_mono is not None else time.monotonic())
    prev_map = prev_rapl or {}
    sensors: Dict[str, Any] = {"hwmon": {}, "thermal_zones": {}, "rapl": {}}
    rapl_readings: Dict[str, Tuple[int, float]] = {}
    package_watts, gpu_watts, temps, rapl_statuses = 0.0, 0.0, [], []

    pcap_dir = sysfs_root / "class" / "powercap"
    if pcap_dir.is_dir():
        for dom in sorted(pcap_dir.iterdir()):
            efile, mfile = dom / "energy_uj", dom / "max_energy_range_uj"
            if not dom.name.startswith("intel-rapl") or not efile.exists():
                continue
            try:
                curr_uj = int(efile.read_text(encoding="utf-8").strip())
                max_uj = int(mfile.read_text(encoding="utf-8").strip()) if mfile.exists() else 0
                rapl_readings[dom.name] = (curr_uj, ts_mono)
                watts = None
                if dom.name in prev_map:
                    p_uj, p_t = prev_map[dom.name]
                    watts = (compute_rapl_delta_uj(p_uj, curr_uj, max_uj) / 1e6) / max(ts_mono - p_t, 1e-6)
                    if dom.name.count(":") == 1:
                        package_watts += watts
                sensors["rapl"][dom.name] = {"energy_uj": curr_uj, "max_energy_range_uj": max_uj, "watts": watts}
                rapl_statuses.append("ok")
            except PermissionError:
                rapl_statuses.append("permission_denied")
            except OSError:
                rapl_statuses.append("read_error")

    hwmon_dir = sysfs_root / "class" / "hwmon"
    if hwmon_dir.is_dir():
        for chip in sorted(hwmon_dir.iterdir()):
            cname = (chip / "name").read_text(encoding="utf-8").strip() if (chip / "name").is_file() else chip.name
            entry: Dict[str, Any] = {"name": cname, "temps_c": {}, "power_w": {}}
            for item in sorted(chip.iterdir()):
                try:
                    if item.name.startswith("temp") and item.name.endswith("_input"):
                        tc = int(item.read_text(encoding="utf-8").strip()) / 1000.0
                        entry["temps_c"][item.name] = tc
                        temps.append(tc)
                    elif item.name.startswith("power") and item.name.endswith(("_input", "_average")):
                        pw = int(item.read_text(encoding="utf-8").strip()) / 1_000_000.0
                        entry["power_w"][item.name] = pw
                        if cname == "amdgpu":
                            gpu_watts += pw
                        elif package_watts == 0.0 and "rapl" not in cname.lower():
                            package_watts += pw
                except OSError:
                    pass
            if entry["temps_c"] or entry["power_w"]:
                sensors["hwmon"][chip.name] = entry

    tz_dir = sysfs_root / "class" / "thermal"
    if tz_dir.is_dir():
        for zone in sorted(tz_dir.iterdir()):
            tfile = zone / "temp"
            if zone.name.startswith("thermal_zone") and tfile.is_file():
                try:
                    tc = int(tfile.read_text(encoding="utf-8").strip()) / 1000.0
                    sensors["thermal_zones"][zone.name] = tc
                    temps.append(tc)
                except OSError:
                    pass

    nvml_status = "disabled"
    if enable_nvml:
        try:
            p = subprocess.run(
                ["nvidia-smi", "--query-gpu=power.draw,temperature.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=1.0, check=False,
            )
            if p.returncode == 0 and p.stdout.strip():
                nvml_status = "ok"
                for line in p.stdout.strip().splitlines():
                    parts = [x.strip() for x in line.split(",")]
                    if len(parts) >= 2:
                        gpu_watts += float(parts[0])
                        temps.append(float(parts[1]))
            else:
                nvml_status = "unavailable"
        except Exception:
            nvml_status = "unavailable"

    return {
        "timestamp_mono": ts_mono,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "package_watts": round(package_watts, 6),
        "gpu_watts": round(gpu_watts, 6),
        "total_watts": round(package_watts + gpu_watts, 6),
        "max_temp_c": round(max(temps), 3) if temps else None,
        "geothermal_sink_c": _read_geothermal_sink_c(geothermal_sink_path),
        "rapl_status": "ok" if "ok" in rapl_statuses else (rapl_statuses[0] if rapl_statuses else "unavailable"),
        "nvml_status": nvml_status,
        "rapl_readings": {k: list(v) for k, v in rapl_readings.items()},
        "sensors": sensors,
    }


def _canonical_frame_bytes(payload: Dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_telemetry_frame(sample: Dict[str, Any], key: bytes, sequence: int) -> Dict[str, Any]:
    """Wrap a telemetry sample in a sequence-numbered HMAC-SHA256 frame."""
    if not key:
        raise ValueError("Telemetry signing key must be non-empty.")
    body = {"sequence": int(sequence), "sample": sample}
    mac = hmac.new(key, _canonical_frame_bytes(body), hashlib.sha256).hexdigest()
    return {**body, "hmac_sha256": mac}


def verify_telemetry_frame(frame: Dict[str, Any], key: bytes, min_sequence: int = 1) -> Tuple[bool, str]:
    """Verify monotonic sequence number and HMAC-SHA256 signature of a frame."""
    if not isinstance(frame, dict) or not key:
        return False, "Missing telemetry frame or verification key."
    seq, sample, sig = frame.get("sequence"), frame.get("sample"), frame.get("hmac_sha256")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < min_sequence:
        return False, f"Non-monotonic or invalid frame sequence: {seq} < {min_sequence}."
    if not isinstance(sample, dict) or not isinstance(sig, str):
        return False, "Malformed frame payload or missing hmac_sha256."
    expected = hmac.new(key, _canonical_frame_bytes({"sequence": seq, "sample": sample}), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return False, "HMAC-SHA256 verification failed on telemetry frame."
    return True, "ok"


def write_telemetry_frame(frame: Dict[str, Any], shm_path: Path = Path("/dev/shm/stim_telemetry.json")) -> None:
    """Atomically write a signed telemetry frame to shared memory path."""
    shm_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = shm_path.with_suffix(f"{shm_path.suffix}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(frame, sort_keys=True), encoding="utf-8")
    os.chmod(tmp_path, 0o444)
    os.replace(tmp_path, shm_path)

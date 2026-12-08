# Neon Retro Manager — Jailbroken Console FTP Transfer Engine
import ftplib
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import uuid

CONSOLE_FTP_PRESETS = {
    "PS3 (webMAN / multiMAN)": {"port": 21, "paths": ["/dev_hdd0/PS3ISO", "/dev_hdd0/GAMES", "/dev_hdd0/packages", "/dev_hdd0/PS2ISO", "/dev_hdd0/PSXISO", "/dev_hdd0/PSPISO"]},
    "PS4 (GoldHEN)": {"port": 2121, "paths": ["/data/pkg", "/user/data", "/mnt/usb0"]},
    "PS Vita (VitaShell)": {"port": 1337, "paths": ["/ux0:/vpk", "/ux0:/app", "/ux0:/pspemu/ISO", "/ux0:/data"]},
    "Nintendo Switch (FTPD / DBI)": {"port": 5000, "paths": ["/switch", "/nsp", "/roms"]},
    "Xbox 360 (Aurora / FSD)": {"port": 21, "paths": ["/Hdd1/Games", "/Hdd1/Content/0000000000000000", "/Hdd1/Homebrew"]},
    "Original Xbox": {"port": 21, "paths": ["/F/Games", "/G/Games", "/E/Apps"]},
    "Wii U (FTPiiU)": {"port": 21, "paths": ["/install", "/wiiu/apps", "/roms"]},
    "Nintendo 3DS (FTPD)": {"port": 5000, "paths": ["/cias", "/3ds", "/roms"]},
    "Android Phone (Wi-Fi FTP / Solid / MiXplorer)": {"port": 2121, "paths": ["/Download", "/ROMs", "/RetroArch/downloads", "/ES-DE/ROMs", "/"]},
    "Android Handheld (Retroid / Odin / Handheld FTP)": {"port": 2121, "paths": ["/ROMs", "/Download", "/RetroArch", "/ES-DE/ROMs"]},
    "Custom": {"port": 21, "paths": ["/"]},
}

ANDROID_ADB_PATHS = [
    "/sdcard/ROMs",
    "/sdcard/Download",
    "/sdcard/RetroArch",
    "/sdcard/ES-DE/ROMs",
    "/sdcard/Emulation/roms",
    "/sdcard",
]


class FtpManager:
    def __init__(self, profiles_path: str, emit_cb=None):
        self.profiles_path = profiles_path
        self.emit = emit_cb or (lambda ev, d: None)
        self.lock = threading.RLock()
        self.profiles = self._load_profiles()
        self.active_job = None
        self.cancel_flag = threading.Event()

    def _load_profiles(self) -> list:
        if os.path.exists(self.profiles_path):
            try:
                with open(self.profiles_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        return data
            except Exception:
                pass
        return []

    def _save_profiles(self):
        with open(self.profiles_path, "w", encoding="utf-8") as f:
            json.dump(self.profiles, f, indent=2)

    def save_profile(self, prof: dict) -> list:
        name = (prof.get("name") or "").strip()
        if not name:
            raise ValueError("Profile name is required")
        with self.lock:
            self.profiles = [p for p in self.profiles if p.get("name") != name]
            self.profiles.append({
                "name": name,
                "preset": prof.get("preset", "Custom"),
                "host": (prof.get("host") or "").strip(),
                "port": int(prof.get("port") or 21),
                "user": prof.get("user") or "anonymous",
                "password": prof.get("password") or "",
            })
            self._save_profiles()
            return list(self.profiles)

    def delete_profile(self, name: str) -> list:
        with self.lock:
            self.profiles = [p for p in self.profiles if p.get("name") != name]
            self._save_profiles()
            return list(self.profiles)

    def _connect(self, host: str, port: int = 21, user: str = "anonymous", password: str = "", timeout: int = 12) -> ftplib.FTP:
        if not host:
            raise ValueError("Console IP / Host is required")
        ftp = ftplib.FTP()
        ftp.encoding = "utf-8"
        ftp.connect(host.strip(), int(port), timeout=timeout)
        ftp.login(user or "anonymous", password or "")
        ftp.set_pasv(True)
        return ftp

    def list_dir(self, host: str, port: int, user: str, password: str, remote_path: str = "/") -> dict:
        ftp = self._connect(host, port, user, password)
        try:
            target = (remote_path or "/").strip() or "/"
            ftp.cwd(target)
            cwd = ftp.pwd()
            entries = []
            try:
                for name, facts in ftp.mlsd():
                    if name in (".", ".."):
                        continue
                    ftype = (facts.get("type") or "").lower()
                    is_dir = ftype in ("dir", "cdir", "pdir")
                    sz = int(facts.get("size") or 0) if not is_dir and str(facts.get("size", "")).isdigit() else 0
                    entries.append({"name": name, "is_dir": is_dir, "size": sz})
            except Exception:
                lines = []
                ftp.retrlines("LIST", lines.append)
                for line in lines:
                    win_m = re.match(r"^\d{2}-\d{2}-\d{2,4}\s+\d{2}:\d{2}[AP]M\s+(<DIR>|\d+)\s+(.+)$", line.strip(), re.I)
                    if win_m:
                        kind, name = win_m.group(1), win_m.group(2).strip()
                        if name in (".", ".."):
                            continue
                        is_dir = kind.upper() == "<DIR>"
                        sz = 0 if is_dir else int(kind)
                        entries.append({"name": name, "is_dir": is_dir, "size": sz})
                        continue
                    parts = line.split(None, 8)
                    if len(parts) < 9:
                        continue
                    name = parts[8].strip()
                    if name in (".", ".."):
                        continue
                    is_dir = line.startswith("d")
                    sz = int(parts[4]) if (not is_dir and parts[4].isdigit()) else 0
                    entries.append({"name": name, "is_dir": is_dir, "size": sz})
            entries.sort(key=lambda x: (0 if x["is_dir"] else 1, x["name"].lower()))
            return {"cwd": cwd, "entries": entries}
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    def mkdir(self, host: str, port: int, user: str, password: str, remote_path: str):
        ftp = self._connect(host, port, user, password)
        try:
            ftp.mkd(remote_path)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    def delete_file(self, host: str, port: int, user: str, password: str, remote_path: str, is_dir: bool = False):
        ftp = self._connect(host, port, user, password)
        try:
            if is_dir:
                ftp.rmd(remote_path)
            else:
                ftp.delete(remote_path)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    def cancel_transfer(self):
        self.cancel_flag.set()

    def _ensure_remote_dir(self, ftp: ftplib.FTP, remote_dir: str):
        parts = [p for p in (remote_dir or "/").split("/") if p]
        cur = ""
        for p in parts:
            cur = f"{cur}/{p}"
            try:
                ftp.cwd(cur)
            except Exception:
                try:
                    ftp.mkd(cur)
                except Exception:
                    pass
                ftp.cwd(cur)

    def start_upload(self, host: str, port: int, user: str, password: str, local_paths: list, remote_dir: str):
        file_pairs = []  # (local_file_path, rel_remote_subpath)
        for raw_p in (local_paths or []):
            if not raw_p:
                continue
            if os.path.isfile(raw_p):
                file_pairs.append((raw_p, os.path.basename(raw_p)))
            elif os.path.isdir(raw_p):
                base_name = os.path.basename(os.path.normpath(raw_p))
                for root_d, _, files in os.walk(raw_p):
                    for fn in files:
                        fp = os.path.join(root_d, fn)
                        rel = os.path.relpath(fp, raw_p).replace("\\", "/")
                        file_pairs.append((fp, f"{base_name}/{rel}"))
        if not file_pairs:
            raise ValueError("Select at least one local file or folder to upload.")
        self.cancel_flag.clear()
        job_id = str(uuid.uuid4())[:8]
        total_bytes = sum(os.path.getsize(lp) for lp, _ in file_pairs)
        base_remote = "/" + "/".join(p for p in (remote_dir or "/").split("/") if p)
        self.active_job = {
            "id": job_id, "direction": "upload", "status": "transferring",
            "filename": os.path.basename(file_pairs[0][0]), "done_files": 0, "total_files": len(file_pairs),
            "bytes_done": 0, "total_bytes": total_bytes, "speed_mbps": 0.0, "error": "",
        }
        self.emit("ftp_progress", dict(self.active_job))

        def _worker():
            ftp = None
            t0 = time.time()
            last_emit = 0.0
            sent_total = 0
            try:
                ftp = self._connect(host, port, user, password, timeout=30)
                self._ensure_remote_dir(ftp, base_remote)
                for idx, (lp, rel_remote) in enumerate(file_pairs):
                    if self.cancel_flag.is_set():
                        raise InterruptedError("Cancelled by user")
                    fname = os.path.basename(lp)
                    sub_dir = os.path.dirname(rel_remote).replace("\\", "/")
                    target_dir = f"{base_remote}/{sub_dir}".replace("//", "/") if sub_dir else base_remote
                    self._ensure_remote_dir(ftp, target_dir)
                    self.active_job["filename"] = rel_remote
                    self.active_job["done_files"] = idx
                    self.emit("ftp_progress", dict(self.active_job))
                    with open(lp, "rb") as fh:
                        def _cb(chunk):
                            nonlocal sent_total, last_emit
                            if self.cancel_flag.is_set():
                                raise InterruptedError("Cancelled by user")
                            sent_total += len(chunk)
                            now = time.time()
                            if now - last_emit >= 0.2:
                                last_emit = now
                                elapsed = max(0.2, now - t0)
                                self.active_job["bytes_done"] = sent_total
                                self.active_job["speed_mbps"] = (sent_total / (1024 * 1024)) / elapsed
                                self.emit("ftp_progress", dict(self.active_job))

                        ftp.storbinary(f"STOR {fname}", fh, blocksize=131072, callback=_cb)
                    self.active_job["bytes_done"] = sent_total
                    self.active_job["done_files"] = idx + 1
                self.active_job["status"] = "completed"
                self.emit("ftp_progress", dict(self.active_job))
            except Exception as e:
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "failed"
                self.active_job["error"] = str(e)
                self.emit("ftp_progress", dict(self.active_job))
            finally:
                if ftp:
                    try:
                        ftp.quit()
                    except Exception:
                        pass

        threading.Thread(target=_worker, daemon=True).start()
        return job_id


class AdbManager:
    """Android USB / Wireless ADB file browser and transfer manager."""

    def __init__(self, emit_cb=None):
        self.emit = emit_cb or (lambda ev, d: None)
        self.lock = threading.RLock()
        self.active_job = None
        self.cancel_flag = threading.Event()
        self._proc = None

    @staticmethod
    def find_adb() -> str | None:
        hit = shutil.which("adb")
        if hit and os.path.isfile(hit):
            return hit
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(here)
        candidates = [
            os.path.join(root, "data", "adb", "adb.exe"),
            os.path.join(os.getcwd(), "data", "adb", "adb.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe"),
            r"C:\platform-tools\adb.exe",
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        return None

    @staticmethod
    def parse_devices_output(text: str) -> list[dict]:
        devices = []
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line or line.startswith("List of devices"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            model = ""
            for tok in parts[2:]:
                if tok.startswith("model:"):
                    model = tok.split(":", 1)[1].replace("_", " ")
                    break
            devices.append({"serial": serial, "state": state, "model": model or serial})
        return devices

    @staticmethod
    def parse_ls_output(text: str) -> list[dict]:
        entries = []
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line or line.startswith("total "):
                continue
            m = re.match(r"^([dl\-cbps])[\w\-+@.]*\s+\d+\s+\S+\s+\S+\s+(\d+)?\s*\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s+(.+)$", line)
            if m:
                ftype, sz_str, name = m.group(1), m.group(2), m.group(3).strip()
            else:
                parts = line.split(None, 7)
                if len(parts) < 8:
                    continue
                ftype = parts[0][0]
                sz_str = parts[4] if parts[4].isdigit() else "0"
                name = parts[7].strip()
            if ftype == "l" and " -> " in name:
                name = name.split(" -> ", 1)[0].strip()
            if name in (".", ".."):
                continue
            is_dir = ftype in ("d", "l")
            sz = int(sz_str) if (not is_dir and sz_str and sz_str.isdigit()) else 0
            entries.append({"name": name, "is_dir": is_dir, "size": sz})
        entries.sort(key=lambda x: (0 if x["is_dir"] else 1, x["name"].lower()))
        return entries

    def _run_adb(self, args: list[str], timeout: int = 20) -> str:
        adb = self.find_adb()
        if not adb:
            raise FileNotFoundError("adb.exe not found. Install Android Platform Tools or place adb.exe in data/adb/.")
        kw = {"capture_output": True, "text": True, "timeout": timeout, "encoding": "utf-8", "errors": "replace"}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000
        res = subprocess.run([adb] + args, **kw)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip() or f"adb exited {res.returncode}"
            raise RuntimeError(err)
        return res.stdout or ""

    def list_devices(self) -> dict:
        adb = self.find_adb()
        if not adb:
            return {"adb_path": None, "devices": []}
        out = self._run_adb(["devices", "-l"], timeout=10)
        return {"adb_path": adb, "devices": self.parse_devices_output(out)}

    def list_dir(self, serial: str, remote_path: str = "/sdcard/ROMs") -> dict:
        if not serial:
            raise ValueError("Select an Android device first")
        target = (remote_path or "/sdcard").strip() or "/sdcard"
        out = self._run_adb(["-s", serial, "shell", f"ls -la {shlex.quote(target)}"], timeout=15)
        return {"cwd": target, "entries": self.parse_ls_output(out)}

    def mkdir(self, serial: str, remote_path: str):
        if not serial or not remote_path:
            raise ValueError("Device serial and folder path are required")
        self._run_adb(["-s", serial, "shell", f"mkdir -p {shlex.quote(remote_path)}"], timeout=10)

    def delete(self, serial: str, remote_path: str):
        if not serial or not remote_path:
            raise ValueError("Device serial and path are required")
        self._run_adb(["-s", serial, "shell", f"rm -rf {shlex.quote(remote_path)}"], timeout=15)

    def cancel_transfer(self):
        self.cancel_flag.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        if self.active_job and self.active_job.get("status") == "transferring":
            self.active_job["status"] = "cancelled"
            self.active_job["running"] = False
            self.emit("ftp_progress", dict(self.active_job))

    def push_files(self, serial: str, local_paths: list[str], remote_dir: str = "/sdcard/ROMs") -> str:
        adb = self.find_adb()
        if not adb:
            raise FileNotFoundError("adb.exe not found. Install Android Platform Tools or place adb.exe in data/adb/.")
        if not serial:
            raise ValueError("Select an Android device first")
        files = [p for p in (local_paths or []) if os.path.isfile(p)]
        if not files:
            raise ValueError("No valid local files selected")

        self.cancel_flag.clear()
        job_id = str(uuid.uuid4())[:8]
        total_bytes = sum(os.path.getsize(p) for p in files)
        self.active_job = {
            "id": job_id, "direction": "adb_push", "status": "transferring", "running": True,
            "filename": os.path.basename(files[0]), "current_file": os.path.basename(files[0]),
            "done_files": 0, "total_files": len(files),
            "bytes_done": 0, "total_bytes": total_bytes, "pct": 0, "speed_mbps": 0.0, "error": "",
        }
        self.emit("ftp_progress", dict(self.active_job))

        def _worker():
            done_bytes = 0
            try:
                self.mkdir(serial, remote_dir)
                for idx, lp in enumerate(files):
                    if self.cancel_flag.is_set():
                        break
                    fn = os.path.basename(lp)
                    fsize = os.path.getsize(lp)
                    remote_target = remote_dir.rstrip("/") + "/" + fn
                    self.active_job["filename"] = fn
                    self.active_job["current_file"] = fn
                    self.emit("ftp_progress", dict(self.active_job))
                    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
                    if os.name == "nt":
                        kw["creationflags"] = 0x08000000
                    t0 = time.time()
                    self._proc = subprocess.Popen([adb, "-s", serial, "push", lp, remote_target], **kw)
                    _, err = self._proc.communicate()
                    rc = self._proc.returncode
                    self._proc = None
                    if self.cancel_flag.is_set():
                        break
                    if rc != 0:
                        raise RuntimeError((err or "").strip() or f"adb push exited {rc}")
                    done_bytes += fsize
                    elapsed = max(0.1, time.time() - t0)
                    self.active_job["done_files"] = idx + 1
                    self.active_job["bytes_done"] = done_bytes
                    self.active_job["pct"] = round((done_bytes / max(1, total_bytes)) * 100, 1)
                    self.active_job["speed_mbps"] = round((fsize / (1024 * 1024)) / elapsed, 2)
                    self.emit("ftp_progress", dict(self.active_job))
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "completed"
                self.active_job["running"] = False
                self.emit("ftp_progress", dict(self.active_job))
            except Exception as e:
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "failed"
                self.active_job["running"] = False
                self.active_job["error"] = str(e)
                self.emit("ftp_progress", dict(self.active_job))

        threading.Thread(target=_worker, daemon=True).start()
        return job_id

    def pull_file(self, serial: str, remote_file: str, local_dir: str, size_hint: int = 0) -> str:
        adb = self.find_adb()
        if not adb:
            raise FileNotFoundError("adb.exe not found")
        if not serial or not remote_file:
            raise ValueError("Device serial and remote file are required")
        os.makedirs(local_dir, exist_ok=True)
        fname = os.path.basename(remote_file.rstrip("/"))
        dest_path = os.path.join(local_dir, fname)
        self.cancel_flag.clear()
        job_id = str(uuid.uuid4())[:8]
        self.active_job = {
            "id": job_id, "direction": "adb_pull", "status": "transferring", "running": True,
            "filename": fname, "current_file": fname, "done_files": 0, "total_files": 1,
            "bytes_done": 0, "total_bytes": size_hint, "pct": 0, "speed_mbps": 0.0, "error": "",
        }
        self.emit("ftp_progress", dict(self.active_job))

        def _worker():
            try:
                kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
                if os.name == "nt":
                    kw["creationflags"] = 0x08000000
                t0 = time.time()
                self._proc = subprocess.Popen([adb, "-s", serial, "pull", remote_file, dest_path], **kw)
                _, err = self._proc.communicate()
                rc = self._proc.returncode
                self._proc = None
                if self.cancel_flag.is_set():
                    self.active_job["status"] = "cancelled"
                elif rc != 0:
                    raise RuntimeError((err or "").strip() or f"adb pull exited {rc}")
                else:
                    got = os.path.getsize(dest_path) if os.path.exists(dest_path) else size_hint
                    elapsed = max(0.1, time.time() - t0)
                    self.active_job["bytes_done"] = got
                    self.active_job["done_files"] = 1
                    self.active_job["pct"] = 100
                    self.active_job["speed_mbps"] = round((got / (1024 * 1024)) / elapsed, 2)
                    self.active_job["status"] = "completed"
                self.active_job["running"] = False
                self.emit("ftp_progress", dict(self.active_job))
            except Exception as e:
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "failed"
                self.active_job["running"] = False
                self.active_job["error"] = str(e)
                self.emit("ftp_progress", dict(self.active_job))

        threading.Thread(target=_worker, daemon=True).start()
        return job_id

    def start_download(self, host: str, port: int, user: str, password: str, remote_file: str, local_dir: str, size_hint: int = 0):
        if not remote_file or not local_dir:
            raise ValueError("Remote file and local destination folder are required.")
        os.makedirs(local_dir, exist_ok=True)
        self.cancel_flag.clear()
        job_id = str(uuid.uuid4())[:8]
        fname = os.path.basename(remote_file.rstrip("/"))
        dest_path = os.path.join(local_dir, fname)
        self.active_job = {
            "id": job_id, "direction": "download", "status": "transferring",
            "filename": fname, "done_files": 0, "total_files": 1,
            "bytes_done": 0, "total_bytes": size_hint, "speed_mbps": 0.0, "error": "",
        }
        self.emit("ftp_progress", dict(self.active_job))

        def _worker():
            ftp = None
            t0 = time.time()
            last_emit = 0.0
            got_total = 0
            try:
                ftp = self._connect(host, port, user, password, timeout=30)
                with open(dest_path, "wb") as fh:
                    def _cb(chunk):
                        nonlocal got_total, last_emit
                        if self.cancel_flag.is_set():
                            raise InterruptedError("Cancelled by user")
                        fh.write(chunk)
                        got_total += len(chunk)
                        now = time.time()
                        if now - last_emit >= 0.2:
                            last_emit = now
                            elapsed = max(0.2, now - t0)
                            self.active_job["bytes_done"] = got_total
                            self.active_job["speed_mbps"] = (got_total / (1024 * 1024)) / elapsed
                            self.emit("ftp_progress", dict(self.active_job))

                    ftp.retrbinary(f"RETR {remote_file}", _cb, blocksize=131072)
                self.active_job["bytes_done"] = got_total
                self.active_job["done_files"] = 1
                self.active_job["status"] = "completed"
                self.emit("ftp_progress", dict(self.active_job))
            except Exception as e:
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "failed"
                self.active_job["error"] = str(e)
                self.emit("ftp_progress", dict(self.active_job))
            finally:
                if ftp:
                    try:
                        ftp.quit()
                    except Exception:
                        pass

        threading.Thread(target=_worker, daemon=True).start()
        return job_id


class AdbManager:
    """Android USB / Wireless ADB file browser and transfer manager."""

    def __init__(self, emit_cb=None):
        self.emit = emit_cb or (lambda ev, d: None)
        self.lock = threading.RLock()
        self.active_job = None
        self.cancel_flag = threading.Event()
        self._proc = None

    @staticmethod
    def find_adb() -> str | None:
        hit = shutil.which("adb")
        if hit and os.path.isfile(hit):
            return hit
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(here)
        candidates = [
            os.path.join(root, "data", "adb", "adb.exe"),
            os.path.join(os.getcwd(), "data", "adb", "adb.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk", "platform-tools", "adb.exe"),
            r"C:\platform-tools\adb.exe",
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        return None

    @staticmethod
    def parse_devices_output(text: str) -> list[dict]:
        devices = []
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line or line.startswith("List of devices"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            model = ""
            for tok in parts[2:]:
                if tok.startswith("model:"):
                    model = tok.split(":", 1)[1].replace("_", " ")
                    break
            devices.append({"serial": serial, "state": state, "model": model or serial})
        return devices

    @staticmethod
    def parse_ls_output(text: str) -> list[dict]:
        entries = []
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line or line.startswith("total "):
                continue
            m = re.match(r"^([dl\-cbps])[\w\-+@.]*\s+\d+\s+\S+\s+\S+\s+(\d+)?\s*\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s+(.+)$", line)
            if m:
                ftype, sz_str, name = m.group(1), m.group(2), m.group(3).strip()
            else:
                parts = line.split(None, 7)
                if len(parts) < 8:
                    continue
                ftype = parts[0][0]
                sz_str = parts[4] if parts[4].isdigit() else "0"
                name = parts[7].strip()
            if ftype == "l" and " -> " in name:
                name = name.split(" -> ", 1)[0].strip()
            if name in (".", ".."):
                continue
            is_dir = ftype in ("d", "l")
            sz = int(sz_str) if (not is_dir and sz_str and sz_str.isdigit()) else 0
            entries.append({"name": name, "is_dir": is_dir, "size": sz})
        entries.sort(key=lambda x: (0 if x["is_dir"] else 1, x["name"].lower()))
        return entries

    def _run_adb(self, args: list[str], timeout: int = 20) -> str:
        adb = self.find_adb()
        if not adb:
            raise FileNotFoundError("adb.exe not found. Install Android Platform Tools or place adb.exe in data/adb/.")
        kw = {"capture_output": True, "text": True, "timeout": timeout, "encoding": "utf-8", "errors": "replace"}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000
        res = subprocess.run([adb] + args, **kw)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip() or f"adb exited {res.returncode}"
            raise RuntimeError(err)
        return res.stdout or ""

    def list_devices(self) -> dict:
        adb = self.find_adb()
        if not adb:
            return {"adb_path": None, "devices": []}
        out = self._run_adb(["devices", "-l"], timeout=10)
        return {"adb_path": adb, "devices": self.parse_devices_output(out)}

    def list_dir(self, serial: str, remote_path: str = "/sdcard/ROMs") -> dict:
        if not serial:
            raise ValueError("Select an Android device first")
        target = (remote_path or "/sdcard").strip() or "/sdcard"
        out = self._run_adb(["-s", serial, "shell", f"ls -la {shlex.quote(target)}"], timeout=15)
        return {"cwd": target, "entries": self.parse_ls_output(out)}

    def mkdir(self, serial: str, remote_path: str):
        if not serial or not remote_path:
            raise ValueError("Device serial and folder path are required")
        self._run_adb(["-s", serial, "shell", f"mkdir -p {shlex.quote(remote_path)}"], timeout=10)

    def delete(self, serial: str, remote_path: str):
        if not serial or not remote_path:
            raise ValueError("Device serial and path are required")
        self._run_adb(["-s", serial, "shell", f"rm -rf {shlex.quote(remote_path)}"], timeout=15)

    def cancel_transfer(self):
        self.cancel_flag.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        if self.active_job and self.active_job.get("status") == "transferring":
            self.active_job["status"] = "cancelled"
            self.active_job["running"] = False
            self.emit("ftp_progress", dict(self.active_job))

    def push_files(self, serial: str, local_paths: list[str], remote_dir: str = "/sdcard/ROMs") -> str:
        adb = self.find_adb()
        if not adb:
            raise FileNotFoundError("adb.exe not found. Install Android Platform Tools or place adb.exe in data/adb/.")
        if not serial:
            raise ValueError("Select an Android device first")
        files = [p for p in (local_paths or []) if os.path.isfile(p)]
        if not files:
            raise ValueError("No valid local files selected")

        self.cancel_flag.clear()
        job_id = str(uuid.uuid4())[:8]
        total_bytes = sum(os.path.getsize(p) for p in files)
        self.active_job = {
            "id": job_id, "direction": "adb_push", "status": "transferring", "running": True,
            "filename": os.path.basename(files[0]), "current_file": os.path.basename(files[0]),
            "done_files": 0, "total_files": len(files),
            "bytes_done": 0, "total_bytes": total_bytes, "pct": 0, "speed_mbps": 0.0, "error": "",
        }
        self.emit("ftp_progress", dict(self.active_job))

        def _worker():
            done_bytes = 0
            try:
                self.mkdir(serial, remote_dir)
                for idx, lp in enumerate(files):
                    if self.cancel_flag.is_set():
                        break
                    fn = os.path.basename(lp)
                    fsize = os.path.getsize(lp)
                    remote_target = remote_dir.rstrip("/") + "/" + fn
                    self.active_job["filename"] = fn
                    self.active_job["current_file"] = fn
                    self.emit("ftp_progress", dict(self.active_job))
                    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
                    if os.name == "nt":
                        kw["creationflags"] = 0x08000000
                    t0 = time.time()
                    self._proc = subprocess.Popen([adb, "-s", serial, "push", lp, remote_target], **kw)
                    _, err = self._proc.communicate()
                    rc = self._proc.returncode
                    self._proc = None
                    if self.cancel_flag.is_set():
                        break
                    if rc != 0:
                        raise RuntimeError((err or "").strip() or f"adb push exited {rc}")
                    done_bytes += fsize
                    elapsed = max(0.1, time.time() - t0)
                    self.active_job["done_files"] = idx + 1
                    self.active_job["bytes_done"] = done_bytes
                    self.active_job["pct"] = round((done_bytes / max(1, total_bytes)) * 100, 1)
                    self.active_job["speed_mbps"] = round((fsize / (1024 * 1024)) / elapsed, 2)
                    self.emit("ftp_progress", dict(self.active_job))
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "completed"
                self.active_job["running"] = False
                self.emit("ftp_progress", dict(self.active_job))
            except Exception as e:
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "failed"
                self.active_job["running"] = False
                self.active_job["error"] = str(e)
                self.emit("ftp_progress", dict(self.active_job))

        threading.Thread(target=_worker, daemon=True).start()
        return job_id

    def pull_file(self, serial: str, remote_file: str, local_dir: str, size_hint: int = 0) -> str:
        adb = self.find_adb()
        if not adb:
            raise FileNotFoundError("adb.exe not found")
        if not serial or not remote_file:
            raise ValueError("Device serial and remote file are required")
        os.makedirs(local_dir, exist_ok=True)
        fname = os.path.basename(remote_file.rstrip("/"))
        dest_path = os.path.join(local_dir, fname)
        self.cancel_flag.clear()
        job_id = str(uuid.uuid4())[:8]
        self.active_job = {
            "id": job_id, "direction": "adb_pull", "status": "transferring", "running": True,
            "filename": fname, "current_file": fname, "done_files": 0, "total_files": 1,
            "bytes_done": 0, "total_bytes": size_hint, "pct": 0, "speed_mbps": 0.0, "error": "",
        }
        self.emit("ftp_progress", dict(self.active_job))

        def _worker():
            try:
                kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
                if os.name == "nt":
                    kw["creationflags"] = 0x08000000
                t0 = time.time()
                self._proc = subprocess.Popen([adb, "-s", serial, "pull", remote_file, dest_path], **kw)
                _, err = self._proc.communicate()
                rc = self._proc.returncode
                self._proc = None
                if self.cancel_flag.is_set():
                    self.active_job["status"] = "cancelled"
                elif rc != 0:
                    raise RuntimeError((err or "").strip() or f"adb pull exited {rc}")
                else:
                    got = os.path.getsize(dest_path) if os.path.exists(dest_path) else size_hint
                    elapsed = max(0.1, time.time() - t0)
                    self.active_job["bytes_done"] = got
                    self.active_job["done_files"] = 1
                    self.active_job["pct"] = 100
                    self.active_job["speed_mbps"] = round((got / (1024 * 1024)) / elapsed, 2)
                    self.active_job["status"] = "completed"
                self.active_job["running"] = False
                self.emit("ftp_progress", dict(self.active_job))
            except Exception as e:
                self.active_job["status"] = "cancelled" if self.cancel_flag.is_set() else "failed"
                self.active_job["running"] = False
                self.active_job["error"] = str(e)
                self.emit("ftp_progress", dict(self.active_job))

        threading.Thread(target=_worker, daemon=True).start()
        return job_id

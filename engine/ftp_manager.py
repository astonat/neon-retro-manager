# Neon Retro Manager — Jailbroken Console FTP Transfer Engine
import ftplib
import json
import os
import re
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
    "Custom": {"port": 21, "paths": ["/"]},
}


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

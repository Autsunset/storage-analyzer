#!/usr/bin/env python3
"""Read-only storage scanner (macOS + Windows + Linux).

Collects disk usage, system info, and per-directory size breakdowns for the
hot spots that typically eat disk, and emits one JSON blob to stdout for Claude
to interpret and classify. Auto-detects the OS and scans the right locations.

STRICTLY READ-ONLY: only sizes/lists/reads metadata. Never creates, moves, or
deletes anything.

Output shape (same on all OSes):
{
  "generated_at", "scan_seconds",
  "system": {os, build, arch, user, home, filesystem,
             disk_total, disk_used, disk_free, purgeable,
             disk_name, disks: [{name, total, used, free}]},
  "groups": { "": [{name, path, size_kb, size_h}], ... }
}
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

HOME = os.path.expanduser("~")


def human(kb):
    """KB number -> human string like '12.3 GB'."""
    n = float(kb) * 1024
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{int(n)} {unit}"
        n /= 1024


# ======================================================================
# Shared helpers (macOS + Linux — both have `du` from coreutils/GNU)
# ======================================================================
def run(cmd, timeout=180):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def du_children(path, min_kb=51200, limit=40):
    """Size every immediate child of `path` via du, sorted desc.

    Works on both macOS (BSD du) and Linux (GNU du). -sk is supported on both.
    """
    if not os.path.isdir(path):
        return []
    results = []
    try:
        entries = sorted(os.listdir(path))
    except PermissionError:
        return [{"name": "(permission denied)", "path": path,
                 "size_kb": 0, "size_h": "?", "denied": True}]
    for name in entries:
        if name in (".", ".."):
            continue
        child = os.path.join(path, name)
        if os.path.islink(child):
            continue
        out = run(["du", "-sk", child], timeout=120)
        m = re.match(r"\s*(\d+)", out)
        if not m:
            continue
        kb = int(m.group(1))
        if kb < min_kb:
            continue
        results.append({"name": name, "path": child, "size_kb": kb, "size_h": human(kb)})
    results.sort(key=lambda r: r["size_kb"], reverse=True)
    return results[:limit]


def dev_cache_scan(cache_paths):
    """Scan a list of development cache paths. Shared by macOS and Linux."""
    results = []
    for p in cache_paths:
        path = os.path.expanduser(p)
        if not os.path.isdir(path):
            continue
        out = run(["du", "-sk", path], timeout=180)
        m = re.match(r"\s*(\d+)", out)
        if not m:
            continue
        kb = int(m.group(1))
        if kb < 51200:
            continue
        results.append({"name": os.path.basename(path.rstrip("/")) or path,
                        "path": path, "size_kb": kb, "size_h": human(kb)})
    results.sort(key=lambda r: r["size_kb"], reverse=True)
    return results


# ======================================================================
# macOS
# ======================================================================
MAC_TARGETS = [
    ("home", HOME, 102400),
    ("library", os.path.join(HOME, "Library"), 51200),
    ("caches", os.path.join(HOME, "Library", "Caches"), 51200),
    ("containers", os.path.join(HOME, "Library", "Containers"), 51200),
    ("group_containers", os.path.join(HOME, "Library", "Group Containers"), 51200),
    ("app_support", os.path.join(HOME, "Library", "Application Support"), 51200),
    ("applications", "/Applications", 102400),
    ("downloads", os.path.join(HOME, "Downloads"), 51200),
    ("dev_caches", None, 51200),
]

MAC_DEV_CACHE_PATHS = [
    "~/Library/Caches/pip", "~/Library/Caches/uv", "~/.cache", "~/.cargo",
    "~/.npm", "~/.pnpm-store", "~/.gradle", "~/.m2",
    "~/Library/Developer/Xcode/DerivedData", "~/Library/Developer/CoreSimulator",
    "~/Library/Developer/Xcode/iOS DeviceSupport", "~/Library/pnpm",
    "~/go/pkg", "~/.docker",
]


def system_info_macos():
    info = {}
    info["os"] = "macOS " + run(["sw_vers", "-productVersion"]).strip()
    info["build"] = run(["sw_vers", "-buildVersion"]).strip()
    arch = run(["uname", "-m"]).strip()
    brand = run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
    info["arch"] = (f"Apple Silicon (arm64){' / ' + brand if brand else ''}"
                    if arch == "arm64" else f"{arch}{' / ' + brand if brand else ''}")
    info["user"] = os.environ.get("USER", "") or run(["whoami"]).strip()
    info["home"] = HOME
    total, used, free = "?", "?", "?"
    try:
        t, u, f = shutil.disk_usage("/")
        total, used, free = human(t // 1024), human(u // 1024), human(f // 1024)
    except Exception:
        pass
    info["disk_total"], info["disk_used"], info["disk_free"] = total, used, free
    dinfo = run(["diskutil", "info", "/"])
    fs = re.search(r"File System Personality:\s*(.+)", dinfo)
    info["filesystem"] = fs.group(1).strip() if fs else "APFS"
    pm = re.search(r"Purgeable Space:\s*([\d.,]+ \w+)", dinfo)
    info["purgeable"] = pm.group(1).strip() if pm else ""
    info["disk_name"] = "Macintosh HD"
    info["disks"] = [{"name": "Macintosh HD", "total": total, "used": used, "free": free}]
    return info


def scan_macos():
    system = system_info_macos()
    groups = {}
    for key, path, floor in MAC_TARGETS:
        groups[key] = dev_cache_scan(MAC_DEV_CACHE_PATHS) if key == "dev_caches" else du_children(path, min_kb=floor)
    return system, groups


# ======================================================================
# Linux
# ======================================================================
LINUX_TARGETS = [
    ("home", HOME, 102400),
    ("cache", os.path.join(HOME, ".cache"), 51200),
    ("local_share", os.path.join(HOME, ".local", "share"), 51200),
    ("config", os.path.join(HOME, ".config"), 51200),
    ("trash", os.path.join(HOME, ".local", "share", "Trash"), 51200),
    ("downloads", os.path.join(HOME, "Downloads"), 51200),
    ("var_cache", "/var/cache", 51200),
    ("var_log", "/var/log", 51200),
    ("var_lib", "/var/lib", 102400),
    ("usr_lib", "/usr/lib", 102400),
    ("usr_share", "/usr/share", 102400),
    ("opt", "/opt", 102400),
    ("dev_caches", None, 51200),
]

LINUX_DEV_CACHE_PATHS = [
    "~/.cache/pip", "~/.cache/uv", "~/.cache/yarn", "~/.cache/go-build",
    "~/.cache/JetBrains", "~/.cache/Google", "~/.cache/thumbnails",
    "~/.cache/mozilla", "~/.cache/spotify",
    "~/.cargo", "~/.cargo/registry", "~/.rustup/toolchains",
    "~/.npm", "~/.pnpm-store", "~/.yarn",
    "~/.gradle/caches", "~/.gradle/wrapper",
    "~/.m2/repository",
    "~/.conda", "~/.conda/pkgs",
    "~/.local/share/pnpm", "~/.local/share/virtualenvs",
    "~/go/pkg/mod",
    "~/.docker",
    "~/.local/share/containers/storage",
    "~/.var/app",
    "/var/lib/docker",
    "/var/lib/containers/storage",
    "/var/lib/snapd",
]


def _read_os_release():
    """Parse /etc/os-release for distribution info."""
    info = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for line in f:
                m = re.match(r'^(\w+)=(?:"([^"]*)"|([^#]*))$', line.strip())
                if m:
                    info[m.group(1)] = m.group(2) or m.group(3) or ""
    except Exception:
        pass
    return info


def list_mounts_linux():
    """List real filesystem mounts via /proc/mounts + shutil.disk_usage."""
    # Filesystem types we consider "real" storage (not virtual/loop)
    REAL_FS = {
        "ext4", "ext3", "ext2", "btrfs", "xfs", "zfs", "f2fs",
        "ntfs", "ntfs3", "vfat", "exfat", "fuseblk",
    }
    mounts = []
    seen_targets = set()
    try:
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 4:
                    continue
                source, target, fstype = parts[0], parts[1], parts[2]
                # unescape octal sequences in mount path (e.g. \040 -> space)
                target = target.encode().decode("unicode_escape") if "\\" in target else target
                if target in seen_targets:
                    continue
                is_real = (
                    fstype in REAL_FS
                    or (source.startswith("/dev/") and fstype not in ("squashfs", "tmpfs", "devtmpfs"))
                )
                if not is_real:
                    continue
                try:
                    t, u, fr = shutil.disk_usage(target)
                except (PermissionError, OSError):
                    continue
                seen_targets.add(target)
                mounts.append({
                    "name": target,
                    "total": human(t // 1024),
                    "used": human(u // 1024),
                    "free": human(fr // 1024),
                    "fstype": fstype,
                })
    except Exception:
        pass
    return mounts


def system_info_linux():
    import platform
    info = {}
    osr = _read_os_release()
    pretty = osr.get("PRETTY_NAME", "")
    info["os"] = ("Linux " + pretty) if pretty else ("Linux " + platform.platform())
    info["build"] = "Kernel " + run(["uname", "-r"]).strip()
    # Architecture + CPU model
    arch_raw = run(["uname", "-m"]).strip()
    cpu_model = ""
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
    except Exception:
        pass
    if not cpu_model:
        lscpu = run(["lscpu"])
        m = re.search(r"Model name:\s*(.+)", lscpu)
        if m:
            cpu_model = m.group(1).strip()
    info["arch"] = f"{arch_raw}{' / ' + cpu_model if cpu_model else ''}"
    info["user"] = os.environ.get("USER", "") or run(["whoami"]).strip()
    info["home"] = HOME
    # Primary disk = root filesystem
    total, used, free = "?", "?", "?"
    try:
        t, u, f = shutil.disk_usage("/")
        total, used, free = human(t // 1024), human(u // 1024), human(f // 1024)
    except Exception:
        pass
    info["disk_total"], info["disk_used"], info["disk_free"] = total, used, free
    info["purgeable"] = ""
    # Filesystem type of root
    fs_type = ""
    try:
        with open("/proc/mounts") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 3 and parts[1] == "/":
                    fs_type = parts[2]
                    break
    except Exception:
        pass
    info["filesystem"] = fs_type or "ext4"
    info["disk_name"] = "/"
    # All real mounts
    mounts = list_mounts_linux()
    if not mounts:
        mounts = [{"name": "/", "total": total, "used": used, "free": free}]
    info["disks"] = mounts
    return info


def scan_linux():
    system = system_info_linux()
    groups = {}
    for key, path, floor in LINUX_TARGETS:
        if key == "dev_caches":
            groups[key] = dev_cache_scan(LINUX_DEV_CACHE_PATHS)
        else:
            groups[key] = du_children(path, min_kb=floor)
    return system, groups


# ======================================================================
# Windows  (UNTESTED — stdlib only: os, shutil, ctypes)
# ======================================================================
def dir_size_bytes(path):
    """Recursive size in bytes via os.scandir. Skips symlinks and unreadable."""
    total = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_symlink():
                        continue
                    if e.is_file(follow_symlinks=False):
                        total += e.stat(follow_symlinks=False).st_size
                    elif e.is_dir(follow_symlinks=False):
                        total += dir_size_bytes(e.path)
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        pass
    return total


def scandir_children(path, min_kb=51200, limit=40):
    """Size every immediate child of `path` via os.scandir. Windows."""
    if not path or not os.path.isdir(path):
        return []
    results = []
    try:
        entries = sorted(os.listdir(path))
    except PermissionError:
        return [{"name": "(permission denied)", "path": path,
                 "size_kb": 0, "size_h": "?", "denied": True}]
    for name in entries:
        child = os.path.join(path, name)
        if os.path.islink(child):
            continue
        try:
            kb = (os.path.getsize(child) if os.path.isfile(child)
                  else dir_size_bytes(child)) // 1024
        except (PermissionError, OSError):
            continue
        if kb < min_kb:
            continue
        results.append({"name": name, "path": child, "size_kb": kb, "size_h": human(kb)})
    results.sort(key=lambda r: r["size_kb"], reverse=True)
    return results[:limit]


def list_drives_windows():
    import string
    drives = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if os.path.exists(root):
            try:
                t, u, f = shutil.disk_usage(root)
                drives.append({"name": root, "total": human(t // 1024),
                               "used": human(u // 1024), "free": human(f // 1024)})
            except Exception:
                continue
    return drives


def system_info_windows():
    import platform
    info = {}
    info["os"] = platform.system() + " " + platform.release()
    info["build"] = platform.version()
    info["arch"] = os.environ.get("PROCESSOR_ARCHITECTURE", platform.machine())
    info["user"] = os.environ.get("USERNAME", "")
    info["home"] = os.environ.get("USERPROFILE", HOME)
    sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
    total, used, free = "?", "?", "?"
    try:
        t, u, f = shutil.disk_usage(sysdrive)
        total, used, free = human(t // 1024), human(u // 1024), human(f // 1024)
    except Exception:
        pass
    info["disk_total"], info["disk_used"], info["disk_free"] = total, used, free
    info["filesystem"] = "NTFS"
    info["purgeable"] = ""
    info["disk_name"] = sysdrive
    info["disks"] = list_drives_windows()
    return info


def scan_windows():
    profile = os.environ.get("USERPROFILE", HOME)
    local = os.environ.get("LOCALAPPDATA", os.path.join(profile, "AppData", "Local"))
    roaming = os.environ.get("APPDATA", os.path.join(profile, "AppData", "Roaming"))
    targets = [
        ("user_profile", profile, 102400),
        ("appdata_local", local, 51200),
        ("appdata_roaming", roaming, 51200),
        ("temp", os.environ.get("TEMP", os.path.join(local, "Temp")), 51200),
        ("downloads", os.path.join(profile, "Downloads"), 51200),
        ("program_files", os.environ.get("ProgramFiles", r"C:\Program Files"), 102400),
        ("program_files_x86", os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), 102400),
    ]
    groups = {}
    for key, path, floor in targets:
        groups[key] = scandir_children(path, min_kb=floor)
    dev_paths = [
        os.path.join(profile, ".cache"), os.path.join(profile, ".npm"),
        os.path.join(profile, ".gradle"), os.path.join(profile, ".m2"),
        os.path.join(profile, ".nuget", "packages"), os.path.join(profile, ".cargo"),
        os.path.join(local, "pip", "Cache"), os.path.join(local, "Yarn"),
        os.path.join(local, "uv"), os.path.join(local, "ms-playwright"),
        os.path.join(local, "go-build"),
    ]
    dev = []
    for path in dev_paths:
        if not os.path.isdir(path):
            continue
        try:
            kb = dir_size_bytes(path) // 1024
        except (PermissionError, OSError):
            continue
        if kb < 51200:
            continue
        dev.append({"name": os.path.basename(path.rstrip("\\/")) or path,
                    "path": path, "size_kb": kb, "size_h": human(kb)})
    dev.sort(key=lambda r: r["size_kb"], reverse=True)
    groups["dev_caches"] = dev
    return system_info_windows(), groups


# ======================================================================
def main():
    started = time.time()
    if sys.platform == "darwin":
        system, groups = scan_macos()
    elif sys.platform.startswith("linux"):
        system, groups = scan_linux()
    elif sys.platform.startswith("win"):
        system, groups = scan_windows()
    else:
        print(json.dumps({"error": "unsupported_platform", "platform": sys.platform,
                          "message": "scan.py supports macOS, Linux, and Windows."},
                         ensure_ascii=False))
        return
    data = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "system": system,
        "groups": groups,
        "scan_seconds": round(time.time() - started, 1),
    }
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""Windows-specific process containment and MuMu host discovery."""

import ctypes
import os
from contextlib import contextmanager
from pathlib import Path


def installations():
    """Yield potential roots. The adapter checks for a complete installation."""
    if os.name != "nt":
        return
    import winreg

    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view) as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            name = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, name) as item:
                                yield from _uninstall_paths(item, name)
                        except OSError:
                            continue
            except OSError:
                continue
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if base := os.getenv(variable):
            for suffix in (
                "Netease/MuMu",
                "Netease/MuMuPlayer",
                "Netease/MuMuPlayer-12.0",
                "Netease/MuMuPlayerGlobal-12.0",
                "MuMuPlayer-12.0",
                "MuMuPlayerGlobal-12.0",
            ):
                yield Path(base, suffix)


def _uninstall_paths(item, name):
    import winreg

    def value(key):
        try:
            return os.path.expandvars(winreg.QueryValueEx(item, key)[0]).strip()
        except (OSError, TypeError):
            return ""

    if "mumu" not in (value("DisplayName") or name).casefold():
        return
    if location := value("InstallLocation"):
        yield Path(location.strip('"'))
    for field in ("DisplayIcon", "UninstallString"):
        location = value(field)
        if location:
            executable = (
                location[1:].split('"')[0] if location.startswith('"') else location.split(",")[0]
            )
            yield Path(executable).parent
            yield Path(executable).parent.parent


# Output only local process identity. Do not expose command lines or Windows SIDs.
_SESSION_CHECK = r"""
$ErrorActionPreference = 'Stop'
$session = (Get-Process -Id $PID).SessionId
$owner = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$valid = 0
Get-CimInstance Win32_Process -Filter "Name='MuMuNxDevice.exe' OR Name='MuMuVMMHeadless.exe'" | ForEach-Object {
    if ((Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid).Sid -eq $owner) {
        if ($_.Name -eq 'MuMuVMMHeadless.exe') {
            if ($_.SessionId -ne $session) { throw 'engine session' }
        } elseif ($_.ExecutablePath.StartsWith($env:MFA_ROOT, [StringComparison]::OrdinalIgnoreCase)) {
            $ids = [regex]::Matches($_.CommandLine, '(?:^|\s)(?:-v\s+|--vm\s+"?MuMuPlayer-\d+\.\d+-)"?(\d+)"?(?=\s|$)')
            $other = @($ids | Where-Object { $_.Groups[1].Value -ne $env:MFA_INDEX })
            if ($ids.Count -and !$other.Count -and $_.SessionId -eq $session) { $valid++ }
        }
    }
}
if ($valid -ne 1) { throw 'MuMu instance identity mismatch' }
"""


def check_session(root: Path, index: int, run):
    if os.name != "nt":
        raise RuntimeError("MuMu 12 需要 Windows x64")
    exe = Path(os.environ["SystemRoot"], "System32/WindowsPowerShell/v1.0/powershell.exe")
    run(
        exe,
        "-NonInteractive",
        "-Command",
        _SESSION_CHECK,
        timeout=15,
        env={**os.environ, "MFA_ROOT": str(root) + os.sep, "MFA_INDEX": str(index)},
    )


@contextmanager
def worker_job(process):
    """Assign before admission so a daemon crash cannot strand an active Core."""
    if os.name != "nt":
        yield
        return
    from ctypes import wintypes as wt

    class Limits(ctypes.Structure):
        _fields_ = [
            ("times", ctypes.c_int64 * 2),
            ("flags", wt.DWORD),
            ("working_set", ctypes.c_size_t * 2),
            ("process_limit", wt.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priorities", wt.DWORD * 2),
            ("io", ctypes.c_uint64 * 6),
            ("memory", ctypes.c_size_t * 4),
        ]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = wt.HANDLE
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = wt.HANDLE(job)
    try:
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not api.AssignProcessToJobObject(handle, wt.HANDLE(process.sentinel)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield
    finally:
        api.CloseHandle(handle)


def _adapters():
    """Use PnP identities. Several DXGI adapters can report the same GPU name."""
    from uuid import UUID

    cfg = ctypes.WinDLL("cfgmgr32", winmode=0x800)
    # GUID_DISPLAY_DEVICE_ARRIVAL, DEVPKEY_Device_InstanceId
    display = UUID("1ca05180-a699-450a-9a0c-de4fbe3ddd89").bytes_le
    key = UUID("78c34fc8-104a-4aca-9ea4-524d52996e57").bytes_le + (256).to_bytes(4, "little")
    size = ctypes.c_uint32()
    ptr = ctypes.byref
    if cfg.CM_Get_Device_Interface_List_SizeW(ptr(size), display, None, 0):
        raise RuntimeError("无法枚举显示设备")
    interfaces = ctypes.create_unicode_buffer(size.value)
    if cfg.CM_Get_Device_Interface_ListW(display, None, interfaces, size, 0):
        raise RuntimeError("读取显示设备接口失败")
    for name in interfaces[:].rstrip("\0").split("\0"):
        instance = ctypes.create_unicode_buffer(200)
        size.value = ctypes.sizeof(instance)
        kind = ctypes.c_uint32()
        if cfg.CM_Get_Device_Interface_PropertyW(name, key, ptr(kind), instance, ptr(size), 0):
            continue
        if kind.value != 18:  # DEVPROP_TYPE_STRING
            continue
        desc = ctypes.create_unicode_buffer(1024)
        node = ctypes.c_uint32()
        if not cfg.CM_Locate_DevNodeW(ptr(node), instance, 0):
            for field in (13, 1):  # CM_DRP_FRIENDLYNAME, CM_DRP_DEVICEDESC
                size.value = ctypes.sizeof(desc)
                if not cfg.CM_Get_DevNode_Registry_PropertyW(node, field, None, desc, ptr(size), 0):
                    break
        yield instance.value, desc.value, name


def _select_adapter(config, adapters):
    path = config.get("instance_path", "").casefold()
    description = config.get("description", "").casefold()
    matches = []
    for identity, label, name in adapters:
        if path and identity.casefold() == path:
            return name
        if description and label.casefold() == description:
            matches.append(name)
    if len(matches) != 1:
        raise RuntimeError("无法唯一确定 OCR 显卡，请核对设备名称或实例路径")
    return matches[0]


def gpu_selector(config):
    """Resolve the current boot's LUID in the worker just before loading OCR."""

    class OpenAdapter(ctypes.Structure):
        _fields_ = [
            ("name", ctypes.c_wchar_p),
            ("handle", ctypes.c_uint32),
            ("low", ctypes.c_uint32),
            ("high", ctypes.c_uint32),
        ]

    interface = _select_adapter(config, _adapters())
    api = ctypes.WinDLL("gdi32", winmode=0x800)
    adapter = OpenAdapter(name=interface)
    if api.D3DKMTOpenAdapterFromDeviceName(ctypes.byref(adapter)) < 0:
        raise RuntimeError("打开指定的 OCR 显卡失败")
    api.D3DKMTCloseAdapter(ctypes.byref(ctypes.c_uint32(adapter.handle)))
    return f"luid:{adapter.high:08X}{adapter.low:08X}".encode()

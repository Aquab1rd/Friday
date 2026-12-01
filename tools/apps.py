
"""Tools: launch and close things."""
import ctypes
import os
import webbrowser
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote_plus

from .registry import tool

_MENUS = [
    Path(os.environ.get("ProgramData", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
    Path(os.environ.get("AppData", "")) / "Microsoft/Windows/Start Menu/Programs",
]

# Windows' own apps have no Start Menu shortcut to find.
_BUILT_IN = {
    "calculator": "calc",
    "paint": "mspaint",
    "fileexplorer": "explorer",
    "explorer": "explorer",
    "settings": "ms-settings:",
    "taskmanager": "taskmgr",
    "terminal": "wt",
    "commandprompt": "cmd",
    "snippingtool": "snippingtool",
    "controlpanel": "control",
}

# Friendly names mapped to their actual executable names.
_CLOSE_ALIASES = {
    "chrome": "chrome",
    "googlechrome": "chrome",
    "edge": "msedge",
    "microsoftedge": "msedge",
    "firefox": "firefox",
    "vscode": "code",
    "visualstudiocode": "code",
    "fileexplorer": "explorer",
    "explorer": "explorer",
    "calculator": "calculator",
    "taskmanager": "taskmgr",
    "terminal": "windowsterminal",
    "commandprompt": "cmd",
    "operagx": "opera",
    "opera": "opera",
    "steam": "steamwebhelper",
    "speccy": "speccy64",
}

_u = ctypes.WinDLL("user32", use_last_error=True)
_k = ctypes.WinDLL("kernel32", use_last_error=True)

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WM_CLOSE = 0x0010

_u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u.GetWindowThreadProcessId.restype = wintypes.DWORD
_u.IsWindowVisible.argtypes = [wintypes.HWND]
_u.IsWindowVisible.restype = wintypes.BOOL
_u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_u.GetWindowTextLengthW.restype = ctypes.c_int
_u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u.GetWindowTextW.restype = ctypes.c_int
_u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u.PostMessageW.restype = wintypes.BOOL

_k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k.OpenProcess.restype = wintypes.HANDLE
_k.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD)
]
_k.QueryFullProcessImageNameW.restype = wintypes.BOOL
_k.CloseHandle.argtypes = [wintypes.HANDLE]
_k.CloseHandle.restype = wintypes.BOOL


def _normalise(value: str) -> str:
    return "".join(c for c in value.lower() if c.isalnum())


def _process_name(hwnd) -> str:
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""

    handle = _k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""

    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if _k.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).stem.lower()
        return ""
    finally:
        _k.CloseHandle(handle)


def _window_title(hwnd) -> str:
    length = _u.GetWindowTextLengthW(hwnd)
    if not length:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    _u.GetWindowTextW(hwnd, buffer, len(buffer))
    return buffer.value


@tool("Open an app, file or folder by name or path, e.g. 'notepad', 'chrome', 'downloads'.")
def open_app(name: str) -> str:
    from .files import resolve

    path = resolve(name)
    if path.exists():
        os.startfile(path)
        return f"opened {path}"

    want = name.lower().replace(" ", "").removeprefix("the")
    if want in _BUILT_IN:
        os.startfile(_BUILT_IN[want])
        return f"opened {name}"

    shortcuts = [
        lnk for menu in _MENUS for lnk in menu.rglob("*.lnk")
    ]

    for exact in (True, False):
        for lnk in shortcuts:
            stem = lnk.stem.lower().replace(" ", "")
            if stem == want if exact else want in stem:
                os.startfile(lnk)
                return f"opened {lnk.stem}"

    os.startfile(name)
    return f"opened {name}"


@tool(
    "Close the application named by the user. Closes all its visible windows "
    "gracefully, without force-killing it. Windows may show their normal save prompts."
)
def close_app(name: str) -> str:
    wanted = _normalise(name)
    if not wanted:
        return "error: no application name supplied"

    target = _CLOSE_ALIASES.get(wanted, wanted)
    matches = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not _u.IsWindowVisible(hwnd):
            return True

        process = _process_name(hwnd)
        title = _window_title(hwnd)

        if process == target:
            matches.append((hwnd, title))
        return True

    if not _u.EnumWindows(each, 0):
        return "error: could not enumerate application windows"

    if not matches:
        return f"couldn't find any open windows for {name}"

    closed = 0
    failed = 0

    for hwnd, _ in matches:
        if _u.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
            closed += 1
        else:
            failed += 1

    if not closed:
        return f"couldn't send a close request to {name}"

    result = f"sent close requests to {closed} window(s) belonging to {name}"
    if failed:
        result += f"; {failed} window(s) could not be contacted"
    result += ". Any unsaved-work prompts are handled by the application."
    return result


@tool("Open a web page in the default browser.")
def open_url(url: str) -> str:
    webbrowser.open(url if "://" in url else "https://" + url)
    return "opened"


@tool("Open a web search in the browser. Only when the user asks to search or look something up online.")
def web_search(query: str) -> str:
    webbrowser.open("https://duckduckgo.com/?q=" + quote_plus(query))
    return "search opened in browser"


@tool(
    "Close all currently open application windows gracefully, excluding the supplied process names. "
    "Never force-kills processes; applications may show save prompts.",
    risky=True,
)
def close_all_apps(exclude: str = "powershell,pwsh,windowsterminal,conhost") -> str:
    excluded = {_normalise(part) for part in exclude.split(",") if part.strip()}
    # Never send WM_CLOSE to core Windows shell/desktop processes.
    excluded.update({"explorer", "dwm", "sihost", "startmenuexperiencehost", "searchhost"})
    matches = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not _u.IsWindowVisible(hwnd):
            return True
        process = _process_name(hwnd)
        if not process or _normalise(process) in excluded:
            return True
        matches.append(hwnd)
        return True

    if not _u.EnumWindows(each, 0):
        return "error: could not enumerate application windows"
    if not matches:
        return "no closable application windows were found"

    closed = failed = 0
    for hwnd in matches:
        if _u.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
            closed += 1
        else:
            failed += 1
    result = f"sent graceful close requests to {closed} application window(s)"
    if failed:
        result += f"; {failed} window(s) could not be contacted"
    result += ". Excluded processes were left alone; save prompts remain under each app's control."
    return result

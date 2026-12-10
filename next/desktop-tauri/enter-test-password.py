"""Fill only the first-run WinForms dialog owned by the test desktop process."""
import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import time

user = ctypes.WinDLL('user32', use_last_error=True)
enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
user.EnumChildWindows.argtypes = [wintypes.HWND, enum_callback, wintypes.LPARAM]
user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user.SetForegroundWindow.argtypes = [wintypes.HWND]
user.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
user.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def enumerate_windows(parent=None):
    results = []

    @enum_callback
    def add(handle, _):
        results.append(handle)
        return True

    if parent is None:
        user.EnumWindows(add, 0)
    else:
        user.EnumChildWindows(parent, add, 0)
    return results


def read_window(handle, query):
    result = ctypes.create_unicode_buffer(256)
    query(handle, result, len(result))
    return result.value


def control_caption(handle):
    value = ctypes.create_unicode_buffer(256)
    result = ctypes.c_size_t()
    user.SendMessageTimeoutW(handle, 0x000D, len(value), ctypes.addressof(value), 2, 3000, ctypes.byref(result))
    return value.value


def owned_dialog(owner_pid):
    command = (
        f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={owner_pid}' | "
        "Where-Object Name -eq powershell.exe | ForEach-Object ProcessId"
    )
    result = subprocess.check_output(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', command],
        text=True,
    )
    pids = {int(value) for value in result.split()}
    for handle in enumerate_windows():
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value in pids and read_window(handle, user.GetWindowTextW) == 'Настройка SAURES CRM':
            return handle
    return None


def fill_dialog(dialog, password):
    fields = []
    create = None
    for handle in enumerate_windows(dialog):
        class_name = read_window(handle, user.GetClassNameW)
        if class_name.startswith('WindowsForms10.EDIT.'):
            fields.append(handle)
        elif class_name.startswith('WindowsForms10.BUTTON.') and control_caption(handle) == 'Создать':
            create = handle
    if len(fields) != 2 or not create:
        raise RuntimeError('First-run password controls are missing.')
    value = ctypes.create_unicode_buffer(password)
    for field in fields:
        result = ctypes.c_size_t()
        sent = user.SendMessageTimeoutW(field, 0x000C, 0, ctypes.addressof(value), 2, 3000, ctypes.byref(result))
        if not sent or not result.value:
            raise RuntimeError('Could not fill a first-run password field.')
    user.SetForegroundWindow(dialog)
    if not user.PostMessageW(create, 0x00F5, 0, 0):
        raise RuntimeError('Could not submit the first-run dialog.')


if __name__ == '__main__':
    owner = int(sys.argv[1])
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        dialog = owned_dialog(owner)
        if dialog is not None:
            fill_dialog(dialog, os.environ['SAURES_TEST_PASSWORD'])
            break
        time.sleep(0.5)
    else:
        raise RuntimeError('The desktop did not display the first-run setup window.')

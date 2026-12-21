"""Local Windows integration keyring protected with DPAPI CurrentUser.

No network, plaintext key file, key output or command-line key parameter. Only a
locally logged-in Windows user can provision; existing encrypted files are never
replaced. The key stays separate from the database backup and Auth keyring.
"""
from __future__ import annotations
import argparse, base64, ctypes, json, os, re, secrets, stat, sys
from pathlib import Path

KEYRING_ENV='SAURES_INTEGRATION_KEYRING'
ACTIVE_ENV='SAURES_INTEGRATION_ACTIVE_KEY_ID'
MAGIC=b'SAURES-INTEGRATION-DPAPI\x01'
MAX_FILE=16384
class KeyringError(RuntimeError): pass

def default_path():
    if os.name!='nt':raise KeyringError('Protected local provisioning is supported only on Windows')
    # Windows shell resolves the profile known folder instead of trusting mutable LOCALAPPDATA.
    from ctypes import wintypes
    shell=ctypes.WinDLL('shell32',use_last_error=True)
    shell.SHGetFolderPathW.argtypes=[wintypes.HWND,ctypes.c_int,wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR]
    shell.SHGetFolderPathW.restype=ctypes.c_long
    buf=ctypes.create_unicode_buffer(260)
    if shell.SHGetFolderPathW(None,0x1c,None,0,buf)!=0 or not Path(buf.value).is_absolute():
        raise KeyringError('Windows local user profile directory unavailable')
    dest=Path(buf.value)/'SAURES'/'CRM'/'integration-key.dpapi'
    if dest.resolve().is_relative_to(Path(__file__).resolve().parents[3]):
        raise KeyringError('Protected key must be stored outside the development workspace')
    return dest

def check_path(path):
    path=Path(path)
    if not path.is_absolute():raise KeyringError('Protected key path must be absolute')
    # Reject redirected files/directories, including Windows junctions.
    for p in (path,*path.parents):
        try:s=p.lstat()
        except FileNotFoundError:continue
        if p==path and not stat.S_ISREG(s.st_mode):raise KeyringError('Protected key is not a regular file')
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):
            raise KeyringError('Redirected protected key path refused')
    return path

def _dpapi(data:bytes,protect:bool)->bytes:
    if os.name!='nt':raise KeyringError('Windows DPAPI unavailable; no fallback')
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_ubyte))]
    crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    ptr=ctypes.POINTER(Blob)
    crypt.CryptProtectData.argtypes=[ptr,wintypes.LPCWSTR,ptr,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ptr]
    crypt.CryptProtectData.restype=wintypes.BOOL
    crypt.CryptUnprotectData.argtypes=[ptr,ctypes.c_void_p,ptr,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ptr]
    crypt.CryptUnprotectData.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data);source=Blob(len(data),buf);out=Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN only; absence of LOCAL_MACHINE means CurrentUser.
        if protect:ok=crypt.CryptProtectData(ctypes.byref(source),'SAURES CRM integration key',None,None,None,1,ctypes.byref(out))
        else:ok=crypt.CryptUnprotectData(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out))
        if not ok or not out.pbData or not out.cbData or out.cbData>MAX_FILE:
            raise KeyringError('Windows CurrentUser DPAPI protection or decryption failed')
        return ctypes.string_at(out.pbData,out.cbData)
    finally:
        ctypes.memset(buf,0,len(data))
        if out.pbData:
            ctypes.memset(out.pbData,0,out.cbData);kernel.LocalFree(out.pbData)

def provision(path:Path):
    path=check_path(path)
    if path.exists():raise KeyringError('Protected key already exists; refusing overwrite')
    path.parent.mkdir(parents=True,exist_ok=True);path=check_path(path)
    # Different random ID after any lost-key recovery never masquerades as the old KEK.
    key=secrets.token_bytes(32);key_id='local-'+secrets.token_hex(8)
    packet=_dpapi(MAGIC+key_id.encode('ascii')+key,True)
    try:fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_BINARY,0o600)
    except FileExistsError:raise KeyringError('Protected key already exists; refusing overwrite') from None
    # Do not silently remove partial/corrupt files; explicit operator recovery required.
    with os.fdopen(fd,'wb') as f:f.write(packet);f.flush();os.fsync(f.fileno())

def load(path:Path):
    path=check_path(path)
    try:
        with path.open('rb') as f:packet=f.read(MAX_FILE+1)
    except OSError:raise KeyringError('Protected key missing or inaccessible') from None
    if not packet or len(packet)>MAX_FILE:raise KeyringError('Protected key corrupt or oversized')
    raw=_dpapi(packet,False)
    if len(raw)!=len(MAGIC)+22+32 or not raw.startswith(MAGIC):raise KeyringError('Invalid protected integration key format')
    key_id=raw[len(MAGIC):len(MAGIC)+22].decode('ascii','replace')
    if not re.fullmatch(r'local-[0-9a-f]{16}',key_id):raise KeyringError('Invalid protected integration key identity')
    return {KEYRING_ENV:json.dumps({key_id:base64.b64encode(raw[-32:]).decode('ascii')},separators=(',',':')),ACTIVE_ENV:key_id}

def inject_local_key(env:dict[str,str],path:Path|None=None):
    # Do not silently combine protected local keys and manual inherited configuration.
    provided={k for k in env if k.upper() in (KEYRING_ENV,ACTIVE_ENV)}
    if provided:raise KeyringError('Inherited integration keyring refused by protected Windows launcher')
    if os.name!='nt':return False
    path=check_path(path if path is not None else default_path())
    if not path.exists():return False  # CRM starts offline; explicit provision needed for replace.
    env.update(load(path));return True

def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('action',choices=['provision','check']);args=a.parse_args()
    try:
        path=default_path()
        if args.action=='provision':provision(path);print('Protected integration key provisioned for current Windows user.')
        else:load(path);print('Protected integration key available for current Windows user.')
        return 0
    except (KeyringError,OSError) as exc:print('BLOCKED: '+(str(exc) if isinstance(exc,KeyringError) else 'Protected key operation failed'),file=sys.stderr);return 1
if __name__=='__main__':sys.exit(main())

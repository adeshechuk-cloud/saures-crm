"""Windows-only convenience for the approved, dedicated synthetic local pilot.
Starts an explicitly approved private synthetic PostgreSQL cluster; no migration, deletion, installation or production activation.
The foreground owner keeps custody of the child process; STOP only requests that
owner to stop its own API and database children, never kills an arbitrary PID or service.
"""
from __future__ import annotations
import argparse, ctypes, hashlib, json, os, re, secrets, shutil, signal, stat, subprocess, sys, time, unicodedata, webbrowser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request
from build_gate import NEXT, BASE, GateError, preflight
from pilot_launch import command, make_url
from integration_keyring import default_path, check_path, inject_local_key, KeyringError

HOST='127.0.0.1'; PORT=8790; DB_PORT=55432
SAFE_OS_ENV={'SYSTEMROOT','WINDIR','COMSPEC','SYSTEMDRIVE','USERPROFILE','HOMEDRIVE','HOMEPATH','USERNAME','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','PATHEXT','OS','LOCALAPPDATA','APPDATA','PATH','TEMP','TMP'}


def clean_env(password,rate_key=None):
    env={k:v for k,v in os.environ.items() if k.upper() in SAFE_OS_ENV}
    env.update(DATABASE_URL=make_url(password),SAURES_PILOT_DEMO='1',SAURES_PILOT_WEB='1',SAURES_PILOT_DOCS='0',SAURES_SYNTHETIC_OUTBOX='0',SAURES_SYNTHETIC_AUTH='0',SAURES_SYNTHETIC_AUTH_REQUIRE_FENCE='1',SAURES_PILOT_PORT=str(PORT),SAURES_OLLAMA_ENABLED='0')
    if rate_key is not None:
        if not re.fullmatch('[a-f0-9]{64}',rate_key):raise GateError('Invalid synthetic rate-key')
        env['SAURES_SYNTHETIC_AUTH_RATE_KEY']=rate_key
    return env


def state_directory():
    # Use the same Windows known-folder and external-workspace safety as DPAPI.
    return default_path().parent/'pilot-run'/hashlib.sha256(str(NEXT.resolve()).casefold().encode('utf-8')).hexdigest()[:24]


def state_path(directory,name):
    path=Path(directory)/name
    return check_path(path)


def read_marker(directory):
    path=state_path(directory,'owner.json')
    if not path.exists():return None
    if path.stat().st_size>4096:raise GateError('Invalid local pilot owner marker')
    try:
        val=json.loads(path.read_text(encoding='utf-8'))
        if set(val)!={'pid','start_ticks','exe','owner_nonce','project'} or type(val['pid']) is not int or val['pid']<=0 or type(val['start_ticks']) is not int or val['start_ticks']<=0 or not re.fullmatch('[a-f0-9]{64}',val['owner_nonce']) or val['project']!=str(NEXT.resolve()) or not Path(val['exe']).is_absolute():raise ValueError()
        return val
    except (ValueError,TypeError,KeyError):raise GateError('Invalid local pilot owner marker') from None


def atomic_marker(directory,name,obj):
    path=state_path(directory,name);temp=state_path(directory,'tmp-'+secrets.token_hex(16)+'.json')
    try:
        with temp.open('x',encoding='utf-8') as f:json.dump(obj,f,separators=(',',':'));f.flush();os.fsync(f.fileno())
        os.replace(temp,path)
    finally:temp.unlink(missing_ok=True)


def process_identity(pid):
    """Creation time + resolved exe from an opened Windows process HANDLE, no PID-only kill."""
    if os.name!='nt':raise GateError('Managed local launcher requires Windows')
    from ctypes import wintypes
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE
    k.CloseHandle.argtypes=[wintypes.HANDLE];k.CloseHandle.restype=wintypes.BOOL
    k.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)];k.GetProcessTimes.restype=wintypes.BOOL
    k.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)];k.QueryFullProcessImageNameW.restype=wintypes.BOOL
    k.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)];k.GetExitCodeProcess.restype=wintypes.BOOL
    handle=k.OpenProcess(0x1000,False,pid) # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        if ctypes.get_last_error()==87:return None # process absent
        raise GateError('Cannot establish local pilot process ownership')
    try:
        exit_code=wintypes.DWORD()
        if not k.GetExitCodeProcess(handle,ctypes.byref(exit_code)):raise GateError('Cannot establish local pilot process state')
        if exit_code.value!=259:return None # STILL_ACTIVE
        created,exited,kernel,user=[wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(kernel),ctypes.byref(user)):raise GateError('Cannot establish local pilot process age')
        buf=ctypes.create_unicode_buffer(32768);size=wintypes.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(size)):raise GateError('Cannot establish local pilot executable')
        return {'pid':pid,'start_ticks':(created.dwHighDateTime<<32)|created.dwLowDateTime,'exe':str(Path(buf.value).resolve())}
    finally:k.CloseHandle(handle)


def same_process(marker):
    now=process_identity(marker['pid'])
    return now is not None and now['start_ticks']==marker['start_ticks'] and Path(now['exe']).resolve()==Path(marker['exe']).resolve()


def listeners(port=PORT):
    if os.name!='nt':raise GateError('Managed local launcher requires Windows')
    exe=Path(os.environ['SystemRoot'])/'System32/netstat.exe'
    result=subprocess.run([str(exe),'-ano','-p','tcp'],capture_output=True,timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:raise GateError('Cannot verify loopback listener')
    seen=[]
    for row in (line.split() for line in result.stdout.decode('ascii','replace').splitlines()):
        if len(row)>=5 and row[0].upper()=='TCP' and row[1].endswith(':'+str(port)) and row[-2].upper()=='LISTENING':
            if not row[-1].isdigit():raise GateError('Cannot verify loopback listener owner')
            seen.append((row[1],int(row[-1])))
    return seen


def verify_db(password,env):
    psql=shutil.which('psql')
    if not psql:raise GateError('Installed psql required; no automatic installation')
    # Only an exact nonprivileged local DEMO identity with existing auth fence.
    q="SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=55432 AND NOT (SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname=current_user) AND (SELECT value FROM saures_pilot.meta WHERE key='mode')='demo' AND saures_pilot.auth_restore_ready();"
    safe={k:v for k,v in env.items() if k!='DATABASE_URL'};safe['PGPASSWORD']=password;safe['PGCONNECT_TIMEOUT']='5'
    result=subprocess.run([psql,'-X','--no-password','-h',HOST,'-p',str(DB_PORT),'-U','saures_demo','-d','saures_demo','-v','ON_ERROR_STOP=1','-At','-c',q],env=safe,capture_output=True,timeout=10,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or result.stdout.strip()!=b't':raise GateError('Approved dedicated nonprivileged DEMO database with auth fence required; no data changed')


class ManagedPilot:
    def __init__(self,password,directory=None,use_saved_key=True,rate_key=None):
        self.password=password;self.directory=Path(directory) if directory is not None else state_directory();self.use_saved_key=use_saved_key;self.rate_key=rate_key;self.proc=None;self.marker=None;self.lock=None

    def __enter__(self):
        if os.name!='nt':raise GateError('Managed local launcher requires Windows')
        import msvcrt
        # Any caller-provided directory is an internal disposable harness only; CLI has no path override.
        state_path(self.directory,'owner.json');self.directory.mkdir(parents=True,exist_ok=True);state_path(self.directory,'owner.json')
        self.lock=state_path(self.directory,'owner.lock').open('a+b')
        try:
            if self.lock.seek(0,os.SEEK_END)==0:self.lock.write(b'0');self.lock.flush()
            self.lock.seek(0)
            try:msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise GateError('A local pilot launch owner is already active') from None
            old=read_marker(self.directory)
            if old and same_process(old):raise GateError('Previous recorded pilot still running; no foreign process touched')
            # Refuse any occupied listener, even if it is another legitimate pilot/version.
            if listeners():raise GateError('HTTP port already occupied; no existing process touched')
            args=command('start');env=clean_env(self.password,self.rate_key);verify_db(self.password,env)
            if self.use_saved_key:inject_local_key(env) # no provisioning, no plaintext file
            # Foreground wrapper owns its direct child; no console credential output or autostart.
            self.proc=subprocess.Popen(args,cwd=NEXT,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            marker=process_identity(self.proc.pid)
            if not marker or Path(marker['exe']).resolve()!=Path(args[0]).resolve():raise GateError('Own child process identity mismatch')
            self.marker={**marker,'owner_nonce':secrets.token_hex(32),'project':str(NEXT.resolve())}
            atomic_marker(self.directory,'owner.json',self.marker)
            self.wait_ready();return self
        except BaseException:
            self.close();raise
        finally:self.password=None

    def wait_ready(self):
        until=time.monotonic()+35;opener=build_opener(ProxyHandler({}))
        while time.monotonic()<until:
            if self.proc.poll() is not None:raise GateError('Local API startup failed; no foreign process touched')
            got=listeners()
            if got and got!=[(f'{HOST}:{PORT}',self.proc.pid)]:raise GateError('Unexpected HTTP listener; refusing to open browser')
            if got:
                try:
                    with opener.open(Request(BASE+'/api/pilot/summary'),timeout=2):raise GateError('Expected authentication gate absent')
                except HTTPError as exc:
                    if exc.code==401:return
                    raise GateError('Unexpected local API readiness response') from None
                except URLError:pass
            time.sleep(.25)
        raise GateError('Local API readiness timeout')

    def stop_requested(self):
        p=state_path(self.directory,'stop.json')
        if not p.exists() or p.stat().st_size>4096:return False
        try:return json.loads(p.read_text(encoding='utf-8'))=={'owner_nonce':self.marker['owner_nonce']}
        except (ValueError,TypeError):return False

    def close(self):
        try:
            if self.proc is not None and self.proc.poll() is None:
                # Try graceful shutdown on our own process group. Only the original Popen handle
                # may terminate the child after timeout; database service is never stopped.
                try:self.proc.send_signal(signal.CTRL_BREAK_EVENT);self.proc.wait(timeout=12)
                except (OSError,ValueError,subprocess.TimeoutExpired):
                    if self.proc.poll() is None:self.proc.terminate();self.proc.wait(timeout=10)
            if self.marker and self.proc and self.proc.poll() is not None:
                if read_marker(self.directory)==self.marker:state_path(self.directory,'owner.json').unlink(missing_ok=True)
        finally:
            if self.lock is not None:self.lock.close();self.lock=None

    def __exit__(self,*_):self.close()


def request_stop(directory=None):
    directory=Path(directory) if directory is not None else state_directory();marker=read_marker(directory)
    if not marker or not same_process(marker):raise GateError('No verified owned pilot process; no process touched')
    atomic_marker(directory,'stop.json',{'owner_nonce':marker['owner_nonce']})
    return marker['pid']


def status(directory=None):
    directory=Path(directory) if directory is not None else state_directory();marker=read_marker(directory);owned=bool(marker and same_process(marker));got=listeners()
    db_dir=directory/'owned-db';db_marker=state_path(db_dir,'postgres-owner.json')
    db_owned=False;db_got=listeners(DB_PORT)
    if db_marker.is_file() and db_marker.stat().st_size<=4096:
        try:
            v=json.loads(db_marker.read_text(encoding='utf-8'));db_owned=bool(v['project']==str(NEXT.resolve()) and same_process(v) and db_got==[(f'{HOST}:{DB_PORT}',v['pid'])])
        except (ValueError,TypeError,KeyError):raise GateError('Invalid PostgreSQL owner marker') from None
    return {'owned_api':owned,'http_listener_present':bool(got),'loopback_ready':bool(owned and got==[(f'{HOST}:{PORT}',marker['pid'])]),'owned_postgresql':db_owned,'postgresql_listener_present':bool(db_got),'persistent_demo_initialized':state_path(db_dir,'initialized.json').is_file(),'production':False,'external_transport':False}


INITIAL_PASSWORD_MIN=12
INITIAL_PASSWORD_MAX=128 # Match compiled Node passwordHash/verifyPassword UTF-16 length.
PASSWORD_LENGTH_ERROR='Пароль: от 12 до 128 символов (UTF-16); введите заново. / Password must be 12-128 UTF-16 units; try again.'
PASSWORD_CONTROL_ERROR='Недопустимый управляющий или специальный символ; введите пароль заново. / Unsupported control, special key or malformed Unicode; try again.'


class PasswordEntryError(GateError):pass


def password_units(value):
    return len(value.encode('utf-16-le','strict'))//2


def validate_initial_password(password):
    if not isinstance(password,str):raise PasswordEntryError(PASSWORD_LENGTH_ERROR)
    if any(unicodedata.category(c) in ('Cc','Cs','Zl','Zp') for c in password):raise PasswordEntryError(PASSWORD_CONTROL_ERROR)
    try:units=password_units(password)
    except UnicodeError:raise PasswordEntryError(PASSWORD_CONTROL_ERROR) from None
    if not INITIAL_PASSWORD_MIN<=units<=INITIAL_PASSWORD_MAX:raise PasswordEntryError(PASSWORD_LENGTH_ERROR)
    return password


def require_interactive_console():
    if os.name!='nt' or not sys.stdin.isatty() or not sys.stdout.isatty():
        raise GateError('Требуется интерактивная консоль Windows. / Interactive Windows console required; no password in command arguments.')
    import msvcrt
    # isatty alone also admits some non-console devices; fail closed rather
    # than falling back to an echoing prompt or redirected input.
    try:
        for stream in (sys.stdin,sys.stdout):
            mode=ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno())),ctypes.byref(mode)):
                raise GateError('Требуется консоль Windows. / Interactive Windows console required.')
    except (OSError,ValueError,AttributeError):
        raise GateError('Требуется консоль Windows. / Interactive Windows console required.') from None


def _read_masked_password_keys(prompt,getwch,stream):
    """Consume only no-echo console key input. Write prompts and stars, never input."""
    chars=[]; units=0; overflow=0; high=None; invalid=False
    def write(value):stream.write(value);stream.flush()
    write(prompt)
    try:
        while True:
            key=getwch()
            if not isinstance(key,str) or len(key)!=1:raise GateError('Console password input failed')
            if key=='\x03':raise KeyboardInterrupt
            if key in ('\r','\n'):
                if high is not None:invalid=True
                break
            if key in ('\x00','\xe0'):
                # Windows special-key prefix, ambiguous with literal U+00E0.
                # Consume the second key but reject the entire attempt rather
                # than silently accept a different password from that typed.
                invalid=True;high=None; second=getwch()
                if second=='\x03':raise KeyboardInterrupt
                if second in ('\r','\n'):break
                continue
            if key=='\b':
                if high is not None:high=None
                elif overflow:overflow-=1;write('\b \b')
                elif chars:
                    units-=password_units(chars.pop());write('\b \b')
                continue
            code=ord(key)
            if 0xd800<=code<=0xdbff:
                if high is not None:invalid=True
                high=code;continue
            if 0xdc00<=code<=0xdfff:
                if high is None:invalid=True;continue
                key=chr(0x10000+((high-0xd800)<<10)+(code-0xdc00));high=None
            elif high is not None:invalid=True;high=None
            if unicodedata.category(key) in ('Cc','Cs','Zl','Zp'):
                invalid=True;continue
            count=password_units(key)
            # Keep bounded secret memory; excess keystrokes are masked and
            # tracked, not silently truncated. Backspace can remove excess.
            if overflow or units+count>INITIAL_PASSWORD_MAX:overflow+=1
            else:chars.append(key);units+=count
            write('*')
        if invalid:raise PasswordEntryError(PASSWORD_CONTROL_ERROR)
        if overflow:raise PasswordEntryError(PASSWORD_LENGTH_ERROR)
        return validate_initial_password(''.join(chars))
    finally:write('\n')


def read_masked_password(prompt):
    require_interactive_console()
    import msvcrt
    return _read_masked_password_keys(prompt,msvcrt.getwch,sys.stdout)


def prompt_initial_password():
    while True:
        password=repeat=None
        try:
            password=read_masked_password('Новый пароль администратора / New admin password (12-128 UTF-16, *): ')
            repeat=read_masked_password('Повторите пароль / Confirm password (*): ')
            if password!=repeat:
                raise PasswordEntryError('Пароли не совпадают. Введите оба заново. / Passwords do not match; try both again.')
            return validate_initial_password(password)
        except PasswordEntryError as e:print(str(e),flush=True)
        finally:password=repeat=None


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['check','start','stop','status']);args=p.parse_args()
    try:
        if args.action=='check':
            info=preflight();info.update(status());print(json.dumps(info,indent=2));return 0
        if args.action=='status':print(json.dumps(status(),indent=2));return 0
        if args.action=='stop':
            directory=state_directory();marker=read_marker(directory);request_stop(directory)
            until=time.monotonic()+60
            while time.monotonic()<until:
                if not same_process(marker) and not state_path(directory/'owned-db','postgres-owner.json').exists():print('Owned local DEMO stopped; database data retained.');return 0
                time.sleep(.25)
            raise GateError('Original owner did not finish STOP in time; no arbitrary process killed')
        require_interactive_console()
        from pilot_demo_cluster import ManagedDemo,ready_path
        directory=state_directory()
        print('Only this dedicated, persistent synthetic DEMO is permitted. No production or real data.')
        if input('Confirm you want to start this synthetic DEMO (type DEMO): ').strip()!='DEMO':raise GateError('Local synthetic ownership not confirmed')
        password=None
        if not ready_path(directory/'owned-db').is_file():
            password=prompt_initial_password()
        with ManagedDemo(directory,password) as demo:
            password=None
            pilot=demo.api
            print('Open '+BASE+'/ (synthetic only), login admin. Keep terminal open; PILOT-WINDOWS.ps1 stop or Ctrl+C stops the API and its own PostgreSQL. Data persists.')
            if not webbrowser.open(BASE+'/',new=1):print('Open the loopback address manually.')
            while pilot.proc.poll() is None and not pilot.stop_requested():time.sleep(.4)
        print('Owned local DEMO stopped; no database deleted.');return 0
    except (GateError,KeyringError,OSError,subprocess.SubprocessError) as e:print('BLOCKED:',str(e) if isinstance(e,(GateError,KeyringError)) else type(e).__name__,file=sys.stderr);return 1
    except KeyboardInterrupt:return 130

if __name__=='__main__':raise SystemExit(main())

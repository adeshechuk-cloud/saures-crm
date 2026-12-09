"""Desktop lifecycle and local configuration. No GUI dependencies."""
import contextlib
import json
import os
import sqlite3
import threading
from pathlib import Path
from urllib.parse import urlsplit
from http.server import ThreadingHTTPServer

import server
import maintenance

MODES = ('demo', 'local', 'remote')


def data_home():
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA')
        if not base:
            raise RuntimeError('LOCALAPPDATA is not configured')
        return Path(base) / 'SAURES CRM Data'
    return Path(os.environ.get('XDG_DATA_HOME', str(Path.home() / '.local/share'))) / 'saures-crm'


def remote_url(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == '\\' for c in value):
        raise ValueError('Укажите HTTPS-адрес сервера без пробелов')
    p = urlsplit(value)
    if p.scheme != 'https' or not p.hostname or p.username is not None or p.password is not None or p.path not in ('', '/') or p.query or p.fragment:
        raise ValueError('Требуется HTTPS-адрес сервера без пути, логина и пароля')
    if p.port is not None and not 1 <= p.port <= 65535:
        raise ValueError('Недопустимый порт')
    return 'https://' + p.netloc + '/'


def config(mode, address=''):
    if mode not in MODES:
        raise ValueError('Неизвестный режим')
    return {'mode': mode, 'address': remote_url(address) if mode == 'remote' else ''}


def load_config(root):
    p = root / 'settings.json'
    if not p.exists():
        return config('demo')
    d = json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(d, dict):
        raise ValueError('Некорректный файл настроек')
    return config(d.get('mode'), d.get('address', ''))


def save_config(root, settings):
    d = config(settings['mode'], settings.get('address', ''))
    root.mkdir(parents=True, exist_ok=True)
    import tempfile
    fd, name = tempfile.mkstemp(prefix='settings-', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
            f.flush(); os.fsync(f.fileno())
        os.replace(name, root / 'settings.json')
    finally:
        Path(name).unlink(missing_ok=True)
    return d


def db_path(root, mode):
    if mode not in ('local', 'demo'):
        raise ValueError('У удалённого режима нет локальной базы')
    return root / 'data' / ('demo.sqlite3' if mode == 'demo' else 'crm.sqlite3')


def needs_password(path):
    if not path.exists():
        return True
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone():
            return True
        return not bool(c.execute('SELECT 1 FROM users LIMIT 1').fetchone())


@contextlib.contextmanager
def instance_lock(root):
    """OS releases lock on process exit; keep the lock file in place."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'desktop.lock').open('a+b') as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:
            f.write(b'0'); f.flush()
        f.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as e:
                raise RuntimeError('SAURES CRM уже запущена') from e
            try: yield
            finally:
                f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e: raise RuntimeError('SAURES CRM уже запущена') from e
            try: yield
            finally: fcntl.flock(f, fcntl.LOCK_UN)


class DesktopHandler(server.Handler):
    def dispatch(self):
        # Reject arbitrary Host headers and cross-origin mutating requests.
        expected = f'127.0.0.1:{self.server.server_port}'
        server.require(self.headers.get('Host') == expected, 403, 'Недопустимый Host')
        origin = self.headers.get('Origin')
        if self.command != 'GET' and origin:
            server.require(origin == 'http://' + expected, 403, 'Недопустимый Origin')
        return super().dispatch()


@contextlib.contextmanager
def local_server(root, mode, password=None):
    """One server per desktop process, loopback and OS-assigned port only."""
    path = db_path(root, mode)
    if mode == 'local' and needs_password(path) and (not password or len(password) < 12 or len(password) > 250):
        raise ValueError('Пароль администратора должен содержать 12–250 символов')
    old = server.DB
    server.DB = path
    try:
        server.init(mode == 'demo', password)
        with ThreadingHTTPServer(('127.0.0.1', 0), DesktopHandler) as httpd:
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                yield f'http://127.0.0.1:{httpd.server_port}/'
            finally:
                httpd.shutdown(); thread.join(timeout=5)
    finally:
        server.DB = old


def backup(root, mode, destination):
    return maintenance.snapshot(db_path(root, mode), destination)


def restore_copy(archive, target, mode):
    if mode not in ('demo', 'local'):
        raise ValueError('Выберите локальный режим')
    return maintenance.restore(archive, target, mode)

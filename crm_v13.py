"""Employee MFA (RFC 6238), revocable sessions. Private staging only."""
import base64, hashlib, hmac, re, secrets, struct, time, threading
from collections import OrderedDict
from weakref import WeakKeyDictionary
from urllib.parse import quote


# Local process-level protection, not a distributed production limiter.
# Only failed password attempts count; MFA already has a separate persistent guard.
_gate_lock=threading.Lock()
_gates=WeakKeyDictionary()
class LoginGate:
    def __init__(self):
        self.lock=threading.Lock();self.entries=OrderedDict();self.inflight=0
    def begin(self,peer,login):
        now=time.monotonic();keys=(('peer',peer),('login',peer,login.casefold()));limits=(30,8)
        with self.lock:
            if self.inflight>=4:return None
            for key,limit in zip(keys,limits):
                until,count=self.entries.get(key,(0,0))
                if now<until and count>=limit:return None
            self.inflight+=1
        return keys
    def finish(self,keys,failed):
        now=time.monotonic()
        with self.lock:
            self.inflight-=1
            if failed:
                for key in keys:
                    until,count=self.entries.get(key,(0,0))
                    self.entries[key]=(until,count+1) if now<until else (now+60,1)
                    self.entries.move_to_end(key)
                while len(self.entries)>2048:self.entries.popitem(last=False)
            else:self.entries.pop(keys[1],None)

def authenticate_password(h,c,login,pw,s):
    with _gate_lock:
        gate=_gates.get(h.server)
        if gate is None:gate=LoginGate();_gates[h.server]=gate
    keys=gate.begin(h.client_address[0],login)
    s.require(keys is not None,429,'Слишком много попыток. Повторите через минуту')
    failed=False
    try:
        account=s.row(c,'SELECT * FROM users WHERE login=? AND active=1',(login,))
        # Do equivalent PBKDF2 work for an unknown account, without using a real password.
        dummy='0'*32+':'+'0'*64
        valid=s.check_password(pw,account['password'] if account else dummy)
        failed=not (account and valid)
        s.require(not failed,401,'Неверный логин или пароль')
        return account
    finally:gate.finish(keys,failed)

def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS employee_mfa(user_id INTEGER PRIMARY KEY REFERENCES users(id), secret TEXT NOT NULL DEFAULT '', pending TEXT NOT NULL DEFAULT '', pending_until INTEGER NOT NULL DEFAULT 0, last_step INTEGER NOT NULL DEFAULT -1, failures INTEGER NOT NULL DEFAULT 0, locked_until INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS employee_recovery(user_id INTEGER NOT NULL REFERENCES users(id), digest TEXT NOT NULL, PRIMARY KEY(user_id,digest));
    ''')


def totp(secret, step):
    key=base64.b32decode(secret,casefold=True)
    mac=hmac.new(key,struct.pack('>Q',step),hashlib.sha1).digest()
    offset=mac[-1]&15
    return f'{(struct.unpack(">I",mac[offset:offset+4])[0]&0x7fffffff)%1000000:06d}'


def match_step(secret,code,last=-1,at=None):
    if not isinstance(code,str) or not re.fullmatch(r'[0-9]{6}',code):return None
    step=int(time.time() if at is None else at)//30
    for n in (step,step-1,step+1):
        if n>=0 and n>last and hmac.compare_digest(totp(secret,n),code):return n
    return None


def get(c,uid,s):
    return s.row(c,'SELECT * FROM employee_mfa WHERE user_id=?',(uid,))


def rec_digest(code):return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def check_factor(c,uid,code,s,allow_recovery=True):
    m=get(c,uid,s)
    if not m or not m['secret']:return
    now=int(time.time())
    s.require(m['locked_until']<=now,429,'Слишком много попыток. Повторите через 5 минут')
    step=match_step(m['secret'],code,m['last_step'])
    rec=False
    if allow_recovery and isinstance(code,str) and re.fullmatch(r'[A-Fa-f0-9]{24}',code.strip()):
        rec=bool(c.execute('DELETE FROM employee_recovery WHERE user_id=? AND digest=?',(uid,rec_digest(code))).rowcount)
    if step is None and not rec:
        count=m['failures']+1 if not m['locked_until'] else 1
        c.execute('UPDATE employee_mfa SET failures=?,locked_until=? WHERE user_id=?',(count,now+300 if count>=5 else 0,uid))
        s.audit(c,uid,'mfa_failed','user',uid,{});c.commit();raise s.APIError(401,'Введите действующий код 2FA или резервный код')
    c.execute('UPDATE employee_mfa SET last_step=?,failures=0,locked_until=0 WHERE user_id=?',(step if step is not None else m['last_step'],uid))


def check_login(c,u,d,s):
    # Serialized recheck avoids race with password or MFA changes and code reuse.
    c.execute('BEGIN IMMEDIATE')
    current=s.row(c,'SELECT * FROM users WHERE id=? AND active=1',(u['id'],))
    s.require(current and current['password']==u['password'],401,'Повторите вход')
    check_factor(c,u['id'],d.get('otp',''),s)
    return current


def dispatch(h,c,u,path,method,p,s):
    if path not in ('/api/v1/security/mfa','/api/v1/security/sessions','/api/v1/security/admin','/api/v1/security/password'):return False
    uid=u['id']; token=hashlib.sha256(h.token().encode()).hexdigest()
    if path.endswith('/password'):
        s.require(method=='POST',405,'Метод не поддерживается')
        d=h.body(); old=d.get('password'); new=d.get('new_password')
        s.require(isinstance(old,str) and 0<len(old)<=250,400,'Укажите текущий пароль')
        s.require(isinstance(new,str) and 12<=len(new)<=250,400,'Новый пароль: 12–250 символов')
        s.require(old!=new,400,'Новый пароль должен отличаться от текущего')
        c.execute('BEGIN IMMEDIATE')
        account=s.row(c,'SELECT * FROM users WHERE id=? AND active=1',(uid,))
        s.require(account and s.row(c,'SELECT token FROM sessions WHERE token=? AND user_id=? AND expires>?',(token,uid,s.now())),401,'Войдите снова')
        s.require(s.check_password(old,account['password']),401,'Неверный пароль')
        check_factor(c,uid,d.get('otp',''),s)
        c.execute('UPDATE users SET password=? WHERE id=?',(s.password_hash(new),uid))
        # Invalidate every session and any unfinished MFA enrolment after rotation.
        c.execute('DELETE FROM sessions WHERE user_id=?',(uid,))
        c.execute("UPDATE employee_mfa SET pending='',pending_until=0 WHERE user_id=?",(uid,))
        s.audit(c,uid,'password_changed','user',uid,{})
        c.commit()
        h.send(200,{'ok':True},cookie='saures_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0');return True
    if path.endswith('/mfa'):
        m=get(c,uid,s)
        if method=='GET':
            h.send(200,{'enabled':bool(m and m['secret']),'recovery_remaining':c.execute('SELECT count(*) FROM employee_recovery WHERE user_id=?',(uid,)).fetchone()[0]});return True
        s.require(method=='POST',405,'Метод не поддерживается');d=h.body();action=d.get('action');pw=d.get('password','');s.require(isinstance(pw,str) and len(pw)<=250,400,'Некорректный пароль')
        c.execute('BEGIN IMMEDIATE');account=s.row(c,'SELECT * FROM users WHERE id=? AND active=1',(uid,));s.require(account and s.check_password(pw,account['password']),401,'Неверный пароль')
        s.require(s.row(c,'SELECT token FROM sessions WHERE token=? AND expires>?',(token,s.now())),401,'Войдите снова')
        m=get(c,uid,s);now=int(time.time())
        if action=='begin':
            s.require(not m or not m['secret'],409,'2FA уже подключена');secret=base64.b32encode(secrets.token_bytes(20)).decode();c.execute('INSERT INTO employee_mfa(user_id,pending,pending_until) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET pending=excluded.pending,pending_until=excluded.pending_until',(uid,secret,now+600));c.commit();h.send(200,{'secret':secret,'uri':'otpauth://totp/'+quote('SAURES CRM:'+account['login'],safe='')+'?secret='+secret+'&issuer=SAURES%20CRM&algorithm=SHA1&digits=6&period=30'});return True
        if action=='confirm':
            s.require(m and not m['secret'] and m['pending'] and m['pending_until']>now,409,'Начните настройку заново')
            step=match_step(m['pending'],d.get('otp'))
            if step is None:
                c.execute("UPDATE employee_mfa SET pending='',pending_until=0 WHERE user_id=?",(uid,));c.commit();raise s.APIError(400,'Неверный код; начните настройку заново')
            codes=[secrets.token_hex(12).upper() for _ in range(8)]
            c.execute("UPDATE employee_mfa SET secret=pending,pending='',pending_until=0,last_step=?,failures=0,locked_until=0 WHERE user_id=?",(step,uid));c.execute('DELETE FROM employee_recovery WHERE user_id=?',(uid,));c.executemany('INSERT INTO employee_recovery VALUES(?,?)',[(uid,rec_digest(x)) for x in codes]);result={'enabled':True,'recovery_codes':codes}
        elif action=='disable':
            s.require(m and m['secret'],409,'2FA не подключена');check_factor(c,uid,d.get('otp'),s);c.execute('DELETE FROM employee_mfa WHERE user_id=?',(uid,));c.execute('DELETE FROM employee_recovery WHERE user_id=?',(uid,));result={'enabled':False}
        else:raise s.APIError(400,'Неизвестная операция')
        c.execute('DELETE FROM sessions WHERE user_id=? AND token<>?',(uid,token));s.audit(c,uid,'mfa_'+action,'user',uid,{});c.commit();h.send(200,result);return True
    if path.endswith('/admin'):
        s.require(u['role']=='admin',403,'Только администратор')
        if method=='GET':
            h.send(200,s.rows(c,"SELECT u.id,u.name,u.login,u.active,CASE WHEN COALESCE(m.secret,'')<>'' THEN 1 ELSE 0 END AS mfa_enabled,(SELECT count(*) FROM sessions x WHERE x.user_id=u.id AND x.expires>?) AS session_count FROM users u LEFT JOIN employee_mfa m ON m.user_id=u.id ORDER BY u.id",(s.now(),)));return True
        s.require(method=='POST',405,'Метод не поддерживается');d=h.body();target=s.integer(d.get('user_id'));s.require(s.row(c,'SELECT id FROM users WHERE id=?',(target,)),404,'Пользователь не найден');s.require(target!=uid,400,'Для себя используйте список сессий');c.execute('DELETE FROM sessions WHERE user_id=?',(target,));s.audit(c,uid,'revoke_user_sessions','user',target,{});c.commit();h.send(200,{'ok':True});return True
    if method=='GET':
        data=s.rows(c,'SELECT token,expires FROM sessions WHERE user_id=? AND expires>? ORDER BY expires DESC',(uid,s.now()));h.send(200,[{'id':r['token'],'expires':r['expires'],'current':r['token']==token} for r in data]);return True
    s.require(method=='POST',405,'Метод не поддерживается');d=h.body();action=d.get('action')
    if action=='revoke_others':c.execute('DELETE FROM sessions WHERE user_id=? AND token<>?',(uid,token))
    elif action=='revoke':
        target=d.get('id');s.require(isinstance(target,str) and re.fullmatch('[0-9a-f]{64}',target) and target!=token,400,'Некорректная сессия');s.require(c.execute('DELETE FROM sessions WHERE user_id=? AND token=?',(uid,target)).rowcount,404,'Сессия не найдена')
    else:raise s.APIError(400,'Неизвестная операция')
    s.audit(c,uid,'revoke_sessions','user',uid,{});c.commit();h.send(200,{'ok':True});return True

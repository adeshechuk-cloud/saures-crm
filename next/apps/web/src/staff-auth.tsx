import React, { useEffect, useState, type FormEvent } from 'react';
import { Brand } from './ui';

type RequestFn = <T>(path: string, token?: string, method?: string, body?: unknown, signal?: AbortSignal) => Promise<T>;
type Staff = { id: string; name: string; role: 'admin' | 'manager' | 'viewer' };
export type Session = { token: string; user: Staff };
type Challenge = { challenge: string; expires_at: string };
type LoginChallenge = Challenge & { enrollment_required?: boolean; secret?: string };

export function useSyntheticAuth(request: RequestFn) {
  const [enabled, setEnabled] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    request<{syntheticAuth?: boolean}>('auth/capabilities', undefined, 'GET', undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setEnabled(result.syntheticAuth === true); })
      .catch(() => { if (!controller.signal.aborted) setEnabled(false); });
    return () => controller.abort();
  }, [request]);
  return enabled;
}

function isSession(result: Session | Challenge): result is Session {
  return 'token' in result && typeof result.token === 'string' && result.token.length > 0
    && typeof result.user?.id === 'string' && typeof result.user.name === 'string'
    && ['admin', 'manager', 'viewer'].includes(result.user.role);
}

function useSubmission() {
  const [notice, setNotice] = useState({ busy: false, error: '' });
  async function submit(event: FormEvent<HTMLFormElement>, work: (inputs: FormData) => Promise<void>) {
    event.preventDefault();
    if (notice.busy) return;
    const form = event.currentTarget;
    const inputs = new FormData(form);
    setNotice({ busy: true, error: '' });
    try {
      await work(inputs);
      setNotice({ busy: false, error: '' });
    } catch (error) {
      setNotice({ busy: false, error: error instanceof Error ? error.message : 'Операция недоступна.' });
    } finally {
      form.reset();
    }
  }
  return { ...notice, submit, clear: () => setNotice({ busy: false, error: '' }) };
}

function RecoveryCodes({ codes, onDismiss }: { codes: string[]; onDismiss: () => void }) {
  return <>
    <p>Сохраните резервные коды в безопасном месте. Повторно они здесь не отображаются.</p>
    <ul aria-label="Резервные коды">{codes.map(code => <li key={code}><code className="staff-auth-secret">{code}</code></li>)}</ul>
    <button type="button" onClick={onDismiss}>Скрыть резервные коды</button>
  </>;
}

function AuthNotice({ busy, error }: { busy: boolean; error: string }) {
  return <>{busy && <p role="status">Проверка…</p>}{error && <p role="alert">{error}</p>}</>;
}

export function StaffLogin({ request, onLogin }: { request: RequestFn; onLogin: (session: Session) => void }) {
  const enabled = useSyntheticAuth(request);
  const [challenge, setChallenge] = useState<LoginChallenge | null>(null);
  const [firstUse, setFirstUse] = useState<{session: Session; codes: string[]} | null>(null);
  const [mode, setMode] = useState<'login' | 'invite' | 'request' | 'reset'>('login');
  const [message, setMessage] = useState('');
  const [login, setLogin] = useState('');
  const task = useSubmission();
  function navigate(mode: 'login' | 'invite' | 'request' | 'reset') {
    task.clear();
    setMode(mode);
    setMessage('');
    setChallenge(null);
  }
  const heading = challenge?.enrollment_required ? 'Обязательная настройка MFA' : challenge ? 'Подтверждение входа' : {
    login: 'Вход в CRM', invite: 'Активация приглашения', request: 'Восстановление доступа', reset: 'Новый пароль',
  }[mode];

  async function perform(inputs: FormData) {
    setMessage('');
    if (challenge) {
      if (Date.parse(challenge.expires_at) <= Date.now()) {
        setChallenge(null);
        throw new Error('Срок подтверждения истёк. Войдите ещё раз.');
      }
      const result = await request<Session & {recovery_codes?: string[]}>('auth/mfa/verify', undefined, 'POST', {
        challenge: challenge.challenge, code: String(inputs.get('code')).trim(),
      });
      if (!isSession(result)) throw new Error('Вход не подтверждён.');
      if (challenge.enrollment_required) {
        setFirstUse({session: {token: result.token, user: result.user}, codes: recoveryCodes(result)});
      } else onLogin(result);
      setChallenge(null);
      return;
    }
    if (mode === 'login') {
      const result = await request<Session | LoginChallenge>('auth/login', undefined, 'POST', {
        login: inputs.get('login'), password: inputs.get('password'),
      });
      if (isSession(result)) onLogin(result);
      else if ('challenge' in result && result.challenge && Number.isFinite(Date.parse(result.expires_at))) {
        if (result.enrollment_required && !result.secret) throw new Error('Сервер не подтвердил настройку MFA.');
        setChallenge(result);
      } else throw new Error('Вход не подтверждён.');
      return;
    }
    if (!enabled) throw new Error('Операция недоступна.');
    const operation = { invite: 'invite/accept', request: 'reset/request', reset: 'reset/confirm' }[mode];
    const response = await request<{ok?: boolean}>('auth/' + operation, undefined, 'POST',
      mode === 'request' ? { login: inputs.get('login') } : { token: inputs.get('token'), password: inputs.get('password') });
    if (response.ok !== true) throw new Error('Операция не подтверждена.');
    if (mode === 'request') setMessage('Запрос принят. Доставка инструкций в этом профиле отключена.');
    else {
      setMode('login');
      setMessage(mode === 'invite' ? 'Приглашение активировано. Войдите в CRM.' : 'Пароль изменён. Войдите в CRM.');
    }
  }

  if (firstUse) return <main><header><Brand/></header><section className="editor">
    <h1>Резервные коды</h1>
    <RecoveryCodes codes={firstUse.codes} onDismiss={() => {
      const {session} = firstUse;
      setFirstUse(null);
      onLogin(session);
    }}/>
  </section></main>;

  return <main><header><Brand/></header><aside>Пилот. Только синтетические данные.</aside>
    <form key={challenge ? 'challenge' : mode} className="editor" onSubmit={event => void task.submit(event, perform)}>
      <h1>{heading}</h1>
      <fieldset className="staff-auth-fields" disabled={task.busy}>
        {challenge ? <>
          {challenge.enrollment_required
            ? <p>Ключ для приложения-аутентификатора <code className="staff-auth-secret">{challenge.secret}</code></p>
            : <p>Введите код из приложения-аутентификатора или одноразовый резервный код.</p>}
          <label>Код подтверждения<input name="code" autoComplete="one-time-code" spellCheck={false} maxLength={128} required/></label>
        </> : <>
          {(mode === 'login' || mode === 'request') && <label>Логин<input name="login" autoComplete="username" value={login} onChange={event => setLogin(event.target.value)} required/></label>}
          {(mode === 'invite' || mode === 'reset') && <label>Одноразовый токен<input name="token" type="password" autoComplete="off" required/></label>}
          {mode !== 'request' && <label>{mode === 'login' ? 'Пароль' : 'Новый пароль'}
            <input name="password" type="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} required/>
          </label>}
        </>}
        <button className="primary">{challenge ? 'Подтвердить вход' : {
          login: 'Войти', invite: 'Активировать', request: 'Запросить инструкцию', reset: 'Сохранить пароль',
        }[mode]}</button>
        {(challenge || mode !== 'login') && <button type="button" onClick={() => navigate('login')}>Назад ко входу</button>}
      </fieldset>
      <AuthNotice {...task}/>
      {message && <p role="status">{message}</p>}
    </form>
    {enabled && !challenge && mode === 'login' && <nav aria-label="Доступ к CRM">
      <button disabled={task.busy} onClick={() => navigate('invite')}>Активировать приглашение</button>
      <button disabled={task.busy} onClick={() => navigate('request')}>Восстановить доступ</button>
      <button disabled={task.busy} onClick={() => navigate('reset')}>У меня есть токен восстановления</button>
    </nav>}
  </main>;
}

export function StaffSecurity({ request, session }: { request: RequestFn; session: Session }) {
  const enabled = useSyntheticAuth(request);
  const {user, token} = session;
  return <>
    <section className="editor" aria-label="Профиль сотрудника">
      <h2>Профиль сотрудника</h2>
      <dl><dt>Имя</dt><dd>{user.name}</dd><dt>ID сотрудника</dt><dd>{user.id}</dd>
        <dt>Роль</dt><dd>{{admin: 'Администратор', manager: 'Менеджер', viewer: 'Наблюдатель'}[user.role]}</dd>
      </dl>
    </section>
    {enabled && <StaffMfa request={request} token={token}/>}
    {enabled && user.role === 'admin' && <StaffInvitation request={request} token={token}/>}
  </>;
}

function StaffInvitation({ request, token }: { request: RequestFn; token: string }) {
  const [invitation, setInvitation] = useState<{token: string; expires_at: string} | null>(null);
  const task = useSubmission();
  return <section className="editor" aria-label="Приглашение сотрудника">
    <h2>Приглашение сотрудника</h2>
    {invitation ? <>
      <p>Одноразовый токен для синтетической активации <code className="staff-auth-secret">{invitation.token}</code></p>
      <button onClick={() => setInvitation(null)}>Скрыть токен</button>
    </> : <form onSubmit={event => void task.submit(event, async fields => {
      const result = await request<{token: string; expires_at: string}>('auth/invitations', token, 'POST', {
        user_id: fields.get('user_id'), login: fields.get('login'),
      });
      if (!result.token) throw new Error('Приглашение не подтверждено.');
      setInvitation(result);
    })}>
      <fieldset className="staff-auth-fields" disabled={task.busy}>
        <label>ID сотрудника для приглашения<input name="user_id" inputMode="numeric" pattern="[1-9][0-9]*" required/></label>
        <label>Логин приглашения<input name="login" autoComplete="off" required/></label>
        <button>Создать приглашение</button>
      </fieldset>
    </form>}
    <AuthNotice {...task}/>
  </section>;
}

function recoveryCodes(response: {recovery_codes?: string[]}) {
  const codes = response.recovery_codes;
  if (!Array.isArray(codes) || !codes.length || codes.some(code => typeof code !== 'string' || !code)) {
    throw new Error('Сервер не подтвердил выдачу резервных кодов.');
  }
  return codes;
}

function StaffMfa({ request, token }: { request: RequestFn; token: string }) {
  const [setup, setSetup] = useState<(Challenge & {secret: string}) | null>(null);
  const [codes, setCodes] = useState<string[]>([]);
  const [replaceCodes, setReplaceCodes] = useState(false);
  const task = useSubmission();
  return <section className="editor"><h2>Двухфакторная защита</h2>
    {setup && <p>Ключ для приложения-аутентификатора <code className="staff-auth-secret">{setup.secret}</code></p>}
    {codes.length > 0 ? <RecoveryCodes codes={codes} onDismiss={() => setCodes([])}/> : <form onSubmit={event => void task.submit(event, async fields => {
      if (setup) {
        const result = await request<{recovery_codes: string[]}>('auth/mfa/enroll', token, 'POST', {
          challenge: setup.challenge, code: String(fields.get('code')).trim(),
        });
        setCodes(recoveryCodes(result));
        setSetup(null);
      } else if (replaceCodes) {
        const result = await request<{recovery_codes: string[]}>('auth/mfa/recovery-codes', token, 'POST', {
          password: fields.get('password'), code: String(fields.get('code')).trim(),
        });
        setCodes(recoveryCodes(result));
      } else {
        const result = await request<Challenge & {secret: string}>('auth/mfa/setup', token, 'POST', {password: fields.get('password')});
        if (!result.challenge || !result.secret) throw new Error('Сервер не подтвердил настройку MFA.');
        setSetup(result);
      }
    })}>
      <fieldset className="staff-auth-fields" disabled={task.busy}>
        {!setup && <label>Текущий пароль для MFA<input name="password" type="password" autoComplete="current-password" required/></label>}
        {(setup || replaceCodes) && <label>{setup ? 'Код настройки' : 'Код MFA'}
          <input name="code" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" required/>
        </label>}
        <button>{setup ? 'Включить MFA' : replaceCodes ? 'Перевыпустить коды' : 'Настроить MFA'}</button>
        {setup ? <button type="button" onClick={() => { task.clear(); setSetup(null); }}>Отменить настройку</button>
          : <button type="button" onClick={() => { task.clear(); setReplaceCodes(!replaceCodes); }}>
            {replaceCodes ? 'К настройке MFA' : 'К перевыпуску кодов'}
          </button>}
      </fieldset>
    </form>}
    <AuthNotice {...task}/>
  </section>;
}

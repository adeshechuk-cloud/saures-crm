type DemoEnv=Readonly<Record<string,string|undefined>>;
/** Two exact, matching synthetic contours. Never infer a DB port from the URL. */
export function managedR32(env:DemoEnv=process.env){
 if(env.SAURES_MANAGED_R32===undefined||env.SAURES_MANAGED_R32==='0'){
  if(env.SAURES_PILOT_PORT==='8792')throw Error('Explicit R32 managed mode required');return false;
 }
 if(env.SAURES_MANAGED_R32!=='1'||env.SAURES_PILOT_DEMO!=='1'||env.SAURES_PILOT_PORT!=='8792'||(env.SAURES_SYNTHETIC_OUTBOX!==undefined&&env.SAURES_SYNTHETIC_OUTBOX!=='0'))throw Error('Invalid R32 managed mode');
 return true;
}
export function demoDatabasePort(env:DemoEnv=process.env){return managedR32(env)?55433:55432}
export function demoApiPort(env:DemoEnv=process.env){return managedR32(env)?8792:env.SAURES_PILOT_PORT==='8791'&&env.SAURES_SYNTHETIC_OUTBOX==='1'?8791:8790}
/** Explicit local synthetic database only. Never accepts production hosts or additional connection options. */
export function demoDatabaseUrl(raw:unknown){
 if(typeof raw!=='string')throw Error('Dedicated demo database required');const u=new URL(raw);
 const q=[...u.searchParams.entries()];
 if(!['postgresql:','postgres:'].includes(u.protocol)||u.hostname!=='127.0.0.1'||u.port!==String(demoDatabasePort())||u.pathname!=='/saures_demo'||u.username!=='saures_demo'||!u.password||u.hash||q.length!==1||q[0][0]!=='schema'||q[0][1]!=='saures_pilot'||/[\x00\r\n]/.test(decodeURIComponent(u.password)))throw Error('Dedicated local synthetic database required');
 return true;
}

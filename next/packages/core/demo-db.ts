/** Explicit local synthetic database only. Never accepts production hosts or additional connection options. */
export function demoDatabaseUrl(raw:unknown){
 if(typeof raw!=='string')throw Error('Dedicated demo database required');const u=new URL(raw);
 const q=[...u.searchParams.entries()];
 if(!['postgresql:','postgres:'].includes(u.protocol)||u.hostname!=='127.0.0.1'||u.port!=='55432'||u.pathname!=='/saures_demo'||u.username!=='saures_demo'||!u.password||u.hash||q.length!==1||q[0][0]!=='schema'||q[0][1]!=='saures_pilot'||/[\x00\r\n]/.test(decodeURIComponent(u.password)))throw Error('Dedicated local synthetic database required');
 return true;
}

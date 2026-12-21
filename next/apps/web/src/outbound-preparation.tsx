import React,{useState} from 'react';

export type ReviewReason='unverified_outcome'|'duplicate_risk'|'operator_closed';
export type PreparationStatus='awaiting_provider'|'claimed'|'unknown'|'simulated_accepted'|'simulated_rejected';
export type UnknownReview={decision:'closed_without_resend';reason:ReviewReason;reviewed_at:string};
export type SendPreparation={status:PreparationStatus;request_id:string;draft_revision:string;prepared_at:string;draft_current:boolean;network:false;simulation:true;review?:UnknownReview|null};

const reasons:Record<ReviewReason,string>={unverified_outcome:'Невозможно подтвердить результат',duplicate_risk:'Риск дублирования',operator_closed:'Решение оператора'};
export function positiveRevision(v:unknown):v is string{return typeof v==='string'&&/^[1-9]\d{0,18}$/.test(v)&&BigInt(v)<=9223372036854775807n}
function isoDate(v:unknown):v is string{if(typeof v!=='string')return false;try{return new Date(v).toISOString()===v}catch{return false}}
export function isReviewReason(v:unknown):v is ReviewReason{return typeof v==='string'&&Object.prototype.hasOwnProperty.call(reasons,v)}
function isReview(v:unknown):v is UnknownReview{if(!v||typeof v!=='object'||Array.isArray(v))return false;const r=v as Record<string,unknown>;return r.decision==='closed_without_resend'&&isReviewReason(r.reason)&&isoDate(r.reviewed_at)}
export function readPreparation(v:unknown,channel:'mail'|'bot'):SendPreparation|null{
 if(!v||typeof v!=='object'||Array.isArray(v))return null;
 const p=v as Record<string,unknown>,requestId=channel==='mail'?/^DEMO-SMTP-[0-9a-f]{64}$/:/^DEMO-BOT-[0-9a-f]{64}$/;
 if(!['awaiting_provider','claimed','unknown','simulated_accepted','simulated_rejected'].includes(p.status as string)||typeof p.request_id!=='string'||!requestId.test(p.request_id)||!positiveRevision(p.draft_revision)||!isoDate(p.prepared_at)||typeof p.draft_current!=='boolean'||p.network!==false||p.simulation!==true)return null;
 // Missing review means an older server. Its status remains visible, but closing is unavailable.
 if(p.review!==undefined&&p.review!==null&&(!isReview(p.review)||p.status!=='unknown'))return null;
 return p as SendPreparation;
}
export function readClosedPreparation(v:unknown,channel:'mail'|'bot',before:SendPreparation,reason:ReviewReason):SendPreparation|null{
 const p=readPreparation(v,channel);
 return p&&p.status==='unknown'&&p.request_id===before.request_id&&p.draft_revision===before.draft_revision&&p.prepared_at===before.prepared_at&&p.review?.reason===reason?p:null;
}
const labels:Record<PreparationStatus,string>={awaiting_provider:'Локальная заявка создана; подключение провайдера ожидается.',claimed:'Заявка закреплена в синтетическом контуре; результат не подтверждён.',unknown:'Результат неопределён. Автоматический повтор запрещён.',simulated_accepted:'Синтетическая проверка принятия завершена. Реальной отправки не было.',simulated_rejected:'Синтетическая проверка отклонения завершена. Реальной отправки не было.'};
export const closedUnknownLabel='Неопределённая заявка закрыта без повторной отправки. Доставка не подтверждена.';
export function PreparationSummary({preparation}:{preparation:SendPreparation}){
 return <><p role="status">{preparation.review?closedUnknownLabel:labels[preparation.status]}</p><p>Редакция черновика: {preparation.draft_revision} · {preparation.prepared_at}</p>{preparation.review&&<p>Причина: {reasons[preparation.review.reason]} · Закрыто (UTC): {preparation.review.reviewed_at}</p>}</>;
}
export function UnknownReviewControls({preparation,disabled,onClose}:{preparation:SendPreparation;disabled:boolean;onClose:(reason:ReviewReason)=>void}){
 const[reason,setReason]=useState<ReviewReason|''>('');
 if(preparation.status!=='unknown'||preparation.review!==null)return null;
 return <div aria-label="Ручное закрытие неопределённой заявки"><p>Можно закрыть только эту заявку. Повторной отправки не будет; доставка останется неподтверждённой.</p><label>Причина закрытия<select value={reason} disabled={disabled} onChange={e=>setReason(isReviewReason(e.target.value)?e.target.value:'')}><option value="">Выберите причину</option>{Object.entries(reasons).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select></label><button type="button" disabled={disabled||!reason} onClick={()=>{if(!disabled&&isReviewReason(reason)&&window.confirm('Закрыть неопределённую заявку без повторной отправки? Это не подтверждает доставку.'))onClose(reason)}}>Закрыть без повторной отправки</button></div>;
}

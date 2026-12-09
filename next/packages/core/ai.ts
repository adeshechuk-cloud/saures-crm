import {createHash} from 'node:crypto';
import {callProposal,callScope,choice,id,obj,txt} from './index';
export const channels=['call','mail','messenger'] as const;
export type Channel=typeof channels[number];
export const kinds=['Лид','Сделка','Поддержка','Монтаж','Комментарий','Пропущенный'] as const;
export const sourceHash=(text:string,context:string)=>createHash('sha256').update(JSON.stringify([text,context])).digest('hex');
export const aiScope=callScope;
export function sourceInput(v:unknown){const x=obj(v,['channel','source_id','candidate']);return {channel:choice(x.channel,channels) as Channel,source_id:id(x.source_id),candidate:x.candidate};}
export function validateCandidate(text:string,raw:unknown){
 if(!text.trim()||text.length>31000)throw Error('Нет пригодного текста или превышен лимит');
 const x=obj(raw,['kind','summary','next_action','facts','draft']);
 if(!Array.isArray(x.facts)||x.facts.length<1||x.facts.length>12)throw Error('Укажите 1–12 цитат');
 const facts=x.facts.map(v=>{const f=obj(v,['label','quote']);const quote=txt(f.quote,1000);if(!text.includes(quote))throw Error('Цитата отсутствует в источнике');return {label:choice(f.label,['потребность','оборудование','срок','количество','стоимость','договорённость','прочее']),quote};});
 return {kind:choice(x.kind,kinds),summary:txt(x.summary,2000),next_action:txt(x.next_action,250),facts,draft:txt(x.draft,5000,false),needs_review:true};
}
export function ruleCandidate(text:string,outcome:string,today:string){
 const p=callProposal(text,outcome,today);const excerpt=text.trim().slice(0,800);
 const facts=[{label:'прочее',quote:excerpt}];
 for(const quote of new Set(text.match(/\b(?:R[0-8]|N1)\b|Водомерка/gi)??[])){if(facts.length>=12)break;facts.push({label:'оборудование',quote});}
 return validateCandidate(text,{kind:p.kind,summary:excerpt,next_action:p.next_action,facts,draft:p.message});
}
export function reviewInput(v:unknown){const x=obj(v,['decision','source_hash']);const hash=txt(x.source_hash,64);if(!/^[a-f0-9]{64}$/.test(hash))throw Error('Неверный хеш');return {decision:choice(x.decision,['approved','rejected']),source_hash:hash};}
export function reviewDecision(old:{status:string;source_hash:string},input:ReturnType<typeof reviewInput>,currentHash:string){if(old.source_hash!==input.source_hash||old.source_hash!==currentHash)return 'stale';if(old.status===input.decision)return 'duplicate';return old.status==='pending'?'apply':'conflict';}

import {txt} from './index';
export type KnowledgeDoc={id:bigint;title:string;category:string;body:string;published:bigint;updated:string};
export function queryTokens(raw:unknown){const q=txt(raw,250);const tokens=[...new Set(q.toLocaleLowerCase('ru').match(/[\p{L}\p{N}]+/gu)??[])].filter(x=>x.length>=2&&x.length<=40);if(!tokens.length||tokens.length>12)throw Error('Введите от 1 до 12 ключевых слов');return tokens;}
export function knowledgeEvidence(docs:KnowledgeDoc[],tokens:string[]){
 const out=[];for(const doc of docs){if(doc.published!==1n)continue;const title=doc.title.toLocaleLowerCase('ru'),body=doc.body.toLocaleLowerCase('ru'),category=doc.category.toLocaleLowerCase('ru');
 const score=tokens.reduce((s,t)=>s+(title.includes(t)?4:0)+(category.includes(t)?2:0)+(body.includes(t)?1:0),0);if(!score)continue;
 const index=Math.min(...tokens.map(t=>body.indexOf(t)).filter(i=>i>=0));const start=Number.isFinite(index)?Math.max(0,index-120):0;
 out.push({id:String(doc.id),title:doc.title,category:doc.category,quote:doc.body.slice(start,start+600),updated:doc.updated,score});
 }
 return out.sort((a,b)=>b.score-a.score||(BigInt(a.id)>BigInt(b.id)?-1:BigInt(a.id)<BigInt(b.id)?1:0)).slice(0,10);
}

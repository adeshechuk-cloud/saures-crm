export type SalesRow=Record<string,string|null>;
export type DealLink={leadId:string;clientId:string;ownerId:string};
export const salesId=(v:unknown):v is string=>typeof v==='string'&&/^[1-9][0-9]{0,17}$/.test(v);
const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
export function validLead(v:unknown,expectedId:string):v is SalesRow{
 return salesId(expectedId)&&record(v)&&v.id===expectedId&&typeof v.title==='string'&&typeof v.status==='string';
}
export function dealLink(lead:SalesRow):DealLink|null{
 return salesId(lead.id)&&salesId(lead.client_id)&&salesId(lead.owner_id)?{leadId:lead.id,clientId:lead.client_id,ownerId:lead.owner_id}:null;
}
export function validDeal(v:unknown,expectedId:string,link?:DealLink|null):v is SalesRow{
 return salesId(expectedId)&&record(v)&&v.id===expectedId&&typeof v.title==='string'&&typeof v.stage==='string'&&(!link||(v.lead_id===link.leadId&&v.client_id===link.clientId&&v.owner_id===link.ownerId));
}
export function convertedDealId(ack:unknown,link:DealLink):string|null{
 return record(ack)&&salesId(ack.id)&&validDeal(ack,ack.id,link)?ack.id:null;
}
export function existingDealId(lead:SalesRow):string|null{
 return lead.status==='Конвертирован'&&dealLink(lead)&&salesId(lead.converted_deal_id)?lead.converted_deal_id:null;
}
export function salesListQuery(page:number,pipeline:string,q:string,axis:'status'|'stage',value:string):string{
 const params=new URLSearchParams({page:String(page)});if(pipeline)params.set('pipeline',pipeline);if(q.trim())params.set('q',q.trim());if(value)params.set(axis,value);return params.toString();
}

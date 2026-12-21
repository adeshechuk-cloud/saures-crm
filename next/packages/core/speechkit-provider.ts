import {createHash} from 'node:crypto';
import {parseBoundedProviderJson} from './provider-inbound';

/** Local, pure request/response plans only. Never performs I/O or reads credentials. */
const RECOGNIZE='https://stt.api.cloud.yandex.net/stt/v3/recognizeFileAsync';
const OPERATION='https://operation.api.cloud.yandex.net/operations/';
const RESULT='https://stt.api.cloud.yandex.net/stt/v3/getRecognition';
const MAX_AUDIO=15*1024*1024,MAX_STREAM=1024*1024,MAX_FRAMES=256,MAX_CHUNKS=1024,MAX_TEXT=30000;
type AudioInput={mime:string;sha256:string;byteLength:number;durationSeconds:number;content:Uint8Array};
type OperationState={status:'pending'|'succeeded'|'failed';operationId:string}|{status:'UNKNOWN';operationId:string|null;retrySafe:false};
const unknown=(operationId:string|null=null):OperationState=>({status:'UNKNOWN',operationId,retrySafe:false});
const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&(Object.getPrototypeOf(v)===Object.prototype||Object.getPrototypeOf(v)===null);
const opId=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(v);
const fail=():never=>{throw new Error('Invalid or unsupported SpeechKit contract');};

export function recognitionRequest(input:AudioInput){
 if(!input||!(input.content instanceof Uint8Array)||!Number.isSafeInteger(input.byteLength)||input.byteLength<1||input.byteLength>MAX_AUDIO||input.byteLength!==input.content.byteLength||!Number.isSafeInteger(input.durationSeconds)||input.durationSeconds<1||input.durationSeconds>1800||typeof input.sha256!=='string'||!/^[a-f0-9]{64}$/.test(input.sha256))return fail();
 const bytes=Buffer.from(input.content);
 if(createHash('sha256').update(bytes).digest('hex')!==input.sha256)return fail();
 // Signature check only, not a decoder/codec guarantee. No alternate URI or format override.
 const wav=input.mime==='audio/wav'&&bytes.length>=12&&bytes.toString('ascii',0,4)==='RIFF'&&bytes.toString('ascii',8,12)==='WAVE';
 const mp3=input.mime==='audio/mpeg'&&bytes.length>=4&&(bytes.toString('ascii',0,3)==='ID3'||(bytes[0]===0xff&&(bytes[1]&0xe0)===0xe0));
 if(!wav&&!mp3)return fail();
 return {method:'POST' as const,url:RECOGNIZE,body:{content:bytes.toString('base64'),recognitionModel:{model:'general',audioFormat:{containerAudio:{containerAudioType:wav?'WAV':'MP3'}},languageRestriction:{restrictionType:'WHITELIST',languageCode:['ru-RU']}}}};
}

export function operationRequest(operationId:string){if(!opId(operationId))return fail();return {method:'GET' as const,url:OPERATION+encodeURIComponent(operationId)};}
export function resultRequest(operationId:string){if(!opId(operationId))return fail();return {method:'GET' as const,url:RESULT+'?operationId='+encodeURIComponent(operationId)};}

// Only an actual, matching Operation ID is eligible for subsequent reconciliation.
// No response, non-2xx, malformed/contradictory status: UNKNOWN, never auto-retry a POST.
// Future wire caller must first use the bounded strict JSON parser for the Operation body.
export function operationState(httpStatus:number|null,body:unknown,expectedId?:string):OperationState{
 if(expectedId!==undefined&&!opId(expectedId))return unknown();
 if(typeof httpStatus!=='number'||!Number.isInteger(httpStatus)||httpStatus<200||httpStatus>=300||!record(body)||!opId(body.id))return unknown(expectedId??null);
 const operationId=body.id;
 if(expectedId!==undefined&&operationId!==expectedId)return unknown(expectedId);
 const hasError=body.error!==undefined&&body.error!==null,hasResponse=body.response!==undefined&&body.response!==null;
 if(body.done===true){
  if(hasError&&record(body.error)&&Object.keys(body.error).length>0&&!hasResponse)return {status:'failed',operationId};
  if(!hasError&&hasResponse&&record(body.response))return {status:'succeeded',operationId};
  return unknown(operationId);
 }
 if((body.done===undefined||body.done===false)&&!hasError&&!hasResponse)return {status:'pending',operationId};
 return unknown(operationId);
}

type Segment={index:number;channelTag:string|null;text:string};
type Slot={index:number;channel:string|null;order:number;final:string|null;refined:string|null};
const indexOf=(raw:unknown):number=>{
 const n=typeof raw==='string'&&/^(0|[1-9][0-9]{0,8})$/.test(raw)?Number(raw):raw;
 if(typeof n!=='number'||!Number.isSafeInteger(n)||n<0||n>999999999)return fail();return n;
};
function uniqueIndex(values:unknown[]){const indices=values.filter(v=>v!==undefined).map(indexOf);if(!indices.length||indices.some(v=>v!==indices[0]))return fail();return indices[0];}
function uniqueChannel(values:unknown[]){
 const channels=values.filter(v=>v!==undefined).map(v=>{if(typeof v!=='string'||!/^[A-Za-z0-9_-]{1,32}$/.test(v))return fail();return v;});
 if(channels.some(v=>v!==channels[0]))return fail();return channels[0]??null;
}
function alternativesText(value:unknown){
 if(!record(value)||!Array.isArray(value.alternatives)||!value.alternatives.length||value.alternatives.length>32||!record(value.alternatives[0]))return fail();
 const text=value.alternatives[0].text;
 if(typeof text!=='string'||text.length>MAX_TEXT||!text.trim()||/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(text))return fail();return text.trim();
}

/** Bounded JSON-message stream. Supports whitespace-separated/concatenated objects,
 * including split UTF-8 bytes and multiline objects. Rejects arrays/truncated/framed errors. */
function* frames(chunks:Iterable<Uint8Array>):Generator<Record<string,unknown>>{
 let bytes=0,count=0,input='';const decoder=new TextDecoder('utf-8',{fatal:true});
 try{for(const chunk of chunks){if(++count>MAX_CHUNKS||!(chunk instanceof Uint8Array)||chunk.byteLength>MAX_STREAM-bytes)return fail();bytes+=chunk.byteLength;input+=decoder.decode(chunk,{stream:true});}input+=decoder.decode();}catch{return fail();}
 let start=-1,quoted=false,escaped=false,seen=0;const stack:string[]=[];
 for(let i=0;i<input.length;i++){
  const c=input[i];
  if(start<0){if(/[\t\n\r ]/.test(c))continue;if(c!=='{')return fail();start=i;stack.push(c);continue;}
  if(quoted){if(escaped)escaped=false;else if(c==='\\')escaped=true;else if(c==='"')quoted=false;continue;}
  if(c==='"'){quoted=true;continue;}
  if(c==='{'||c==='['){stack.push(c);if(stack.length>64)return fail();continue;}
  if(c==='}'||c===']'){
   if(stack.pop()!==(c==='}'?'{':'['))return fail();
   if(!stack.length){if(++seen>MAX_FRAMES)return fail();let value:unknown;try{value=parseBoundedProviderJson(input.slice(start,i+1),{preserveNonIntegerLexemes:true});}catch{return fail();}if(!record(value))return fail();yield value;start=-1;}
  }
 }
 if(start!==-1||quoted||stack.length||!seen)return fail();
}

/** Parse only final/refined alternatives. Fail closed on ambiguous/missing index,
 * unmatched refinement, contradictions or any provider error. Never infer speakers. */
export function parseRecognitionStream(chunks:Iterable<Uint8Array>):{segments:Segment[];text:string}{
 const slots=new Map<string,Slot>();let order=0;
 for(const message of frames(chunks)){
  if(message.error!==undefined||!record(message.result))return fail();const r=message.result;
  // The local documented contract does not define status/statusCode payloads.
  // Reject them rather than claim success for an unrecognized provider status.
  if(r.error!==undefined||r.status!==undefined||r.statusCode!==undefined)return fail();
  if(r.final===undefined&&r.finalRefinement===undefined)continue; // partial/metadata only
  if(r.final!==undefined&&r.finalRefinement!==undefined)return fail();
  const refinement=r.finalRefinement!==undefined,v=refinement?r.finalRefinement:r.final;
  if(!record(v))return fail();
  if(r.audioCursors!==undefined&&!record(r.audioCursors))return fail();
  // Refined indices identify the previous final, not the current audio cursor.
  const index=refinement?uniqueIndex([v.finalIndex]):uniqueIndex([v.finalIndex,r.finalIndex,record(r.audioCursors)?r.audioCursors.finalIndex:undefined]);
  const channel=uniqueChannel([v.channelTag,r.channelTag]);const key=JSON.stringify([index,channel]);
  const slot=slots.get(key)??{index,channel,order:order++,final:null,refined:null};
  const text=alternativesText(refinement?v.normalizedText:v),field=refinement?'refined':'final';
  if(slot[field]!==null&&slot[field]!==text)return fail();slot[field]=text;slots.set(key,slot);
 }
 if(!slots.size)return fail();
 const segments=[...slots.values()].sort((a,b)=>a.index-b.index||a.order-b.order).map(s=>{
  if(s.final===null)return fail();return {index:s.index,channelTag:s.channel,text:s.refined??s.final};
 });
 const text=segments.map(s=>s.text).join('\n');if(text.length>MAX_TEXT)return fail();return {segments,text};
}

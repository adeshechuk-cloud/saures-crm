import {createHash} from 'node:crypto';
import {normalizeProviderInbound,parseBoundedProviderJson,type OfflineInput,type ProviderScope} from './provider-inbound';

// R16 readiness docs establish only that history.link is a recording reference.
// This local preflight is synthetic-fixture-only and cannot authorize retrieval.
// The approval must be supplied by a trusted caller, distinct from provider JSON.
export type SyntheticRecordingPolicy=Readonly<{
 mode:'synthetic-fixture';accountId:string;callId:string;payloadHash:string;
 allowedOrigin:string;maxBytes:number;retentionExpiresAtMs:number;nowMs:number;
}>;
const blocked=()=>new Error('WESTCALL_RECORDING_PLAN_BLOCKED');
export function planSyntheticWestcallRecording(scope:ProviderScope,input:OfflineInput,policy:SyntheticRecordingPolicy){
 // Reuse R16 authentication, account/party scope, operation and exact payload validation.
 const event=normalizeProviderInbound(scope,input);
 if(policy?.mode!=='synthetic-fixture'||event.provider!=='westcall'||event.kind!=='call_history'||event.status!=='Success'||
    !/^DEMO-[A-Za-z0-9_-]{1,120}$/.test(event.callId)||event.accountId!==policy.accountId||event.callId!==policy.callId||event.payloadHash!==policy.payloadHash||
    !Number.isSafeInteger(policy.maxBytes)||policy.maxBytes<1||policy.maxBytes>15*1024*1024||!Number.isSafeInteger(policy.nowMs)||policy.nowMs<0||
    !Number.isSafeInteger(policy.retentionExpiresAtMs)||policy.retentionExpiresAtMs<=policy.nowMs)throw blocked();
 const {link}=parseBoundedProviderJson(input.bodyJson);
 if(typeof link!=='string'||link.length>2048||/[\s\u0000-\u001f\u007f\\?#]/.test(link))throw blocked();
 let url:URL;try{url=new URL(link);}catch{throw blocked();}
 // Only reserved fixture hostnames, canonical HTTPS, exact configured origin.
 // Reject credentials, redirects (policy below), and URL tokens. The input link
 // is never returned, stored, logged or opened; the digest is correlation only.
 if(url.protocol!=='https:'||url.href!==link||url.username||url.password||url.search||url.hash||url.port||
    !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*\.(?:test|invalid)$/.test(url.hostname)||
    url.origin!==policy.allowedOrigin||url.pathname==='/'||url.pathname.includes('%'))throw blocked();
 return Object.freeze({status:'BLOCKED_EXTERNAL' as const,mode:'synthetic-fixture' as const,accountId:event.accountId,callId:event.callId,
  payloadHash:event.payloadHash,referenceSha256:createHash('sha256').update(link).digest('hex'),recordingOrigin:url.origin,
  maxBytes:policy.maxBytes,retentionExpiresAtMs:policy.retentionExpiresAtMs,redirect:'error' as const,tlsVerificationRequired:true as const,credentialsAllowed:false as const});
}

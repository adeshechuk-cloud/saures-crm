import {Prisma} from '@prisma/client';

// Local preparation only. No provider operation, audio export, or transcript write.
const MAX_BYTES=15728640n,MAX_DURATION=1800n;
type CallSnapshot={id:bigint;owner_id:bigint;client_id:bigint|null;revision:bigint;duration:bigint;outcome:string;status:string;transcript:string;transcript_source:string};
type AudioSnapshot={mime:string;sha256:string;actual_sha256:string;byte_length:bigint;header:Uint8Array};
type Job={call_id:bigint;audio_sha256:string;audio_mime:string;audio_bytes:bigint;call_duration:bigint;call_revision:bigint;owner_id:bigint;client_id:bigint|null;requested_by:bigint;requested_at:Date;status:'awaiting_provider'};
type BlockedReason='call_not_answered'|'invalid_duration'|'review_completed'|'transcript_exists'|'recording_missing'|'unsupported_audio'|'recording_integrity_failed'|'recording_changed'|'call_changed';
export type Recognition={status:'not_requested'|'awaiting_provider'|'blocked';reason:BlockedReason|null;job:Pick<Job,'audio_sha256'|'call_revision'|'requested_at'|'status'>|null};

export async function recognitionInputs(tx:Prisma.TransactionClient,callId:bigint,lockAudio=false){
 const [audioRows,jobRows]=await Promise.all([
  tx.$queryRaw<AudioSnapshot[]>`SELECT mime,sha256,encode(pg_catalog.sha256(content),'hex') AS actual_sha256,
   octet_length(content)::bigint AS byte_length,substring(content FROM 1 FOR 12) AS header
   FROM saures_pilot.call_audio WHERE call_id=${callId}${lockAudio?Prisma.sql` FOR SHARE`:Prisma.empty}`,
  tx.$queryRaw<Job[]>`SELECT call_id,audio_sha256,audio_mime,audio_bytes,call_duration,call_revision,owner_id,client_id,requested_by,requested_at,status
   FROM saures_pilot.pilot_speechkit_jobs WHERE call_id=${callId}`,
 ]);
 return {audio:audioRows[0]??null,job:jobRows[0]??null};
}

function containerCandidate(audio:AudioSnapshot){
 const h=Buffer.from(audio.header);
 // Conservative signature check, not a decoder or proof of a supported codec.
 if(audio.mime==='audio/wav')return h.length>=12&&h.toString('ascii',0,4)==='RIFF'&&h.toString('ascii',8,12)==='WAVE';
 if(audio.mime==='audio/mpeg')return h.length>=4&&(h.toString('ascii',0,3)==='ID3'||(h[0]===0xff&&(h[1]&0xe0)===0xe0));
 return false;
}
function blockedReason(call:CallSnapshot,reviewed:boolean,audio:AudioSnapshot|null,job:Job|null):BlockedReason|null{
 if(call.outcome!=='answered')return 'call_not_answered';
 if(call.duration<1n||call.duration>MAX_DURATION)return 'invalid_duration';
 if(reviewed||call.status==='Принят')return 'review_completed';
 if(call.transcript!==''||call.transcript_source!=='')return 'transcript_exists';
 if(!audio)return 'recording_missing';
 if(!/^[a-f0-9]{64}$/.test(audio.sha256)||audio.sha256!==audio.actual_sha256)return 'recording_integrity_failed';
 if(job&&(job.audio_sha256!==audio.sha256||job.audio_mime!==audio.mime||job.audio_bytes!==audio.byte_length))return 'recording_changed';
 if(audio.byte_length<1n||audio.byte_length>MAX_BYTES||!containerCandidate(audio))return 'unsupported_audio';
 if(job&&(job.call_revision!==call.revision||job.owner_id!==call.owner_id||job.client_id!==call.client_id||job.call_duration!==call.duration))return 'call_changed';
 return null;
}

export function recognitionState(call:CallSnapshot,reviewed:boolean,audio:AudioSnapshot|null,job:Job|null):Recognition{
 const reason=blockedReason(call,reviewed,audio,job);
 return {status:reason?'blocked':job?'awaiting_provider':'not_requested',reason,
  job:job?{audio_sha256:job.audio_sha256,call_revision:job.call_revision,requested_at:job.requested_at,status:job.status}:null};
}

// Call only after scoped authorization and recognitionState(...).status === 'not_requested'.
export async function prepareRecognition(tx:Prisma.TransactionClient,call:CallSnapshot,audio:AudioSnapshot,actorId:bigint){
 const rows=await tx.$queryRaw<Job[]>`INSERT INTO saures_pilot.pilot_speechkit_jobs
  (call_id,audio_sha256,audio_mime,audio_bytes,call_duration,call_revision,owner_id,client_id,requested_by,status)
  VALUES (${call.id},${audio.sha256},${audio.mime},${audio.byte_length},${call.duration},${call.revision},${call.owner_id},${call.client_id},${actorId},'awaiting_provider')
  ON CONFLICT (call_id) DO NOTHING
  RETURNING call_id,audio_sha256,audio_mime,audio_bytes,call_duration,call_revision,owner_id,client_id,requested_by,requested_at,status`;
 return rows[0]??null;
}

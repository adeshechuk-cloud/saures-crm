const {test}=require('node:test');const assert=require('node:assert/strict');const {createHash}=require('node:crypto');
const {recognitionRequest,operationRequest,resultRequest,operationState,parseRecognitionStream}=require('../dist/core/speechkit-provider.js');
const {parseBoundedProviderJson}=require('../dist/core/provider-inbound.js');
const wav=Buffer.from('RIFF0000WAVE');
const audio=(content=wav,mime='audio/wav')=>({content,mime,byteLength:content.length,durationSeconds:12,sha256:createHash('sha256').update(content).digest('hex')});
const parse=(...messages)=>parseRecognitionStream([Buffer.from(messages.map(m=>JSON.stringify(m,null,2)).join('\r\n'))]);
const final=(n,text,channelTag='1')=>({result:{audioCursors:{finalIndex:String(n)},channelTag,final:{alternatives:[{text}]}}});
const refined=(n,text,channelTag='1')=>({result:{channelTag,finalRefinement:{finalIndex:String(n),normalizedText:{alternatives:[{text}]}}}});

test('only fixed SpeechKit v3 content plans use verified bounded WAV/MP3 bytes',()=>{
 const req=recognitionRequest(audio());assert.equal(req.method,'POST');assert.equal(req.url,'https://stt.api.cloud.yandex.net/stt/v3/recognizeFileAsync');
 assert.deepEqual(req.body,{content:wav.toString('base64'),recognitionModel:{model:'general',audioFormat:{containerAudio:{containerAudioType:'WAV'}},languageRestriction:{restrictionType:'WHITELIST',languageCode:['ru-RU']}}});
 assert.equal(recognitionRequest(audio(Buffer.from('ID3x'),'audio/mpeg')).body.recognitionModel.audioFormat.containerAudio.containerAudioType,'MP3');
 assert.equal(operationRequest('abc_123').url,'https://operation.api.cloud.yandex.net/operations/abc_123');
 assert.equal(resultRequest('abc_123').url,'https://stt.api.cloud.yandex.net/stt/v3/getRecognition?operationId=abc_123');
 for(const id of ['','../x','x?y','a/b','x '.repeat(2),'a'.repeat(129)]){assert.throws(()=>operationRequest(id));assert.throws(()=>resultRequest(id));}
 for(const patch of [{sha256:'0'.repeat(64)},{byteLength:1},{durationSeconds:1801},{mime:'audio/mpeg'},{mime:'audio/ogg'},{content:Buffer.alloc(0)},{content:Buffer.alloc(15*1024*1024+1)},{content:'not bytes'},{durationSeconds:1.5}])assert.throws(()=>recognitionRequest({...audio(),...patch}));
});

test('submission and polling distinguish known operation ID, confirmed errors and UNKNOWN/no retry',()=>{
 assert.deepEqual(operationState(200,{id:'op',done:false}),{status:'pending',operationId:'op'});
 assert.deepEqual(operationState(200,{id:'op'}),{status:'pending',operationId:'op'});
 assert.deepEqual(operationState(200,{id:'op',done:true,response:{}} ,'op'),{status:'succeeded',operationId:'op'});
 assert.deepEqual(operationState(200,{id:'op',done:true,error:{code:13,message:'sensitive'}},'op'),{status:'failed',operationId:'op'});
 for(const [status,value] of [[null,null],[503,{id:'op'}],[200,{id:'../x'}],[200,{id:'op',done:true}],[200,{id:'op',done:true,error:{},response:{}}],[200,{id:'op',done:false,response:{}}],[200,{id:'op',done:'true'}]]){
  const result=operationState(status,value);assert.equal(result.status,'UNKNOWN');assert.equal(result.retrySafe,false);
 }
 assert.deepEqual(operationState(200,{id:'foreign',done:true,response:{}} ,'op'),{status:'UNKNOWN',operationId:'op',retrySafe:false});
 // The opt-in lossless parser's preserved decimal objects must not count as
 // actual result/error records. Future Operation wire caller uses strict mode.
 for(const field of ['response','error'])for(const numeric of ['1.5','1e0','3']){
  const parsed=parseBoundedProviderJson(`{"id":"op","done":true,"${field}":${numeric}}`,{preserveNonIntegerLexemes:true});
  assert.deepEqual(operationState(200,parsed),{status:'UNKNOWN',operationId:'op',retrySafe:false});
 }
});

test('bounded stream joins object frames and split UTF-8 bytes, refines same indexed result once',()=>{
 const parts=[final(2,'второй', '2'),{result:{partial:{alternatives:[{text:'never include'}]}}},final(0,'рубли'),refined(0,'₽'),refined(0,'₽'),final(0,'рубли'),final(1,'₽')];
 const bytes=Buffer.from(parts.map(x=>JSON.stringify(x)).join(''));
 const chunks=Array.from(bytes,(_,i)=>bytes.subarray(i,i+1));
 assert.deepEqual(parseRecognitionStream(chunks),{segments:[{index:0,channelTag:'1',text:'₽'},{index:1,channelTag:'1',text:'₽'},{index:2,channelTag:'2',text:'второй'}],text:'₽\n₽\nвторой'});
 assert.equal(parse(refined(0,'после'),final(0,'до')).text,'после');
});

test('no partial-only output, orphan refinements, errors, divergent duplicates, mixed indices or ambiguous channels',()=>{
 for(const sequence of [[{result:{partial:{alternatives:[{text:'temporary'}]}}}],[refined(0,'orphan')],[final(0,'safe'),{error:{code:1}}],[final(0,'safe'),{result:{error:{code:1}}}],[final(0,'safe'),{result:{statusCode:{codeType:'unverified'}}}],[final(0,'first'),final(0,'second')],[final(0,'first'),refined(0,'a'),refined(0,'b')],[final(0,'first'),refined(0,'refine','2')],[{result:{final:{alternatives:[{text:'missing index'}]}}}],[{result:{finalIndex:'1',audioCursors:{finalIndex:'2'},final:{alternatives:[{text:'conflict'}]}}}],[{result:{channelTag:'1',final:{channelTag:'2',finalIndex:'0',alternatives:[{text:'conflict'}]}}}]])assert.throws(()=>parse(...sequence));
});

test('invalid framing, oversized stream, invalid UTF-8 and exercise of text limits all fail closed',()=>{
 const good=Buffer.from(JSON.stringify(final(0,'ok')));
 for(const chunks of [[Buffer.from('['+good+']')],[good,Buffer.from('{')],[Buffer.from([0xff])],[Buffer.alloc(1024*1024+1)],[...Array(1025).fill(Buffer.alloc(0)),good],[...Array(257).fill(good)]])assert.throws(()=>parseRecognitionStream(chunks));
 assert.throws(()=>parse(final(0,'x'.repeat(30001))));assert.throws(()=>parse(final(0,'\u0000forbidden')));assert.throws(()=>parse(final(0,'x'.repeat(16000)),final(1,'y'.repeat(16000))));
});

test('duplicate keys rejected; decimal/exponent index and numeric transcript cannot masquerade as safe values',()=>{
 const wire=raw=>parseRecognitionStream([Buffer.from(raw)]);
 const frame=(index,text,extra='')=>`{"result":{"final":{"finalIndex":${index},"alternatives":[{"text":${text}${extra}}]}}}`;
 assert.throws(()=>wire(frame('1.0000000000000001','"bad"')));
 assert.throws(()=>wire(frame('1e0','"bad"')));
 assert.throws(()=>wire(frame('1','1.5')));
 assert.throws(()=>wire(frame('1','3')));
 assert.throws(()=>wire(frame('1','"good"',',"text":"bad"')));
 assert.throws(()=>wire(frame('1','"good"',',"te\\u0078t":"bad"')));
 assert.equal(wire(frame('1','"valid"',',"confidence":0.875')).text,'valid');
});

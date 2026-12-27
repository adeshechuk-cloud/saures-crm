const $ = id=>document.getElementById(id);
const crm=$('crm'),summary=$('summary'),out=$('result'),play=$('play');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const expect=(value,message)=>{if(!value)throw new Error(message)};
async function wait(check,why){
  for(let n=0;n<400;n++){
    const result=check();
    if(result)return result;
    await pause(100);
  }
  throw new Error(why);
}
async function load(url){
  await new Promise(resolve=>{crm.onload=resolve;crm.src=url;});
  return crm.contentDocument;
}
function click(root,label){
  const button=[...root.querySelectorAll('button')].find(el=>el.textContent===label&&!el.hidden&&!el.disabled);
  expect(button,'Нет кнопки '+label);
  button.click();
}
async function verifyPlayer(player){
  expect(player.controls&&!player.autoplay&&player.paused&&player.src.startsWith('blob:'),'Параметры медиаплеера');
  await wait(()=>player.readyState>=1||player.error,'Нет метаданных');
  expect(!player.error&&player.duration>0,'Неверная длительность');
  try{await player.play();}
  catch(e){
    if(e.name!=='NotAllowedError') throw e;
    play.hidden=false;
    await new Promise((resolve,reject)=>{
      play.onclick=()=>player.play().then(resolve,reject);
    });
    play.hidden=true;
  }
  await wait(()=>player.currentTime>0||player.ended,'Воспроизведение не началось');
  player.pause();
}
async function verify(row,ext,raw){
  expect(!row.querySelector('img,audio,video,iframe,object,embed,pre'),'Автоматический просмотр');
  click(row,'Просмотреть');
  const view=row.querySelector('.sc-preview');
  expect(view&&!view.hidden,'Нет окна просмотра');
  const el=await wait(()=>view.querySelector('pre,img,audio,video')||row.innerText.includes('Не удалось загрузить вложение.')&&row,'Нет содержимого');
  expect(el!==row&&!view.querySelector('script,iframe,object,embed'),'Недопустимый элемент');
  const hash=await crypto.subtle.digest('SHA-256',raw);
  const sha=Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,'0')).join('');
  expect(row.textContent.includes(sha),'SHA-256');
  let kind=el.tagName;
  if(ext==='txt'){
    expect(kind==='PRE'&&!el.children.length&&el.textContent===new TextDecoder().decode(raw),'TXT');
  }else if(ext==='pdf'||['png','jpg','jpeg'].includes(ext)){
    expect(kind==='IMG'&&el.src.startsWith('blob:'),'Изображение');
    await el.decode();
    expect(el.naturalWidth>0,'Размер');
    if(ext==='pdf'){
      expect(el.naturalWidth<el.naturalHeight,'Первая страница');
      click(view,'Далее');
      const page=await wait(()=>view.textContent.includes('Страница 2 из 2')&&view.querySelector('img'),'Вторая страница');
      await page.decode();
      expect(page.naturalWidth>page.naturalHeight,'Ориентация');
      click(view,'Назад');
      await wait(()=>view.textContent.includes('Страница 1 из 2'),'Возврат к первой странице');
    }
  }else{
    if(ext==='mp4'||ext==='webm'){
      const player=await wait(()=>view.querySelector('img')||view.querySelector('video')?.readyState>=1&&view.querySelector('video'),'Нет видео');
      if(player.tagName==='IMG'){
        await player.decode();
        expect(player.src.startsWith('blob:')&&view.innerText.includes('Фрагмент без звука'),'Фрагмент');
        kind='WEBP';
      }else{
        await verifyPlayer(player);
        kind='VIDEO';
      }
    }else{
      expect(kind==='AUDIO','Аудио');
      await verifyPlayer(el);
    }
  }
  click(row,'Закрыть просмотр');
  expect(view.hidden&&!view.children.length,'Просмотр не закрыт');
  return kind;
}
async function previews(){
  $('start').disabled=true;
  out.textContent='';
  let passed=0;
  try{
    const samples=await (await fetch('/samples')).json();
    const formats='txt pdf png jpg jpeg mp3 wav ogg mp4 webm'.split(' ');
    expect(Object.keys(samples).length===formats.length&&formats.every(ext=>samples[ext]),'Набор форматов');
    for(const channel of ['Telegram','MAX']){
      const home=await load('/saures?tab=messengers');
      const link=await wait(()=>[...home.querySelectorAll('.sc-messengers a[href*="dialog="]')].find(a=>a.textContent.includes('UI '+channel)),'Диалог '+channel);
      const doc=await load(link.getAttribute('href'));
      await wait(()=>doc.querySelectorAll('.sc-thread article').length===20,'История');
      for(const direction of ['in','out']){
        for(const [ext,encoded] of Object.entries(samples)){
          const name=direction+'.'+ext;
          summary.textContent='Проверяю '+channel+' '+name;
          const row=[...doc.querySelectorAll('.sc-thread article')].find(a=>a.textContent.includes(name+' ·'));
          expect(row,'Вложение '+name);
          row.scrollIntoView({block:'center'});
          const kind=await verify(row,ext,Uint8Array.from(atob(encoded),c=>c.charCodeAt(0)));
          out.textContent+='OK '+channel+' '+name+' '+kind+'\n';
          passed++;
        }
      }
    }
    expect(passed===40,'Количество проверок');
    summary.textContent='Готово '+passed+'/40';
  }catch(e){summary.textContent+=' — '+e.message;out.textContent+='Ошибка после '+passed+' проверок';}
  finally{$('start').disabled=false;}
}

async function security(doc,channel){
  const win=doc.defaultView;
  const rows=[...doc.querySelectorAll('.sc-thread article')];
  const find=name=>rows.find(a=>a.textContent.includes(name+' ·'));
  const pending=new Set();
  const created=win.URL.createObjectURL, revoked=win.URL.revokeObjectURL;
  let count=0;
  win.URL.createObjectURL=blob=>{
    const url=created.call(win.URL,blob);
    pending.add(url);
    count++;
    return url;
  };
  win.URL.revokeObjectURL=url=>{pending.delete(url);return revoked.call(win.URL,url);};
  const source=win.fetch.bind(win);
  for(const [name,field,value] of [
    ['in.txt','sha','0'.repeat(64)],['in.png','mime','text/html'],
    ['out.jpg','filename','changed.jpg'],['out.wav','size',0],
    ['out.mp3','content','QQ=='],['out.pdf','preview_sha','0'.repeat(64)],
    ['in.pdf','page',2],['in.pdf','pages',501]
  ]){
    const row=find(name);
    let used=false;
    win.fetch=async(...args)=>{
      const response=await source(...args);
      const data=await response.json();
      data.message[field]=value;
      used=true;
      return new win.Response(JSON.stringify(data),{status:200,headers:{'Content-Type':'application/json'}});
    };
    click(row,'Просмотреть');
    await wait(()=>row.innerText.includes('Не удалось загрузить вложение.'),'Ошибка ответа '+field);
    const view=row.querySelector('.sc-preview');
    expect(used&&view.hidden&&!view.children.length&&count===0,'Отклонение '+field);
    out.textContent+='REJECT '+channel+' '+name+' '+field+'\n';
  }
  win.fetch=source;
  for(const name of ['in.png','in.pdf','in.wav','out.mp4','out.webm']){
    const row=find(name);
    click(row,'Просмотреть');
    const view=row.querySelector('.sc-preview');
    const el=await wait(()=>view.querySelector('img')||view.querySelector('audio,video')?.readyState>=1&&view.querySelector('audio,video'),'Blob '+name);
    if(el.tagName==='IMG')await el.decode();
    expect(el.src.startsWith('blob:')&&count>0,'Источник '+name);
    if(name==='in.wav')row.remove();
    else click(row,'Закрыть просмотр');
    await wait(()=>!pending.size&&view.hidden&&!view.children.length,'Освобождение '+name);
    out.textContent+='RELEASE '+channel+' '+name+'\n';
  }
  return count;
}
async function checks(){
  $('start').disabled=true;
  out.textContent='';
  try{
    let total=0;
    for(const channel of ['Telegram','MAX']){
      summary.textContent='Проверяю защиту '+channel;
      const home=await load('/saures?tab=messengers');
      const link=await wait(()=>[...home.querySelectorAll('.sc-messengers a[href*="dialog="]')].find(a=>a.textContent.includes('UI '+channel)),'Диалог '+channel);
      const doc=await load(link.getAttribute('href'));
      await wait(()=>doc.querySelectorAll('.sc-thread article').length===20,'История');
      total+=await security(doc,channel);
    }
    summary.textContent='Готово 26/26 · Blob '+total;
  }catch(e){summary.textContent+=' — '+e.message;out.textContent+='Ошибка после проверки';}
  finally{$('start').disabled=false;}
}

$('start').onclick=location.search==='?security'?checks:previews;

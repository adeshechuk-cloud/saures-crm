function sauresElements(){
  const el = (tag, text, cls) => {const e=document.createElement(tag); if (text !== undefined) e.textContent=String(text); if(cls)e.className=cls; return e;};
  const append = (parent, ...children) => {parent.append(...children);return parent;};
  const button = (text, fn, cls) => {const b=el('button',text,cls);b.type='button';b.addEventListener('click',fn);return b;};
  const link = (href, text) => {const a=el('a',text);a.href=href;return a;};
  return {el,append,button,link};
}

function messengerUI({request,nativeLink,errorNode,requestId,input,list,api,canCreate}){
  const {el,append,button,link}=sauresElements();
  const call=(method,args)=>request('saures_crm.messenger.'+method,args,true);
  const url=name=>'/saures?tab=messengers&dialog='+encodeURIComponent(name);
  const cpUrl=name=>'/saures?counterparty='+encodeURIComponent(name);
  const cpType='Saures Counterparty';
  const maxSize=5*1024*1024;
  const previewTypes={
    txt:'text/plain',pdf:'application/pdf',png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',
    wav:'audio/wav',mp3:'audio/mpeg',ogg:'audio/ogg',mp4:'video/mp4',webm:'video/webm'
  };
  const attachmentLabels={document:'Документ',photo:'Фото',image:'Изображение',audio:'Аудио',
    video:'Видео',voice:'Голосовое сообщение',file:'Файл'};
  const channels=[['','Все каналы'],['Telegram','Telegram'],['Telegram Business','Telegram Business'],['Telegram · личный (имитатор)','Telegram · личный (имитатор)'],['MAX','MAX']];
  const panel=title=>append(el('section',undefined,'sc-panel sc-stack'),el('h2',title));

  function attachmentInfo(row){
    const type=(row.attachment||'file').split(', ').map(key=>attachmentLabels[key]||key).join(', ');
    return ['Вложение',type,row.filename,row.size&&row.size+' Б',row.mime,row.sha&&'SHA-256 '+row.sha]
      .filter(Boolean).join(' · ');
  }

  async function checkedBytes(content,hash){
    if(typeof content!=='string'||!content.length||content.length>Math.ceil(maxSize/3)*4||
       !/^[a-f0-9]{64}$/.test(hash))throw new Error();
    const bytes=Uint8Array.from(atob(content),char=>char.charCodeAt(0));
    if(!bytes.length||bytes.length>maxSize)throw new Error();
    const digest=await crypto.subtle.digest('SHA-256',bytes);
    if(Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('')!==hash)
      throw new Error();
    return bytes;
  }

  function attachmentControls(row,metadata){
    const area=el('div',undefined,'sc-stack');
    const status=el('small');
    status.setAttribute('role','status');
    const view=el('div',undefined,'sc-preview sc-stack');
    const mime=previewTypes[row.filename?.split('.').pop().toLowerCase()];
    let loading=false,mediaUrl,observer,releaseImage;
    const active=()=>view.isConnected&&!view.hidden;
    function close(){
      view.hidden=true;
      previewButton.textContent='Просмотреть';
      previewButton.setAttribute('aria-expanded','false');
      observer?.disconnect();
      releaseImage?.();
      if(mediaUrl){
        const player=view.querySelector('audio,video');
        player?.pause();
        player?.removeAttribute('src');
        player?.load();
        URL.revokeObjectURL(mediaUrl);
        mediaUrl=null;
      }
      view.replaceChildren();
    }
    function checkMetadata(file){
      if(!mime||file.filename!==row.filename||file.mime!==mime||mime!==row.mime||
         !Number.isInteger(file.size)||file.size<1||file.size>maxSize||
         (row.size&&row.size!==file.size)||(row.sha&&row.sha!==file.sha)||
         !/^[a-f0-9]{64}$/.test(file.sha))throw new Error();
    }
    function update(file){
      Object.assign(row,{sha:file.sha,size:file.size});
      metadata.textContent=attachmentInfo(row);
    }
    async function original(){
      const file=await call('download',{name:row.name});
      checkMetadata(file);
      const bytes=await checkedBytes(file.content,file.sha);
      if(bytes.length!==file.size)throw new Error();
      update(file);
      return new Blob([bytes],{type:mime});
    }
    function showImage(data,alt){
      releaseImage?.();
      const image=el('img');
      const src=URL.createObjectURL(data);
      const release=()=>{
        URL.revokeObjectURL(src);
        if(releaseImage===release)releaseImage=null;
      };
      releaseImage=release;
      image.alt=alt;
      image.onload=release;
      image.onerror=()=>{
        release();
        if(image.isConnected)image.replaceWith(el('p','Предпросмотр недоступен.'));
      };
      image.src=src;
      view.replaceChildren(image);
    }
    async function raster(page=1){
      const file=await call('preview_attachment',{name:row.name,page});
      checkMetadata(file);
      if(file.page!==page||!Number.isInteger(file.pages)||file.pages<page||file.pages>500)
        throw new Error();
      const bytes=await checkedBytes(file.content,file.preview_sha);
      if(!active())return;
      update(file);
      const pdf=mime==='application/pdf';
      showImage(new Blob([bytes],{type:pdf?'image/png':'image/webp'}),
        pdf?'Страница '+page+' из '+file.pages:'Фрагмент без звука');
      if(!pdf){
        view.prepend(el('small','Фрагмент без звука'));
        return;
      }
      const prev=button('Назад',()=>run(()=>raster(page-1)));
      const next=button('Далее',()=>run(()=>raster(page+1)));
      prev.disabled=page===1;
      next.disabled=page===file.pages;
      view.prepend(append(el('div',undefined,'sc-actions'),prev,el('span','Страница '+page+' из '+file.pages),next));
    }
    async function show(){
      if(mime==='application/pdf')return raster();
      const data=await original();
      if(!active())return;
      if(mime.startsWith('image/'))return showImage(data,row.filename);
      if(mime==='text/plain'){
        const text=new TextDecoder('utf-8',{fatal:true}).decode(await data.arrayBuffer());
        if(!active())return;
        view.append(el('pre',text.slice(0,65536)));
        if(text.length>65536)view.append(el('small','Показаны первые 65 536 символов. Скачайте полный текст.'));
        return;
      }
      const video=mime.startsWith('video/');
      const player=el(video?'video':'audio');
      player.controls=true;
      player.preload='metadata';
      player.setAttribute('aria-label',row.filename);
      if(video)player.playsInline=true;
      player.onerror=()=>{
        if(!player.isConnected)return;
        URL.revokeObjectURL(mediaUrl);
        mediaUrl=null;
        player.remove();
        if(video)run(()=>raster());
        else view.append(el('p','Воспроизведение недоступно. Скачайте файл.'));
      };
      mediaUrl=URL.createObjectURL(data);
      player.src=mediaUrl;
      view.replaceChildren(player);
    }
    async function run(action){
      if(loading)return;
      loading=true;
      status.textContent='Загрузка…';
      try{
        await action();
        status.textContent='';
      }catch{
        close();
        status.textContent='Не удалось загрузить вложение.';
      }finally{
        loading=false;
      }
    }
    const previewButton=button('Просмотреть',()=>run(async()=>{
      if(!view.hidden)return close();
      view.hidden=false;
      previewButton.textContent='Закрыть просмотр';
      previewButton.setAttribute('aria-expanded','true');
      observer=new MutationObserver(()=>{if(!view.isConnected)close();});
      observer.observe(document.body,{childList:true,subtree:true});
      await show();
    }));
    previewButton.hidden=!mime||mime!==row.mime;
    previewButton.setAttribute('aria-expanded','false');
    view.hidden=true;
    const download=button('Скачать',()=>run(async()=>{
      const data=await original();
      if(!area.isConnected)return;
      const url=URL.createObjectURL(data.slice(0,data.size,'application/octet-stream'));
      const anchor=link(url,'Скачать');
      anchor.download=row.filename;
      anchor.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    }));
    return append(area,append(el('div',undefined,'sc-actions'),download,previewButton),status,view);
  }

  function message(row){
    const label=[row.stamp,row.direction==='in'?'Входящее':'Исходящее',row.status,
      row.edited&&'Изменено'].filter(Boolean).join(' · ');
    const item=append(el('article',undefined,row.direction==='out'?'sc-event sc-out':'sc-event'),el('small',label));
    if(row.reply)item.append(el('small','Ответ на '+row.reply));
    item.append(el('p',row.body||''));
    if(row.attachment){
      const metadata=el('small',attachmentInfo(row));
      item.append(metadata);
      if(row.available===1&&row.status!=='Удалено в Telegram')item.append(attachmentControls(row,metadata));
    }
    return item;
  }

  // Shared with CRM Activities. Only the server can resolve relationships and permissions.
  function historyPanel(doctype,name,users=[],decorateEvent=null){
    const section=panel('История взаимодействий');
    section.classList.add('sc-timeline');
    const summary=el('dl',undefined,'sc-fields');
    const form=el('form',undefined,'sc-toolbar');
    const events=el('div');
    const feedback=el('div');
    feedback.setAttribute('role','status');
    const pages=el('div',undefined,'sc-pagination');
    const channels={mail:'Почта',call:'Телефония','Telegram Bot':'Telegram Bot',
      'Telegram Business':'Telegram Business','Telegram Personal':'Личный Telegram',MAX:'MAX',crm:'CRM'};
    const types={mail:'Письмо',call:'Звонок',message:'Сообщение',task:'Задача',comment:'Комментарий',
      note:'Заметка',change:'Изменение',conversion:'Преобразование лида',file:'Файл'};
    const statuses={Received:'Получено',Sent:'Отправлено',Draft:'Черновик',Failed:'Ошибка',Queued:'В очереди',
      Todo:'К выполнению','In Progress':'В работе',Done:'Выполнено',Canceled:'Отменено',missed:'Пропущенный',
      in:'Входящий',out:'Исходящий',Completed:'Завершён'};
    const staff=id=>users.find(user=>user.name===id)?.full_name||id;
    const text=(...parts)=>parts.filter(Boolean).join(' · ');
    const date=value=>value?.replace('T',' ').slice(0,16);
    const taskUrl=id=>'/crm/tasks/view/list?open='+encodeURIComponent(id);
    function field(label,name,type,choices){
      const control=el(choices?'select':'input');
      control.name=name;
      if(choices){
        control.append(new Option('Все',''));
        for(const [value,title] of Object.entries(choices))control.append(new Option(title,value));
      }else{
        control.type=type;
        control.maxLength=type==='search'?100:140;
      }
      form.append(append(el('label',label),control));
      return control;
    }
    field('Поиск по истории','search','search');
    field('Канал','channel',null,channels);
    const eventType=field('Тип события','event_type',null,types);
    field('Сотрудник','employee','text').placeholder='Email или ID';
    const from=field('С даты','from_date','date');
    const to=field('По дату','to_date','date');
    from.onchange=()=>{to.min=from.value;};
    const apply=el('button','Найти','sc-primary');
    apply.type='submit';
    form.append(apply,button('Сбросить',()=>{form.reset();to.min='';form.requestSubmit();}));
    if(doctype==='Saures Counterparty'){
      const bar=el('div',undefined,'sc-quick');
      const filters=append(el('details'),el('summary','Фильтры'),form);
      const choices=[['','Все события'],['task','Задачи'],['mail','Письма'],['call','Звонки'],['comment','Комментарии']];
      for(const [key,title] of choices){
        const toggle=button(title,()=>{
          eventType.value=key;
          form.requestSubmit();
        });
        toggle.dataset.kind=key;
        bar.append(toggle);
      }
      function highlight(){
        for(const toggle of bar.children)toggle.setAttribute('aria-pressed',String(toggle.dataset.kind===eventType.value));
      }
      form.addEventListener('submit',highlight);
      highlight();
      append(section,bar,filters,summary,feedback,events,pages);
    }else append(section,summary,form,feedback,events,pages);

    function renderSummary({last_contact:last,next_task:next}){
      const contact=last?text(date(last.stamp),channels[last.channel],staff(last.employee)):'Нет контактов';
      const task=next?link(taskUrl(next.task||next.name),text(date(next.due_date),next.summary,staff(next.employee))):'Нет задач';
      summary.replaceChildren(
        append(el('div'),el('dt','Последний контакт'),el('dd',contact)),
        append(el('div'),el('dt','Следующее действие'),append(el('dd'),task)));
    }
    function render(event){
      const {name,event_type:type,channel,employee,status,dialog,lead,deal,contact}=event;
      const direction=type==='call'?'':({in:'Входящее',out:'Исходящее'})[event.direction];
      const title=text(types[type],channels[channel],direction);
      const info=text(date(event.stamp),staff(employee),Object.hasOwn(statuses,status)?statuses[status]:status,event.due_date&&'Срок '+date(event.due_date));
      const item=append(el('article',undefined,'sc-event'),el('strong',title),el('small',info,'sc-id'));
      item.dataset.event=event.id;
      item.dataset.kind=type;
      if(decorateEvent)decorateEvent(item,type);
      if(event.summary)item.append(el('p',event.summary));
      const actions=el('div',undefined,'sc-actions');
      const id=encodeURIComponent(name);
      if(type==='mail')actions.append(link('/crm/mail?id='+id,'Открыть письмо'));
      if(type==='call')actions.append(link('/crm/call-logs/view/list?open='+id,'Открыть звонок'));
      if(dialog)actions.append(link(url(dialog)+'&message='+id,'Открыть сообщение'),link(url(dialog),'Открыть переписку'));
      const task=event.task||(type==='task'&&name);
      if(task)actions.append(link(taskUrl(task),'Задача '+task));
      if(event.counterparty&&doctype!==cpType)actions.append(link(cpUrl(event.counterparty),'Контрагент'));
      if(contact)actions.append(link('/crm/contacts/'+encodeURIComponent(contact),'Контакт '+contact));
      if(lead&&doctype!=='CRM Lead')actions.append(link('/crm/leads/'+encodeURIComponent(lead),'Лид '+lead));
      if(deal&&doctype!=='CRM Deal')actions.append(link('/crm/deals/'+encodeURIComponent(deal),'Сделка '+deal));
      const desk={Comment:'comment','FCRM Note':'fcrm-note',Version:'version','Saures Lead Conversion':'saures-lead-conversion'};
      if(Object.hasOwn(desk,event.source))actions.append(link('/desk/'+desk[event.source]+'/'+id,'Исходная запись'));
      if(event.audio){
        const player=el('audio');
        player.controls=true;
        player.preload='none';
        player.src='/api/method/saures_crm.telephony.audio?name='+id;
        player.setAttribute('aria-label','Запись звонка '+name);
        player.onerror=()=>player.replaceWith(el('p','Запись недоступна.'));
        item.append(append(el('div',undefined,'sc-preview'),player));
      }
      if(event.transcript){
        const show=button('Расшифровка',async()=>{
          show.disabled=true;
          try{
            const result=await request('saures_crm.telephony.detail',{name},true);
            if(!result.call?.saures_transcript)throw new Error();
            const block=append(el('details'),el('summary','Расшифровка'),el('p',result.call.saures_transcript));
            block.open=true;
            item.append(block);
            show.remove();
          }catch{show.replaceWith(el('span','Расшифровка недоступна.'));}
        });
        actions.append(show);
      }
      for(const file of event.files||[]){
        if(type==='message'){
          const row={...file,name};
          const metadata=el('small',attachmentInfo(row));
          item.append(metadata);
          if(row.available)item.append(attachmentControls(row,metadata));
        }else if(type==='mail'){
          const download=button('Скачать '+file.filename,async()=>{
            download.disabled=true;
            try{
              const data=await request('saures_crm.mail.download',{id:name,file:file.name},true);
              if(!item.isConnected||data.filename!==file.filename)throw new Error();
              const bytes=Uint8Array.from(atob(data.content),c=>c.charCodeAt(0));
              if(file.size&&file.size!==bytes.length)throw new Error();
              const target=link(URL.createObjectURL(new Blob([bytes],{type:'application/octet-stream'})),file.filename);
              target.download=file.filename;
              target.click();
              setTimeout(()=>URL.revokeObjectURL(target.href),30000);
            }catch{download.replaceWith(el('span','Вложение недоступно.'));}
            finally{download.disabled=false;}
          });
          actions.append(download);
        }else if(file.url?.startsWith('/private/files/')){
          const download=link(file.url,'Скачать '+file.filename);
          download.download=file.filename;
          actions.append(download);
        }
      }
      if(actions.childElementCount)item.append(actions);
      return item;
    }
    let revision=0;
    async function load(filters,previous=[]){
      const current=++revision;
      summary.replaceChildren();
      events.replaceChildren();
      pages.replaceChildren();
      feedback.textContent='Загрузка истории…';
      try{
        const result=await request('saures_crm.counterparty.api.interactions',
          {doctype,name,...filters,cursor:previous.at(-1)||''},true);
        if(current!==revision)return;
        const items=result.events.map(render);
        renderSummary(result);
        events.replaceChildren(...items);
        feedback.textContent=items.length?'':'По заданным условиям событий нет.';
        const turn=stack=>{
          load(filters,stack);
          section.scrollIntoView({block:'start'});
        };
        if(previous.length)pages.append(button('Назад',()=>turn(previous.slice(0,-1))));
        if(previous.length||result.next_cursor)pages.append(el('span','Страница '+(previous.length+1)));
        if(result.next_cursor)pages.append(button('Далее',()=>turn([...previous,result.next_cursor])));
      }catch{
        if(current===revision)feedback.textContent='История недоступна. Проверьте права и параметры поиска.';
      }
    }
    form.onsubmit=e=>{
      e.preventDefault();
      load(Object.fromEntries([...new FormData(form)].map(([key,value])=>[key,value.trim()])));
    };
    load({});
    return section;
  }

  const personal='Telegram · личный (имитатор)';
  const telegram=(method,args)=>request('saures_crm.personal_telegram.'+method,args,true);

  function personalPanel(profiles,accounts,run){
    const box=el('details');
    box.append(el('summary','Личный Telegram · имитатор'));
    const area=el('div',undefined,'sc-stack');
    box.append(area);
    const profile=input('Тестовый профиль','profile',profiles[0],profiles.map(p=>[p,p]));
    const controls=el('div',undefined,'sc-stack');
    area.append(el('small','Только синтетические данные. Реального подключения нет.'),profile,controls);
    function draw(){
      const title=profile.lastChild.value;
      const current=accounts.find(a=>a.channel===personal&&a.title===title);
      controls.replaceChildren();
      if(current?.error)controls.append(errorNode(current.error));
      function action(label,step,extra=()=>({})){
        const control=button(label,()=>run(control,async()=>{
          if(title!==profile.lastChild.value)return;
          const result=step==='start'?await telegram('start',{profile:title}):
            await telegram('manage',{name:current.name,action:step,...extra()});
          if(result.dialogs){
            if(title!==profile.lastChild.value)return;
            const peers=input('Рабочий диалог','peer','',[['','Выберите диалог'],
              ...result.dialogs.map(d=>[d.peer,d.title+' · '+d.peer])]);
            const period=input('Период','days','1',[['1','Сутки'],['7','7 дней'],['30','30 дней']]);
            controls.replaceChildren(peers,period,el('small','До 50 последних сообщений. Файлы загружаются по запросу.'));
            action('Загрузить выбранную историю','history',()=>{
              if(!peers.lastChild.value)throw new Error('Выберите рабочий диалог.');
              return {peer:peers.lastChild.value,days:period.lastChild.value};
            });
            controls.append(button('Назад',draw));
            return;
          }
          if(current)Object.assign(current,result);
          else accounts.push(result);
          draw();
          if(result.error){
            if(step==='revoke'||(step==='dialogs'||step==='history')&&!result.verified)location.reload();
            return result.error;
          }
          if(step==='history'||step==='revoke'||result.step==='ready'){
            location.assign('/saures?tab=messengers');
            return;
          }
          return 'Состояние подключения обновлено.';
        }));
        controls.append(control);
      }
      const step=current?.step;
      if(step==='code'||step==='password'){
        const code=step==='code';
        const proof=input(code?'Тестовый код':'Тестовый пароль 2FA','proof','',
          [['','Выберите вариант'],[code?'00000':'demo-ok','Верный'],[code?'11111':'demo-error','Неверный']]);
        controls.append(proof);
        action(code?'Подтвердить код':'Подтвердить 2FA',step,()=>{
          if(!proof.lastChild.value)throw new Error('Выберите тестовое подтверждение.');
          return {proof:proof.lastChild.value};
        });
        action('Отменить вход','cancel');
      }else if(step==='ready'||step==='revoke'){
        controls.append(el('small',step==='ready'?'Подключено к имитатору':'Отзыв не подтверждён. Обмен остановлен.'));
        if(step==='ready')action('Выбрать рабочий диалог','dialogs');
        action('Отозвать сессию','revoke');
      }else action('Начать тестовый вход','start');
    }
    profile.addEventListener('change',draw);
    draw();
    return box;
  }

  async function open(selected,focusMessage){
    const sidebar=panel('Диалоги'),center=panel('Переписка'),side=panel('Связи');
    sidebar.classList.add('sc-inbox');
    center.classList.add('sc-chat');
    side.classList.add('sc-links');
    const info=el('p','Загрузка…','sc-chat-status');
    info.setAttribute('role','status');
    const grid=append(el('div',undefined,'sc-messengers'),sidebar,center,side);
    list.replaceChildren(append(el('div',undefined,'sc-title'),el('h1','Мессенджеры'),info),grid);
    let busy=false;
    const run=async (control,action)=>{
      if(busy||control.disabled)return;
      busy=true;
      control.disabled=true;
      info.textContent='Выполняется операция…';
      try{
        info.textContent=await action()||'';
      }catch(e){
        info.textContent=e.message;
      }finally{
        control.disabled=false;
        busy=false;
      }
    };
    const search=input('Поиск','search'),channel=input('Канал','channel','',channels);
    const unread=el('input');
    unread.type='checkbox';
    const items=el('div',undefined,'sc-stack');
    let dialogs,accounts;
    try{
      [dialogs,accounts]=await Promise.all([call('dialogs'),call('accounts')]);
    }catch(e){
      info.replaceChildren(errorNode(e.message));
      return;
    }
    const account=input('Аккаунт','account','',[['','Все аккаунты'],
      ...accounts.map(a=>[a.name,a.channel+' · '+a.title])]);
    const accountOf=d=>accounts.find(a=>a.name===d.account);
    const filters=append(el('div',undefined,'sc-stack'),search,channel,account,
      append(el('label',undefined,'sc-unread'),unread,'Только непрочитанные в CRM'));
    const profiles=await telegram('profiles').catch(()=>[]);
    let panelNode;
    if(profiles.length)sidebar.append(panelNode=personalPanel(profiles,accounts,run));
    search.lastChild.placeholder='Имя или аккаунт';
    filters.classList.add('sc-dialog-filters');
    items.classList.add('sc-dialogs');
    sidebar.append(filters,items);
    const filter=()=>{
      items.replaceChildren();
      const term=search.lastChild.value.trim().toLowerCase();
      for(const d of dialogs){
        if(channel.lastChild.value&&d.channel!==channel.lastChild.value)continue;
        if(account.lastChild.value&&d.account!==account.lastChild.value)continue;
        if(unread.checked&&!d.unread)continue;
        if(![d.title,d.peer,accountOf(d)?.title].join(' ').toLowerCase().includes(term))continue;
        const title=d.title||d.peer;
        const row=link(url(d.name),'');
        if(d.name===selected)row.setAttribute('aria-current','page');
        const badge=el('span',d.channel,'sc-network');
        badge.dataset.channel=d.channel;
        row.append(el('strong',title),badge);
        row.append(el('small',[accountOf(d)?.title,d.last].filter(Boolean).join(' · ')));
        if(d.unread){
          const count=el('span',d.unread,'sc-unread-count');
          count.setAttribute('aria-label','Новых в CRM · '+d.unread);
          row.append(count);
        }
        items.append(row);
      }
      if(!items.children.length)items.append(el('p','Диалогов нет.'));
    };
    filters.addEventListener('input',filter);
    dialogs.sort((a,b)=>String(b.last||'').localeCompare(String(a.last||'')));
    filter();
    const dialog=dialogs.find(d=>d.name===selected);
    if(!dialog){
      info.textContent=selected?'Диалог недоступен.':'';
      center.append(el('p',selected?'Нет доступа к переписке.':'Выберите диалог, чтобы открыть переписку.','sc-chat-empty'));
      side.append(el('p','Здесь появятся контрагент и связанные документы.'));
      return;
    }
    let detail;
    const name=dialog.name;
    center.replaceChildren(el('h2',dialog.title||dialog.peer),
      el('small',[dialog.channel,accountOf(dialog)?.title,dialog.peer].filter(Boolean).join(' · ')));
    const messages=el('div',undefined,'sc-thread');
    messages.tabIndex=0;
    messages.setAttribute('aria-label','История переписки');
    messages.setAttribute('role','region');
    const reply=el('p');
    const body=el('textarea');
    body.maxLength=4000;
    body.rows=3;
    body.placeholder='Введите сообщение';
    body.setAttribute('aria-label','Текст сообщения');
    const file=el('input');
    file.type='file';
    const filename=el('span','Прикрепить файл · до 5 МиБ');
    const attach=append(el('label',undefined,'sc-chat-file'),file,filename);
    function showFile(){
      remove.hidden=!file.files.length;
      filename.textContent=file.files[0]?.name||'Прикрепить файл · до 5 МиБ';
    }
    const remove=button('Убрать вложение',()=>{
      file.value='';
      showFile();
    });
    remove.hidden=true;
    file.addEventListener('change',showFile);
    let replyTo='',operation='',offset=0;
    const warning=el('div',undefined,'sc-stack');
    warning.setAttribute('role','alert');
    warning.hidden=true;
    const slot='saures:send:'+dialog.send_scope;
    const terminal=['Ошибка отправки','Отменено','Принято провайдером',
      'Сверено вручную: найдено в переписке','Сверено вручную: не найдено в переписке'];
    const pending=['Результат неизвестен','Отправляется'];

    function validResult(result){
      return typeof result?.name==='string'&&result.name.trim()&&
        (terminal.includes(result.status)||pending.includes(result.status));
    }

    function readOperation(){
      if(!/^[a-f0-9]{64}$/.test(dialog.send_scope))throw new Error();
      const saved=localStorage.getItem(slot);
      if(saved!==null&&!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(saved))throw new Error();
      return saved;
    }

    // Only the opaque scope and UUID survive a reload. Never persist the draft.
    function changeOperation(reserve){
      const update=()=>{
        if(readOperation()!==(operation||null))throw new Error();
        const next=reserve?(operation||requestId()):'';
        if(next)localStorage.setItem(slot,next);
        else localStorage.removeItem(slot);
        if(readOperation()!==(next||null))throw new Error();
        operation=next;
      };
      return navigator.locks?navigator.locks.request(slot,update):update();
    }

    function lockComposer(locked){
      body.readOnly=file.disabled=remove.disabled=locked;
    }

    function block(text,action){
      warning.replaceChildren(el('p',text));
      if(action)warning.append(action);
      warning.hidden=false;
      lockComposer(true);
      send.hidden=true;
    }

    function storageError(){
      block('Не удалось проверить сохранённую отправку. Проверьте доступ к хранилищу браузера и обновите страницу.');
    }

    function unlock(){
      warning.hidden=true;
      send.hidden=false;
      send.textContent=operation?'Повторить запрос с тем же идентификатором':'Отправить';
      lockComposer(false);
    }

    function resetReply(){
      replyTo='';
      reply.replaceChildren();
    }

    function clearDraft(){
      body.value=file.value='';
      showFile();
      resetReply();
    }

    function checkButton(){
      const check=button('Проверить отправку',()=>run(check,checkStatus));
      return check;
    }

    async function checkStatus(){
      let saved;
      try{
        saved=readOperation();
      }catch{
        storageError();
        return;
      }
      if(!saved&&!operation)return;
      if(!saved||(operation&&operation!==saved)){
        storageError();
        return;
      }
      operation=saved;
      block('Проверяем предыдущую отправку…');
      let result;
      try{
        result=await call('send_status',{name,operation});
      }catch{
        block('Статус отправки не подтверждён. Проверьте историю.',checkButton());
        return;
      }
      const status=result?.status;
      if(validResult(result)&&terminal.includes(status)){
        const fresh=button('Новое сообщение',()=>run(fresh,async()=>{
          try{
            await changeOperation(false);
          }catch{
            storageError();
            return;
          }
          clearDraft();
          unlock();
        }));
        block('Предыдущая отправка · '+status,fresh);
      }else if(status==='not_found'){
        const retry=button('Повторить с тем же идентификатором',()=>{
          if(busy)return;
          unlock();
          body.focus();
        });
        block('Запись пока не найдена. Для повтора введите прежние данные и заново выберите вложение.',retry);
      }else{
        block(validResult(result)?status:'Статус отправки не подтверждён.',checkButton());
      }
    }

    const send=button('Отправить',()=>run(send,async()=>{
      if(send.hidden)return;
      const selectedFile=file.files[0];
      if(!body.value.trim()&&!selectedFile)return 'Введите сообщение или выберите файл.';
      if(selectedFile&&(!selectedFile.size||selectedFile.size>maxSize))return 'Выберите файл размером от 1 Б до 5 МиБ.';
      if(selectedFile&&dialog.channel===personal&&body.value.length>1024)return 'Сократите подпись до 1024 символов.';
      lockComposer(true);
      try{
        const args={name,body:body.value,reply:replyTo};
        if(selectedFile){
          const reader=new FileReader();
          args.filename=selectedFile.name;
          args.content=await new Promise((resolve,reject)=>{
            reader.onload=()=>resolve(reader.result.split(',')[1]);
            reader.onerror=reader.onabort=()=>reject(new Error('Не удалось прочитать файл.'));
            reader.readAsDataURL(selectedFile);
          });
        }
        try{
          await changeOperation(true);
          args.operation=operation;
        }catch{
          storageError();
          return;
        }
        let result;
        try{
          result=await call('send',args);
          if(!validResult(result))throw new Error();
        }catch{
          block('Результат отправки неизвестен. Проверьте историю перед новой отправкой.',checkButton());
          send.hidden=false;
          send.textContent='Повторить запрос с тем же идентификатором';
          return 'Сервер не подтвердил результат отправки.';
        }
        if(pending.includes(result.status)){
          block(result.status,checkButton());
        }else{
          try{
            await changeOperation(false);
          }catch{
            storageError();
            return result.status;
          }
          unlock();
        }
        if(!['Ошибка отправки','Отменено'].includes(result.status))clearDraft();
        try{
          await refresh();
        }catch{
          return result.status+' · Не удалось обновить историю.';
        }
        return result.status;
      }finally{
        lockComposer(!warning.hidden);
      }
    }),'sc-primary');
    const more=button('Загрузить предыдущие',()=>run(more,load));
    const refreshButton=button('Обновить',()=>run(refreshButton,refresh));
    const watch=button('',()=>run(watch,async()=>{
      const result=await telegram('watch',{name,enabled:dialog.watching?0:1});
      await refresh();
      return result.error||(result.watching?'Автосинхронизация включена для новых сообщений.':'Автосинхронизация выключена.');
    }));
    watch.hidden=true;
    center.append(append(el('div',undefined,'sc-actions'),more,refreshButton,watch),messages);
    const composer=append(el('div',undefined,'sc-stack sc-chat-compose'),reply,body,attach,remove,send);
    composer.hidden=true;
    const unavailable=el('p','Отправка недоступна. Проверьте состояние аккаунта.');
    center.append(warning,composer,unavailable);
    const connections=el('div',undefined,'sc-stack sc-connections');
    const editor=el('div',undefined,'sc-stack sc-chat-editor');
    side.append(connections,editor);
    const linked={leads:new Set(),deals:new Set(),tasks:new Set()};

    function choose(doctype,save){
      const type=doctype==='CRM Lead'?'leads':'deals';
      const term=input('Поиск по названию или ID','search').lastChild;
      const results=el('div',undefined,'sc-stack');
      const find=button('Найти',()=>run(find,async()=>{
        const search=term.value.trim();
        const rows=doctype===cpType?await request('saures_crm.mail.lookup',{doctype,search},true):
          detail[type].map(r=>({name:r.name,title:r.lead_name||r.custom_saures_project||r.name}))
            .filter(r=>(r.title+' '+r.name).toLowerCase().includes(search.toLowerCase()));
        results.replaceChildren();
        for(const row of rows){
          const select=button(row.title+' · '+row.name,()=>run(select,async()=>{
            if(!confirm('Подтвердить связь с '+row.title+' · '+row.name+'?'))return;
            await save(row.name);
            editor.replaceChildren();
            await refresh();
          }));
          results.append(select);
        }
        if(!rows.length)results.append(el('p','Записей нет.'));
      }));
      editor.replaceChildren(el('h2',doctype===cpType?'Контрагент':doctype==='CRM Lead'?'Лид':'Сделка'),
        term,find,results);
      term.focus();
      find.click();
    }

    function task(row){
      const title=input('Название задачи','title').lastChild;
      const due=input('Срок','due_date').lastChild;
      const create=button('Создать задачу',()=>run(create,async()=>{
        if(!title.value.trim())return 'Введите название задачи.';
        await call('task',{name:row.name,title:title.value.trim(),due_date:due.value});
        editor.replaceChildren();
        await refresh();
      }));
      editor.replaceChildren(el('h2','Новая задача'),title,due,create);
      title.focus();
    }

    function render(row){
      const item=message(row);
      const actions=el('div',undefined,'sc-actions');
      if(row.direction==='out'&&row.status==='Результат неизвестен'){
        const review=button('Сверить отправку',()=>{
          const prompt=el('p','Проверьте переписку в мессенджере. Сверка только запишет ваш результат и снимет блокировку новой отправки.');
          const decide=(label,decision)=>{
            const control=button(label,()=>run(control,async()=>{
              const result=await call('reconcile',{name:row.name,decision});
              editor.replaceChildren();
              await refresh();
              return result.status;
            }));
            return control;
          };
          editor.replaceChildren(prompt,decide('Сообщение найдено','found'),
            decide('Сообщение не найдено','absent'),button('Отменить',()=>editor.replaceChildren()));
        });
        actions.append(review);
      }
      const active=accountOf(dialog);
      if(active?.enabled&&active.verified&&active.business_reply!==false&&(dialog.channel!==personal||profiles.length)&&row.external_id&&row.status!=='Удалено в Telegram')actions.append(button('Ответить',()=>{
        if(body.readOnly)return;
        replyTo=row.name;
        reply.replaceChildren('Ответ · '+(row.body||row.attachment||'').slice(0,80),
          button('Отменить',()=>{if(!body.readOnly)resetReply();}));
        body.focus();
      }));
      for(const [key,label,doctype] of [['lead','Лид','CRM Lead'],['deal','Сделка','CRM Deal']]){
        if(row[key])linked[key+'s'].add(row[key]);
        if(detail?.can_write&&!row.task)actions.append(button(row[key]?'Изменить · '+label+' '+row[key]:'Связать · '+label,
          ()=>choose(doctype,target=>call('link',{name:row.name,doctype,target}))));
      }
      if(row.task){
        linked.tasks.add(row.task);
        actions.append(nativeLink('tasks',row.task,'Задача · '+row.task));
      }else if(detail?.can_create_task)actions.append(button('Создать задачу',()=>task(row)));
      if(actions.children.length)item.append(actions);
      return item;
    }

    async function load(){
      const rows=await call('thread',{name,offset});
      const oldHeight=messages.scrollHeight;
      messages.prepend(...rows.map(render));
      messages.scrollTop=messages.scrollHeight-oldHeight;
      if(!offset){
        dialog.unread=0;
        filter();
      }
      offset+=rows.length;
      more.hidden=rows.length<50;
      for(const [key,label] of [['leads','Лиды'],['deals','Сделки'],['tasks','Задачи']]){
        const section=connections.querySelector('.sc-'+key);
        section.replaceChildren(el('h2',label));
        for(const id of linked[key])section.append(nativeLink(key,id,id));
        if(!linked[key].size)section.append(el('small','Нет связей в загруженных сообщениях.'));
      }
    }

    async function refresh(initial=false){
      composer.hidden=true;
      unavailable.hidden=false;
      if(!initial)[dialogs,accounts]=await Promise.all([call('dialogs'),call('accounts')]);
      if(!initial&&panelNode){
        const updated=personalPanel(profiles,accounts,run);
        updated.open=panelNode.open;
        updated.querySelector('select').value=panelNode.querySelector('select').value;
        updated.querySelector('select').dispatchEvent(new Event('change'));
        panelNode.replaceWith(updated);
        panelNode=updated;
      }
      const current=dialogs.find(d=>d.name===name);
      if(!current)throw new Error('Диалог недоступен.');
      if(current.send_scope!==dialog.send_scope)throw new Error('Сеанс изменился. Обновите страницу.');
      Object.assign(dialog,current);
      const active=accountOf(dialog);
      filter();
      detail=null;
      connections.replaceChildren(el('h2','Контрагент'));
      if(dialog.cp){
        const d=detail=await request(api+'get_counterparty',{name:dialog.cp});
        const cp=d.counterparty;
        connections.append(link(cpUrl(cp.name),cp.display_name),el('p',[cp.phone,cp.email].filter(Boolean).join(' · ')));
        for(const contact of d.contacts){
          connections.append(nativeLink('contacts',contact.name,[[contact.first_name,contact.last_name].filter(Boolean).join(' ')||contact.name,
            contact.mobile_no,contact.phone,contact.email_id].filter(Boolean).join(' · ')));
        }
        for(const [type,label] of [['lead','Создать лид'],['deal','Создать сделку']]){
          if(d['can_create_'+type])connections.append(link(cpUrl(cp.name)+'&new='+type,label));
        }
      }else{
        connections.append(el('p','Контрагент не выбран.'));
        if(canCreate)connections.append(link('/saures?create=1','Создать контрагента'));
      }
      if(!detail||detail.can_write)connections.append(button(dialog.cp?'Изменить связь':'Выбрать контрагента',
        ()=>choose(cpType,cp=>call('bind',{name,cp}))));
      for(const key of Object.keys(linked)){
        linked[key].clear();
        connections.append(el('div',undefined,'sc-stack sc-'+key));
      }
      offset=0;
      messages.replaceChildren();
      if(initial&&focusMessage){
        more.hidden=true;
        const row=await request('saures_crm.timeline.message',{dialog:name,name:focusMessage},true);
        messages.append(render(row),link(url(name),'Открыть весь диалог'));
      }else{
        await load();
      }
      composer.hidden=!(active?.enabled&&active.verified&&active.business_reply!==false&&(dialog.channel!==personal||profiles.length));
      watch.hidden=dialog.channel!==personal||composer.hidden;
      watch.textContent=dialog.watching?'Остановить автосинхронизацию':'Включить автосинхронизацию новых сообщений';
      watch.setAttribute('aria-pressed',String(!!dialog.watching));
      unavailable.textContent=active?.business_reply===false&&active.enabled
        ?'Telegram Business не разрешает этому боту отвечать.'
        :'Отправка недоступна. Проверьте состояние аккаунта.';
      unavailable.hidden=!composer.hidden;
      if(!messages.childElementCount)messages.append(el('p','История пока пуста.'));
      else messages.scrollTop=messages.scrollHeight;
      if(initial||!warning.hidden)await checkStatus();
    }
    await run(refreshButton,()=>refresh(true));
    if(dialog.channel===personal&&profiles.length){
      const idle=()=>!busy&&!document.hidden&&!body.value&&!file.files.length&&!replyTo&&warning.hidden&&
        !editor.children.length&&!messages.querySelector('.sc-preview:not([hidden])')&&offset<=50&&
        messages.scrollHeight-messages.clientHeight-messages.scrollTop<12;
      const timer=setInterval(async()=>{
        if(!center.isConnected){clearInterval(timer);return;}
        if(!dialog.watching||!idle())return;
        try{
          const latest=(await call('dialogs')).find(d=>d.name===name);
          if(center.isConnected&&idle()&&(!latest?.watching||latest.unread||latest.last!==dialog.last)){
            await run(refreshButton,refresh);
          }
        }catch{ /* Keep the thread and any draft during a temporary disconnect. */ }
      },15000);
    }
  }
  return {open,historyPanel};
}

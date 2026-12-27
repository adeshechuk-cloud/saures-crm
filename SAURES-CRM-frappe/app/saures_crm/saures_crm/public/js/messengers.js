function messengerUI({request,el,append,button,link,nativeLink,errorNode,requestId,input,list,api,canCreate}){
  const call=(method,args)=>request('saures_crm.messenger.'+method,args,true);
  const url=name=>'/saures?tab=messengers&dialog='+encodeURIComponent(name);
  const cpUrl=name=>'/saures?counterparty='+encodeURIComponent(name);
  const cpType='Saures Counterparty';
  const attachmentLabels={document:'Документ',photo:'Фото',image:'Изображение',audio:'Аудио',
    video:'Видео',voice:'Голосовое сообщение',file:'Файл'};
  const channels=[['','Все каналы'],['Telegram','Telegram'],['MAX','MAX']];
  const panel=title=>append(el('section',undefined,'sc-panel sc-stack'),el('h2',title));

  function message(row){
    const label=[row.stamp,row.direction==='in'?'Входящее':'Исходящее',row.status,
      row.edited&&'Изменено'].filter(Boolean).join(' · ');
    const item=append(el('article',undefined,row.direction==='out'?'sc-event sc-out':'sc-event'),el('small',label));
    if(row.reply)item.append(el('small','Ответ на '+row.reply));
    item.append(el('p',row.body||''));
    if(row.attachment){
      const attachment=row.attachment.split(', ').map(type=>attachmentLabels[type]||type).join(', ');
      item.append(el('small','Вложение · '+attachment));
    }
    return item;
  }

  function historyPanel(name){
    const section=panel('Мессенджеры');
    const loading=el('p','Загрузка переписки…');
    section.append(loading);
    call('history',{doctype:cpType,name}).then(rows=>{
      loading.remove();
      for(const row of rows){
        const title=[row.channel,row.account,row.title].filter(Boolean).join(' · ');
        section.append(append(message(row),link(url(row.dialog),title)));
      }
      if(!rows.length)section.append(el('p','Связанных сообщений пока нет.'));
    }).catch(e=>loading.replaceWith(errorNode(e.message)));
    return section;
  }

  async function open(selected){
    const sidebar=panel('Диалоги'),center=panel('Переписка'),side=panel('Связи');
    const info=el('p','Загрузка…');
    info.setAttribute('role','status');
    const grid=append(el('div',undefined,'sc-messengers'),sidebar,center,side);
    list.replaceChildren(el('h1','Мессенджеры'),info,grid);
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
    sidebar.append(filters,items);
    const filter=()=>{
      items.replaceChildren();
      const term=search.lastChild.value.trim().toLowerCase();
      for(const d of dialogs){
        if(channel.lastChild.value&&d.channel!==channel.lastChild.value)continue;
        if(account.lastChild.value&&d.account!==account.lastChild.value)continue;
        if(unread.checked&&!d.unread)continue;
        if(![d.title,d.peer,accountOf(d)?.title].join(' ').toLowerCase().includes(term))continue;
        const row=link(url(d.name),d.title||d.peer);
        if(d.name===selected)row.setAttribute('aria-current','page');
        row.append(el('small',[d.channel,accountOf(d)?.title,d.last,d.unread&&'Новых в CRM · '+d.unread]
          .filter(Boolean).join(' · ')));
        items.append(row);
      }
      if(!items.children.length)items.append(el('p','Диалогов нет.'));
    };
    filters.addEventListener('input',filter);
    dialogs.sort((a,b)=>String(b.last||'').localeCompare(String(a.last||'')));
    filter();
    const dialog=dialogs.find(d=>d.name===selected);
    if(!dialog){
      info.textContent=selected?'Диалог недоступен.':'Выберите диалог.';
      return;
    }
    let detail;
    const name=dialog.name;
    center.replaceChildren(el('h2',dialog.title||dialog.peer),
      el('small',[dialog.channel,accountOf(dialog)?.title,dialog.peer].filter(Boolean).join(' · ')));
    const messages=el('div',undefined,'sc-thread');
    const reply=el('p');
    const body=el('textarea');
    body.maxLength=4000;
    body.rows=3;
    body.placeholder='Введите сообщение';
    body.setAttribute('aria-label','Текст сообщения');
    let replyTo='',operation='',offset=0;
    function resetReply(){
      replyTo='';
      reply.replaceChildren();
      operation='';
    }
    const send=button('Отправить',()=>run(send,async()=>{
      if(!body.value.trim())return 'Введите сообщение.';
      body.readOnly=true;
      operation ||= requestId();
      try{
        const result=await call('send',{name,body:body.value,operation,reply:replyTo});
        if(result.status==='Ошибка отправки'||result.status==='Отменено'){
          operation='';
          return result.status;
        }
        body.value='';
        resetReply();
        await refresh();
        return result.status;
      }finally{
        body.readOnly=false;
      }
    }),'sc-primary');
    body.addEventListener('input',()=>{operation='';});
    const more=button('Загрузить предыдущие',()=>run(more,load));
    const refreshButton=button('Обновить',()=>run(refreshButton,refresh));
    center.append(append(el('div',undefined,'sc-actions'),more,refreshButton),messages);
    const composer=append(el('div',undefined,'sc-stack'),reply,body,send);
    const unavailable=el('p','Отправка недоступна. Проверьте состояние аккаунта.');
    center.append(composer,unavailable);
    const connections=el('div',undefined,'sc-stack');
    const editor=el('div',undefined,'sc-stack');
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
      if(!composer.hidden&&row.external_id)actions.append(button('Ответить',()=>{
        if(body.readOnly)return;
        replyTo=row.name;
        operation='';
        reply.replaceChildren('Ответ · '+(row.body||row.attachment||'').slice(0,80),button('Отменить',resetReply));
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
      if(!initial)[dialogs,accounts]=await Promise.all([call('dialogs'),call('accounts')]);
      const current=dialogs.find(d=>d.name===name);
      composer.hidden=true;
      if(!current)throw new Error('Диалог недоступен.');
      Object.assign(dialog,current);
      const active=accountOf(dialog);
      composer.hidden=!(active?.enabled&&active.verified);
      unavailable.hidden=!composer.hidden;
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
      await load();
      if(!offset)messages.append(el('p','История пока пуста.'));
      else messages.scrollTop=messages.scrollHeight;
    }
    await run(refreshButton,()=>refresh(true));
  }
  return {open,historyPanel};
}

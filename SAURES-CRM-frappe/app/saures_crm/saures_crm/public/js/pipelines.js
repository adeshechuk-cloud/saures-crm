/* Shared by the native CRM home page and SAURES pipeline views. */
function summarizePipeline(dt,p,totals) {
  const lead = 'CRM Lead', deal = 'CRM Deal';
  const money = amount => Number(amount).toLocaleString('ru-RU',{maximumFractionDigits:2});
  const byStage = new Map();
  const amounts = new Map();
  const wonGroups = new Set();
  let count=0, converted=0, lost=0, won=0;
  for (const row of totals) {
    const stage = p.stages.find(s=>s.name===row.status);
    if (!stage) continue;
    const n = Number(row.count);
    count += n;
    if (row.converted) converted+=n;
    if (stage.type==='Lost') lost+=n;
    if (stage.type==='Won') won+=n;
    byStage.set(row.status,(byStage.get(row.status)||0)+n);
    if (dt===deal && stage.type!=='Lost') {
      const group = (stage.type==='Won'?'Успешные сделки':'Активные сделки')+' · '+(row.currency||'—');
      if (stage.type==='Won') wonGroups.add(group);
      amounts.set(group,(amounts.get(group)||0)+Number(row.amount||0));
    }
  }
  const text = [count+' записей'];
  if (dt===lead) text.push('Конверсия '+(count?money(converted/count*100):'0')+' %');
  else text.push('Проиграно '+lost,...Array.from(amounts,([k,v])=>k+' '+money(v)));
  return {text:text.join(' · '),byStage,count,lost,won,converted,amounts,wonGroups};
}

function pipelineUI({request, el, append, button, input, formContainer, nativeLink, errorNode,
                     appendExtraFields, list, linkedForm, canLeave, canCreate}) {
  const api = 'saures_crm.pipelines.';
  const lead = 'CRM Lead', deal = 'CRM Deal';
  const titles = {[lead]: 'Лиды', [deal]: 'Сделки'};
  const semantic = {Open:'Открыт', Ongoing:'В работе', 'On Hold':'Приостановлен', Won:'Успех', Lost:'Отказ'};
  // The standalone /saures view has no Vue translator. Keep IDs and edited labels intact.
  const stageNames = new Map(Object.entries({
    New:'Новый', Contacted:'Связались', Nurture:'В работе', Qualified:'Квалифицирован',
    Converted:'Конвертирован', Unqualified:'Нецелевой', Junk:'Спам',
    Qualification:'Квалификация', 'Demo/Making':'Демонстрация',
    'Proposal/Quotation':'Коммерческое предложение', Negotiation:'Переговоры',
    'Ready to Close':'Готова к закрытию', Won:'Успешная сделка', Lost:'Проигранная сделка'
  }));
  const label = s => s.custom_saures_label && s.custom_saures_label !== s.name
    ? s.custom_saures_label : stageNames.get(s.name) || s.name;
  const available = p => p.stages.filter(s => !s.custom_saures_archived);
  const opening = p => available(p).filter(s => !['Won','Lost'].includes(s.type));
  const byType = dt => catalog.pipelines.filter(p => p.kind === dt);
  const choices = items => items.map(p => [p.name,p.title]);
  const active = dt => byType(dt).filter(p => p.active);
  const tab = new URLSearchParams(location.search).get('tab');
  const key = dt => 'saures-pipeline-'+dt;
  const selected = dt => active(dt).find(p => p.name === sessionStorage.getItem(key(dt))) ||
                           active(dt).find(p => p.is_default);
  const control = (title,name,value,items,required=true) => input(title,name,value,items,required);
  const val = (form,name) => form.elements.namedItem(name).value;
  const money = amount => Number(amount).toLocaleString('ru-RU',{maximumFractionDigits:2});
  const currencyText = (amount,currency) => {
    const code = String(currency||'').toUpperCase();
    const symbols = {RUB:'₽',USD:'$',EUR:'€',KZT:'₸',CNY:'¥'};
    return money(amount)+(symbols[code] ? ' '+symbols[code] : (currency ? ' '+currency : ''));
  };
  const options = (select, items) => select.replaceChildren(...items.map(([k,v]) => new Option(v,k)));
  let catalog;

  function pick(grid, dt, pipeline, status, allowed, onChange) {
    const pipe = control('Воронка','pipeline',pipeline,choices(active(dt)));
    const stage = control('Этап','status','',[]);
    const select = pipe.querySelector('select'), target = stage.querySelector('select');
    function update() {
      const p = active(dt).find(item => item.name === select.value);
      options(target, [['','Выберите этап'], ...allowed(p).map(s => [s.name,label(s)])]);
      if (onChange) onChange(p);
    }
    select.onchange = update;
    grid.append(pipe,stage);
    update();
    if (status) target.value = status;
    return target;
  }

  async function loadStages(form,select,submit,type) {
    try {
      catalog = await request(api+'catalog');
      if (!form.isConnected) return;
      const dt = type === 'lead' ? lead : deal;
      const p = selected(dt);
      const grid = select.closest('.sc-form-grid');
      select.closest('label').remove();
      const target = pick(grid,dt,p.name,opening(p)[0]?.name,opening,
                          item => sessionStorage.setItem(key(dt),item.name));
      target.disabled = false;
      submit.disabled = Boolean(submit.dataset.loadingFields);
    } catch (error) {
      form.prepend(errorNode(error.message));
    }
  }

  function stageEditor(dt, item) {
    const block = el('fieldset',undefined,'sc-stage');
    const types = {...semantic, Won: dt === lead ? 'Конвертирован' : 'Выиграна'};
    const name = control('Название','stage_title',item.custom_saures_label || item.name);
    const type = control('Семантика','type',item.type,Object.entries(types));
    type.querySelector('select').disabled = Boolean(item.name);
    const color = control('Цвет','color',item.color,catalog.colors.map(c => [c,c]));
    const state = control('Состояние','archived',item.custom_saures_archived,[[0,'Активен'],[1,'Архив']]);
    const order = control('Порядок','position',item.position);
    const number = order.querySelector('input');
    Object.assign(number,{type:'number',min:0,step:1});
    block.append(name,type,color,order,state);
    if (dt === deal) {
      const probability = control('Вероятность, %','probability',item.probability);
      Object.assign(probability.querySelector('input'),{type:'number',min:0,max:100,step:'any'});
      block.append(probability);
    }
    if (!item.name) block.append(button('Убрать',()=>block.remove()));
    block.read = () => {
      const value = key => block.querySelector('[name="'+key+'"]').value;
      const result = {name:item.name,custom_saures_label:value('stage_title'),type:value('type'),
                      color:value('color'),position:Number(value('position')),
                      custom_saures_archived:Number(value('archived'))};
      if (dt === deal) result.probability = Number(value('probability'));
      return result;
    };
    return block;
  }

  function editPipe(dt, p) {
    const initial = ['Open','Won','Lost'].map((type,i) => ({
      type, color:['blue','green','red'][i], position:i+1, custom_saures_archived:0,
      custom_saures_label:['Первичный контакт',dt === lead ? 'Конвертирован' : 'Успех','Отказ'][i],
      probability:i === 1 ? 100 : 0
    }));
    const stages = el('div',undefined,'sc-stack sc-wide');
    const save = async (v, _duplicates, confirmed) => {
      const data = {kind:dt,name:p?.name,modified:p?.modified,title:v.title,description:v.description,
                    position:Number(v.order),active:Number(v.active),is_default:Number(v.is_default),
                    target_pipeline:v.target_pipeline,target_status:v.target_status,
                    stages:Array.from(stages.children,s => s.read())};
      await request(api+'save_pipeline',{data},true);
      confirmed();
      await refresh();
    };
    const form = formContainer(p ? p.title : 'Новая воронка',settings,save,grid => {
      const order = control('Порядок','order',p?.position ?? byType(dt).length+1);
      Object.assign(order.querySelector('input'),{type:'number',min:0,step:1});
      grid.append(control('Название','title',p?.title),order,
        control('Доступность','active',p?.active ?? 1,[[1,'Активна'],[0,'Архив']]),
        control('По умолчанию','is_default',p?.is_default ?? 0,[[0,'Нет'],[1,'Да']]),
        control('Описание','description',p?.description,null,false));
      if (dt === lead) {
        const target = control('Конвертация в','target_pipeline',p?.target_pipeline,
          [['','Воронка по умолчанию'],...choices(active(deal))],false);
        const start = control('Начальный этап сделки','target_status','',[],false);
        const select = target.querySelector('select'), status = start.querySelector('select');
        select.onchange = () => {
          const dest = active(deal).find(x => x.name === select.value);
          options(status,[['','Первый открытый'],...(dest ? opening(dest).map(s=>[s.name,label(s)]) : [])]);
        };
        select.onchange();
        status.value = p?.target_status || '';
        grid.append(target,start);
      }
      for (const s of p?.stages || initial) stages.append(stageEditor(dt,s));
      grid.append(el('h2','Этапы','sc-wide'),stages,button('Добавить этап',()=>{
        stages.append(stageEditor(dt,{...initial[0],custom_saures_label:'',position:stages.children.length+1}));
      }));
      grid.append(el('p','Перед архивированием перенесите записи и измените правила конвертации.','sc-wide'));
    });
    list.replaceChildren(form);
  }

  async function settings() {
    if (!catalog.manage) return list.replaceChildren(errorNode('Доступно системному администратору.'));
    const panel = el('div',undefined,'sc-pipe-settings');
    for (const dt of [lead,deal]) {
      const section = el('section',undefined,'sc-panel');
      section.append(append(el('div',undefined,'sc-admin-head'),el('h2',titles[dt]),
        button('Создать воронку',()=>editPipe(dt), 'sc-primary')));
      for (const p of byType(dt)) {
        const heading = append(el('div',undefined,'sc-admin-head'),button(p.title,()=>editPipe(dt,p)));
        if (p.is_default) heading.append(el('span','По умолчанию','sc-category'));
        if (!p.active) heading.append(el('span','Архив','sc-category'));
        const stages = el('div',undefined,'sc-stage-tags');
        for (const stage of available(p)) {
          const tag = el('span',label(stage));
          tag.dataset.state = stage.type;
          stages.append(tag);
        }
        section.append(append(el('div',undefined,'sc-pipe-entry'),heading,
          el('p','Порядок · '+p.position+'   /   Этапов · '+available(p).length),stages,
          el('small','Создана '+p.creation+' · Изменена '+p.modified)));
      }
      panel.append(section);
    }
    const dictionaries = el('div',undefined,'sc-dictionaries');
    list.replaceChildren(append(el('div',undefined,'sc-title'),el('h1','Воронки CRM')),panel,dictionaries);
    const dicts = await request(api+'options');
    const names = {'CRM Lead Source':'Источники','CRM Lost Reason':'Причины проигрыша',
                   'Saures Counterparty Category':'Категории контрагентов'};
    for (const [doctype,values] of Object.entries(dicts)) {
      const form = el('form',undefined,'sc-toolbar');
      const add = el('button','Добавить');
      form.append(control(names[doctype],'value',''),add);
      form.onsubmit = async event => {
        event.preventDefault();
        add.disabled = true;
        try {
          await request(api+'add_option',{doctype,value:val(form,'value')},true);
          await settings();
        } catch (e) {form.append(errorNode(e.message));add.disabled=false;}
      };
      const tags = el('div',undefined,'sc-stage-tags');
      for (const value of values) tags.append(el('span',value));
      dictionaries.append(append(el('section',undefined,'sc-panel'),form,tags));
    }
  }

  function transfer(dt,p,row,convert,done) {
    const candidates = convert ? active(deal).filter(d=>opening(d).length) : [];
    const dest = convert ? candidates.find(d=>d.name===p.target_pipeline) ||
      candidates.find(d=>d===selected(deal)) || candidates[0] : p;
    const save = async (v, _duplicates, confirmed) => {
      if (convert) {
        const name = await request('crm.fcrm.doctype.crm_lead.crm_lead.convert_to_deal',
          {lead:row.name,deal:{status:v.status},pipeline:v.pipeline,extra_values:v.extra_values,
           if_converted:'Return Existing'},true);
        if (typeof name !== 'string' || !name.trim()) throw new Error('Создание сделки не подтверждено.');
        confirmed();
        sessionStorage.setItem(key(deal),v.pipeline);
        location.assign('/crm/deals/'+encodeURIComponent(name));
      } else {
        const moved = await request(api+'move',{doctype:dt,name:row.name,modified:row.modified,
          pipeline:v.pipeline,status:v.status},true);
        if (moved?.name !== row.name) throw new Error('Перемещение не подтверждено.');
        confirmed();
        sessionStorage.setItem(key(dt),v.pipeline);
        done(row.name);
      }
    };
    const form = formContainer(convert?'Конвертировать лид':'Переместить запись',done,save,(grid,submit)=>{
      const title = row.lead_name || row.custom_saures_project || row.name;
      const stage = p.stages.find(s=>s.name===row.status);
      grid.append(append(el('div',undefined,'sc-wide sc-transfer-summary'),
        el('strong',title),el('span',[row.name,p.title,stage && label(stage)].filter(Boolean).join(' · '))));
      const allowed = item => convert || item !== p ? opening(item) :
        available(item).filter(s=>dt === deal || s.type !== 'Won');
      const target = convert && opening(dest).find(s=>s.name===p.target_status);
      const status = convert ? target?.name || opening(dest)[0]?.name : row.status;
      pick(grid,convert?deal:dt,dest.name,status,allowed);
      if (convert) appendExtraFields(grid,submit,deal);
      if (!convert && dt === deal) grid.append(el('p','При проигрыше укажите причину в карточке сделки.','sc-wide'));
    });
    list.replaceChildren(form);
  }

  function renderMetrics(stats,dt,summary) {
    const metric = (title, value, tone='') =>
      append(el('div',undefined,'sc-metric '+tone),el('span',title),el('strong',value));
    if (dt === lead) {
      const rate = summary.count ? 100 * summary.converted / summary.count : 0;
      stats.replaceChildren(
        metric('Всего лидов',summary.count),
        metric('В работе и новые',summary.count-summary.won-summary.lost,'sc-active'),
        metric('Конвертированы',summary.converted,'sc-won'),
        metric('Конверсия',rate.toLocaleString('ru-RU',{maximumFractionDigits:2})+' %'),
        metric('Отказы',summary.lost)
      );
      return;
    }
    const activeCount = Math.max(0,summary.count-summary.lost-summary.won);
    stats.replaceChildren(metric('Активные сделки',activeCount));
    const activeAmounts = Array.from(summary.amounts).filter(([title])=>title.startsWith('Активные сделки'));
    const wonAmounts = Array.from(summary.amounts).filter(([title])=>title.startsWith('Успешные сделки'));
    const amountValue = entries => entries.map(([title,amount])=>currencyText(amount,title.split(' · ')[1])).join(' / ') || '0';
    stats.append(metric('Сумма активных сделок',amountValue(activeAmounts),'sc-active'));
    stats.append(metric('Успешные сделки',summary.won));
    stats.append(metric('Сумма успешных сделок',amountValue(wonAmounts),'sc-won'));
    stats.append(metric('Проигранные сделки',summary.lost));
  }

  async function dashboard() {
    const form = el('form',undefined,'sc-toolbar');
    const pipelineOptions = () => [['','Все'],...catalog.pipelines.map(p=>[p.name,titles[p.kind]+' · '+p.title])];
    const fields = [control('Воронка','pipeline','',pipelineOptions(),false),
                    control('Ответственный','owner','',null,false)];
    for (const [name,title] of [['start','С'],['end','По']]) {
      const field = control(title,name,'',null,false);
      field.querySelector('input').type='date';
      fields.push(field);
    }
    form.classList.add('sc-report-filter');
    form.append(...fields,el('button','Показать','sc-primary'));
    const body = el('div',undefined,'sc-reports');
    const heading = append(el('div',undefined,'sc-title'),el('h1','Статистика воронок'),
      button('Обновить',()=>form.requestSubmit()));
    const note = el('p','Период учитывает дату создания. Конверсия — доля лидов, преобразованных в сделки. Суммы после скидок показаны по валютам.','sc-report-note');
    list.replaceChildren(heading,form,body,note);
    let revision = 0;
    async function load(event) {
      event?.preventDefault();
      const requestId = ++revision;
      const args = Object.fromEntries(new FormData(form));
      body.setAttribute('aria-busy','true');
      try {
        const [data, latest] = await Promise.all([
          request(api+'dashboard',args), event ? request(api+'catalog') : catalog
        ]);
        if (requestId !== revision) return;
        if (event) {
          const select = form.elements.namedItem('pipeline');
          const selection = select.value;
          catalog = latest;
          options(select,pipelineOptions());
          select.value = selection;
          if (select.selectedIndex < 0) select.value = '';
        }
        body.replaceChildren();
        for (const p of catalog.pipelines.filter(p=>!args.pipeline||p.name===args.pipeline)) {
          if (!Array.isArray(data[p.kind])) continue;
          const summary = summarizePipeline(p.kind,p,data[p.kind].filter(r=>r.custom_saures_pipeline===p.name));
          const stats = el('div',undefined,'sc-metrics');
          renderMetrics(stats,p.kind,summary);
          const title = append(el('div',undefined,'sc-admin-head'),el('h2',titles[p.kind]),
            el('span',p.title,'sc-category'));
          const chart = el('ul',undefined,'sc-stage-chart');
          chart.setAttribute('aria-label',titles[p.kind]+' по этапам');
          for (const stage of p.stages) {
            const count = summary.byStage.get(stage.name)||0;
            if (stage.custom_saures_archived && !count) continue;
            const share = summary.count ? count / summary.count * 100 : 0;
            const bar = el('span');
            bar.style.width = share+'%';
            const track = append(el('div',undefined,'sc-bar'),bar);
            track.setAttribute('aria-hidden','true');
            const row = append(el('li'),el('span',label(stage)+(stage.custom_saures_archived?' · Архив':'')),
              el('strong',count),el('small',share.toLocaleString('ru-RU',{maximumFractionDigits:1})+' %'),track);
            row.dataset.state = stage.type;
            chart.append(row);
          }
          body.append(append(el('section',undefined,'sc-panel'),title,stats,
            el('h3','Распределение по этапам'),chart));
        }
        if (!body.children.length) body.append(el('p','Нет доступных воронок.'));
      } catch (e) {
        if (requestId === revision) body.replaceChildren(errorNode(e.message));
      } finally {
        if (requestId === revision) body.setAttribute('aria-busy','false');
      }
    }
    form.onsubmit = load;
    await load();
  }

  async function board(dt, movedName) {
    const p = selected(dt);
    if (!p) return list.replaceChildren(errorNode('Нет доступных воронок.'));
    const toolbar = el('form',undefined,'sc-toolbar');
    const stage = control('Этап','status','',[['','Все'],...available(p).map(s=>[s.name,label(s)])],false);
    const pipeline = control('Воронка','pipeline',p.name,choices(active(dt)));
    pipeline.querySelector('select').onchange = e => {
      sessionStorage.setItem(key(dt),e.target.value);
      board(dt);
    };
    const sort = control('Сортировка','sort','modified',[['modified','Изменено'],['creation','Создано'],
      ['name','ID'],[dt===lead?'lead_name':'custom_saures_project','Название']]);
    const filter = control('Поле','field','',[['','Все поля']],false);
    const extra = el('div',undefined,'sc-actions');
    const advanced = el('div',undefined,'sc-pipeline-advanced');
    const search = control('Поиск','q','',null,false);
    const body = el('div');
    const stats = el('div',undefined,'sc-metrics');
    let page = 1, storedView = sessionStorage.getItem(key(dt)+'-view'), kanban = storedView ? storedView === 'kanban' : dt === deal;
    let current, pending, definitions;
    const view = button(kanban?'Список':'Канбан',()=>{
      kanban=!kanban;
      view.textContent=kanban?'Список':'Канбан';
      sessionStorage.setItem(key(dt)+'-view',kanban?'kanban':'list');
      render();
    });
    const heading = append(el('div',undefined,'sc-title'),el('h1',titles[dt]),view);
    if (canCreate && catalog.can_create.includes(dt)) heading.append(button(dt===lead?'Создать лид':'Создать сделку',()=>{
      location.assign('/saures?new='+ (dt===lead?'lead':'deal'));
    },'sc-primary'));
    const owner = control('Ответственный','owner','',null,false);
    const advancedToggle = button('Фильтры',()=>{
      const open = advanced.hidden;
      advanced.hidden = !open;
      advancedToggle.setAttribute('aria-expanded',String(open));
    });
    advanced.hidden = true;
    advanced.append(stage,sort,control('Порядок','direction','desc',[['desc','↓'],['asc','↑']]),filter,extra);
    toolbar.classList.add('sc-pipeline-toolbar');
    toolbar.append(view, pipeline, owner, search, advancedToggle, advanced, el('button','Показать'));
    search.classList.add('sc-pipeline-search');
    list.replaceChildren(heading,toolbar,stats,body);
    const done = name => board(dt,name);
    function render() {
      if (!current) return;
      const summary = summarizePipeline(dt,p,current.totals);
      renderMetrics(stats,dt,summary);
      const columns = new Map();
      const layout = el('div',undefined,kanban?'sc-board sc-pipeline-board':'sc-stack sc-pipeline-list');
      let register;
      if (dt === lead && !kanban) {
        layout.className = 'sc-table-wrap sc-lead-list';
        const header = el('tr');
        for (const title of ['Лид','Контрагент','Этап','Ответственный','Создан','Действия']) {
          const cell = el('th',title);
          cell.scope = 'col';
          header.append(cell);
        }
        register = el('tbody');
        layout.append(append(el('table'),append(el('thead'),header),register));
        if (!current.rows.length) {
          const empty = el('td','Лиды не найдены');
          empty.colSpan = 6;
          register.append(append(el('tr'),empty));
        }
      }
      if (kanban) {
        for (const s of available(p)) {
          if (val(toolbar,'status') && val(toolbar,'status')!==s.name) continue;
          const col = el('section',undefined,'sc-panel sc-pipeline-column');
          const stageTotals = current.totals.filter(row=>row.status===s.name && dt===deal);
          const stageSum = stageTotals.map(row=>currencyText(row.amount||0,row.currency)).join(' / ');
          col.append(append(el('div',undefined,'sc-pipeline-column-head'),el('h2',label(s)),el('strong',String(summary.byStage.get(s.name)||0)),el('span',stageSum)));
          col.style.setProperty('--sc-stage-color',s.color||'#1255a4');
          columns.set(s.name,col);
          layout.append(col);
        }
      }
      let movedCard;
      for (const row of current.rows) {
        const s = p.stages.find(x=>x.name===row.status) || {name:row.status,type:'Unknown'};
        const name = row.lead_name || row.custom_saures_project || row.custom_saures_counterparty || row.name;
        const organization = row.organization_name || row.organization || row.counterparty_name || row.custom_saures_counterparty || row.customer;
        const ownerName = row.lead_owner || row.deal_owner || '';
        const dateText = String(row.creation || '').slice(0,10).split('-').reverse().join('.');
        const item = register ? el('tr') : el('article',undefined,'sc-event sc-pipeline-card');
        const title = nativeLink(tab,row.name,name);
        if (row.name === movedName) movedCard = title;
        let details = item;
        let commands = item;
        if (register) {
          details = append(el('td'),title,el('small',row.name,'sc-id'));
          commands = el('td');
          const stage = el('span',label(s),'sc-category');
          stage.dataset.state = s.type;
          item.append(details,el('td',organization || '—'),append(el('td'),stage),
            el('td',ownerName || '—'),el('td',dateText || '—'),commands);
        } else {
          item.append(title);
          if (organization && organization !== name) item.append(el('p',organization,'sc-pipeline-org'));
          if (dt === deal) {
            item.append(el('strong',currencyText(row.net_total,row.currency),'sc-amount'));
            if (s.type==='Won' || s.type==='Lost') {
              const result = el('span',s.type==='Won'?'Успешно закрыта':'Проиграна','sc-deal-result');
              result.dataset.state = s.type;
              item.append(result);
            }
          }
          const initials = ownerName.trim().split(/\s+/).slice(0,2).map(part=>part[0]||'').join('').toUpperCase();
          item.append(el('p',[row.name,label(s),ownerName].filter(Boolean).join(' · '),'sc-pipeline-meta'));
          item.append(append(el('div',undefined,'sc-pipeline-card-foot'),el('span',dateText ? 'Создано '+dateText : '', 'sc-pipeline-date'),
            el('span',initials||'—','sc-pipeline-avatar')));
        }
        for (const f of current.fields) {
          if (['organization','organization_name','counterparty_name','customer'].includes(f.fieldname)) continue;
          if (row[f.fieldname] != null && row[f.fieldname] !== '' && !['modified','creation','deal_owner','lead_owner','net_total','currency'].includes(f.fieldname))
            details.append(el('div',f.label+' · '+row[f.fieldname],'sc-pipeline-detail'));
        }
        if (!['Won','Lost','Unknown'].includes(s.type) && !row.converted) {
          const actions=append(el('div',undefined,'sc-actions'),button('Переместить',()=>transfer(dt,p,row,false,done)));
          if (dt===lead && catalog.can_create.includes(deal) && active(deal).some(d=>opening(d).length)) actions.append(button('Конвертировать',()=>transfer(dt,p,row,true,done)));
          commands.append(actions);
        } else if (register) {
          commands.append(el('small',row.converted ? 'Конвертирован' : s.type === 'Unknown' ? '—' : 'Закрыт'));
        }
        (register||columns.get(row.status)||layout).append(item);
      }
      const pages = el('div',undefined,'sc-pagination');
      if (page>1) pages.append(button('Назад',()=>{page--;load();}));
      if (page*50<summary.count) pages.append(button('Далее',()=>{page++;load();}));
      body.replaceChildren(layout,pages);
      if (movedCard) {
        movedCard.focus({preventScroll:true});
        movedCard.scrollIntoView({block:'nearest',inline:'center'});
        movedName = undefined;
      }
    }
    filter.querySelector('select').onchange = event => {
      extra.replaceChildren();
      const f = definitions.find(x=>x.fieldname===event.target.value);
      if (!f) return;
      const range = ['Int','Date','Float'].includes(f.fieldtype);
      const options = f.fieldtype==='Check' ? [[1,'Да'],[0,'Нет']] :
        f.options.length ? f.options.map(v=>[v,v]) : null;
      const value = control(range?'От':'Значение','value','',options,false);
      extra.append(value);
      if (range) {
        extra.append(control('До','upper','',null,false));
        for (const x of extra.querySelectorAll('input')) {
          x.type = f.fieldtype==='Date'?'date':'number';
          x.step='any';
        }
      }
    };
    async function load() {
      const token = pending = {};
      try {
        const result = await request(api+'board',{doctype:dt,...Object.fromEntries(new FormData(toolbar)),page});
        if (pending !== token) return;
        current = result;
        if (!definitions) {
          definitions = result.fields;
          for (const f of definitions) {
            filter.querySelector('select').append(new Option(f.label,f.fieldname));
            if (!['MultiSelect','Small Text'].includes(f.fieldtype))
              sort.querySelector('select').append(new Option(f.label,f.fieldname));
          }
        }
        render();
      } catch (e) {body.replaceChildren(errorNode(e.message));}
    }
    toolbar.onsubmit = event => {event.preventDefault();page=1;load();};
    await load();
  }

  async function refresh() {
    try {
      catalog = await request(api+'catalog');
      if (tab==='pipelines') await settings();
      else if (tab==='dashboard') await dashboard();
      else await board(tab==='leads'?lead:deal);
    } catch (e) {list.replaceChildren(errorNode(e.message));}
  }
  return {refresh,loadStages};
}

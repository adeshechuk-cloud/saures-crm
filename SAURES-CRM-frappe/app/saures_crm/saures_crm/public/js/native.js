/* Native CRM and Desk controls. All changes follow the host form's save path. */
(() => {
  'use strict';
  const path = '/api/method/saures_crm.';
  const prefix = 'saures-choice:';
  const types = ['CRM Lead', 'CRM Deal', 'Contact', 'Saures Counterparty'];
  const element = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (text, action) => {
    const node = element('button', text);
    node.type = 'button';
    node.onclick = action;
    return node;
  };
  async function read(method, args = {}) {
    const response = await fetch(path + method + '?' + new URLSearchParams(args), {
      credentials: 'same-origin', cache: 'no-store', redirect: 'error'
    });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    return (await response.json()).message;
  }

  function choiceEditor(input, field, save) {
    const panel = element('details', undefined, 'saures-choice');
    const summary = element('summary');
    const choices = element('div', undefined, 'saures-options');
    const notice = element('small');
    const controls = field.options.map(value => {
      const box = element('input');
      box.type = 'checkbox';
      box.value = value;
      const label = element('label');
      label.append(box, document.createTextNode(value));
      choices.append(label);
      return box;
    });
    const selected = () => controls.filter(c => c.checked).map(c => c.value);
    function refresh() {
      const value = JSON.parse(input.value || '[]');
      if (!Array.isArray(value) || value.some(item => !field.options.includes(item))) {
        throw new Error('Значения изменились. Обновите карточку.');
      }
      for (const box of controls) box.checked = value.includes(box.value);
      summary.textContent = value.join(' · ') || 'Выбрать значения';
      summary.setAttribute('aria-label', field.label + ' — ' + summary.textContent);
      notice.textContent = '';
    }
    const apply = button('Применить', async () => {
      const values = selected();
      if (!values.length && field.required) {
        notice.textContent = 'Выберите хотя бы одно значение.';
        return;
      }
      const raw = values.length ? JSON.stringify(values) : '';
      if (raw !== input.value) {
        apply.disabled = true;
        try {
          await save(raw);
        } catch {
          notice.textContent = 'Сохранение не подтверждено. Обновите карточку.';
          return;
        } finally {
          apply.disabled = false;
        }
      }
      panel.open = false;
      refresh();
      summary.focus();
    });
    const cancel = button('Отмена', () => {
      panel.open = false;
      refresh();
      summary.focus();
    });
    panel.append(summary, choices, notice, apply, cancel);
    panel.addEventListener('toggle', () => {
      refresh();
      apply.disabled = input.disabled || input.readOnly;
      for (const box of controls) box.disabled = apply.disabled;
    });
    panel.addEventListener('keydown', event => {
      if (event.key === 'Escape' && panel.open) {
        event.stopPropagation();
        cancel.click();
      }
    });
    refresh();
    input.classList.add('saures-choice-source');
    input.hidden = true;
    input.after(panel);
    return refresh;
  }

  function desk() {
    frappe.provide('frappe.views.calendar');
    frappe.views.calendar['CRM Task'] = {
      field_map: {
        id: 'name', title: 'title', start: 'due_date', end: 'due_date',
        allDay: 'all_day', convertToUserTz: 'convert_to_user_tz'
      },
      get_events_method: 'saures_crm.tasks.calendar_events',
      options: {
        // A task has a deadline, not a duration. Edit its date in the form.
        selectable: false, editable: false, eventStartEditable: false,
        eventDurationEditable: false, displayEventEnd: false,
        eventDrop: ({revert}) => revert(), eventResize: ({revert}) => revert()
      }
    };
    for (const type of types) {
      frappe.ui.form.on(type, {
        refresh(frm) {
          for (const df of frm.meta.fields) {
            if (!/^custom_cfg_[a-f0-9]{32}$/.test(df.fieldname) || df.fieldtype !== 'Small Text' ||
                !df.options || df.hidden) continue;
            const field = frm.fields_dict[df.fieldname];
            const input = field?.$input?.[0];
            if (!input) continue;
            if (!input.sauresRefresh) {
              input.sauresRefresh = choiceEditor(input, {
                options: df.options.split('\n'), label: df.label, required: df.reqd
              }, async raw => {
                if (type === 'Saures Counterparty') {
                  if (frm.is_dirty() || frm.is_new()) throw new Error('Unsaved counterparty');
                  await frappe.call({
                    method: 'saures_crm.native_ui.save_counterparty_choice',
                    args: {name: frm.doc.name, modified: frm.doc.modified,
                           fieldname: df.fieldname, values: JSON.parse(raw || '[]')}
                  });
                  await frm.reload_doc();
                } else {
                  await frm.set_value(df.fieldname, raw);
                }
                input.value = raw;
              });
            }
            input.sauresRefresh();
          }
        }
      });
    }
  }

  if (!location.pathname.startsWith('/crm')) {
    if (window.frappe?.ui?.form) desk();
    return;
  }

  const definitions = new Map();
  const pending = new WeakSet();
  async function attach(input) {
    const [type, key] = input.placeholder.slice(prefix.length).split(":");
    if (!/^custom_cfg_[a-f0-9]{32}$/.test(key) || pending.has(input)) return;
    pending.add(input);
    try {
      if (!types.includes(type)) return;
      if (!definitions.has(type)) {
        definitions.set(type, read('fields.list_fields', {doctype: type}).catch(error => {
          definitions.delete(type);
          throw error;
        }));
      }
      const fields = await definitions.get(type);
      const meta = fields.find(f => f.fieldname === key && f.fieldtype === 'MultiSelect' && f.state === 'active');
      if (!input.isConnected) return;
      if (!meta) throw new Error('Field unavailable');
      input.sauresRefresh = choiceEditor(input, meta, raw => {
        input.value = raw;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        input.dispatchEvent(new Event('change', {bubbles: true}));
      });
      input.addEventListener('change', input.sauresRefresh);
    } catch {
      if (input.isConnected) input.after(element('small', 'Обновите карточку для загрузки вариантов.'));
    }
  }

  async function home(container) {
    const panel = element('section', undefined, 'saures-home');
    const heading = element('header');
    const link = element('a', 'Все этапы и фильтры');
    link.href = '/saures?tab=dashboard';
    heading.append(element('h2', 'Воронки продаж'), link);
    const content = element('div', undefined, 'saures-home-grid');
    panel.append(heading, content);
    container.querySelector('h1').parentElement.after(panel);
    async function load() {
      content.replaceChildren(element('p', 'Загрузка статистики…'));
      try {
        const [catalog, data] = await Promise.all([read('pipelines.catalog'), read('pipelines.dashboard')]);
        const cards = [];
        for (const pipe of catalog.pipelines) {
          if (!pipe.active || !data[pipe.kind]) continue;
          const rows = data[pipe.kind].filter(row => row.custom_saures_pipeline === pipe.name);
          const result = summarizePipeline(pipe.kind, pipe, rows);
          const card = element('article');
          const title = (pipe.kind === 'CRM Lead' ? 'Лиды' : 'Сделки') + ' · ' + pipe.title;
          card.append(element('h3', title), element('p', result.text));
          const stages = element('details');
          stages.append(element('summary', 'По этапам'));
          for (const stage of pipe.stages) {
            if (stage.custom_saures_archived) continue;
            const line = element('div');
            line.append(element('span', stage.custom_saures_label),
                        element('strong', result.byStage.get(stage.name) || 0));
            stages.append(line);
          }
          card.append(stages);
          cards.push(card);
        }
        content.replaceChildren(...cards);
        if (!cards.length) content.append(element("p", "Нет доступных воронок."));
      } catch {
        content.replaceChildren(element('p', 'Статистика временно недоступна.'), button('Повторить', load));
      }
    }
    await load();
  }

  const root = document.getElementById('app');
  if (!root) return;
  let scheduled = false;
  function render() {
    scheduled = false;
    if (/^\/crm\/?$/.test(location.pathname)) {
      const container = root.querySelector('h1')?.parentElement?.parentElement;
      if (container?.classList.contains('max-w-[1120px]') && !container.querySelector('.saures-home')) {
        home(container);
      }
    }
    for (const input of root.querySelectorAll('textarea[placeholder^="saures-choice:"]')) {
      if (!pending.has(input)) attach(input);
    }
  }
  new MutationObserver(() => {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(render);
    }
  }).observe(root, {subtree: true, childList: true});
  render();
})();

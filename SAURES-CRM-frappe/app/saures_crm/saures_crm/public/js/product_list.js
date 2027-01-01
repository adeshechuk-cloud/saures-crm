(() => {
  const api = 'saures_crm.catalog_import.api.';
  const sources = {
    xml: 'https://www.saures.ru/files/saures_catalog.xml',
    csv: 'https://www.saures.ru/files/saures_catalog.csv',
    xlsx: 'xlsx',
    json: 'json'
  };
  const settings = frappe.listview_settings['CRM Product'];
  const onload = settings.onload;
  settings.onload = list => {
    onload?.(list);
    // Scope the theme to this cached Desk page, including read-only users.
    const page = list.page;
    page.wrapper.addClass('saures-catalog');
    page.set_title('Каталог товаров');
    if (frappe.model.can_read('Saures Counterparty') && !page.main.find('.saures-catalog-nav').length) {
      const nav = document.createElement('nav');
      nav.className = 'saures-catalog-nav';
      nav.setAttribute('aria-label', 'Навигация каталога');
      const back = document.createElement('a');
      back.href = '/saures';
      back.textContent = '← Вернуться в CRM';
      nav.append(back);
      page.main.prepend(nav);
    }
    if (!frappe.user.has_role('System Manager')) return;
    list.page.add_inner_button('Импорт каталога', () => importCatalog(list));
    list.page.add_menu_item('Отменить импорт', () => {
      frappe.prompt({fieldname: 'operation_id', label: 'Идентификатор операции', fieldtype: 'Data', reqd: 1},
        async values => {
          const result = await frappe.call({method: api + 'rollback_import', args: values, freeze: true});
          const conflicts = result.message?.conflicts || [];
          if (conflicts.length) {
            showResult('Конфликты при отмене', conflicts);
          } else {
            list.refresh();
            frappe.show_alert('Отмена выполнена');
          }
        }, 'Отмена импорта', 'Отменить импорт');
    });
  };

  function showResult(title, data) {
    const result = new frappe.ui.Dialog({title, fields: [{fieldname: 'details', fieldtype: 'HTML'}]});
    result.fields_dict.details.$wrapper.append($('<pre>').text(JSON.stringify(data, null, 2)));
    result.show();
  }

  function importCatalog(list) {
    let pending;
    const dialog = new frappe.ui.Dialog({
      title: 'Импорт каталога',
      fields: [
        {fieldtype: 'HTML', fieldname: 'file'},
        {fieldtype: 'HTML', fieldname: 'preview'}
      ],
      primary_action_label: 'Проверить',
      primary_action: preview
    });
    const file = document.createElement('input');
    file.type = 'file';
    file.accept = '.xml,.csv,.xlsx,.json';
    file.setAttribute('aria-label', 'Файл каталога');
    dialog.fields_dict.file.$wrapper.append(file);
    const output = dialog.fields_dict.preview.$wrapper;
    file.onchange = () => {
      pending = null;
      output.empty();
      dialog.set_primary_action('Проверить', preview);
      dialog.enable_primary_action();
    };
    dialog.show();

    async function preview() {
      const selected = file.files[0];
      const ext = selected?.name.split('.').pop().toLowerCase();
      if (!Object.hasOwn(sources, ext) || !selected.size || selected.size > 8 * 1024 * 1024) {
        frappe.msgprint('Выберите XML, CSV, XLSX или JSON размером до 8 МиБ.');
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => frappe.msgprint('Не удалось прочитать файл.');
      reader.onload = async () => {
        const args = {source: sources[ext], content_base64: reader.result.split(',')[1]};
        const price = ext === 'xlsx' || ext === 'json';
        const method = api + 'preview_import';
        let {message: data} = await frappe.call({method, args, freeze: true});
        if (price && !data.preview_only) {
          args.price_confirmation_sha256 = data.sha256;
          data = (await frappe.call({method, args, freeze: true})).message;
        }
        if (file.files[0] !== selected) return;
        pending = {...args, preview_sha256: data.preview_sha256};
        const counts = data.counts;
        output.empty().append(
          $('<p>').text('SHA-256: ' + data.sha256),
          $('<p>').text('Новых: ' + counts.create + ' · Изменится: ' + counts.update +
            ' · Без изменений: ' + counts.unchanged),
          $('<pre>').text(JSON.stringify({counts, issues: data.issues}, null, 2)),
          $('<button type="button" class="btn btn-default btn-sm">').text('Все строки')
            .on('click', () => showResult('Предварительный просмотр', data.rows))
        );
        if (data.preview_only) {
          output.append($('<p>').text('Источник доступен только для проверки.'));
          dialog.get_primary_btn().addClass('hide');
          return;
        }
        const check = document.createElement('input');
        check.type = 'checkbox';
        if (price) {
          output.append($('<label class="mt-3">').append(check,
            document.createTextNode(' Подтверждаю прайс и контрольную сумму указанного файла')));
        }
        dialog.set_primary_action('Применить', async () => {
          if (!pending || (price && !check.checked)) {
            frappe.msgprint('Подтвердите контрольную сумму прайса.');
            return;
          }
          const request = pending;
          pending = null;
          dialog.disable_primary_action();
          try {
            const {message: result} = await frappe.call({method: api + 'apply_import', args: request, freeze: true});
            dialog.hide();
            list.refresh();
            showResult('Импорт выполнен', {operation_id: result.operation_id, counts: result.counts});
          } catch {
            dialog.set_primary_action('Проверить заново', preview);
            dialog.enable_primary_action();
          }
        });
      };
      reader.readAsDataURL(selected);
    }
  }
})();

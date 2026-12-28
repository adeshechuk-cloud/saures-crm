(() => {
  const types = ['Розничная', '1', '2', '3', '4', '5', 'D'];
  const individual = 'Индивидуальная';
  const requests = new WeakMap();

  async function select(row, changedProduct) {
    const code = row.product_code;
    const type = row.custom_saures_price_type;
    const token = {};
    requests.set(row, token);
    if (!code || (!changedProduct && type === individual)) return;
    const product = await frappe.db.get_doc('CRM Product', code);
    if (requests.get(row) !== token || code !== row.product_code ||
        type !== row.custom_saures_price_type) return;
    const index = types.indexOf(type);
    const available = index >= 0 && product.custom_saures_price_mask?.[index] === '1';
    if (changedProduct) {
      row.product_name = product.product_name;
      row.custom_saures_price_type = '';
    }
    if (!changedProduct && !available) {
      row.custom_saures_price_type = '';
      frappe.show_alert({message: 'Цена отсутствует. Выберите другой тип цены.', indicator: 'orange'});
    }
    const origins = JSON.parse(product.custom_saures_price_origins || '{}');
    row.custom_saures_price_snapshot = !changedProduct && available
      ? (origins[index]?.sha256 ?? product.custom_saures_price_snapshot) : '';
    const rate = changedProduct && !product.custom_saures_price_mask
      ? product.standard_rate : !changedProduct && available
        ? product['custom_saures_price_' + index] : null;
    await frappe.model.set_value(row.doctype, row.name, 'rate', rate);
  }

  frappe.ui.form.on('CRM Products', {
    product_code(frm, cdt, cdn) {
      const row = locals[cdt][cdn];
      row.custom_saures_price_snapshot = '';
      row.custom_saures_price_type = '';
      return select(row, true);
    },
    custom_saures_price_type(frm, cdt, cdn) {
      const row = locals[cdt][cdn];
      row.custom_saures_price_snapshot = '';
      return select(row, false);
    }
  });
})();

frappe.ui.form.on('CRM Product', {
  refresh(frm) {
    const mask = frm.doc.custom_saures_price_mask;
    if (frm.doc.custom_saures_source_offer_id) {
      frm.toggle_display('standard_rate', Boolean(frm.doc.custom_saures_price_snapshot) &&
        (!mask || mask[0] === '1'));
    }
    if (!mask) return;
    for (let i = 0; i < 7; i++) {
      const field = 'custom_saures_price_' + i;
      frm.toggle_display(field, mask[i] === '1');
    }
    const missing = ['Розничная', '1', '2', '3', '4', '5', 'D']
      .filter((label, i) => mask[i] !== '1');
    if (missing.length) {
      frm.set_intro('Цены отсутствуют: ' + missing.join(', '), 'blue');
    }
  }
});

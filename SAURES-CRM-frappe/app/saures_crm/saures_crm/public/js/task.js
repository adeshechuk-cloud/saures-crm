frappe.ui.form.on('CRM Task', {
  validate(frm) {
    if (frm.is_new() && !frm.doc.custom_saures_request_id) {
      frm.doc.custom_saures_request_id = crypto.randomUUID();
    }
  },
  refresh(frm) {
    if (frm.is_new() || !frm.doc.reference_docname) return;
    if (frm.doc.reference_doctype === 'Saures Counterparty') {
      frm.add_custom_button('Контрагент', () => {
        window.location.assign('/saures?counterparty=' + encodeURIComponent(frm.doc.reference_docname));
      });
    }
  }
});

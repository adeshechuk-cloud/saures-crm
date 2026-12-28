// Compatibility for CRM clients that still invoke the original card entry point.
window.sauresTimeline = function (doctype, name, call) {
  return window.messengerUI({request: (method, args) => call(method, args)}).historyPanel(doctype, name)
}

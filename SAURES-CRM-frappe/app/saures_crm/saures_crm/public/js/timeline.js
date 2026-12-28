// Shared by the CRM activity tab and the SAURES counterparty card.
window.sauresTimeline = function (doctype, name, call) {
  'use strict'
  const statuses = {
    Todo: 'К выполнению', 'In Progress': 'В работе', Done: 'Выполнено', Canceled: 'Отменено',
    in: 'Входящий', out: 'Исходящий', missed: 'Пропущенный', Draft: 'Черновик',
    Sent: 'Отправлено', Received: 'Получено', Queued: 'В очереди', Error: 'Ошибка',
    Sending: 'Отправляется', Unknown: 'Результат неизвестен',
  }
  function element(tag, text) {
    const node = document.createElement(tag)
    if (text) node.textContent = text
    return node
  }
  function link(label, href) {
    const node = element('a', label)
    node.href = href
    return node
  }
  function button(label, action) {
    const node = element('button', label)
    node.type = 'button'
    node.addEventListener('click', action)
    return node
  }
  function source(row) {
    const id = encodeURIComponent(row.name)
    switch (row.kind) {
      case 'mail': return link('Открыть письмо', '/crm/mail?id=' + id)
      case 'call': return link('Открыть звонок', '/crm/call-logs/view/list?open=' + id)
      case 'message': return link('Открыть сообщение',
        '/saures?tab=messengers&dialog=' + encodeURIComponent(row.dialog) + '&message=' + id)
      case 'task': return link('Открыть задачу', '/crm/tasks/view/list?open=' + id)
      case 'note': return row.doctype === 'Comment'
        ? link('Открыть комментарий', '/desk/comment/' + id)
        : link('Открыть заметку', '/desk/fcrm-note/' + id)
      case 'file': {
        if (!/^\/(private\/)?files\//.test(row.url)) return
        const file = link('Скачать файл', row.url)
        file.download = row.title
        return file
      }
    }
  }
  function attachment(row, file) {
    const label = 'Скачать · ' + file.filename
    const control = button(label, async () => {
      control.disabled = true
      control.textContent = 'Загрузка…'
      try {
        const data = row.kind === 'mail'
          ? await call('saures_crm.mail.download', { id: row.name, file: file.name })
          : await call('saures_crm.messenger.download', { name: row.name })
        if (!control.isConnected) return
        if (data.filename !== file.filename || (row.kind === 'message' &&
            (file.mime !== data.mime || (file.sha && file.sha !== data.sha) ||
             (file.size && file.size !== data.size)))) {
          control.textContent = 'Вложение изменилось. Обновите ленту.'
          return
        }
        const bytes = Uint8Array.from(atob(data.content), char => char.charCodeAt(0))
        if (file.size && file.size !== bytes.length) throw new Error('Размер файла изменился')
        if (row.kind === 'message') {
          const digest = await crypto.subtle.digest('SHA-256', bytes)
          const hex = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
          if (hex !== data.sha || data.size !== bytes.length) throw new Error('Ошибка проверки файла')
        }
        const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }))
        const download = link(label, url)
        download.download = file.filename
        download.click()
        setTimeout(() => URL.revokeObjectURL(url), 30000)
        control.textContent = label
      } catch {
        control.textContent = 'Не удалось скачать. Повторить · ' + file.filename
      } finally {
        control.disabled = false
      }
    })
    return control
  }
  function eventNode(row) {
    const item = element('article')
    item.dataset.historyKind = row.kind
    item.dataset.historyName = row.name
    const header = element('header')
    const date = row.stamp.replace(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2}:\d{2}).*/, '$3.$2.$1 $4')
    header.append(element('strong', row.channel), element('time', date))
    item.append(header)
    if (row.title && row.title !== row.channel) item.append(element('h3', row.title))
    const details = [
      row.direction && (row.direction === 'in' ? 'Входящее' : 'Исходящее'),
      statuses[row.status] || row.status, row.duration && row.duration + ' с',
      row.sender, row.recipients,
    ].filter(Boolean)
    if (details.length) item.append(element('small', details.join(' · ')))
    if (row.text) {
      const body = element('p', row.text)
      if (row.kind === 'call' || row.text.length > 350) {
        const fold = element('details')
        fold.append(element('summary', row.kind === 'call' ? 'Расшифровка' : 'Показать текст'), body)
        item.append(fold)
      } else item.append(body)
    }
    if (row.audio) {
      const audio = element('audio')
      audio.controls = true
      audio.preload = 'none'
      audio.src = '/api/method/saures_crm.telephony.audio?name=' + encodeURIComponent(row.name)
      audio.setAttribute('aria-label', 'Запись звонка ' + date)
      item.append(audio)
    }
    const actions = element('footer')
    const origin = source(row)
    if (origin) actions.append(origin)
    for (const file of row.files || []) actions.append(attachment(row, file))
    if (row.kind === 'message' && row.attachment) {
      actions.append(row.available && row.filename ? attachment(row, row) :
        element('small', 'Вложение · ' + (row.filename || row.attachment)))
    }
    item.append(actions)
    return item
  }

  const section = element('section')
  section.className = 'sc-timeline'
  const heading = element('header')
  const refresh = button('Обновить', () => load(true))
  const list = element('div')
  const status = element('p')
  status.setAttribute('role', 'status')
  const more = button('Показать ещё', () => load(false))
  heading.append(element('h2', 'Единая история'), refresh)
  section.append(heading, list, status, more)

  const seen = new Set()
  let offset = 0
  async function load(reset) {
    if (refresh.disabled) return
    refresh.disabled = true
    more.hidden = true
    status.textContent = 'Загрузка…'
    if (reset) {
      list.replaceChildren()
      seen.clear()
      offset = 0
    }
    try {
      const result = await call('saures_crm.timeline.history', { doctype, name, offset })
      if (!section.isConnected) return
      for (const row of result.items) {
        const key = [row.kind, row.doctype, row.name].join('/')
        if (seen.has(key)) continue
        list.append(eventNode(row))
        seen.add(key)
      }
      offset += result.items.length
      more.hidden = !result.more
      status.textContent = seen.size ? '' : 'Событий пока нет.'
    } catch {
      status.textContent = 'Не удалось загрузить историю. Обновите ленту.'
      more.hidden = !offset
    } finally {
      refresh.disabled = false
    }
  }
  load(true)
  return section
}

(() => {
  'use strict'
  const $ = id => document.getElementById(id)
  const params = new URLSearchParams(location.hash.slice(1))
  const native = window.parent === window && params.get('native') === '1'
  const origin = params.get('origin')
  const input = $('input')
  const main = document.querySelector('main')
  let pending, reply, context, opening, switching, canSwitch = false, initialized = false
  const THEMES = {paper:'Tối giản',bold:'Neubrutalism',day:'Ban ngày',night:'Ban đêm'}
  let theme = '', brand = {}, canTheme = false
  function dress(name) {
    const root = document.documentElement
    theme = Object.hasOwn(THEMES,name || '') ? name : ''
    root.classList.remove(...Object.keys(THEMES))
    if (theme) root.classList.add(theme)
    for (const name of ['--pop','--on-pop','--accent','--on-accent']) root.style.removeProperty(name)
    // A brand color only suits the two looks built around one color.
    if (brand.color && (!theme || theme === 'bold')) {
      root.style.setProperty(theme ? '--pop' : '--accent',brand.color)
      if (brand.on) root.style.setProperty(theme ? '--on-pop' : '--on-accent',brand.on)
    }
  }
  dress(params.get('theme'))
  function post(data) {
    const value = {channel:'assistant:1',...data}
    if (!native) {
      if (origin && window.parent !== window) parent.postMessage(value,origin)
    } else if (window.webkit?.messageHandlers?.assistant) {
      window.webkit.messageHandlers.assistant.postMessage(value)
    } else {
      window.assistant?.postMessage(JSON.stringify(value))
    }
  }
  function node(tag, text, cls, owner) {
    const el = document.createElement(tag)
    if (cls) el.className = cls
    if (text) el.textContent = text
    owner.append(el)
    return el
  }
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg')
    svg.append(document.createElementNS('http://www.w3.org/2000/svg','use'))
    svg.firstChild.setAttribute('href','#i-' + name)
    return svg
  }
  function intro(show) {
    $('intro').hidden = !show
  }
  const bubble = msg => node('div',msg,'msg user',$('log'))
  // Answers become text nodes only, never HTML. Links are left as plain text.
  function inline(owner, text) {
    let end = 0
    for (const m of text.matchAll(/\*\*(.+?)\*\*|`([^`]+)`|(?<![*\w])\*([^*\s][^*]*)\*(?![*\w])/g)) {
      owner.append(text.slice(end,m.index))
      node(m[1] ? 'strong' : m[2] ? 'code' : 'em',m[1] || m[2] || m[3],'',owner)
      end = m.index + m[0].length
    }
    owner.append(text.slice(end))
  }
  const cells = line => line.trim().replace(/^\||\|$/g,'').split('|').map(x => x.trim())
  function markdown(owner, source) {
    owner.replaceChildren()
    const lines = source.replace(/\r\n/g,'\n').split('\n')
    let list, para
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim()
      const item = line.match(/^(?:[-•*]|(\d+)[.)])\s+(.+)$/)
      const heading = line.match(/^#{1,6}\s+(.+)$/)
      if (line.includes('|') && /^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$/.test((lines[i+1] || '').trim())) {
        const columns = cells(line), rows = []
        for (i += 2; i < lines.length && lines[i].includes('|'); i++) rows.push(cells(lines[i]))
        i--
        table(owner,{columns,rows})
        list = para = null
      } else if (item) {
        const tag = item[1] ? 'ol' : 'ul'
        if (list?.localName !== tag) {
          list = node(tag,'','',owner)
          if (item[1]) list.start = Number(item[1])
        }
        inline(node('li','','',list),item[2])
        para = null
      } else if (heading) {
        inline(node('h3','','',owner),heading[1])
        list = para = null
      } else if (!line || /^[-*_]{3,}$/.test(line)) {
        para = null
        if (line) list = null
      } else {
        if (para) node('br','','',para)
        else para = node('p','','',owner)
        inline(para,line)
        list = null
      }
    }
  }
  function answer(text) {
    const el = node('div','','msg',$('log'))
    el.source = text || ''
    el.body = node('div','','text',el)
    if (text) markdown(el.body,text)
    else el.wait = node('div','Đang xử lý…','wait',el)
    return el
  }
  // What the assistant did, open while it works and folded once it is done.
  function step(el, {id, state, text}) {
    // "model" only announces the next step, which follows under its own id.
    if (id === 'model' || !text) return
    if (!el.steps) {
      el.steps = document.createElement('details')
      el.steps.className = 'steps live'
      el.steps.open = true
      el.steps.began = Date.now()
      el.steps.items = new Map()
      const head = node('summary','','',el.steps)
      node('span','Các bước xử lý','',head)
      head.append(icon('right'))
      el.steps.list = node('ol','','',el.steps)
      el.insertBefore(el.steps,el.body)
    }
    let item = el.steps.items.get(id)
    if (!item) el.steps.items.set(id,item = node('li','','',el.steps.list))
    item.className = state === 'running' ? 'run' : state === 'error' ? 'stop' : ''
    item.textContent = text
  }
  function settle(el, failed) {
    const box = el?.steps
    if (!box?.classList.contains('live')) return
    box.classList.remove('live')
    box.querySelectorAll('.run').forEach(item => { item.className = failed ? 'stop' : '' })
    const seconds = ((Date.now() - box.began) / 1000).toLocaleString('vi-VN',{maximumFractionDigits:1})
    box.querySelector('summary span').textContent = `${failed ? 'Đã dừng sau' : 'Đã xử lý trong'} ${seconds} giây`
    box.open = false
  }
  function suggestion(text, owner) {
    const button = node('button',text,'',owner)
    button.append(icon('right'))
    button.onclick = () => submit(text)
  }
  function options(owner, items) {
    if (!items?.length) return
    const box = node('div','','options',owner)
    for (const text of items.slice(0,5)) suggestion(text,box)
  }
  // Clipboard access needs a secure page and the host's permission. Without it there is no button.
  function tools(el) {
    if (native || !el.source || !navigator.clipboard || el.querySelector('.options')) return
    const copy = node('button','','',node('div','','tools',el))
    const show = (name, label) => {
      copy.replaceChildren(icon(name))
      copy.title = label
      copy.setAttribute('aria-label',label)
    }
    show('copy','Sao chép')
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(el.source); show('check','Đã sao chép') }
      catch { copy.title = 'Không sao chép được' }
      setTimeout(() => show('copy','Sao chép'),1500)
    }
  }
  function table(owner, result, title) {
    const {columns, rows} = result
    const sheet = node('div','','sheet',owner)
    if (title) {
      const head = node('div','','caption',sheet)
      head.append(icon('table'),title)
      if (rows.length > 1) node('span',`${rows.length} dòng`,'',head)
    }
    const scroll = node('div','','scroll',sheet)
    scroll.tabIndex = 0
    const grid = node('table','','',scroll)
    const head = node('tr','','',node('thead','','',grid))
    const numeric = columns.map((_, i) => rows.some(r => r[i] != null && r[i] !== '') &&
      rows.every(r => r[i] == null || /^(|—|-?[\d.,\s]+%?)$/.test(String(r[i]))))
    const numbered = title && rows.length > 1
    if (numbered) node('th','STT','order',head)
    columns.forEach((label, i) => node('th',label,numeric[i] ? 'num' : '',head))
    const tbody = node('tbody','','',grid)
    rows.forEach((row, at) => {
      const tr = node('tr','','',tbody)
      if (numbered) node('td',String(at + 1),'order',tr)
      row.forEach((value, i) => {
        const text = String(value ?? '')
        const cell = node('td',text,numeric[i] ? 'num' : '',tr)
        if (text.length > 40) cell.title = text
      })
    })
    // Two extra rows are not worth a button.
    if (rows.length > 10) {
      sheet.classList.add('short')
      const more = node('button',`Xem cả ${rows.length} dòng`,'more',sheet)
      more.onclick = () => {
        const short = sheet.classList.toggle('short')
        more.textContent = short ? `Xem cả ${rows.length} dòng` : 'Thu gọn'
      }
    }
  }
  function scrollDown() { main.scrollTop = main.scrollHeight }
  function controls() {
    input.disabled = !initialized || pending?.type === 'history'
    $('send').disabled = !input.value.trim() || !!pending
    $('send').hidden = pending?.type === 'send'
    $('stop').hidden = !$('send').hidden
    $('past').hidden = native || !initialized
    $('past').disabled = !!pending
    $('who').hidden = native || !canSwitch
    $('who').disabled = !!pending
    $('look').hidden = native || !canTheme
    $('new').hidden = native || !initialized || !$('log').childElementCount
    input.style.height = 'auto'
    input.style.height = Math.min(168,input.scrollHeight) + 'px'
  }
  function request(type,message) {
    if (pending) return
    pending = {type,request_id:crypto.randomUUID(),message}
    controls()
    post(pending)
  }
  function submit(text) {
    if (pending || !text.trim()) return
    text = text.trim()
    intro(false)
    document.querySelectorAll('.options').forEach(el => el.remove())
    bubble(text)
    reply = answer()
    input.value = ''
    request('send',text)
    scrollDown()
  }
  // The list covers the chat and gives it back unchanged when closed.
  function showThreads(on, from = 'past') {
    document.body.classList.toggle('past',on)
    $('threads').hidden = !on
    for (const id of ['past','who','look']) $(id).setAttribute('aria-expanded',String(on && id === from))
    if (!on) scrollDown()
  }
  function when(at) {
    const day = new Date(at), time = day.toLocaleTimeString('vi-VN',{hour:'2-digit',minute:'2-digit'})
    return day.toDateString() === new Date().toDateString() ? `Hôm nay ${time}` : `${day.toLocaleDateString('vi-VN')} ${time}`
  }
  function threads({items,current}) {
    const box = $('threads')
    box.replaceChildren()
    node('h2','Lịch sử trò chuyện','',box)
    if (!items.length) node('p','Chưa có cuộc trò chuyện nào.','',box)
    for (const {id,title,at} of items) {
      const button = node('button','',id === current ? 'on' : '',box)
      node('span',title,'',button)
      node('small',id === current ? 'Đang mở' : when(at),'',button)
      button.onclick = () => {
        showThreads(false)
        if (id === current || pending) return
        post({type:'open',id})
        opening = true
        reply = null
        $('log').replaceChildren()
        intro(false)
        request('history')
      }
    }
    showThreads(true)
    main.scrollTop = 0
  }
  const initials = name => name.replace(/\(.*\)/,'').trim().split(/\s+/).slice(-2).map(x => x[0]).join('').toUpperCase()
  function accounts({items,current}) {
    const box = $('threads')
    box.replaceChildren()
    node('h2','Chuyển tài khoản','',box)
    if (!items.length) node('p','Chưa tải được danh sách tài khoản.','',box)
    for (const person of items) {
      const button = node('button','','person' + (person.context === current ? ' on' : ''),box)
      node('i',initials(person.name),'',button)
      const words = node('div','','',button)
      node('span',person.name,'',words)
      node('small',person.context === current ? 'Đang dùng' : person.role,'',words)
      button.onclick = () => {
        showThreads(false)
        if (person.context !== current && !pending) change(person)
      }
    }
    showThreads(true,'who')
    main.scrollTop = 0
  }
  const CHECKS = [
    'Đang xác minh thông tin người dùng', 'Đang đối chiếu phiên người dùng', 'Đang đọc bảng phân quyền',
    'Đang khoanh vùng dữ liệu được xem', 'Đang cài đặt môi trường cho bạn', 'Chờ một chút',
  ]
  // Uneven on purpose. Equal steps look like a slideshow.
  const PACE = [1100,950,1050,950,1150,900]
  // The server checks the token, the permission table and the row policies while the lines run.
  async function change(person) {
    const wait = ms => new Promise(done => setTimeout(done,ms))
    const words = $('switch-text')
    words.replaceChildren()
    // One line at a time: the old one fades before the next one shows.
    const show = text => {
      for (const old of words.children) {
        old.className = 'off'
        setTimeout(() => old.remove(),350)
      }
      node('span',text,'',words)
      $('switch-line').textContent = text
    }
    $('switching').className = ''
    $('switching').hidden = false
    for (const el of [document.querySelector('header'),main,document.querySelector('footer')]) el.inert = true
    const answered = new Promise(done => { switching = done })
    post({type:'switch',username:person.context})
    for (const [at,text] of CHECKS.entries()) {
      show(text)
      await wait(PACE[at])
    }
    const result = await answered
    switching = null
    $('switching').className = result.person ? 'ready' : 'failed'
    show(result.person ? `Sẵn sàng. Bạn đang xem ${result.person.reach}` : result.message)
    if (result.person) {
      $('log').replaceChildren()
      reply = context = null
      initialized = true
      intro(true)
      request('history')
    }
    await wait(result.person ? 1300 : 2400)
    $('switching').classList.add('leave')
    await wait(600)
    $('switching').hidden = true
    for (const el of [document.querySelector('header'),main,document.querySelector('footer')]) el.inert = false
    controls()
  }
  function finish(error) {
    const old = pending
    pending = null
    controls()
    document.body.classList.remove('loading')
    settle(reply,!!error)
    if (error) {
      const el = reply || node('div','','msg',$('log'))
      el.wait?.remove()
      node('div',error,'error',el)
      const again = node('button','Thử lại','retry',el)
      again.prepend(icon('retry'))
      again.onclick = () => {
        if (pending) return
        el.remove()
        if (old.type === 'history') request('history')
        else { reply = answer(); request('send',old.message) }
      }
    } else if (reply) {
      reply.wait?.remove()
      tools(reply)
    }
    reply = null
    scrollDown()
  }
  function receive(data) {
    if (data?.channel !== 'assistant:1') return
    if (data.type === 'focus') { input.focus(); controls(); scrollDown(); return }
    if (data.type === 'init' && !initialized) {
      initialized = true
      if (data.title) document.title = $('title').textContent = data.title
      document.documentElement.classList.toggle('page',!!data.page)
      $('close').hidden = !!data.page
      canSwitch = data.accounts === true
      canTheme = data.themes === true
      $('resize').hidden = native || !!data.page
      if (/^#[a-f0-9]{6}$/i.test(data.color)) {
        brand = {color:data.color,on:/^#[a-f0-9]{6}$/i.test(data.onColor) ? data.onColor : ''}
        dress(theme)
      }
      for (const text of (data.suggestions || []).slice(0,5)) {
        suggestion(text,$('choices'))
      }
      request('history')
      return
    }
    if (data.type === 'accounts') { if (!pending) accounts(data); return }
    if (data.type === 'switched') { switching?.(data); return }
    if (data.type === 'threads') { if (!pending) threads(data); return }
    if (!pending || data.request_id !== pending.request_id) return
    const payload = data.payload || {}
    if (data.type === 'start' || data.type === 'history') {
      if (context && context !== payload.context) {
        $('log').replaceChildren()
        if (pending.type === 'send') {
          bubble(pending.message)
          reply = answer()
        }
      }
      context = payload.context
    }
    if (data.type === 'history') {
      for (const turn of payload.turns) {
        bubble(turn.message)
        const el = answer(turn.answer)
        for (const item of turn.tables || (turn.table ? [turn.table] : [])) table(el,item,'Kết quả truy vấn')
        tools(el)
        if (turn === payload.turns.at(-1)) options(el,turn.choices)
      }
      intro(!payload.turns.length && !opening)
      if (opening && !payload.turns.length) node('div','Không còn nội dung của cuộc trò chuyện này.','msg error',$('log'))
      opening = false
      finish()
      if (matchMedia('(pointer:fine)').matches) input.focus()
    } else if (data.type === 'error') {
      if (payload.denied) {
        $('log').replaceChildren()
        reply = null
        pending = null
        initialized = false
        controls()
        intro(false)
        document.body.classList.remove('loading')
        node('div',payload.message,'msg error',$('log'))
        return
      }
      finish(payload.message || 'Không thể hoàn tất.')
    } else if (data.type === 'delta') {
      reply.wait?.remove()
      reply.source += payload.text
      markdown(reply.body,reply.source)
      scrollDown()
    } else if (data.type === 'status') {
      if (!reply.source && payload.text) reply.wait.textContent = payload.text
    } else if (data.type === 'step') {
      step(reply,payload)
      scrollDown()
    } else if (data.type === 'choices') {
      options(reply,payload.items)
      scrollDown()
    } else if (data.type === 'table') {
      table(reply,payload,'Kết quả truy vấn')
      scrollDown()
    } else if (data.type === 'done') finish()
  }
  if (native) window.assistantReceive = receive
  else addEventListener('message', event => {
    if (parent !== window && event.source === parent && event.origin === origin) receive(event.data)
  })
  const close = () => post({type:'close'})
  $('close').onclick = close
  let large = false
  $('resize').onclick = () => {
    large = !large
    const label = large ? 'Thu nhỏ' : 'Mở rộng'
    $('resize').replaceChildren(icon(large ? 'small' : 'large'))
    $('resize').title = label
    $('resize').setAttribute('aria-label',label)
    post({type:'resize',large})
  }
  $('past').onclick = () => {
    if ($('past').getAttribute('aria-expanded') === 'true') showThreads(false)
    else post({type:'threads'})
  }
  $('look').onclick = () => {
    if ($('look').getAttribute('aria-expanded') === 'true') return showThreads(false)
    const box = $('threads')
    box.replaceChildren()
    node('h2','Giao diện','',box)
    const grid = node('div','','looks',box)
    for (const [id,label] of Object.entries(THEMES)) {
      const button = node('button','','look-' + id,grid)
      node('span',label,'',button)
      button.setAttribute('aria-pressed',String(id === theme))
      button.onclick = () => {
        dress(id)
        post({type:'theme',theme:id})
        for (const other of grid.children) other.setAttribute('aria-pressed',String(other === button))
      }
    }
    showThreads(true,'look')
    main.scrollTop = 0
  }
  $('who').onclick = () => {
    if ($('who').getAttribute('aria-expanded') === 'true') showThreads(false)
    else post({type:'accounts'})
  }
  $('new').onclick = () => {
    showThreads(false)
    if (pending) post({type:'cancel',request_id:pending.request_id})
    post({type:'reset'})
    pending = reply = context = null
    $('log').replaceChildren()
    intro(true)
    document.body.classList.remove('loading')
    controls()
    input.focus()
  }
  $('stop').onclick = () => {
    post({type:'cancel',request_id:pending.request_id})
    finish('Đã dừng.')
  }
  document.querySelector('form').onsubmit = e => { e.preventDefault(); submit(input.value) }
  input.oninput = controls
  addEventListener('keydown',e => {
    if (e.key === 'Escape') close()
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.target === input) {
      e.preventDefault()
      submit(input.value)
    }
  })
  if (native) {
    window.visualViewport?.addEventListener('resize',() => {
      document.body.style.height = visualViewport.height + 'px'
      scrollDown()
    })
  }
  post({type:'ready'})
})()

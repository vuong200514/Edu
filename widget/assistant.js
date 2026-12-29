(() => {
  'use strict'
  if (window.Assistant?.version === 1) return
  const page = new URL('index.html', document.currentScript.src)
  const uid = () => crypto.randomUUID()
  let active
  function mount(opts = {}) {
    if (active) return active
    const endpoint = new URL(opts.endpoint || '/api/assistant/chat', location.href)
    if (endpoint.origin !== location.origin) throw Error('Use a same-origin host route')
    const title = String(opts.title || 'Trợ lý').slice(0, 60)
    const brand = /^#[a-f0-9]{6}$/i.test(opts.color) ? opts.color : ''
    // Dark text on light brand colors, white on dark ones.
    const onto = hex => {
      const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16))
      return r * .299 + g * .587 + b * .114 > 150 ? '#1b1c22' : '#ffffff'
    }
    // Color of the button and of the frame before the chat has loaded. The chat has its own style for each name.
    const looks = {'':[brand || '#14508c','#fff'],bold:[brand || '#ffd932','#f6f7f1'],paper:['#24231f','#faf9f5'],
      day:['#14508c','#f3f7fa'],night:['#0b1422','#0b1422']}
    const side = opts.position === 'bottom-left' ? 'left' : 'right'
    const storageKey = 'assistant:v1:' + endpoint.pathname
    let session
    try {
      session = sessionStorage.getItem(storageKey) || uid()
      sessionStorage.setItem(storageKey, session)
    } catch { session = uid() }
    // The reader's own choice wins over the one of the page, but only where the page offers a choice.
    const themeKey = storageKey + ':theme'
    let theme = Object.hasOwn(looks,opts.theme || '') ? opts.theme || '' : ''
    if (opts.themes === true) try {
      const saved = localStorage.getItem(themeKey)
      if (saved && Object.hasOwn(looks,saved)) theme = saved
    } catch {}
    // Chats this browser has had. Only the list lives here, the server keeps the words and checks the reader.
    const listKey = storageKey + ':threads'
    let reader
    function threads() {
      try {
        const saved = JSON.parse(localStorage.getItem(listKey))
        return Array.isArray(saved) ? saved.filter(t => t && typeof t.id === 'string' && typeof t.title === 'string') : []
      } catch { return [] }
    }
    function remember(id, title, asked) {
      const all = threads(), old = all.find(t => t.id === id)
      if (old && !asked) return
      const item = {id,title:old?.title || String(title).slice(0,120),at:Date.now(),context:reader}
      try { localStorage.setItem(listKey,JSON.stringify([item,...all.filter(t => t.id !== id)].slice(0,50))) } catch {}
    }
    let frame, focus, pending, destroyed = false, opened = false, large = false
    const mobile = matchMedia('(max-width: 600px)')
    const launcher = document.createElement('button')
    launcher.type = 'button'
    launcher.setAttribute('aria-expanded', 'false')
    launcher.style.cssText = `all:initial;box-sizing:border-box;position:fixed;${side}:${mobile.matches ? 16 : 24}px;bottom:calc(${mobile.matches ? 16 : 24}px + env(safe-area-inset-bottom));z-index:2147483645;display:flex;align-items:center;gap:10px;height:52px;max-width:calc(100vw - 32px);padding:0 20px 0 16px;cursor:pointer;font:600 15px "Be Vietnam Pro","Segoe UI",system-ui,sans-serif;white-space:nowrap`
    function dress() {
      const bold = theme === 'bold', [color, paper] = looks[theme]
      Object.assign(launcher.style,{background:color,color:onto(color),border:bold ? '2px solid #1b1c22' : 'none',
        borderRadius:bold ? '10px' : '26px',boxShadow:bold ? '4px 4px 0 #1b1c22' : '0 6px 20px #0d203640'})
      if (frame && !container) Object.assign(frame.style,{background:paper,boxSizing:'border-box',
        border:bold && !mobile.matches ? '2px solid #1b1c22' : 'none',
        boxShadow:!bold ? '0 16px 48px #0d203638,0 0 0 1px ' + (theme === 'night' ? '#2b3f58' : '#cfdae5') : mobile.matches ? 'none' : '6px 6px 0 #1b1c22'})
    }
    dress()
    launcher.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 8h8M8 12h5"/></svg>'
    if (opts.icon) {
      const icon = new URL(opts.icon, location.href)
      if (icon.origin === location.origin) {
        const img = new Image(24,24)
        img.src = icon.href
        img.alt = ''
        launcher.replaceChildren(img)
      }
    }
    launcher.append(String(opts.label || 'Hỏi ' + title).slice(0, 60))
    // With a container the chat fills that element, with no button and nothing to close.
    const container = opts.container instanceof Element ? opts.container : null
    if (opts.launcher !== false && !container) document.body.append(launcher)
    const send = data => frame?.contentWindow.postMessage({channel:'assistant:1', ...data}, page.origin)
    function resize() {
      if (!frame || container) return
      const vv = window.visualViewport
      const height = vv?.height || innerHeight
      const width = vv?.width || innerWidth
      const bold = theme === 'bold'
      const gap = mobile.matches ? 0 : 24
      const h = mobile.matches ? height : Math.min(large ? height : theme ? 720 : 680, height - gap * 2)
      const w = mobile.matches ? width : Math.min(large ? 860 : theme ? 440 : 410, width - gap * 2)
      Object.assign(frame.style, {width:w+'px',height:h+'px',left:((vv?.offsetLeft || 0) +
        (side === 'left' ? gap : width - w - gap))+'px',top:((vv?.offsetTop || 0)+height-h-gap)+'px',
        borderRadius:mobile.matches?'0':bold?'12px':'16px'})
      dress()
    }
    function open() {
      if (destroyed || opened) return
      focus = document.activeElement
      opened = true
      if (!frame) {
        frame = document.createElement('iframe')
        frame.title = title
        frame.allow = 'clipboard-write'
        frame.style.cssText = container ? 'display:block;width:100%;height:100%;border:none;color-scheme:light' : 'position:fixed;border:none;z-index:2147483646;background:#fff;box-shadow:0 16px 48px #0d203638,0 0 0 1px #cfdae5;color-scheme:light'
        frame.src = page.href + '#origin=' + encodeURIComponent(location.origin) + (theme ? '&theme=' + theme : '')
        ;(container || document.body).append(frame)
      }
      frame.style.display = 'block'
      launcher.style.display = 'none'
      launcher.setAttribute('aria-expanded', 'true')
      resize()
      if (!container && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
        frame.animate([{opacity:0,transform:'translateY(14px)'},{opacity:1,transform:'none'}],{duration:190,easing:'ease-out'})
      }
      frame.focus()
      send({type:'focus'})
    }
    function close() {
      if (!opened || container) return
      opened = false
      frame.style.display = 'none'
      launcher.style.display = 'flex'
      launcher.setAttribute('aria-expanded','false')
      if (focus?.isConnected) focus.focus()
    }
    async function transport(data) {
      const job = {id:data.request_id, controller:new AbortController()}
      pending = job
      const emit = (type, payload = {}) => {
        if (pending !== job || destroyed) return
        if (type === 'start' || type === 'history') reader = payload.context
        if (type === 'history') {
          if (payload.turns?.length) remember(session,payload.turns[0].message)
          else if (threads().some(t => t.id === session)) {
            try { localStorage.setItem(listKey,JSON.stringify(threads().filter(t => t.id !== session))) } catch {}
          }
        }
        if (type === 'done') remember(session,data.message,true)
        send({request_id:job.id,type,payload})
      }
      try {
        const history = data.type === 'history'
        const body = history ? {history:true} : {message:data.message, stream:opts.stream !== false}
        const csrf = typeof opts.csrf === 'function' ? opts.csrf() : opts.csrf
        const response = await fetch(endpoint, {method:'POST',credentials:'same-origin',redirect:'error',
          signal:job.controller.signal, headers:{'Content-Type':'application/json',...(csrf?{'X-CSRF-Token':csrf}:{})},
          body:JSON.stringify({...body,session_id:session})})
        if (!response.ok) {
          const denied = [401,403].includes(response.status)
          const full = response.status === 429 ? (await response.json().catch(() => null))?.detail : null
          if (typeof full === 'string') return emit('error',{message:full})
          emit('error',{denied,message:denied?'Bạn cần đăng nhập lại hoặc kiểm tra quyền.':'Chưa thể kết nối. Hãy thử lại.'})
          return
        }
        if (history) return emit('history',await response.json())
        if (!response.headers.get('content-type')?.includes('text/event-stream')) {
          const value = await response.json()
          emit('start',{context:value.context})
          emit('delta',{text:value.answer})
          for (const table of value.tables || (value.table ? [value.table] : [])) emit('table',table)
          if (value.choices?.length) emit('choices',{items:value.choices})
          return emit('done')
        }
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
        let buffer = ''
        for (;;) {
          const chunk = await reader.read()
          if (chunk.done) throw Error('Incomplete response')
          buffer = (buffer + chunk.value).replace(/\r\n/g,'\n')
          let idx
          while ((idx = buffer.indexOf('\n\n')) >= 0) {
            const lines = buffer.slice(0,idx).split('\n')
            buffer = buffer.slice(idx+2)
            const type = lines.find(x=>x.startsWith('event:'))?.slice(6).trim()
            if (!['start','status','step','choices','delta','table','done','error'].includes(type)) continue
            emit(type, JSON.parse(lines.filter(x=>x.startsWith('data:')).map(x=>x.slice(5)).join('\n')))
            if (type === 'done' || type === 'error') { await reader.cancel(); return }
          }
        }
      } catch { emit('error',{message:'Kết nối bị gián đoạn. Bạn có thể thử lại.'}) }
      finally { if (pending === job) pending = null }
    }
    function receive(event) {
      const data = event.data
      if (!frame || event.source !== frame.contentWindow || event.origin !== page.origin ||
          data?.channel !== 'assistant:1' || destroyed) return
      if (data.type === 'ready') {
        send({type:'init',title,color:brand,onColor:brand && onto(brand),themes:opts.themes === true,accounts:opts.accounts === true,suggestions:opts.suggestions || [],page:!!container})
        return
      }
      if (data.type === 'close') return close()
      if (data.type === 'resize') {
        large = !!data.large
        return resize()
      }
      if (opts.themes === true && data.type === 'theme' && data.theme && Object.hasOwn(looks,data.theme)) {
        theme = data.theme
        try { localStorage.setItem(themeKey,theme) } catch {}
        return container ? dress() : resize()
      }
      if (opts.accounts === true && data.type === 'accounts') {
        fetch(new URL('accounts',endpoint),{credentials:'same-origin'}).then(r => r.ok ? r.json() : null).catch(() => null)
          .then(list => send({type:'accounts',current:list?.current,items:list?.items || []}))
        return
      }
      if (opts.accounts === true && data.type === 'switch' && typeof data.username === 'string') {
        const failed = {message:'Chưa chuyển được tài khoản. Bạn thử lại nhé.'}
        fetch(new URL('account',endpoint),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({username:data.username}),signal:AbortSignal.timeout(30000)})
          .then(async r => {
            const value = await r.json()
            if (!r.ok) return typeof value.detail === 'string' ? {message:value.detail} : failed
            pending?.controller.abort()
            pending = null
            session = uid()
            try { sessionStorage.setItem(storageKey, session) } catch {}
            return {person:value}
          }).catch(() => failed).then(result => send({type:'switched',...result}))
        return
      }
      const mine = () => threads().filter(t => t.context === reader)
      if (data.type === 'threads') {
        send({type:'threads',current:session,items:mine().map(({id,title,at}) => ({id,title,at}))})
        return
      }
      if (data.type === 'open') {
        if (!mine().some(t => t.id === data.id)) return
        pending?.controller.abort()
        pending = null
        session = data.id
        try { sessionStorage.setItem(storageKey, session) } catch {}
        return
      }
      if (data.type === 'reset') {
        pending?.controller.abort()
        pending = null
        session = uid()
        try { sessionStorage.setItem(storageKey, session) } catch {}
        return
      }
      if (typeof data.request_id !== 'string' || data.request_id.length > 96) return
      if (data.type === 'cancel' && pending?.id === data.request_id) {
        pending.controller.abort()
        pending = null
      } else if (!pending && (data.type === 'history' || (data.type === 'send' &&
          typeof data.message === 'string' && data.message.trim() && data.message.length <= 4000))) {
        transport(data)
      }
    }
    const escape = e => { if (e.key === 'Escape') close() }
    const listeners = [[window,'message',receive],[window,'resize',resize],[window,'keydown',escape],
      [window.visualViewport,'scroll',resize],[window.visualViewport,'resize',resize],[launcher,'click',open],
      [launcher,'pointerenter',() => { launcher.style.filter = 'brightness(.85)' }],
      [launcher,'pointerleave',() => { launcher.style.filter = '' }]]
    listeners.forEach(([el,name,fn])=>el?.addEventListener(name,fn))
    function destroy() {
      if (destroyed) return
      destroyed = true
      pending?.controller.abort()
      listeners.forEach(([el,name,fn])=>el?.removeEventListener(name,fn))
      frame?.remove()
      frame = null
      launcher.remove()
      try { sessionStorage.removeItem(storageKey) } catch {}
      active = null
    }
    active = {open,close,destroy}
    if (container) open()
    return active
  }
  window.Assistant = {version:1,mount}
})()

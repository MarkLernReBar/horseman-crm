// Drives plugin/app/index.html in Chromium for test_page.py: several people on one stand-in database.
// Reads {app, docs, ids} on stdin and prints what each step saw. Exits 3 where there is no browser to use.
const fs = require('fs'),
  path = require('path')
let chromium
try {
  chromium = require('playwright').chromium
} catch {
  process.exit(3)
}
const { app, docs, ids } = JSON.parse(fs.readFileSync(0))
const SHIM = `(()=>{const subs={},last={};const doc=(id,s)=>({id,data:()=>JSON.parse(s)});
const snap=(col,docs)=>{const was=last[col]||{},now={},ch=[];for(const d of docs)now[d.id]=JSON.stringify(d.data);
for(const k in now)if(was[k]!==now[k])ch.push({type:k in was?'modified':'added',doc:doc(k,now[k])});for(const k in was)if(!(k in now))ch.push({type:'removed',doc:doc(k,was[k])});last[col]=now;
return{docs:Object.keys(now).map(k=>doc(k,now[k])),docChanges:()=>ch,metadata:{fromCache:false}}};
window.__sync=(col,docs)=>subs[col]&&subs[col].cb(snap(col,docs));window.__err=code=>{for(const c in subs)subs[c].bad({code})};
const db={collection:c=>({onSnapshot(cb,bad){subs[c]={cb,bad};__hello(c)}}),doc:p=>({async set(data){const r=await __set(p,data);if(r)throw Object.assign(new Error(r),{code:r})}})};
window.claude={use:async n=>{if(window.__refuse)throw new Error('no');return n==='db'?db:n==='sample'&&window.__claude?{json:async m=>__sample(JSON.stringify(m))}:null}}})()`
const store = { ...docs },
  all = []
const push = (col) => Promise.all(all.map((c) => c.sync(col)))
async function person(browser, { who, hash = '', phone, claude, clock, init, width = 1280 } = {}) {
  const ctx = await browser.newContext({ viewport: phone ? { width: 390, height: 844 } : { width, height: 800 }, isMobile: !!phone, hasTouch: !!phone, locale: 'en-US' }),
    p = await ctx.newPage(),
    c = { p, fail: null, delay: 0, reply: null, errors: [], warned: 0 }
  p.setDefaultTimeout(5000)
  await ctx.route('https://crm.example/**', (r) => {
    const f = path.join(app, new URL(r.request().url()).pathname.slice(1) || 'index.html')
    return fs.existsSync(f) ? r.fulfill({ path: f }) : r.fulfill({ status: 404, body: '' })
  })
  p.on('pageerror', (e) => c.errors.push(String(e.stack)))
  p.on('dialog', (d) => {
    c.warned++
    d.accept()
  })
  const of = (col) => Object.entries(store).filter(([k]) => k.startsWith(col + '/')).map(([k, data]) => ({ id: k.slice(col.length + 1), data }))
  c.sync = (col) => p.evaluate(([a, b]) => window.__sync && __sync(a, b), [col, of(col)]).catch(() => {})
  await p.exposeFunction('__hello', c.sync)
  await p.exposeFunction('__sample', () => c.reply)
  await p.exposeFunction('__set', async (k, data) => {
    if (c.delay) await new Promise((r) => setTimeout(r, c.delay))
    if (c.fail) return c.fail
    store[k] = data
    push('log')
    return null
  })
  if (who) await p.addInitScript(`if(!sessionStorage.x){sessionStorage.x=1;localStorage.setItem('hm-who','${who}')}`)
  if (claude) await p.addInitScript('window.__claude=1')
  if (init) await p.addInitScript(init)
  await p.addInitScript(SHIM)
  if (clock) await p.clock.install({ time: new Date() })
  await p.goto('https://crm.example/' + hash)
  if (!init) await p.waitForSelector('#cap:not([hidden])')
  c.toast = () => p.$eval('#toast', (t) => (t.matches(':popover-open') ? t.innerText : ''))
  c.board = () => p.$$eval('.col', (x) => Object.fromEntries(x.map((e) => [e.getAttribute('aria-label'), [...e.querySelectorAll('.crd>b')].map((y) => y.innerText)])))
  c.open = () => p.$eval('#dlg', (g) => (g.open ? g.querySelector('h1').innerText : null))
  c.has = (t, sel = 'body') => p.$eval(sel, (e, t) => e.innerText.includes(t), t)
  c.focus = () => p.evaluate(() => document.activeElement.dataset.k || document.activeElement.id || document.activeElement.innerText)
  c.tick = (n = 60) => p.waitForTimeout(n)
  c.close = async () => {
    await p.click('dialog .hd >> text="Close"')
    await c.tick()
  }
  c.card = (n) => p.click(`.crd:has-text("${n}")`)
  c.edit = (f) => p.click(`dialog button[data-k="f:${f}"]`)
  c.drop = async (n, col, y) => {
    const a = await p.locator('.crd', { hasText: n }).boundingBox(),
      b = await p.locator(`.col[aria-label="${col}"]`).boundingBox()
    await p.mouse.move(a.x + 20, a.y + 15)
    await p.mouse.down()
    await p.mouse.move(a.x + 40, a.y + 25, { steps: 3 })
    await p.mouse.move(b.x + 60, y || b.y + 60, { steps: 4 })
    await p.mouse.up()
    await c.tick()
  }
  all.push(c)
  return c
}
const NOTE = 'dialog input[placeholder^="Add a note"]'
const steps = {
  async undo(A) {
    await A.card('Pilot')
    await A.p.fill(NOTE, 'hello')
    await A.p.keyboard.press('Enter')
    await A.tick()
    const said = await A.toast(),
      focus = await A.focus(),
      heard = await A.p.$eval('dialog > .vh', (e) => e.textContent)
    await A.p.click('#toast button')
    await A.tick()
    return { said, focus: focus.startsWith('note '), heard, after: await A.has('hello', 'dialog .sh'), then: await A.toast(), name: await A.p.$eval('#dlg', (e) => e.getAttribute('aria-label')) }
  },
  async failed(A, B) {
    A.fail = 'unavailable'
    await A.edit('problem')
    await A.p.keyboard.type('written with care')
    await A.p.keyboard.press('Enter')
    await A.tick()
    const said = await A.toast()
    A.fail = null
    await A.p.click('#toast button:has-text("Try again")')
    await A.tick()
    return { said, kept: await A.has('written with care', 'dialog .sh'), focus: await A.focus() }
  },
  async drafts(A, B) {
    await A.p.fill(NOTE, 'half a note')
    await A.edit('amount')
    await A.p.keyboard.press('Escape')
    const one = await A.p.inputValue(NOTE)
    await B.p.click('.tick')
    await A.tick()
    const two = await A.p.inputValue(NOTE)
    await A.p.focus(NOTE)
    await A.p.keyboard.press('Home')
    await B.p.click('.tick')
    await A.tick()
    await A.p.keyboard.type('>')
    const three = await A.p.inputValue(NOTE)
    await A.p.fill(NOTE, '')
    return [one, two, three]
  },
  async refused(A) {
    await A.edit('amount')
    await A.p.keyboard.type('12 thousand')
    await A.p.keyboard.press('Enter')
    await A.tick()
    const r = [await A.p.inputValue('dialog input[data-k="f:amount"]'), await A.has('is not a number', 'dialog .fld:has(.ed)')]
    await A.p.fill('dialog input[data-k="f:amount"]', '12000')
    await A.p.keyboard.press('Enter')
    await A.tick()
    return [...r, await A.p.innerText('dialog button[data-k="f:amount"]'), await A.focus()]
  },
  async closing(A) {
    await A.edit('problem')
    await A.p.keyboard.type('typed, then closed')
    await A.p.locator('dialog .hd >> text="Close"').click({ delay: 40 })
    await A.tick(120)
    const shut = await A.open()
    await A.card('Pilot')
    return [shut, await A.has('typed, then closed', 'dialog .sh')]
  },
  async trail(A) {
    await A.p.click('dialog .lnk:has-text("Acme")')
    const there = await A.open()
    await A.p.click('dialog .back')
    await A.tick()
    const back = await A.open()
    await A.p.click('dialog .lnk:has-text("Acme")')
    await A.close()
    await A.card('Pilot')
    await A.p.goBack()
    await A.tick()
    return [there, back, await A.open(), new URL(A.p.url()).hash]
  },
  async history(A) {
    await A.card('Pilot')
    await A.p.click('dialog .chg summary')
    await A.tick()
    const t = await A.p.innerText('dialog .chg')
    await A.close()
    return t
  },
  async needs(A) {
    await A.drop('Second', 'proposal')
    const asked = await A.p.innerText('dialog .ask'),
      focus = await A.focus()
    await A.p.fill('dialog .ed', '2027-02-01')
    await A.p.keyboard.press('Enter')
    await A.tick()
    const said = await A.toast(),
      ask = await A.p.$$eval('dialog .ask', (x) => x.length)
    await A.close()
    return { asked, focus, said, ask, at: (await A.board()).proposal }
  },
  async drop(A) {
    await A.drop('Pilot', 'evaluating', 690)
    return (await A.board()).evaluating
  },
  async mine(A) {
    const both = [await A.p.innerText('.band h1'), await A.has('Bo', '.board')]
    await A.p.click('.sw button:has-text("Mine")')
    await A.tick()
    const own = await A.p.innerText('.band h1')
    await A.p.reload()
    await A.p.waitForSelector('.crd')
    const kept = await A.p.innerText('.band h1')
    await A.p.click('.sw button:has-text("Everyone")')
    return [...both, own, kept]
  },
  async keyboard(A) {
    await A.p.focus('.crd:has-text("Pilot")')
    await A.p.keyboard.press('Enter')
    const o = await A.open()
    await A.p.focus('#say')
    await A.p.keyboard.type('half a thought')
    await A.close()
    const f = await A.focus()
    await A.p.focus('#say')
    await A.p.keyboard.press('Escape')
    const said = await A.p.inputValue('#say')
    await A.p.fill('#say', '')
    return [o, f === ids.Pilot || f, said]
  },
  async twice(A) {
    A.delay = 250
    await A.p.fill('#say', 'Bo called')
    await A.p.keyboard.press('Enter')
    await A.p.keyboard.press('Enter')
    await A.p.fill('#say', 'and next')
    await A.tick(400)
    A.delay = 0
    const n = Object.values(store).filter((d) => d.j.includes('Bo called')).length,
      left = await A.p.inputValue('#say')
    await A.p.fill('#say', '')
    return [n, left]
  },
  async search(A) {
    await A.p.click('nav >> text=Contacts')
    await A.p.click('nav >> text=Companies')
    await A.p.fill('#srch', 'acm')
    await A.p.goBack()
    await A.tick()
    return [await A.p.innerText('.band h1'), await A.p.inputValue('#srch')]
  },
  async links(A) {
    await A.p.click('#rows .row:has-text("Jo")')
    const r = await A.p.$$eval('dialog a[href]', (x) => x.map((e) => [e.innerText, e.getAttribute('href'), e.previousSibling.innerText]))
    await A.p.goBack()
    return r
  },
  async phone(A, B, browser) {
    const F = await person(browser, { who: 'cy', phone: 1, hash: '#b-deal' })
    await F.p.evaluate(() => (document.querySelector('.board').scrollLeft = 640))
    const x = () => F.p.$eval('.board', (e) => e.scrollLeft),
      a = await x()
    await B.p.evaluate(() => (location.hash = 'b-deal'))
    await B.tick()
    await B.drop('Third', 'evaluating')
    await F.tick()
    const b = await x(),
      seen = (await F.board()).evaluating.includes('Third')
    await F.p.evaluate(() => (location.hash = 'l-company'))
    await F.tick()
    const wide = await F.p.evaluate(() => [document.documentElement.scrollWidth, visualViewport.width])
    F.p.evaluate(() => __err('revoked'))
    await F.tick()
    return { scroll: a > 0 && a === b, seen, wide, gone: await F.p.innerText('main'), errors: F.errors }
  },
  async claude(A, B, browser) {
    const C = await person(browser, { who: 'ana', claude: 1 }),
      say = async (reply) => {
        C.reply = reply
        await C.p.fill('#say', 'Spoke to Third')
        await C.p.keyboard.press('Enter')
        await C.p.waitForSelector('#ans .acts')
        await C.tick()
        return C.p.innerText('#ans')
      },
      log = { do: 'log', kind: 'call', text: 'Went well', on: [ids.Third] },
      r = {}
    r.refused = await say({ ops: [log, { do: 'set', ref: ids.Third, set: { stage: 'proposal' } }] })
    await C.p.click('#ans >> text=Cancel')
    await C.p.click('#toast button')
    r.words = await C.p.inputValue('#say')
    await say({ ops: [log, { do: 'set', ref: ids.Third, set: { stage: 'proposal' } }] })
    await C.p.click('#ans >> text=Save just the note')
    await C.p.click('#ok')
    await C.tick()
    r.note = Object.values(store).filter((d) => d.j.includes('Went well')).length
    await say({ ops: [{ do: 'set', ref: ids.Third, set: { amount: 98765 } }] })
    await B.card('Third')
    await B.p.click('dialog >> text="Delete"')
    await B.tick()
    await C.p.click('#ok')
    await C.tick()
    r.gone = await C.p.innerText('#ans')
    r.stored = Object.values(store).some((d) => d.j.includes('98765'))
    r.errors = C.errors
    return r
  },
  async people(A) {
    const s = JSON.parse(store['meta/schema'].j),
      was = store['meta/schema']
    s.people[1] = { id: 'dee', name: 'Dee New' }
    store['meta/schema'] = { ...was, j: JSON.stringify(s) }
    await push('meta')
    await A.tick()
    const r = await A.p.$eval('#who', (e) => [e.innerText, e.value])
    store['meta/schema'] = was
    await push('meta')
    return r
  },
  async unknown(A, B, browser) {
    const N = await person(browser, { hash: '#l-company' })
    await N.p.click('.row:has-text("Acme")')
    await N.p.fill(NOTE, 'who am I')
    await N.p.keyboard.press('Enter')
    await N.p.selectOption('#toast select', 'bo')
    await N.tick()
    return [Object.values(store).filter((d) => d.j.includes('who am I')).length, await N.p.inputValue(NOTE), N.errors]
  },
  async overnight(A, B, browser) {
    const N = await person(browser, { who: 'cy', clock: 1 })
    const a = await N.has('Overdue', 'main')
    await N.p.clock.fastForward(26 * 3600e3)
    await N.tick()
    return [a, await N.has('Overdue', 'main')]
  },
  async odd(A, B, browser) {
    const N = await person(browser, { hash: '#%', who: 'cy' }),
      M = await person(browser, { init: 'window.__refuse=1' })
    await M.tick()
    return [await N.has('Opening your CRM'), await M.p.innerText('main'), N.errors.concat(M.errors)]
  },
  // a record by hand: everything with the keyboard, from Add to Save
  async adding(A, B, browser) {
    const C = await person(browser, { who: 'bo', hash: '#l-contact' }),
      k = C.p.keyboard,
      why = () => C.p.$eval('dialog small.need', (e) => e.innerText),
      events = (t) => Object.values(store).map((d) => d.j).filter((j) => j.includes(t)),
      r = {}
    await C.p.focus('.find .btn')
    await k.press('Enter')
    r.start = await C.focus()
    await k.type('Rosa <img src=x onerror=alert(1)>')
    await k.press('Tab')
    await k.type('JO+a@acme.com')
    await k.press('Enter')
    r.email = [await why(), await C.focus()]
    await C.p.click('dialog >> text="Open it"')
    await C.p.click('dialog .back')
    await C.tick()
    r.kept = await C.p.inputValue('[id="new email"]')
    await C.p.fill('[id="new email"]', 'rosa@acme.com')
    await C.p.focus('[id="new company"]')
    await k.type('acm')
    r.found = await C.p.$$eval('.opts li', (x) => x.map((e) => e.innerText))
    await k.press('Escape')
    r.still = await C.open()
    await k.press('ArrowDown')
    await k.press('Enter')
    r.after = await C.focus()
    // offline: nothing is lost, and trying again stores it once
    C.fail = 'unavailable'
    await C.p.focus('[id="new name"]')
    await k.press('Enter')
    await C.tick(150)
    r.offline = [await C.toast(), await C.open(), events('Rosa').length]
    C.fail = null
    await C.p.click('#toast button:has-text("Try again")')
    await C.tick(100)
    r.saved = [await C.toast(), events('Rosa').length, await C.focus(), await C.p.innerText('#rows .row >> nth=0')]
    r.event = JSON.parse(events('Rosa')[0])
    // from a company: linked already, owner filled in, and a same name asks first
    await C.p.click('nav >> text=Companies')
    await C.p.click('#rows .row:has-text("Acme")')
    await C.p.click('dialog [aria-label="Add deal"]')
    r.form = [await C.p.innerText('dialog .got span'), await C.p.inputValue('[id="new owner"]'), await C.p.$$eval('dialog .fld > label', (x) => x.map((e) => e.innerText))]
    await C.p.fill('[id="new name"]', 'Pilot')
    await k.press('Enter')
    r.same = await why()
    await C.p.fill('[id="new name"]', 'Fourth')
    // someone else adds the same one meanwhile
    store['log/tx_other1111'] = { t: new Date().toISOString(), w: 'cy', j: JSON.stringify([{ t: new Date().toISOString().replace('Z', '000Z'), w: 'cy', tx: 'tx_other1111', n: 0, op: 'put', id: 'deal_other1111', o: 'deal', set: { name: 'Fourth', stage: 'qualifying', company: ids.Acme } }]) }
    await push('log')
    await C.tick()
    r.typed = await C.p.inputValue('[id="new name"]')
    await k.press('Enter')
    r.raced = await why()
    await C.p.click('dialog >> text="Add anyway"')
    await C.tick(100)
    r.back = [await C.open(), await C.focus(), await C.p.$$eval('dialog .row', (x) => x.filter((e) => e.innerText.startsWith('Fourth')).length)]
    // a required field left empty, and a company that isn't here yet
    await C.close()
    await C.p.click('nav >> text=Deals')
    await C.p.click('.find .btn')
    await C.p.fill('[id="new name"]', 'Fifth')
    await k.press('Enter')
    r.missing = await why()
    await C.p.fill('[id="new company"]', 'Zed')
    r.neu = await C.p.$$eval('.opts li', (x) => x.map((e) => e.innerText))
    await k.press('Enter')
    await C.p.fill('[id="new amount"]', '5k')
    await k.press('Enter')
    await C.tick(40) // the form is gone and Add has the focus back
    await k.press('Enter')
    await C.tick(100)
    r.twice = [await C.open(), events('Fifth').length]
    r.fifth = JSON.parse(events('Fifth')[0]).filter((e) => e.set).map((e) => e.set)
    r.errors = C.errors
    await C.p.context().close()
    return r
  },
  async notes(A, B, browser) {
    const C = await person(browser, { who: 'cy', hash: '#l-company' }),
      last = (t) => JSON.parse(Object.values(store).map((d) => d.j).find((j) => j.includes(t)))[0]
    await C.p.click('#rows .row:has-text("Acme")')
    const kinds = await C.p.$$eval('dialog .how option', (x) => x.map((e) => e.value)),
      at = await C.p.inputValue('dialog .how input')
    await C.p.fill(NOTE, 'plain one')
    await C.p.keyboard.press('Enter')
    await C.tick()
    await C.p.selectOption('dialog .how select', 'meeting')
    await C.p.fill('dialog .how input', '2026-11-05T14:30')
    await C.p.fill(NOTE, 'met them')
    await C.p.keyboard.press('Enter')
    await C.tick()
    const again = await C.p.inputValue('dialog .how select')
    return { kinds, at, plain: last('plain one'), met: last('met them'), again, errors: C.errors }
  },
  async clearing(A, B, browser) {
    const C = await person(browser, { who: 'cy', hash: '#l-deal' })
    await C.p.click('#rows .row:has-text("Fifth")')
    const order = await C.p.$$eval('dialog .fld > span', (x) => x.map((e) => e.innerText))
    await C.p.click('dialog [aria-label="Change company"]')
    await C.p.fill('dialog .ed', '')
    await C.p.keyboard.press('Enter')
    await C.tick()
    const company = await C.toast()
    await C.edit('name')
    await C.p.fill('dialog .ed', '')
    await C.p.keyboard.press('Enter')
    await C.tick()
    return { order, company, name: await C.p.innerText('dialog small.need'), errors: C.errors }
  },
  async leaving(A, B) {
    B.delay = 1000
    await B.p.evaluate(() => (location.hash = 'b-deal'))
    await B.drop('Pilot', 'qualifying')
    await B.tick(800)
    const said = await B.toast()
    await B.p.close({ runBeforeUnload: true })
    await A.tick(100)
    return [said, B.warned]
  },
}
;(async () => {
  let b
  try {
    b = await chromium.launch()
  } catch {
    process.exit(3)
  }
  const A = await person(b, { who: 'ana', hash: '#b-deal' }),
    B = await person(b, { who: 'bo' }),
    out = {}
  for (const [k, fn] of Object.entries(steps)) {
    try {
      out[k] = await fn(A, B, b)
    } catch (e) {
      out[k] = 'STOPPED ' + String(e).slice(0, 400)
    }
  }
  out.errors = A.errors.concat(B.errors)
  console.log(JSON.stringify(out))
  await b.close()
})()

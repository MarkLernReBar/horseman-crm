// The part of Horseman CRM that a web page needs: replay the log, check a change, write it as events.
// It reads and writes exactly what scripts/crm.py does; tests/test_app.py holds the two together.
;(function (root, make) {
  if (typeof module === 'object' && module.exports) module.exports = make()
  else root.Horseman = make()
})(this, function () {
  'use strict'
  const ALPHA = '23456789abcdefghjkmnpqrstvwxyz'
  const list = (v) => (v == null ? [] : Array.isArray(v) ? v.slice() : [v])
  const blank = (v) => v == null || v === '' || (Array.isArray(v) && !v.length)
  const uniq = (a) => [...new Set(a)]
  const name = (o) => (typeof o === 'string' ? o : o.name)
  function id(prefix) {
    const b = new Uint8Array(9)
    crypto.getRandomValues(b)
    return prefix + '_' + [...b].map((x) => ALPHA[x % ALPHA.length]).join('')
  }
  // the browser's own answers later, and a change is worked out in one go
  function sha256(text) {
    const root = (n, k) => Math.floor((n ** (1 / k) % 1) * 2 ** 32) | 0,
      P = []
    for (let n = 2; P.length < 64; n++) if (P.every((p) => n % p)) P.push(n)
    const K = P.map((p) => root(p, 3)),
      h = P.slice(0, 8).map((p) => root(p, 2)),
      m = new TextEncoder().encode(text),
      b = new Uint8Array((((m.length + 8) >> 6) + 1) << 6),
      dv = new DataView(b.buffer),
      rot = (x, n) => (x >>> n) | (x << (32 - n))
    b.set(m)
    b[m.length] = 128
    dv.setUint32(b.length - 4, m.length * 8)
    for (let o = 0; o < b.length; o += 64) {
      const w = P.map((_, i) => (i < 16 ? dv.getInt32(o + i * 4) : 0))
      for (let i = 16; i < 64; i++)
        w[i] = (w[i - 16] + (rot(w[i - 15], 7) ^ rot(w[i - 15], 18) ^ (w[i - 15] >>> 3)) + w[i - 7] + (rot(w[i - 2], 17) ^ rot(w[i - 2], 19) ^ (w[i - 2] >>> 10))) | 0
      let [a, c, d, e, f, g, j, k] = h
      for (let i = 0; i < 64; i++) {
        const x = (k + (rot(f, 6) ^ rot(f, 11) ^ rot(f, 25)) + ((f & g) ^ (~f & j)) + K[i] + w[i]) | 0,
          y = ((rot(a, 2) ^ rot(a, 13) ^ rot(a, 22)) + ((a & c) ^ (a & d) ^ (c & d))) | 0
        ;[a, c, d, e, f, g, j, k] = [(x + y) | 0, a, c, d, (e + x) | 0, f, g, j]
      }
      ;[a, c, d, e, f, g, j, k].forEach((x, i) => (h[i] = (h[i] + x) | 0))
    }
    return h.flatMap((x) => [x >>> 24, (x >>> 16) & 255, (x >>> 8) & 255, x & 255])
  }
  // an id worked out from what called for the thing, so two copies that both make it make one and the same: same_id() in scripts/crm.py
  const sameId = (prefix, key) => prefix + '_' + sha256(key).slice(0, 9).map((x) => ALPHA[x % ALPHA.length]).join('')
  // the same as norm_title() in scripts/crm.py: a mark is part of a word, and so is the end of "C++" and "C#"
  function norm(s) {
    const one = (x) => x.replace(/\s+/g, ' ').trim(),
      w = fold(s).replace(/[\p{L}\p{N}_][+#]+(?![\p{L}\p{N}_+#])|[^\p{L}\p{N}\p{M}_\s]/gu, (x) => (x.length > 1 && /[+#]$/.test(x) ? x : ' '))
    return one(w.replace(/(^|[^\p{L}\p{N}_])(?:inc|incorporated|llc|ltd|limited|co|corp|corporation|company|gmbh|plc|sa|bv|pty|the)(?![\p{L}\p{N}_])/gu, '$1 ')) || one(w) || one(fold(s))
  }
  class Stop extends Error {}

  // ---- schema helpers
  // the former names of a field's options, each with the name it has now
  function optWas(d) {
    const names = d.options.map(name),
      m = new Map()
    for (const o of d.options) if (typeof o !== 'string') for (const w of list(o.was)) if (!names.includes(w)) m.set(w, o.name)
    return m
  }
  const renamed = (was, v) => (!was ? v : Array.isArray(v) ? (v.some((x) => was.has(x)) ? uniq(v.map((x) => (was.has(x) ? was.get(x) : x))) : v) : was.has(v) ? was.get(v) : v)
  function prep(schema) {
    const m = { schema, objects: schema.objects, objWas: {}, fldWas: {}, optWas: Object.create(null), stage: {} }
    for (const [n, o] of Object.entries(schema.objects)) {
      for (const w of list(o.was)) m.objWas[w] = n
      m.fldWas[n] = {}
      for (const [f, d] of Object.entries(o.fields)) {
        for (const w of list(d.was)) m.fldWas[n][w] = f
        if (d.type === 'stage') m.stage[n] = f
        const w = d.type === 'stage' || d.type === 'choice' ? optWas(d) : new Map()
        if (w.size) (m.optWas[n] = m.optWas[n] || Object.create(null))[f] = w
      }
    }
    return m
  }

  // ---- replay
  // Is this log entry one we could have written? The same rules as sound() in scripts/crm.py.
  const STAMP = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{1,6})?Z$/,
    DAY = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/
  const EVERY = /^[1-9][0-9]{0,2}[dwmy]$/,
    OFTEN = { daily: '1d', weekly: '1w', fortnightly: '2w', biweekly: '2w', monthly: '1m', quarterly: '3m', yearly: '1y', annually: '1y' }
  // how often a task comes back, and the date one step on: the same as every() and later() in scripts/crm.py
  function every(v) {
    const t = String(v).trim().toLowerCase(),
      m = /^(?:every\s+)?(\d*)\s*(d|w|m|q|y|days?|weeks?|months?|quarters?|years?)$/.exec(t),
      n = m && Number(m[1] || 1),
      x = OFTEN[t] || (m && (m[2][0] === 'q' ? n * 3 + 'm' : n + m[2][0]))
    if (!x || !EVERY.test(x)) throw new Stop("'" + v + "' isn't a time between tasks. Try \"every 6 weeks\"")
    return x
  }
  function later(d, ev, day) {
    const n = parseInt(ev, 10),
      u = ev.slice(-1)
    if (u === 'd' || u === 'w') return plus(d, n * (u === 'w' ? 7 : 1))
    const [y, m, dd] = d.split('-').map(Number),
      k = y * 12 + m - 1 + n * (u === 'y' ? 12 : 1),
      Y = Math.floor(k / 12),
      M = k % 12,
      last = new Date(Date.UTC(Y, M + 1, 0)).getUTCDate()
    return new Date(Date.UTC(Y, M, Math.min(day || dd, last))).toISOString().slice(0, 10)
  }
  // marks people leave out; in other scripts a mark makes another letter
  const MARKS = /[\u0300-\u036f\u0483-\u0487\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e4\u06e7\u06e8\u06ea-\u06ed\ufe0f]/g
  const fold = (s) => String(s).toLowerCase().normalize('NFKD').replace(MARKS, '')
  const days_ = new Map() // the same few thousand days come up again and again
  const realDay = (s) => {
      let r = days_.get(s)
      if (r === undefined) days_.set(s, (r = DAY.test(s) && s.slice(0, 4) > '0001' && new Date(s + 'T00:00:00Z').toISOString().slice(0, 10) === s))
      return r
    },
    realTime = (s) => STAMP.test(s) && realDay(s.slice(0, 10))
  // The value as this kind of field holds it, or null if it can't be one. The same as fit() in scripts/crm.py.
  function fit(d, v) {
    const ty = d.type
    const one = (x) => {
      const num = typeof x === 'number' && Math.abs(x) <= 1e15
      if (ty === 'number' || ty === 'money') return num ? x : typeof x === 'string' && /^-?\d{1,15}(\.\d{1,6})?$/.test(x) ? Number(x) : null
      if (ty === 'bool') return typeof x === 'boolean' ? x : null
      if (ty === 'date' || ty === 'datetime') return typeof x === 'string' && (realDay(x) || (ty === 'datetime' && realTime(x))) ? x : null
      if (typeof x === 'string') return x || null
      return num && (ty === 'text' || ty === 'phone') ? String(x) : null
    }
    if (ty === 'formula') return null
    if (Array.isArray(v)) {
      const xs = v.filter((x) => x != null && x !== '').map(one)
      return !xs.length || xs.includes(null) || (xs.length > 1 && !d.many) ? null : d.many ? xs : xs[0]
    }
    const x = one(v)
    return x === null ? null : d.many ? [x] : x
  }
  function sound(e) {
    const str = (v) => typeof v === 'string',
      len = (v) => [...v].length,
      text = (v) => str(v) && v.length > 0 && (v.length <= 200 || len(v) <= 200),
      obj = (v) => v != null && typeof v === 'object' && !Array.isArray(v),
      one = (v) => v == null || str(v) || typeof v === 'boolean' || (typeof v === 'number' && isFinite(v)),
      val = (v) => one(v) || (Array.isArray(v) && v.every(one)),
      vals = (k) => e[k] == null || (obj(e[k]) && Object.values(e[k]).every(val)),
      ids = (k) => e[k] == null || (Array.isArray(e[k]) && e[k].every(text)),
      maybe = (k) => e[k] == null || str(e[k])
    if (!obj(e) || !str(e.t) || !realTime(e.t) || !text(e.w) || !text(e.tx) || !text(e.op) || !Number.isSafeInteger(e.n) || e.n < 0 || !maybe('src') || !maybe('id')) return false
    if (e.at != null && !(str(e.at) && (realTime(e.at) || realDay(e.at)))) return false
    if (['put', 'act', 'task', 'del', 'res', 'merge'].includes(e.op) && !text(e.id)) return false
    if (e.op === 'put') return maybe('o') && vals('set') && vals('add') && vals('rm') && ids('ext') && (e.ext || []).every((x) => x.includes(':')) && (e.began == null || (str(e.began) && (realTime(e.began) || realDay(e.began))))
    if (e.op === 'act') return str(e.kind) && str(e.text) && ids('on')
    if (e.op === 'task') {
      if (!vals('set') || !ids('on')) return false
      const s = e.set || {},
        keys = ['title', 'due', 'owner', 'done', 'every']
      return Object.keys(s).every((k) => keys.includes(k) && (str(s[k]) || (k !== 'title' && s[k] === null))) && (!s.due || realDay(s.due)) && (!s.done || realDay(s.done) || realTime(s.done)) && (!s.every || EVERY.test(s.every))
    }
    if (e.op === 'merge') return text(e.from) && e.from !== e.id
    if (e.op === 'undo') return text(e.target)
    if (e.op === 'purge') return e.ids != null && ids('ids')
    if (e.op === 'ran') return e.txs != null && ids('txs')
    return e.op !== 'sync' || text(e.system)
  }
  function replay(schema, events) {
    const s = Object.assign(prep(schema), {
      recs: {},
      acts: {},
      tasks: {},
      changes: [],
      redirect: {},
      txs: {},
      undone: new Set(),
      purged: new Set(),
      lastT: '',
    })
    const seen = new Set(),
      purged = s.purged
    const evs = events.filter((e) => {
      if (!sound(e)) return false
      const k = e.tx + '#' + e.n
      if (seen.has(k)) return false
      seen.add(k)
      return true
    })
    const c = (a, b) => (a < b ? -1 : a > b ? 1 : 0)
    evs.sort((a, b) => c(a.t, b.t) || c(a.w, b.w) || c(a.tx, b.tx) || a.n - b.n)
    for (let i = evs.length - 1; i >= 0; i--) if (evs[i].op === 'undo' && !s.undone.has(evs[i].tx)) s.undone.add(evs[i].target)
    // tasks whose every creation was undone: giving one a new title afterwards must not bring it back
    const made = {}
    if (s.undone.size) for (const e of evs) if (e.op === 'task' && e.set && 'title' in e.set && (!(e.id in made) || e.once)) made[e.id] = made[e.id] || !s.undone.has(e.tx)
    s.unmade = new Set(Object.keys(made).filter((i) => !made[i]))
    for (const e of evs) if (e.op === 'purge') e.ids.forEach((x) => purged.add(x))
    for (const e of evs) {
      if (e.t > s.lastT) s.lastT = e.t
      ;(s.txs[e.tx] = s.txs[e.tx] || { t: e.t, w: e.w, events: [] }).events.push(e)
      if (!s.undone.has(e.tx) && !purged.has(e.id)) apply(s, e)
    }
    settle(s)
    return s
  }
  function final(s, i) {
    for (let k = 0; s.redirect[i] && k < 50; k++) i = s.redirect[i]
    return i
  }
  function apply(s, e) {
    const at = e.at || e.t
    if (e.renamed === true) return // a rename, written out for copies that don't know "was" on an option. Here the names below say it
    if (e.op === 'put') {
      const i = final(s, e.id)
      let r = s.recs[i]
      if (!r) {
        if (!e.o) return
        r = s.recs[i] = { id: i, o: s.objWas[e.o] || e.o, f: {}, created: at, by: e.w, updated: e.t, deleted: false, ext: [] }
      } else if (e.once) return // made in two copies that were joined since
      const was = s.fldWas[r.o] || {},
        opts = s.optWas[r.o],
        neu = {}
      // an option that got another name since: whatever wrote the old one, and whenever, meant this one
      if (opts) {
        e = { ...e }
        for (const m of ['set', 'add', 'rm']) if (e[m]) e[m] = Object.fromEntries(Object.entries(e[m]).map(([k, v]) => [k, renamed(opts[was[k] || k], v)]))
      }
      r.updated = e.t
      if (e.began && e.began < r.created) r.created = e.began // it can only move back, so two copies agree whichever is read first
      for (const x of e.ext || []) if (!r.ext.includes(x)) r.ext.push(x)
      for (const [k, v] of Object.entries(e.set || {})) neu[was[k] || k] = v
      for (let [k, v] of Object.entries(e.add || {})) {
        k = was[k] || k
        neu[k] = uniq(list(k in neu ? neu[k] : r.f[k]).concat(list(v)))
      }
      for (let [k, v] of Object.entries(e.rm || {})) {
        k = was[k] || k
        const x = list(v)
        neu[k] = list(k in neu ? neu[k] : r.f[k]).filter((y) => !x.includes(y) && !(s.redirect[y] && x.includes(final(s, y))))
      }
      for (let [k, v] of Object.entries(neu)) {
        const old = k in r.f ? r.f[k] : null
        if (blank(v)) {
          delete r.f[k]
          v = null
        } else r.f[k] = v
        if (JSON.stringify(old) !== JSON.stringify(v)) s.changes.push({ at, by: e.w, id: i, field: k, old, new: v, tx: e.tx, src: e.src })
      }
    } else if (e.op === 'act')
      s.acts[e.id] = { id: e.id, at, kind: e.kind, text: e.text, by: typeof e.by === 'string' && e.by ? e.by : e.w, on: list(e.on), src: e.src || null, deleted: false }
    else if (e.op === 'task') {
      let t = s.tasks[e.id]
      if (!t) {
        if (!e.set || !('title' in e.set) || s.unmade.has(e.id)) return
        t = s.tasks[e.id] = { id: e.id, title: '', due: null, owner: null, done: null, every: null, on: [], created: at, deleted: false }
      }
      else if (e.once) return // made in two copies that were joined since
      Object.assign(t, e.set || {})
      if (e.set && 'due' in e.set) {
        delete t.day
        if (Number.isInteger(e.day) && e.day >= 1 && e.day <= 31) t.day = e.day
      }
      if (e.on != null) t.on = list(e.on)
    } else if (e.op === 'del' || e.op === 'res') {
      for (const m of [s.recs, s.acts, s.tasks]) if (m[e.id]) m[e.id].deleted = e.op === 'del'
    } else if (e.op === 'merge') {
      if (final(s, e.id) === e.from) return
      s.redirect[e.from] = e.id
      if (s.recs[e.from]) s.recs[e.from].deleted = true
    }
  }
  function settle(s) {
    const ok = (i) => s.recs[i] && !s.recs[i].deleted,
      fix = (v) => uniq(list(v).map((i) => final(s, i))).filter(ok)
    for (const r of Object.values(s.recs))
      for (const [f, d] of Object.entries((s.objects[r.o] || { fields: {} }).fields)) {
        if (f in r.f) {
          const v = fit(d, r.f[f])
          if (v === null) delete r.f[f]
          else r.f[f] = v
        }
        if (d.type === 'link' && f in r.f) {
          // when two merged records were linked to each other, that link goes
          const v = fix(list(r.f[f]).filter((x) => x === r.id || final(s, x) !== r.id)).filter((x) => list(d.to).includes(s.recs[x].o))
          if (!v.length) delete r.f[f]
          else r.f[f] = d.many ? v : v[0]
        }
      }
    for (const x of Object.values(s.acts).concat(Object.values(s.tasks))) x.on = fix(x.on)
  }

  // ---- reading
  const live = (s, o) => Object.values(s.recs).filter((r) => !r.deleted && s.objects[r.o] && (!o || r.o === o))
  function title(s, i) {
    const r = s.recs[i]
    return !r ? '?' : String(r.f[(s.objects[r.o] || {}).title] || i)
  }
  const zones = {}
  // the calendar in the CRM's own time zone, or this device's if that zone is unknown here
  function calendar(s) {
    const z = String(s.schema.timezone || '')
    if (!zones[z]) {
      const o = { year: 'numeric', month: '2-digit', day: '2-digit' }
      try {
        zones[z] = new Intl.DateTimeFormat('en-CA', z ? { ...o, timeZone: z } : o)
      } catch (e) {
        zones[z] = new Intl.DateTimeFormat('en-CA', o)
      }
    }
    return zones[z]
  }
  const today = (s) => calendar(s).format(new Date())
  function localDay(s, ts) {
    if (!ts) return null
    if (ts.length === 10) return ts
    return calendar(s).format(new Date(ts.replace(/(\.\d{3})\d+Z$/, '$1Z')))
  }
  const plus = (d, n) => {
    const x = new Date(d + 'T12:00:00Z')
    x.setUTCDate(x.getUTCDate() + n)
    return x.toISOString().slice(0, 10)
  }
  const days = (a, b) => Math.round((Date.parse(b + 'T12:00:00Z') - Date.parse(a + 'T12:00:00Z')) / 864e5)
  function stageDef(s, r) {
    const f = s.stage[r.o]
    return f && r.f[f] ? s.objects[r.o].fields[f].options.find((x) => x.name === r.f[f]) || null : null
  }
  function times(s) {
    const last = {},
      since = {}
    for (const a of Object.values(s.acts)) if (!a.deleted) for (const i of a.on) if (a.at > (last[i] || '')) last[i] = a.at
    for (const c of s.changes) {
      const r = s.recs[c.id]
      if (r && c.field === s.stage[r.o] && c.new != null) since[c.id] = c.at
    }
    return { last, since }
  }
  function brief(s) {
    const t = today(s),
      { last, since } = times(s),
      out = { overdue: [], today: [], soon: [], undated: [], quiet: [], dates: [] }
    for (const k of Object.values(s.tasks)
      .filter((k) => !k.deleted && !k.done)
      .sort((a, b) => ((a.due || '9') < (b.due || '9') ? -1 : 1))) {
      const n = k.due ? days(t, k.due) : null
      if (n == null) out.undated.push(k)
      else if (n < 0) out.overdue.push(k)
      else if (n === 0) out.today.push(k)
      else if (n <= 7) out.soon.push(k)
    }
    for (const r of live(s)) {
      const o = s.objects[r.o],
        st = stageDef(s, r),
        open = !st || st.kind === 'open',
        lim = (st || {}).stale_days || o.stale_days
      for (const [f, d] of Object.entries(o.fields))
        if (d.deadline && !d.many && open && r.f[f]) {
          const n = days(t, localDay(s, r.f[f]))
          if (n <= 14) out.dates.push({ id: r.id, field: f, date: r.f[f], days: n })
        }
      if (open && lim && r.f.do_not_contact !== true) {
        const touch = [last[r.id], since[r.id], r.created].filter(Boolean).sort().pop(),
          n = days(localDay(s, touch), t)
        if (n > lim) out.quiet.push({ id: r.id, days: n, limit: lim })
      }
    }
    const val = (i) => {
      const r = s.recs[i]
      return Number(r.f[s.objects[r.o].value]) || 0
    }
    out.quiet.sort((a, b) => val(b.id) - val(a.id) || b.days - a.days)
    out.dates.sort((a, b) => Math.abs(a.days) - Math.abs(b.days))
    return out
  }
  function show(s, d, v) {
    if (v == null) return ''
    if (Array.isArray(v)) return v.map((x) => show(s, d, x)).join(', ')
    if (d.type === 'link') return title(s, v)
    if (d.type === 'money' || d.as === 'money')
      return Number(v).toLocaleString(undefined, {
        style: 'currency',
        currency: /^[A-Za-z]{3}$/.test(s.schema.currency || 'USD') ? s.schema.currency || 'USD' : 'XXX',
        minimumFractionDigits: v % 1 ? 2 : 0,
        maximumFractionDigits: v % 1 ? 2 : 0,
      })
    if (d.type === 'bool') return v ? 'yes' : 'no'
    if (d.type === 'person') {
      const p = (s.schema.people || []).find((p) => p.id === v)
      return p ? p.name || p.id : String(v)
    }
    return typeof v === 'number' ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(v)
  }
  function find(s, text, o) {
    const dg = String(text).replace(/\D/g, ''),
      num = dg.length >= 7 && /^[\d\s()+.x-]+$/.test(text) ? dg.replace(/^0+/, '') : null
    const w = fold(text).split(/\s+/).filter(Boolean)
    return live(s, o)
      .map((r) => {
        const t = fold(title(s, r.id)),
          hay =
            t +
            ' ' +
            Object.entries(r.f)
              .map(([k, v]) => {
                const d = s.objects[r.o].fields[k]
                return d ? fold(show(s, d, v)) : ''
              })
              .join(' ')
        return (num && hay.includes(num)) || w.every((x) => hay.includes(x)) ? [w.every((x) => t.includes(x)) ? 0 : 1, t, r] : null
      })
      .filter(Boolean)
      .sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1))
      .map((x) => x[2])
  }
  // what makes two values of a unique field the same: +1 212 555 0100 and 212-555-0100 are one number
  function key(d, v) {
    if (d.type === 'phone') {
      const [n, ...x] = String(v).split(' x'),
        g = n.replace(/\D/g, '').replace(/^1(?=[2-9]\d{9}$)/, '') + (x.length ? ' x' + x.join(' x') : '')
      if (g) return g
    }
    return String(v).toLowerCase()
  }
  function lookup(s, ref, only) {
    ref = String(ref).trim()
    only = list(only)
    const i = final(s, ref),
      rs = live(s).filter((r) => !only.length || only.includes(r.o))
    if (s.recs[i] && !s.recs[i].deleted) return !only.length || only.includes(s.recs[i].o) ? [i] : []
    const low = ref.toLowerCase(),
      m = /^([a-z][a-z0-9_]*):([^]+)$/.exec(ref),
      as = m && (s.objWas[m[1]] || m[1])
    if (m && s.objects[as]) return !only.length || only.includes(as) ? lookup(s, m[2], as) : []
    let h = rs.filter((r) => r.ext.includes(ref))
    if (!h.length) {
      // as each field would hold it: "Jo@X.com", "https://www.x.com/about", "(212) 555-0100"
      const keys = {}
      for (const [o, ob] of Object.entries(s.objects))
        for (const [f, d] of Object.entries(ob.fields))
          if (d.unique && !(d.type === 'domain' && ref.includes('@') && !only.length))
            try {
              keys[o + '.' + f] = key(d, d.type === 'link' ? ref : coerce(s, d, ref))
            } catch (e) {
              if (!(e instanceof Stop)) throw e
            }
      h = rs.filter((r) => Object.entries(s.objects[r.o].fields).some(([f, d]) => r.o + '.' + f in keys && list(r.f[f]).some((v) => key(d, v) === keys[r.o + '.' + f])))
    }
    if (h.length) return h.map((r) => r.id)
    h = rs.filter((r) => norm(title(s, r.id)) === norm(ref))
    const x = h.filter((r) => title(s, r.id).toLowerCase() === low)
    return (x.length ? x : h).map((r) => r.id)
  }

  // ---- values
  const MONTHS = 'january february march april may june july august september october november december'.split(' ')
  function ymd(y, m, d, v) {
    const x = String(y).padStart(4, '0') + '-' + String(m).padStart(2, '0') + '-' + String(d).padStart(2, '0')
    if (!realDay(x)) throw new Stop("'" + v + "' is not a real date")
    return x
  }
  // reads what parse_date() in scripts/crm.py reads, the same way
  function parseDate(s, v) {
    let x = String(v).trim().toLowerCase()
    const t = today(s)
    if (['today', 'tomorrow', 'yesterday'].includes(x)) return plus(t, { today: 0, tomorrow: 1, yesterday: -1 }[x])
    let m = x.match(/^([+-]\d+)\s*(d|w|m)?$/)
    if (m) {
      const n = m[1] * { d: 1, w: 7, m: 30 }[m[2] || 'd'],
        far = Math.abs(n) > 3e6 ? '' : plus(t, n)
      if (!realDay(far)) throw new Stop("'" + v + "' is too far away")
      return far
    }
    m = x.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[t ].*)?$/)
    if (m) return ymd(+m[1], +m[2], +m[3], v)
    m = x.match(/^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})(?:[t, ].*)?$/)
    if (m) {
      const a = +m[1],
        b = +m[2],
        y = +m[3] + (+m[3] > 99 ? 0 : +m[3] < 70 ? 2000 : 1900)
      let order = s.schema.date_order
      if (order !== 'mdy' && order !== 'dmy') {
        if (a > 12) order = 'dmy'
        else if (b > 12 || a === b) order = 'mdy'
        else throw new Stop("'" + v + "' could be two dates; write it like 2027-03-04")
      }
      return order === 'mdy' ? ymd(y, a, b, v) : ymd(y, b, a, v)
    }
    x = x
      .replace(/(\d)(st|nd|rd|th)\b/g, '$1')
      .replace(/^(mon|tues?|wed(nes)?|thu(rs)?|fri|sat(ur)?|sun)(day)?,?\s+/, '')
      .replace(/(\d{4})[, ]+(at )?\d{1,2}:\d{2}.*$/, '$1')
      .replace(/\./g, '')
    const month = (w) => MONTHS.findIndex((n) => w === n || w === n.slice(0, 3)) + 1
    m = x.match(/^([a-z]+) +(\d{1,2}),? +(\d{4})$/)
    if (m && month(m[1])) return ymd(+m[3], month(m[1]), +m[2], v)
    m = x.match(/^(\d{1,2})[ -]+([a-z]+)[ -]+(\d{4})$/)
    if (m && month(m[2])) return ymd(+m[3], month(m[2]), +m[1], v)
    throw new Stop("'" + v + "' is not a date I can read")
  }
  // a time of day in the CRM's own zone, as UTC
  function toUtc(s, day, h, mi, sec) {
    const o = { hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: calendar(s).resolvedOptions().timeZone },
      f = new Intl.DateTimeFormat('en-US', o),
      want = Date.parse(day + 'T' + [h, mi, sec].map((x) => String(x).padStart(2, '0')).join(':') + 'Z'),
      off = (ms) => {
        const p = Object.fromEntries(f.formatToParts(new Date(ms)).map((x) => [x.type, x.value]))
        return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - ms
      }
    return new Date(want - off(want - off(want))).toISOString().replace('Z', '000Z')
  }
  // a date stays a date; a time becomes UTC. The same as parse_when() in scripts/crm.py.
  function when(s, v) {
    const x = String(v)
      .trim()
      .replace(/(\d)\s*(utc|gmt)$/i, '$1Z')
    const safe = (f) => {
      let r = ''
      try {
        r = f()
      } catch (e) {
        if (!(e instanceof RangeError)) throw e
      }
      if (!realTime(r)) throw new Stop("'" + v + "' is too far away")
      return r
    }
    if (x.toLowerCase() === 'now') return new Date().toISOString().replace('Z', '000Z')
    let m = x.match(/^(\d{4}-\d\d-\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(?:\.\d+)?)?\s*(Z|[+-]\d\d:?\d\d)?$/i)
    if (m && +m[2] < 24 && +m[3] < 60 && +(m[4] || 0) < 60) {
      const day = parseDate(s, m[1]),
        z = m[5]
      return safe(() => !z ? toUtc(s, day, +m[2], +m[3], +(m[4] || 0)) : new Date(day + 'T' + m[2] + ':' + m[3] + ':' + (m[4] || '00') + (/z/i.test(z) ? 'Z' : z.slice(0, 3) + ':' + z.slice(-2))).toISOString().replace('Z', '000Z'))
    }
    m = x.match(/^(.*\d{4}|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2}|today|tomorrow|yesterday)(?:,| at)?\s+(\d{1,2})(?::(\d{2})(?::\d{2}(?:\.\d+)?)?(?!\d)|(?=\s*[ap]\.?m))\s*([ap])?\.?(?:m\.?)?$/i)
    if (m && +m[2] < 24 && +(m[3] || 0) < 60) return safe(() => toUtc(s, parseDate(s, m[1]), m[4] ? (+m[2] % 12) + (m[4].toLowerCase() === 'p' ? 12 : 0) : +m[2], +(m[3] || 0), 0))
    // never keep the day and drop the hour without a word
    if (/\d:\d\d|\d\s*[ap]\.?m\b/i.test(x)) throw new Stop("'" + v + "' is not a time I can read; write 2027-03-04 14:30")
    return parseDate(s, x)
  }
  const DOLLARS = 'USD CAD AUD NZD SGD HKD TWD MXN ARS CLP COP BRL'.split(' ')
  const SIGNS = { '€': 'EUR', '£': 'GBP', '¥': 'JPY', '₹': 'INR' }
  function person(s, v) {
    const ps = s.schema.people || [],
      w = v.trim().toLowerCase(),
      p =
        ps.find((p) => [p.id, p.name, ...list(p.email)].some((x) => x && String(x).toLowerCase() === w)) ||
        ps.filter((p) => String(p.name || '').toLowerCase().split(' ')[0] === w)
    return Array.isArray(p) ? (p.length === 1 ? p[0] : null) : p
  }
  function coerce(s, d, v) {
    if (typeof v === 'string') v = v.trim()
    if (v !== null && typeof v === 'object') throw new Stop('expected one value')
    const t = d.type
    if (t === 'number' || t === 'money') {
      if (typeof v === 'boolean') throw new Stop('expected a number')
      if (typeof v === 'string') {
        let x = v
        if (t === 'money') {
          const base = (s.schema.currency || 'USD').toUpperCase(),
            code = /\b(USD|EUR|GBP|JPY|INR|CAD|AUD|CHF)\b/gi
          if (x.includes('$') && !DOLLARS.includes(base)) throw new Stop("'" + v + "' is in dollars; this CRM keeps " + base)
          for (const c of [...x].map((c) => SIGNS[c]).filter(Boolean).concat((x.match(code) || []).map((c) => c.toUpperCase())))
            if (c !== base) throw new Stop("'" + v + "' is in " + c + '; this CRM keeps ' + base)
          x = x.replace(code, '').replace(/[$€£¥₹]/g, '')
        }
        x = x.replace(/[\s']/g, '').replace(/\u2212/g, '-')
        const neg = x.match(/^\((.+)\)$/) || x.match(/^([\d.,]+)-$/) // accountants' minus
        if (neg) x = '-' + neg[1]
        const m = x.match(/^(.*?)(k|mm|m|bn|b|%)?$/i)
        let body = m[1]
        // 1.234,56 and 12,50 as much of Europe writes them
        if (/^-?\d{1,3}(\.\d{3})+,\d+$/.test(body) || /^-?\d+,\d{1,2}$/.test(body) || /^-?\d{1,3}(\.\d{3}){2,}$/.test(body)) body = body.replace(/\./g, '').replace(',', '.')
        body = body.replace(/,/g, '')
        if (!/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(body)) throw new Stop("'" + v + "' is not a number")
        v = Number(body) * ({ k: 1e3, m: 1e6, mm: 1e6, bn: 1e9, b: 1e9 }[(m[2] || '').toLowerCase()] || 1)
      }
      if (!isFinite(v)) throw new Stop('not a number')
      if (Math.abs(v) > 1e15) throw new Stop("'" + v + "' is too large a number")
      return Math.round(v * 1e6) / 1e6
    }
    if (t === 'bool') {
      if (typeof v === 'boolean') return v
      if (/^(true|yes|y|1)$/i.test(v)) return true
      if (/^(false|no|n|0)$/i.test(v)) return false
      throw new Stop("'" + v + "' is not yes or no")
    }
    if (t === 'date') return parseDate(s, v)
    if (t === 'datetime') return when(s, v)
    v = String(v)
    if (t === 'email') {
      v = v.toLowerCase().replace(/^mailto:/, '')
      if (!/^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;.]+$/.test(v)) throw new Stop("'" + v + "' is not an email address")
    }
    if (t === 'phone') {
      const ext = v.match(/(?:ext(?:ension|n)?\.?|x|#)\s*(\d+)\s*$/i),
        whole = (ext ? v.slice(0, ext.index) : v).trim(),
        core = /^(\+|00)/.test(whole) ? whole.replaceAll('(0)', '') : whole, // "+44 (0)20": the zero is only dialed at home
        g = core.replace(/\D/g, ''),
        pre = String(s.schema.phone_prefix || '').replace(/\D/g, '')
      if (g.length > 17 || /\d[^a-z]*[a-z]{2,}[^]*\d/i.test(core) || core.split(/[/,;|\n]/).filter((x) => x.replace(/\D/g, '').length > 6).length > 1)
        throw new Stop("'" + v + "' is more than one phone number, or has something else in it")
      if (g.length < 5) throw new Stop("'" + v + "' is not a phone number")
      v = core[0] === '+' ? '+' + g : core.startsWith('00') ? '+' + g.slice(2) : pre ? '+' + (g.length > 10 && g.startsWith(pre) ? g : pre + g.replace(/^0+/, '')) : g
      if (ext) v += ' x' + ext[1]
    }
    if (t === 'domain') {
      v = v
        .toLowerCase()
        .replace(/^[a-z]+:\/\//, '')
        .split(/[/?]/)[0]
        .split('@')
        .pop()
        .split(':')[0]
        .replace(/^www\./, '')
      if (!/^[^\s.,;]+(\.[^\s.,;]+)+$/.test(v)) throw new Stop("'" + v + "' is not a domain")
    }
    if (t === 'url') {
      if (/^(javascript|data|vbscript|file):/i.test(v) || / /.test(v)) throw new Stop("'" + v + "' is not a web address")
      if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(v)) v = 'https://' + v
    }
    if (t === 'choice' || t === 'stage') {
      const n = d.options.map(name).find((n) => n.toLowerCase() === v.toLowerCase()) || ([...optWas(d)].find(([w]) => w.toLowerCase() === v.toLowerCase()) || [])[1]
      if (!n) throw new Stop("'" + v + "' is not one of: " + d.options.map(name).join(', '))
      v = n
    }
    if (t === 'person' && (s.schema.people || []).length) {
      const p = person(s, v)
      if (!p) throw new Stop("'" + v + "' is not one of the people here")
      v = p.id
    }
    return v
  }

  // ---- writing: ops in, events out. Nothing is stored here.
  function stamp(s) {
    let t = new Date().toISOString().replace('Z', '000Z')
    if (t <= s.lastT) {
      // one written without all six decimals sorts after its whole second
      const n = s.lastT.length === 27 ? Number(s.lastT.slice(20, 26)) + 1 : 1e6
      t =
        n < 1e6
          ? s.lastT.slice(0, 20) + String(n).padStart(6, '0') + 'Z'
          : new Date(Date.parse(s.lastT.slice(0, 19) + 'Z') + 1000).toISOString().replace('Z', '000Z')
      if (!realTime(t)) t = s.lastT // the last second of the year 9999
    }
    return t
  }
  function run(s0, ops, who, src) {
    const s = Object.assign({}, s0, {
      recs: structuredClone(s0.recs),
      acts: Object.assign({}, s0.acts),
      tasks: structuredClone(s0.tasks),
      changes: s0.changes.slice(),
    })
    const tx = id('tx'),
      t = stamp(s),
      events = [],
      lines = [],
      notes = [],
      names = {}
    let used = null
    // a required field left empty is said, not refused, as in scripts/crm.py
    const missing = (i, only) => {
      const r = s.recs[i],
        miss = Object.entries(s.objects[r.o].fields).filter(([f, d]) => d.required && blank(r.f[f]) && (!only || only.includes(f)))
      if (miss.length) notes.push("'" + title(s, i) + "' is missing " + miss.map(([f]) => f.replace(/_/g, ' ')).join(', '))
    }
    const emit = (e) => {
      const x = Object.assign({ t, w: who, tx, n: events.length }, e, { src: e.src || src })
      for (const k in x) if (x[k] === undefined) delete x[k]
      const fs = x.op === 'put' ? (s.objects[x.o || (s.recs[final(s, x.id)] || {}).o] || { fields: {} }).fields : {}
      for (const [k, v] of Object.entries(x.set || {}).concat(Object.entries(x.add || {}))) if (fs[k] && !blank(v) && fit(fs[k], v) === null) throw new Stop(k + " can't hold '" + v + "'")
      if (!sound(x)) throw new Stop('that holds something this CRM could not read back')
      events.push(x)
      apply(s, x)
    }
    const sub = (v) => (Array.isArray(v) ? v.map(sub) : typeof v === 'string' && v[0] === '$' && names[v] ? names[v] : v)
    const one = (x, only) => {
      x = sub(String(x))
      const h = lookup(s, x, only)
      if (h.length === 1) return h[0]
      throw new Stop(
        h.length
          ? "'" +
              x +
              "' could be " +
              h
                .slice(0, 4)
                .map((i) => title(s, i) + ' (' + s.recs[i].o + ')')
                .join(' or ')
          : "there is no '" + x + "' yet",
      )
    }
    const clean = (o, vals, me) => {
      if (vals != null && (typeof vals !== 'object' || Array.isArray(vals))) throw new Stop('"set" must name the fields')
      const out = { set: {}, add: {}, rm: {} }
      for (let [k, v] of Object.entries(vals || {})) {
        let mode = 'set'
        if (/[+-]$/.test(k)) {
          mode = k.slice(-1) === '+' ? 'add' : 'rm'
          k = k.slice(0, -1)
        }
        k = s.fldWas[o][k] || k
        const d = s.objects[o].fields[k]
        if (!d) throw new Stop(o + " has no field '" + k + "'")
        if (d.type === 'formula') throw new Stop(k + ' is calculated')
        if (d.from) throw new Stop(k + ' comes from ' + d.from + '; change it there')
        v = sub(v)
        if (mode !== 'set' && !d.many) throw new Stop(k + ' holds one value')
        if (blank(v)) {
          if (mode === 'set') out.set[k] = null
          continue
        }
        if (Array.isArray(v) && !d.many) throw new Stop(k + ' holds one value')
        const xs = d.many ? (Array.isArray(v) ? v : typeof v === 'string' ? v.split(/\s*;\s*/) : [v]).filter((x) => x != null && x !== '') : [v]
        const c = uniq(
          xs.map((x) => {
            try {
              return d.type === 'link' ? one(x, d.to) : coerce(s, d, x)
            } catch (e) {
              throw Object.assign(new Stop(k.replace(/_/g, ' ') + ': ' + e.message), { field: k })
            }
          }),
        ).filter((x) => x !== '')
        if (c.length || mode === 'set') out[mode][k] = !c.length ? null : d.many ? c : c[0]
        if (d.unique && mode !== 'rm')
          for (const x of c) {
            const h = live(s, o).find((r) => r.id !== me && list(r.f[k]).some((y) => key(d, y) === key(d, x)))
            if (h) throw Object.assign(new Stop(title(s, h.id) + ' already has the ' + k + ' ' + x), { exists: !me, field: k, id: h.id })
          }
      }
      return out
    }
    const gate = (o, before, after) => {
      const f = s.stage[o],
        n = f && after[f]
      if (!n || n === before[f]) return null
      const st = s.objects[o].fields[f].options.find((x) => x.name === n),
        miss = list(st.needs).filter((k) => blank(after[k]))
      if (miss.length) {
        const e = new Stop("'" + n + "' needs " + miss.map((k) => k.replace(/_/g, ' ')).join(' and ') + ' first')
        e.needs = miss
        throw e
      }
      return st
    }
    // who gets a task about this record: the one the rule or stage names, or else the record's own person
    const taskOwner = (i, want) => {
      const r = s.recs[i],
        got = want ? fill(i, String(want)).trim() : '',
        p = got && got[0] !== '{' ? ((s.schema.people || []).length ? (person(s, got) || {}).id : got) : null
      return p || Object.entries(s.objects[r.o].fields).filter(([f, d]) => d.type === 'person' && !d.many && r.f[f]).map(([f]) => r.f[f])[0]
    }
    // the id of what a rule or a stage makes, as _made() in scripts/crm.py names it. If this page knows that one already, this is another time
    const made = (prefix, once) => {
      if (!once) return id(prefix)
      let i = sameId(prefix, once)
      used = used || new Set(Object.values(s.txs).flatMap((x) => x.events.map((e) => e.id))) // undone ones too
      for (let n = 1; s.recs[i] || s.tasks[i] || s.purged.has(i) || used.has(i); n++) i = sameId(prefix, once + '#' + n)
      return i
    }
    const entered = (i, st, from, once) => {
      if (!st || !st.on_enter) return
      const r = s.recs[i],
        own = taskOwner(i, st.on_enter.owner)
      const fs = s.objects[r.o].fields,
        ti = st.on_enter.task.replace(/\{([a-z0-9_]+)\}/g, (all, f) => (f === 'title' ? title(s, i) : f === 'today' ? today(s) : f === 'id' ? i : fs[f] ? show(s, fs[f], r.f[f]) : all)),
        due = plus(today(s), Number(st.on_enter.in_days || 0))
      emit({ op: 'task', id: made('task', once ? once + '#enters' : 'stage:' + st.name + '#' + i + '#' + today(s)), once: 1, set: { title: ti, due, owner: own || who }, on: [i], src: from })
      lines.push('Task: ' + ti + ', due ' + due)
    }
    // ---- rules, as _holds(), _fire() and _act() in scripts/crm.py run them
    const holds = (r, cond) =>
      Object.entries(cond || {}).every(([f, want]) => {
        const sf = s.stage[r.o],
          v = sf && f === sf + '_kind' ? (stageDef(s, r) || {}).kind : r.f[f],
          m = String(want).trim().match(/^(>=|<=|!=|>|<|=)?\s*([^]*)$/)
        if (m[0] === 'set' || m[0] === 'empty') return blank(v) === (m[0] === 'empty')
        const op = m[1] || '='
        if (op === '=' || op === '!=') return list(v).some((x) => String(x).toLowerCase() === m[2].toLowerCase()) === (op === '=')
        if (v == null || Array.isArray(v)) return false
        let a = Number(v),
          b = m[2] === '' ? NaN : Number(m[2])
        if (isNaN(a) || isNaN(b)) {
          a = String(v)
          b = m[2]
          if (/^\d{4}-\d\d/.test(a))
            try {
              b = parseDate(s, b)
            } catch (e) {}
        }
        return op === '>' ? a > b : op === '<' ? a < b : op === '>=' ? a >= b : a <= b
      })
    // {title}, {today} and the record's own fields. "plain" keeps numbers and names as they are stored, for writing to another field
    const fill = (i, v, plain) => {
      if (Array.isArray(v)) return v.map((x) => fill(i, x, plain))
      const r = s.recs[i],
        fs = s.objects[r.o].fields
      return typeof v !== 'string'
        ? v
        : v.replace(/\{([a-z0-9_]+)\}/g, (all, f) =>
            f === 'title' ? title(s, i) : f === 'today' ? today(s) : f === 'id' ? i : !fs[f] ? all : plain && !Array.isArray(r.f[f]) && !['link', 'bool'].includes(fs[f].type) ? String(r.f[f] == null ? '' : r.f[f]) : show(s, fs[f], r.f[f]),
          )
    }
    const fillAll = (i, o) => Object.fromEntries(Object.entries(o || {}).map(([k, v]) => [k, fill(i, v, true)]))
    // rules don't set off other rules, so they can't loop
    const fire = (rule, i, trig, detail) => {
      if (rule) return
      for (const ru of list(s.schema.rules)) {
        const r = s.recs[i],
          w = ru.when
        if (w.object !== r.o || !(trig in w) || (trig !== 'created' && w[trig] !== detail) || !holds(r, ru.if)) continue
        // two calls are two occasions; the same change on the same day, unseen by each other, is one
        const key = trig === 'logged' ? null : 'rule:' + ru.name + '#' + i + '#' + JSON.stringify(blank(r.f[detail]) ? null : r.f[detail]) + '#' + today(s)
        for (const [n, a] of ru.then.entries()) {
          const once = key && key + '#' + n
          try {
            if (a.task) step({ do: 'task', title: fill(i, a.task), due: '+' + Math.trunc(a.in_days || 0) + 'd', on: [i], owner: taskOwner(i, a.owner) }, 'rule:' + ru.name, once)
            else if (a.set) step({ do: 'set', ref: i, set: fillAll(i, a.set) }, 'rule:' + ru.name, once)
            else step({ do: 'add', object: a.add.object, set: fillAll(i, a.add.set) }, 'rule:' + ru.name, once)
          } catch (e) {
            if (!(e instanceof Stop)) throw e
            if (!e.exists) lines.push("Rule '" + ru.name + "' could not run: " + e.message)
          }
        }
      }
    }
    const step = (op, rule, once) => {
      let i
      const at = op.at ? when(s, op.at) : undefined
      if (op.do === 'add') {
        const o = s.objWas[op.object] || op.object,
          ob = s.objects[o]
        if (!ob) throw new Stop("this CRM has no '" + op.object + "'")
        const vals = { ...op.set }
        for (const [f, d] of Object.entries(ob.fields)) if ('default' in d && !(f in vals)) vals[f] = d.default
        const sf = s.stage[o]
        if (sf && blank(vals[sf])) vals[sf] = name(ob.fields[sf].options[0])
        const c = clean(o, vals),
          v = {}
        for (const [k, x] of Object.entries(c.set)) if (x != null) v[k] = x
        if (!v[ob.title]) throw Object.assign(new Stop('a ' + o + ' needs a ' + ob.title), { field: ob.title })
        // "force" lets the same name in twice, and nothing else
        if (!op.force && !ob.allow_same_name) {
          const h = live(s, o).find(
            (r) =>
              norm(title(s, r.id)) === norm(v[ob.title]) &&
              !Object.entries(ob.fields).some(
                ([f, d]) => (d.unique || (sf && d.type === 'link' && !d.many)) && !blank(v[f]) && !blank(r.f[f]) && JSON.stringify(v[f]) !== JSON.stringify(r.f[f]),
              ),
          )
          if (h) throw Object.assign(new Stop(title(s, h.id) + ' is already here'), { field: ob.title, id: h.id, same: true })
        }
        const st = gate(o, {}, v)
        i = made(o, once)
        emit({ op: 'put', id: i, o, once: once ? 1 : undefined, set: v, at, src: rule })
        lines.push('Add ' + o.replace(/_/g, ' ') + ': ' + v[ob.title])
        entered(i, st, rule, once)
        fire(rule, i, 'created')
        for (const f of Object.keys(s.recs[i].f)) fire(rule, i, 'changed', f)
        if (sf) fire(rule, i, 'enters', s.recs[i].f[sf])
        missing(i)
      } else if (op.do === 'set') {
        i = one(op.ref)
        const r = s.recs[i],
          c = clean(r.o, op.set, i),
          after = Object.assign({}, r.f, c.set)
        if (s.objects[r.o].title in c.set && !c.set[s.objects[r.o].title]) throw new Stop('a ' + r.o + ' needs a ' + s.objects[r.o].title)
        for (const [k, x] of Object.entries(c.add)) after[k] = list(after[k]).concat(x)
        for (const k of Object.keys(c.set)) if (JSON.stringify(r.f[k] == null ? null : r.f[k]) === JSON.stringify(c.set[k])) delete c.set[k]
        const some = (x) => (Object.keys(x).length ? x : undefined)
        if (!some(c.set) && !some(c.add) && !some(c.rm)) {
          if (op.as) names['$' + String(op.as).replace(/^\$/, '')] = i
          return
        }
        const st = gate(r.o, r.f, after),
          fs = s.objects[r.o].fields
        for (const [k, x] of Object.entries(c.set).concat(Object.entries(c.add)))
          lines.push(title(s, i) + ': ' + k.replace(/_/g, ' ') + (x == null ? ' cleared' : ' is ' + show(s, fs[k], x)))
        for (const [k, x] of Object.entries(c.rm)) lines.push(title(s, i) + ': remove ' + k.replace(/_/g, ' ') + ' ' + show(s, fs[k], x))
        emit({ op: 'put', id: i, set: some(c.set), add: some(c.add), rm: some(c.rm), at, src: rule })
        entered(i, st, rule, once)
        for (const f of uniq([c.set, c.add, c.rm].flatMap(Object.keys))) {
          fire(rule, i, 'changed', f)
          if (f === s.stage[r.o]) fire(rule, i, 'enters', s.recs[i].f[f])
        }
        missing(i, Object.keys(c.set))
      } else if (op.do === 'log') {
        const kinds = s.schema.activity_kinds || ['note', 'call', 'email', 'meeting', 'message'],
          k = String(op.kind || 'note').toLowerCase()
        if (!kinds.includes(k)) throw new Stop("'" + k + "' is not one of: " + kinds.join(', '))
        if (!String(op.text || '').trim()) throw new Stop('the note is empty')
        const on = uniq(list(op.on).map((x) => one(x)))
        if (!on.length) throw new Stop('who or what is this about?')
        i = id('act')
        emit({ op: 'act', id: i, kind: k, text: String(op.text).trim(), on, at })
        lines.push(k[0].toUpperCase() + k.slice(1) + ' on ' + on.map((x) => title(s, x)).join(', ') + ': ' + String(op.text).trim())
        for (const x of on) fire(rule, x, 'logged', k)
      } else if (op.do === 'task') {
        if (!String(op.title || '').trim()) throw new Stop('the task needs a title')
        const ev = op.every ? every(op.every) : null,
          due = op.due ? parseDate(s, op.due) : ev ? later(today(s), ev) : null
        i = made('task', once)
        emit({
          op: 'task',
          id: i,
          once: once ? 1 : undefined,
          set: { title: String(op.title).trim(), due, owner: op.owner ? coerce(s, { type: 'person' }, op.owner) : who, ...(ev ? { every: ev } : {}) },
          on: uniq(list(op.on).map((x) => one(x))),
          src: rule,
        })
        lines.push('Task: ' + op.title + (due ? ', due ' + due : '') + (ev ? ', and again ' + often(ev) : ''))
      } else if (op.do === 'done' || op.do === 'reopen' || op.do === 'edit_task') {
        const k =
          s.tasks[op.ref] ||
          Object.values(s.tasks).filter((k) => !k.done === (op.do !== 'reopen') && !k.deleted && k.title.toLowerCase().includes(String(op.ref).toLowerCase()))
        const x = Array.isArray(k) ? (k.length === 1 ? k[0] : null) : k
        if (!x) throw new Stop("which task is '" + op.ref + "'?")
        i = x.id
        if (op.do === 'edit_task') {
          const set = {}
          if (op.title) set.title = String(op.title)
          if (op.due !== undefined) set.due = op.due ? parseDate(s, op.due) : null
          if (op.owner) set.owner = coerce(s, { type: 'person' }, op.owner)
          if (op.every !== undefined) set.every = op.every ? every(op.every) : null
          emit({ op: 'task', id: i, set, on: op.on ? uniq(list(op.on).map((x) => one(x))) : undefined })
          lines.push('Task: ' + (set.title || x.title) + (set.due ? ', now due ' + set.due : '') + (set.every ? ', and again ' + often(set.every) : ''))
        } else {
          const was = { ...x, on: list(x.on) }
          emit({ op: 'task', id: i, set: { done: op.do === 'done' ? t : null } })
          let more = ''
          if (op.do === 'done' && was.every && !was.done) {
            const now = today(s)
            let due = was.due || now
            const day = was.day || Number(due.slice(8))
            do due = later(due, was.every, day)
            while (due <= now)
            // one name, so two people who both finish it get one next task
            let n = i.replace(/-\d{8}$/, '') + '-' + due.replace(/-/g, '')
            // done ahead of its day, so that name is used up, and nothing else would bring it back
            while (s.tasks[n] && s.tasks[n].done && !Object.values(s.tasks).some((k) => k.id.split('-')[0] === n.split('-')[0] && k.every && !k.done && !k.deleted)) n += n.slice(-9)
            if (s.tasks[n] && s.tasks[n].deleted) emit({ op: 'res', id: n })
            emit({ op: 'task', id: n, once: 1, set: { title: was.title, due, owner: was.owner, every: was.every }, on: was.on, day: day === Number(due.slice(8)) ? undefined : day })
            more = '. Comes back ' + due
          }
          if (op.do === 'reopen' && was.every) {
            // the next one is only there because this one was done
            const evs = Object.values(s.txs)
                .flatMap((x) => x.events)
                .concat(events)
                .filter((e) => e.op === 'task' && e.set),
              at = evs.filter((e) => e.id === i && e.set.done).flatMap((e) => [e.tx + '#' + (e.n + 1), e.tx + '#' + (e.n + 2)]) // written right after it was done
            for (const n of uniq(evs.filter((e) => at.includes(e.tx + '#' + e.n) && e.id !== i && e.set.every && e.set.title === was.title).map((e) => e.id)))
              if (s.tasks[n] && !s.tasks[n].done && !s.tasks[n].deleted) {
                emit({ op: 'del', id: n })
                more = '. Took back the next one'
              }
          }
          lines.push((op.do === 'done' ? 'Done: ' : 'Reopen: ') + x.title + more)
        }
      } else if (op.do === 'delete') {
        const y = sub(String(op.ref)),
          x = s.acts[y] || s.tasks[y] ? y : one(y)
        i = x
        lines.push('Delete ' + (s.acts[x] ? 'the ' + s.acts[x].kind + ': ' + s.acts[x].text.slice(0, 80) : s.tasks[x] ? 'the task: ' + s.tasks[x].title : title(s, x)))
        emit({ op: 'del', id: x })
      } else throw new Stop("can't do '" + op.do + "' here")
      if (op.as) names['$' + String(op.as).replace(/^\$/, '')] = i
    }
    for (const op of list(ops)) step(op)
    // tells the script that this change has had its rules, so it won't run them a second time
    if (events.length && list(s.schema.rules).length) emit({ op: 'ran', txs: [tx] })
    return { tx, t, w: who, events, lines, notes }
  }
  const often = (e) => {
    const n = parseInt(e, 10),
      u = { d: 'day', w: 'week', m: 'month', y: 'year' }[e.slice(-1)]
    return n === 1 ? 'every ' + u : 'every ' + n + ' ' + u + 's'
  }
  // spelled almost the same: one letter out in a short word, two in a long one
  function near(a, b) {
    const lim = Math.min(a.length, b.length) >= 7 ? 2 : 1
    if (Math.abs(a.length - b.length) > lim) return false
    let p = Array.from({ length: b.length + 1 }, (_, i) => i)
    for (let i = 1; i <= a.length; i++) {
      const q = [i]
      for (let j = 1; j <= b.length; j++) q[j] = Math.min(p[j] + 1, q[j - 1] + 1, p[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1))
      if (Math.min(...q) > lim) return false
      p = q
    }
    return p[b.length] <= lim
  }
  function undo(s, target, who) {
    return { tx: id('tx'), t: stamp(s), w: who, events: [], target }
  }
  // a change as database documents, split so none is too large
  function docs(ch) {
    const evs = ch.target ? [{ t: ch.t, w: ch.w, tx: ch.tx, n: 0, op: 'undo', target: ch.target }] : ch.events,
      out = []
    let part = [],
      size = 0
    const flush = () => {
      if (part.length) out.push({ id: ch.tx + (out.length ? '-' + out.length : ''), data: { t: ch.t, w: ch.w, j: JSON.stringify(part) } })
      part = []
      size = 0
    }
    for (const e of evs) {
      const n = JSON.stringify(e).length * 2
      if (size + n > 180000) flush()
      part.push(e)
      size += n
    }
    flush()
    return out
  }
  return {
    replay,
    run,
    coerce,
    undo,
    docs,
    brief,
    find,
    lookup,
    title,
    show,
    live,
    times,
    stageDef,
    today,
    localDay,
    zone: (s) => calendar(s).resolvedOptions().timeZone,
    days,
    plus,
    fold,
    near,
    often,
    Stop,
    blank,
    list,
    optName: name,
    sameId,
  }
})

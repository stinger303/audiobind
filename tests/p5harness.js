const vm = require('vm');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const listeners = {};
const fetches = [];
const log = [];
// a stand-in for every browser object the page code touches but this test does not care about
function stub() {
  const f = function () { return stub(); };
  return new Proxy(f, {
    get(_t, k) {
      if (k === Symbol.toPrimitive) return () => '';
      if (k === 'then') return undefined;
      if (k === 'length') return 0;
      if (k === 'matches') return false;
      if (k === 'forEach') return () => {};
      if (k === Symbol.iterator) return function* () {};
      return stub();
    },
    set() { return true; },
    apply() { return stub(); },
  });
}
class El {
  constructor(n, i) {
    this.i = i; this.tagName = n.tag.toUpperCase(); this.nodeType = 1; this._attrs = n.attrs;
    this.parentElement = null; this.children = []; this.textContent = n.text; this.innerHTML = n.text;
    this.disabled = 'disabled' in n.attrs; this.hidden = 'hidden' in n.attrs; this.value = n.attrs.value || '';
    this.complete = true; this.naturalWidth = 1; this.prevented = false;
    this.dataset = {};
    for (const k of Object.keys(n.attrs)) if (k.startsWith('data-')) this.dataset[k.slice(5).replace(/-([a-z])/g, (_m, c) => c.toUpperCase())] = n.attrs[k];
    this.classList = {add: (c) => log.push(['class+', this.id, c]), remove() {}, toggle() {}, contains: (c) => (n.attrs['class'] || '').split(' ').includes(c)};
    this.style = {};
  }
  get id() { return this._attrs.id || ''; }
  getAttribute(k) { return k in this._attrs ? this._attrs[k] : null; }
  hasAttribute(k) { return k in this._attrs; }
  setAttribute(k, v) { this._attrs[k] = String(v); }
  removeAttribute(k) { delete this._attrs[k]; }
  addEventListener() {}
  closest(sel) {
    for (let e = this; e; e = e.parentElement) if (e.matches(sel)) return e;
    return null;
  }
  matches(sel) {
    return sel.split(',').some((part) => {
      part = part.trim();
      if (part.startsWith('.')) return this.classList.contains(part.slice(1));
      if (part.startsWith('#')) return this.id === part.slice(1);
      return this.tagName.toLowerCase() === part.toLowerCase();
    });
  }
  contains(o) { for (let e = o; e; e = e.parentElement) if (e === this) return true; return false; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {} click() {} select() {}
}
const els = input.nodes.map((n, i) => new El(n, i));
input.nodes.forEach((n, i) => { if (n.parent >= 0) els[i].parentElement = els[n.parent]; });
const byId = {};
els.forEach((e) => { if (e.id) byId[e.id] = e; });
const document = {
  nodeType: 9,
  body: els.find((e) => e.tagName === 'BODY') || stub(),
  documentElement: stub(),
  activeElement: null,
  addEventListener(type, fn, capture) { (listeners[type] = listeners[type] || []).push({fn, capture: !!capture}); },
  getElementById(id) { return byId[id] || null; },
  querySelector() { return null; },
  querySelectorAll(sel) {
    if (sel === 'img[data-on-error]') return els.filter((e) => e.tagName === 'IMG' && e.hasAttribute('data-on-error'));
    return [];
  },
  createElement() { return stub(); },
  readyState: 'complete',
};
const sandbox = {
  document, console, setTimeout: (fn) => { log.push(['timeout']); return 0; }, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
  fetch: (url, opts) => { fetches.push({url, body: opts && opts.body ? JSON.parse(opts.body) : null, method: opts && opts.method}); return new Promise(() => {}); },
  confirm: () => true, location: {href: '/', reload() {}, search: '', hash: '', pathname: '/'},
  history: stub(), sessionStorage: {getItem: () => null, setItem() {}}, localStorage: {getItem: () => null, setItem() {}},
  matchMedia: () => ({matches: false, addEventListener() {}}), URL, URLSearchParams, AbortController,
  addEventListener(type, fn) { (listeners['window:' + type] = listeners['window:' + type] || []).push({fn}); },
  Map, Set, JSON, Math, Number, String, Array, Object, Promise, Error, RegExp, Date, Symbol, parseInt, parseFloat, isNaN,
  navigator: stub(), IntersectionObserver: function () { return stub(); }, requestAnimationFrame: (f) => 0,
  innerHeight: 800, scrollY: 0, scrollTo() {}, getComputedStyle: () => stub(),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
const failed = [];
for (const src of input.scripts) {
  try { vm.runInContext(src, sandbox); } catch (e) { failed.push(String(e && e.stack || e).split('\n').slice(0, 3).join(' | ')); }
}
function fire(type, target, extra) {
  const ev = Object.assign({type, target, currentTarget: document, defaultPrevented: false, key: '',
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}}, extra || {});
  sandbox.event = ev;  // window.event, as in a browser while a listener runs
  for (const l of (listeners[type] || [])) if (type !== 'error' || l.capture) l.fn(ev);
  sandbox.event = undefined;
  return ev;
}
const results = [];
function summary(a) {
  if (a instanceof El) return 'el:' + (a.id || a.tagName.toLowerCase());
  if (a && typeof a === 'object' && a.type) return 'event:' + a.type;
  return a;
}
for (const step of input.steps) {
  if (step.parse) {
    results.push({parse: step.parse.map((t) => { const c = sandbox.abParseCall(t); return c ? {name: c.name, n: c.args.length} : null; })});
    continue;
  }
  if (step.spy) {
    sandbox[step.spy] = function (...a) { log.push(['call', step.spy, a.map(summary)]); return step.returns; };
    results.push({});
    continue;
  }
  const target = step.index !== undefined ? els[step.index] : byId[step.target];
  const mark = log.length;
  const ev = fire(step.type, target, step.extra);
  results.push({prevented: ev.defaultPrevented, fetches: fetches.slice(), text: target.textContent,
                disabled: target.disabled, calls: log.slice(mark).filter((l) => l[0] === 'call')});
}
console.log(JSON.stringify({failed, results, log}));

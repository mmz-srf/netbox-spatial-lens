// The area editor: what it puts down, how far an outline grows, and what Remove offers after a save.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const AREAS = readFileSync(new URL('../../static/netbox_spatial_lens/areas.js', import.meta.url), 'utf8');

/* Just enough of the DOM for areas.js: elements with classes, data attributes and children. */
class Element {
  constructor(tag, { classes = [], data = {} } = {}) {
    this.tagName = tag;
    this.attributes = {};
    this.children = [];
    this.parent = null;
    this.dataset = { ...data };
    this.listeners = {};
    this.textContent = '';
    this.disabled = false;
    const names = new Set(classes);
    this.classList = {
      add: (name) => names.add(name),
      remove: (name) => names.delete(name),
      contains: (name) => names.has(name),
      toggle: (name, on) => ((on ?? !names.has(name)) ? names.add(name) : names.delete(name)),
    };
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === 'class') String(value).split(/\s+/).forEach((c) => this.classList.add(c));
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  appendChild(child) {
    child.remove();
    child.parent = this;
    this.children.push(child);
    return child;
  }

  prepend(child) {
    child.remove();
    child.parent = this;
    this.children.unshift(child);
  }

  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this);
    this.parent = null;
  }

  get isConnected() {
    let node = this;
    while (node.parent) node = node.parent;
    return node.tagName === 'body';
  }

  matches(selector) {
    return selector.split(',').some((one) => {
      one = one.trim();
      if (one.startsWith('.')) return this.classList.contains(one.slice(1));
      const data = one.match(/^\[data-([\w-]+)\]$/);
      if (data) return data[1].replace(/-(\w)/g, (_, c) => c.toUpperCase()) in this.dataset;
      return this.tagName === one;
    });
  }

  closest(selector) {
    for (let node = this; node; node = node.parent) if (node.matches(selector)) return node;
    return null;
  }

  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => node.children.forEach((child) => (child.matches(selector) && found.push(child), walk(child)));
    walk(this);
    return found;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  addEventListener(type, handler) {
    (this.listeners[type] ||= []).push(handler);
  }

  dispatch(type, event) {
    (this.listeners[type] || []).forEach((handler) => handler(event));
  }

  setPointerCapture() {}
  hasPointerCapture() {
    return false;
  }
  releasePointerCapture() {}
}

/* A 1000 by 800 cm floor with one saved area, Hall, and Annex waiting in the panel. */
function editor(config = {}) {
  const body = new Element('body');
  const svg = body.appendChild(new Element('svg', { data: { width: '1000', depth: '800', font: '20' } }));
  const layer = svg.appendChild(new Element('g', { classes: ['lens-areas'] }));
  const hall = layer.appendChild(new Element('g', { classes: ['lens-area'], data: { locationId: '7', areaId: '70', name: 'Hall' } }));
  const outline = hall.appendChild(new Element('polygon', { classes: ['lens-area-body'] }));
  outline.setAttribute('points', '100,100 300,100 300,300 100,300');
  hall.appendChild(new Element('text', { classes: ['lens-area-label'] }));
  const panel = body.appendChild(new Element('div', { data: { lensAreas: '' } }));
  const list = panel.appendChild(new Element('div', { data: { lensAreaList: '' } }));
  const annex = list.appendChild(new Element('div', { data: { lensLocation: '9', locationName: 'Annex' } }));
  const removeButton = panel.appendChild(new Element('button', { data: { lensAreaRemove: '' } }));

  let part = null;
  let under = null;
  const INTENT = { CREATE: 'create', UPDATE: 'update', DELETE: 'delete' };
  const EDIT = { MOVE: 'move', REMOVE: 'remove', PLACE: 'place', SAVED: 'saved' };
  const settings = { floorId: 1, placementsUrl: '/api/', canAdd: true, canDelete: true, maxCorners: 64, side: 100, ...config };
  const document = {
    querySelector: (selector) => body.querySelector(selector),
    getElementById: () => ({ textContent: JSON.stringify(settings) }),
    createElementNS: (ns, tag) => new Element(tag),
    createElement: (tag) => new Element(tag),
    elementFromPoint: () => under,
    addEventListener() {},
  };
  const lensEditor = {
    svg,
    INTENT,
    EDIT,
    MODE: { IDLE: 'idle', PART: 'part' },
    editable: () => true,
    select() {},
    refreshControls() {},
    setMode() {},
    checkpoint() {},
    showPosition() {},
    snap: (value) => value,
    toRoom: (event) => ({ x: event.x, y: event.y }),
    request: async () => ({ id: 90 }),
    nextIntent(current, edit) {
      if (edit === EDIT.SAVED) return null;
      if (edit === EDIT.MOVE) return current === INTENT.CREATE ? INTENT.CREATE : INTENT.UPDATE;
      if (edit === EDIT.REMOVE) return current === INTENT.CREATE ? null : INTENT.DELETE;
      return current === INTENT.DELETE ? INTENT.UPDATE : INTENT.CREATE;
    },
    addPart: (added) => (part = added),
  };
  vm.runInNewContext(AREAS, { window: { lensEditor }, document, JSON, Map, Number, Math, Array, Error });
  const press = (target) => part.press({ button: 0, target, pointerId: 1, x: 0, y: 0, preventDefault() {} });
  const corners = (node) => node.querySelector('.lens-area-body').getAttribute('points').split(' ');
  return {
    part,
    svg,
    list,
    annex,
    hall,
    outline,
    removeButton,
    press,
    corners,
    pointAt: (node) => (under = node),
  };
}

test('a new area fits on the floor, at the size the page gives', () => {
  const page = editor({ side: 50 });
  page.list.dispatch('click', { target: page.annex });
  page.part.claims({ button: 0, x: 990, y: 790, preventDefault() {} });
  const placed = page.svg.querySelectorAll('.lens-area').find((node) => node.dataset.locationId === '9');
  for (const corner of page.corners(placed)) {
    const [x, y] = corner.split(',').map(Number);
    assert.ok(x >= 0 && x <= 1000 && y >= 0 && y <= 800, corner);
  }
  assert.equal(page.corners(placed)[1], '1000,750');
});

test('a double click on an edge adds no corner beyond the most an outline takes', () => {
  const page = editor({ maxCorners: 6 });
  page.press(page.outline);
  page.pointAt(page.outline);
  for (let i = 0; i < 5; i++) page.svg.dispatch('dblclick', { clientX: 0, clientY: 0, x: 200, y: 100 });
  assert.equal(page.corners(page.hall).length, 6);
  assert.match(page.part.position(), /most/);
});

test('Remove is off after a save for a reader who may not delete', async () => {
  const page = editor({ canDelete: false });
  page.list.dispatch('click', { target: page.annex });
  page.part.claims({ button: 0, x: 500, y: 400, preventDefault() {} });
  assert.equal(page.removeButton.disabled, false);
  await page.part.save([]);
  assert.equal(page.removeButton.disabled, true);
});

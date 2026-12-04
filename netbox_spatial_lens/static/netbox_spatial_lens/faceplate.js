/*
 * The Port layout editor: a rectangle over each port and module bay of a device type, on its
 * front or rear image, or of a module type, on the one face it shows out of its bay, saved through
 * the REST API as one list per face.
 *
 * The page config (`faceplate/views.py`) gives the face's size in millimetres, the default size of
 * each kind of port as a fraction of it, the port names in order, and the saved layouts. The face
 * is drawn at the proportions the rack view draws the device at, so a rectangle drawn over a port
 * in the image lands on that port in 3D. Rectangles are kept in fractions of the face, the way they
 * are stored.
 */
(function () {
  'use strict';

  const root = document.querySelector('[data-lens-faceplate]');
  const configNode = document.getElementById('lens-faceplate-config');
  const svg = root && root.querySelector('[data-lens-face-svg]');
  if (!root || !configNode || !svg) return;

  const config = JSON.parse(configNode.textContent);
  const request = window.lensRequest;
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const W = config.face.width;
  const H = config.face.height;
  // A port is never drawn smaller than this, in millimetres, so it stays big enough to grab.
  const MIN_MM = 2;
  // How far an arrow key moves a port, in millimetres; ten times as far with Shift.
  const NUDGE_MM = 0.5;
  // Saved to four places: a twentieth of a millimetre across a 19-inch face.
  const PLACES = 4;

  // The face on show; `setSide` is the only writer.
  const SIDE = Object.freeze({ FRONT: 'front', REAR: 'rear' });
  let side = SIDE.FRONT;
  // What a press on a port is doing until it is let go.
  const DRAG = Object.freeze({ NONE: 'none', MOVE: 'move', RESIZE: 'resize' });
  let drag = { state: DRAG.NONE };
  // Editing waits while a save is written, so no change lands between a request and its answer.
  const SAVE = Object.freeze({ IDLE: 'idle', SAVING: 'saving' });
  let saveState = SAVE.IDLE;
  // What the last save said, { text, danger }, kept until the next edit.
  let notice = null;

  /* ----------------------------------------------------------------------
   * The layout
   * ------------------------------------------------------------------- */

  const SEP = '\u0000';
  const keyOf = (kind, name) => `${kind}${SEP}${name}`;
  const partsOf = (key) => [key.slice(0, key.indexOf(SEP)), key.slice(key.indexOf(SEP) + 1)];
  const round = (value) => Number(value.toFixed(PLACES));
  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

  // Every port of the type in list order, which is the order Spread and "next port" follow.
  const order = [];
  Object.entries(config.templates).forEach(function ([kind, names]) {
    names.forEach((name) => order.push(keyOf(kind, name)));
  });
  const rank = new Map(order.map((key, index) => [key, index]));

  // The rectangles of each face, by port key; a port is on one face at most.
  const layout = { front: new Map(), rear: new Map() };
  // What is stored for each face: { id, lastUpdated } or null, and the face as last saved.
  const stored = { front: null, rear: null };
  const baseline = { front: '[]', rear: '[]' };

  Object.values(SIDE).forEach(function (face) {
    const saved = config.layouts[face];
    if (!saved) return;
    stored[face] = { id: saved.id, lastUpdated: saved.lastUpdated };
    saved.ports.forEach(function (port) {
      layout[face].set(keyOf(port.kind, port.name), { x: port.x, y: port.y, w: port.w, h: port.h });
    });
    baseline[face] = serialise(face);
  });

  /* A face as it is saved: its ports in list order, each rounded. Ports left over from a template
     since renamed sort last, by name, and are kept: dropping them would lose a place silently. */
  function serialise(face) {
    const ports = [...layout[face].entries()].map(function ([key, rect]) {
      const [kind, name] = partsOf(key);
      return { kind, name, x: round(rect.x), y: round(rect.y), w: round(rect.w), h: round(rect.h) };
    });
    ports.sort(function (a, b) {
      const ra = rank.has(keyOf(a.kind, a.name)) ? rank.get(keyOf(a.kind, a.name)) : order.length;
      const rb = rank.has(keyOf(b.kind, b.name)) ? rank.get(keyOf(b.kind, b.name)) : order.length;
      return ra - rb || a.name.localeCompare(b.name);
    });
    return JSON.stringify(ports);
  }

  const isDirty = (face) => serialise(face) !== baseline[face];
  const dirtyFaces = () => Object.values(SIDE).filter(isDirty);

  // Changing a face that is stored needs `change`; storing a new one needs `add`.
  const mayEdit = (face) => (stored[face] ? config.canChange : config.canAdd);
  const editable = () => saveState === SAVE.IDLE && mayEdit(side);

  function faceOf(key) {
    return Object.values(SIDE).find((face) => layout[face].has(key)) || null;
  }

  /* Undo goes back one edit at a time, as whole snapshots of both faces. */
  const history = [];
  function snapshot() {
    return JSON.stringify({ front: [...layout.front], rear: [...layout.rear] });
  }
  function checkpoint() {
    history.push(snapshot());
    if (history.length > 200) history.shift();
    notice = null;
  }
  function restore(state) {
    const parsed = JSON.parse(state);
    Object.values(SIDE).forEach((face) => (layout[face] = new Map(parsed[face])));
  }

  /* The one way to change the layout: a checkpoint, the change, and a redraw. */
  function edit(change) {
    if (!editable()) return;
    checkpoint();
    change();
    render();
  }

  /* Put a port on the face on show, taking it off the other one. */
  function put(key, rect) {
    Object.values(SIDE).forEach((face) => layout[face].delete(key));
    layout[side].set(key, rect);
  }

  /* A port's default rectangle, centred on a point of the face given in fractions. */
  function rectAt(key, cx, cy) {
    const [w, h] = config.sizes[partsOf(key)[0]];
    return { x: clamp(cx - w / 2, 0, 1 - w), y: clamp(cy - h / 2, 0, 1 - h), w, h };
  }

  /* ----------------------------------------------------------------------
   * Spreading a run of ports between its first and its last
   * ------------------------------------------------------------------- */

  /* The rectangles of `run` laid out between the placed ones it starts and ends with, or an
     explanation of why they cannot be. `pairs` alternates two rows, the way a switch numbers its
     ports: the odd places between the first and the last odd one, the even ones likewise. */
  function spread(run, pattern) {
    const rows = pattern === 'pairs' ? [run.filter((_, i) => i % 2 === 0), run.filter((_, i) => i % 2 === 1)] : [run];
    if (rows.some((row) => row.length < 2)) {
      return { error: pattern === 'pairs' ? 'Pick at least four ports to spread in two rows.' : 'Pick at least two ports.' };
    }
    const placed = {};
    for (const row of rows) {
      const first = layout[side].get(row[0]);
      const last = layout[side].get(row[row.length - 1]);
      if (!first || !last) {
        const [, a] = partsOf(row[0]);
        const [, b] = partsOf(row[row.length - 1]);
        return { error: `Place ${a} and ${b} on this face first.` };
      }
      row.forEach(function (key, index) {
        const t = index / (row.length - 1);
        placed[key] = {
          x: clamp(first.x + (last.x - first.x) * t, 0, 1 - first.w),
          y: clamp(first.y + (last.y - first.y) * t, 0, 1 - first.h),
          w: first.w,
          h: first.h,
        };
      });
    }
    return { placed };
  }

  /* ----------------------------------------------------------------------
   * Selection and the run picked in the list
   * ------------------------------------------------------------------- */

  let selected = null;
  // The other end of a run picked with Shift in the list; the run is everything between.
  let anchor = null;

  function run() {
    if (!selected || !anchor || anchor === selected) return [];
    const [kindA] = partsOf(anchor);
    const [kindB] = partsOf(selected);
    if (kindA !== kindB) return [];
    const [from, to] = [rank.get(anchor), rank.get(selected)].sort((a, b) => a - b);
    return order.slice(from, to + 1);
  }

  // A target state: picking the selected port again keeps it picked.
  function select(key, { extend = false } = {}) {
    anchor = extend && selected ? anchor || selected : null;
    selected = key;
    render();
  }

  /* The next port of the same kind that is on neither face, so a row is placed click by click. */
  function nextUnplaced(key) {
    const [kind] = partsOf(key);
    for (let i = rank.get(key) + 1; i < order.length; i += 1) {
      if (partsOf(order[i])[0] !== kind) break;
      if (!faceOf(order[i])) return order[i];
    }
    return null;
  }

  /* ----------------------------------------------------------------------
   * Drawing
   * ------------------------------------------------------------------- */

  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

  function node(name, attributes, parent) {
    const element = document.createElementNS(SVG_NS, name);
    Object.entries(attributes).forEach(([attribute, value]) => element.setAttribute(attribute, value));
    if (parent) parent.appendChild(element);
    return element;
  }

  const background = node('g', {}, svg);
  const portsLayer = node('g', { class: 'lens-faceplate__ports' }, svg);

  function drawBackground() {
    background.replaceChildren();
    node('rect', { x: 0, y: 0, width: W, height: H, class: 'lens-faceplate__face' }, background);
    const url = config.images[side];
    if (url) {
      // Stretched over the whole face, as the rack view stretches it over the device's box.
      node('image', { href: url, x: 0, y: 0, width: W, height: H, preserveAspectRatio: 'none' }, background);
    } else {
      const text = node('text', { x: W / 2, y: H / 2, class: 'lens-faceplate__missing' }, background);
      text.textContent = config.missing[side];
    }
  }

  const listItems = new Map();
  root.querySelectorAll('.lens-faceplate__port').forEach(function (button) {
    listItems.set(keyOf(button.dataset.kind, button.dataset.name), button);
  });

  const status = root.querySelector('[data-lens-status]');
  const saveButton = root.querySelector('[data-lens-save]');
  const undoButton = root.querySelector('[data-lens-undo]');
  const removeButton = root.querySelector('[data-lens-remove]');
  const spreadButton = root.querySelector('[data-lens-spread]');
  const patternSelect = root.querySelector('[data-lens-spread-pattern]');

  function describe() {
    if (notice) return notice;
    if (!mayEdit(side)) return { text: 'You may look at this layout but not change it.' };
    if (!selected) return { text: 'Pick a port in the list.' };
    const [, name] = partsOf(selected);
    const picked = run();
    if (picked.length) return { text: `${picked.length} ports picked, from ${partsOf(picked[0])[1]} to ${partsOf(picked[picked.length - 1])[1]}` };
    const rect = layout[side].get(selected);
    if (rect) {
      const x = (rect.x + rect.w / 2) * W;
      const y = (rect.y + rect.h / 2) * H;
      return { text: `${name}: ${x.toFixed(1)} mm from the left, ${y.toFixed(1)} mm from the top` };
    }
    const elsewhere = faceOf(selected);
    return { text: elsewhere ? `${name} is on the ${elsewhere}; click to move it here` : `Click on the face where ${name} is` };
  }

  function render() {
    portsLayer.replaceChildren();
    const picked = new Set(run());
    layout[side].forEach(function (rect, key) {
      const [, name] = partsOf(key);
      const group = node('g', { class: 'lens-faceplate__rect', 'data-key': key }, portsLayer);
      group.classList.toggle('is-selected', key === selected);
      group.classList.toggle('is-picked', picked.has(key));
      node('rect', { x: rect.x * W, y: rect.y * H, width: rect.w * W, height: rect.h * H, class: 'lens-faceplate__box' }, group);
      if (key === selected && editable()) {
        const size = Math.min(3, (rect.w * W) / 2, (rect.h * H) / 2);
        node(
          'rect',
          { x: (rect.x + rect.w) * W - size, y: (rect.y + rect.h) * H - size, width: size, height: size, class: 'lens-faceplate__handle' },
          group
        );
      }
      node('title', {}, group).textContent = name;
    });

    listItems.forEach(function (button, key) {
      const face = faceOf(key);
      button.classList.toggle('is-selected', key === selected);
      button.classList.toggle('is-picked', picked.has(key));
      button.classList.toggle('is-placed', Boolean(face));
      button.querySelector('[data-lens-where]').textContent = face ? face : '';
      button.setAttribute('aria-pressed', String(key === selected));
    });

    const message = describe();
    status.textContent = message.text;
    status.classList.toggle('text-danger', Boolean(message.danger));
    status.classList.toggle('text-muted', !message.danger);

    const dirty = dirtyFaces();
    root.querySelectorAll('[data-lens-editing]').forEach((element) => (element.hidden = !(config.canAdd || config.canChange)));
    saveButton.disabled = saveState !== SAVE.IDLE || !dirty.length;
    saveButton.textContent = saveState === SAVE.SAVING ? 'Saving...' : dirty.length ? 'Save' : 'Saved';
    undoButton.disabled = !editable() || !history.length;
    removeButton.disabled = !editable() || !selected || !layout[side].has(selected);
    spreadButton.disabled = !editable() || run().length < 2;
    svg.classList.toggle('is-editable', editable());
  }

  /* The only writer of `side`. */
  function setSide(next) {
    side = next;
    root.querySelectorAll('[data-lens-side]').forEach(function (button) {
      const on = button.dataset.lensSide === side;
      button.classList.toggle('active', on);
      button.setAttribute('aria-pressed', String(on));
    });
    drawBackground();
    render();
  }

  function setSaveState(next) {
    saveState = next;
    render();
  }

  /* ----------------------------------------------------------------------
   * The pointer
   * ------------------------------------------------------------------- */

  /* A pointer position as a fraction of the face. */
  function toFace(event) {
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
    return { x: point.x / W, y: point.y / H };
  }

  svg.addEventListener('pointerdown', function (event) {
    if (event.button !== 0) return;
    const group = event.target.closest('.lens-faceplate__rect');
    const at = toFace(event);
    if (group) {
      const key = group.dataset.key;
      if (key !== selected) select(key);
      if (!editable()) return;
      const resizing = event.target.classList.contains('lens-faceplate__handle');
      drag = { state: resizing ? DRAG.RESIZE : DRAG.MOVE, key, from: at, start: { ...layout[side].get(key) }, before: snapshot(), moved: false };
      svg.setPointerCapture(event.pointerId);
      event.preventDefault();
      return;
    }
    // On the empty face: put the picked port here, then pick the next one of the list.
    if (selected && editable() && !layout[side].has(selected)) {
      const key = selected;
      edit(() => put(key, rectAt(key, at.x, at.y)));
      select(nextUnplaced(key) || key);
      return;
    }
    select(null);
  });

  svg.addEventListener('pointermove', function (event) {
    if (drag.state === DRAG.NONE) return;
    const at = toFace(event);
    const dx = at.x - drag.from.x;
    const dy = at.y - drag.from.y;
    const start = drag.start;
    let next;
    if (drag.state === DRAG.MOVE) {
      next = { ...start, x: clamp(start.x + dx, 0, 1 - start.w), y: clamp(start.y + dy, 0, 1 - start.h) };
    } else {
      next = { ...start, w: clamp(start.w + dx, MIN_MM / W, 1 - start.x), h: clamp(start.h + dy, MIN_MM / H, 1 - start.y) };
    }
    if (!drag.moved) {
      // The undo step is taken once the press turns out to be a drag, not on every click.
      history.push(drag.before);
      notice = null;
      drag.moved = true;
    }
    layout[side].set(drag.key, next);
    render();
  });

  function endDrag() {
    drag = { state: DRAG.NONE };
  }
  svg.addEventListener('pointerup', endDrag);
  svg.addEventListener('pointercancel', endDrag);

  /* ----------------------------------------------------------------------
   * The list, the buttons and the keyboard
   * ------------------------------------------------------------------- */

  root.querySelector('[data-lens-port-list]').addEventListener('click', function (event) {
    const button = event.target.closest('.lens-faceplate__port');
    if (!button) return;
    const key = keyOf(button.dataset.kind, button.dataset.name);
    // A port placed on the other face is shown there, so the reader sees what they picked.
    const face = faceOf(key);
    if (face && face !== side && !event.shiftKey) setSide(face);
    select(key, { extend: event.shiftKey });
  });

  root.querySelectorAll('[data-lens-side]').forEach(function (button) {
    button.addEventListener('click', () => setSide(button.dataset.lensSide));
  });

  function remove() {
    const key = selected;
    if (!key || !layout[side].has(key)) return;
    edit(() => layout[side].delete(key));
  }

  function undo() {
    if (!editable() || !history.length) return;
    restore(history.pop());
    notice = null;
    render();
  }

  removeButton.addEventListener('click', remove);
  undoButton.addEventListener('click', undo);
  spreadButton.addEventListener('click', function () {
    const result = spread(run(), patternSelect.value);
    if (result.error) {
      notice = { text: result.error, danger: true };
      render();
      return;
    }
    edit(() => Object.entries(result.placed).forEach(([key, rect]) => put(key, rect)));
  });

  document.addEventListener('keydown', function (event) {
    if (event.target.closest && event.target.closest('input, select, textarea')) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
      event.preventDefault();
      undo();
      return;
    }
    if (event.key === 'Escape') {
      select(null);
      return;
    }
    if (!selected || !layout[side].has(selected) || !editable()) return;
    if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      remove();
      return;
    }
    const step = (event.shiftKey ? 10 : 1) * NUDGE_MM;
    const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (!moves[event.key]) return;
    event.preventDefault();
    const [dx, dy] = moves[event.key];
    const key = selected;
    const rect = layout[side].get(key);
    edit(() =>
      layout[side].set(key, { ...rect, x: clamp(rect.x + dx / W, 0, 1 - rect.w), y: clamp(rect.y + dy / H, 0, 1 - rect.h) })
    );
  });

  /* ----------------------------------------------------------------------
   * Saving
   * ------------------------------------------------------------------- */

  const detailUrl = (id) => `${config.listUrl}${id}/`;
  // The page writes times in UTC and the API in NetBox's time zone, so they are compared as times.
  const sameTime = (a, b) => Date.parse(a) === Date.parse(b);

  /* What the API said was wrong, in its own words where it gave any. */
  function reason(error) {
    const detail = error.detail;
    if (detail && detail.ports) return [].concat(detail.ports).join(' ');
    if (detail && detail.detail) return detail.detail;
    if (detail && detail.__all__) return [].concat(detail.__all__).join(' ');
    return error.message;
  }

  /* One face written as a target state, the whole list at once, so saving twice writes the same
     thing twice. A face changed elsewhere since this page was opened is not overwritten. */
  async function saveFace(face) {
    const ports = JSON.parse(serialise(face));
    const known = stored[face];
    if (known) {
      const current = await request('GET', detailUrl(known.id));
      if (!sameTime(current.last_updated, known.lastUpdated)) {
        throw new Error(`The ${face} was changed elsewhere since this page was opened. Reload it to see the change.`);
      }
      const saved = await request('PATCH', detailUrl(known.id), { ports });
      stored[face] = { id: saved.id, lastUpdated: saved.last_updated };
    } else if (ports.length) {
      const owner = { [config.owner.field]: config.owner.id };
      const saved = await request('POST', config.listUrl, { ...owner, face, ports });
      stored[face] = { id: saved.id, lastUpdated: saved.last_updated };
    }
    baseline[face] = JSON.stringify(ports);
  }

  saveButton.addEventListener('click', async function () {
    if (saveState !== SAVE.IDLE) return;
    const faces = dirtyFaces();
    if (!faces.length) return;
    setSaveState(SAVE.SAVING);
    const failures = [];
    for (const face of faces) {
      try {
        await saveFace(face);
      } catch (error) {
        console.error('netbox-spatial-lens could not save the layout:', error);
        failures.push(`${face}: ${error.detail ? reason(error) : error.message}`);
      }
    }
    notice = failures.length ? { text: failures.join(' '), danger: true } : { text: 'Saved' };
    setSaveState(SAVE.IDLE);
  });

  window.addEventListener('beforeunload', function (event) {
    if (dirtyFaces().length) event.preventDefault();
  });

  setSide(SIDE.FRONT);
})();

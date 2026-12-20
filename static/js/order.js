// Reorder, in the playlist drawer: the order Navidrome plays a playlist in, for a
// Deezer playlist or one made by hand in Navidrome (the same answers, another URL).
// The server proposes and judges the seams; moves happen here at once and the whole
// draft is saved in one request. Nothing reaches Navidrome but "Publish to Navidrome".

import { armed, escapeHtml, fetchJSON, on, toast } from './core.js';
import { runServerTask } from './activity.js';

const STATE = {
  deezer: "Deezer's order",
  navidrome: "Navidrome's order",
  draft: 'Draft, not published yet',
  published: 'Custom order, published in Navidrome',
};
const SEAM = { smooth: 'Smooth', ok: 'Fine', rough: 'Jump', unknown: 'Not known' };
const SAVE_DELAY_MS = 400;
const SUGGEST_DELAY_MS = 600;
const PRESETS = {
  smooth: { label: 'Smooth only', points: null },
  build: { label: 'Build up', points: [0.2, 0.35, 0.5, 0.7, 0.9] },
  peak: { label: 'Peak', points: [0.3, 0.5, 0.75, 0.9, 0.45] },
  wind_down: { label: 'Wind down', points: [0.85, 0.7, 0.5, 0.35, 0.2] },
};
const HANDLE_AT = ['start', 'first quarter', 'middle', 'third quarter', 'end'];
const CHART = { w: 600, h: 140, pad: 10, axis: 26, ruler: 44 };

let drawer = null;
let onState = () => {};
let shown = null;        // { id, base, onPublished, data } of the order on screen
let saveTimer = null;
let saving = null;       // the request of the last save, so publish waits for it
let dragKey = null;
let suggestTimer = null;
let curveTimer = null;

const deezerBase = id => `/playlist/${encodeURIComponent(id)}/order`;
const url = (id, action) => `${shown?.id === id ? shown.base : deezerBase(id)}${action ? `/${action}` : ''}`;
const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;
const host = () => drawer.content.querySelector('[data-order-view]');

// Tile and drawer chip: the order a playlist plays in, when it is not Deezer's.
export function orderChip(state) {
  if (state === 'published') return '<span class="chip chip--info" title="Navidrome plays it in the order you published">Custom order</span>';
  if (state === 'draft') return '<span class="chip chip--partial" title="A reordered draft waits for you to publish it">Order draft</span>';
  return '';
}

function seamTitle(seam) {
  const gap = seam.tempo_gap;
  const tempo = gap === null || gap === undefined ? 'tempo not known'
    : gap <= 0.05 ? 'same tempo' : gap <= 0.15 ? 'close tempo' : 'tempo jump';
  const genre = seam.genre_off ? 'genre not counted' : seam.same_genre === true ? 'same genre' : seam.same_genre === false ? 'genre change' : 'genre not known';
  const { level_gap: level, energy_gap: edge } = seam;
  const energy = level == null && edge == null ? '' : level > 0.18 || edge > 0.3 ? ', intensity jump'
    : level > 0.07 || edge > 0.12 ? ', intensity shifts' : ', same intensity';
  const timbre = seam.timbre_gap == null ? '' : seam.timbre_gap > 0.45 ? ', sound changes' : '';
  return `${tempo}, ${genre}${energy}${timbre}`;
}

function summaryLine({ state, source, summary, tracks }) {
  const original = summary.original;
  const current = summary.current;
  const fromNavidrome = source === 'navidrome';
  if (tracks.length > 1 && current.unknown === tracks.length - 1) {
    return fromNavidrome
      ? 'Navidrome knows neither the tempo nor the genre of these tracks: Fix missing metadata writes them in their tags, and Navidrome reads them at its next scan.'
      : 'The tempo and the genre of these tracks have not been read yet: propose an order to read them from your files.';
  }
  const name = STATE[source];
  const jumps = state === source
    ? `${plural(original.rough, 'jump')} between tracks in ${name}.`
    : `${plural(original.rough, 'jump')} in ${name}, ${current.rough} in this one.`;
  const how = fromNavidrome ? 'Fix missing metadata, then a Navidrome scan' : 'Fix missing metadata, or download the tracks';
  const unknown = current.unknown
    ? ` ${plural(current.unknown, 'transition')} cannot be judged: their tempo or genre is not known yet (${how}).`
    : '';
  const fit = summary.curve_fit;
  const curve = fit == null ? '' : ` Follows your curve: ${fit < 0.12 ? 'closely' : fit < 0.2 ? 'fairly' : 'loosely'}.`;
  return jumps + unknown + curve;
}

function soundLine() {
  const sound = shown?.sound;
  if (!sound || (sound.total && sound.analyzed >= sound.total && !sound.running)) return '';
  const count = sound.total ? `${sound.analyzed.toLocaleString()} of ${sound.total.toLocaleString()} files` : '';
  // The status is the last batch's: right after a restart nothing is known yet, so the button stays.
  const text = sound.running ? `Listening to your library for Fill in${count ? `: ${count}` : '…'}`
    : count ? `Listening to your library for Fill in: ${count}. It goes on a little at a time.`
    : 'Fill in uses the sound of your library, listened to a little at a time.';
  const button = sound.task_id || !shown.data?.can_edit ? ''
    : ' <button type="button" class="btn btn--ghost btn--sm" data-order-action="analyse">Analyse now</button>';
  return `<p class="muted order-sound">${escapeHtml(text)}${button}</p>`;
}

function actionsHtml(data) {
  if (!data.can_edit) return '<p class="muted">This playlist belongs to another account: its owner chooses its order.</p>';
  if (data.proposing) return '<button type="button" class="btn" disabled>Proposing an order…</button>';
  const reset = data.can_reset ? `<button type="button" class="btn btn--ghost" data-order-action="reset">${resetLabel(data)}</button>` : '';
  const buttons = {
    deezer: '<button type="button" class="btn" data-order-action="propose">Propose a smoother order</button>',
    navidrome: '<button type="button" class="btn" data-order-action="propose">Propose a smoother order</button>',
    draft: `<button type="button" class="btn" data-order-action="publish">Publish to Navidrome</button>
      ${fillAll()}
      <button type="button" class="btn btn--ghost" data-order-action="discard">Discard draft</button>
      <button type="button" class="btn btn--ghost" data-order-action="propose">Propose again</button>`,
    published: `${fillAll()}<button type="button" class="btn btn--ghost" data-order-action="propose">Propose again</button>`,
  };
  return buttons[data.state] + reset;
}

const resetLabel = data => data.source === 'navidrome' ? 'Back to the original order' : "Back to Deezer's order";

function genreHtml(data) {
  return `
    <div class="auto-row order-genre-row">
      <div>
        <div class="auto-row-title" id="order-genre-label">Take genre into account</div>
        <div class="auto-row-desc">Off: only tempo, intensity and sound make the order. Propose again to apply it.</div>
      </div>
      <label class="switch">
        <input type="checkbox" data-order-genre aria-labelledby="order-genre-label" ${data.genre === false ? '' : 'checked'} ${data.proposing ? 'disabled' : ''}>
        <span class="switch-slider"></span>
      </label>
    </div>`;
}

function fillAll() {
  const count = shown?.suggestions?.size || 0;
  return count ? `<button type="button" class="btn btn--ghost" data-order-action="fill-all">Fill ${count === 1 ? 'the jump' : `all ${count} jumps`} from your library</button>` : '';
}

// How intense a track is where it starts and where it ends: a short slope.
function energyHtml(track) {
  if (track.energy_in == null || track.energy_out == null) return '<span class="order-energy" aria-hidden="true"></span>';
  const y = value => (1 - value) * 12 + 1;
  return `<svg class="order-energy" viewBox="0 0 30 14" role="img" aria-label="Intensity ${Math.round(track.energy_in * 100)} at the start, ${Math.round(track.energy_out * 100)} at the end">
    <line x1="1" y1="${y(track.energy_in)}" x2="29" y2="${y(track.energy_out)}"/></svg>`;
}

function rowHtml(track, index, count, canEdit) {
  const name = track.title || track.name;
  const moves = canEdit ? `
    <span class="order-moves">
      <button type="button" class="icon-btn" data-order-move="-1" aria-label="Move ${escapeHtml(name)} up" ${index === 0 ? 'disabled' : ''}>↑</button>
      <button type="button" class="icon-btn" data-order-move="1" aria-label="Move ${escapeHtml(name)} down" ${index === count - 1 ? 'disabled' : ''}>↓</button>
      ${track.added ? `<button type="button" class="icon-btn" data-order-remove aria-label="Take ${escapeHtml(name)} out of the order">✕</button>` : ''}
    </span>` : '';
  return `
    <li class="order-row" data-key="${escapeHtml(track.key)}" ${canEdit ? 'draggable="true"' : ''}>
      ${canEdit ? '<span class="order-grip" aria-hidden="true">⠿</span>' : ''}
      <span class="order-at">${index + 1}</span>
      <span class="order-name"><span class="order-title">${escapeHtml(name)}${track.added ? ' <span class="chip chip--info order-added">From your library</span>' : ''}</span><span class="order-artist">${escapeHtml(track.artist)}</span></span>
      ${energyHtml(track)}
      <span class="order-bpm">${track.bpm ? `${Math.round(track.bpm)} BPM` : '–'}</span>
      <span class="order-genre">${escapeHtml(track.genre || '–')}</span>
      ${moves}
    </li>`;
}

function seamHtml(seam, suggestion, canEdit) {
  // A seam left from before a move is not judged until the server answers.
  const label = seam?.label || 'pending';
  const fill = suggestion && canEdit ? `
    <button type="button" class="order-fill" data-fill-after="${escapeHtml(suggestion.after)}" data-fill-key="${escapeHtml(suggestion.key)}"
      title="${escapeHtml(`${Math.round(suggestion.bpm || 0)} BPM${suggestion.genre ? `, ${suggestion.genre}` : ''}: bridges this jump`)}">
      + Fill with ${escapeHtml(suggestion.name)}</button>` : '';
  return `<li class="order-seam order-seam--${label}" ${seam ? `title="${escapeHtml(seamTitle(seam))}"` : ''}>
    <span>${seam ? SEAM[label] : ''}</span>${fill}</li>`;
}

// ── The intensity chart: this order's intensity, track by track, and the wanted curve ──

// The chart shows the real 0 to 100 intensity, or zooms on what this playlist spans
// (the curve's own scale): the axis keeps the real values either way, and a ruler
// shows how tall a jump between two tracks is at that scale.
let zoomed = localStorage.getItem('d2n.order.zoom') !== 'full';

// Where a curve point (0..1 of the playlist's band) sits on the chart, and back.
function plotted(value, scale) {
  return zoomed || !scale ? value : (scale.low + value * (scale.high - scale.low)) / 100;
}

function fromPlot(value, scale) {
  return zoomed || !scale ? value : (value * 100 - scale.low) / Math.max(1, scale.high - scale.low);
}

function chartHtml(data) {
  // Drawn at the width it gets, so a point stays the same size to grab on a phone and on a desktop.
  const w = Math.max(280, Math.round(host()?.querySelector('[data-order-body]')?.clientWidth || CHART.w));
  const { h, pad, axis, ruler } = CHART;
  const tracks = data.tracks;
  const scale = data.scale;
  const points = shown.curve;
  if (!scale && !points && !data.can_edit) return '';
  const full = !zoomed || !scale;
  const top = pad, bottom = h - pad, left = pad + axis, right = w - pad - ruler;
  const y = value => bottom - Math.min(1, Math.max(0, value)) * (bottom - top);
  // The value a track is drawn at: its real intensity, or its place in the band.
  const at = t => full ? (t.intensity == null ? null : t.intensity / 100) : t.level;
  const step = (right - left) / Math.max(1, tracks.length - 1);
  const line = tracks.map((t, i) => at(t) == null ? ''
    : `${i && at(tracks[i - 1]) != null ? 'L' : 'M'}${left + i * step},${y(at(t))}h0`).join('');
  const hits = tracks.map((t, i) => `<rect class="order-chart-hit" x="${left + (i - 0.5) * step}" y="0" width="${step}" height="${h}">
    <title>${i + 1}. ${escapeHtml(t.title || t.name)}: ${t.intensity == null ? 'intensity not known yet' : `intensity ${t.intensity} of 100`}</title></rect>`).join('');
  // The axis, in real values: 0 to 100, or the band this playlist spans.
  const ticks = full ? [0, 25, 50, 75, 100].map(v => [v / 100, v])
    : [0, 0.5, 1].map(f => [f, Math.round(scale.low + f * (scale.high - scale.low))]);
  const grid = ticks.map(([f, label]) => `
    <line class="order-chart-grid" x1="${left}" y1="${y(f)}" x2="${right}" y2="${y(f)}"/>
    <text class="order-chart-tick" x="${left - 6}" y="${y(f)}" dy="0.32em" text-anchor="end">${label}</text>`).join('');
  // How tall a jump is here: the same 18 points look 5 times taller when zoomed on a 20-point band.
  const jumpTall = scale ? Math.min(1, full ? scale.jump / 100 : scale.jump / Math.max(1, scale.high - scale.low)) : 0;
  const rulerX = right + 10;
  const jump = scale ? `
    <g class="order-chart-ruler" aria-hidden="true">
      <line x1="${rulerX}" y1="${bottom}" x2="${rulerX}" y2="${y(jumpTall)}"/>
      <line x1="${rulerX - 4}" y1="${y(jumpTall)}" x2="${rulerX + 4}" y2="${y(jumpTall)}"/>
      <line x1="${rulerX - 4}" y1="${bottom}" x2="${rulerX + 4}" y2="${bottom}"/>
      <text x="${rulerX + 7}" y="${(bottom + y(jumpTall)) / 2}" dy="0.32em">jump</text>
    </g>` : '';
  const xs = [0, 1, 2, 3, 4].map(k => left + k * (right - left) / 4);
  const ys = points ? points.map(v => y(plotted(v, scale))) : [];
  const target = points ? `
    <polyline class="order-chart-target" points="${ys.map((v, k) => `${xs[k]},${v}`).join(' ')}"/>
    ${data.can_edit ? points.map((v, k) => `<circle class="order-chart-handle" cx="${xs[k]}" cy="${ys[k]}" r="7" tabindex="0" role="slider"
      aria-label="Wanted intensity at the ${HANDLE_AT[k]}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(v * 100)}"
      aria-valuetext="${scale ? `${Math.round(scale.low + v * (scale.high - scale.low))} of 100` : `${Math.round(v * 100)}%`}"
      data-handle="${k}"/>`).join('') : ''}` : '';
  const preset = shown.preset || (points ? 'custom' : 'smooth');
  const presets = data.can_edit ? `
    <div class="order-presets" role="group" aria-label="Intensity curve">
      ${Object.entries(PRESETS).map(([name, p]) => `<button type="button" class="btn btn--ghost btn--sm" data-curve="${name}" aria-pressed="${preset === name}">${p.label}</button>`).join('')}
      <span class="muted">${points ? 'Drag the points to draw your own, then Propose again: the order below does not change until you do.' : 'Pick a curve to shape the intensity along the playlist.'}</span>
    </div>` : '';
  const views = scale ? `
    <div class="order-views" role="group" aria-label="Chart scale">
      <button type="button" class="btn btn--ghost btn--sm" data-chart-zoom="1" aria-pressed="${zoomed}">Zoomed on this playlist</button>
      <button type="button" class="btn btn--ghost btn--sm" data-chart-zoom="0" aria-pressed="${!zoomed}">Full 0–100</button>
    </div>` : '';
  // Where the playlist sits on the whole scale, so a zoomed chart never passes for the whole of it.
  const where = scale ? `
    <span class="order-band" title="Intensity 0 to 100: this playlist spans ${Math.round(scale.low)} to ${Math.round(scale.high)}">
      <span class="order-band-bar" aria-hidden="true"><i style="left:${scale.low}%;width:${scale.high - scale.low}%"></i></span>
      This playlist: ${Math.round(scale.low)}–${Math.round(scale.high)} of 100.
      A jump between two tracks is ${scale.jump}+ points.
    </span>` : '';
  return `
    <div class="order-chart">
      ${presets}
      <div class="order-legend">
        <span><i class="order-key order-key--actual"></i>Intensity of each track, in order</span>
        ${points ? '<span><i class="order-key order-key--target"></i>Wanted curve</span>' : ''}
        ${views}
      </div>
      ${where}
      <svg viewBox="0 0 ${w} ${h}" class="order-chart-svg" role="img"
        aria-label="Intensity along the playlist, ${full ? 'on the full 0 to 100 scale' : scale ? `zoomed on ${Math.round(scale.low)} to ${Math.round(scale.high)} of 100` : ''}${points ? ', and the wanted curve' : ''}">
        ${grid}${hits}${jump}<path class="order-chart-actual" d="${line}"/>${target}
      </svg>
    </div>`;
}

function saveCurve(id, preset, points) {
  clearTimeout(curveTimer);
  const address = url(id, 'curve');  // read now: the order may be closed when the timer fires
  curveTimer = setTimeout(async () => {
    curveTimer = null;
    const { ok, data } = await fetchJSON(address, { json: { preset, points } });
    if (!ok || !data?.ok) return void toast(data?.error || 'The curve was not saved', { tone: 'error' });
    // Only the summary: the tracks on screen may hold moves not saved yet.
    if (shown?.id !== id || !shown.data) return;
    shown.data.summary = data.summary;
    render();
  }, SAVE_DELAY_MS);
}

function setCurve(preset, points) {
  shown.preset = preset;
  shown.curve = points ? [...points] : null;
  render();
  saveCurve(shown.id, preset, shown.curve);
}

function handleTo(index, value) {
  shown.curve[index] = Math.round(Math.min(1, Math.max(0, value)) * 100) / 100;
  shown.preset = 'custom';
  // Only the chart is drawn again while a point moves: a long list would make it lag.
  const chart = host()?.querySelector('.order-chart');
  if (chart) {
    const focused = document.activeElement?.dataset?.handle;
    chart.outerHTML = chartHtml(shown.data);
    if (focused !== undefined) host().querySelector(`[data-handle="${focused}"]`)?.focus();
  }
  saveCurve(shown.id, 'custom', shown.curve);
}

// ── Fill in ──

function loadSuggestions(id) {
  clearTimeout(suggestTimer);
  const address = url(id, 'suggestions');  // read now: the order may be closed when the timer fires
  suggestTimer = setTimeout(async () => {
    if (shown?.id !== id) return;
    const { ok, data } = await fetchJSON(address);
    if (shown?.id !== id || !ok || !data?.ok) return;
    shown.suggestions = new Map(data.suggestions.map(s => [s.after, s]));
    shown.sound = data.sound;
    render();
  }, SUGGEST_DELAY_MS);
}

function render() {
  const el = host();
  if (!el || !shown) return;
  const { data } = shown;
  if (!data) {
    el.querySelector('[data-order-body]').innerHTML = '<p class="empty">Loading the order…</p>';
    return;
  }
  const handleFocus = document.activeElement?.dataset?.handle ?? null;
  // The answer of a save redraws the list: the keyboard stays on the same button.
  const focused = document.activeElement?.closest?.('.order-row') && document.activeElement.dataset.orderMove
    ? { key: document.activeElement.closest('.order-row').dataset.key, move: document.activeElement.dataset.orderMove }
    : null;
  const seams = new Map((data.seams || []).map(seam => [seam.after, seam]));
  const count = data.tracks.length;
  const suggestions = data.stale ? new Map() : (shown.suggestions || new Map());
  const items = data.tracks.map((track, index) => rowHtml(track, index, count, data.can_edit)
    + (index < count - 1 ? seamHtml(data.stale ? null : seams.get(track.key), suggestions.get(track.key), data.can_edit) : '')).join('');
  el.querySelector('[data-order-body]').innerHTML = `
    <p class="order-state order-state--${data.state}">${STATE[data.state]}</p>
    <p class="order-summary">${escapeHtml(summaryLine(data))}</p>
    ${soundLine()}
    <div class="order-actions">${actionsHtml(data)}</div>
    ${count > 1 && data.can_edit ? genreHtml(data) : ''}
    ${count > 1 ? chartHtml(data) : ''}
    ${count ? `<ol class="order-list" aria-label="Order">${items}</ol>` : '<p class="empty">This playlist has no tracks yet.</p>'}`;
  if (handleFocus !== null) el.querySelector(`[data-handle="${handleFocus}"]`)?.focus();
  if (focused) {
    const row = el.querySelector(`.order-row[data-key="${CSS.escape(focused.key)}"]`);
    const same = row?.querySelector(`[data-order-move="${focused.move}"]`);
    (same && !same.disabled ? same : row?.querySelector('[data-order-move]:not([disabled])'))?.focus();
  }
}

function take(id, data) {
  if (shown?.id !== id) return;
  shown.data = data;
  if (!curveTimer) {
    shown.curve = data.curve?.points ? [...data.curve.points] : null;
    shown.preset = data.curve?.preset || 'smooth';
  }
  onState(id, data.state);
  render();
  if (data.can_edit && !data.proposing) loadSuggestions(id);
}

async function load(id) {
  const { ok, data } = await fetchJSON(url(id));
  if (shown?.id !== id) return;
  if (!ok || !data?.ok) {
    host().querySelector('[data-order-body]').innerHTML = `<p class="empty">${escapeHtml(data?.error || 'The order could not be read.')}</p>`;
    return;
  }
  const first = !shown.data;
  take(id, data);
  // Again once it is drawn: the sections above may have grown meanwhile.
  if (first) host().scrollIntoView({ block: 'start' });
}

async function post(id, action, json = {}) {
  const { ok, data } = await fetchJSON(url(id, action), { json });
  if (!ok || !data?.ok) {
    toast(data?.error || 'That did not work', { tone: 'error' });
    await load(id);
    return null;
  }
  take(id, data);
  return data;
}

// Moves are drawn at once, then saved together once the owner pauses.
function move(key, to) {
  const { data } = shown;
  const from = data.tracks.findIndex(track => track.key === key);
  if (from < 0 || to < 0 || to >= data.tracks.length || from === to) return;
  const [track] = data.tracks.splice(from, 1);
  data.tracks.splice(to, 0, track);
  data.state = 'draft';
  data.stale = true;
  shown.suggestions = null;
  render();
  scheduleSave();
}

function scheduleSave() {
  const { data } = shown;
  clearTimeout(saveTimer);
  const id = shown.id;
  saveTimer = setTimeout(() => {
    saveTimer = null;
    saving = post(id, 'draft', { keys: data.tracks.map(t => t.key) });
  }, SAVE_DELAY_MS);
}

async function flush() {
  if (saveTimer) {
    clearTimeout(saveTimer);
    saveTimer = null;
    saving = post(shown.id, 'draft', { keys: shown.data.tracks.map(t => t.key) });
  }
  if (saving) await saving;
}

function propose(button) {
  const { id, data } = shown;
  const replace = data.state === 'draft';
  if (replace && !armed(button, 'Click again to replace your draft')) return;
  data.proposing = true;
  render();
  // Resolves once the task is over, however it ended.
  const playlistId = data.source === 'deezer' ? id : null;
  runServerTask('Reorder', url(id, 'propose'), { json: { replace }, playlistId }).then(() => load(id));
}

// Shows the order in place of the track table; `id` null goes back to the tracks.
// `base`: the order's URL when it is not a Deezer playlist's; `onPublished` runs once
// Navidrome plays a new order.
export function showOrder(id, { base = null, onPublished = null } = {}) {
  const el = host();
  const tracks = drawer.content.querySelector('[data-tracks-section]');
  if (!id) shown = null;
  if (!el || !tracks) return;
  el.hidden = !id;
  tracks.hidden = Boolean(id);
  if (!id) return;
  shown = { id, base: base || deezerBase(id), onPublished, data: null };
  render();
  el.scrollIntoView({ block: 'start' });  // instant: a smooth one stops when the list arrives
  load(id);
}

export function orderSectionHtml() {
  return `
    <section class="detail-section order" data-order-view hidden aria-label="Order">
      <div class="order-head">
        <h3 class="section-title">Order</h3>
        <button type="button" class="btn btn--ghost btn--sm" data-order-close>Back to tracks</button>
      </div>
      <div data-order-body></div>
    </section>`;
}

export function initOrder(drawerOverlay, { onStateChange }) {
  drawer = drawerOverlay;
  onState = onStateChange;
  const content = drawer.content;

  on(content, 'click', '[data-order-close]', async () => {
    await flush();
    showOrder(null);
  });

  on(content, 'click', '[data-order-move]', (_, button) => {
    const key = button.closest('.order-row')?.dataset.key;
    const direction = Number(button.dataset.orderMove);
    button.focus();  // a mouse click does not focus a button in every browser; render keeps it
    move(key, shown.data.tracks.findIndex(track => track.key === key) + direction);
  });

  on(content, 'click', '[data-order-action]', async (_, button) => {
    if (!shown?.data) return;
    const { id } = shown;
    const action = button.dataset.orderAction;
    if (action === 'propose') return propose(button);
    if (action === 'analyse') {
      button.disabled = true;
      // Joins the analysis already running, if any: the server never starts a second one.
      runServerTask('Sound analysis of the library', '/api/library/sound/analyse').then(() => loadSuggestions(id));
      if (shown?.sound) shown.sound = { ...shown.sound, running: true, task_id: 'asked' };
      render();
      return;
    }
    if (action === 'fill-all') {
      await flush();
      button.disabled = true;
      if (await post(id, 'fill', { all: true })) toast('Filled in from your library: publish to hear it', { tone: 'ok' });
      return;
    }
    if (action === 'reset' && !armed(button, 'Click again: Navidrome plays it as it was before Reorder')) return;
    await flush();
    button.disabled = true;
    const answer = await post(id, action);
    if (answer && action === 'publish') {
      toast('Published: Navidrome plays this order', { tone: 'ok' });
      shown?.onPublished?.();
    }
    if (answer && action === 'reset') {
      toast(answer.source === 'navidrome' ? 'Navidrome plays the original order again' : "Navidrome plays Deezer's order again", { tone: 'ok' });
      shown?.onPublished?.();
    }
  });

  on(content, 'change', '[data-order-genre]', async (_, input) => {
    const enabled = input.checked;
    input.disabled = true;
    await flush();
    await post(shown.id, 'genre', { enabled });
    host()?.querySelector('[data-order-genre]')?.focus();  // the answer redraws it
  });

  on(content, 'click', '[data-order-remove]', (_, button) => {
    const key = button.closest('.order-row')?.dataset.key;
    const { data } = shown;
    data.tracks = data.tracks.filter(track => track.key !== key);
    data.state = 'draft';
    data.stale = true;
    shown.suggestions = null;
    render();
    scheduleSave();
  });

  on(content, 'click', '[data-fill-after]', async (_, button) => {
    await flush();
    button.disabled = true;
    await post(shown.id, 'fill', { after: button.dataset.fillAfter, key: button.dataset.fillKey });
  });

  on(content, 'click', '[data-chart-zoom]', (_, button) => {
    zoomed = button.dataset.chartZoom === '1';
    localStorage.setItem('d2n.order.zoom', zoomed ? 'zoomed' : 'full');
    render();
    host()?.querySelector(`[data-chart-zoom="${button.dataset.chartZoom}"]`)?.focus();
  });

  on(content, 'click', '[data-curve]', (_, button) => {
    const preset = button.dataset.curve;
    setCurve(preset, PRESETS[preset].points);
  });

  // The curve's points: dragged with a mouse or a finger, or moved with the arrow keys.
  let dragged = null;
  const valueAt = (svg, clientY) => {
    const box = svg.getBoundingClientRect();
    const y = (clientY - box.top) / box.height * CHART.h;
    return 1 - (y - CHART.pad) / (CHART.h - 2 * CHART.pad);
  };
  content.addEventListener('pointerdown', event => {
    const handle = event.target.closest?.('[data-handle]');
    if (!handle) return;
    event.preventDefault();
    dragged = { index: Number(handle.dataset.handle), svg: handle.ownerSVGElement };
    handle.setPointerCapture?.(event.pointerId);
  });
  content.addEventListener('pointermove', event => {
    if (!dragged) return;
    const svg = host()?.querySelector('.order-chart-svg') || dragged.svg;
    handleTo(dragged.index, fromPlot(valueAt(svg, event.clientY), shown.data?.scale));
  });
  const stopDrag = () => { dragged = null; };
  content.addEventListener('pointerup', stopDrag);
  content.addEventListener('pointercancel', stopDrag);
  content.addEventListener('keydown', event => {
    const handle = event.target.closest?.('[data-handle]');
    if (!handle || !shown?.curve) return;
    const steps = { ArrowUp: 0.05, ArrowRight: 0.05, ArrowDown: -0.05, ArrowLeft: -0.05, PageUp: 0.2, PageDown: -0.2 };
    if (!(event.key in steps)) return;
    event.preventDefault();
    const index = Number(handle.dataset.handle);
    handleTo(index, shown.curve[index] + steps[event.key]);
  });

  // Drag and drop, for a mouse; the arrows do the same from a keyboard or a phone.
  content.addEventListener('dragstart', event => {
    const row = event.target.closest?.('.order-row[draggable="true"]');
    if (!row) return;
    dragKey = row.dataset.key;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', dragKey);
    row.classList.add('is-dragging');
  });
  content.addEventListener('dragover', event => {
    const row = event.target.closest?.('.order-row');
    if (!dragKey || !row) return;
    event.preventDefault();
    const after = event.clientY > row.getBoundingClientRect().top + row.offsetHeight / 2;
    host().querySelectorAll('.drop-before, .drop-after').forEach(el => el.classList.remove('drop-before', 'drop-after'));
    row.classList.add(after ? 'drop-after' : 'drop-before');
  });
  content.addEventListener('drop', event => {
    const row = event.target.closest?.('.order-row');
    if (!dragKey || !row) return;
    event.preventDefault();
    const tracks = shown.data.tracks;
    const from = tracks.findIndex(track => track.key === dragKey);
    let to = tracks.findIndex(track => track.key === row.dataset.key);
    if (row.classList.contains('drop-after')) to += 1;
    if (from < to) to -= 1;
    move(dragKey, to);
  });
  content.addEventListener('dragend', () => {
    dragKey = null;
    host()?.querySelectorAll('.is-dragging, .drop-before, .drop-after')
      .forEach(el => el.classList.remove('is-dragging', 'drop-before', 'drop-after'));
  });
}

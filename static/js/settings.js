// Settings view: its spaces (General, Accounts, Stats and sign-in, Users),
// the mappings editor, saving without leaving the page, the two-click
// confirmation on reset buttons, and the clears of your own profiles.

import { armed, escapeHtml, fetchJSON, on, toast } from './core.js';
import { setSubject, subject } from './subject.js';
import { runServerTask } from './activity.js';

const SPACES = ['general', 'accounts', 'stats', 'users'];

function initSpaces() {
  const tabs = document.querySelector('[data-settings-tabs]');
  if (!tabs) return;
  const show = name => {
    if (!tabs.querySelector(`[data-space-tab="${name}"]`)) name = tabs.querySelector('[data-space-tab]').dataset.spaceTab;
    tabs.querySelectorAll('[data-space-tab]').forEach(tab => tab.setAttribute('aria-pressed', String(tab.dataset.spaceTab === name)));
    document.querySelectorAll('[data-space]').forEach(part => { part.hidden = part.dataset.space !== name; });
  };
  on(tabs, 'click', '[data-space-tab]', (_, tab) => {
    show(tab.dataset.spaceTab);
    history.replaceState(history.state, '', `#settings/${tab.dataset.spaceTab}`);
  });
  const asked = location.hash.match(/^#settings\/(\w+)/)?.[1];
  show(SPACES.includes(asked) ? asked : '');
}

async function initSubject() {
  const select = document.querySelector('[data-subject]');
  if (!select) return;
  const fill = data => {
    select.innerHTML = data.users.filter(u => u.can.edit).map(u =>
      `<option value="${u.id === data.me ? '' : escapeHtml(u.id)}">${u.id === data.me ? 'You' : escapeHtml(u.username)}</option>`).join('');
    select.value = subject();
  };
  const { ok, data } = await fetchJSON('/api/users');
  if (ok) fill(data);
  document.addEventListener('d2n:users', event => fill(event.detail));
  select.addEventListener('change', () => setSubject(select.value));
  document.addEventListener('d2n:subject', () => { select.value = subject(); });
}

function initProfileClears() {
  on(document, 'click', '[data-profile-clear]', async (_, button) => {
    if (!armed(button, 'Click again to confirm')) return;
    const { ok, data } = await fetchJSON(`/api/profiles/clear/${button.dataset.profileClear}`, { method: 'POST' });
    if (!ok) return toast(data?.error || 'That did not work', { tone: 'error' });
    toast(`${data.cleared} playlist${data.cleared === 1 ? '' : 's'} cleared`, { tone: 'ok' });
  });
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

// Check files (core/file_health.py): what the last check found, and a fix per kind.
function initFilesHealth() {
  const cell = document.querySelector('[data-files-health]');
  if (!cell) return;
  const list = cell.querySelector('[data-health-list]');
  const sub = cell.querySelector('[data-health-sub]');
  const button = cell.querySelector('[data-health-check]');
  let running = false;

  const item = (fix, title, hint, count, rows, action, enabled = true) => `
    <div class="danger-item health-item">
      <div>
        <strong>${escapeHtml(title)}</strong>
        <p>${escapeHtml(hint)}</p>
        <details><summary>${count > rows.length ? `The first ${rows.length}` : 'Which ones'}</summary>
          <ul>${rows.map((row) => `<li>${escapeHtml(row)}</li>`).join('')}</ul>
        </details>
      </div>
      <button type="button" class="btn btn--ghost btn--sm" data-health-fix="${fix}" ${enabled && !running ? '' : 'disabled'}>${escapeHtml(action)}</button>
    </div>`;

  async function load() {
    const { ok, data } = await fetchJSON('/api/files/health');
    if (!ok || !data) return;
    button.disabled = running = data.running;
    if (!data.checked_at) {
      sub.textContent = 'Not checked yet. The first check reads every file, which takes a while on a large library.';
      list.innerHTML = '';
      return;
    }
    const when = new Date(data.checked_at * 1000).toLocaleString();
    sub.textContent = `${plural(data.files, 'file')} checked, last on ${when}.`;
    const deezer = data.deezer ? '' : ' Needs a Deezer account.';
    const items = [];
    if (data.damaged_count) items.push(item('damaged', plural(data.damaged_count, 'damaged file'),
      `Their audio stops or skips. Downloaded again from Deezer, MP3 and FLAC only.${deezer}`,
      data.damaged_count, data.damaged.map((d) => `${d.path}: ${d.error}`), 'Download again', data.deezer));
    if (data.missing_tags_count) items.push(item('tags', plural(data.missing_tags_count, 'file') + ' with missing tags',
      `No title, artist, album or cover. Filled in from Deezer; existing tags are kept.${deezer}`,
      data.missing_tags_count, data.missing_tags.map((d) => `${d.path}: ${d.missing.join(', ')}`), 'Fill in', data.deezer));
    if (data.missing_replaygain_count) items.push(item('replaygain', plural(data.missing_replaygain_count, 'file') + ' without ReplayGain',
      'Measured again. A file that cannot be measured is damaged: see above.',
      data.missing_replaygain_count, data.missing_replaygain, 'Add ReplayGain'));
    if (data.small_covers_count) items.push(item('covers', plural(data.small_covers_count, 'album') + ' with a small cover',
      `Under 1200 pixels. Replaced by Deezer's 1200 pixel cover when it finds the album: see "Where new covers go" in Performance.${deezer}`,
      data.small_covers_count, data.small_covers.map((c) => `${c.folder}: ${c.px} px`), 'Replace covers', data.deezer));
    list.innerHTML = items.join('') || '<p class="muted">No problem found.</p>';
  }

  on(cell, 'click', '[data-health-check]', async () => {
    button.disabled = true;
    await runServerTask('Check files', '/api/files/health/check', { onDone: load });
    load();
  });
  on(cell, 'click', '[data-health-fix]', async (_, fix) => {
    if (!armed(fix, 'Click again: changes your files')) return;
    fix.disabled = true;
    await runServerTask(fix.textContent, '/api/files/health/fix', { json: { fixes: [fix.dataset.healthFix] }, onDone: load });
    load();
  });
  load();
}

export function initSettings() {
  initSpaces();
  initFilesHealth();
  initSubject();
  initProfileClears();
  const form = document.getElementById('settings-form');
  if (!form) return;

  const mappings = document.getElementById('mappings');
  const template = document.getElementById('mapping-template');
  const saveBar = form.querySelector('[data-save-bar]');
  const showSaveBar = () => {
    saveBar.hidden = false;
  };

  form.addEventListener('input', showSaveBar);
  form.addEventListener('change', showSaveBar);

  on(form, 'click', '[data-action="add-mapping"]', () => {
    mappings.appendChild(template.content.cloneNode(true));
    mappings.lastElementChild.querySelector('input')?.focus();
    showSaveBar();
  });

  on(form, 'click', '[data-action="remove-mapping"]', (_, btn) => {
    btn.closest('.mapping-row')?.remove();
    showSaveBar();
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    button.textContent = 'Saving…';

    try {
      const resp = await fetch(form.action, { method: 'POST', body: new FormData(form) });
      if (!resp.ok) {
        const data = await resp.json().catch(() => null);
        throw new Error(data?.error || `HTTP ${resp.status}`);
      }
      toast('Settings saved', { tone: 'ok' });
      saveBar.hidden = true;
    } catch (err) {
      toast(`Settings were not saved: ${err.message}`, { tone: 'error' });
    } finally {
      button.disabled = false;
      button.textContent = 'Save settings';
    }
  });

  // Reset buttons still submit normally: the page reloads on Settings with the
  // result, and the background carries over thanks to the session.
  document.querySelectorAll('[data-confirm-form]').forEach(resetForm => {
    resetForm.addEventListener('submit', event => {
      if (!armed(resetForm.querySelector('button'), resetForm.dataset.confirmForm)) event.preventDefault();
    });
  });
}

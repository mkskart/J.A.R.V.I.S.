// =====================================================================
// Jarvis dashboard — vanilla JS, no build step.
// =====================================================================

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

// ---------- Tab switching ----------
$$('.nav-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    $$('.nav-btn').forEach((b) => b.classList.remove('active'));
    $$('.panel').forEach((p) => p.classList.remove('active'));
    btn.classList.add('active');
    const panel = document.getElementById('panel-' + btn.dataset.panel);
    if (panel) panel.classList.add('active');
    // Refresh data on tab switch.
    if (btn.dataset.panel === 'memory') loadMemory();
    if (btn.dataset.panel === 'tasks') loadTasks();
    if (btn.dataset.panel === 'logs') loadLogs();
  });
});

// ---------- WebSocket chat ----------
let ws = null;
let currentJarvisMsg = null;
let currentJarvisText = '';

function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/chat`);
  ws.onopen = () => addSystem('Connected.');
  ws.onclose = () => {
    addSystem('Disconnected. Reconnecting in 2s…');
    setTimeout(connectWS, 2000);
  };
  ws.onerror = (e) => console.warn('WS error', e);
  ws.onmessage = (e) => {
    let msg;
    try { msg = JSON.parse(e.data); } catch { return; }
    handleServerMsg(msg);
  };
}

function handleServerMsg(msg) {
  switch (msg.type) {
    case 'ready':
      break;
    case 'intent':
      setVoiceLabel('thinking (' + msg.intent + ')');
      showVoice(true);
      break;
    case 'token':
      if (!currentJarvisMsg) {
        currentJarvisMsg = addMsg('jarvis', '');
        currentJarvisText = '';
      }
      currentJarvisText += msg.text;
      currentJarvisMsg.textContent = stripThink(currentJarvisText);
      scrollChat();
      break;
    case 'done':
      if (currentJarvisMsg && msg.text) currentJarvisMsg.textContent = msg.text;
      currentJarvisMsg = null;
      currentJarvisText = '';
      showVoice(false);
      break;
  }
}

function stripThink(t) {
  return t.replace(/<think>[\s\S]*?<\/think>/g, '').replace(/<think>[\s\S]*$/, '').trim();
}

// ---------- Chat UI ----------
$('#chat-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = $('#chat-text').value.trim();
  if (!text) return;
  addMsg('user', text);
  $('#chat-text').value = '';
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'user_message', text }));
  } else {
    addSystem('Not connected.');
  }
});

$('#mic-btn').addEventListener('click', toggleMic);

function addMsg(role, text) {
  const el = document.createElement('div');
  el.className = 'msg msg-' + role;
  el.textContent = text;
  $('#chat-history').appendChild(el);
  scrollChat();
  return el;
}

function addSystem(text) {
  const el = document.createElement('div');
  el.className = 'msg msg-system';
  el.textContent = text;
  $('#chat-history').appendChild(el);
  scrollChat();
}

function scrollChat() {
  const h = $('#chat-history');
  h.scrollTop = h.scrollHeight;
}

function showVoice(on) {
  $('#voice-indicator').classList.toggle('hidden', !on);
}
function setVoiceLabel(label) { $('#voice-label').textContent = label; }

// ---------- Push-to-talk via browser SpeechRecognition (fallback) ----------
let recog = null;
let recogActive = false;
function toggleMic() {
  const Cls = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Cls) {
    addSystem('Browser STT not available — say it to Jarvis directly via wake word.');
    return;
  }
  if (recogActive) {
    recog && recog.stop();
    return;
  }
  recog = new Cls();
  recog.lang = 'en-US';
  recog.interimResults = false;
  recog.onstart = () => {
    recogActive = true;
    $('#mic-btn').classList.add('active');
    setVoiceLabel('listening');
    showVoice(true);
  };
  recog.onresult = (ev) => {
    const t = ev.results[0][0].transcript;
    $('#chat-text').value = t;
    $('#chat-form').requestSubmit();
  };
  recog.onend = () => {
    recogActive = false;
    $('#mic-btn').classList.remove('active');
    showVoice(false);
  };
  recog.onerror = (e) => { console.warn('STT err', e); };
  recog.start();
}

// ---------- Status (one-shot on startup + on-demand refresh) ----------
// The Ollama probe hits /api/tags, so we don't poll it on a timer anymore.
// loadStatus() runs once at startup. Click the Ollama pill to force a fresh
// check (passes ?refresh=1 to the backend; otherwise the backend returns its
// cached value).
async function loadStatus(force = false) {
  try {
    const url = force ? '/api/status?refresh=1' : '/api/status';
    const r = await fetch(url);
    const s = await r.json();
    const ollamaPill = $('#pill-ollama');
    ollamaPill.querySelector('.dot').className =
      'dot ' + (s.ollama.up ? 'dot-green' : 'dot-red');
    ollamaPill.lastChild.textContent =
      ' Ollama ' + (s.ollama.up ? 'online' : 'offline');

    const vPill = $('#pill-voice');
    vPill.lastChild.textContent = ' Voice: ' + (s.voice && s.voice.mode || 'idle');

    $('#pill-memory').textContent = 'Memories: ' + (s.memory_count ?? 0);
    $('#pill-uptime').textContent = 'Uptime: ' + fmtUptime(s.uptime_seconds || 0);
  } catch (e) {
    // dashboard up before main loop? ignore.
  }
}
loadStatus();
$('#pill-ollama').style.cursor = 'pointer';
$('#pill-ollama').title = 'Click to re-check Ollama';
$('#pill-ollama').addEventListener('click', () => loadStatus(true));

function fmtUptime(sec) {
  sec = Math.floor(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return `${h}h${String(m).padStart(2,'0')}m${String(s).padStart(2,'0')}s`;
}

// ---------- Clock ----------
function tickClock() {
  $('#pill-clock').textContent = new Date().toLocaleTimeString();
}
setInterval(tickClock, 1000);
tickClock();

// ---------- Memory panel ----------
async function loadMemory() {
  const grid = $('#memory-grid');
  grid.innerHTML = '<div class="muted">Loading…</div>';
  const q = $('#memory-search').value.trim();
  const url = q ? `/api/memory/search?q=${encodeURIComponent(q)}` : '/api/memory';
  const r = await fetch(url);
  const data = await r.json();
  const mems = data.memories || [];
  $('#memory-count').textContent = `(${mems.length})`;
  grid.innerHTML = '';
  if (mems.length === 0) {
    grid.innerHTML = '<div class="muted">No memories yet, sir.</div>';
    return;
  }
  for (const m of mems) {
    const id = m.id || m.memory_id || '';
    const text = m.memory || m.text || JSON.stringify(m);
    const card = document.createElement('div');
    card.className = 'memory-card';
    card.innerHTML = `
      <button class="del" title="Delete">✕</button>
      <div class="text"></div>
      <div class="meta">${escape(id)}</div>
    `;
    card.querySelector('.text').textContent = text;
    card.querySelector('.del').addEventListener('click', async () => {
      if (!id) return;
      await fetch('/api/memory/' + encodeURIComponent(id), { method: 'DELETE' });
      loadMemory();
    });
    grid.appendChild(card);
  }
}
$('#memory-search').addEventListener('input', () => {
  clearTimeout(window._memTimer);
  window._memTimer = setTimeout(loadMemory, 250);
});

// ---------- Tasks panel ----------
async function loadTasks() {
  const tbody = $('#tasks-tbody');
  tbody.innerHTML = '<tr><td colspan="7" class="muted">Loading…</td></tr>';
  const r = await fetch('/api/tasks');
  const data = await r.json();
  const tasks = data.tasks || [];
  tbody.innerHTML = '';
  for (const t of tasks) {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><b>${escape(t.name)}</b></td>
      <td>${escape(t.description || '')}</td>
      <td>${escape(JSON.stringify(t.schedule))}</td>
      <td>${escape(t.next_run || '')}</td>
      <td>${escape(t.last_run || '—')}</td>
      <td>
        <label class="toggle">
          <input type="checkbox" ${t.enabled ? 'checked' : ''} data-toggle="${escape(t.name)}">
          <span class="slider"></span>
        </label>
      </td>
      <td><button data-run="${escape(t.name)}">Run now</button></td>
    `;
    tbody.appendChild(tr);
  }
  tbody.querySelectorAll('[data-run]').forEach((b) => {
    b.addEventListener('click', async () => {
      await fetch('/api/tasks/' + encodeURIComponent(b.dataset.run) + '/run', { method: 'POST' });
      setTimeout(loadTasks, 600);
    });
  });
  tbody.querySelectorAll('[data-toggle]').forEach((cb) => {
    cb.addEventListener('change', async () => {
      await fetch('/api/tasks/' + encodeURIComponent(cb.dataset.toggle) + '/toggle', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: cb.checked }),
      });
    });
  });
}

// ---------- Logs ----------
async function loadLogs() {
  const view = $('#logs-view');
  view.innerHTML = '';
  const r = await fetch('/api/logs');
  const data = await r.json();
  for (const ln of data.lines || []) {
    const span = document.createElement('div');
    span.textContent = ln;
    span.className = ln.includes('ERROR') ? 'log-error'
                   : ln.includes('WARN') ? 'log-warning'
                   : 'log-info';
    view.appendChild(span);
  }
  view.scrollTop = view.scrollHeight;
}
$('#logs-refresh').addEventListener('click', loadLogs);
setInterval(() => {
  if ($('#panel-logs').classList.contains('active')) loadLogs();
}, 5000);

// ---------- Settings ----------
$('#cfg-volume').addEventListener('input', () => {
  $('#cfg-volume-val').textContent = $('#cfg-volume').value;
});
$('#cfg-save').addEventListener('click', async () => {
  await fetch('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      tts_rate: Number($('#cfg-rate').value),
      tts_volume: Number($('#cfg-volume').value),
    }),
  });
  addSystem('Settings saved.');
});
$('#cfg-test-speak').addEventListener('click', async () => {
  await fetch('/api/speak', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: 'Voice test successful, sir.' }),
  });
});

// ---------- Helpers ----------
function escape(s) {
  if (s === null || s === undefined) return '';
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// ---------- Bootstrap ----------
connectWS();

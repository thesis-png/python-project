
// Generic client-side logic: timer UI, charts, sessions, theme, CSV export triggers

let timerInterval = null;
let pollingInterval = null;

// show/hide modal helpers
function showSubjectModal() { document.getElementById('subjectModal').style.display = 'flex'; }
function hideSubjectModal() { document.getElementById('subjectModal').style.display = 'none'; }

// Setup after DOM loads
document.addEventListener('DOMContentLoaded', () => {
  // buttons
  const btnStart = document.getElementById('btn-start');
  const btnPause = document.getElementById('btn-pause');
  const btnResume = document.getElementById('btn-resume');
  const btnStop = document.getElementById('btn-stop');
  const subjectStartBtn = document.getElementById('subjectStartBtn');
  const themeSelector = document.getElementById('themeSelector');

  if (btnStart) btnStart.addEventListener('click', showSubjectModal);
  if (subjectStartBtn) subjectStartBtn.addEventListener('click', subjectStart);
  if (btnPause) btnPause.addEventListener('click', pauseSession);
  if (btnResume) btnResume.addEventListener('click', resumeSession);
  if (btnStop) btnStop.addEventListener('click', stopSession);

  // theme
  const saved = localStorage.getItem('edulog_theme') || 'theme-blue';
  document.body.className = saved;
  if (themeSelector) themeSelector.value = saved;
  if (themeSelector) themeSelector.addEventListener('change', () => {
    const t = themeSelector.value;
    document.body.className = t;
    localStorage.setItem('edulog_theme', t);
  });

  // load existing sessions & charts periodically
  loadSessions();
  refreshCharts();
  pollingInterval = setInterval(() => { loadSessions(); refreshCharts(); }, 10000); // every 10s
  startTimerPolling();
});

// subject start flow
async function subjectStart(){
  const subj = document.getElementById('subjectInput').value.trim();
  if (!subj) { alert('Please enter subject'); return; }
  hideSubjectModal();
  try {
    const r = await fetch('/start', {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ subject: subj })
    });
    if (!r.ok) {
      const err = await r.json().catch(()=>({error:'unknown'}));
      alert('Could not start: ' + (err.error||r.status));
      return;
    }
    startTimerPolling();
  } catch(e) { console.error(e); alert('Network error'); }
}

// API control functions
async function pauseSession(){
  await fetch('/pause', { method:'POST' });
}
async function resumeSession(){
  await fetch('/resume', { method:'POST' });
}
async function stopSession(){
  const topics = document.getElementById('topics') ? document.getElementById('topics').value : '';
  const r = await fetch('/stop', {
    method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ topics })
  });
  const data = await r.json();
  if (data.error) alert('Error: ' + data.error);
  else alert('Session saved. Duration: ' + (data.total_time||'--'));
  loadSessions();
  refreshCharts();
}

// poll /time to update UI
function startTimerPolling(){
  if (timerInterval) clearInterval(timerInterval);
  timerInterval = setInterval(async () => {
    try {
      const r = await fetch('/time');
      if (!r.ok) return;
      const data = await r.json();
      const disp = document.getElementById('timer-display') || document.getElementById('timer');
      if (disp && data.time) disp.innerText = data.time;
    } catch(e) {}
  }, 500);
}

// load sessions into table
async function loadSessions(){
  try {
    const r = await fetch('/api/sessions');
    const arr = await r.json();
    const tbody = document.getElementById('sessionsBody');
    if (!tbody) return;
    tbody.innerHTML = '';
    arr.forEach(s => {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td>${s.date}</td><td>${escapeHtml(s.subject)}</td><td>${s.duration}</td><td>${escapeHtml(s.topics||'')}</td>`;
      tbody.appendChild(tr);
    });
  } catch(e) { console.error(e); }
}

// charts
let pieChart = null, barChart = null;
async function refreshCharts(){
  try {
    const r = await fetch('/api/sessions');
    const arr = await r.json();
    const totalsBySubject = {};
    arr.forEach(s => {
      const sec = hhmmssToSeconds(s.duration);
      totalsBySubject[s.subject] = (totalsBySubject[s.subject]||0) + sec;
    });
    const labels = Object.keys(totalsBySubject);
    const values = Object.values(totalsBySubject);

    // pie
    const pieCtx = document.getElementById('pieChart');
    if (pieCtx) {
      if (pieChart) pieChart.destroy();
      pieChart = new Chart(pieCtx, { type:'pie', data:{ labels, datasets:[{ data: values }] }});
    }

    // bar
    const barCtx = document.getElementById('barChart');
    if (barCtx) {
      if (barChart) barChart.destroy();
      barChart = new Chart(barCtx, { type:'bar', data:{ labels, datasets:[{ label:'Seconds', data:values }] }});
    }
  } catch(e) { console.error(e); }
}

// utilities
function hhmmssToSeconds(hhmmss){
  const parts = hhmmss.split(':').map(n=>parseInt(n,10)||0);
  return parts[0]*3600 + parts[1]*60 + parts[2];
}
function escapeHtml(str){
  return String(str).replace(/[&<>"']/g, function(m){ return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]; });
}

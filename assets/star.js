// Mobile menu
const menu = document.querySelector('.menu');
const links = document.querySelector('nav');
function setMenu(open) {
  links.classList.toggle('open', open);
  menu.setAttribute('aria-expanded', String(open));
  menu.textContent = open ? '收起' : '菜单';
}
menu.onclick = () => setMenu(!links.classList.contains('open'));
document.querySelector('header').addEventListener('click', event => {
  if (event.target.closest('a')) setMenu(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') setMenu(false);
});

// Audio previews with animated state
const audio = new Audio();
let activeVoice;
function stopVoice() {
  audio.pause();
  if (activeVoice) {
    activeVoice.classList.remove('is-playing');
    activeVoice.querySelector('.voice-text').textContent = activeVoice.dataset.label;
  }
  activeVoice = null;
}
audio.onended = stopVoice;
for (const button of document.querySelectorAll('[data-voice]')) {
  const label = button.querySelector('.voice-text');
  button.dataset.label = label.textContent;
  button.onclick = () => {
    const playing = activeVoice === button;
    stopVoice();
    if (playing) return;
    activeVoice = button;
    button.classList.add('is-playing');
    label.textContent = '正在播放 · 点击停止';
    audio.src = 'assets/audio/' + button.dataset.voice + '.wav';
    audio.play().catch(error => {
      if (error.name !== 'AbortError') {
        stopVoice();
        label.textContent = '播放失败，点击重试';
      }
    });
  };
}

// Real demo video: hero play + robust chapter navigation
const demoVideo = document.querySelector('#demoVideo');
const demoSection = document.querySelector('#demo');
const videoFrame = document.querySelector('.video-frame');
const videoLoading = document.querySelector('#videoLoading');
const chapters = Array.from(document.querySelectorAll('.chapter'));
let seekTarget = null;

function showLoading(text) {
  if (!videoLoading) return;
  videoLoading.textContent = text;
  videoLoading.hidden = false;
  if (videoFrame) videoFrame.classList.add('is-loading');
}
function hideLoading() {
  if (!videoLoading) return;
  videoLoading.hidden = true;
  if (videoFrame) videoFrame.classList.remove('is-loading');
}
function setActiveChapter(ch) {
  for (const item of chapters) item.classList.toggle('is-active', item === ch);
}
function highlightChapter(sec) {
  let current = chapters[0];
  for (const ch of chapters) {
    if (sec >= Number(ch.dataset.time)) current = ch;
  }
  setActiveChapter(current);
}
function applySeek(targetTime, label) {
  const done = () => hideLoading();
  demoVideo.addEventListener('seeked', done, { once: true });
  demoVideo.addEventListener('playing', done, { once: true });
  window.setTimeout(done, 1400);
  try { demoVideo.currentTime = targetTime; } catch (error) {}
  highlightChapter(targetTime);
  const playing = demoVideo.play();
  if (playing && playing.catch) playing.catch(() => { demoVideo.controls = true; });
  if (label) showLoading('正在跳到 ' + label + '…');
}
function onChapterMeta() {
  demoVideo.removeEventListener('error', onChapterError);
  if (seekTarget === null) { hideLoading(); return; }
  const target = seekTarget;
  seekTarget = null;
  applySeek(target.time, target.label);
}
function onChapterError() {
  demoVideo.removeEventListener('loadedmetadata', onChapterMeta);
  seekTarget = null;
  hideLoading();
  demoVideo.controls = true;
}
for (const ch of chapters) {
  ch.onclick = () => {
    stopVoice();
    const targetTime = Number(ch.dataset.time);
    const label = (ch.querySelector('.time') || {}).textContent || '';
    setActiveChapter(ch);
    if (demoVideo.readyState >= 1 && Number.isFinite(demoVideo.duration)) {
      applySeek(targetTime, label);
      return;
    }
    seekTarget = { time: targetTime, label };
    showLoading('正在载入 ' + label + ' 章节…');
    demoVideo.addEventListener('error', onChapterError, { once: true });
    if (demoVideo.readyState >= 1) {
      onChapterMeta();
    } else {
      demoVideo.addEventListener('loadedmetadata', onChapterMeta, { once: true });
      demoVideo.load();
    }
  };
}
demoVideo.addEventListener('timeupdate', () => highlightChapter(demoVideo.currentTime));

const watchBtn = document.querySelector('#watch');
if (watchBtn) {
  watchBtn.onclick = () => {
    stopVoice();
    if (demoSection) demoSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setActiveChapter(chapters[0]);
    if (demoVideo.readyState >= 1 && Number.isFinite(demoVideo.duration)) {
      applySeek(0, '00:00');
      return;
    }
    showLoading('正在载入实拍演示…');
    demoVideo.addEventListener('error', onChapterError, { once: true });
    demoVideo.addEventListener('loadedmetadata', () => {
      demoVideo.removeEventListener('error', onChapterError);
      applySeek(0, '00:00');
    }, { once: true });
    demoVideo.load();
  };
}

// Reusable view tabs (Family & Tech sections)
for (const tab of document.querySelectorAll('.vtab')) {
  tab.onclick = () => {
    const group = tab.dataset.group;
    const targetId = tab.dataset.target;
    for (const btn of document.querySelectorAll(`.vtab[data-group="${group}"]`)) {
      const active = btn === tab;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
      const panel = document.getElementById(btn.dataset.target);
      if (panel) panel.classList.toggle('is-active', panel.id === targetId);
    }
  };
}

// Dual-column interactive simulation
const deviceDot = document.querySelector('#deviceDot');
const deviceSay = document.querySelector('#deviceSay');
const phoneBadge = document.querySelector('#phoneBadge');
const stateEl = document.querySelector('#state');
const actionsEl = document.querySelector('#actions');
const miniSteps = Array.from(document.querySelectorAll('#miniSteps li'));

function setStepBar(current) {
  for (const li of miniSteps) {
    const n = Number(li.dataset.step);
    li.classList.toggle('is-done', current > n || current === 5);
    li.classList.toggle('is-now', current === n);
  }
}

function setStatus(dotText, dotType, sayText, badgeText, badgeType) {
  deviceDot.textContent = dotText;
  deviceDot.className = 'status-dot' + (dotType ? ' ' + dotType : '');
  deviceSay.textContent = sayText;
  phoneBadge.textContent = badgeText;
  phoneBadge.className = 'state-pill' + (badgeType ? ' ' + badgeType : '');
}

function renderPhone(title, desc, choices) {
  const h = document.createElement('h3');
  h.textContent = title;
  const p = document.createElement('p');
  p.textContent = desc;
  stateEl.replaceChildren(h, p);
  actionsEl.replaceChildren();
  for (const [label, handler, cls] of choices) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    if (cls) b.className = cls;
    b.onclick = handler;
    actionsEl.append(b);
  }
}

function startSim() {
  setStepBar(0);
  setStatus('待机中', '', '平日安静待机。遇到急事，或听到问候时，按下对应按键。', '等待事件', '');
  renderPhone(
    '还没有新的求助',
    '试着在左侧按下「红键求助」或「模拟定时问候」，看看家人手机端会怎么响应。',
    []
  );
}

function triggerSos() {
  setStepBar(1);
  setStatus('正在呼救', 'alert', '设备正在现场大声呼救，并已向家人微信发送求助提醒。', '待接手', 'alert');
  notifyFamily('老人按下了红键 SOS，请尽快确认情况。');
}

function triggerOfflineSos() {
  setStepBar(0);
  setStatus('断网离线', 'warn', '当前没有网络。红键仍可现场呼救，求助记录已先保存在设备本地。', '暂未收到', '');
  renderPhone(
    '网络中断，通知尚未送达',
    '家人暂时不会收到微信提醒。设备会持续监测网络状态，恢复联网后自动补发。',
    [['模拟恢复联网', () => {
      setStepBar(1);
      setStatus('已自动补发', 'alert', '网络已恢复，刚才保存的求助记录已自动补发给家人。', '已补发 · 待接手', 'alert');
      notifyFamily('【离线补发】老人此前按下了红键 SOS，请立即核实。');
    }, 'red']]
  );
}

function triggerCheckin() {
  setStepBar(0);
  setStatus('等待回应', 'warn', '「请问您现在方便吗？方便的话请按一下绿键。」', '定时问候中', '');
  renderPhone(
    '已向老人发出定时问候',
    '如果老人按了绿键，家人会收到安心回应；若超时没有回应，系统才会提醒家人联系老人。',
    [
      ['老人按绿键回应', () => {
        setStepBar(5);
        setStatus('已回应', '', '已收到老人的回应，设备继续安静待机。', '一切安好', 'ok');
        renderPhone('收到回应：老人已按绿键', '本次定时问候已完成，无需进一步处理。', [['再试一次', startSim, 'outline']]);
      }, 'green'],
      ['模拟超时未回应', () => {
        setStepBar(1);
        setStatus('超时提醒', 'alert', '问候后迟迟没有收到按键回应，已提醒家人主动联系老人核实。', '待接手', 'alert');
        notifyFamily('老人未回应本次定时问候，请打电话核实情况。');
      }, 'outline']
    ]
  );
}

function notifyFamily(msg) {
  renderPhone(
    '微信提醒：' + msg,
    '仅收到提醒还不算结束，家人需要点「我已收到」接手跟进。',
    [
      ['① 我已收到通知', contactStep, 'red'],
      ['模拟无人接手', () => {
        renderPhone(
          '已尝试通知备用联系人',
          '第一位联系人超时未接手，系统尝试通知备用联系人，避免求助石沉大海。',
          [['① 备用联系人已收到', contactStep, 'red']]
        );
      }, 'outline']
    ]
  );
}

function contactStep() {
  setStepBar(2);
  setStatus('家人已接手', 'warn', '家人已确认收到提醒，设备继续等待最终处理结果。', '处理中', '');
  renderPhone(
    '② 正在联系老人',
    '选择你接下来采取的实际行动：',
    [
      ['打电话联系老人', () => actionStep('已联系老人，电话接通')],
      ['③ 前往或请人查看', () => actionStep('邻居已上门查看并协助')]
    ]
  );
}

function actionStep(result) {
  setStepBar(3);
  renderPhone(
    '③ 已记录行动',
    '当前记录：' + result + '。请确认老人安全后再关闭事件。',
    [['④ 确认结果并结束', () => finishStep(result), 'green']]
  );
}

function finishStep(result) {
  setStepBar(5);
  setStatus('已安全闭环', '', '本次求助已完成并留存记录，守护星回到待机状态。', '已完成', 'ok');
  renderPhone(
    '④ 本次处理已完成',
    '归档结果：' + result + '。从提醒到关闭全程可追溯。',
    [['再试一次', startSim, 'outline']]
  );
}

document.querySelector('#btnSos').onclick = triggerSos;
document.querySelector('#btnCheckin').onclick = triggerCheckin;
document.querySelector('#btnOffline').onclick = triggerOfflineSos;
document.querySelector('#reset').onclick = startSim;
startSim();

// Subtle link pulse on simulator interaction
const simLink = document.querySelector('#simLink');
function pulseLink() {
  if (!simLink) return;
  simLink.classList.remove('is-pulse');
  void simLink.offsetWidth;
  simLink.classList.add('is-pulse');
}
for (const btnId of ['#btnSos', '#btnCheckin', '#btnOffline']) {
  document.querySelector(btnId).addEventListener('click', pulseLink);
}

// Header scroll state + reading progress bar + nav scroll spy
const headerEl = document.querySelector('header');
const progressEl = document.querySelector('#scrollProgress');
const navLinks = Array.from(document.querySelectorAll('header nav a'));
const sections = navLinks.map(a => document.querySelector(a.getAttribute('href'))).filter(Boolean);

function updateScrollUI() {
  const y = window.scrollY;
  headerEl.classList.toggle('is-scrolled', y > 24);
  const max = document.documentElement.scrollHeight - window.innerHeight;
  if (progressEl && max > 0) {
    progressEl.style.width = Math.min(100, Math.max(0, (y / max) * 100)).toFixed(2) + '%';
  }
  let currentId = '';
  for (const sec of sections) {
    if (y + 180 >= sec.offsetTop) currentId = sec.id;
  }
  for (const a of navLinks) {
    a.classList.toggle('is-current', a.getAttribute('href') === '#' + currentId);
  }
}
window.addEventListener('scroll', updateScrollUI, { passive: true });
updateScrollUI();

// Gentle scroll-reveal for cards and blocks
const revealTargets = document.querySelectorAll(
  '.sec-head, .key-card, .scene-banner, .demo-stage, .family-grid, .sim-board, .metric-card, .tech-showcase, .faq-side, .faq-list'
);
if ('IntersectionObserver' in window && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible');
        observer.unobserve(entry.target);
      }
    }
  }, { threshold: 0.12, rootMargin: '0px 0px -30px 0px' });
  for (const el of revealTargets) {
    el.classList.add('reveal');
    observer.observe(el);
  }
}

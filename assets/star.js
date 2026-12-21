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

const dialog = document.querySelector('dialog');
const film = document.querySelector('video');
const audio = new Audio();
let activeVoice;
function stopVoice() {
  audio.pause();
  if (activeVoice) activeVoice.textContent = activeVoice.dataset.label;
  activeVoice = null;
}
audio.onended = stopVoice;
for (const button of document.querySelectorAll('[data-voice]')) {
  button.dataset.label = button.textContent;
  button.onclick = () => {
    const playing = activeVoice === button;
    stopVoice();
    if (playing) return;
    activeVoice = button;
    button.textContent = '停止播放';
    audio.src = 'assets/audio/' + button.dataset.voice + '.wav';
    audio.play().catch(error => {
      if (error.name !== 'AbortError') {
        stopVoice();
        button.textContent = '播放失败，点击重试';
      }
    });
  };
}
document.querySelector('#watch').onclick = () => {
  stopVoice();
  dialog.showModal();
  film.play().catch(() => film.controls = true);
};
document.querySelector('#close').onclick = () => dialog.close();
dialog.onclick = event => {
  if (event.target === dialog) dialog.close();
};
dialog.onclose = () => {
  film.pause();
  film.currentTime = 0;
};

const state = document.querySelector('#state');
const actions = document.querySelector('#actions');
function showStep(title, description, choices) {
  const heading = document.createElement('h3');
  heading.textContent = title;
  const body = document.createElement('p');
  body.textContent = description;
  state.replaceChildren(heading, body);
  actions.replaceChildren();
  for (const [label, handler, color] of choices) {
    const button = document.createElement('button');
    button.textContent = label;
    if (color) button.className = color;
    button.onclick = handler;
    actions.append(button);
  }
}
function start() {
  showStep('老人端', '遇到急事可以直接求助，也可以试试平时的定时问候。', [
    ['按红键求助', () => notifyFamily('设备正在出声呼救，家人收到了微信求助。'), 'red'],
    ['听到定时问候', checkIn, 'green']
  ]);
}
function checkIn() {
  showStep('到了问候时间', '设备请老人按一下绿键。如果没有回应，会发生什么？', [
    ['按绿键回应', () => showStep('已回应', '家人收到本次回应的消息。', [['再试一次', start]]), 'green'],
    ['模拟超时未回应', () => notifyFamily('老人没有回应定时问候，请联系老人确认情况。')]
  ]);
}
function notifyFamily(message) {
  showStep('家人端 · 微信提醒', message, [
    ['我已收到', respond],
    ['模拟无人接手', () => showStep('提醒备用联系人', '第一位联系人没有接手，系统尝试通知备用联系人。', [['我已收到', respond]])]
  ]);
}
function respond() {
  showStep('家人端 · 采取行动', '已确认收到提醒，求助仍在进行。你准备怎么做？', [
    ['打电话给老人', () => confirmResult('老人已接听电话')],
    ['请人上门查看', () => confirmResult('邻居已到现场帮忙')]
  ]);
}
function confirmResult(result) {
  showStep('家人端 · 确认结果', '模拟处理结果：' + result + '。', [
    ['确认并记录结果', () => showStep('本次处理完成', '已记录：' + result + '。', [['再试一次', start]])]
  ]);
}
document.querySelector('#reset').onclick = start;
start();

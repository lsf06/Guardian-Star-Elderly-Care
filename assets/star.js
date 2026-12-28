(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  document.documentElement.classList.add('js');

  /* ---------- Navigation ---------- */
  const menuToggle = $('#menuToggle');
  const navLinks = $('#links');

  if (menuToggle && navLinks) {
    const setMenuOpen = (open, returnFocus = false) => {
      navLinks.classList.toggle('open', open);
      menuToggle.setAttribute('aria-expanded', String(open));
      menuToggle.textContent = open ? '收起' : '菜单';
      if (!open && returnFocus) menuToggle.focus();
    };

    menuToggle.addEventListener('click', () => {
      setMenuOpen(!navLinks.classList.contains('open'));
    });

    navLinks.addEventListener('click', (event) => {
      if (event.target.closest('a')) setMenuOpen(false);
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && navLinks.classList.contains('open')) {
        setMenuOpen(false, true);
      }
    });

    document.addEventListener('click', (event) => {
      if (!navLinks.classList.contains('open')) return;
      if (navLinks.contains(event.target) || menuToggle.contains(event.target)) return;
      setMenuOpen(false);
    });
  }

  /* ---------- Voice playback ---------- */
  const voiceStatus = $('#voiceStatus');
  const voiceButtons = $$('.voice-button[data-voice]');
  const voiceSources = {
    sos: 'assets/audio/sos.wav',
    checkin: 'assets/audio/checkin.wav'
  };
  const voiceLabels = {
    sos: '老人求助语音',
    checkin: '定时问候语音'
  };
  const voiceButtonData = new Map();
  let currentVoice = null;

  const restoreVoiceButton = (button) => {
    const data = voiceButtonData.get(button);
    if (!data) return;
    button.classList.remove('is-playing', 'voice-fallback');
    data.textEl.textContent = data.originalText;
  };

  const stopVoice = (clearStatus = true) => {
    if (currentVoice) {
      const session = currentVoice;
      currentVoice = null;
      session.audio.pause();
      try {
        session.audio.currentTime = 0;
      } catch (_) {
        /* Some browsers reject seeking before metadata is ready. */
      }
      restoreVoiceButton(session.button);
    }
    if (clearStatus && voiceStatus) voiceStatus.textContent = '';
  };

  voiceButtons.forEach((button) => {
    const textEl = $('.voice-text', button) || button;
    voiceButtonData.set(button, {
      textEl,
      originalText: textEl.textContent
    });

    button.addEventListener('click', () => {
      const key = button.dataset.voice;
      const source = voiceSources[key];
      if (!source) return;

      if (currentVoice && currentVoice.button === button) {
        stopVoice();
        return;
      }

      stopVoice(false);
      voiceButtons.forEach((other) => {
        if (other !== button) restoreVoiceButton(other);
      });

      const data = voiceButtonData.get(button);
      const audio = new Audio(source);
      const session = {
        button,
        audio,
        data,
        failed: false
      };
      currentVoice = session;

      button.classList.remove('voice-fallback');
      button.classList.add('is-playing');
      data.textEl.textContent = '正在播放 · 点击停止';
      if (voiceStatus) voiceStatus.textContent = `正在播放：${voiceLabels[key] || '语音'}`;

      const handleFailure = () => {
        if (session.failed || currentVoice !== session) return;
        session.failed = true;
        currentVoice = null;
        button.classList.remove('is-playing');
        button.classList.add('voice-fallback');
        data.textEl.textContent = '播放失败，点击重试';
        if (voiceStatus) voiceStatus.textContent = '播放失败，请检查音频文件或稍后重试。';
      };

      audio.addEventListener('ended', () => {
        if (currentVoice === session) stopVoice();
      });
      audio.addEventListener('error', handleFailure);

      try {
        const playResult = audio.play();
        if (playResult && typeof playResult.catch === 'function') {
          playResult.catch((error) => {
            if (error && error.name === 'AbortError') return;
            handleFailure();
          });
        }
      } catch (error) {
        if (!error || error.name !== 'AbortError') handleFailure();
      }
    });
  });

  /* ---------- Video coordination and story dialog ---------- */
  const storyVideo = $('#storyVideo');
  const demoVideo = $('#demoVideo');
  const realDemoVideo = $('#realDemoVideo');
  const allVideos = [storyVideo, demoVideo, realDemoVideo].filter(Boolean);

  allVideos.forEach((video) => {
    video.addEventListener('play', () => {
      allVideos.forEach((other) => {
        if (other !== video && !other.paused) other.pause();
      });
      stopVoice(false);
    });
  });

  const storyDialog = $('#storyDialog');
  const storyCloseButton = $('#close');
  const storyTriggers = [$('#watch'), $('#watchStoryLink')].filter(Boolean);
  let dialogTrigger = null;

  const finishDialogClose = () => {
    if (storyDialog) storyDialog.classList.remove('is-open');
    if (storyVideo) {
      storyVideo.pause();
      try {
        storyVideo.currentTime = 0;
      } catch (_) {
        /* Ignore reset errors while metadata is unavailable. */
      }
    }
    if (dialogTrigger && document.contains(dialogTrigger)) {
      dialogTrigger.focus();
    }
    dialogTrigger = null;
  };

  const closeStoryDialog = () => {
    if (!storyDialog) return;
    const isModal = typeof storyDialog.close === 'function' && storyDialog.matches(':modal');
    if (isModal) {
      try {
        storyDialog.close();
      } catch (_) {
        storyDialog.removeAttribute('open');
      }
    } else {
      storyDialog.removeAttribute('open');
    }
    finishDialogClose();
  };

  const openStoryDialog = (event) => {
    if (!storyDialog) return;
    if (event) event.preventDefault();
    dialogTrigger = event && event.currentTarget ? event.currentTarget : document.activeElement;
    if (storyDialog.open) return;

    let openedAsModal = false;
    if (typeof storyDialog.showModal === 'function') {
      try {
        storyDialog.showModal();
        openedAsModal = storyDialog.open;
      } catch (_) {
        openedAsModal = false;
      }
    }
    if (!openedAsModal) {
      storyDialog.setAttribute('open', '');
      storyDialog.classList.add('is-open');
    }
    if (storyCloseButton) storyCloseButton.focus();
  };

  storyTriggers.forEach((trigger) => {
    trigger.addEventListener('click', openStoryDialog);
  });

  if (storyDialog) {
    storyDialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      closeStoryDialog();
    });
    storyDialog.addEventListener('close', finishDialogClose);
    storyDialog.addEventListener('click', (event) => {
      if (event.target === storyDialog) closeStoryDialog();
    });
  }
  if (storyCloseButton) {
    storyCloseButton.addEventListener('click', closeStoryDialog);
  }

  /* ---------- Video chapter highlighting ---------- */
  const chapterPanels = $$('.chapter-panel[data-video]');
  const chapterVideoIds = Array.from(new Set(chapterPanels.map((panel) => panel.dataset.video)));
  const activeChapterByVideo = new Map();

  const updateChapters = (video) => {
    if (!video) return;
    const chapters = chapterPanels.filter((panel) => panel.dataset.video === video.id);
    if (!chapters.length) return;

    const targetTime = video.currentTime + 0.05;
    let active = null;
    chapters.forEach((chapter) => {
      const start = Number(chapter.dataset.time);
      if (Number.isFinite(start) && start <= targetTime) active = chapter;
    });
    if (!active) active = chapters[0];
    if (activeChapterByVideo.get(video.id) === active) return;

    chapters.forEach((chapter) => {
      chapter.classList.toggle('is-active', chapter === active);
    });
    activeChapterByVideo.set(video.id, active);
  };

  chapterPanels.forEach((panel) => {
    panel.addEventListener('click', () => {
      const video = document.getElementById(panel.dataset.video);
      if (!video) return;
      const time = Number(panel.dataset.time);
      if (Number.isFinite(time)) {
        try {
          video.currentTime = time;
        } catch (_) {
          return;
        }
      }
      try {
        const playResult = video.play();
        if (playResult && typeof playResult.catch === 'function') {
          playResult.catch((error) => {
            if (error && error.name === 'AbortError') return;
          });
        }
      } catch (error) {
        if (error && error.name === 'AbortError') return;
      }
    });
  });

  chapterVideoIds.forEach((id) => {
    const video = document.getElementById(id);
    if (!video) return;
    video.addEventListener('timeupdate', () => updateChapters(video));
    video.addEventListener('loadedmetadata', () => updateChapters(video));
    updateChapters(video);
  });

  /* ---------- Accessible tabs ---------- */
  $$('.tab-shell[data-group]').forEach((shell) => {
    const tabs = $$('.tab[role="tab"], .tab', shell);
    const panels = $$('.tab-panel', shell);
    if (!tabs.length) return;

    const activateTab = (nextTab, focusTab = false) => {
      const panelId = nextTab.getAttribute('aria-controls');
      tabs.forEach((tab) => {
        const selected = tab === nextTab;
        tab.setAttribute('aria-selected', String(selected));
        tab.tabIndex = selected ? 0 : -1;
        tab.classList.toggle('is-active', selected);
      });
      panels.forEach((panel) => {
        const selected = panel.id === panelId;
        panel.hidden = !selected;
        panel.classList.toggle('is-active', selected);
      });
      if (focusTab) nextTab.focus();
    };

    let initialTab = tabs.find((tab) => tab.getAttribute('aria-selected') === 'true') ||
      tabs.find((tab) => tab.classList.contains('is-active')) || tabs[0];
    activateTab(initialTab);

    tabs.forEach((tab, index) => {
      tab.addEventListener('click', () => activateTab(tab));
      tab.addEventListener('keydown', (event) => {
        let nextIndex = null;
        if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
        if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
        if (event.key === 'Home') nextIndex = 0;
        if (event.key === 'End') nextIndex = tabs.length - 1;
        if (nextIndex === null) return;
        event.preventDefault();
        activateTab(tabs[nextIndex], true);
      });
    });
  });

  /* ---------- Workflow simulator ---------- */
  const deviceDot = $('#deviceDot');
  const resetButton = $('#reset');
  const deviceSay = $('#deviceSay');
  const btnCheckin = $('#btnCheckin');
  const btnSos = $('#btnSos');
  const btnOffline = $('#btnOffline');
  const simLink = $('#simLink');
  const simLinkStatus = $('#simLinkStatus');
  const phoneBadge = $('#phoneBadge');
  const simState = $('#state');
  const actions = $('#actions');
  const miniSteps = $('#miniSteps');
  const workflowSteps = miniSteps ? $$('li[data-step]', miniSteps) : $$('.mini-steps li[data-step]');

  let mode = 'online';
  let pending = false;
  let workflowStage = 0;
  let pulseTimer = null;

  const setWorkflowSteps = (doneThrough = -1, nowStep = -1) => {
    workflowSteps.forEach((item, index) => {
      const value = Number.isFinite(Number(item.dataset.step)) ? Number(item.dataset.step) : index;
      item.classList.toggle('is-done', value <= doneThrough);
      item.classList.toggle('is-now', value === nowStep);
    });
  };

  const clearWorkflowSteps = () => setWorkflowSteps(-1, -1);

  const setSimulatorActions = (items) => {
    if (!actions) return;
    actions.innerHTML = '';
    items.forEach(({ action, label }) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'sim-action';
      button.dataset.action = action;
      button.textContent = label;
      actions.appendChild(button);
    });
  };

  const updateNetworkUI = () => {
    const offline = mode === 'offline';
    if (btnOffline) {
      btnOffline.setAttribute('aria-pressed', String(offline));
      btnOffline.textContent = offline ? '恢复网络' : '模拟断网';
    }
    if (simLinkStatus) simLinkStatus.textContent = offline ? '离线' : '在线';
    if (simLink) simLink.classList.toggle('is-offline', offline);
    if (deviceDot) deviceDot.classList.toggle('is-offline', offline);
  };

  const pulseSimLink = () => {
    if (!simLink) return;
    if (pulseTimer) clearTimeout(pulseTimer);
    simLink.classList.remove('is-pulse');
    void simLink.offsetWidth;
    simLink.classList.add('is-pulse');
    pulseTimer = setTimeout(() => {
      if (simLink) simLink.classList.remove('is-pulse');
      pulseTimer = null;
    }, 700);
  };

  if (simLink) {
    simLink.addEventListener('animationend', () => {
      simLink.classList.remove('is-pulse');
      if (pulseTimer) {
        clearTimeout(pulseTimer);
        pulseTimer = null;
      }
    });
  }

  const resetSimulator = () => {
    mode = 'online';
    pending = false;
    workflowStage = 0;
    if (pulseTimer) {
      clearTimeout(pulseTimer);
      pulseTimer = null;
    }
    if (simLink) simLink.classList.remove('is-pulse');

    clearWorkflowSteps();
    setSimulatorActions([]);
    updateNetworkUI();

    if (phoneBadge) phoneBadge.textContent = '待机';
    if (deviceSay) deviceSay.textContent = '设备待机中。按红键求助，或按绿键回应本次问候。';
    if (simState) simState.textContent = '等待事件。这里只做流程演示，不会真的发送微信或拨打电话。';
  };

  const showAlertHandoff = (restored) => {
    pending = false;
    workflowStage = 0;
    if (phoneBadge) phoneBadge.textContent = '新求助';
    if (deviceSay) {
      deviceSay.textContent = restored
        ? '网络已恢复，离线期间暂存的求助已自动补发，现场语音呼救可用。'
        : '现场语音呼救并已通过微信提醒家人。';
    }
    if (simState) {
      simState.textContent = restored
        ? '暂存的求助已自动补发并送达，家人端已收到提醒，至少需要有人接手。'
        : '家人端已收到求助提醒，但至少需要有人接手，流程尚未结束。';
    }
    setWorkflowSteps(-1, 0);
    setSimulatorActions([
      { action: 'ack', label: '我已收到' },
      { action: 'no-answer', label: '模拟无人接手' }
    ]);
    pulseSimLink();
  };

  const handleSimulatorAction = (action) => {
    if (action === 'ack') {
      workflowStage = 1;
      if (phoneBadge) phoneBadge.textContent = '处理中';
      if (simState) simState.textContent = '你已接手本次求助。请选择下一步：正在联系老人，或前往 / 请人帮忙。';
      setWorkflowSteps(0, 1);
      setSimulatorActions([
        { action: 'contact', label: '正在联系老人' },
        { action: 'go', label: '前往或请人帮忙' }
      ]);
      return;
    }

    if (action === 'no-answer') {
      if (phoneBadge) phoneBadge.textContent = '待接手';
      if (simState) {
        simState.textContent = '当前仅演示：备用联系人独立推送仍待实测，不能视为已升级或已验证。家人端仍需有人接手。';
      }
      return;
    }

    if (action === 'contact' || action === 'go') {
      workflowStage = 2;
      if (phoneBadge) phoneBadge.textContent = '处理中';
      if (simState) {
        simState.textContent = action === 'contact'
          ? '你正在联系老人，请记录本次行动。'
          : '你正在前往或安排他人帮忙，请记录本次行动。';
      }
      setWorkflowSteps(1, 2);
      setSimulatorActions([{ action: 'record', label: '记录行动' }]);
      return;
    }

    if (action === 'record') {
      workflowStage = 3;
      if (phoneBadge) phoneBadge.textContent = '处理中';
      if (simState) simState.textContent = '行动的处置记录已写入。请确认结果后结束本次事件。';
      setWorkflowSteps(2, 3);
      setSimulatorActions([{ action: 'finish', label: '确认结果并结束' }]);
      return;
    }

    if (action === 'finish') {
      workflowStage = 4;
      if (phoneBadge) phoneBadge.textContent = '已结束';
      if (deviceSay) deviceSay.textContent = '流程演示结束，可点击重置重新开始。';
      if (simState) simState.textContent = '事件已确认并正式关闭。本轮流程演示结束。';
      setWorkflowSteps(3, -1);
      setSimulatorActions([]);
    }
  };

  if (actions) {
    actions.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-action]');
      if (!button || !actions.contains(button)) return;
      handleSimulatorAction(button.dataset.action);
    });
  }

  if (btnSos) {
    btnSos.addEventListener('click', () => {
      if (mode === 'offline') {
        pending = true;
        workflowStage = 0;
        if (phoneBadge) phoneBadge.textContent = '待补发';
        if (deviceSay) deviceSay.textContent = '设备已离线：现场语音呼救仍可用，求助已在本机暂存。';
        if (simState) {
          simState.textContent = '设备当前离线：求助已在本机缓存，恢复网络后会自动补发；尚未通过微信通知家人。';
        }
        clearWorkflowSteps();
        setSimulatorActions([]);
        return;
      }
      showAlertHandoff(false);
    });
  }

  if (btnCheckin) {
    btnCheckin.addEventListener('click', () => {
      if (mode === 'offline') {
        workflowStage = 0;
        if (phoneBadge) phoneBadge.textContent = '待补发';
        if (deviceSay) deviceSay.textContent = '本次问候的回应已在本机记录，尚未发送给家人。';
        if (simState) simState.textContent = '本次回应已记录，恢复网络后补发。';
        clearWorkflowSteps();
        setSimulatorActions([]);
        return;
      }

      workflowStage = 0;
      if (phoneBadge) phoneBadge.textContent = '已回应';
      if (deviceSay) deviceSay.textContent = '本次问候已回应，无需提醒家人。';
      if (simState) simState.textContent = '本次问候已回应，无需进入家人处理流程。';
      clearWorkflowSteps();
      setSimulatorActions([]);
    });
  }

  if (btnOffline) {
    btnOffline.addEventListener('click', () => {
      if (mode === 'online') {
        mode = 'offline';
        updateNetworkUI();
        return;
      }

      mode = 'online';
      updateNetworkUI();
      if (pending) showAlertHandoff(true);
    });
  }

  if (resetButton) resetButton.addEventListener('click', resetSimulator);
  resetSimulator();

  /* ---------- Header, scroll progress and current navigation item ---------- */
  const siteHeader = $('.site-header');
  const scrollProgress = $('#scrollProgress');
  const sectionIds = ['home', 'experience', 'real-demo', 'demo', 'family', 'workflow', 'technology', 'boundary'];
  const sections = sectionIds.map((id) => document.getElementById(id)).filter(Boolean);
  const navigationLinks = $$('.site-nav a[href^="#"]');
  let scrollTicking = false;

  const updateScrollUI = () => {
    const scrollTop = window.scrollY || document.documentElement.scrollTop || 0;
    if (siteHeader) siteHeader.classList.toggle('is-scrolled', scrollTop > 24);

    if (scrollProgress) {
      const scrollable = Math.max(document.documentElement.scrollHeight - window.innerHeight, 1);
      const percent = Math.min(scrollTop / scrollable, 1) * 100;
      scrollProgress.style.width = `${percent}%`;
    }

    let currentId = '';
    const viewportBottom = scrollTop + window.innerHeight;
    const atBottom = viewportBottom >= document.documentElement.scrollHeight - 2;
    if (atBottom && sectionIds.length) {
      currentId = sectionIds[sectionIds.length - 1];
    } else {
      const probe = scrollTop + Math.min(150, window.innerHeight * 0.22);
      sections.forEach((section) => {
        if (section.offsetTop <= probe) currentId = section.id;
      });
    }

    navigationLinks.forEach((link) => {
      const target = (link.getAttribute('href') || '').slice(1);
      const active = target === currentId;
      link.classList.toggle('is-current', active);
      if (active) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
  };

  const requestScrollUpdate = () => {
    if (scrollTicking) return;
    scrollTicking = true;
    window.requestAnimationFrame(() => {
      updateScrollUI();
      scrollTicking = false;
    });
  };

  window.addEventListener('scroll', requestScrollUpdate, { passive: true });
  window.addEventListener('resize', requestScrollUpdate);
  updateScrollUI();

  /* ---------- Reveal on scroll ---------- */
  const revealTargets = $$([
    '.section-head',
    '.key-grid',
    '.video-shell',
    '.chapter-list',
    '.field-notes',
    '.loop-steps',
    '.sim-board',
    '.tech-board',
    '.metrics',
    '.boundary-grid'
  ].join(','));

  const prefersReducedMotion = typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  if (prefersReducedMotion || !('IntersectionObserver' in window)) {
    revealTargets.forEach((element) => element.classList.add('is-visible'));
  } else {
    const revealObserver = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add('is-visible');
        observer.unobserve(entry.target);
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -8% 0px' });

    revealTargets.forEach((element) => {
      const rect = element.getBoundingClientRect();
      if (rect.top < window.innerHeight * 0.92 && rect.bottom > 0) {
        element.classList.add('is-visible');
      } else {
        revealObserver.observe(element);
      }
    });
  }
})();
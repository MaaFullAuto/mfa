(() => {
  'use strict';

  const { el, clear, icon, toast, validateFields } = window.PlannerUI;
  const { call, subscribeLogs } = window.PlannerRpc;

  const NAV_ITEMS = [
    { id: 'overview', label: '控制台', icon: 'dashboard', hint: '实时执行树 · 定时排期 · 账号控制与基建复核' },
    { id: 'planning', label: '日程编排', icon: 'calendar', hint: '安排每日时间、账号和任务顺序' },
    { id: 'accounts', label: '账号配置', icon: 'users', hint: '账号档案 · 森空岛认证 · 账号级策略覆盖' },
    { id: 'logs', label: '日志', icon: 'terminal', hint: '实时日志 · 活跃告警' },
    { id: 'settings', label: '设置', icon: 'gear', hint: '全局策略 · 系统配置' },
  ];

  const appState = {
    view: 'overview',
    theme: 'dark',
    sseStatus: 'connecting',
    loading: false,
    status: null,
    summary: null,
    emulators: [],
    emulatorsLoaded: false,
    readErrors: {},
    readAt: {},
    alerts: [],
    runsData: { runs: [], recent: [], pending_audits: [], hooks: [] },
    upcomingSchedules: [],
    nextRevision: null,
    sklandCheckin: null,
    arkgachaStatus: null,
    endgachaStatus: null,
    dailyStatus: {},
    orundum: {},
    logs: [],
    logsHasMore: false,
    logsOldestCursor: null,
    logsNextAfter: null,
    logsExpandedOlder: false,
    logsTailDetached: false,
    logsLoadingMore: false,
    logsRequestEpoch: 0,
    logChannel: '',
    logLevel: '',
    logQuery: '',
    openDetails: {},
    kvModes: {},
    schedulesDraft: null,
    schedulesDraftRev: null,
    schedulesRenames: {},
    schedulesDirty: false,
    selectedAccount: null,
    accountTab: 'profile',
    accountDraft: null,
    accountDraftRev: null,
    accountOrigName: null,
    accountCopyFrom: null,
    accountCreating: false,
    accountSavedAuthPath: null,
    accountStagedAuthToken: null,
    accountDirty: false,
    settingsTab: 'policy',
    settingsDrafts: {},
    get settingsDirty() {
      return Boolean(this.settingsDrafts.policy || this.settingsDrafts.system);
    },
    startup: null,
    integrations: null,
    render: () => {},
    refreshAll: async () => {},
    loadLogs: async () => {},
  };

  const MAX_RETAINED_LOGS = 2000;
  const MAX_LOG_CATCHUP_PAGES = 10;

  let shell = null;
  let lastOverviewFingerprint = null;
  let lastLogsFingerprint = null;
  let lastRenderedView = null;
  let refreshSeq = 0;
  let refreshQueued = null;
  let refreshWaiters = [];
  let logsCatchupInFlight = false;

  function applyTheme(theme) {
    appState.theme = theme === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', appState.theme);
    try {
      window.localStorage.setItem('maa-fullauto-theme', appState.theme);
    } catch (_) {}
  }

  function initTheme() {
    try {
      const saved =
        window.localStorage.getItem('maa-fullauto-theme') ||
        window.localStorage.getItem('maa-planner-theme');
      if (saved === 'light' || saved === 'dark') {
        applyTheme(saved);
        return;
      }
    } catch (_) {}
    applyTheme('dark');
  }

  function viewRoute(view = appState.view) {
    return view === 'settings' && appState.settingsTab === 'system' ? 'settings/system' : view;
  }

  function syncViewFromHash() {
    // The former combined page opened on the logs tab.
    if (location.hash === '#system') history.replaceState(null, '', '#logs');
    const route = location.hash.slice(1) || 'overview';
    if (route === 'settings/system' || route === 'settings') {
      appState.settingsTab = route === 'settings/system' ? 'system' : 'policy';
      appState.view = 'settings';
    } else if (NAV_ITEMS.some((n) => n.id === route)) {
      appState.view = route;
    }
  }

  async function safeCall(method, params, fallback) {
    try {
      return await call(method, params);
    } catch (_) {
      return fallback;
    }
  }

  function isEditingInContent() {
    if (!shell || !shell.contentWrap) return false;
    const active = document.activeElement;
    if (!active || !shell.contentWrap.contains(active)) return false;
    return ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName);
  }

  function overviewFingerprint() {
    return JSON.stringify({
      status: appState.status
        ? {
            pid: appState.status.pid,
            draining: appState.status.draining,
            config_valid: appState.status.config_valid,
            core_error: appState.status.core_error,
            emulator_startup_pending: appState.status.emulator_startup_pending,
            revision: appState.status.revision,
            active_runs: appState.status.active_runs,
          }
        : null,
      emulators: appState.emulators,
      errors: appState.readErrors,
      revision: appState.summary?.revision,
      configError: appState.configError,
      reservations: appState.runsData.runs?.map((run) => run.scheduled_at > Date.now() / 1000),
      alerts: appState.alerts,
      runsData: appState.runsData,
      upcomingSchedules: appState.upcomingSchedules,
      nextRevision: appState.nextRevision,
      sklandCheckin: appState.sklandCheckin,
      arkgachaStatus: appState.arkgachaStatus,
      endgachaStatus: appState.endgachaStatus,
      dailyStatus: appState.dailyStatus,
      orundum: appState.orundum,
      profiles: ((appState.summary && appState.summary.profiles) || []).map((p) => ({
        name: p.name,
        enabled: p.enabled,
        lastResult: p.lastResult,
        lastLogin: p.lastLogin,
      })),
    });
  }

  function logsFingerprint() {
    const first = appState.logs && appState.logs[0];
    const last = appState.logs && appState.logs[appState.logs.length - 1];
    return JSON.stringify({
      len: (appState.logs || []).length,
      first: first ? first.sequence : null,
      last: last ? last.sequence : null,
      hasMore: appState.logsHasMore,
      tailDetached: appState.logsTailDetached,
      channel: appState.logChannel,
      level: appState.logLevel,
      query: appState.logQuery,
    });
  }

  function mountShell() {
    const mount = document.getElementById('app');
    if (!mount) return null;
    clear(mount);

    const navButtons = {};
    const navBadges = {};
    const sseDot = el('span', { class: 'dot err' });
    const sseLabel = el('span', { text: '正在重连事件流…' });
    const themeBtn = el('button', {
      class: 'btn sm flex-1',
      type: 'button',
      onClick: () => {
        applyTheme(appState.theme === 'dark' ? 'light' : 'dark');
        syncShell();
      },
    });
    const topbarTitle = el('h1', { class: 'page-title', text: '' });
    const topbarHint = el('span', { class: 'page-hint', text: '' });
    const contentWrap = el('div', { class: 'content' });

    const sidebar = el(
      'aside',
      { class: 'sidebar' },
      el(
        'div',
        { class: 'brand' },
        el('img', { class: 'brand-icon', src: 'icon.png', alt: 'MAA Full Auto', width: '38', height: '38' }),
        el(
          'div',
          null,
          el('div', { class: 'brand-title', text: 'MAA Full Auto' }),
          el('div', { class: 'brand-sub', text: '战术调度控制台' }),
        ),
      ),
      el(
        'nav',
        { class: 'nav' },
        NAV_ITEMS.map((item) => {
          const badge = el('span', { class: 'nav-badge hidden', text: '' });
          const btn = el(
            'button',
            {
              type: 'button',
              class: 'nav-item',
              onClick: () => {
                if (appState.view !== item.id && validateFields(shell.contentWrap)) {
                  window.location.hash = viewRoute(item.id);
                }
              },
            },
            icon(item.icon, 16),
            el('span', { text: item.label }),
            badge,
          );
          navButtons[item.id] = btn;
          navBadges[item.id] = badge;
          return btn;
        }),
      ),
      el(
        'div',
        { class: 'sidebar-foot' },
        el('div', { class: 'daemon-pill' }, sseDot, sseLabel),
        el(
          'div',
          { class: 'sidebar-tools' },
          themeBtn,
          el(
            'button',
            {
              class: 'btn sm flex-1',
              type: 'button',
              onClick: () => appState.refreshAll({ manual: true }),
            },
            icon('refresh', 14),
            '刷新',
          ),
        ),
      ),
    );

    const main = el(
      'main',
      { class: 'main' },
      el(
        'header',
        { class: 'topbar' },
        el(
          'div',
          { class: 'topbar-left' },
          topbarTitle,
          topbarHint,
        ),
        el(
          'div',
          { class: 'topbar-right' },
          el(
            'button',
            {
              class: 'btn primary sm',
              type: 'button',
              onClick: () => window.PlannerViewsDispatch.openDispatchDrawer(appState, {}),
            },
            icon('bolt', 14),
            '快速调度',
          ),
          el(
            'button',
            { class: 'btn sm', type: 'button', onClick: () => appState.refreshAll({ manual: true }) },
            icon('refresh', 14),
            '同步',
          ),
        ),
      ),
      contentWrap,
    );

    mount.appendChild(sidebar);
    mount.appendChild(main);
    return { navButtons, navBadges, sseDot, sseLabel, themeBtn, topbarTitle, topbarHint, contentWrap };
  }

  function syncShell() {
    if (!shell) return;
    const activeNav = NAV_ITEMS.find((n) => n.id === appState.view) || NAV_ITEMS[0];
    const activeRunsCount =
      (appState.runsData && appState.runsData.runs && appState.runsData.runs.length) ||
      (appState.status && appState.status.active_runs && appState.status.active_runs.length) ||
      0;
    const alertsCount = (appState.alerts || []).filter((a) => a.active !== false).length;

    NAV_ITEMS.forEach((item) => {
      const btn = shell.navButtons[item.id];
      const badge = shell.navBadges[item.id];
      btn.className = `nav-item ${appState.view === item.id ? 'active' : ''}`;
      if (appState.view === item.id) btn.setAttribute('aria-current', 'page');
      else btn.removeAttribute('aria-current');
      if (item.id === 'overview' && activeRunsCount > 0) {
        badge.className = 'nav-badge';
        badge.textContent = String(activeRunsCount);
      } else if (item.id === 'logs' && alertsCount > 0) {
        badge.className = 'nav-badge alert';
        badge.textContent = String(alertsCount);
      } else {
        badge.className = 'nav-badge hidden';
        badge.textContent = '';
      }
    });

    shell.sseDot.className = `dot ${appState.sseStatus === 'live' ? 'ok' : 'err'}`;
    shell.sseLabel.textContent =
      appState.sseStatus === 'live' ? '实时事件已连接' : '正在重连事件流…';

    clear(shell.themeBtn);
    shell.themeBtn.appendChild(icon(appState.theme === 'dark' ? 'sun' : 'moon', 14));
    shell.themeBtn.appendChild(document.createTextNode(appState.theme === 'dark' ? '浅色' : '深色'));

    shell.topbarTitle.textContent = activeNav.label;
    shell.topbarHint.textContent = activeNav.hint;
  }

  async function refreshEmulators() {
    const emulators = await safeCall('emulator.list', {}, null);
    if (Array.isArray(emulators)) {
      appState.emulators = emulators;
      appState.emulatorsLoaded = true;
    }
  }

  function ensureViewData() {
    if (appState.view === 'overview') {
      if (appState.summary) appState.refreshAll({ background: true });
    } else if (appState.view === 'accounts') {
      if (!appState.emulatorsLoaded) refreshEmulators();
    } else if (appState.view === 'logs') {
      appState.loadLogs(false, { reset: !appState.logs.length });
    } else if (viewRoute() === 'settings/system') {
      loadSystemExtras();
    }
  }

  function renderContent() {
    if (!shell) return;
    const sameView = lastRenderedView === viewRoute();
    const prevScrollY = sameView ? window.scrollY : 0;
    const prevLogScroll =
      sameView &&
      appState.view === 'logs' &&
      window.PlannerViewsSystem &&
      typeof window.PlannerViewsSystem.captureLogScroll === 'function'
        ? window.PlannerViewsSystem.captureLogScroll(document.querySelector('.log-console'))
        : null;
    let viewNode;
    if (appState.view === 'planning') {
      viewNode = window.PlannerViewsPlanning.renderPlanning(appState);
    } else if (appState.view === 'accounts') {
      viewNode = window.PlannerViewsAccounts.renderAccounts(appState);
    } else if (appState.view === 'logs') {
      viewNode = window.PlannerViewsSystem.renderLogs(appState);
      lastLogsFingerprint = logsFingerprint();
    } else if (appState.view === 'settings') {
      viewNode = window.PlannerViewsSystem.renderSettings(appState);
    } else {
      viewNode = window.PlannerViewsDashboard.renderDashboard(appState);
      lastOverviewFingerprint = overviewFingerprint();
    }
    clear(shell.contentWrap);
    shell.contentWrap.appendChild(viewNode);
    lastRenderedView = viewRoute();
    if (
      prevLogScroll &&
      appState.view === 'logs' &&
      appState.logs.length > 0 &&
      window.PlannerViewsSystem &&
      typeof window.PlannerViewsSystem.restoreLogScroll === 'function'
    ) {
      window.PlannerViewsSystem.restoreLogScroll(
        shell.contentWrap.querySelector('.log-console'),
        prevLogScroll,
      );
    }
    window.scrollTo(0, prevScrollY);
  }

  appState.render = () => {
    if (!shell) shell = mountShell();
    syncShell();
    renderContent();
  };

  appState.loadLogs = async (loadMore = false, opts = {}) => {
    const background = Boolean(opts && opts.background);
    const reset = Boolean(opts && opts.reset);
    if (!loadMore && !reset && appState.logsTailDetached) {
      return;
    }
    const isCatchup = !loadMore && !reset && appState.logsNextAfter != null;
    if (loadMore) {
      if (appState.logsLoadingMore || !appState.logsOldestCursor) return;
      // Invalidate any in-flight live catch-up request so it cannot splice newer entries
      // and shift the pagination window while older history is loading.
      appState.logsRequestEpoch += 1;
      appState.logsLoadingMore = true;
      if (
        appState.view === 'logs' &&
        window.PlannerViewsSystem &&
        typeof window.PlannerViewsSystem.patchLogStream === 'function'
      ) {
        window.PlannerViewsSystem.patchLogStream(appState);
      }
    } else if (reset) {
      appState.logsRequestEpoch += 1;
      appState.logsExpandedOlder = false;
      appState.logsTailDetached = false;
      appState.logsNextAfter = null;
    } else if (isCatchup) {
      if (logsCatchupInFlight || appState.logsLoadingMore || appState.logsTailDetached) return;
      logsCatchupInFlight = true;
    }
    const reqEpoch = appState.logsRequestEpoch;
    const reqChannel = appState.logChannel || '';
    try {
      if (loadMore) {
        const params = { order: 'newest', limit: 120, before: appState.logsOldestCursor };
        if (reqChannel) params.channel = reqChannel;
        const res = await call('logs.list', params);
        if (reqEpoch !== appState.logsRequestEpoch || reqChannel !== (appState.logChannel || '')) {
          return;
        }
        const entries = (res && res.entries) || [];
        const resHasMore = Boolean(res && (res.hasMore ?? res.has_more));
        const resNextBefore = (res && (res.nextBefore || res.next_before)) || null;
        const seen = new Set(
          appState.logs.filter((e) => e && e.sequence != null).map((e) => e.sequence),
        );
        const appended = entries.filter((e) => !e || e.sequence == null || !seen.has(e.sequence));
        const combined = [...appState.logs, ...appended];
        if (combined.length > MAX_RETAINED_LOGS) {
          appState.logs = combined.slice(combined.length - MAX_RETAINED_LOGS);
          appState.logsTailDetached = true;
        } else {
          appState.logs = combined;
        }
        appState.logsHasMore = Boolean(resHasMore && resNextBefore);
        appState.logsOldestCursor = resNextBefore;
        appState.logsExpandedOlder = true;
      } else if (isCatchup) {
        let cursor = appState.logsNextAfter;
        const fetched = [];
        let pageHasMore = false;
        for (let page = 0; page < MAX_LOG_CATCHUP_PAGES; page += 1) {
          const params = { order: 'oldest', after: cursor, limit: 200 };
          if (reqChannel) params.channel = reqChannel;
          const res = await call('logs.list', params);
          if (reqEpoch !== appState.logsRequestEpoch || reqChannel !== (appState.logChannel || '')) {
            return;
          }
          const batch = (res && res.entries) || [];
          if (batch.length > 0) fetched.push(...batch);
          const nextAfter = res && (res.nextAfter ?? res.next_after);
          pageHasMore = Boolean(res && (res.hasMore ?? res.has_more));
          if (nextAfter != null && nextAfter > cursor) {
            cursor = nextAfter;
          } else {
            break;
          }
          if (!pageHasMore || batch.length === 0) break;
        }
        if (pageHasMore) {
          // Gap exceeded our incremental catch-up budget; jump cleanly to the newest page.
          const params = { order: 'newest', limit: 200 };
          if (reqChannel) params.channel = reqChannel;
          const res = await call('logs.list', params);
          if (reqEpoch !== appState.logsRequestEpoch || reqChannel !== (appState.logChannel || '')) {
            return;
          }
          const entries = (res && res.entries) || [];
          appState.logs = entries.slice(0, MAX_RETAINED_LOGS);
          appState.logsHasMore = Boolean(res && (res.hasMore ?? res.has_more));
          appState.logsOldestCursor = (res && (res.nextBefore || res.next_before)) || null;
          const resNextAfter = res && (res.nextAfter ?? res.next_after);
          appState.logsNextAfter = resNextAfter != null ? resNextAfter : cursor;
          appState.logsExpandedOlder = false;
          appState.logsTailDetached = false;
        } else {
          if (fetched.length > 0) {
            const newestFirst = [...fetched].reverse();
            const newSeqs = new Set(
              newestFirst.filter((e) => e && e.sequence != null).map((e) => e.sequence),
            );
            const older = appState.logs.filter(
              (e) => !e || e.sequence == null || !newSeqs.has(e.sequence),
            );
            let merged = [...newestFirst, ...older];
            if (merged.length > MAX_RETAINED_LOGS) {
              merged = merged.slice(0, MAX_RETAINED_LOGS);
              const tail = merged[merged.length - 1];
              if (tail && tail.timestamp && tail.sequence != null) {
                appState.logsOldestCursor = { timestamp: tail.timestamp, sequence: tail.sequence };
                appState.logsHasMore = true;
              }
            }
            appState.logs = merged;
          }
          appState.logsNextAfter = cursor;
        }
      } else {
        const params = { order: 'newest', limit: 120 };
        if (reqChannel) params.channel = reqChannel;
        const res = await call('logs.list', params);
        if (reqEpoch !== appState.logsRequestEpoch || reqChannel !== (appState.logChannel || '')) {
          return;
        }
        const entries = (res && res.entries) || [];
        const resHasMore = Boolean(res && (res.hasMore ?? res.has_more));
        const resNextBefore = (res && (res.nextBefore || res.next_before)) || null;
        const resNextAfter = res && (res.nextAfter ?? res.next_after);
        appState.logs = entries.slice(0, MAX_RETAINED_LOGS);
        appState.logsHasMore = Boolean(resHasMore && resNextBefore);
        appState.logsOldestCursor = resNextBefore;
        appState.logsNextAfter = resNextAfter != null ? resNextAfter : null;
        appState.logsTailDetached = false;
      }
      const fp = logsFingerprint();
      if (background && fp === lastLogsFingerprint) return;
      lastLogsFingerprint = fp;
      if (loadMore) appState.logsLoadingMore = false;
      if (appState.view !== 'logs') return;
      if (
        window.PlannerViewsSystem &&
        typeof window.PlannerViewsSystem.patchLogStream === 'function' &&
        window.PlannerViewsSystem.patchLogStream(appState, { resetScroll: reset })
      ) {
        syncShell();
        return;
      }
      if (!background || !isEditingInContent()) {
        appState.render();
      }
    } catch (err) {
      if (!background) toast(`加载日志失败：${err.message}`, 'err');
    } finally {
      if (isCatchup) logsCatchupInFlight = false;
      if (loadMore && appState.logsLoadingMore) {
        appState.logsLoadingMore = false;
        if (
          appState.view === 'logs' &&
          window.PlannerViewsSystem &&
          typeof window.PlannerViewsSystem.patchLogStream === 'function'
        ) {
          window.PlannerViewsSystem.patchLogStream(appState);
        }
      }
    }
  };

  async function loadSystemExtras() {
    const [startup, integrations] = await Promise.all([
      safeCall('startup.get', {}, { enabled: false, writable: false }),
      call('integrations.get', {}).catch((err) => ({ error: err.message })),
    ]);
    if (viewRoute() !== 'settings/system') return;
    appState.startup = startup;
    appState.integrations = integrations;
    window.PlannerViewsSystem.patchSystemExtras(appState);
  }

  appState.refreshAll = async (opts = {}) => {
    const background = Boolean(opts && opts.background);
    const manual = Boolean(opts && opts.manual);
    if (appState.loading) {
      if (background && !manual) return;
      refreshQueued = refreshQueued
        ? {
            background: refreshQueued.background && background,
            manual: refreshQueued.manual || manual,
          }
        : { background, manual };
      return new Promise((resolve) => {
        refreshWaiters.push(resolve);
      });
    }
    const seq = ++refreshSeq;
    appState.loading = true;
    try {
      let configError = null;
      const tracked = async (method, params, previous) => {
        try {
          const result = await call(method, params);
          appState.readAt[method] = Math.floor(Date.now() / 1000);
          delete appState.readErrors[method];
          return result;
        } catch (err) {
          appState.readErrors[method] = err.message;
          return previous;
        }
      };
      const fetchEmulators =
        manual ||
        !appState.emulatorsLoaded ||
        (!background && appState.view === 'accounts');
      const [status, summary, emulators, alerts, runsRes, nextRes, ckRes, agRes, egRes] = await Promise.all([
        call('daemon.status', {}).catch((err) => {
          appState.status = null;
          if (appState.view === 'overview') renderContent();
          throw err;
        }),
        call('config.summary', {}).catch((err) => {
          configError = err.message;
          return null;
        }),
        fetchEmulators ? tracked('emulator.list', {}, null) : Promise.resolve(undefined),
        tracked('alert.list', { active_only: true }, appState.alerts),
        tracked('runs.list', {}, appState.runsData),
        tracked('daily.next', {}, { upcoming: appState.upcomingSchedules, revision: appState.nextRevision }),
        safeCall('skland.checkin.status', {}, null),
        safeCall('arkgacha.upload.status', {}, null),
        safeCall('endgacha.upload.status', {}, null),
      ]);
      if (seq !== refreshSeq) return;
      const hadSummary = Boolean(appState.summary);
      appState.status = status;
      appState.configError = configError || status.config_error || null;
      if (summary) appState.summary = summary;
      if (Array.isArray(emulators)) {
        appState.emulators = emulators;
        appState.emulatorsLoaded = true;
      }
      appState.alerts = Array.isArray(alerts) ? alerts : [];
      appState.runsData = runsRes || { runs: [], recent: [], pending_audits: [], hooks: [] };
      appState.upcomingSchedules = (nextRes && nextRes.upcoming) || [];
      appState.nextRevision =
        (nextRes && nextRes.revision) ||
        (summary && summary.revision) ||
        (status && status.revision) ||
        null;
      appState.sklandCheckin = ckRes;
      appState.arkgachaStatus = agRes;
      appState.endgachaStatus = egRes;

      const shouldFetchDailyStatus = manual || !hadSummary || appState.view === 'overview';
      if (summary && shouldFetchDailyStatus) {
        const profiles = summary.profiles || [];
        const nextDailyStatus = {};
        const nextOrundum = {};
        await Promise.all(
          profiles.map(async (p) => {
            try {
              const ds = await call('daily.status', { profile: p.name });
              nextDailyStatus[p.name] = ds;
              nextOrundum[p.name] = {
                expert: Boolean(ds && ds.expert),
                intent: (ds && ds.orundum_intent) || null,
                current_mode: (ds && ds.infrast_mode) || null,
              };
            } catch (_) {
              nextDailyStatus[p.name] = { occurrences: [], statusUnknown: true };
              nextOrundum[p.name] = {
                expert: false,
                intent: null,
                current_mode: null,
                statusUnknown: true,
              };
            }
          }),
        );
        if (seq !== refreshSeq) return;
        appState.dailyStatus = nextDailyStatus;
        appState.orundum = nextOrundum;
      }

      if (appState.view === 'logs') {
        // Alert changes are independent of the log cursor and log filters.
        window.PlannerViewsSystem.patchActiveAlerts(appState);
        await appState.loadLogs(false, { background });
      }
      if (viewRoute() === 'settings/system') {
        window.PlannerViewsSystem.patchAppUpdateStatus(appState);
        if (!background) loadSystemExtras();
      }

      syncShell();

      if (background && hadSummary) {
        if (appState.view === 'overview') {
          const fp = overviewFingerprint();
          if (fp !== lastOverviewFingerprint && !isEditingInContent()) {
            renderContent();
          }
        }
      } else if ((manual || !hadSummary || !isEditingInContent()) && validateFields(shell.contentWrap, { silent: !manual })) {
        renderContent();
      }
    } catch (err) {
      if (!background) toast(`同步守护进程失败：${err.message}`, 'err');
    } finally {
      appState.loading = false;
      const queued = refreshQueued;
      const waiters = refreshWaiters;
      refreshQueued = null;
      refreshWaiters = [];
      if (queued) {
        appState.refreshAll(queued).finally(() => {
          waiters.forEach((resolve) => resolve());
        });
      } else {
        waiters.forEach((resolve) => resolve());
      }
    }
  };

  function boot() {
    initTheme();
    syncViewFromHash();
    window.addEventListener('hashchange', () => {
      if (!validateFields(shell.contentWrap)) {
        history.replaceState(null, '', '#' + viewRoute());
        return;
      }
      syncViewFromHash();
      appState.render();
      ensureViewData();
    });
    window.addEventListener('keydown', (ev) => {
      if (
        !ev.defaultPrevented &&
        !document.body.classList.contains('overlay-open') &&
        ev.key === 'r' &&
        !ev.ctrlKey &&
        !ev.metaKey &&
        !ev.altKey &&
        !['INPUT', 'TEXTAREA', 'SELECT'].includes((document.activeElement && document.activeElement.tagName) || '')
      ) {
        appState.refreshAll({ manual: true });
      }
    });

    window.addEventListener('beforeunload', (ev) => {
      if (
        appState.accountDirty || appState.settingsDirty || appState.schedulesDirty ||
        Object.keys(appState.integrationDrafts || {}).length ||
        document.querySelector('.drawer[data-dirty]') ||
        !validateFields(shell.contentWrap, { silent: true })
      ) {
        ev.preventDefault();
        ev.returnValue = true;
      }
    });

    let debounceTimer = null;
    subscribeLogs(
      () => {
        if (debounceTimer) window.clearTimeout(debounceTimer);
        debounceTimer = window.setTimeout(() => {
          if (appState.view === 'logs') {
            appState.loadLogs(false, { background: true });
            safeCall('daemon.status', {}, null).then((st) => {
              if (st) {
                appState.status = st;
                syncShell();
              }
            });
          } else {
            appState.refreshAll({ background: true });
          }
        }, 1200);
      },
      (st) => {
        appState.sseStatus = st;
        syncShell();
      },
    );

    appState.render();
    appState.refreshAll();
    window.setInterval(() => {
      if (!document.hidden) appState.refreshAll({ background: true });
    }, 15000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

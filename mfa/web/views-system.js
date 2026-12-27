(() => {
  'use strict';

  const { el, icon, toast, showSaveError, withBusyButton, policyEditor } = window.PlannerUI;
  const { deepClone, fmtTime, formatAlert, settingsPatch } = window.PlannerSchema;
  const { call } = window.PlannerRpc;

  function logChannelLabel(channel) {
    return !channel || channel === 'daemon' ? '后台' : String(channel).replace(/^profile:/, '');
  }

  function renderLogEntriesNode(appState) {
    const curLevel = appState.logLevel || '';
    const curQuery = (appState.logQuery || '').trim().toLowerCase();
    const loaded = appState.logs || [];
    const entries = loaded.filter((entry) => {
      if (curLevel) {
        const lvl = String(entry.level || '').toLowerCase();
        if (curLevel === 'warn' ? lvl !== 'warn' && lvl !== 'warning' : lvl !== curLevel) {
          return false;
        }
      }
      if (curQuery) {
        const hay = `${entry.channel || ''} ${logChannelLabel(entry.channel)} ${entry.stage || ''} ${entry.message || ''}`.toLowerCase();
        if (!hay.includes(curQuery)) return false;
      }
      return true;
    });
    const host = el('div', { class: 'log-stream-host' });
    const filtered = Boolean(curLevel || curQuery);
    const range = appState.logsHasMore ? '可加载更早日志扩大筛选范围。' : '';
    host.appendChild(el('div', {
      class: 'card-sub mt-8',
      text: filtered
        ? `仅筛选当前已加载的 ${loaded.length} 条日志，匹配 ${entries.length} 条。${range}`
        : `已加载 ${loaded.length} 条日志。级别与关键词仅筛选已加载内容。`,
    }));
    if (appState.logsTailDetached) {
      host.appendChild(
        el(
          'div',
          { class: 'kv-row mt-8' },
          el('span', { class: 'card-sub', text: '正在浏览历史日志（已暂停实时日志自动追加）' }),
          el(
            'button',
            {
              class: 'btn xs primary',
              type: 'button',
              onClick: () => appState.loadLogs(false, { reset: true }),
            },
            '回到最新',
          ),
        ),
      );
    }
    host.appendChild(
      entries.length === 0
        ? el('div', { class: 'empty', text: filtered ? '已加载的日志中没有匹配项' : '暂无日志' })
        : el(
            'div',
            { class: 'log-console' },
            entries.map((entry) =>
              el(
                'div',
                {
                  class: 'log-line',
                  dataset: entry.sequence != null ? { seq: entry.sequence } : undefined,
                },
                el('span', { class: 'log-time', text: fmtTime(entry.timestamp) }),
                el('span', { class: `log-lvl ${String(entry.level || 'info').toLowerCase()}`, text: entry.level || 'info' }),
                el('span', { class: 'log-ch', text: logChannelLabel(entry.channel) }),
                el('span', { class: 'log-msg' },
                  entry.stage ? el('span', { class: 'card-sub', text: `[${entry.stage}] ` }) : null,
                  entry.message || '',
                ),
              ),
            ),
          ),
    );
    if (appState.logsHasMore || appState.logsTailDetached) {
      host.appendChild(
        el(
          'div',
          { class: 'center-bar' },
          appState.logsHasMore
            ? el(
                'button',
                {
                  class: 'btn sm',
                  type: 'button',
                  disabled: Boolean(appState.logsLoadingMore),
                  onClick: () => appState.loadLogs(true),
                },
                appState.logsLoadingMore ? '正在加载更早日志…' : '加载更早日志',
              )
            : null,
          appState.logsTailDetached
            ? el(
                'button',
                {
                  class: 'btn sm primary',
                  type: 'button',
                  onClick: () => appState.loadLogs(false, { reset: true }),
                },
                '回到最新',
              )
            : null,
        ),
      );
    }
    return host;
  }

  function captureLogScroll(consoleEl) {
    if (!consoleEl) return null;
    const scrollTop = consoleEl.scrollTop;
    if (scrollTop <= 0) return { scrollTop: 0, anchorSeq: null, anchorOffset: 0 };
    const boxTop = consoleEl.getBoundingClientRect().top;
    const lines = consoleEl.querySelectorAll('.log-line[data-seq]');
    for (const line of lines) {
      const rect = line.getBoundingClientRect();
      if (rect.bottom > boxTop + 1) {
        return {
          scrollTop,
          anchorSeq: line.getAttribute('data-seq'),
          anchorOffset: rect.top - boxTop,
        };
      }
    }
    return { scrollTop, anchorSeq: null, anchorOffset: 0 };
  }

  function restoreLogScroll(consoleEl, snapshot) {
    if (!consoleEl || !snapshot || snapshot.scrollTop <= 0) return;
    if (snapshot.anchorSeq) {
      const anchor = consoleEl.querySelector(`.log-line[data-seq="${snapshot.anchorSeq}"]`);
      if (anchor) {
        const boxTop = consoleEl.getBoundingClientRect().top;
        const rect = anchor.getBoundingClientRect();
        consoleEl.scrollTop = Math.max(
          0,
          consoleEl.scrollTop + (rect.top - boxTop) - snapshot.anchorOffset,
        );
        return;
      }
    }
    consoleEl.scrollTop = snapshot.scrollTop;
  }

  function patchLogStream(appState, opts = {}) {
    const existing = document.querySelector('.log-stream-host');
    if (!existing || !existing.parentNode) return false;
    const resetScroll = Boolean(opts && opts.resetScroll);
    const prevConsole = existing.querySelector('.log-console');
    const scrollSnapshot = resetScroll ? null : captureLogScroll(prevConsole);
    const prevWinY = window.scrollY;
    const next = renderLogEntriesNode(appState);
    existing.parentNode.replaceChild(next, existing);
    const nextConsole = next.querySelector('.log-console');
    if (!resetScroll) {
      restoreLogScroll(nextConsole, scrollSnapshot);
      if (prevWinY > 0 && window.scrollY !== prevWinY) {
        window.scrollTo(0, prevWinY);
      }
    }
    return true;
  }

  function renderActiveAlerts(appState) {
    const activeAlerts = (appState.alerts || []).filter((a) => a.active !== false);
    if (!activeAlerts.length && !appState.configError) return el('div', { class: 'active-alerts hidden' });
    return el(
      'div',
      { class: 'active-alerts card' },
      el(
        'div',
        { class: 'card-head' },
        el('h3', {
          class: 'card-title',
          text: `活跃告警 (${activeAlerts.length + (appState.configError ? 1 : 0)})`,
        }),
      ),
      el(
        'div',
        { class: 'alert-list-panel mt-8' },
        appState.configError
          ? el('div', { class: 'alert-item-row' }, el('span', { text: `配置文件异常：${appState.configError}` }))
          : null,
        activeAlerts.map((a) =>
          el(
            'div',
            { class: 'alert-item-row' },
            el('span', { text: formatAlert(a) }),
            a.changed_at || a.first_seen_at
              ? el('span', {
                  class: 'card-sub mono nowrap',
                  text: fmtTime(a.changed_at || a.first_seen_at),
                })
              : null,
          ),
        ),
      ),
    );
  }

  function patchActiveAlerts(appState) {
    const existing = document.querySelector('.active-alerts');
    if (existing) existing.replaceWith(renderActiveAlerts(appState));
  }

  const APP_UPDATE_PHASE_LABELS = {
    disabled: '自动检查已关闭',
    idle: '已是最新版本',
    checking: '正在检查更新',
    available: '发现新正式版，可下载覆盖更新',
    failed: '检查更新失败',
  };

  function renderAppUpdateMetaNode(appState) {
    const status = appState.status || {};
    const upd = status.app_update || {};
    const curVer = upd.current_version || status.app_version || '—';
    const availVer = upd.available_version
      ? `v${upd.available_version}`
      : upd.phase === 'checking'
        ? '检查中…'
        : upd.phase === 'failed' || Boolean(upd.last_error)
          ? '检查失败'
          : upd.last_checked_at
            ? '已是最新'
            : '尚未检查';
    let phaseText = APP_UPDATE_PHASE_LABELS[upd.phase] || (upd.last_checked_at ? '已检查' : '尚未检查');
    if (upd.phase === 'idle' && !upd.last_checked_at) phaseText = '尚未检查';
    const detail = upd.last_error || '';
    const rows = [
      ['当前版本', `v${curVer}`],
      ['最新正式版', availVer],
      ['检查状态', phaseText],
      ['上次检查', upd.last_checked_at ? fmtTime(upd.last_checked_at) : '尚未检查'],
    ];
    if (detail) rows.push(['说明', detail]);
    return el(
      'div',
      { class: 'kv-list', 'data-app-update-meta': '1' },
      rows.map(([k, v]) =>
        el(
          'div',
          { class: 'kv-row' },
          el('span', { class: 'kv-k', text: k }),
          el('span', { class: 'kv-v mono', text: v }),
        ),
      ),
    );
  }

  function patchAppUpdateStatus(appState) {
    const old = document.querySelector('[data-app-update-meta="1"]');
    if (!old || !old.parentNode) return false;
    old.replaceWith(renderAppUpdateMetaNode(appState));
    const link = document.querySelector('[data-app-update-release-link="1"]');
    if (link) {
      const upd = (appState.status && appState.status.app_update) || {};
      link.href = upd.release_url || 'https://github.com/MaaFullAuto/mfa/releases';
    }
    return true;
  }

  function renderLogs(appState) {
    const root = el('div', { class: 'list' });
    const profiles = appState.summary?.profiles || [];
    root.appendChild(renderActiveAlerts(appState));

    const channels = [
      { id: '', label: '全部频道' },
      { id: 'daemon', label: '后台' },
      ...profiles.map((p) => ({ id: `profile:${p.name}`, label: p.name })),
    ];
    const curChannel = appState.logChannel || '';
    const curLevel = appState.logLevel || '';
    const curQuery = appState.logQuery || '';

    const toolbar = el(
      'div',
      { class: 'card' },
      el(
        'div',
        { class: 'card-head' },
        el(
          'div',
          { class: 'chips' },
          channels.map((ch) =>
            el(
              'button',
              {
                type: 'button',
                class: `btn xs ${curChannel === ch.id ? 'primary' : ''}`,
                onClick: () => {
                  appState.logChannel = ch.id;
                  appState.logs = [];
                  appState.logsHasMore = false;
                  appState.logsOldestCursor = null;
                  appState.logsNextAfter = null;
                  appState.logsExpandedOlder = false;
                  appState.logsTailDetached = false;
                  appState.render();
                  appState.loadLogs(false, { reset: true });
                },
              },
              ch.label,
            ),
          ),
        ),
        el(
          'div',
          { class: 'log-filters' },
          el(
            'select',
            {
              class: 'select',
              'aria-label': '筛选日志级别',
              onChange: (ev) => {
                appState.logLevel = ev.target.value;
                patchLogStream(appState, { resetScroll: true });
              },
            },
            el('option', { value: '', selected: curLevel === '', text: '全部级别' }),
            el('option', { value: 'info', selected: curLevel === 'info', text: 'INFO' }),
            el('option', { value: 'warn', selected: curLevel === 'warn', text: 'WARN' }),
            el('option', { value: 'error', selected: curLevel === 'error', text: 'ERROR' }),
          ),
          el('input', {
            class: 'input',
            type: 'search',
            'aria-label': '筛选已加载的日志',
            placeholder: '搜索账号、阶段或内容',
            value: curQuery,
            onInput: (ev) => {
              appState.logQuery = ev.target.value;
              patchLogStream(appState, { resetScroll: true });
            },
          }),
          el(
            'button',
            { class: 'btn sm', type: 'button', onClick: () => appState.loadLogs(false, { reset: true }) },
            icon('refresh', 13),
            '刷新',
          ),
        ),
      ),
      renderLogEntriesNode(appState),
    );
    root.appendChild(toolbar);
    return root;
  }

  function editArea(appState, key) {
    return el('div', {
      class: 'list',
      dataset: { saving: key },
      inert: appState[key],
      'aria-busy': appState[key],
    });
  }

  function systemIndex(root) {
    const sections = {
      devices: '设备配置', runtime: '运行参数', update: '主程序更新', retention: '数据保留',
      advanced: '高级运行配置', startup: '登录自启动', notifications: '通知渠道',
    };
    return el('select', {
      class: 'select settings-index',
      'aria-label': '快速定位系统配置',
      onChange: ({ target }) => {
        const section = root.querySelector('[data-section="' + target.value + '"]');
        target.value = '';
        section?.focus({ preventScroll: true });
        section?.scrollIntoView({ block: 'start' });
      },
    },
    el('option', { value: '', text: '快速定位', disabled: true, selected: true }),
    Object.entries(sections).map(([value, text]) => el('option', { value, text })));
  }

  function syncDraftMarkers(root, appState) {
    for (const button of root.querySelectorAll('.settings-head .tab')) {
      const id = button.dataset.tab;
      const dirty = Boolean(appState.settingsDrafts[id]) ||
        (id === 'system' && Object.keys(appState.integrationDrafts || {}).length > 0);
      button.classList.toggle('has-draft', dirty);
      if (dirty) button.title = button.textContent + '有未保存的改动';
      else button.removeAttribute('title');
    }
  }

  function renderSettings(appState) {
    const { summary, settingsDrafts: drafts, settingsTab: tab } = appState;
    const system = tab === 'system';
    const labels = { policy: '全局策略', system: '系统配置' };
    const root = el('div', { class: 'list settings-page' });
    const tabs = el('div', { class: 'tabs' }, Object.entries(labels).map(([id, label]) =>
      el('button', {
        class: 'tab' + (tab === id ? ' active' : ''),
        dataset: { tab: id },
        type: 'button',
        'aria-pressed': String(tab === id),
        onClick: () => {
          if (tab !== id && window.PlannerUI.validateFields(root)) {
            location.hash = id === 'system' ? 'settings/system' : 'settings';
          }
        },
      }, label),
    ));
    root.appendChild(el('div', { class: 'settings-head' }, tabs, system && summary ? systemIndex(root) : null));
    syncDraftMarkers(root, appState);
    if (summary) {
      const settings = editArea(appState, 'settingsSaving');
      root.appendChild(settings);
      const draft = drafts[tab] || createSettingsDraft(summary, system);
      const cfg = draft.values;
      const markDirty = () => {
        drafts[tab] = draft;
        dirtyBar.classList.remove('hidden');
        syncDraftMarkers(root, appState);
      };
      const discard = () => {
        delete drafts[tab];
        appState.render();
      };
      const saveSettings = () => window.PlannerUI.withEditorLock(appState, 'settingsSaving', settings, async () => {
        const patch = deepClone(settingsPatch(draft.baseline, cfg));
        if (system && !cleanSystemPatch(patch)) return;
        if (!Object.keys(patch).length) return discard();
        try {
          const updated = await call('settings.save', {
            expected_revision: draft.revision,
            settings: patch,
          });
          delete drafts[tab];
          // Only our own save of the other, disjoint section can advance a draft.
          for (const pending of Object.values(drafts)) {
            if (pending.revision === draft.revision) pending.revision = updated.revision;
          }
          appState.summary = updated;
          toast(labels[tab] + '已保存', 'ok');
          if (appState.view === 'settings') appState.render();
          await appState.refreshAll({ background: true });
        } catch (err) {
          showSaveError(err);
        }
      });
      const saveButton = el('button', { class: 'btn primary', type: 'button' }, '保存' + labels[tab]);
      saveButton.addEventListener('click', withBusyButton(saveButton, saveSettings));
      const dirtyBar = el('div', { class: 'dirty-bar' + (drafts[tab] ? '' : ' hidden') },
        el('span', { text: labels[tab] + '有未保存的改动' }),
        el('div', { class: 'btn-group' },
          el('button', { class: 'btn', type: 'button', onClick: discard }, '放弃改动'),
          saveButton,
        ),
      );
      if (system) {
        renderSystemFields(settings, appState, cfg, markDirty);
      } else {
        settings.appendChild(
          el(
            'div',
            { class: 'card' },
            el(
              'div',
              { class: 'card-head' },
              el('h3', { class: 'card-title', text: '全局默认策略' }),
              el('span', { class: 'card-sub', text: '所有账号默认使用以下策略。账号覆盖和临时任务的本次设置优先。' }),
            ),
            policyEditor({
              target: cfg,
              defaults: summary.policyDefaults || {},
              scope: 'global',
              openState: appState.openDetails,
              kvModes: appState.kvModes,
              onChange: markDirty,
            }),
          ),
        );
      }
      settings.appendChild(dirtyBar);
    } else {
      root.appendChild(el('div', { class: 'empty', text: appState.configError || '正在读取配置…' }));
    }
    if (system) root.appendChild(renderSystemExtras(appState));
    return root;
  }

  function createSettingsDraft(summary, system) {
    const cfg = deepClone(summary.settings?.configuration || {});
    if (system) {
      if (!Array.isArray(cfg.devices)) {
        cfg.devices = deepClone((summary.settings && summary.settings.devices) || []);
      }
      if (!cfg.advanced || typeof cfg.advanced !== 'object') cfg.advanced = {};
      if (!cfg.retention || typeof cfg.retention !== 'object') {
        cfg.retention = { enabled: true, log_days: 7, success_days: 3, diagnostics_days: 7 };
      }
      if (typeof cfg.retention.enabled !== 'boolean') {
        cfg.retention.enabled = true;
      }
      if (!cfg.app_update || typeof cfg.app_update !== 'object') {
        cfg.app_update = { enabled: true };
      }
      if (typeof cfg.app_update.enabled !== 'boolean') {
        cfg.app_update.enabled = true;
      }
    }
    return { revision: summary.revision, baseline: deepClone(cfg), values: cfg };
  }

  function cleanSystemPatch(cleaned) {
    if (cleaned.devices) {
      const cleanedDevices = [];
      for (const dev of cleaned.devices) {
        const name = (dev && dev.name ? String(dev.name) : '').trim();
        if (!name) {
          toast('存在未填写设备名的设备项，请填写或删除后再保存', 'err');
          return false;
        }
        const entry = { type: (dev && dev.type) || 'mumu', name };
        const instance = (dev && dev.instance ? String(dev.instance) : '').trim();
        const path = (dev && dev.path ? String(dev.path) : '').trim();
        const adb = (dev && dev.adb ? String(dev.adb) : '').trim();
        if (dev.mode) entry.mode = dev.mode;
        if (instance) entry.instance = instance;
        if (path) entry.path = path;
        if (adb) entry.adb = adb;
        cleanedDevices.push(entry);
      }
      cleaned.devices = cleanedDevices;
    }
    if (cleaned.advanced) {
      for (const k of ['resource_directory', 'adb']) {
        if (!cleaned.advanced[k]) delete cleaned.advanced[k];
      }
      if (Object.keys(cleaned.advanced).length === 0) cleaned.advanced = null;
    }
    return true;
  }

  function renderSystemFields(settings, appState, cfg, markDirty) {
    const integerInput = (target, key, fallback, min, max) =>
      el('input', {
        class: 'input mono',
        type: 'number',
        min,
        max,
        required: true,
        step: 1,
        value: target[key] ?? fallback,
        onInput: ({ target: input }) => {
          if (input.validity.valid) target[key] = input.valueAsNumber;
          markDirty();
        },
      });

    const scanMumuBtn = el('button', { class: 'btn sm', type: 'button' }, icon('refresh', 13), '扫描本机 MuMu 实例');
    scanMumuBtn.addEventListener(
      'click',
      withBusyButton(scanMumuBtn, async () => {
        try {
          if (!window.PlannerUI.validateFields(settings)) return;
          const discovered = await call('emulator.list', {});
          if (!settings.isConnected || appState.settingsSaving || !window.PlannerUI.validateFields(settings)) return;
          const list = Array.isArray(discovered) ? discovered : [];
          if (list.length === 0) {
            toast('未在本机扫描到 MuMu 实例', 'warn');
            return;
          }
          const normPath = (p) => {
            const cleaned = String(p || '')
              .trim()
              .replace(/^\\\\\?\\/, '')
              .replace(/\//g, '\\')
              .replace(/\\+$/, '');
            if (!cleaned) return '';
            const parts = [];
            for (const seg of cleaned.split('\\')) {
              if (!seg || seg === '.') continue;
              if (seg === '..' && parts.length > 1) {
                parts.pop();
              } else {
                parts.push(seg);
              }
            }
            return parts.join('\\').toLowerCase();
          };
          const existingNames = new Set(
            cfg.devices.map((d) => String(d.name || '').trim().toLowerCase()).filter(Boolean),
          );
          const existingTargets = new Set(
            cfg.devices
              .map((d) => {
                const instName = String(d.instance || d.name || '')
                  .trim()
                  .toLowerCase();
                const root = normPath(d.path);
                return instName ? `${root}|${instName}` : '';
              })
              .filter(Boolean),
          );
          let added = 0;
          for (const inst of list) {
            const name = String(inst.name || '').trim();
            if (!name) continue;
            const root = inst.transport && inst.transport.root ? String(inst.transport.root) : '';
            const targetKey = `${normPath(root)}|${name.toLowerCase()}`;
            const defaultKey = `|${name.toLowerCase()}`;
            if (
              existingNames.has(name.toLowerCase()) ||
              existingTargets.has(targetKey) ||
              existingTargets.has(defaultKey)
            ) {
              continue;
            }
            existingNames.add(name.toLowerCase());
            existingTargets.add(targetKey);
            const entry = { type: 'mumu', name, instance: name };
            if (root) {
              entry.path = root;
            }
            cfg.devices.push(entry);
            added += 1;
          }
          if (added > 0) {
            markDirty();
            toast(`已导入 ${added} 个 MuMu 实例，请点击保存生效`, 'ok');
            appState.render();
          } else {
            toast(`扫描到的 ${list.length} 个 MuMu 实例均已在设备列表中`, 'ok');
          }
        } catch (err) {
          toast(`扫描本机 MuMu 实例失败：${err.message}`, 'err');
        }
      }),
    );

    settings.appendChild(
      el(
        'div',
        { class: 'card', dataset: { section: 'devices' }, tabIndex: -1 },
        el(
          'div',
          { class: 'card-head' },
          el('h3', { class: 'card-title', text: '设备配置（[[devices]]）' }),
          el(
            'div',
            { class: 'btn-group' },
            scanMumuBtn,
            el(
              'button',
              {
                class: 'btn primary sm',
                type: 'button',
                onClick: () => {
                  if (!window.PlannerUI.validateFields(settings)) return;
                  cfg.devices.push({ type: 'mumu', name: '', instance: '', path: '', adb: '' });
                  markDirty();
                  appState.render();
                },
              },
              icon('plus', 13),
              '新增设备',
            ),
          ),
        ),
        el('div', {
          class: 'card-sub',
          text: '所有账号绑定的设备必须在此显式声明。设备名全局唯一（忽略大小写），账号在「账号配置」中直接下拉选择。',
        }),
        el('label', { class: 'toggle mt-8' },
          el('input', {
            type: 'checkbox',
            checked: Boolean(cfg.close_manager),
            onChange: ({ target }) => {
              cfg.close_manager = target.checked;
              markDirty();
            },
          }),
          el('span', { text: '启动模拟器后退出 MuMu 多开管理器（适用于全部设备，保留游戏实例）' }),
        ),
        el('div', { class: 'divider' }),
        cfg.devices.length === 0
          ? el('div', {
              class: 'empty',
              text: '尚未声明任何设备。可点击「扫描本机 MuMu 实例」一键导入，或点击「新增设备」手动添加。',
            })
          : el(
              'div',
              { class: 'list' },
              cfg.devices.map((dev, idx) =>
                el(
                  'div',
                  { class: 'card' },
                  el(
                    'div',
                    { class: 'card-head' },
                    el(
                      'div',
                      { class: 'btn-group' },
                      el('span', { class: 'badge accent mono', text: dev.type || 'mumu' }),
                      el('strong', {
                        class: 'mono',
                        text: (dev.name || '').trim() || `未命名设备 #${idx + 1}`,
                      }),
                    ),
                    el(
                      'button',
                      {
                        class: 'btn danger xs',
                        type: 'button',
                        onClick: () => {
                          if (!window.PlannerUI.validateFields(settings)) return;
                          cfg.devices.splice(idx, 1);
                          markDirty();
                          appState.render();
                        },
                      },
                      '删除',
                    ),
                  ),
                  el(
                    'div',
                    { class: 'form-grid mt-8' },
                    el(
                      'div',
                      { class: 'field' },
                      el('label', { class: 'field-label', text: '设备名（name，必填）' }),
                      el('input', {
                        class: 'input mono',
                        value: dev.name || '',
                        placeholder: '例如 mumu-main',
                        onInput: (ev) => {
                          dev.name = ev.target.value;
                          markDirty();
                        },
                      }),
                    ),
                    el(
                      'div',
                      { class: 'field' },
                      el('label', { class: 'field-label', text: '运行模式' }),
                      el('select', {
                        class: 'select',
                        'aria-label': `${dev.name || '新设备'} 的运行模式`,
                        onChange: ({ target }) => {
                          dev.mode = target.value;
                          markDirty();
                        },
                      },
                      el('option', { value: 'resident', selected: dev.mode !== 'on_demand', text: '常驻（默认）' }),
                      el('option', { value: 'on_demand', selected: dev.mode === 'on_demand', text: '按需启停' })),
                      el('span', { class: 'field-help', text: '常驻模式随后台启动。按需启停会在日程前 5 分钟预热，任务结束空闲 5 分钟后关闭实例，包括你手动打开的实例。共用设备的账号共享此设置。' }),
                    ),
                    el(
                      'div',
                      { class: 'field' },
                      el('label', { class: 'field-label', text: 'MuMu 实例名（instance，可选）' }),
                      el('input', {
                        class: 'input mono',
                        value: dev.instance || '',
                        placeholder: '留空则与设备名相同',
                        onInput: (ev) => {
                          dev.instance = ev.target.value;
                          markDirty();
                        },
                      }),
                    ),
                    el(
                      'div',
                      { class: 'field' },
                      el('label', { class: 'field-label', text: 'MuMu 安装根目录（path，可选）' }),
                      el('input', {
                        class: 'input mono',
                        value: dev.path || '',
                        placeholder: '留空自动发现',
                        onInput: (ev) => {
                          dev.path = ev.target.value;
                          markDirty();
                        },
                      }),
                    ),
                    el(
                      'div',
                      { class: 'field' },
                      el('label', { class: 'field-label', text: '专属 ADB 路径（adb，可选）' }),
                      el('input', {
                        class: 'input mono',
                        value: dev.adb || '',
                        placeholder: '留空使用全局或 MuMu 自带 ADB',
                        onInput: (ev) => {
                          dev.adb = ev.target.value;
                          markDirty();
                        },
                      }),
                    ),
                  ),
                ),
              ),
            ),
      ),
    );

    settings.appendChild(
      el(
        'div',
        { class: 'card', dataset: { section: 'runtime' }, tabIndex: -1 },
        el('h3', { class: 'card-title', text: '基础路径与运行参数' }),
        el('div', { class: 'divider' }),
        el(
          'div',
          { class: 'form-grid' },
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '每日 APK 自动更新时间（上海时间 HH:MM）' }),
            el('input', {
              class: 'input mono',
              type: 'time',
              step: 60,
              required: true,
              value: cfg.maintenance_time ?? '11:00',
              onInput: ({ target: input }) => {
                if (input.validity.valid) cfg.maintenance_time = input.value.slice(0, 5);
                markDirty();
              },
            }),
          ),
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '整轮执行超时（秒）' }),
            integerInput(cfg, 'execution_timeout', 0, 0, 86400),
            el('span', { class: 'field-help', text: '填写 0–86400 的整数。0 关闭整轮限时，基建和无进展超时仍生效。' }),
          ),
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '触控模式（touch_mode）' }),
            el(
              'select',
              {
                class: 'select',
                onChange: (ev) => {
                  cfg.touch_mode = ev.target.value;
                  markDirty();
                },
              },
              ['MiniTouch', 'MaaTouch', 'ADB'].map((mode) =>
                el('option', { value: mode, selected: (cfg.touch_mode || 'MiniTouch').toLowerCase() === mode.toLowerCase() }, mode),
              ),
            ),
          ),
        ),
        el('div', { class: 'divider' }),
        el(
          'div',
          { class: 'chips' },
          el(
            'label',
            { class: 'toggle' },
            el('input', {
              type: 'checkbox',
              checked: Boolean(cfg.maintenance),
              onChange: (ev) => {
                cfg.maintenance = ev.target.checked;
                markDirty();
              },
            }),
            el('span', { text: '每日游戏客户端 APK 自动更新' }),
          ),
        ),
      ),
    );

    const updStatus = (appState.status && appState.status.app_update) || {};
    const releaseUrl = updStatus.release_url || 'https://github.com/MaaFullAuto/mfa/releases';
    const checkUpdateBtn = el(
      'button',
      {
        class: 'btn sm',
        type: 'button',
        onClick: async () => {
          checkUpdateBtn.disabled = true;
          try {
            await call('app.update.check', {});
            toast('已触发正式版更新检查', 'ok');
            await appState.refreshAll({ background: true });
          } catch (err) {
            toast(`检查更新失败：${err.message}`, 'err');
          } finally {
            checkUpdateBtn.disabled = false;
          }
        },
      },
      icon('refresh', 13),
      '检查更新',
    );
    settings.appendChild(
      el(
        'div',
        { class: 'card', dataset: { section: 'update' }, tabIndex: -1 },
        el(
          'div',
          { class: 'card-head' },
          el('h3', { class: 'card-title', text: 'MAA Full Auto 更新（[app_update]）' }),
          el('span', {
            class: 'card-sub',
            text: '定期检查正式版并提示更新；升级时请先安全退出后台，下载压缩包解压覆盖安装目录（保留 data/ 目录）',
          }),
        ),
        renderAppUpdateMetaNode(appState),
        el('div', { class: 'divider' }),
        el(
          'div',
          { class: 'btn-group' },
          el(
            'label',
            { class: 'toggle' },
            el('input', {
              type: 'checkbox',
              checked: cfg.app_update.enabled !== false,
              onChange: (ev) => {
                cfg.app_update.enabled = ev.target.checked;
                markDirty();
              },
            }),
            el('span', { text: '自动检查正式版更新（app_update.enabled）' }),
          ),
          checkUpdateBtn,
          el(
            'a',
            {
              class: 'btn sm',
              href: releaseUrl,
              target: '_blank',
              rel: 'noopener noreferrer',
              'data-app-update-release-link': '1',
              text: '前往 Releases 下载',
            },
          ),
        ),
      ),
    );

    // Retention policy ([retention])
    settings.appendChild(
      el(
        'div',
        { class: 'card', dataset: { section: 'retention' }, tabIndex: -1 },
        el(
          'div',
          { class: 'card-head' },
          el('h3', { class: 'card-title', text: '数据保留与自动清理（[retention]）' }),
          el('span', {
            class: 'card-sub',
            text: '控制日志、成功现场（runs/）与失败现场（diagnostics/）的保留期',
          }),
        ),
        el(
          'div',
          { class: 'btn-group mb-10' },
          el(
            'label',
            { class: 'toggle' },
            el('input', {
              type: 'checkbox',
              checked: cfg.retention.enabled !== false,
              onChange: (ev) => {
                cfg.retention.enabled = ev.target.checked;
                markDirty();
              },
            }),
            el('span', { text: '启用数据保留自动清理（retention.enabled）' }),
          ),
        ),
        el(
          'div',
          { class: 'form-grid' },
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '运行日志与事件保留天数（log_days）' }),
            integerInput(cfg.retention, 'log_days', 7, 1, 3650),
          ),
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '成功执行现场保留天数（success_days）' }),
            integerInput(cfg.retention, 'success_days', 3, 0, 3650),
            el('span', { class: 'field-help', text: '归档至 runs/，到期自动删除；填 0 表示关闭' }),
          ),
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '失败与中断现场保留天数（diagnostics_days）' }),
            integerInput(cfg.retention, 'diagnostics_days', 7, 0, 3650),
            el('span', { class: 'field-help', text: '归档至 diagnostics/，到期自动删除；填 0 表示关闭' }),
          ),
        ),
      ),
    );

    settings.appendChild(
      el(
        'div',
        { class: 'card', dataset: { section: 'advanced' }, tabIndex: -1 },
        el(
          'div',
          { class: 'card-head' },
          el('h3', { class: 'card-title', text: '高级运行配置（[advanced]）' }),
          el('span', { class: 'card-sub', text: '覆盖资源目录或指定 ADB 路径' }),
        ),
        el(
          'div',
          { class: 'form-grid' },
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '自定义资源目录（可选，留空走官方热更）' }),
            el('input', {
              class: 'input mono',
              value: cfg.advanced.resource_directory || '',
              onInput: (ev) => {
                cfg.advanced.resource_directory = ev.target.value.trim();
                markDirty();
              },
            }),
          ),
          el(
            'div',
            { class: 'field' },
            el('label', { class: 'field-label', text: '自定义 ADB 路径（可选）' }),
            el('input', {
              class: 'input mono',
              value: cfg.advanced.adb || '',
              onInput: (ev) => {
                cfg.advanced.adb = ev.target.value.trim();
                markDirty();
              },
            }),
          ),
        ),
      ),
    );
  }

  function patchSystemExtras(appState) {
    const host = document.querySelector('.system-extras');
    if (!host) return;
    host.replaceWith(renderSystemExtras(appState));
    syncDraftMarkers(document, appState);
  }

  function renderSystemExtras(appState) {
    const root = el('div', { class: 'list system-extras' });
    root.appendChild(el('div', { class: 'section-bar' },
      el('h2', { class: 'section-title', text: '自启动与通知' }),
      el('span', { class: 'card-sub', text: '自启动开关立即生效。通知渠道分别保存。' }),
    ));
    const startup = appState.startup;
    const saveToggle = (key, save) => async ({ target }) => {
      if (appState[key]) return;
      appState[key] = true;
      target.disabled = true;
      try {
        await save(target.checked);
      } catch (err) {
        toast(err.message, 'err');
      } finally {
        appState[key] = false;
        patchSystemExtras(appState);
      }
    };

    root.appendChild(
      el(
        'div',
        { class: 'card', dataset: { section: 'startup' }, tabIndex: -1 },
        el('div', { class: 'card-head' }, el('h3', { class: 'card-title', text: '登录自启动（当前用户 HKCU Run）' })),
        startup
          ? el(
              'div',
              { class: 'kv-row' },
              el(
                'div',
                null,
                el('div', { text: '在当前 Windows 用户登录桌面后自动启动 MAA Full Auto 守护进程' }),
                el('div', { class: 'card-sub', text: '无需管理员权限或 Windows 服务托管；删除程序目录前请先在此关闭自启动以清理注册表项。' }),
              ),
              el(
                'label',
                { class: 'toggle' },
                el('input', {
                  type: 'checkbox',
                  checked: Boolean(startup.enabled),
                  disabled: startup.writable === false || appState.startupSaving,
                  onChange: saveToggle('startupSaving', async (enabled) => {
                    appState.startup = await call('startup.set', { enabled });
                    toast(appState.startup.enabled ? '已开启登录自启动' : '已关闭登录自启动', 'ok');
                  }),
                }),
                el('span', {
                  text:
                    startup.writable === false
                      ? `${startup.enabled ? '已开启' : '未开启'}（当前环境不可修改）`
                      : startup.enabled
                        ? '已开启'
                        : '未开启',
                }),
              ),
            )
          : el('div', { class: 'card-sub', text: '加载自启动状态中…' }),
      ),
    );

    root.appendChild(renderNotificationChannels(appState));
    return root;
  }

  function renderNotificationChannels(appState) {
    const channels = editArea(appState, 'integrationsSaving');
    channels.dataset.section = 'notifications';
    channels.tabIndex = -1;
    const settings = appState.integrations;
    if (!settings || settings.error) {
      channels.appendChild(el('div', { class: 'card', text: settings?.error || '正在加载通知配置…' }));
      return channels;
    }

    const drafts = appState.integrationDrafts || (appState.integrationDrafts = {});
    const sc = drafts.serverchan || {
      revision: settings.revision,
      enabled: Boolean(settings.serverchan?.enabled),
      masks: settings.serverchan?.send_keys || [],
      remove: new Set(),
      add: '',
    };
    const we = drafts.wecom || {
      revision: settings.revision,
      enabled: Boolean(settings.wecom?.enabled),
      bots: (settings.wecom?.bots || []).map((bot) => ({
        botId: bot.bot_id, secret: '', hasSecret: bot.has_secret, users: bot.users.join(', '),
      })),
    };
    const distinct = (value) => [...new Set(value.split(/[\s,，]+/).filter(Boolean))];
    const serverChanEdit = () => ({
      enabled: sc.enabled,
      add_send_keys: distinct(sc.add),
      remove_send_keys: [...sc.remove],
    });
    const weComEdit = () => ({
      enabled: we.enabled,
      bots: we.bots.map((bot) => {
        const edit = { bot_id: bot.botId.trim(), users: distinct(bot.users) };
        if (bot.secret.trim()) edit.secret = bot.secret.trim();
        return edit;
      }),
    });

    function card(kind, label, draft, buildEdit, fields) {
      const discard = el('button', {
        class: 'btn sm' + (drafts[kind] ? '' : ' hidden'),
        type: 'button',
        onClick: () => {
          delete drafts[kind];
          patchSystemExtras(appState);
        },
      }, '放弃修改');
      const dirty = () => {
        drafts[kind] = draft;
        discard.classList.remove('hidden');
        syncDraftMarkers(document, appState);
      };
      const save = () => window.PlannerUI.withEditorLock(appState, 'integrationsSaving', channels, async () => {
        const revision = draft.revision;
        try {
          const res = await call('integrations.save', {
            expected_revision: revision, [kind]: buildEdit(),
          });
          delete drafts[kind];
          // The two channels share a revision, but each card saves only its own fields.
          for (const pending of Object.values(drafts)) {
            if (pending.revision === revision) pending.revision = res.revision;
          }
          appState.integrations = res;
          toast(label + '通知设置已更新', 'ok');
          patchSystemExtras(appState);
        } catch (err) {
          showSaveError(err);
        }
      });
      const button = el('button', { class: 'btn primary sm', type: 'button' }, kind === 'serverchan' ? '保存 Server酱' : '保存企业微信');
      button.addEventListener('click', withBusyButton(button, save));
      return el('div', { class: 'card', dataset: { channel: kind } },
        el('div', { class: 'card-head' },
          el('h3', { class: 'card-title', text: label + (kind === 'wecom' ? '机器人' : '告警推送') }),
          el('label', { class: 'toggle' },
            el('input', {
              type: 'checkbox', checked: draft.enabled, 'aria-label': '启用' + label,
              onChange: ({ target }) => { draft.enabled = target.checked; dirty(); },
            }),
            '启用',
          ),
        ),
        el('div', { class: 'list' }, fields(dirty), el('div', { class: 'btn-group' }, button, discard)),
      );
    }

    function field(label, value, placeholder, change, secret = false) {
      return el('label', { class: 'field' },
        el('span', { class: 'field-label', text: label }),
        el('input', {
          class: 'input mono', type: secret ? 'password' : 'text', value, placeholder,
          autocomplete: secret ? 'new-password' : 'off', spellcheck: 'false',
          onInput: ({ target }) => change(target.value),
        }),
      );
    }

    function serverChanFields(dirty) {
      return [
        el('div', { class: 'card-sub', text: '每个 SendKey 都会收到所有账号和后台的通知。最多保存 16 个。' }),
        sc.masks.map((mask, i) => {
          const removed = sc.remove.has(i);
          return el('div', { class: 'list-item' },
            el('span', { class: 'mono', text: '#' + (i + 1) + '  ' + mask + (removed ? '（待移除）' : '') }),
            el('button', {
              type: 'button', class: 'btn xs' + (removed ? '' : ' danger'),
              onClick: () => {
                if (removed) sc.remove.delete(i);
                else sc.remove.add(i);
                dirty();
                patchSystemExtras(appState);
              },
            }, removed ? '撤销移除' : '移除'),
          );
        }),
        field('新增 SendKey', sc.add, 'SCT… 或 sctp…', (value) => { sc.add = value; dirty(); }, true),
        el('span', { class: 'field-help', text: '多个 SendKey 用空格或逗号分隔。保存后只显示掩码。' }),
      ];
    }

    function weComFields(dirty) {
      const add = () => {
        we.bots.push({ botId: '', secret: '', users: '' });
        dirty();
        patchSystemExtras(appState);
        document.querySelector('[data-channel="wecom"] [data-bot]:last-of-type input')?.focus();
      };
      return [
        el('div', {
          class: 'card-sub',
          text: '使用 API 模式的长连接机器人。每位收件人都会收到全部通知。机器人只推送消息，操作请在 WebUI 完成。',
        }),
        el('div', { class: 'list' }, we.bots.map((bot, i) => {
          const update = (name) => (value) => { bot[name] = value; dirty(); };
          return el('div', { class: 'list', dataset: { bot: i } },
            i > 0 ? el('div', { class: 'divider' }) : null,
            el('div', { class: 'kv-row' },
              el('strong', { text: '机器人 #' + (i + 1) }),
              el('button', {
                type: 'button', class: 'btn danger xs',
                onClick: () => {
                  we.bots.splice(i, 1);
                  if (!we.bots.length) we.enabled = false;
                  dirty();
                  patchSystemExtras(appState);
                },
              }, '移除机器人'),
            ),
            el('div', { class: 'form-grid' },
              field('Bot ID', bot.botId, '填写唯一的 Bot ID', update('botId')),
              field('Secret', bot.secret, bot.hasSecret ? 'Bot ID 不变时，留空保留原密钥' : '填写机器人密钥', update('secret'), true),
            ),
            field('收件人 UserID', bot.users, '多个 UserID 用空格或逗号分隔', update('users')),
          );
        })),
        el('div', { class: 'btn-group' },
          el('button', { class: 'btn sm', type: 'button', onClick: add }, icon('plus', 14), '添加机器人'),
        ),
      ];
    }

    channels.appendChild(el('div', { class: 'grid-2' },
      el('div', null, card('serverchan', 'Server酱', sc, serverChanEdit, serverChanFields)),
      el('div', null, card('wecom', '企业微信', we, weComEdit, weComFields)),
    ));
    return channels;
  }

  window.PlannerViewsSystem = {
    renderLogs,
    renderSettings,
    patchSystemExtras,
    patchLogStream,
    patchActiveAlerts,
    patchAppUpdateStatus,
    captureLogScroll,
    restoreLogScroll,
  };
})();

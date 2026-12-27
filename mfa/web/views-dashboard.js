(() => {
  'use strict';

  const { el, clear, icon, toast, confirmDialog, openModal, closeModal, withBusyButton } = window.PlannerUI;
  const { fmtTime, fmtShortTime, fmtRelative, fmtDuration, taskShort, phaseMeta, formatAlert } = window.PlannerSchema;
  const { call, callIdempotent } = window.PlannerRpc;
  const { openDispatchDrawer, openPostponeModal } = window.PlannerViewsDispatch;

  function busyBtn(attrs, handler, ...children) {
    const btn = el('button', attrs, ...children);
    btn.addEventListener('click', withBusyButton(btn, handler));
    return btn;
  }

  const RUN_STATUS_META = {
    active: { label: '运行中', cls: 'accent' },
    succeeded: { label: '已完成', cls: 'ok' },
    failed: { label: '失败', cls: 'err' },
    cancelled: { label: '已取消', cls: '' },
  };

  const isReserved = (run) => run.status === 'active' && run.trigger === 'manual' && run.scheduled_at > Date.now() / 1000;

  function liveRunStatus(run) {
    if (isReserved(run)) return { label: '已预约', cls: 'accent' };
    if (run.status !== 'active') return RUN_STATUS_META[run.status] || { label: run.status, cls: '' };
    const phases = new Set();
    function visit(node) {
      if (node?.kind === 'atom') phases.add(node.status);
      else node?.items?.forEach(visit);
    }
    visit(run.root);
    if (phases.has('running')) return RUN_STATUS_META.active;
    for (const phase of ['preparing', 'recovery_required', 'retry_waiting']) {
      if (phases.has(phase)) {
        const meta = phaseMeta(phase);
        return { label: meta.text, cls: meta.tone };
      }
    }
    return { label: '排队中', cls: 'accent' };
  }

  const TRIGGER_LABEL = {
    scheduled: '定时触发',
    manual: '手动触发',
    audit_repair: '基建复核修复',
  };

  function renderEvalNodeTree(node, appState, depth = 0) {
    if (!node) return null;
    const depthCls = `tree-depth-${Math.min(5, depth)}`;
    if (node.kind === 'atom') {
      const pm = phaseMeta(node.status);
      const waiting = ['pending', 'queued', 'retry_waiting'].includes(node.status);
      const tasksText = (node.tasks || []).map(taskShort).join(' + ');
      return el(
        'div',
        { class: `list-item ${depthCls}` },
        el(
          'div',
          { class: 'row-center' },
          el('span', { class: `badge ${pm.tone}`, text: pm.text }),
          el('span', { class: 'fw-600 mono', text: node.account }),
          el('span', { class: 'card-sub', text: tasksText || '任务' }),
          node.interruptible ? el('span', { class: 'badge', text: '可打断' }) : null,
          node.status === 'retry_waiting' && node.due_at
            ? el('span', { class: 'card-sub', text: `${fmtShortTime(node.due_at)} 重试` })
            : null,
          node.reason ? el('span', { class: 'card-sub', text: `· ${node.reason}` }) : null,
        ),
        el(
          'div',
          { class: 'btn-group' },
          node.status === 'retry_waiting'
            ? busyBtn(
                { class: 'btn xs primary', type: 'button' },
                async () => {
                  const payload = { occurrence_id: node.occurrence_id };
                  try {
                    await callIdempotent('daily.retry_now', payload, 'retry');
                    toast(`已立即唤醒 ${node.account} 重试`, 'ok');
                    await appState.refreshAll();
                  } catch (err) {
                    toast(err.message, 'err');
                  }
                },
                '立即重试',
              )
            : null,
          waiting || node.status === 'running' || node.status === 'preparing'
            ? busyBtn(
                { class: 'btn xs danger', type: 'button' },
                async () => {
                  try {
                    await call('daily.stop', {
                      profile: node.account,
                      occurrence_id: node.occurrence_id,
                    });
                    toast(waiting ? `已取消 ${node.account} 本次任务` : `已请求停止 ${node.account}`, 'ok');
                    await appState.refreshAll();
                  } catch (err) {
                    toast(err.message, 'err');
                  }
                },
                waiting ? '取消本次' : '停止',
              )
            : null,
        ),
      );
    }

    const kindBadge = node.kind === 'seq' ? '顺序执行' : '轮转队列';
    const children = [];
    if (node.kind === 'queue') {
      for (const done of node.completed || []) {
        children.push(renderEvalNodeTree(done, appState, depth + 1));
      }
      for (const cur of node.items || []) {
        children.push(renderEvalNodeTree(cur, appState, depth + 1));
      }
    } else {
      for (const cur of node.items || []) {
        children.push(renderEvalNodeTree(cur, appState, depth + 1));
      }
    }
    return el(
      'div',
      { class: `tree-group-card ${depthCls}` },
      el(
        'div',
        { class: 'row-center' },
        el('span', { class: 'badge', text: kindBadge }),
        node.label ? el('span', { class: 'card-sub mono', text: node.label }) : null,
        node.interruptible ? el('span', { class: 'badge ok', text: '可打断' }) : null,
      ),
      children,
    );
  }

  function infrastModeLabel(modeObj) {
    if (!modeObj || !modeObj.mode) return '未观测';
    const map = {
      normal: '常规',
      three_gold: '三赤金',
      orundum: '搓玉中',
      sell_only: '只卖不搓',
    };
    return map[modeObj.mode] || modeObj.mode;
  }

  const uploadSites = [
    { id: 'arkgacha', name: 'ArkGacha', game: '明日方舟' },
    { id: 'endgacha', name: 'EndGacha', game: '终末地' },
  ];

  function todayReceipt(report, profile) {
    if (report?.day == null || !Array.isArray(report.accounts)) return null;
    return report.accounts.find((row) => row.day === report.day && row.profile === profile);
  }

  function receiptBadge(symbol, text, label, tone = 'ok', title = label) {
    return el('span', { class: `badge ${tone}`, role: 'img', 'aria-label': label, title }, icon(symbol, 15), text);
  }

  function checkinBadge(report, profile) {
    const row = todayReceipt(report, profile);
    if (!row) return null;
    const labels = {
      checked_in: '已签到', already_checked_in: '已签到', no_role: '无绑定角色',
      failed: '签到失败', pending: '等待签到',
    };
    const details = row.arknights || row.endfield
      ? `明日方舟${labels[row.arknights] || '状态未知'} · 终末地${labels[row.endfield] || '状态未知'}`
      : undefined;
    if (row.status === 'partial') {
      return receiptBadge('calendarCheck', '部分签到失败', details || '部分签到失败', 'warn');
    }
    if (row.status === 'failed') {
      return receiptBadge('calendarCheck', '签到失败', details || '今日签到失败', 'err');
    }
    if (['checked_in', 'already_checked_in'].includes(row.status) && row.endfield !== 'pending') {
      return receiptBadge('calendarCheck', '已签到', '今日森空岛已签到', 'ok', details);
    }
    return null;
  }

  function uploadRow(appState, profile, site) {
    const { name, configuration } = profile;
    const { id, game } = site;
    const revision = appState.summary.revision;
    const automatic = configuration?.uploads?.[id] === true;
    const ready = Boolean(profile.enabled && profile.savedAuthPath);
    const status = todayReceipt(appState[id + 'Status'], name)?.status;
    const label = `${game} · ${site.name}`;
    const recipient = `向第三方站点 ${id}.kwer.top 提交「${name}」的鹰角账号 Token，同步${game}寻访记录`;
    const toggle = el('input', {
      type: 'checkbox', checked: automatic, 'aria-label': `${name} · ${site.name} 每日自动上传`,
      disabled: !configuration || !revision || (!automatic && !ready),
      onChange: async () => {
        const enabled = toggle.checked;
        toggle.disabled = true;
        toggle.checked = automatic;
        try {
          if (enabled && !await confirmDialog({
            title: `开启 ${site.name} 每日自动上传`,
            message: `启用后，每天会${recipient}。关闭后将停止后续自动上传，已提交的请求无法撤回。`,
            confirmText: '确认开启',
          })) return;
          await call('profile.save', {
            expected_revision: revision, originalName: name,
            profile: { ...configuration, uploads: { ...configuration.uploads, [id]: enabled } },
          });
          toggle.checked = enabled;
          toast(`${name} · ${site.name} 每日自动上传已${enabled ? '开启' : '关闭'}`, 'ok');
          await appState.refreshAll({ manual: true });
        } catch (err) {
          toast(`保存上传授权失败，${err.message}`, 'err');
        } finally {
          toggle.disabled = false;
        }
      },
    });
    const run = busyBtn({
      class: 'btn xs', type: 'button', disabled: !ready,
      'aria-label': `${name} · ${site.name} 立即上传`,
      title: ready ? `立即${recipient}` : '请先启用账号并完成认证',
    }, async () => {
      if (toggle.disabled) return;
      if (!automatic && !await confirmDialog({
        title: `仅本次上传至 ${site.name}`,
        message: `本次将${recipient}。每日自动上传保持关闭。`,
        confirmText: '确认本次上传',
      })) return;
      try {
        const result = await call(`${id}.upload.run`, { profile: name, confirmed: true });
        const ok = result.completed?.includes(name);
        toast(`${name} · ${site.name} ${ok ? '已上传' : '上传失败，请查看告警'}`, ok ? 'ok' : 'err');
        await appState.refreshAll();
      } catch (err) {
        toast(err.message, 'err');
      }
    }, '立即上传');

    return el('div', { class: 'kv-row mt-8', role: 'group', 'aria-label': label },
      el('div', { class: 'row-center' },
        el('span', { class: 'card-sub', text: label }),
        status === 'uploaded' ? receiptBadge('cloudUpload', '已上传', `今日抽卡记录已上传 · ${site.name}`) : null,
        status === 'failed' ? receiptBadge('cloudUpload', '上传失败', `${site.name} 上传失败`, 'err') : null,
      ),
      el('div', { class: 'btn-group' },
        el('label', { class: 'toggle' }, toggle, '每日自动上传'), run,
      ),
    );
  }

  function accountActions(appState, profiles) {
    const ready = profiles.filter((p) => p.enabled && p.savedAuthPath);
    const sites = uploadSites.filter(({ id }) =>
      ready.some((p) => p.configuration?.uploads?.[id] === true));
    const button = (title, name, methods) =>
      busyBtn({ class: 'btn xs', type: 'button', title }, async () => {
        const results = await Promise.allSettled(methods.map(([method]) => call(method, {})));
        results.forEach((result, index) => {
          const [method, label] = methods[index];
          if (result.status === 'rejected') {
            toast(`${label}失败，${result.reason.message}`, 'err');
            return;
          }
          const service = method.split('.')[0];
          const targets = ready.filter((p) => service === 'skland' || p.configuration?.uploads?.[service]);
          const completed = new Set(result.value?.completed);
          const count = targets.filter((p) => completed.has(p.name) &&
            todayReceipt(result.value, p.name)?.status !== 'partial').length;
          const failed = targets.length - count;
          const message = failed ? `，${failed} 个账号未全部成功，请查看告警` : '';
          toast(`${label}完成 ${count} 个账号${message}`, failed ? 'err' : count ? 'ok' : 'info');
        });
        await appState.refreshAll();
      }, name);
    return el('div', { class: 'btn-group' },
      appState.sklandCheckin
        ? button('为已启用且已认证的账号签到，包含绑定的终末地角色', '森空岛签到', [['skland.checkin.run', '森空岛签到']])
        : null,
      sites.length
        ? button('仅上传已开启每日自动上传的账号和站点', '批量上传', sites.map((s) => [`${s.id}.upload.run`, s.name]))
        : null,
    );
  }

  function renderDashboard(appState) {
    const root = el('div', { class: 'list' });
    const status = appState.status || {};
    const summary = appState.summary || {};
    const profiles = summary.profiles || [];
    const activeCoreRuns = status.active_runs || [];
    const emulators = appState.emulators || [];
    const alerts = (appState.alerts || []).filter((a) => a.active !== false);
    const runsData = appState.runsData || { runs: [], recent: [], pending_audits: [], hooks: [] };
    const activeRunInstances = runsData.runs || [];
    const recentRuns = runsData.recent || [];
    const pendingAudits = runsData.pending_audits || [];
    const hooks = runsData.hooks || [];
    const upcoming = appState.upcomingSchedules || [];
    const renderedNextRevision =
      appState.nextRevision || summary.revision || (status && status.revision) || null;

    const sources = {
      'runs.list': '批次与复核',
      'daily.next': '下次触发',
      'alert.list': '告警',
      'emulator.list': '模拟器',
    };
    function unavailable(method) {
      if (appState.readErrors[method]) return '读取失败';
      return appState.readAt[method] ? '' : '读取中…';
    }
    const runState = unavailable('runs.list');
    const reserved = activeRunInstances.filter(isReserved).length;
    const failures = Object.keys(appState.readErrors);
    if (failures.length) {
      const retry = el('button', {
        type: 'button',
        class: 'btn sm',
        onClick: () => appState.refreshAll({ manual: true }),
      }, '重新读取');
      const messages = failures.map((key) => {
        const at = appState.readAt[key];
        const lastRead = at ? '保留上次结果 ' + fmtTime(at) : '尚无数据';
        return el('div', {
          class: 'card-sub',
          text: `${sources[key]} · ${lastRead} · ${appState.readErrors[key]}`,
        });
      });
      root.appendChild(el('div', { class: 'card read-warning', role: 'status' },
        el('div', { class: 'card-head' }, el('strong', { text: '部分数据读取失败' }), retry),
        messages,
      ));
    }

    function executionSummary() {
      if (!status.pid) return '状态未知';
      if (activeCoreRuns.length) {
        return activeCoreRuns.map((r) => r.currentTask ? `${r.profile}(${r.currentTask})` : r.profile).join('、');
      }
      if (runState) return runState;
      if (activeRunInstances.length > reserved) return '等待执行';
      if (reserved) return `${reserved} 个预约待执行`;
      if (pendingAudits.length) return '等待基建复核';
      return '当前空闲';
    }

    // 1. Telemetry Strip
    const runningEmus = emulators.filter((e) => e.running).length;
    const statusError = !status.pid ? '未连接' : status.config_valid === false ? '配置无效' : status.core_error ? 'Core 未就绪' : '';
    if (status.core_error) {
      root.appendChild(el('div', { class: 'card read-warning', role: 'alert' },
        el('strong', { text: '已暂停实机调度，请检查配套 MaaCore 并重启后台' }),
        el('div', { class: 'card-sub', text: status.core_error }),
      ));
    }
    root.appendChild(
      el(
        'div',
        { class: 'telemetry' },
        el(
          'div',
          { class: 'metric' },
          el('div', { class: 'metric-label', text: '守护进程' }),
          el(
            'div',
            { class: statusError ? 'metric-value err' : 'metric-value' },
            el('span', {
              class: `dot ${statusError ? 'err' : status.draining ? 'warn' : 'ok'}`,
            }),
            statusError || (status.draining ? '正在排空' : status.emulator_startup_pending ? '拉起模拟器' : '运行中'),
          ),
          el('div', { class: 'metric-sub mono', text: status.pid ? `PID ${status.pid}` : '请检查后台服务' }),
        ),
        el(
          'div',
          { class: 'metric' },
          el('div', { class: 'metric-label', text: '活跃日程 / 执行中' }),
          el(
            'div',
            { class: 'metric-value mono' },
            activeCoreRuns.length > 0 ? el('span', { class: 'dot live' }) : null,
            runState || `${activeRunInstances.length - reserved} 批 · ${activeCoreRuns.length} 实战`,
          ),
          el('div', {
            class: 'metric-sub',
            text: executionSummary(),
          }),
        ),
        el(
          'div',
          { class: 'metric' },
          el('div', { class: 'metric-label', text: 'MuMu 实例' }),
          el('div', { class: 'metric-value mono', text: unavailable('emulator.list') || `${runningEmus} / ${emulators.length}` }),
          el(
            'div',
            { class: 'chips' },
            emulators.length > 0
              ? emulators.map((e) =>
                  el('span', {
                    class: `badge ${e.running ? 'ok' : ''}`,
                    text: `${e.name}${e.running ? ' · 在线' : ' · 关闭'}`,
                  }),
                )
              : el('span', { class: 'metric-sub', text: unavailable('emulator.list') || '未检测到实例' }),
          ),
        ),
        el(
          'div',
          { class: 'metric' },
          el('div', { class: 'metric-label', text: '基建复核 / 一次性衔接' }),
          el('div', { class: 'metric-value mono', text: runState || `${pendingAudits.length} 复核 / ${hooks.length} 衔接` }),
          el('div', {
            class: 'metric-sub',
            text: unavailable('alert.list') || (alerts.length > 0 ? `${alerts.length} 条活跃告警` : '无告警'),
          }),
        ),
      ),
    );

    // 2. Active Alerts Banner (plus configError notice if config.summary failed)
    if (alerts.length > 0 || appState.configError) {
      root.appendChild(
        el(
          'div',
          { class: 'alert-banner' },
          appState.configError
            ? el('div', { class: 'alert-item' }, el('span', { class: 'badge err', text: '配置异常' }), ' ', appState.configError)
            : null,
          alerts.slice(0, 4).map((a) =>
            el('div', { class: 'alert-item' }, el('span', { text: formatAlert(a) })),
          ),
          alerts.length > 4
            ? el(
                'div',
                { class: 'alert-item' },
                el(
                  'button',
                  {
                    type: 'button',
                    class: 'btn xs',
                    onClick: () => {
                      window.location.hash = 'logs';
                    },
                  },
                  `查看全部 ${alerts.length} 条告警`,
                ),
              )
            : null,
        ),
      );
    }

    // 3. Live Run Instances (AST Tree)
    const runsCard = el(
      'div',
      { class: 'card' },
      el(
        'div',
        { class: 'card-head' },
        el('h3', { class: 'card-title', text: `执行与预约 · ${runState || activeRunInstances.length}` }),
        el(
          'button',
          {
            class: 'btn primary sm',
            type: 'button',
            onClick: () => window.PlannerWizard.open(appState),
          },
          icon('plus', 13),
          '配置向导',
        ),
      ),
    );
    if (activeRunInstances.length === 0) {
      runsCard.appendChild(el('div', { class: 'empty', text: runState || '当前没有执行中或已预约的批次。' }));
    } else {
      const runList = el('div', { class: 'list' });
      activeRunInstances.forEach((run) => {
        const waiting = isReserved(run);
        const sm = liveRunStatus(run);
        runList.appendChild(
          el(
            'div',
            { class: 'tree-node-card' },
            el(
              'div',
              { class: 'card-head' },
              el(
                'div',
                { class: 'btn-group' },
                el('span', { class: `badge ${sm.cls}`, text: sm.label }),
                el('span', { class: 'fw-600', text: run.label || run.schedule_id || run.run_id }),
                el('span', { class: 'badge', text: waiting ? fmtShortTime(run.scheduled_at) + ' 上海时间' : TRIGGER_LABEL[run.trigger] || run.trigger }),
                el('span', {
                  class: `badge ${(run.interruptible ?? run.root?.interruptible) ? 'ok' : 'warn'}`,
                  text: (run.interruptible ?? run.root?.interruptible) ? '允许打断' : '不可打断',
                }),
              ),
              busyBtn(
                { class: 'btn danger xs', type: 'button' },
                async () => {
                  const ok = await confirmDialog({
                    title: `${waiting ? '取消预约' : '取消执行批次'} · ${run.label || run.schedule_id || run.run_id}`,
                    message: waiting ? '将取消本次预约。若已开始执行，也会停止本批任务。' : '将停止当前运行中的任务，并取消该批次内剩余待执行节点。',
                    confirmText: '确认取消',
                    danger: true,
                  });
                  if (!ok) return;
                  try {
                    await call('runs.cancel', { run_id: run.run_id });
                    toast(`已取消批次「${run.label}」`, 'ok');
                    await appState.refreshAll();
                  } catch (err) {
                    toast(`取消失败：${err.message}`, 'err');
                  }
                },
                waiting ? '取消预约' : '取消整批',
              ),
            ),
            el('div', { class: 'mt-8' }, renderEvalNodeTree(run.root, appState, 0)),
          ),
        );
      });
      runsCard.appendChild(runList);
    }
    root.appendChild(runsCard);

    // 4. Pending Infrast Audits & One-Shot Hooks (side-by-side when any exist)
    if (pendingAudits.length > 0 || hooks.length > 0) {
      const auxGrid = el('div', { class: 'grid-2' });

      const auditCard = el(
        'div',
        { class: 'card' },
        el('h3', { class: 'card-title', text: `基建复核看门狗 (${pendingAudits.length})` }),
      );
      if (pendingAudits.length === 0) {
        auditCard.appendChild(el('div', { class: 'card-sub', text: '暂无等待森空岛复核的账号。' }));
      } else {
        const list = el('div', { class: 'list mt-8' });
        pendingAudits.forEach((a) => {
          list.appendChild(
            el(
              'div',
              { class: 'list-item' },
              el(
                'div',
                null,
                el('span', { class: 'fw-600 mono', text: a.profile }),
                ' ',
                el('span', { class: 'badge accent', text: `校验 ${a.fixed_rooms || 0} 间房` }),
                a.mismatch_store_ts ? el('span', { class: 'badge warn', text: '首次差异待二次确认' }) : null,
                el('div', {
                  class: 'card-sub mono',
                  text: `下次查询 ${a.next_check_at ? fmtShortTime(a.next_check_at) : '-'} · 已修复 ${a.repair_count || 0} 次`,
                }),
                a.last_error ? el('div', { class: 'alert-item', text: `最近复核错误：${a.last_error}` }) : null,
                a.differences && a.differences.length > 0
                  ? el('div', { class: 'card-sub', text: a.differences.join('；') })
                  : null,
              ),
              busyBtn(
                { class: 'btn danger xs', type: 'button' },
                async () => {
                  if (!await confirmDialog({
                    title: `停止 ${a.profile} 本班复核`,
                    message: '本班不再自动发起补班。已提交的补班可在执行批次中单独停止，下一班照常复核。',
                    confirmText: '确认停止',
                    danger: true,
                  })) return;
                  try {
                    await call('audit.stop', { profile: a.profile });
                    toast(`已停止 ${a.profile} 本班复核`, 'ok');
                    await appState.refreshAll();
                  } catch (err) {
                    toast(err.message, 'err');
                  }
                },
                '停止复核',
              ),
            ),
          );
        });
        auditCard.appendChild(list);
      }
      auxGrid.appendChild(auditCard);

      const hookCard = el(
        'div',
        { class: 'card' },
        el('h3', { class: 'card-title', text: `一次性衔接 (${hooks.length})` }),
      );
      if (hooks.length === 0) {
        hookCard.appendChild(el('div', { class: 'card-sub', text: '暂无已登记的一次性衔接任务。' }));
      } else {
        const list = el('div', { class: 'list mt-8' });
        hooks.forEach((h) => {
          list.appendChild(
            el(
              'div',
              { class: 'list-item' },
              el(
                'div',
                null,
                el('span', { class: 'badge accent mono', text: `${h.after_schedule_id} ${h.due_at ? fmtShortTime(h.due_at) + ' ' : ''}结束后` }),
                ' ',
                el('span', { class: 'fw-600', text: h.label }),
              ),
              busyBtn(
                { class: 'btn danger xs', type: 'button' },
                async () => {
                  try {
                    await call('schedule.hook.cancel', { hook_id: h.hook_id });
                    toast(`已取消衔接「${h.label}」`, 'ok');
                    await appState.refreshAll();
                  } catch (err) {
                    toast(err.message, 'err');
                  }
                },
                '取消',
              ),
            ),
          );
        });
        hookCard.appendChild(list);
      }
      auxGrid.appendChild(hookCard);
      root.appendChild(auxGrid);
    }

    // 5. Upcoming Timed Schedules
    const upCard = el(
      'div',
      { class: 'card' },
      el('h3', { class: 'card-title', text: `每日定时 · 上海时间 · ${unavailable('daily.next') || upcoming.length}` }),
    );
    if (upcoming.length === 0) {
      upCard.appendChild(el('div', { class: 'card-sub', text: unavailable('daily.next') || '暂无已启用的定时日程。' }));
    } else {
      const list = el('div', { class: 'list mt-8' });
      upcoming.forEach((u) => {
        list.appendChild(
          el(
            'div',
            { class: 'list-item' },
            el(
              'div',
              null,
              el('span', { class: 'fw-600 mono', text: u.schedule_id }),
              ' ',
              el('span', { class: 'badge accent mono', text: fmtShortTime(u.due_at) }),
              ' ',
              el('span', { class: 'card-sub', text: fmtRelative(u.due_at) }),
              u.postponed ? el('span', { class: 'badge warn', text: '已推迟' }) : null,
              el('div', {
                class: 'card-sub',
                text: `涉及账号：${(u.accounts || []).join('、') || '无'}`,
              }),
            ),
            el(
              'div',
              { class: 'btn-group' },
              el('button', {
                class: 'btn xs primary', type: 'button',
                onClick: () => openDispatchDrawer(appState, { scheduleId: u.schedule_id, revision: renderedNextRevision }),
              }, '额外运行一次'),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => openPostponeModal(u.schedule_id, u.due_at, () => appState.refreshAll()),
                },
                '推迟',
              ),
              busyBtn(
                { class: 'btn xs', type: 'button' },
                async () => {
                  const ok = await confirmDialog({
                    title: `跳过下一次「${u.schedule_id}」`,
                    message: `将跳过 ${fmtShortTime(u.due_at)} 这班并取消本班的所有一次性衔接。后续班次不受影响。`,
                    confirmText: '确认跳过',
                  });
                  if (!ok) return;
                  const payload = {
                    schedule_id: u.schedule_id,
                    expected_slot: u.due_at,
                  };
                  try {
                    await callIdempotent('daily.skip', payload, 'skip');
                    toast(`已跳过「${u.schedule_id}」本班次`, 'ok');
                    await appState.refreshAll();
                  } catch (err) {
                    toast(err.message, 'err');
                  }
                },
                '跳过本次',
              ),
            ),
          ),
        );
      });
      upCard.appendChild(list);
    }
    root.appendChild(upCard);

    // 6. Account Control Cards
    const accSection = el(
      'div',
      { class: 'list' },
      el(
        'div',
        { class: 'section-bar' },
        el('h2', { class: 'section-title', text: `账号控制台 (${profiles.length})` }),
        accountActions(appState, profiles),
      ),
    );

    if (profiles.length === 0 && appState.summary) {
      accSection.appendChild(
        el(
          'div',
          { class: 'card' },
          el('h3', { class: 'card-title', text: '添加第一个账号' }),
          el('p', { class: 'card-sub', text: '使用上方的配置向导，添加账号、调整策略并创建日程。也可以在「设置 → 系统配置」中手动添加设备。' }),
          el('button', { class: 'btn sm', type:'button', onClick: () => { location.hash = 'settings/system'; } }, '手动配置设备'),
        ),
      );
    }
    const accGrid = el('div', { class: 'grid-2' });
    profiles.forEach((prof) => {
      const ds = (appState.dailyStatus && appState.dailyStatus[prof.name]) || {};
      const oru = (appState.orundum && appState.orundum[prof.name]) || {};
      const liveCore = activeCoreRuns.find((r) => r.profile === prof.name);
      const runningOcc = (ds.occurrences || []).find((o) => o.status === 'running' || o.status === 'preparing');
      const statusUnknown = Boolean(ds.statusUnknown);
      const isExpert = Boolean(ds.expert ?? oru.expert);
      const intent = ds.orundum_intent !== undefined ? ds.orundum_intent : oru.intent || null;
      const curMode = ds.infrast_mode !== undefined ? ds.infrast_mode : oru.current_mode || null;
      const inOrundum =
        (curMode && curMode.mode === 'orundum') ||
        (intent && (intent.status === 'pending' || intent.status === 'applying'));

      accGrid.appendChild(
        el(
          'div',
          { class: 'card' },
          el(
            'div',
            { class: 'card-head' },
            el(
              'div',
              { class: 'btn-group' },
              el('span', {
                class: `dot ${liveCore ? 'live' : !prof.enabled ? '' : statusUnknown ? 'warn' : 'ok'}`,
              }),
              el('h3', { class: 'card-title', text: prof.name }),
              el('span', { class: 'badge mono', text: prof.deviceName || prof.name }),
              statusUnknown
                ? el('span', { class: 'badge warn', text: '状态未知' })
                : null,
              !prof.savedAuthPath ? el('span', { class: 'badge err', text: '未认证' }) : null,
            ),
            el(
              'div',
              { class: 'btn-group' },
              runningOcc
                ? busyBtn(
                    { class: 'btn danger xs', type: 'button' },
                    async () => {
                      try {
                        await call('daily.stop', {
                          profile: prof.name,
                          occurrence_id: runningOcc.occurrence_id,
                        });
                        toast(`已请求停止 ${prof.name}`, 'ok');
                        await appState.refreshAll();
                      } catch (err) {
                        toast(err.message, 'err');
                      }
                    },
                    '停止',
                  )
                : null,
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  disabled: !prof.enabled,
                  title: prof.enabled ? '' : '账号已停用',
                  onClick: () => openDispatchDrawer(appState, { mode: 'adhoc', profile: prof.name, revision: summary.revision }),
                },
                icon('play', 11),
                '临时运行',
              ),
            ),
          ),
          el(
            'div',
            { class: 'kv-row mt-6' },
            el('span', {
              class: 'card-sub',
              text: liveCore
                ? `正在执行「${liveCore.scheme}」· ${liveCore.currentTask || '运行中'} · 已耗时 ${fmtDuration(liveCore.startedAt)}`
                : statusUnknown ? '状态查询失败，请点击右上角刷新重试' : '等待下一次调度',
            }),
            checkinBadge(appState.sklandCheckin, prof.name),
          ),
          el('div', { class: 'divider' }),
          uploadSites.map((site) => uploadRow(appState, prof, site)),
          isExpert
            ? el(
                'div',
                { class: 'kv-row mt-8' },
                el(
                  'div',
                  { class: 'btn-group' },
                  el('span', { class: 'card-sub', text: '基建模式：' }),
                  el('span', {
                    class: `badge ${curMode && curMode.mode === 'orundum' ? 'accent' : ''}`,
                    text: infrastModeLabel(curMode),
                  }),
                  intent && (intent.status === 'pending' || intent.status === 'applying')
                    ? el('span', { class: 'badge warn', text: intent.status === 'applying' ? '切换搓玉中' : '待切搓玉' })
                    : null,
                ),
                !inOrundum
                  ? busyBtn(
                      { class: 'btn xs', type: 'button' },
                      async () => {
                        const payload = { profile: prof.name };
                        try {
                          await callIdempotent('infrast.orundum.request', payload, 'orundum');
                          toast(`已为 ${prof.name} 登记搓玉意图`, 'ok');
                          await appState.refreshAll();
                        } catch (err) {
                          toast(err.message, 'err');
                        }
                      },
                      '登记搓玉',
                    )
                  : null,
              )
            : null,
        ),
      );
    });
    accSection.appendChild(accGrid);
    root.appendChild(accSection);

    // 7. Recent Completed Runs
    const recentCard = el(
      'div',
      { class: 'card' },
      el(
        'div',
        { class: 'card-head' },
        el('h3', { class: 'card-title', text: `近期完成批次 · ${runState || recentRuns.length}` }),
        el(
          'button',
          {
            class: 'btn xs',
            type: 'button',
            onClick: () => openRunHistoryModal(appState, ''),
          },
          '查看全部',
        ),
      ),
    );
    if (recentRuns.length === 0) {
      recentCard.appendChild(el('div', { class: 'empty', text: runState || '暂无已完成批次。' }));
    } else {
      const list = el('div', { class: 'list mt-8' });
      recentRuns.slice(0, 8).forEach((run) => {
        const sm = RUN_STATUS_META[run.status] || { label: run.status, cls: '' };
        list.appendChild(
          el(
            'div',
            { class: 'list-item' },
            el(
              'div',
              { class: 'btn-group' },
              el('span', { class: `badge ${sm.cls}`, text: sm.label }),
              el('span', { class: 'fw-600', text: run.label || run.schedule_id || run.run_id }),
              el('span', { class: 'badge', text: TRIGGER_LABEL[run.trigger] || run.trigger }),
            ),
            el(
              'div',
              { class: 'btn-group' },
              el('span', {
                class: 'card-sub mono',
                text: run.finished_at ? fmtShortTime(run.finished_at) : fmtShortTime(run.created_at),
              }),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => openRunDetailModal(run.run_id),
                },
                '详情',
              ),
            ),
          ),
        );
      });
      recentCard.appendChild(list);
    }
    root.appendChild(recentCard);

    return root;
  }

  function formatBytes(bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MiB`;
  }

  const BUSINESS_STATUS = {
    completed: '✓', succeeded: '✓', skipped: '跳过', failed: '✗ 失败', unknown: '未知', pending: '待执行',
  };

  async function openRunDetailModal(runId, onBack) {
    const body = el('div', { class: 'list' }, el('div', { class: 'card-sub', text: '正在加载批次详情…' }));
    openModal({
      title: '执行批次详情',
      body,
      footer: [
        onBack ? el('button', { class: 'btn primary', type: 'button', onClick: onBack }, '返回列表') : null,
        el('button', { class: 'btn', type: 'button', onClick: closeModal }, '关闭'),
      ],
    });
    try {
      const detail = await call('runs.detail', { run_id: runId });
      clear(body);
      const run = detail && detail.run;
      const occurrences = (detail && detail.occurrences) || [];
      if (!run) {
        body.appendChild(el('div', { class: 'empty', text: '未找到该批次记录。' }));
        return;
      }
      const sm = RUN_STATUS_META[run.status] || { label: run.status, cls: '' };
      body.appendChild(
        el(
          'div',
          { class: 'kv-row' },
          el(
            'div',
            { class: 'btn-group' },
            el('span', { class: `badge ${sm.cls}`, text: sm.label }),
            el('span', { class: 'fw-600', text: run.label || run.schedule_id || run.run_id }),
            el('span', { class: 'badge', text: TRIGGER_LABEL[run.trigger] || run.trigger }),
          ),
          el('span', {
            class: 'card-sub mono',
            text: run.finished_at ? fmtShortTime(run.finished_at) : fmtShortTime(run.created_at),
          }),
        ),
      );
      if (occurrences.length === 0) {
        body.appendChild(el('div', { class: 'empty', text: '该批次无账号执行明细。' }));
        return;
      }
      occurrences.forEach((occ) => {
        const pm = phaseMeta(occ.phase);
        const card = el(
          'div',
          { class: 'card' },
          el(
            'div',
            { class: 'card-head' },
            el(
              'div',
              { class: 'btn-group' },
              el('span', { class: `badge ${pm.tone}`, text: pm.text }),
              el('span', { class: 'fw-600', text: occ.profile }),
              occ.reason ? el('span', { class: 'card-sub', text: occ.reason }) : null,
            ),
            occ.finished_at ? el('span', { class: 'card-sub mono', text: fmtShortTime(occ.finished_at) }) : null,
          ),
        );
        const attempts = Array.isArray(occ.attempts) ? occ.attempts : [];
        if (attempts.length === 0) {
          card.appendChild(el('div', { class: 'card-sub', text: '尚未启动实机尝试' }));
        } else {
          const attList = el('div', { class: 'list' });
          attempts.forEach((att, idx) => {
            const am = phaseMeta(att.status);
            const art = att.artifact;
            const biz = Array.isArray(att.business_results) ? att.business_results : [];
            const bizText = biz
              .map((b) => {
                const name = b.label || b.name || taskShort(b.kind || b.business_id || b.id || '');
                return `${BUSINESS_STATUS[b.status] || '未知'} ${name}`;
              })
              .join(' · ');
            attList.appendChild(
              el(
                'div',
                { class: 'list-item' },
                el(
                  'div',
                  null,
                  el('span', { class: `badge ${am.tone}`, text: `第 ${idx + 1} 次 · ${am.text}` }),
                  bizText ? el('span', { class: 'card-sub', text: ` ${bizText}` }) : null,
                  att.reason ? el('div', { class: 'card-sub', text: att.reason }) : null,
                ),
                art && art.available
                  ? busyBtn(
                      { class: 'btn xs', type: 'button' },
                      async () => {
                        try {
                          await call('runs.reveal_artifact', { attempt_id: att.id });
                        } catch (err) {
                          toast(err.message, 'err');
                        }
                      },
                      art.kind === 'runs'
                        ? `打开成功现场 (${formatBytes(art.total_bytes)})`
                        : `打开诊断现场 (${formatBytes(art.total_bytes)})`,
                    )
                  : el('span', { class: 'card-sub', text: '现场已过期或未保存' }),
              ),
            );
          });
          card.appendChild(attList);
        }
        body.appendChild(card);
      });
    } catch (err) {
      clear(body);
      body.appendChild(el('div', { class: 'empty', text: `加载详情失败：${err.message}` }));
    }
  }

  function openRunHistoryModal(appState, initialProfile = '') {
    const profiles = (appState.summary && appState.summary.profiles) || [];
    let selectedProfile = initialProfile || '';
    let items = [];
    let nextCursor = null;
    let loading = false;

    const listHost = el('div', { class: 'list' });
    const footerMoreHost = el('div', { class: 'center-bar' });

    const renderItems = () => {
      clear(listHost);
      clear(footerMoreHost);
      if (loading && items.length === 0) {
        listHost.appendChild(el('div', { class: 'card-sub', text: '正在加载执行记录…' }));
        return;
      }
      if (items.length === 0) {
        listHost.appendChild(el('div', {
          class: 'empty',
          text: nextCursor ? '当前范围没有匹配记录，可继续加载更早批次。' : '暂无符合条件的执行记录。',
        }));
      }
      items.forEach((run) => {
        const sm = RUN_STATUS_META[run.status] || { label: run.status, cls: '' };
        listHost.appendChild(
          el(
            'div',
            { class: 'list-item' },
            el(
              'div',
              { class: 'btn-group' },
              el('span', { class: `badge ${sm.cls}`, text: sm.label }),
              el('span', { class: 'fw-600', text: run.label || run.schedule_id || run.run_id }),
              el('span', { class: 'badge', text: TRIGGER_LABEL[run.trigger] || run.trigger }),
            ),
            el(
              'div',
              { class: 'btn-group' },
              el('span', {
                class: 'card-sub mono',
                text: run.finished_at ? fmtShortTime(run.finished_at) : fmtShortTime(run.created_at),
              }),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => {
                    const scrollTop = body.parentNode.scrollTop;
                    openRunDetailModal(run.run_id, () => {
                      showHistory();
                      body.parentNode.scrollTop = scrollTop;
                    });
                  },
                },
                '详情',
              ),
            ),
          ),
        );
      });
      if (nextCursor) {
        footerMoreHost.appendChild(
          el(
            'button',
            {
              class: 'btn sm',
              type: 'button',
              disabled: loading,
              onClick: () => loadPage(true),
            },
            loading ? '加载中…' : '加载更早批次',
          ),
        );
      }
    };

    const loadPage = async (append) => {
      if (loading) return;
      loading = true;
      filterSelect.disabled = true;
      renderItems();
      try {
        const params = { limit: 20 };
        if (selectedProfile) params.profile = selectedProfile;
        if (append && nextCursor) {
          params.before_finished_at = nextCursor.before_finished_at;
          params.before_id = nextCursor.before_id;
        }
        const res = await call('runs.history', params);
        const batch = (res && Array.isArray(res.runs) && res.runs) || [];
        items = append ? items.concat(batch) : batch;
        nextCursor = (res && res.next_cursor) || null;
      } catch (err) {
        toast(`加载执行记录失败：${err.message}`, 'err');
      } finally {
        loading = false;
        filterSelect.disabled = false;
        renderItems();
      }
    };

    const filterSelect = el(
      'select',
      {
        class: 'select',
        onChange: (ev) => {
          selectedProfile = ev.target.value;
          items = [];
          nextCursor = null;
          loadPage(false);
        },
      },
      el('option', { value: '', selected: !selectedProfile }, '全部账号'),
      ...profiles.map((p) =>
        el('option', { value: p.name, selected: selectedProfile === p.name }, p.name),
      ),
    );

    const body = el(
      'div',
      { class: 'list' },
      el(
        'div',
        { class: 'kv-row' },
        el('span', { class: 'field-label', text: '按账号筛选' }),
        filterSelect,
      ),
      listHost,
      footerMoreHost,
    );

    const showHistory = () => openModal({
      title: '历史执行记录',
      body,
      footer: [el('button', { class: 'btn', type: 'button', onClick: () => closeModal() }, '关闭')],
    });
    showHistory();
    loadPage(false);
  }

  window.PlannerViewsDashboard = {
    renderDashboard,
    openDispatchDrawer,
    openRunDetailModal,
    openRunHistoryModal,
  };
})();

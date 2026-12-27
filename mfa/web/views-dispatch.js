(() => {
  'use strict';

  const {
    el,
    clear,
    toast,
    closeDrawer,
    openDrawer,
    openModal,
    closeModal,
    interruptibleToggle,
    taskPicker,
    policyEditor,
    withBusyButton,
    validateFields,
    confirmDialog,
  } = window.PlannerUI;
  const {
    fmtShortTime, shanghaiDateTime, parseShanghaiTime, taskShort, taskLabel,
    accountPolicyDefaults, businessDefaults, executionWarnings, policySections, getPath, setPath, deletePath,
  } = window.PlannerSchema;
  const { callIdempotent } = window.PlannerRpc;
  const now = () => Math.floor(Date.now() / 1000);
  const nextMinute = (ts) => shanghaiDateTime(ts + 60);

  function field(label, ...children) {
    return el('div', { class: 'field' }, el('label', { class: 'field-label', text: label }), ...children);
  }

  function options(items, value, change) {
    return el(
      'select',
      {
        class: 'select',
        onChange: (e) => change(e.target.value),
      },
      items.map(([id, label]) => el('option', { value: id, selected: id === value, text: label })),
    );
  }

  function openPostponeModal(scheduleId, dueAt, refresh) {
    const base = Math.floor(Math.max(dueAt || 0, now()) / 60) * 60;
    const maxTime = now() + 7 * 86400;
    const maxMinutes = Math.floor((maxTime - base) / 60);
    if (maxMinutes < 1) {
      toast('暂时无法推迟，目标时间须在从现在起的 7 天内。', 'warn');
      return;
    }
    const preview = el('div', { class: 'dispatch-summary', role: 'status' });
    const target = el('input', {
      type: 'datetime-local',
      class: 'input',
      min: nextMinute(base),
      max: shanghaiDateTime(maxTime),
      required: true,
      onInput: () => {
        const value = parseShanghaiTime(target.value);
        minutes.value = value ? String(Math.ceil((value - base) / 60)) : '';
        show(value);
      },
    });
    const minutes = el('input', {
      type: 'number',
      class: 'input',
      min: '1',
      max: String(maxMinutes),
      step: '1',
      required: true,
      onInput: () => byMinutes(minutes.valueAsNumber),
    });
    function show(value) {
      preview.textContent =
        value && value > Math.max(dueAt, now()) && value <= maxTime
          ? `${fmtShortTime(dueAt)} → ${fmtShortTime(value)} · 上海时间`
          : '请选择比原班次和当前时刻都晚、且在未来 7 天内的时间。';
    }
    function byMinutes(n) {
      const ts = base + n * 60;
      target.value = Number.isInteger(n) && n > 0 && n <= maxMinutes ? shanghaiDateTime(ts) : '';
      show(parseShanghaiTime(target.value));
    }
    function setMinutes(n) {
      minutes.value = String(n);
      byMinutes(n);
    }
    setMinutes(Math.min(30, maxMinutes));
    const body = el(
      'div',
      { class: 'list' },
      field('推迟分钟数', minutes),
      el(
        'div',
        { class: 'chips' },
        [15, 30, 60, 120]
          .filter((n) => n <= maxMinutes)
          .map((n) =>
            el('button', { type: 'button', class: 'btn sm', onClick: () => setMinutes(n) }, `+${n} 分钟`),
          ),
      ),
      field('或选择目标时间（上海时间）', target),
      preview,
    );
    const submit = el('button', { class: 'btn primary', type: 'button' }, '确认推迟');
    submit.addEventListener(
      'click',
      withBusyButton(submit, async () => {
        if (!validateFields(body)) return;
        const until = parseShanghaiTime(target.value);
        if (!until || until <= Math.max(dueAt, now()) || until > now() + 7 * 86400) {
          toast('请重新选择有效的未来时间。', 'err');
          return;
        }
        try {
          await callIdempotent(
            'daily.postpone',
            { schedule_id: scheduleId, expected_slot: dueAt, until_at: until },
            'postpone',
          );
          if (submit.isConnected) closeModal();
          toast(`已将日程「${scheduleId}」推迟至 ${fmtShortTime(until)}`, 'ok');
          await refresh();
        } catch (err) {
          toast(`推迟失败：${err.message}`, 'err');
        }
      }),
    );
    openModal({
      title: `推迟本次 · ${scheduleId}`,
      body,
      footer: [el('button', { class: 'btn', type: 'button', onClick: closeModal }, '取消'), submit],
    });
  }

  const taskFields = {
    fight: ['inventory.', 'fight.', 'sidestory.', 'core.Copilot.'],
    infrast: ['infrast.', 'core.Infrast.'],
    recruit: ['recruit.'],
    rewards: ['core.Award.'],
    credit: ['credit.', 'core.Mall.'],
    roguelike: ['roguelike.', 'core.Roguelike.'],
  };

  function taskSettings(task, policy, defaults, expanded, changed, accounts) {
    const title = taskLabel(task);
    const include = (path) => taskFields[task].some((prefix) => path.startsWith(prefix));
    const description = el('div', { class: 'field-help' });
    const body = el('div', { class: 'list card' });
    const section = el('details', { class: 'policy-section', open: expanded[task] },
      el('summary', null, el('div', null, el('span', { text: title + ' · 本次设置' }), description)),
      body);
    section.addEventListener('toggle', () => {
      if (section.isConnected) expanded[task] = section.open;
    });
    if (!taskFields[task]) {
      description.textContent = task === 'sss' ? '自动选图和编队' : '挂机刷分';
      body.textContent = task === 'sss'
        ? '自动选择地图与作业，按账号已有干员编队。'
        : '手动停止或等下一班接管。请自行核对认证数量并兑换奖励。';
      return section;
    }
    const summarize = () => {
      const values = [];
      const direct = policy.fight?.direct;
      if (direct) values.push(`${direct.stage} × ${direct.times}`);
      if (policy.roguelike?.allow_abandon !== undefined)
        values.push(policy.roguelike.allow_abandon ? '允许放弃已有探索' : '保留已有探索');
      for (const [, fields] of policySections) {
        for (const [paths, label] of fields) {
          for (const path of Array.isArray(paths) ? paths : [paths]) {
            const value = getPath(policy, path);
            if (value === undefined) continue;
            const text = typeof value === 'boolean' ? (value ? '开启' : '关闭')
              : Array.isArray(value) ? value.join(' → ') || '空列表'
              : typeof value === 'object' ? Object.keys(value).length + ' 项' : value;
            values.push(label + ' ' + text);
          }
        }
      }
      description.textContent = values.join(' · ') || '继承账号与全局策略';
    };
    let refreshConsent;
    const update = () => { refreshConsent?.(); summarize(); changed(); };
    if (task === 'fight') {
      const stage = el('input', {
        class: 'input mono', placeholder: '例如 AP-5', pattern: '.*\\S.*', value: policy.fight?.direct?.stage || '',
      });
      const times = el('input', {
        class: 'input mono', type: 'number', min: 1, max: 2147483647, step: 1, required: true,
        value: policy.fight?.direct?.times ?? 1, disabled: !stage.value,
      });
      const sync = () => {
        const name = stage.value.trim();
        times.disabled = !name;
        if (name && times.validity.valid) setPath(policy, 'fight.direct', { stage: name, times: times.valueAsNumber });
        else deletePath(policy, 'fight.direct');
        update();
      };
      stage.addEventListener('input', sync);
      times.addEventListener('input', sync);
      body.append(el('div', { class: 'form-grid', dataset: { path: 'fight.direct' } },
        field('指定关卡（留空继承）', stage), field('作战次数', times)),
        el('div', { class: 'field-help', text: '指定后只下发一次作战任务，不自动换图、推关、剿灭或兑换。下发后若结果不明，请手动核对。' }));
    }
    if (task === 'roguelike') {
      let theme = policy.roguelike?.theme;
      const targets = el('div', { class: 'field-help' });
      const authorized = accounts.filter((a) => defaults(a).roguelike?.allow_abandon).length;
      const consent = el('input', {
        type: 'checkbox', disabled: !accounts.length,
        onChange: () => {
          setPath(policy, 'roguelike.allow_abandon', consent.checked);
          update();
        },
      });
      refreshConsent = () => {
        if (theme !== policy.roguelike?.theme) {
          theme = policy.roguelike?.theme;
          if (authorized) setPath(policy, 'roguelike.allow_abandon', false);
          else deletePath(policy, 'roguelike.allow_abandon');
        }
        const granted = policy.roguelike?.allow_abandon;
        consent.indeterminate = granted === undefined && authorized > 0 && authorized < accounts.length;
        consent.checked = granted ?? (authorized > 0 && authorized === accounts.length);
        targets.textContent = accounts.map((name) => {
          const inherited = defaults(name).roguelike;
          const selected = theme || inherited?.theme || businessDefaults['roguelike.theme'];
          return `${name} · ${selected}${granted === undefined && inherited?.allow_abandon ? '（已长期授权）' : ''}`;
        }).join('、') || '请先选择账号。';
      };
      refreshConsent();
      body.append(targets, el('label', { class: 'toggle text-warn' }, consent,
        el('span', { text: '允许放弃所选主题已有探索（仅本次更改）' })));
    }
    body.append(policyEditor({
      target: policy, defaults: defaults(accounts[0]), scope: 'dispatch:' + task, include, openState: expanded, onChange: update,
    }));
    summarize();
    return section;
  }

  // Use the same immutable snapshot for the preview and the revision sent to the daemon.
  function openDispatchDrawer(appState, initial = {}) {
    const snapshot = appState.summary;
    if (
      !snapshot?.revision ||
      appState.configError ||
      (initial.revision && initial.revision !== snapshot.revision)
    ) {
      toast('配置已变化或读取失败，请同步后从原入口重新选择。', 'warn');
      return;
    }
    const profiles = (snapshot.profiles || []).filter((p) => p.enabled);
    const schedules = snapshot.schedules || [];
    const upcoming = appState.nextRevision === snapshot.revision ? appState.upcomingSchedules || [] : [];
    const timed = schedules.filter((s) => s.enabled !== false && s.times?.length);
    const due = (name) => upcoming.find((slot) => slot.schedule_id === name)?.due_at;
    if (initial.profile && !profiles.some((p) => p.name === initial.profile)) {
      toast(`账号「${initial.profile}」已停用或移除，请同步后重新选择。`, 'err');
      return;
    }
    if (!profiles.length && !schedules.length) {
      window.PlannerWizard.open(appState);
      return;
    }
    let mode = initial.mode || (initial.profile || !schedules.length ? 'adhoc' : 'schedule');
    let scheduleId = initial.scheduleId || schedules[0]?.id || '';
    let accounts = initial.profile ? [initial.profile] : [];
    let tasks = [...(initial.tasks || [])];
    const edits = new Map();
    const controls = new Map();
    const expanded = {};
    const global = snapshot.settings?.configuration || {};
    const defaults = (name) => accountPolicyDefaults(global, profiles.find((p) => p.name === name)?.configuration);
    const overrides = () => tasks.reduce((all, task) => accountPolicyDefaults(all, edits.get(task)), {});
    const settings = el('div', { class: 'list' });
    let combination = 'queue';
    let label = initial.label || '';
    let interruptible = true;
    let trigger = initial.afterScheduleId ? 'hook' : 'now';
    let after = initial.afterScheduleId || timed[0]?.id || '';
    let priority = 'auto';
    let date = shanghaiDateTime(now() + 30 * 60);
    let changed = false;
    const body = el('div', { class: 'list dispatch-form' });
    const summary = el('div', { class: 'dispatch-summary', role: 'status' });
    const submit = el('button', { type: 'button', class: 'btn primary' });
    function markChanged() {
      changed = true;
      body.closest('.drawer')?.setAttribute('data-dirty', '');
    }
    function tabs(values, current, set) {
      return el(
        'div',
        { class: 'tabs' },
        values.map(([key, text]) =>
          el(
            'button',
            {
              type: 'button',
              class: `tab ${current === key ? 'active' : ''}`,
              'aria-pressed': String(current === key),
              onClick: () => {
                if (key === current) return;
                markChanged();
                set(key);
                render();
              },
            },
            text,
          ),
        ),
      );
    }
    const selected = () => schedules.find((s) => s.id === scheduleId);
    function targetName(name) {
      const dev = profiles.find((p) => p.name === name)?.deviceName;
      return dev && dev !== name ? `${name}（${dev}）` : name;
    }
    function preview() {
      const names = new Set();
      const visited = new Set();
      const warnings = new Set();
      const changes = mode === 'adhoc' ? overrides() : {};
      const describe = (node) => {
        if (!node) return '';
        if (node.kind === 'atom') {
          const { account: name, tasks } = node;
          const enabled = profiles.some((p) => p.name === name);
          if (enabled) {
            names.add(name);
            const policy = accountPolicyDefaults(defaults(name), changes);
            for (const warning of executionWarnings(name, tasks, policy)) warnings.add(warning);
          }
          return `${targetName(name)}${enabled ? '' : '（已停用）'} · ${tasks.map(taskShort).join(' + ')}`;
        }
        if (node.kind === 'ref') {
          if (visited.has(node.schedule)) return '@' + node.schedule;
          visited.add(node.schedule);
          return describe(schedules.find((s) => s.id === node.schedule));
        }
        return (node.items || []).map(describe).join(node.kind === 'queue' ? ' / ' : ' → ');
      };
      const text =
        mode === 'schedule'
          ? describe(selected())
          : accounts
              .map((account) => describe({ kind: 'atom', account, tasks }))
              .join(combination === 'seq' ? ' → ' : ' / ');

      const when =
        trigger === 'at'
          ? `预约一次 · ${date.replace('T', ' ') || '待选择'} 上海时间`
          : trigger === 'hook'
            ? `${due(after) ? fmtShortTime(due(after)) : '待选择'}「${after}」结束后运行一次`
            : '立即提交一次';
      summary.replaceChildren(
        el('strong', { text: when }),
        el('div', { text: text || '请选择账号和任务' }),
        ...[...warnings].map((warning) => el('div', { class: 'text-warn', text: warning })),
      );
      submit.textContent = trigger === 'at' ? '确认预约' : trigger === 'hook' ? '登记衔接' : '提交执行';
      submit.disabled =
        (mode === 'schedule' ? !selected() : !accounts.length || !tasks.length) ||
        !names.size ||
        (trigger === 'hook' && !due(after));
    }
    function render() {
      const currentFocus = body.contains(document.activeElement) ? document.activeElement.textContent : null;
      clear(body);
      body.append(
        tabs(
          [
            ['schedule', '已保存日程'],
            ['adhoc', '临时任务'],
          ],
          mode,
          (key) => {
            mode = key;
          },
        ),
      );
      body.append(
        el('div', { class: 'field-label', text: '何时执行' }),
        tabs(
          [
            ['now', '立即执行'],
            ['at', '指定时间'],
            ['hook', '一次性衔接'],
          ],
          trigger,
          (key) => {
            trigger = key;
          },
        ),
      );
      if (trigger === 'at') {
        body.append(
          field(
            '预约时间（上海时间，只执行一次）',
            el('input', {
              type: 'datetime-local',
              class: 'input',
              required: true,
              min: nextMinute(now()),
              step: '60',
              value: date,
              onInput: (e) => {
                date = e.target.value;
                preview();
              },
            }),
          ),
          el('div', { class: 'card-sub', text: '到点后入队。若后台未运行，重启后补跑，可在控制台取消预约。' }),
        );
      }
      if (trigger === 'hook') {
        body.append(
          timed.length
            ? field(
                '跟在哪个班次之后',
                options(
                  timed.map((s) => [s.id, `${s.id} · ${due(s.id) ? fmtShortTime(due(s.id)) : '请同步班次'}`]),
                  after,
                  (v) => {
                    after = v;
                    preview();
                  },
                ),
              )
            : el('div', { class: 'empty', text: '没有启用的定时日程。可改用「指定时间」。' }),
        );
        body.append(el('div', { class: 'field-help', text: '推迟本班会一起推迟衔接。跳过本班会取消衔接，授权不会留给下一班。' }));
      }
      body.append(el('div', { class: 'divider' }));
      if (mode === 'schedule') {
        if (!schedules.length) {
          body.append(el('div', { class: 'empty', text: '暂无已保存日程。可切换到临时任务。' }));
        } else {
          body.append(
            field(
              '选择日程',
              options(
                schedules.map((s) => [s.id, s.id]),
                scheduleId,
                (id) => {
                  scheduleId = id;
                  preview();
                },
              ),
            ),
            el('div', { class: 'card-sub', text: '本次单独运行，原定班次及其一次性衔接不变。' }),
          );
        }
      } else {
        body.append(
          field(
            '选择账号',
            profiles.length
              ? el(
                  'div',
                  { class: 'chips' },
                  profiles.map((p) => {
                    const active = accounts.includes(p.name);
                    return el(
                      'button',
                      {
                        type: 'button',
                        class: `task-chip ${active ? 'selected' : ''}`,
                        'aria-pressed': String(active),
                        onClick: () => {
                          if (!validateFields(settings)) return;
                          // A change in recipients requires a fresh one-time consent.
                          const investment = edits.get('roguelike');
                          if (investment?.roguelike?.theme) setPath(investment, 'roguelike.allow_abandon', false);
                          else if (investment?.roguelike?.allow_abandon) deletePath(investment, 'roguelike.allow_abandon');
                          accounts = active ? accounts.filter((n) => n !== p.name) : [...accounts, p.name];
                          controls.clear();
                          render();
                        },
                      },
                      p.name,
                    );
                  }),
                )
              : el('p', { class: 'card-sub', text: '暂无启用的账号，请先在账号配置里启用。' }),
          ),
        );
        if (accounts.length > 1) {
          body.append(
            el('div', { class: 'card-sub account-order', text: `所选顺序　${accounts.join(' → ')}` }),
            field(
              '组合方式',
              options(
                [
                  ['queue', '轮转队列 · 不同设备可并行'],
                  ['seq', '顺序组合 · 严格串行'],
                ],
                combination,
                (v) => {
                  combination = v;
                  preview();
                },
              ),
            ),
          );
        }
        function updateSettings() {
          settings.replaceChildren();
          if (tasks.length) settings.append(el('div', {
            class: 'field-help',
            text: accounts.length > 1
              ? `下方以 ${accounts[0]} 为例。本次改动用于全部所选账号，未改动项各自继承。`
              : '本次改动仅用于这次提交。未改动项在任务开始时继承账号和全局策略。',
          }));
          for (const task of tasks) {
            if (!edits.has(task)) edits.set(task, {});
            // Reuse the controls so an invalid draft is never lost when switching tabs or adding tasks.
            if (!controls.has(task)) {
              controls.set(task, taskSettings(task, edits.get(task), defaults, expanded, () => {
                markChanged();
                preview();
              }, accounts));
            }
            settings.append(controls.get(task));
          }
        }
        updateSettings();
        body.append(
          taskPicker(tasks, (v) => {
            for (const task of tasks) {
              if (v.includes(task)) continue;
              edits.delete(task);
              controls.delete(task);
              delete expanded[task];
            }
            tasks = v;
            updateSettings();
            preview();
          }),
          settings,
          el(
            'div',
            { class: 'form-grid' },
            field(
              '显示名称（可选）',
              el('input', {
                class: 'input',
                value: label,
                placeholder: '例如 临时作战',
                onInput: (e) => {
                  label = e.target.value;
                },
              }),
            ),
            interruptibleToggle(interruptible, (value) => {
              interruptible = value;
            }),
          ),
        );
      }
      if (trigger !== 'hook') {
        body.append(
          field(
            '入队方式',
            options(
              [
                ['auto', '自动 · 遵循任务的打断设置'],
                ['preempt', '优先 · 可打断允许让位的任务'],
                ['tail', '排在队尾'],
              ],
              priority,
              (v) => {
                priority = v;
              },
            ),
          ),
        );
      }
      preview();
      if (currentFocus)
        Array.from(body.querySelectorAll('button'))
          .find((b) => b.textContent === currentFocus)
          ?.focus({ preventScroll: true });
    }
    body.addEventListener('input', markChanged);
    body.addEventListener(
      'click',
      (ev) => {
        if (ev.target.closest('.task-chip, .order-controls button')) markChanged();
      },
      true,
    );
    submit.addEventListener(
      'click',
      withBusyButton(submit, async () => {
        if (!validateFields(body)) return;
        if (appState.configError || appState.summary?.revision !== snapshot.revision) {
          toast('配置已变化，请关闭此窗口后重新核对任务。', 'err');
          return;
        }
        const params = { expected_revision: snapshot.revision };
        if (mode === 'schedule') {
          if (!selected()) return;
          params.schedule_id = scheduleId;
        } else {
          if (!accounts.length || !tasks.length) return;
          const changes = overrides();
          const items = accounts.map((account) => {
            const node = { kind: 'atom', account, tasks };
            if (Object.keys(changes).length) node.policy = changes;
            // A later change to an inherited theme must not transfer consent to a different exploration.
            if (changes.roguelike?.allow_abandon && !changes.roguelike.theme) {
              const theme = defaults(account).roguelike?.theme || businessDefaults['roguelike.theme'];
              node.policy = { ...changes, roguelike: { ...changes.roguelike, theme } };
            }
            return node;
          });
          params.node = items.length === 1 ? items[0] : { kind: combination, items };
          params.label = label.trim() || `${accounts.join(',')} · ${tasks.map(taskShort).join('+')}`;
          params.interruptible = interruptible;
        }
        if (trigger === 'hook') {
          if (!due(after)) return;
          params.after_schedule_id = after;
          params.expected_slot = due(after);
        } else {
          if (trigger === 'at') {
            const at = parseShanghaiTime(date);
            if (!at || at <= now()) {
              toast('预约时间应晚于当前上海时间。', 'err');
              return;
            }
            params.scheduled_at = at;
          }
          if (priority !== 'auto') params.preempt = priority === 'preempt';
        }
        body.inert = true;
        try {
          const res = await callIdempotent('schedule.run', params, 'sched-run');
          closeDrawer();
          const when = res?.run?.scheduled_at || params.scheduled_at;
          toast(
            trigger === 'hook'
              ? `已登记在 ${after} 之后执行`
              : trigger === 'at'
                ? `已预约 ${fmtShortTime(when)}（上海时间）`
                : '已提交调度任务',
            'ok',
          );
          await appState.refreshAll();
        } catch (err) {
          toast(`提交失败：${err.message}`, 'err');
        } finally {
          body.inert = false;
        }
      }),
    );
    render();
    openDrawer({
      title: '快速调度',
      subtitle: '手动任务独立运行，不替代每日班次。',
      body,
      beforeDismiss: () =>
        !body.inert &&
        (!changed ||
          confirmDialog({
            title: '放弃本次调度？',
            message: '当前选择还未提交。',
            confirmText: '放弃',
            danger: true,
          })),
      footer: [
        summary,
        el('button', { type: 'button', class: 'btn', onClick: window.PlannerUI.dismissDrawer }, '取消'),
        submit,
      ],
    });
  }

  window.PlannerViewsDispatch = { openDispatchDrawer, openPostponeModal };
})();

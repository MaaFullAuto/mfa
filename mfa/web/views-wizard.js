(() => {
  'use strict';

  const {
    el,
    toast,
    openDrawer,
    closeDrawer,
    dismissDrawer,
    confirmDialog,
    validateFields,
    interruptibleToggle,
    clockList,
    taskPicker,
    policyEditor,
  } = window.PlannerUI;
  const { call, callIdempotent } = window.PlannerRpc;
  const { taskShort, accountPolicyDefaults, executionWarnings, deepClone, settingsPatch } = window.PlannerSchema;

  const section = (title, ...nodes) =>
    el('div', { class: 'field' }, el('label', { class: 'field-label', text: title }), ...nodes);
  const hint = (text) => el('div', { class: 'card-sub', text });
  const select = (entries, current, change) =>
    el(
      'select',
      { class: 'select', onChange: (e) => change(e.target.value) },
      entries.map(([value, text]) => el('option', { value, selected: current === value, text })),
    );

  function open(app) {
    let snapshot = app.summary;
    if (!snapshot?.revision || app.configError || app.status?.config_valid === false) {
      toast('请先同步并确认配置可用。', 'err');
      return;
    }
    if (
      app.accountDirty ||
      app.schedulesDirty ||
      app.settingsDirty ||
      app.accountSaving ||
      app.schedulesSaving ||
      app.settingsSaving
    ) {
      toast('请先保存或放弃账号、日程和设置中的草稿，再打开向导。', 'warn');
      return;
    }
    const cfg = () => snapshot.settings.configuration;
    const devices = () => cfg().devices || snapshot.settings.devices || [];
    const steps = ['添加账号', '配置策略', '添加日程'];
    const stage = [0, 0, 1, 2, 2];
    const body = el('div', { class: 'list wizard' });
    const foot = el('div', { class: 'wizard-actions' });
    const panel = el('div', { class: 'list' });
    const message = el('div', { role: 'alert', class: 'input-error' });
    const progress = el('ol', { class: 'wizard-progress' });
    body.append(progress, panel, message);
    let busy = false,
      step = 0,
      changed = false,
      saved = false,
      committed = false;
    let deviceName = devices()[0]?.name || '',
      newDeviceMode = 'resident',
      manualName = '',
      profileName = '',
      newName = '',
      auth = null;
    let id = '',
      times = ['08:00'],
      tasks = ['rewards'],
      interruptible = true;
    let globalPolicy = false;
    let confirmBack = null;
    let policyReceipt = '';
    let savedResult = '';
    const button = (text, action, cls = '') =>
      el(
        'button',
        {
          type: 'button',
          class: 'btn ' + cls,
          onClick: async () => {
            if (busy) return;
            busy = true;
            message.textContent = '';
            try {
              const pending = action();
              if (pending && validateFields(panel, { silent: true })) panel.inert = foot.inert = true;
              await pending;
            } catch (err) {
              message.textContent = err.message;
              message.scrollIntoView({ block: 'nearest' });
            } finally {
              panel.inert = foot.inert = busy = false;
            }
          },
        },
        text,
      );

    // Each save advances the revision. A later conflict must never overwrite another editor.
    async function save(method, params) {
      snapshot = await call(method, { ...params, expected_revision: snapshot.revision });
      committed = true;
      app.summary = snapshot;
      await app.refreshAll({ background: true });
    }
    const peers = () =>
      snapshot.profiles.filter((p) => (p.deviceName || p.configuration?.device || p.name) === deviceName);
    const existing = () => peers().find((p) => p.name === profileName && p.enabled);
    const markChanged = () => {
      changed = true;
      body.closest('.drawer')?.setAttribute('data-dirty', '');
    };
    body.addEventListener('input', markChanged);
    function render(index) {
      step = index;
      confirmBack = null;
      progress.replaceChildren(
        ...steps.map((title, i) =>
          el('li', {
            class: i < stage[step] ? 'done' : i === stage[step] ? 'current' : '',
            'aria-current': i === stage[step] ? 'step' : null,
            text: `${i + 1}　${title}`,
          }),
        ),
      );
      message.textContent = '';
      panel.replaceChildren();
      foot.replaceChildren();
      if (saved) {
        panel.append(el('h3', { class: 'card-title', text: '日程已保存' }), hint(savedResult));
        foot.append(button('完成', closeDrawer, 'primary'));
      } else {
        if (step === 0)
          foot.append(el('button', { type: 'button', class: 'btn', onClick: dismissDrawer }, '稍后配置'));
        else
          foot.append(
            button('上一步', async () => {
              if (!confirmBack || (await confirmBack())) render(step - 1);
            }),
          );
        [deviceStep, accountStep, policyStep, scheduleStep, reviewStep][step]();
      }
      const drawer = body.closest('.drawer');
      if (drawer) {
        body.parentElement.scrollTop = 0;
        drawer.focus({ preventScroll: true });
      }
    }

    function deviceStep() {
      const known = devices();
      const extra = (app.emulators || []).filter(
        (inst) => inst.name && !known.some((d) => d.name === inst.name || (d.instance || d.name) === inst.name),
      );
      const choices = [
        ...known.map((d) => [
          d.name,
          `${d.name} · 已配置${d.instance && d.instance !== d.name ? ' · ' + d.instance : ''}`,
        ]),
        ...extra.map((inst) => [inst.name, `${inst.name} · ${inst.running ? '在线' : '已关闭'} · 新设备`]),
        ['', '手动输入 MuMu 实例名'],
      ];
      if (!choices.some(([name]) => name === deviceName) || (!deviceName && !manualName))
        deviceName = choices[0][0];
      const input = el('input', {
        class: 'input',
        value: manualName,
        required: true,
        onInput: (e) => {
          manualName = e.target.value.trim();
        },
      });
      const manual = section('实例名', input);
      const mode = el('div', { class: 'list' });
      function toggleManual() {
        manual.hidden = input.disabled = Boolean(deviceName);
        const current = known.find((d) => d.name === deviceName);
        const options = [['resident', '常驻（默认）'], ['on_demand', '按需启停']];
        mode.replaceChildren(
          current
            ? hint(`此实例${current.mode === 'on_demand' ? '按需启停' : '常驻'}。可在系统配置中更改。`)
            : section('运行模式', select(options, newDeviceMode, (value) => { newDeviceMode = value; })),
          hint('共用实例的账号共享运行模式。常驻实例随后台启动。按需启停会在日程前 5 分钟预热，任务结束空闲 5 分钟后关闭实例，包括你手动打开的实例。'),
        );
      }
      toggleManual();
      panel.append(
        el('h3', { class: 'card-title', text: '选择游戏所在的模拟器' }),
        hint('向导会分步保存。新设备只在点击「使用此设备」后添加。已保存的步骤在退出后仍然保留。'),
        section(
          'MuMu 实例',
          select(choices, deviceName, (name) => {
            deviceName = name;
            newDeviceMode = 'resident';
            toggleManual();
          }),
        ),
        manual,
        mode,
        app.readErrors['emulator.list']
          ? hint('探测失败，请检查 MuMu 安装目录。可以使用已配置设备或手动输入实例名。')
          : hint(`探测到 ${app.emulators.length} 个实例。若有多套 MuMu 安装，可在「设置 → 系统配置」中指定路径。`),
        el(
          'div',
          { class: 'btn-group' },
          button(
            '重新探测',
            async () => {
              app.emulators = await call('emulator.list', {});
              app.emulatorsLoaded = true;
              delete app.readErrors['emulator.list'];
              render(0);
            },
            'sm',
          ),
        ),
      );
      foot.append(
        button(
          '使用此设备',
          async () => {
            if (!validateFields(panel)) return;
            const name = deviceName || manualName;
            if (!name) throw Error('请填写 MuMu 实例名。');
            if (!known.some((d) => d.name === name)) {
              const device = { name, type: 'mumu', instance: name };
              if (newDeviceMode === 'on_demand') device.mode = newDeviceMode;
              const root = extra.find((i) => i.name === name)?.transport?.root;
              if (root) device.path = root;
              await save('settings.save', { settings: { devices: [...known, device] } });
            }
            if (name !== deviceName || !existing()) {
              profileName = '';
              auth = null;
            }
            deviceName = name;
            profileName = existing()?.name || peers().find((p) => p.enabled)?.name || '';
            render(1);
          },
          'primary',
        ),
      );
    }

    function accountStep() {
      const profile = existing();
      const ready = Boolean(
        profile?.savedAuthPath && (profile.characterUid || profile.configuration?.character_uid),
      );
      const account = el('input', {
        class: 'input',
        value: newName,
        required: true,
        autocomplete: 'off',
        placeholder: '例如 main',
        onInput: (e) => {
          newName = e.target.value.trim();
          e.target.setCustomValidity('');
          auth = null;
          update();
        },
      });
      const authStatus = el('div', { class: 'card-sub', role: 'status' });
      const authButton = button('认证并选择角色', () => {
        if (!profile) {
          account.setCustomValidity(
            !newName
              ? '请填写账号名'
              : snapshot.profiles.some((p) => p.name.toLowerCase() === newName.toLowerCase())
                ? '账号名已存在，请选择已有账号或更改名称'
                : '',
          );
          if (!validateFields(panel)) return;
        }
        const name = profile?.name || newName;
        window.PlannerViewsAccounts.openAuthModal(name, Boolean(profile), async (res, chosen) => {
          if (!body.isConnected || step !== 1) return;
          if (!res.staged_auth_token) {
            await app.refreshAll({ background: true });
            if (app.summary?.revision !== snapshot.revision || app.configError) {
              message.textContent = '配置已变更，请退出后重新打开向导。';
              return;
            }
          }
          auth = {
            uid: String(res.selected_uid || chosen?.uid || ''),
            token: res.staged_auth_token,
            nick: chosen?.nick_name,
          };
          markChanged();
          update();
        });
      });
      const next = button(
        ready ? '使用此账号' : '保存账号并继续',
        async () => {
          if (!ready && !auth?.uid) return;
          const name = profile?.name || newName;
          if (!ready && auth.token) {
            const config = profile
              ? { ...profile.configuration }
              : { name, enabled: true, client: 'Official', device: deviceName };
            await save('profile.save', {
              originalName: profile?.name || null,
              copyFrom: null,
              profile: { ...config, character_uid: auth.uid },
              savedAuthPath: profile?.savedAuthPath || null,
              stagedAuthToken: auth.token,
            });
          }
          if (!snapshot.profiles.some((p) => p.name === name && p.enabled))
            throw Error('账号尚未保存，请重新认证。');
          if (profileName !== name || !id) {
            id = name + '-日常';
            for (let i = 2; snapshot.schedules.some((s) => s.id === id); i++) id = name + '-日常-' + i;
          }
          profileName = name;
          auth = null;
          globalPolicy = false;
          policyReceipt = '';
          render(2);
        },
        'primary',
      );
      function update() {
        next.disabled = !ready && !auth?.uid;
        authStatus.textContent = ready
          ? `已保存凭据 · 官服 UID ${profile.characterUid || profile.configuration.character_uid}`
          : auth
            ? `${auth.nick || '官服角色'} · UID ${auth.uid}${auth.token ? ' · 待保存，认证在 15 分钟内有效' : ''}`
            : '认证后请核对角色。保存后账号名和绑定角色不可更改。';
      }
      panel.append(el('h3', { class: 'card-title', text: `绑定官服账号 · ${deviceName}` }));
      const available = peers().filter((p) => p.enabled);
      const switchAccount = (name) => {
        if (profileName === name) return;
        profileName = name;
        newName = '';
        auth = null;
        id = '';
        tasks = ['rewards'];
        times = ['08:00'];
        interruptible = true;
        render(1);
      };
      if (available.length) {
        const tab = (label, active, value) =>
          el(
            'button',
            {
              type: 'button',
              class: 'tab' + (active ? ' active' : ''),
              'aria-pressed': String(active),
              onClick: () => switchAccount(value),
            },
            label,
          );
        panel.append(
          el(
            'div',
            { class: 'tabs' },
            tab('新建账号', !profile, ''),
            tab('已有账号', Boolean(profile), profileName || available[0].name),
          ),
        );
        if (profile)
          panel.append(
            section(
              '使用账号',
              select(
                available.map((p) => [p.name, p.name]),
                profileName,
                switchAccount,
              ),
            ),
          );
      }
      if (!profile) {
        panel.append(section('新账号名', account));
        panel.append(hint('新账号默认关闭第三方寻访上传。可在控制台按游戏分别开启。'));
        if (peers().length)
          panel.append(
            hint(
              `此设备已有账号 ${peers()
                .map((p) => p.name)
                .join('、')}。共用设备时，请确保每个账号都已认证，且各手机号的前三位与后四位组合可区分。`,
            ),
          );
      }
      panel.append(authStatus);
      if (!ready) panel.append(el('div', { class: 'btn-group' }, authButton));
      update();
      foot.append(next);
    }

    function policyStep() {
      const profile = existing();
      const baseline = globalPolicy ? cfg() : profile.configuration;
      const draft = deepClone(baseline);
      const others = snapshot.profiles.filter((p) => p.name !== profileName).map((p) => p.name);
      const audience = others.length
        ? `除 ${profileName} 外，${others.slice(0, 5).join('、')}${others.length > 5 ? ' 等账号' : ''} 也会继承没有单独覆盖的设置。`
        : '以后添加的账号也会继承这些设置。';
      const patch = () => settingsPatch(baseline, draft);
      const modified = () => Object.keys(patch()).length > 0;
      confirmBack = () =>
        (!modified() && validateFields(panel, { silent: true })) ||
        confirmDialog({
          title: '放弃这一步的策略修改？',
          message: '当前策略还没有保存。已保存的账号和设备会保留。',
          confirmText: '放弃修改',
          danger: true,
        });
      const scopeButton = (label, global) => {
        const active = globalPolicy === global;
        const tab = button(label, async () => {
          if (active || !(await confirmBack())) return;
          globalPolicy = global;
          render(2);
        });
        tab.className = 'tab' + (active ? ' active' : '');
        tab.setAttribute('aria-pressed', String(active));
        return tab;
      };
      const next = button(
        '继续添加日程',
        async () => {
          if (!validateFields(panel)) return;
          if (modified()) {
            if (globalPolicy) {
              if (
                !(await confirmDialog({
                  title: '保存全局策略？',
                  message: audience + ' 已有的账号设置优先。',
                  confirmText: '确认保存全局策略',
                }))
              )
                return;
              await save('settings.save', { settings: patch() });
              policyReceipt = '已保存全局策略，账号的单独设置优先。';
            } else {
              await save('profile.save', {
                originalName: profile.name,
                profile: draft,
                savedAuthPath: profile.savedAuthPath || null,
              });
              policyReceipt = `已保存 ${profileName} 的账号策略，其他账号保持原样。`;
            }
          }
          render(3);
        },
        'primary',
      );
      panel.append(
        el('h3', { class: 'card-title', text: '这次设置对谁生效？' }),
        el('div', { class: 'tabs' }, scopeButton('仅 ' + profileName, false), scopeButton('全局默认', true)),
        hint(globalPolicy ? audience : '展开要调整的项目，未覆盖的选项沿用全局设置。无需修改时可直接继续。'),
        policyEditor({
          target: draft,
          defaults: globalPolicy ? snapshot.policyDefaults : cfg(),
          scope: globalPolicy ? 'global' : 'account:' + profileName,
          guidance: {
            库存保持: '希望保留多少材料、龙门币和技能书？',
            作战与理智: '选择补库存的顺序与刷图关卡。',
            活动与商店: '活动商店有哪些物品不兑换？',
            基建与加工: '选择排班文件，设置换班和加工方式。',
            九色鹿因果加工: '指定垫刀材料的使用顺序。',
            '公招、信用与奖励': '设置招募优先级、购买顺序和要领的奖励。',
            专项与核心参数: '设置集成战略主题、投资和作业要求。',
          },
          onChange: () => {
            markChanged();
            next.textContent = !modified()
              ? '继续添加日程'
              : globalPolicy
                ? '保存全局策略并继续'
                : '保存账号策略并继续';
          },
        }),
      );
      foot.append(next);
    }

    function scheduleStep() {
      const name = el('input', {
        class: 'input',
        value: id,
        required: true,
        onInput: (e) => {
          id = e.target.value.trim();
          e.target.setCustomValidity('');
        },
      });
      const infrast = accountPolicyDefaults(cfg(), existing()?.configuration).infrast;
      const configured = infrast?.file || (infrast?.plans && Object.keys(infrast.plans).length === 4);
      panel.append(
        el('h3', { class: 'card-title', text: `为 ${profileName} 安排一个日程` }),
        section('日程名称', name),
        section(
          '每天的时间',
          clockList(times, (values) => {
            times = values;
          }),
        ),
        interruptibleToggle(interruptible, (value) => {
          interruptible = value;
        }),
        taskPicker(tasks, (values) => {
          tasks = values;
          markChanged();
        }),
        hint(
          configured
            ? '已配置基建排班，可按需添加换班任务。'
            : '未指定排班文件，添加基建换班后将使用 MaaCore 自动换班。',
        ),
      );
      foot.append(
        button(
          '核对设置',
          async () => {
            name.setCustomValidity(
              !id ? '请填写日程名称' : snapshot.schedules.some((s) => s.id === id) ? '该日程名称已存在' : '',
            );
            if (!validateFields(panel)) return;
            if (!tasks.length) throw Error('请至少选择一项任务。');
            render(4);
          },
          'primary',
        ),
      );
    }

    function reviewStep() {
      const policy = accountPolicyDefaults(cfg(), existing()?.configuration);
      panel.append(
        el('h3', { class: 'card-title', text: '核对日程' }),
        el(
          'div',
          { class: 'dispatch-summary' },
          el('strong', { text: id }),
          el('div', { text: `${profileName} · ${deviceName} · ${tasks.map(taskShort).join(' → ')}` }),
          el('div', {
            text: `${times.length ? '每天 ' + times.join('、') + '（上海时间）' : '仅手动运行'} · ${interruptible ? '可打断' : '不可打断'}`,
          }),
          ...executionWarnings(profileName, tasks, policy).map((text) => el('div', { class: 'text-warn', text })),
        ),
        hint(policyReceipt || '沿用已保存的账号和全局策略。'),
        el('h3', { class: 'card-title', text: '保存后如何执行？' }),
        hint('仅保存会创建日程，保留时间，暂不启用。'),
        hint('保存并试跑一次会立即提交真实游戏任务，定时保持关闭。'),
      );
      if (times.length) panel.append(hint('启用定时会从下个时刻开始，每天按所选时间执行。'));
      const finish = async (mode) => {
        if (saved) return;
        const schedule = {
          id,
          kind: 'atom',
          account: profileName,
          tasks,
          times,
          interruptible,
          enabled: mode === 'daily',
        };
        await save('planning.save', { schedules: [...snapshot.schedules, schedule] });
        saved = true;
        body.closest('.drawer')?.removeAttribute('data-dirty');
        savedResult =
          mode === 'daily'
            ? `已启用「${id}」，每天 ${times.join('、')} 按上海时间触发。`
            : `「${id}」未启用定时。可以到日程编排中修改。`;
        if (mode === 'trial') {
          savedResult = '日程已保存，正在提交试跑…';
          render(4);
          try {
            await callIdempotent(
              'schedule.run',
              { schedule_id: id, expected_revision: snapshot.revision },
              'run',
            );
            savedResult = '已提交一次试跑。可在控制台查看执行状态，定时保持关闭。';
          } catch (err) {
            savedResult = `试跑未确认，请先查看控制台记录，避免重复提交。${err.message}`;
          }
          await app.refreshAll({ background: true });
        }
        render(4);
      };
      foot.append(
        button('仅保存', () => finish('save'), 'primary'),
        button('保存并试跑一次', () => finish('trial')),
      );
      if (times.length) foot.append(button('启用定时', () => finish('daily')));
    }

    openDrawer({
      title: '配置向导',
      subtitle: '从模拟器和角色开始，按需调整策略，再安排每天的任务。',
      body,
      footer: foot,
      beforeDismiss: async () => {
        if (busy) return false;
        if (!changed || saved) return true;
        return confirmDialog({
          title: '退出向导？',
          message: (committed ? '已保存的步骤会保留。' : '') + '尚未保存的输入将丢失。',
          confirmText: '退出向导',
        });
      },
    });
    render(0);
  }

  window.PlannerWizard = { open };
})();

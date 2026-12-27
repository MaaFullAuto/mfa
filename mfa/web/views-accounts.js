(() => {
  'use strict';

  const {
    el,
    icon,
    toast,
    openModal,
    closeModal,
    confirmDialog,
    showSaveError,
    withBusyButton,
    policyEditor,
  } = window.PlannerUI;
  const { deepClone } = window.PlannerSchema;
  const { call } = window.PlannerRpc;

  function characterLabel(ch) {
    const name = String(ch.nick_name || '').trim();
    const uid = String(ch.uid);
    return `${name && name !== uid ? name : '官服角色'} · UID ${uid}`;
  }

  // Credentials stay on the daemon until the matching profile save consumes the ticket.
  function openAuthModal(profileName, isExisting, onDone) {
    const phone = el('input', {
      class: 'input mono',
      type: 'tel',
      autofocus: true,
      inputmode: 'numeric',
      autocomplete: 'off',
      pattern: '[0-9]{11}',
      required: true,
      placeholder: '11 位手机号',
    });
    const password = el('input', {
      class: 'input',
      type: 'password',
      autocomplete: 'off',
      required: true,
    });
    const body = el(
      'form',
      { class: 'list', id: 'skland-login' },
      el('div', {
        class: 'card-sub',
        text: '登录失效时会使用手机号和密码重新登录。凭据含明文密码，保存在数据目录下的 auth/<账号名>.json，请妥善保管。凭据不会写入日志或配置。',
      }),
      el('label', { class: 'field' }, el('span', { class: 'field-label', text: '手机号' }), phone),
      el('label', { class: 'field' }, el('span', { class: 'field-label', text: '密码' }), password),
    );
    const submitBtn = el('button', { class: 'btn primary', type: 'submit', form: body.id }, '开始认证');
    const submit = withBusyButton(submitBtn, async () => {
      const credentials = {
        profile: profileName,
        phone: phone.value.trim(),
        password: password.value,
        existing: Boolean(isExisting),
      };
      body.inert = true;
      try {
        const res = await call('account.authenticate', credentials);
        if (!body.isConnected) return;
        const characters = Array.isArray(res.characters) ? res.characters : [];
        const chosen = characters.find((ch) => String(ch.uid) === String(res.selected_uid));
        if (res.pending_selection || res.staged_auth_token) {
          if (!characters.length || (!res.pending_selection && !chosen)) {
            throw new Error('未获取到可核对的官服角色，请重新认证');
          }
          closeModal();
          openCharacterPickerModal(profileName, characters, chosen, async (selected) => {
            if (!res.pending_selection) return res;
            return call('account.authenticate', { ...credentials, selected_uid: String(selected.uid) });
          }, onDone);
          return;
        }
        closeModal();
        await onDone(res, chosen);
      } catch (err) {
        toast(`认证失败：${err.message}`, 'err');
      } finally {
        body.inert = false;
      }
    });
    body.addEventListener('submit', (ev) => {
      ev.preventDefault();
      submit();
    });
    openModal({
      title: `森空岛登录认证 · ${profileName}`,
      body,
      footer: [
        el('button', { class: 'btn', type: 'button', onClick: closeModal }, '取消'),
        submitBtn,
      ],
    });
  }

  function openCharacterPickerModal(profileName, characters, selected, authenticate, onDone) {
    let chosen = selected;
    const confirmBtn = el('button', {
      class: 'btn primary',
      type: 'button',
      disabled: !chosen,
    }, '确认绑定');
    const cancelBtn = el('button', { class: 'btn', type: 'button', onClick: closeModal }, '取消');
    const body = el(
      'div',
      { class: 'list' },
      el('p', {
        class: 'm-0',
        text: `请核对账号「${profileName}」的官服角色。首次保存后只能重新认证同一角色，博士改名不影响绑定。`,
      }),
      characters.map((ch) =>
        el(
          'label',
          { class: 'toggle' },
          el('input', {
            type: 'radio',
            name: 'skland-character',
            value: ch.uid,
            checked: ch === chosen,
            disabled: Boolean(selected),
            onChange: () => {
              chosen = ch;
              confirmBtn.disabled = false;
            },
          }),
          el('span', { text: characterLabel(ch) }),
        ),
      ),
      el('span', {
        class: 'card-sub',
        text: '已有账号若没有未保存的修改，确认后立即绑定。新建账号或有未保存修改时，需保存账号才能生效。',
      }),
    );
    confirmBtn.addEventListener('click', withBusyButton(confirmBtn, async () => {
      if (!chosen) return;
      body.inert = true;
      cancelBtn.disabled = true;
      try {
        const res = await authenticate(chosen);
        if (!body.isConnected) return;
        if (String(res.selected_uid) !== String(chosen.uid)) {
          throw new Error('返回角色与所选角色不一致，请重新认证');
        }
        closeModal();
        await onDone(res, chosen);
      } catch (err) {
        toast(`绑定角色失败：${err.message}`, 'err');
      } finally {
        body.inert = false;
        cancelBtn.disabled = false;
      }
    }));
    openModal({
      title: `确认绑定角色 · ${profileName}`,
      body,
      footer: [cancelBtn, confirmBtn],
    });
  }

  function renderAccounts(appState) {
    const summary = appState.summary || {};
    const profiles = summary.profiles || [];
    const orphans = summary.orphanProfiles || [];
    const declaredDevices =
      (summary.settings && Array.isArray(summary.settings.devices) && summary.settings.devices) ||
      (summary.settings &&
        summary.settings.configuration &&
        Array.isArray(summary.settings.configuration.devices) &&
        summary.settings.configuration.devices) ||
      [];
    const globalDefaults = summary.settings?.configuration || {};

    const rev = summary.revision || null;
    const layout = el('div', {
      class: 'master-detail',
      dataset: { saving: 'accountSaving' },
      inert: appState.accountSaving,
      'aria-busy': appState.accountSaving,
    });
    const withAccountLock = (save) =>
      window.PlannerUI.withEditorLock(appState, 'accountSaving', layout, save);
    const goToDevices = () => {
      if (!window.PlannerUI.validateFields(layout)) return;
      window.location.hash = 'settings/system';
    };
    const devicePeers = (draft) => {
      const device = String(draft.device || draft.name || '').trim().toLowerCase();
      return profiles
        .filter((p) => p.name !== appState.accountOrigName &&
          String(p.deviceName || p.name).trim().toLowerCase() === device)
        .map((p) => p.name);
    };
    const sharedDeviceHint = (peers) =>
      `与「${peers.join('、')}」共用设备。每个档案（含未启用账号）都需用手机号认证，且手机号前三位和后四位的组合应能区分各账号。缺少手机号或号码无法区分时，同设备的其他账号也可能无法运行。`;
    const clonedLimits = (draft) => {
      if (!appState.accountCopyFrom) return [];
      return ['medicine', 'stone'].flatMap((key) => {
        const own = draft.core?.Fight?.[key];
        const value = own ?? globalDefaults.core?.Fight?.[key];
        if (value == null) return [];
        const label = key === 'stone' ? '碎石' : '普通理智药';
        return [`${own == null ? '全局继承' : '随档案复制'} · ${label} core.Fight.${key} = ${value}`];
      });
    };

    const loadDraft = (prof) => {
      const cfg = deepClone(
        prof.configuration || {
          name: prof.name,
          enabled: prof.enabled,
          character_uid: prof.characterUid || undefined,
          device: prof.deviceName || undefined,
          client: prof.client || 'Official',
        },
      );
      if (!cfg.device && prof.deviceName) cfg.device = prof.deviceName;
      if (!cfg.character_uid && prof.characterUid) cfg.character_uid = prof.characterUid;
      delete cfg.character;
      delete cfg.emulator;
      delete cfg.schemes;
      appState.accountDraft = cfg;
      appState.accountDraftRev = rev;
      appState.accountOrigName = prof.name;
      appState.accountCopyFrom = null;
      appState.accountCreating = false;
      appState.accountSavedAuthPath = null;
      appState.accountStagedAuthToken = null;
      appState.accountDirty = false;
    };

    let currentProf = null;
    if (!appState.accountCreating) {
      currentProf = profiles.find((p) => p.name === appState.selectedAccount);
      // Keep an edited draft even if another client renamed or deleted the account.
      if (!currentProf && !appState.accountDirty) {
        currentProf = profiles[0];
        appState.selectedAccount = currentProf ? currentProf.name : null;
        appState.accountDraft = null;
      }
      if (currentProf && (!appState.accountDraft || (!appState.accountDirty && appState.accountDraftRev !== rev))) {
        loadDraft(currentProf);
      }
    }

    let saveBar = null;
    const showDirty = () => {
      appState.accountDirty = true;
      if (saveBar) saveBar.classList.remove('hidden');
    };

    const confirmDiscard = () =>
      confirmDialog({
        title: '放弃未保存的账号修改？',
        message: '继续会丢弃当前账号草稿。取消可返回继续编辑。',
        confirmText: '放弃修改',
        danger: true,
      });

    const startCreate = async (copyFromProf = null) => {
      if (!declaredDevices.length) return goToDevices();
      if (!window.PlannerUI.validateFields(layout)) return;
      if (appState.accountDirty && !(await confirmDiscard())) return;
      appState.accountCreating = true;
      appState.accountOrigName = null;
      appState.accountCopyFrom = copyFromProf ? copyFromProf.name : null;
      appState.accountSavedAuthPath = null;
      appState.accountStagedAuthToken = null;
      const base = copyFromProf
        ? { ...deepClone(copyFromProf.configuration), name: `${copyFromProf.name}-copy` }
        : {
            name: '',
            enabled: true,
            device: (declaredDevices[0] && declaredDevices[0].name) || '',
            client: 'Official',
          };
      delete base.character_uid;
      delete base.character;
      delete base.emulator;
      delete base.schemes;
      delete base.uploads;
      appState.accountDraft = base;
      appState.accountDraftRev = rev;
      appState.accountDirty = true;
      appState.accountTab = 'profile';
      appState.render();
    };

    const saveAccount = (overrides = null) => withAccountLock(async () => {
      const draft = (overrides && overrides.draft) || appState.accountDraft;
      if (!draft || !draft.name || !draft.name.trim()) {
        toast('请填写账号名称', 'err');
        return false;
      }
      const cleaned = deepClone(draft);
      cleaned.name = cleaned.name.trim();
      delete cleaned.schemes;
      delete cleaned.emulator;
      delete cleaned.character;
      if (!cleaned.character_uid) delete cleaned.character_uid;
      if (cleaned.device) cleaned.device = String(cleaned.device).trim();
      if (!cleaned.device) delete cleaned.device;
      if (!Array.isArray(cleaned.themes) || cleaned.themes.length === 0) {
        delete cleaned.themes;
      }

      const savedAuthPath =
        overrides && Object.prototype.hasOwnProperty.call(overrides, 'savedAuthPath')
          ? overrides.savedAuthPath
          : appState.accountSavedAuthPath;
      const stagedAuthToken =
        overrides && Object.prototype.hasOwnProperty.call(overrides, 'stagedAuthToken')
          ? overrides.stagedAuthToken
          : appState.accountStagedAuthToken || null;

      const peers = devicePeers(cleaned);
      if (appState.accountCreating && peers.length && !stagedAuthToken) {
        const proceed = await confirmDialog({
          title: '确认保存尚未认证的共用设备账号？',
          message: sharedDeviceHint(peers),
          confirmText: '仍然保存',
        });
        if (!proceed) return false;
      }
      const savedDraftRef = appState.accountDraft;
      const savedOrigName = appState.accountOrigName;
      try {
        const params = {
          expected_revision: appState.accountDraftRev,
          originalName: appState.accountCreating ? null : appState.accountOrigName,
          copyFrom: appState.accountCreating ? appState.accountCopyFrom : null,
          profile: cleaned,
          savedAuthPath,
          stagedAuthToken,
        };
        await call('profile.save', params);
        // Only reset draft & selection if the user has not switched to editing
        // another account while this save RPC was in flight.
        if (appState.accountDraft === savedDraftRef && appState.accountOrigName === savedOrigName) {
          appState.selectedAccount = cleaned.name;
          appState.accountCreating = false;
          appState.accountDraft = null;
          appState.accountSavedAuthPath = null;
          appState.accountStagedAuthToken = null;
          appState.accountDirty = false;
        }
        toast(`账号「${cleaned.name}」已保存`, 'ok');
        await appState.refreshAll();
        return true;
      } catch (err) {
        showSaveError(err);
        return false;
      }
    });

    // Left rail: Account List
    const leftCard = el(
      'div',
      { class: 'card' },
      el(
        'div',
        { class: 'card-head' },
        el('h3', { class: 'card-title', text: `账号 (${profiles.length})` }),
        el(
          'button',
          { class: 'btn primary xs', type: 'button', disabled: !rev, onClick: () => startCreate(null) },
          icon('plus', 12),
          declaredDevices.length ? '新建' : '前往设备配置',
        ),
      ),
    );

    const accList = el('div', { class: 'list' });
    profiles.forEach((prof) => {
      const active = !appState.accountCreating && appState.selectedAccount === prof.name;
      accList.appendChild(
        el(
          'button',
          {
            type: 'button',
            class: `account-nav-item ${active ? 'active' : ''}`,
            onClick: async () => {
              if (active && !appState.accountDirty) return;
              if (!window.PlannerUI.validateFields(layout)) return;
              if (appState.accountDirty && !(await confirmDiscard())) return;
              appState.selectedAccount = prof.name;
              loadDraft(prof);
              appState.render();
            },
          },
          el(
            'div',
            null,
            el('div', { class: 'fw-600', text: prof.name }),
            el('div', {
              class: 'card-sub mono',
              text: prof.deviceName || prof.name,
            }),
          ),
          el('span', { class: `dot ${prof.enabled ? (prof.savedAuthPath ? 'ok' : 'warn') : ''}` }),
        ),
      );
    });
    leftCard.appendChild(accList);

    if (orphans.length > 0) {
      leftCard.appendChild(el('div', { class: 'divider' }));
      leftCard.appendChild(el('div', { class: 'field-label', text: '孤儿状态数据' }));
      orphans.forEach((name) => {
        leftCard.appendChild(
          el(
            'div',
            { class: 'list-item' },
            el('span', { class: 'mono', text: name }),
            el(
              'button',
              {
                class: 'btn danger xs',
                type: 'button',
                onClick: async () => {
                  const ok = await confirmDialog({
                    title: `清理孤儿状态 · ${name}`,
                    message: '仅移除该账号残留的 SQLite 历史与状态事实，不会删除 auth/ 凭据文件、磁盘执行档案或影响现有账号。',
                    confirmText: '清理',
                    danger: true,
                  });
                  if (!ok) return;
                  try {
                    await withAccountLock(async () => {
                      await call('profile.delete', {
                        name,
                        orphanOnly: true,
                        expected_revision: summary.revision,
                      });
                      toast(`已清理孤儿状态：${name}`, 'ok');
                      await appState.refreshAll();
                    });
                  } catch (err) {
                    toast(err.message, 'err');
                  }
                },
              },
              '清理',
            ),
          ),
        );
      });
    }

    layout.appendChild(leftCard);

    // Right pane: Account Detail
    const right = el('div', { class: 'list' });
    const draft = appState.accountDraft;

    if (!draft) {
      right.appendChild(el('div', {
        class: 'empty',
        text: declaredDevices.length
          ? '请选择左侧账号，或点击「新建」添加账号。'
          : '新建账号前，请先前往设备配置，添加并保存至少一台 MuMu 设备。',
      }));
      layout.appendChild(right);
      return layout;
    }

    const tab = appState.accountTab === 'policy' ? 'policy' : 'profile';
    right.appendChild(
      el(
        'div',
        { class: 'card-head' },
        el(
          'div',
          { class: 'tabs' },
          [
            ['profile', '档案与认证'],
            ['policy', '策略覆盖'],
          ].map(([id, label]) =>
            el(
              'button',
              {
                type: 'button',
                class: `tab ${tab === id ? 'active' : ''}`,
                onClick: () => {
                  if (id === tab || !window.PlannerUI.validateFields(layout)) return;
                  appState.accountTab = id;
                  appState.render();
                },
              },
              label,
            ),
          ),
        ),
        currentProf
          ? el(
              'div',
              { class: 'btn-group' },
              el(
                'button',
                {
                  class: 'btn sm',
                  type: 'button',
                  onClick: () => {
                    if (
                      window.PlannerViewsDashboard &&
                      typeof window.PlannerViewsDashboard.openRunHistoryModal === 'function'
                    ) {
                      window.PlannerViewsDashboard.openRunHistoryModal(appState, currentProf.name);
                    }
                  },
                },
                '执行记录',
              ),
              el('button', { class: 'btn sm', type: 'button', onClick: () => startCreate(currentProf) }, '克隆账号'),
              el(
                'button',
                {
                  class: 'btn danger sm',
                  type: 'button',
                  onClick: async () => {
                    const ok = await confirmDialog({
                      title: `删除账号 ${currentProf.name}`,
                      message: '将移除账号配置、认证文件、历史记录、执行现场及日程中的引用。此操作不可撤销。',
                      confirmText: '确认删除',
                      danger: true,
                    });
                    if (!ok) return;
                    try {
                      await withAccountLock(async () => {
                        await call('profile.delete', {
                          name: currentProf.name,
                          expected_revision: appState.accountDraftRev,
                        });
                        appState.selectedAccount = null;
                        appState.accountDraft = null;
                        appState.accountDirty = false;
                        toast(`已删除账号：${currentProf.name}`, 'ok');
                        await appState.refreshAll();
                      });
                    } catch (err) {
                      toast(err.message, 'err');
                    }
                  },
                },
                '删除账号',
              ),
            )
          : null,
      ),
    );

    const notices = el('div', { class: 'list', role: 'status' });
    const updateNotices = () => {
      const messages = [];
      if (appState.accountCopyFrom) {
        messages.push(`已复制「${appState.accountCopyFrom}」的设备和策略。角色与凭据不会复制，请核对设备并为新账号认证。新账号默认关闭第三方寻访上传。`);
        const limits = clonedLimits(draft);
        if (limits.length) {
          messages.push(`手写参数（只读）：${limits.join('，')}。这些额度按每次作战提交分别生效，请在保存前核对 TOML。`);
        }
      }
      const peers = devicePeers(draft);
      if (peers.length) messages.push(sharedDeviceHint(peers));
      notices.classList.toggle('hidden', !messages.length);
      notices.replaceChildren(...messages.map((text) => el('div', { class: 'alert-item', text })));
    };
    updateNotices();
    right.appendChild(notices);

    if (tab === 'profile') {
      const authBadgeState = () => {
        if (appState.accountStagedAuthToken) {
          return { cls: 'badge accent', text: '已认证（待保存，15分钟内有效）' };
        }
        if ((currentProf && currentProf.savedAuthPath) || appState.accountSavedAuthPath) {
          return { cls: 'badge ok', text: '已保存凭据文件，运行时需验证手机号' };
        }
        return { cls: 'badge warn', text: '运行游戏任务前请用手机号认证' };
      };
      const initialAuthBadge = authBadgeState();
      const authBadge = el('span', {
        class: initialAuthBadge.cls,
        text: initialAuthBadge.text,
      });
      const canAuthNow = () => Boolean((draft.name || '').trim());
      const characterBindText = () => {
        const labels = appState.accountCharacterLabels || {};
        const nick = draft.character_uid
          ? labels[`${(draft.name || '').trim()}:${String(draft.character_uid)}`]
          : null;
        const label = characterLabel({ nick_name: nick, uid: draft.character_uid });
        if (appState.accountStagedAuthToken) {
          return `已选择 ${label}。保存后角色绑定不可修改。`;
        }
        return draft.character_uid
          ? `已绑定 ${label}。重新认证仅限原角色，其他角色请新建或克隆账号。`
          : '首次认证将绑定官服角色。多个角色时，请按博士名选择。';
      };
      const characterBindEl = el('div', { class: 'card-sub', text: characterBindText() });
      const syncCharacterBindingText = () => {
        characterBindEl.textContent = characterBindText();
      };
      const authBtn = el(
        'button',
        {
          class: 'btn sm',
          type: 'button',
          disabled: !canAuthNow(),
          onClick: () => {
            if (!canAuthNow() || !window.PlannerUI.validateFields(layout)) return;
            const targetName = draft.name.trim();
            openAuthModal(targetName, !appState.accountCreating, async (res, chosen) => {
              const activeDraft = appState.accountDraft;
              if (activeDraft !== draft || (activeDraft.name || '').trim() !== targetName) {
                return true;
              }
              const savedPath = res && (res.auth_path || res.savedAuthPath) ? res.auth_path || res.savedAuthPath : null;
              const stagedToken = res && res.staged_auth_token ? String(res.staged_auth_token) : null;
              const selectedUid = (res && res.selected_uid) || (chosen && chosen.uid) || null;
              const labels = appState.accountCharacterLabels || (appState.accountCharacterLabels = {});
              const labelKey = selectedUid ? `${targetName}:${String(selectedUid)}` : null;

              if (selectedUid) {
                if (!stagedToken) {
                  appState.accountSavedAuthPath = savedPath;
                  appState.accountStagedAuthToken = null;
                  activeDraft.character_uid = String(selectedUid);
                  if (chosen && chosen.nick_name && labelKey) labels[labelKey] = chosen.nick_name;
                  syncCharacterBindingText();
                  syncAuthControls();
                  toast(`森空岛认证成功：${targetName}`, 'ok');
                  await appState.refreshAll();
                  return true;
                }
                if (appState.accountCreating || appState.accountDirty) {
                  appState.accountSavedAuthPath = savedPath;
                  appState.accountStagedAuthToken = stagedToken;
                  activeDraft.character_uid = String(selectedUid);
                  if (chosen && chosen.nick_name && labelKey) labels[labelKey] = chosen.nick_name;
                  showDirty();
                  toast(`已选择角色「${(chosen && chosen.nick_name) || '官服角色'}」，请保存账号后生效`, 'ok');
                  appState.render();
                  return true;
                } else {
                  // Auto-save clean existing draft using a temporary copy so Busy/Conflict
                  // or modal cancellation never leaves staged UID/token behind in the live draft.
                  const tempDraft = deepClone(activeDraft);
                  tempDraft.character_uid = String(selectedUid);
                  const ok = await saveAccount({
                    draft: tempDraft,
                    savedAuthPath: savedPath,
                    stagedAuthToken: stagedToken,
                  });
                  if (ok) {
                    if (chosen && chosen.nick_name && labelKey) labels[labelKey] = chosen.nick_name;
                    toast(`已绑定角色「${(chosen && chosen.nick_name) || '官服角色'}」`, 'ok');
                    return true;
                  }
                  return false;
                }
              }
              return false;
            });
          },
        },
        '森空岛登录认证',
      );
      const syncAuthControls = () => {
        authBtn.disabled = !canAuthNow();
        const badge = authBadgeState();
        authBadge.className = badge.cls;
        authBadge.textContent = badge.text;
      };

      let prevTrimmedName = (draft.name || '').trim();
      right.appendChild(
        el(
          'div',
          { class: 'card' },
          el('h3', {
            class: 'card-title',
            text: appState.accountCreating ? '新建账号档案' : `基本档案 · ${draft.name}`,
          }),
          el('div', {
            class: 'card-sub',
            text: '账号启用并认证后，森空岛每日自动签到。第三方寻访上传默认关闭，可在控制台按游戏分别授权。',
          }),
          el('div', { class: 'divider' }),
          el(
            'div',
            { class: 'form-grid' },
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '账号标识（文件名）' }),
              el('input', {
                class: 'input mono',
                value: draft.name || '',
                disabled: !appState.accountCreating,
                placeholder: '例如 doctor',
                onInput: (ev) => {
                  const nextRaw = ev.target.value;
                  const nextTrimmed = nextRaw.trim();
                  const oldTrimmed = prevTrimmedName;
                  draft.name = nextRaw;
                  prevTrimmedName = nextTrimmed;
                  if (appState.accountCreating && nextTrimmed !== oldTrimmed) {
                    const prevUid = draft.character_uid;
                    if (prevUid && appState.accountCharacterLabels && oldTrimmed) {
                      delete appState.accountCharacterLabels[`${oldTrimmed}:${String(prevUid)}`];
                    }
                    delete draft.character_uid;
                    appState.accountSavedAuthPath = null;
                    appState.accountStagedAuthToken = null;
                    syncCharacterBindingText();
                  }
                  syncAuthControls();
                  showDirty();
                },
              }),
              !appState.accountCreating
                ? el('span', {
                    class: 'field-help',
                    text: '账号标识创建后不可修改；如需换名请点击上方「克隆账号」后再删除旧账号',
                  })
                : null,
            ),
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '绑定设备（config.toml [[devices]]）' }),
              (() => {
                const currentDevice = (draft.device || '').trim();
                const matchedDevice = declaredDevices.some(
                  (d) => String(d.name || '').toLowerCase() === currentDevice.toLowerCase(),
                );
                if (declaredDevices.length === 0) {
                  return el(
                    'div',
                    { class: 'alert-item' },
                    el('span', {
                      text: '尚未声明设备，请前往「设置 → 系统配置」添加或扫描 MuMu 设备。',
                    }),
                    el(
                      'button',
                      {
                        class: 'btn xs primary',
                        type: 'button',
                        onClick: goToDevices,
                      },
                      '前往设备配置',
                    ),
                  );
                }
                return el(
                  'select',
                  {
                    class: 'select mono',
                    value: currentDevice,
                    onChange: (ev) => {
                      draft.device = ev.target.value.trim() || undefined;
                      updateNotices();
                      showDirty();
                    },
                  },
                  !matchedDevice
                    ? el('option', {
                        value: currentDevice,
                        selected: true,
                        text: currentDevice
                          ? `${currentDevice}（未在 [[devices]] 中声明）`
                          : '请选择已声明的设备…',
                      })
                    : null,
                  declaredDevices.map((dev) =>
                    el('option', {
                      value: dev.name,
                      selected:
                        currentDevice.toLowerCase() === String(dev.name || '').toLowerCase(),
                      text:
                        dev.instance && dev.instance !== dev.name
                          ? `${dev.name}（${dev.type || 'mumu'} · ${dev.instance}）`
                          : `${dev.name}（${dev.type || 'mumu'}）`,
                    }),
                  ),
                );
              })(),
            ),
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '森空岛游戏角色绑定' }),
              characterBindEl,
            ),
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '客户端类型' }),
              draft.client != null && draft.client !== 'Official'
                ? el('div', {
                    class: 'alert-item',
                    text: `当前值「${draft.client}」不受支持。仅支持简中官服，请在账号配置文件中将 client 改为 Official。`,
                  })
                : el('div', { text: '官服（Official，当前仅支持简中官服）' }),
            ),
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '主界面主题（可选，关闭游戏前自动恢复）' }),
              el('input', {
                class: 'input',
                value: Array.isArray(draft.themes) ? draft.themes.join(', ') : '',
                placeholder: '例如 孤星 或 孤星, 梦乡（填多个时随机切换）',
                onInput: (ev) => {
                  const list = ev.target.value
                    .split(/[,，]/)
                    .map((s) => s.trim())
                    .filter(Boolean);
                  draft.themes = list.length > 0 ? list : undefined;
                  showDirty();
                },
              }),
            ),
          ),
          el('div', { class: 'divider' }),
          el(
            'div',
            { class: 'kv-row' },
            el(
              'label',
              { class: 'toggle' },
              el('input', {
                type: 'checkbox',
                checked: draft.enabled !== false,
                onChange: (ev) => {
                  draft.enabled = ev.target.checked;
                  showDirty();
                },
              }),
              el('span', { text: '启用此账号' }),
            ),
            el('div', { class: 'btn-group' }, authBadge, authBtn),
          ),
        ),
      );
    } else {
      right.appendChild(
        el(
          'div',
          { class: 'card' },
          el('h3', { class: 'card-title', text: '账号级策略覆盖' }),
          el('div', {
            class: 'card-sub',
            text: '未覆盖的字段沿用全局设置。使用「还原继承」删除本层覆盖。列表和数组按整项覆盖，空列表也可能是有效设置。',
          }),
          el('div', { class: 'divider' }),
          policyEditor({
            target: draft,
            defaults: globalDefaults,
            scope: `account:${draft.name || 'new'}`,
            openState: appState.openDetails,
            kvModes: appState.kvModes,
            onChange: () => {
              showDirty();
            },
          }),
        ),
      );
    }

    const saveBtn = el('button', { class: 'btn primary sm', type: 'button' }, '保存账号');
    saveBtn.addEventListener('click', withBusyButton(saveBtn, () => saveAccount()));
    saveBar = el(
      'div',
      { class: `save-bar ${appState.accountDirty ? '' : 'hidden'}` },
      el('span', { text: appState.accountCreating ? '正在创建新账号，确认后将写入 profiles/ 目录' : '当前账号有未保存的修改' }),
      el(
        'div',
        { class: 'btn-group' },
        el(
          'button',
          {
            class: 'btn sm',
            type: 'button',
            onClick: () => {
              appState.accountDraft = null;
              appState.accountCreating = false;
              appState.accountSavedAuthPath = null;
              appState.accountStagedAuthToken = null;
              appState.accountDirty = false;
              appState.render();
            },
          },
          '放弃修改',
        ),
        saveBtn,
      ),
    );
    right.appendChild(saveBar);

    layout.appendChild(right);
    return layout;
  }

  window.PlannerViewsAccounts = { renderAccounts, openAuthModal };
})();

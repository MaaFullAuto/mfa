(() => {
  'use strict';

  const {
    el,
    clear,
    icon,
    toast,
    openDrawer,
    closeDrawer,
    confirmDialog,
    showSaveError,
    withBusyButton,
    interruptibleToggle,
    clockList,
    validateFields,
    withEditorLock,
    openModal,
    closeModal,
    dismissDrawer,
    taskPicker,
  } = window.PlannerUI;
  const { deepClone, taskShort } = window.PlannerSchema;
  const { call } = window.PlannerRpc;

  const KIND_LABELS = {
    atom: { label: '单个账号', cls: 'accent', hint: '依次完成所选任务' },
    queue: { label: '轮转队列', cls: 'ok', hint: '依次查找就绪任务，不同设备可并行' },
    seq: { label: '顺序组合', cls: 'warn', hint: '前项结束后才执行下一项' },
    ref: { label: '引用日程', cls: '', hint: '引用另一个命名日程' },
  };

  function newAtom(profile) {
    return { kind: 'atom', account: profile?.name || '', tasks: ['rewards'] };
  }

  function summarizeNode(node) {
    if (!node) return '(空)';
    switch (node.kind) {
      case 'atom': {
        const tasks = (node.tasks || []).map(taskShort).join('+');
        return `${node.account || '?'}(${tasks || '无任务'})`;
      }
      case 'ref':
        return `@${node.schedule || '?'}`;
      case 'seq':
        return (node.items || []).map(summarizeNode).join(' + ');
      case 'queue':
        return `[${(node.items || []).map(summarizeNode).join(', ')}]`;
      default:
        return '?';
    }
  }

  function defToNode(def) {
    if (def.kind === 'atom') {
      const node = { kind: 'atom', account: def.account || '', tasks: [...(def.tasks || [])] };
      return node;
    }
    if (def.kind === 'ref') {
      return { kind: 'ref', schedule: def.schedule || '' };
    }
    return { kind: def.kind, items: deepClone(def.items || []) };
  }

  function applyNodeToDef(def, node) {
    delete def.account;
    delete def.tasks;
    delete def.policy;
    delete def.schedule;
    delete def.items;
    def.kind = node.kind;
    if (node.kind === 'atom') {
      def.account = node.account || '';
      def.tasks = [...(node.tasks || [])];
    } else if (node.kind === 'ref') {
      def.schedule = node.schedule || '';
    } else {
      def.items = deepClone(node.items || []);
    }
  }

  function renderPlanning(appState) {
    const summary = appState.summary || {};
    const profiles = summary.profiles || [];
    const rev = summary.revision || null;

    if (!appState.schedulesDraft || (!appState.schedulesDirty && appState.schedulesDraftRev !== rev)) {
      appState.schedulesDraft = deepClone(summary.schedules || []);
      appState.schedulesDraftRev = rev;
      appState.schedulesOrigIds = new Set((summary.schedules || []).map((s) => s.id));
      appState.schedulesRenames = {};
      appState.schedulesDirty = false;
    }

    const schedules = appState.schedulesDraft;
    const draftRev = appState.schedulesDraftRev;
    const origIds = appState.schedulesOrigIds || new Set();
    const renames = appState.schedulesRenames || {};
    const container = el('div', { class: 'list' });

    if (appState.schedulesSaving) {
      container.inert = true;
      container.dataset.saving = 'schedulesSaving';
    }

    const rewriteRefs = (node, fromId, toId) => {
      if (!node || typeof node !== 'object') return;
      if (node.kind === 'ref' && node.schedule === fromId) {
        node.schedule = toId;
      } else if (Array.isArray(node.items)) {
        node.items.forEach((child) => rewriteRefs(child, fromId, toId));
      }
    };

    const recordRename = (oldId, newId) => {
      if (!oldId || !newId || oldId === newId) return;
      let folded = false;
      for (const [orig, cur] of Object.entries(renames)) {
        if (cur === oldId) {
          if (orig === newId) delete renames[orig];
          else renames[orig] = newId;
          folded = true;
          break;
        }
      }
      if (!folded && origIds.has(oldId)) {
        renames[oldId] = newId;
      }
      schedules.forEach((s) => {
        if (s.kind === 'ref' && s.schedule === oldId) s.schedule = newId;
        else if (Array.isArray(s.items)) s.items.forEach((child) => rewriteRefs(child, oldId, newId));
      });
    };

    const dropRenameFor = (deletedId) => {
      for (const [orig, cur] of Object.entries(renames)) {
        if (orig === deletedId || cur === deletedId) {
          delete renames[orig];
        }
      }
    };

    const markDirty = () => {
      // A drawer or delete confirmation can outlive a refresh of the list.
      appState.schedulesDraft = schedules;
      appState.schedulesDraftRev = draftRev;
      appState.schedulesOrigIds = origIds;
      appState.schedulesRenames = renames;
      appState.schedulesDirty = true;
      appState.render();
    };

    const saveSchedules = async () => {
      try {
        const params = {
          expected_revision: appState.schedulesDraftRev,
          schedules,
        };
        if (Object.keys(renames).length > 0) {
          params.schedule_renames = renames;
        }
        await call('planning.save', params);
        appState.schedulesDraft = null;
        appState.schedulesRenames = {};
        appState.schedulesDirty = false;
        toast('日程编排已保存', 'ok');
        await appState.refreshAll();
      } catch (err) {
        showSaveError(err);
      }
    };

    const openScheduleDrawer = (existing, idx) => {
      const isNew = idx == null;
      const origId = existing ? existing.id : null;
      const item = existing
        ? deepClone(existing)
        : {
            id: '',
            enabled: true,
            times: [],
            interruptible: false,
            ...newAtom(profiles.length === 1 ? profiles[0] : null),
          };
      item.times = Array.isArray(item.times) ? [...item.times] : [];
      let rootNode = defToNode(item);

      const otherIds = () =>
        schedules
          .map((s) => s.id)
          .filter((id) => id && id !== origId && id !== item.id);

      const body = el('div', { class: 'list' });

      let original;
      function hasChanges() {
        return original !== JSON.stringify([item, rootNode]) || !validateFields(body, { silent: true });
      }
      function trackChanges() {
        body.closest('.drawer')?.toggleAttribute('data-dirty', hasChanges());
      }
      body.addEventListener('input', trackChanges);
      body.addEventListener('click', trackChanges);

      const renderNodeEditor = (node, onReplace, onRemove, depth = 0) => {
        const box = el('div', {
          class: depth > 0 ? 'tree-node-card' : 'card',
        });

        const header = el(
          'div',
          { class: 'card-head' },
          el(
            'div',
            { class: 'btn-group' },
            el(
              'select',
              {
                class: 'select',
                value: node.kind,
                onChange: (ev) => {
                  const nextKind = ev.target.value;
                  ev.target.value = node.kind;
                  if (!validateFields(body) || nextKind === node.kind) return;
                  const replace = (replacement) => {
                    onReplace(replacement);
                    renderForm();
                    trackChanges();
                  };
                  if (nextKind === 'seq' || nextKind === 'queue') {
                    replace({ kind: nextKind, items: node.items || [node] });
                    return;
                  }
                  const choices = [];
                  function collect(item) {
                    if (item.kind === nextKind) choices.push(item);
                    else item.items?.forEach(collect);
                  }
                  collect(node);
                  if (node.items?.length === 1 && node.items[0].kind === nextKind) {
                    replace(node.items[0]);
                    return;
                  }
                  const select = el('select', { class: 'select', 'aria-label': '要保留的任务' },
                    choices.map((child, i) => el('option', { value: i, text: `${i + 1}. ${summarizeNode(child)}` })));
                  openModal({
                    title: '更改为' + KIND_LABELS[nextKind].label,
                    body: el('div', { class: 'list' },
                      choices.length ? '选择要保留的任务。其余内容将从草稿移除。' :
                        '更改后将清空当前内容，请重新选择目标。', choices.length ? select : null),
                    footer: [
                      el('button', { type: 'button', class: 'btn', onClick: closeModal }, '取消'),
                      el('button', { type: 'button', class: 'btn danger', onClick: () => {
                        closeModal();
                        replace(choices[select.value] || (nextKind === 'atom' ? newAtom() : { kind: 'ref', schedule: '' }));
                      } }, choices.length ? '保留所选任务' : '清空并更改'),
                    ],
                  });
                },
              },
              ['atom', 'queue', 'seq', 'ref'].map((k) =>
                el('option', {
                  value: k,
                  selected: node.kind === k,
                  text: `${KIND_LABELS[k].label} · ${KIND_LABELS[k].hint}`,
                }),
              ),
            ),
          ),
          onRemove
            ? el(
                'button',
                {
                  class: 'btn danger xs',
                  type: 'button',
                  onClick: () => {
                    if (!validateFields(body)) return;
                    onRemove();
                    renderForm();
                  },
                },
                '移除',
              )
            : null,
        );
        box.appendChild(header);

        if (node.kind === 'atom') {
          const accountValid = profiles.some((p) => p.name === node.account);
          box.appendChild(
            el(
              'div',
              { class: 'field mt-8' },
              el('label', { class: 'field-label', text: '账号' }),
              el(
                'select',
                {
                  class: 'select',
                  value: node.account || '',
                  onChange: (ev) => {
                    if (!validateFields(box)) {
                      ev.target.value = node.account;
                      return;
                    }
                    node.account = ev.target.value;
                  },
                },
                !accountValid
                  ? el('option', {
                      value: node.account || '',
                      selected: true,
                      text: node.account ? `${node.account}（账号不存在）` : '请选择账号…',
                    })
                  : null,
                profiles.map((p) =>
                  el('option', { value: p.name, selected: p.name === node.account, text: `${p.name}（${p.deviceName || p.name}）` }),
                ),
              ),
            ),
          );
          box.appendChild(
            el(
              'div',
              { class: 'mt-8' },
              taskPicker(node.tasks || [], (next) => {
                node.tasks = next;
              }),
            ),
          );
        } else if (node.kind === 'ref') {
          const ids = otherIds();
          const refValid = ids.includes(node.schedule);
          box.appendChild(
            el(
              'div',
              { class: 'field mt-8' },
              el('label', { class: 'field-label', text: '引用目标日程 ID' }),
              ids.length > 0
                ? el(
                    'select',
                    {
                      class: 'select mono',
                      value: node.schedule || '',
                      onChange: (ev) => {
                        node.schedule = ev.target.value;
                      },
                    },
                    !refValid
                      ? el('option', {
                          value: node.schedule || '',
                          selected: true,
                          text: node.schedule ? `${node.schedule}（目标不存在）` : '请选择目标日程…',
                        })
                      : null,
                    ids.map((id) =>
                      el('option', { value: id, selected: id === node.schedule, text: id }),
                    ),
                  )
                : el('input', {
                    class: 'input mono',
                    value: node.schedule || '',
                    placeholder: '先创建被引用的子日程',
                    onInput: (ev) => {
                      node.schedule = ev.target.value.trim();
                    },
                  }),
            ),
          );
        } else {
          const items = node.items || (node.items = []);
          const listWrap = el('div', { class: 'list mt-8' });
          items.forEach((child, ci) => {
            const rowWrap = el('div', { class: 'list' });
            const moveBar = el(
              'div',
              { class: 'btn-group ml-auto' },
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  disabled: ci === 0,
                  onClick: () => {
                    if (!validateFields(body)) return;
                    [items[ci - 1], items[ci]] = [items[ci], items[ci - 1]];
                    renderForm();
                  },
                },
                '上移',
              ),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  disabled: ci === items.length - 1,
                  onClick: () => {
                    if (!validateFields(body)) return;
                    [items[ci + 1], items[ci]] = [items[ci], items[ci + 1]];
                    renderForm();
                  },
                },
                '下移',
              ),
            );
            rowWrap.appendChild(moveBar);
            rowWrap.appendChild(
              renderNodeEditor(
                child,
                (nextChild) => {
                  items[ci] = nextChild;
                },
                () => {
                  items.splice(ci, 1);
                },
                depth + 1,
              ),
            );
            listWrap.appendChild(rowWrap);
          });
          box.appendChild(listWrap);
          box.appendChild(
            el(
              'div',
              { class: 'btn-group mt-8' },
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => {
                    if (!validateFields(body)) return;
                    const unused =
                      profiles.find((p) => !items.some((x) => x.kind === 'atom' && x.account === p.name)) ||
                      profiles[0];
                    items.push(newAtom(unused));
                    renderForm();
                  },
                },
                icon('plus', 12),
                '添加账号',
              ),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => {
                    if (!validateFields(body)) return;
                    items.push({ kind: 'ref', schedule: otherIds()[0] || '' });
                    renderForm();
                  },
                },
                icon('plus', 12),
                '引用',
              ),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => {
                    if (!validateFields(body)) return;
                    items.push({
                      kind: 'queue',
                      items: profiles[0] ? [newAtom(profiles[0])] : [],
                    });
                    renderForm();
                  },
                },
                icon('plus', 12),
                '轮转队列',
              ),
              el(
                'button',
                {
                  class: 'btn xs',
                  type: 'button',
                  onClick: () => {
                    if (!validateFields(body)) return;
                    items.push({
                      kind: 'seq',
                      items: profiles[0] ? [newAtom(profiles[0])] : [],
                    });
                    renderForm();
                  },
                },
                icon('plus', 12),
                '顺序组合',
              ),
            ),
          );
        }

        return box;
      };

      const renderForm = () => {
        clear(body);
        body.appendChild(
          el(
            'div',
            { class: 'form-grid' },
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '日程 ID' }),
              el('input', {
                class: 'input mono',
                value: item.id,
                placeholder: '例如 shift / daily_round / complete',
                onInput: (ev) => {
                  ev.target.setCustomValidity('');
                  item.id = ev.target.value.trim();
                },
              }),
            ),
            el(
              'div',
              { class: 'field' },
              el('label', { class: 'field-label', text: '调度属性' }),
              el(
                'div',
                { class: 'list' },
                el(
                  'label',
                  { class: 'toggle' },
                  el('input', {
                    type: 'checkbox',
                    checked: item.enabled !== false,
                    onChange: (ev) => {
                      item.enabled = ev.target.checked;
                    },
                  }),
                  el('span', { text: '启用此日程' }),
                ),
                interruptibleToggle(Boolean(item.interruptible), (value) => {
                  item.interruptible = value;
                }),
              ),
            ),
          ),
        );

        body.appendChild(
          el(
            'div',
            { class: 'field' },
            el('label', {
              class: 'field-label',
              text: '每日触发时间',
            }),
            clockList(item.times, (times) => { item.times = times; }),
          ),
        );

        body.appendChild(el('div', { class: 'divider' }));
        body.appendChild(el('div', { class: 'field-label', text: '账号与执行顺序' }));
        body.appendChild(
          renderNodeEditor(
            rootNode,
            (nextRoot) => {
              rootNode = nextRoot;
            },
            null,
            0,
          ),
        );
      };

      const apply = () => {
        const id = body.querySelector('input');
        const duplicate = schedules.some((s, i) => i !== idx && s.id === item.id);
        id.setCustomValidity(!item.id ? '请填写日程 ID' : duplicate ? '该日程 ID 已存在，请换一个名称' : '');
        if (!validateFields(body)) return;
        const check = (node) => {
          if (node.kind === 'atom') {
            if (!profiles.some((p) => p.name === node.account)) return '请为每组任务选择有效账号';
            if (!node.tasks.length) return '请为每个账号添加任务';
          } else if (node.kind === 'ref') {
            if (!otherIds().includes(node.schedule)) return '请选择有效的引用日程';
          } else if (!node.items?.length) return '组合日程至少需要一项任务';
          else return node.items.map(check).find(Boolean);
        };
        const error = check(rootNode);
        if (error) return toast(error, 'err');
        applyNodeToDef(item, rootNode);
        if (!isNew && origId && origId !== item.id) {
          recordRename(origId, item.id);
        }
        if (isNew) schedules.push(item);
        else schedules[idx] = item;
        closeDrawer();
        markDirty();
      };

      renderForm();
      original = JSON.stringify([item, rootNode]);
      openDrawer({
        beforeDismiss: () => !hasChanges() || confirmDialog({
          title: '放弃这次编辑？', message: '本次修改尚未应用到日程草稿。', confirmText: '放弃编辑', danger: true,
        }),
        title: isNew ? '新建日程' : `编辑日程 · ${origId}`,
        subtitle: '应用后还需保存全部日程，才会影响实际执行。',
        body,
        footer: [
          el('button', { class: 'btn', type: 'button', onClick: dismissDrawer }, '取消'),
          el('button', { class: 'btn primary', type: 'button', onClick: apply }, '应用到草稿'),
        ],
      });
    };

    container.appendChild(
      el(
        'div',
        { class: 'section-bar' },
        el(
          'div',
          null,
          el('h2', { class: 'section-title', text: `日程编排 (${schedules.length})` }),
          el('div', {
            class: 'card-sub',
            text: '顺序组合会等前一项结束。轮转队列可在等待重试时继续调度其他任务。',
          }),
        ),
        el(
          'button',
          { class: 'btn primary sm', type: 'button', onClick: () => openScheduleDrawer(null, null) },
          icon('plus', 14),
          '新建日程',
        ),
      ),
    );

    if (schedules.length === 0) {
      container.appendChild(
        el('div', { class: 'empty', text: '尚未定义任何日程。点击「新建日程」创建第一个日程。' }),
      );
    } else {
      const grid = el('div', { class: 'grid-2' });
      schedules.forEach((s, idx) => {
        const km = KIND_LABELS[s.kind] || { label: s.kind, cls: '' };
        const timed = Array.isArray(s.times) && s.times.length > 0;
        const preview = summarizeNode(defToNode(s));
        grid.appendChild(
          el(
            'div',
            { class: 'card' },
            el(
              'div',
              { class: 'card-head' },
              el(
                'div',
                { class: 'btn-group' },
                el('h3', { class: 'card-title mono', text: s.id }),
                el('span', { class: `badge ${km.cls}`, text: km.label }),
                el('span', {
                  class: `badge ${s.interruptible ? 'ok' : ''}`,
                  text: s.interruptible ? '可被打断' : '不可打断',
                }),
                s.enabled === false ? el('span', { class: 'badge warn', text: '已停用' }) : null,
              ),
              el(
                'div',
                { class: 'btn-group' },
                el('button', {
                  class: 'btn primary xs', type: 'button', disabled: appState.schedulesDirty,
                  title: appState.schedulesDirty ? '请先保存修改后再运行' : '选择执行时间',
                  onClick: () => window.PlannerViewsDispatch.openDispatchDrawer(appState, { scheduleId: s.id, revision: draftRev }),
                }, icon('play', 12), '运行一次'),
                el(
                  'button',
                  { class: 'btn xs', type: 'button', onClick: () => openScheduleDrawer(s, idx) },
                  '编辑',
                ),
                el(
                  'button',
                  {
                    class: 'btn danger xs',
                    type: 'button',
                    onClick: async () => {
                      const ok = await confirmDialog({
                        title: `删除日程 ${s.id}`,
                        message: '删除后若其他日程通过 Ref 引用了此 ID，保存时将校验失败。',
                        confirmText: '删除',
                        danger: true,
                      });
                      if (!ok) return;
                      dropRenameFor(s.id);
                      schedules.splice(idx, 1);
                      markDirty();
                    },
                  },
                  '删除',
                ),
              ),
            ),
            el(
              'div',
              { class: 'card-sub mono mt-8' },
              preview,
            ),
            el(
              'div',
              { class: 'chips mt-8' },
              timed
                ? s.times.map((t) => el('span', { class: 'badge accent mono', text: t }))
                : el('span', { class: 'badge', text: '无定时（手动运行或被引用）' }),
            ),
          ),
        );
      });
      container.appendChild(grid);
    }

    if (appState.schedulesDirty) {
      const saveBtn = el('button', { class: 'btn primary sm', type: 'button' }, '保存全部日程');
      saveBtn.addEventListener('click', withBusyButton(saveBtn, () => withEditorLock(appState, 'schedulesSaving', container, saveSchedules)));
      container.appendChild(
        el(
          'div',
          { class: 'save-bar' },
          el('span', { text: '日程编排有未保存的修改' }),
          el(
            'div',
            { class: 'btn-group' },
            el(
              'button',
              {
                class: 'btn sm',
                type: 'button',
                onClick: () => {
                  appState.schedulesDraft = null;
                  appState.schedulesRenames = {};
                  appState.schedulesDirty = false;
                  appState.render();
                },
              },
              '放弃修改',
            ),
            saveBtn,
          ),
        ),
      );
    }

    return container;
  }

  window.PlannerViewsPlanning = { renderPlanning, summarizeNode };
})();

(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';

  const ICONS = {
    gear: 'M10 2h4l.6 2.5 1.6.7 2.2-1.4 2.8 2.8-1.4 2.2.7 1.6L23 11v2l-2.5.6-.7 1.6 1.4 2.2-2.8 2.8-2.2-1.4-1.6.7L14 22h-4l-.6-2.5-1.6-.7-2.2 1.4-2.8-2.8 1.4-2.2-.7-1.6L1 13v-2l2.5-.6.7-1.6-1.4-2.2 2.8-2.8 2.2 1.4 1.6-.7zM12 8a4 4 0 1 0 0 8 4 4 0 1 0 0-8z',
    calendarCheck: 'M6 2h2v2h8V2h2v2h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2zM4 9v11h16V9zm2 5.5 1.5-1.5 3 3 5.8-5.8 1.5 1.5-7.3 7.3z',
    cloudUpload: 'M7 20a6 6 0 0 1-1.2-11.9A7 7 0 0 1 19.4 10 5 5 0 0 1 19 20h-5v-2h5a3 3 0 0 0 0-6h-1.4l-.2-1.4A5.1 5.1 0 0 0 7.5 10H7a4 4 0 0 0 0 8h3v2zm4 1v-8l-2.5 2.5L7 14l5-5 5 5-1.5 1.5L13 13v8z',
    dashboard: 'M3 13h8V3H3v10zm0 8h8v-6H3v6zm10 0h8V11h-8v10zm0-18v6h8V3h-8z',
    calendar: 'M7 2v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2V2h-2v2H9V2H7zm12 8H5v10h14V10z',
    users: 'M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5s-3 1.34-3 3 1.34 3 3 3zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5 5 6.34 5 8s1.34 3 3 3zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5c0-2.33-4.67-3.5-7-3.5zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5z',
    terminal: 'M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zm2.5 4.5L10 13l-3.5 3.5 1.4 1.4L12.8 13 7.9 8.1 6.5 9.5zM13 15h5v2h-5v-2z',
    play: 'M8 5v14l11-7z',
    stop: 'M6 6h12v12H6z',
    bolt: 'M13 2L3 14h7l-1 8 10-12h-7l1-8z',
    refresh: 'M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.75 10h-2.1A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z',
    sun: 'M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zm0-5h-1v3h2V2h-1zm0 17h-1v3h2v-3h-1zM2 11v2h3v-2H2zm17 0v2h3v-2h-3z',
    moon: 'M12 3a9 9 0 1 0 9 9c0-.46-.04-.92-.1-1.36a5.39 5.39 0 0 1-4.4 2.26 5.4 5.4 0 0 1-5.4-5.4c0-1.81.89-3.42 2.26-4.4-.44-.06-.9-.1-1.36-.1z',
    plus: 'M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6V5z',
    close: 'M18.3 5.71L12 12l6.3 6.29-1.41 1.42L10.59 13.4 4.29 19.71 2.88 18.29 9.17 12 2.88 5.71 4.29 4.29l6.3 6.3 6.29-6.3z',
    sliders: 'M4 6h16v2H4V6zm2 5h12v2H6v-2zm3 5h6v2H9v-2z',
    link: 'M3.9 12a5 5 0 0 1 5-5h3v2h-3a3 3 0 0 0 0 6h3v2h-3a5 5 0 0 1-5-5zm6.1 1h4v-2h-4v2zm5.1-6h-3v2h3a3 3 0 0 1 0 6h-3v2h3a5 5 0 0 0 0-10z',
  };

  function icon(name, size = 16) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', String(size));
    svg.setAttribute('height', String(size));
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'currentColor');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('d', ICONS[name] || ICONS.bolt);
    svg.appendChild(path);
    return svg;
  }

  let labelId = 0;
  function el(tag, attrs = null, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, val] of Object.entries(attrs)) {
        if (val == null || val === false) continue;
        if (key === 'className' || key === 'class') {
          node.className = val;
        } else if (key === 'text') {
          node.textContent = String(val);
        } else if (key === 'dataset' && typeof val === 'object') {
          for (const [dk, dv] of Object.entries(val)) {
            if (dv != null) node.dataset[dk] = String(dv);
          }
        } else if (key.startsWith('on') && typeof val === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), val);
        } else if (key === 'checked' || key === 'disabled' || key === 'selected' || key === 'open') {
          node[key] = Boolean(val);
        } else if (key === 'value') {
          node.value = String(val);
        } else {
          node.setAttribute(key, String(val));
        }
      }
    }
    const append = (item) => {
      if (item == null || item === false) return;
      if (Array.isArray(item)) {
        item.forEach(append);
      } else if (item instanceof Node) {
        node.appendChild(item);
      } else {
        node.appendChild(document.createTextNode(String(item)));
      }
    };
    children.forEach(append);
    if (node.classList.contains('field')) {
      const label = node.querySelector(':scope > label.field-label');
      const control = node.querySelector('input:not([type=checkbox]),select,textarea');
      if (label && control && !label.htmlFor && !control.labels?.length) {
        control.id ||= 'field-' + ++labelId;
        label.htmlFor = control.id;
      }
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function toast(message, tone = 'info', durationMs = 3600) {
    const host = document.getElementById('toast-host');
    if (!host) return;
    const item = el(
      'div',
      { class: `toast ${tone}` },
      el('span', { text: message }),
      el(
        'button',
        {
          class: 'btn ghost xs',
          type: 'button',
          onClick: () => item.remove(),
        },
        icon('close', 13),
      ),
    );
    host.appendChild(item);
    window.setTimeout(() => {
      if (item.parentNode) item.remove();
    }, durationMs);
  }

  function validateFields(root, { silent = false } = {}) {
    if (!root) return true;
    const first = root.querySelector('input:invalid, textarea:invalid, select:invalid, [aria-invalid="true"]:not(:disabled)');
    if (!first) return true;
    if (!silent) {
      for (let p = first.parentElement; p && p !== root; p = p.parentElement) {
        if (p.tagName === 'DETAILS') p.open = true;
      }
      first.scrollIntoView({ block: 'center' });
      first.focus({ preventScroll: true });
      first.reportValidity?.();
    }
    return false;
  }

  async function withEditorLock(state, key, root, save) {
    if (state[key] || !validateFields(root)) return false;
    state[key] = true;
    root.dataset.saving = key;
    root.inert = true;
    root.setAttribute('aria-busy', 'true');
    try {
      return await save();
    } finally {
      state[key] = false;
      for (const node of [root, ...document.querySelectorAll(`[data-saving="${key}"]`)]) {
        node.inert = false;
        node.removeAttribute('aria-busy');
        delete node.dataset.saving;
      }
    }
  }

  function interruptibleToggle(checked, onChange) {
    return el('label', { class: 'toggle' },
      el('input', { type: 'checkbox', checked, onChange: (e) => onChange(e.target.checked) }),
      '允许日程和复核打断',
    );
  }

  function clockList(initial, onChange) {
    const times = [...initial].sort();
    const group = el('div', { class: 'clock-list list' });
    const rows = el('div', { class: 'chips' });
    const hint = el('span', { class: 'field-help', role: 'status' });
    function sync() {
      let duplicate = false;
      rows.querySelectorAll('input').forEach((inp, i) => {
        const repeated = Boolean(times[i]) && times.indexOf(times[i]) !== i;
        inp.setCustomValidity(repeated ? '这个时间已添加' : '');
        duplicate ||= repeated;
      });
      hint.textContent = duplicate ? '时间重复，请修改或移除重复项。'
        : times.length ? '每天按上海时间触发，可粘贴多个时刻。' : '没有定时，仅供手动运行或引用。';
      hint.classList.toggle('input-error', duplicate);
      onChange([...times].sort());
    }
    function render() {
      clear(rows);
      times.forEach((time, i) => {
        const input = el('input', {
          type: 'time', required: true, step: '60', class: 'input mono', value: time,
          'aria-label': `每日触发时间 ${i + 1}（上海时间）`,
          onInput: (ev) => { times[i] = ev.target.value; sync(); },
          onPaste: (ev) => {
            ev.preventDefault();
            const parts = ev.clipboardData.getData('text').trim().split(/[\s,，;；]+/)
              .map((s) => s.replace('：', ':').replace(/^(\d):/, '0$1:'));
            if (parts.some((s) => !/^([01]\d|2[0-3]):[0-5]\d$/.test(s))) {
              toast('请粘贴有效的时分，例如 08:00 18:30', 'err');
              return;
            }
            times.splice(i, 1, ...parts);
            times.sort();
            render();
            sync();
          },
        });
        rows.appendChild(el('div', { class: 'clock-entry' }, input, el('button', {
          type: 'button', class: 'btn ghost', 'aria-label': `移除时间 ${time || i + 1}`,
          onClick: () => {
            times.splice(i, 1);
            render();
            sync();
            (rows.querySelectorAll('input')[i] || add).focus();
          },
        }, icon('close', 14))));
      });
    }
    const add = el('button', { type: 'button', class: 'btn sm', onClick: () => {
      if (!validateFields(rows)) return;
      times.push('');
      render();
      sync();
      rows.lastElementChild.querySelector('input').focus();
    } }, icon('plus', 14), '添加时间');
    group.append(rows, el('div', { class: 'btn-group' }, add, hint));
    render();
    sync();
    return group;
  }

  // One drawer may own a modal. The background stays inert until both have closed.
  let activeModalOnClose = null;
  let guardDrawer = null;
  const focusable = 'button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],summary,[tabindex="0"]';
  function syncLayers() {
    const drawer = document.getElementById('drawer-host');
    const modalOpen = document.getElementById('modal-host').classList.contains('open');
    const anyOpen = modalOpen || drawer.classList.contains('open');
    document.getElementById('app').inert = anyOpen;
    drawer.inert = modalOpen;
    document.body.classList.toggle('overlay-open', anyOpen);
  }

  function closeLayer(host) {
    host.classList.remove('open');
    clear(host);
    host.setAttribute('aria-hidden', 'true');
    syncLayers();
    host._opener?.focus({ preventScroll: true });
    host._opener = null;
  }

  function closeDrawer() {
    guardDrawer = null;
    closeLayer(document.getElementById('drawer-host'));
  }

  async function dismissDrawer() {
    if (guardDrawer && !(await guardDrawer())) return;
    closeDrawer();
  }

  function closeModal() {
    const cb = activeModalOnClose;
    activeModalOnClose = null;
    closeLayer(document.getElementById('modal-host'));
    cb?.();
  }

  function openLayer(kind, { title, subtitle, body, footer }, dismiss) {
    const host = document.getElementById(kind + '-host');
    if (!host.classList.contains('open')) host._opener = document.activeElement;
    const panel = el('div', { class: kind, role: 'dialog', 'aria-modal': 'true', 'aria-label': title, tabindex: '-1' },
      el('div', { class: 'overlay-head' },
        el('div', null, el('h3', { class: 'overlay-title', text: title }),
          subtitle ? el('div', { class: 'card-sub', text: subtitle }) : null),
        el('button', { class: 'btn ghost sm', type: 'button', 'aria-label': '关闭', onClick: dismiss }, icon('close', 16))),
      el('div', { class: 'overlay-body' }, body),
      footer ? el('div', { class: 'overlay-foot' }, footer) : null);
    host.replaceChildren(panel);
    host.onclick = (ev) => { if (ev.target === host) dismiss(); };
    host.classList.add('open');
    host.setAttribute('aria-hidden', 'false');
    syncLayers();
    (panel.querySelector('[autofocus]') || panel).focus({ preventScroll: true });
  }

  function openDrawer(options) {
    guardDrawer = options.beforeDismiss || null;
    openLayer('drawer', options, dismissDrawer);
  }

  function openModal(options) {
    activeModalOnClose?.();
    activeModalOnClose = options.onClose || null;
    openLayer('modal', options, closeModal);
  }

  document.addEventListener('keydown', (ev) => {
    if (ev.defaultPrevented || ev.isComposing) return;
    const panel = document.querySelector('.modal-host.open .modal') || document.querySelector('.drawer-host.open .drawer');
    if (!panel) return;
    if (ev.key === 'Escape') {
      ev.preventDefault();
      if (panel.classList.contains('modal')) closeModal();
      else dismissDrawer();
    } else if (ev.key === 'Tab') {
      const nodes = Array.from(panel.querySelectorAll(focusable)).filter((n) => n.getClientRects().length && !n.closest('[inert]'));
      const idx = nodes.indexOf(document.activeElement);
      if (idx < 0 || (ev.shiftKey ? idx === 0 : idx === nodes.length - 1)) {
        ev.preventDefault();
        (ev.shiftKey ? nodes.at(-1) : nodes[0])?.focus();
      }
    }
  });

  function confirmDialog({ title, message, confirmText = '确认', danger = false }) {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        resolve(ok);
      };
      const done = (ok) => {
        activeModalOnClose = null;
        closeModal();
        finish(ok);
      };
      openModal({
        title,
        body: el('p', { class: 'm-0', text: message }),
        onClose: () => finish(false),
        footer: [
          el('button', { class: 'btn', type: 'button', onClick: () => done(false) }, '取消'),
          el(
            'button',
            { class: `btn ${danger ? 'danger' : 'primary'}`, type: 'button', onClick: () => done(true) },
            confirmText,
          ),
        ],
      });
    });
  }

  function showSaveError(err) {
    if (err.code !== 'conflict') {
      toast(`保存失败：${err.message}`, 'err');
      return;
    }
    const reason = /revision changed/.test(err.message)
      ? '配置已在其他位置更改，本次修改未写入。'
      : err.message;
    openModal({
      title: '保存冲突，草稿已保留',
      body: el(
        'div',
        { class: 'list' },
        el('p', { class: 'm-0', text: reason }),
        el('p', {
          class: 'm-0',
          text: '请先备份未保存的修改，再刷新页面加载最新配置，核对后重新编辑并保存。',
        }),
      ),
      footer: el('button', { class: 'btn primary', type: 'button', onClick: closeModal }, '返回编辑'),
    });
  }

  function withBusyButton(btn, fn) {
    return async (...args) => {
      if (btn && btn.dataset.busy === '1') return;
      if (btn) {
        btn.dataset.busy = '1';
        btn.disabled = true;
      }
      try {
        return await fn(...args);
      } finally {
        if (btn) {
          delete btn.dataset.busy;
          btn.disabled = false;
        }
      }
    };
  }

  function policyButton(text, action, label = text, cls = 'btn ghost xs') {
    return el('button', { type: 'button', class: cls, 'aria-label': label, title: label, onClick: action }, text);
  }

  function setIssue(input, message = '') {
    input.setCustomValidity(message);
    input.setAttribute('aria-invalid', String(Boolean(message)));
  }

  function integer(raw, min = 0, max = Number.MAX_SAFE_INTEGER) {
    const n = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isSafeInteger(n) || n < min || n > max) {
      if (max < Number.MAX_SAFE_INTEGER) throw new Error('请输入 ' + min + ' 到 ' + max + ' 之间的整数。');
      throw new Error(min ? '请输入正整数。' : '请输入非负整数。');
    }
    return n;
  }

  // Text keeps an invalid draft (including a lone minus) intact. A number input
  // can expose it as an empty string, which would accidentally clear the override.
  function integerInput(label, value, fallback) {
    return el('input', {
      type: 'text', inputmode: 'numeric', class: 'input mono', 'aria-label': label,
      value: value ?? '', placeholder: fallback ?? '未设置',
    });
  }

  function validStage(stage) {
    if (typeof stage !== 'string') return false;
    if (/^(PR-[A-D]-[12]|(AP|CA|SK)-[1-5]|(CE|LS)-[1-6])$/.test(stage)) return true;
    const match = /^(?:JT|S|R|M)?\d+-([1-9]\d*)$/.exec(stage);
    return Boolean(match && Number(match[1]) <= 4294967295);
  }

  function orderControls(name, index, count, change, ordered = true) {
    const controls = el('span', { class: 'order-controls' });
    const addButton = (glyph, action, delta, disabled) => {
      const button = policyButton(glyph, () => change(index, delta), action + ' ' + name);
      button.disabled = disabled;
      controls.appendChild(button);
    };
    if (ordered) {
      addButton('↑', '上移', -1, index === 0);
      addButton('↓', '下移', 1, index === count - 1);
    }
    addButton('×', '移除', 0, false);
    return controls;
  }

  function focusOrderItem(row, delta, fallback) {
    const buttons = row?.querySelectorAll('.order-controls button');
    const preferred = buttons?.[delta < 0 ? 0 : delta > 0 ? 1 : buttons.length - 1];
    (preferred && !preferred.disabled ? preferred : row?.querySelector('button:not(:disabled)') || fallback)?.focus();
  }

  function reorder(items, index, delta) {
    const [item] = items.splice(index, 1);
    if (delta) items.splice(index + delta, 0, item);
  }

  function orderedPicker(values, groups, onChange, emptyLabel) {
    const items = [...(values || [])];
    const labels = new Map(groups.flatMap(({ options }) => Object.entries(options)));
    const rows = el('ol', { class: 'order-list' });
    const available = el('div', { class: 'picker-group' });
    const wrap = el('div', { class: 'picker-group ordered-picker' }, rows, available);

    const update = (index, delta) => {
      render();
      onChange([...items]);
      focusOrderItem(rows.children[Math.min(index, items.length - 1)], delta, available.querySelector('button'));
    };
    const change = (index, delta) => {
      reorder(items, index, delta);
      update(index + delta, delta);
    };
    const render = () => {
      clear(rows);
      clear(available);
      if (!items.length) rows.appendChild(el('li', { class: 'card-sub', text: emptyLabel }));
      items.forEach((id, index) => {
        const name = labels.get(id) || id;
        rows.appendChild(el('li', { class: 'order-item' },
          el('span', { class: 'order-index', text: index + 1 }),
          el('span', { text: name }),
          orderControls(name, index, items.length, change),
        ));
      });
      for (const { name, options } of groups) {
        const chips = el('div', { class: 'chips' });
        for (const [id, label] of Object.entries(options)) {
          if (items.includes(id)) continue;
          chips.appendChild(policyButton('＋ ' + label, () => {
            items.push(id);
            update(items.length - 1, -1);
          }, '添加 ' + label, 'task-chip'));
        }
        if (chips.childElementCount) available.append(
          el('div', { class: 'picker-group-label', text: name }), chips,
        );
      }
    };
    render();
    return wrap;
  }

  function taskPicker(initialTasks, onChange) {
    const { ROUTINE_TASKS, SPECIAL_TASKS } = window.PlannerSchema;
    const options = (tasks) => Object.fromEntries(tasks.map(({ id, label }) => [id, label]));
    const wrap = orderedPicker(initialTasks, [
      { name: '添加日常任务', options: options(ROUTINE_TASKS) },
      { name: '添加按需专项', options: options(SPECIAL_TASKS) },
    ], onChange, '请选择要执行的任务。');
    wrap.appendChild(el('div', {
      class: 'field-help',
      text: '正常换班包含加工。作战默认自动推关、按周进度安排剿灭、选关刷理智、领取活动任务奖励并兑换商店。日常领奖需单独添加。',
    }));
    return wrap;
  }

  function tagListInput({
    values,
    inheritedValues,
    ordered = false,
    allowDuplicates = false,
    placeholder = '输入或粘贴，用空格、逗号或回车分隔',
    label = placeholder,
    validate = null,
    onChange,
    onDraft = () => {},
  }) {
    const items = [...(values ?? inheritedValues ?? [])];
    const wrap = el('div', { class: 'tag-input-box' });
    wrap.classList.toggle('is-inherited', values === undefined);
    const pills = el('div', { class: 'tag-pills-host' });
    const input = el('input', { type: 'text', class: 'tag-inline-input mono', 'aria-label': label, placeholder });
    const error = el('div', { class: 'policy-error', role: 'alert' });
    wrap.append(pills, input, error);
    let composing = false;

    const check = (next) => {
      const reason = validate?.(next) || '';
      setIssue(input, reason);
      error.textContent = reason;
      return !reason;
    };
    const emit = () => {
      wrap.classList.remove('is-inherited');
      render();
      if (check(items)) onChange([...items]);
      else onDraft();
    };
    const change = (index, delta) => {
      reorder(items, index, delta);
      emit();
      if (input.value && !check([...items, ...split(input.value)])) onDraft();
      focusOrderItem(pills.children[Math.min(index + delta, items.length - 1)], delta, input);
    };
    const render = () => {
      clear(pills);
      items.forEach((item, index) => pills.appendChild(el('span', { class: 'tag-pill mono' },
        el('span', { text: (ordered ? index + 1 + '. ' : '') + String(item) }),
        orderControls(item, index, items.length, change, ordered),
      )));
    };

    const split = (raw) => raw.split(/[\s,，、;；]+/).filter(Boolean);
    const commit = () => {
      if (composing) return;
      const parts = split(input.value);
      if (!parts.length) {
        if (input.value) {
          input.value = '';
          onDraft(!check(items));
        }
        return;
      }
      const next = [...items];
      for (const text of parts) {
        if (allowDuplicates || !next.includes(text)) next.push(text);
      }
      if (!check(next)) {
        onDraft();
        return;
      }
      input.value = '';
      if (next.length === items.length) {
        onDraft(false);
        return;
      }
      items.splice(0, items.length, ...next);
      emit();
    };
    input.addEventListener('compositionstart', () => {
      composing = true;
      setIssue(input, '请完成输入法选字。');
    });
    input.addEventListener('compositionend', () => {
      composing = false;
      if (!input.value) check(items);
      else if (document.activeElement !== input) commit();
      else setIssue(input, '请按回车确认输入。');
    });
    input.addEventListener('input', () => {
      if (composing) return;
      if (!input.value.trim()) check(items);
      else {
        // A save invoked from the keyboard must not submit before blur/Enter.
        setIssue(input, '请按回车确认输入。');
        error.textContent = '';
      }
      onDraft(Boolean(error.textContent));
    });
    input.addEventListener('keydown', (ev) => {
      if (composing || ev.isComposing || ev.keyCode === 229) return;
      if ([' ', 'Enter', ',', '，', '、', ';', '；'].includes(ev.key)) {
        ev.preventDefault();
        commit();
      } else if (ev.key === 'Backspace' && !input.value && items.length) {
        ev.preventDefault();
        items.pop();
        emit();
      }
    });
    input.addEventListener('paste', (ev) => {
      if (composing) return;
      const pasted = ev.clipboardData?.getData('text');
      if (!pasted) return;
      ev.preventDefault();
      input.setRangeText(' ' + pasted.replace(/[\r\n]+/g, ' ') + ' ');
      input.value = input.value.trim();
      commit();
    });
    input.addEventListener('blur', commit);
    wrap.addEventListener('click', (event) => {
      if (event.target === wrap || event.target === pills) input.focus();
    });
    render();
    return wrap;
  }

  function mapValueError(path, value) {
    const count = Number.isSafeInteger(value) && value >= 0;
    switch (path) {
      case 'inventory.materials':
        return count || value === '+inf' ? '' : '请填写非负整数或 +inf。';
      case 'inventory.chips':
        return count ? '' : '芯片目标需为非负整数。';
      case 'infrast.processing.strategy':
        return Array.isArray(value) && value.every((v) => typeof v === 'string' && v.trim())
          ? '' : '请填写材料筛选条件列表。';
      default:
        return '';
    }
  }

  function mapKeyError(key) {
    return !key || key !== key.trim() || /[\x00-\x1f\x7f]/.test(key) || /^\d+$/.test(key)
      ? '请填写名称，不能只填编号或在两端留空。' : '';
  }

  function parseMap(path, raw) {
    if (!raw) return undefined;
    const parsed = JSON.parse(raw);
    if (path === 'inventory.chips' && typeof parsed === 'number') {
      const error = mapValueError(path, parsed);
      if (error) throw new Error(error);
      return parsed;
    }
    if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw new Error('请输入 JSON 对象。');
    for (const [key, value] of Object.entries(parsed)) {
      const error = mapKeyError(key) || mapValueError(path, value);
      if (error) throw new Error(key + '：' + error);
    }
    return parsed;
  }

  function kvMapEditor({
    path, value, inheritedValue, modeStore, modeKey, onChange, onDraft,
  }) {
    const chips = path === 'inventory.chips';
    const materials = path === 'inventory.materials';
    const strategy = path === 'infrast.processing.strategy';
    const merge = materials && inheritedValue !== undefined;
    const effective = () => value ?? inheritedValue;
    const save = (next) => { value = onChange(next); };
    const wrap = el('div', { class: 'kv-editor' });
    const modes = { ...(chips ? { scalar: '统一数量' } : {}), kv: chips ? '按芯片名' : '逐项编辑', json: 'JSON' };
    const defaultMode = chips && typeof effective() !== 'object' ? 'scalar' : 'kv';
    let mode = modeStore[modeKey] || defaultMode;

    const render = () => {
      clear(wrap);
      const tabs = el('div', { class: 'kv-mode-tabs' });
      for (const [id, label] of Object.entries(modes)) {
        const button = policyButton(label, () => {
          if (id === mode || !window.PlannerUI.validateFields(wrap)) return;
          modeStore[modeKey] = mode = id;
          render();
          wrap.querySelector('[aria-pressed="true"]')?.focus();
        }, label, 'btn xs ' + (mode === id ? 'primary' : 'ghost'));
        button.setAttribute('aria-pressed', String(mode === id));
        tabs.appendChild(button);
      }
      wrap.appendChild(tabs);
      if (mode === 'scalar' || mode === 'json') {
        const scalar = mode === 'scalar';
        const inherited = inheritedValue === undefined ? '' : JSON.stringify(inheritedValue, null, 2);
        const input = scalar ? integerInput('所有芯片统一目标', typeof value === 'number' ? value : '',
          typeof inheritedValue === 'number' ? inheritedValue : '输入后替换整表') :
          el('textarea', {
            class: 'textarea mono', 'aria-label': path + ' JSON',
            value: JSON.stringify(value, null, 2) ?? '', placeholder: inherited || '{}',
          });
        const error = el('div', { class: 'policy-error', role: 'alert' });
        input.addEventListener('input', () => {
          const raw = input.value.trim();
          let next;
          try {
            next = scalar && raw ? integer(raw) : parseMap(path, raw);
          } catch (err) {
            error.textContent = err instanceof SyntaxError ? 'JSON 格式有误，请检查引号、逗号和括号。' : err.message;
            setIssue(input, error.textContent);
            onDraft();
            return;
          }
          error.textContent = '';
          setIssue(input);
          save(next);
        });
        wrap.append(input, error);
        return;
      }

      const rows = el('div', { class: 'kv-rows' + (strategy ? ' ordered-rows' : ' compact-grid') });
      const entries = [];
      const commit = () => {
        const map = Object.create(null);
        const seen = new Set();
        let valid = true;
        for (const row of entries) {
          const key = row.key.value;
          const keyError = mapKeyError(key) || (seen.has(key) ? '名称重复，请修改或移除一项。' : '');
          seen.add(key);
          setIssue(row.key, keyError);
          const raw = row.input?.value.trim();
          const inherited = row.locked && !raw && !row.requireCount;
          let next = row.items;
          if (!strategy) {
            if (chips || materials) {
              next = /^\d+$/.test(raw) ? Number(raw) : raw;
            } else next = raw;
          }
          const error = inherited ? '' : mapValueError(path, next);
          if (row.input) setIssue(row.input, error);
          row.error.textContent = keyError || error;
          row.box.classList.toggle('is-inherited', inherited);
          if (row.locked) row.restore.disabled = inherited;
          if (keyError || error || row.box.querySelector('input:invalid')) valid = false;
          else if (!inherited) map[key] = next;
        }
        if (valid) save(merge && !Object.keys(map).length ? undefined : map);
        else onDraft();
      };

      const actions = () => {
        entries.forEach((row, i) => {
          if (row.locked) return;
          row.actions.replaceChildren(orderControls(row.key.value || '本行', i, entries.length, change, strategy));
          if (strategy) row.number.textContent = i + 1;
        });
      };
      const change = (i, delta) => {
        const row = entries[i];
        reorder(entries, i, delta);
        if (delta) rows.insertBefore(row.box, entries[i + delta + 1]?.box || null);
        else row.box.remove();
        actions();
        commit();
        focusOrderItem(entries[Math.min(i + delta, entries.length - 1)]?.actions, delta, add);
      };
      const addRow = (key, val) => {
        const locked = merge && Object.hasOwn(inheritedValue, key);
        const keyLabel = strategy ? '干员名' : chips ? '芯片名' : '材料名';
        const keyInput = el('input', {
          type: 'text', class: 'input mono kv-key', 'aria-label': keyLabel,
          value: key, disabled: locked, placeholder: keyLabel,
        });
        const row = {
          key: keyInput, locked,
          box: el('div', { class: 'kv-row' }),
          number: el('span', { class: 'order-index' }),
          actions: el('span', { class: 'kv-del' }),
          error: el('div', { class: 'policy-error', role: 'alert' }),
        };
        entries.push(row);
        keyInput.addEventListener('input', commit);
        keyInput.addEventListener('change', actions);
        let control;
        if (strategy) {
          row.items = val ?? [];
          control = tagListInput({
            label: '加工材料筛选条件', values: row.items, placeholder: '材料名、T4、T5 或 -材料名',
            onChange: (items) => { row.items = items; commit(); }, onDraft,
          });
          control.classList.add('kv-val-tags');
        } else {
          const fallback = locked ? inheritedValue[key] : null;
          const input = el('input', {
            type: 'text', class: 'input mono kv-val', value: val ?? '',
            'aria-label': keyLabel + '对应的目标',
            placeholder: fallback ?? '数量', inputmode: chips ? 'numeric' : null,
          });
          row.input = input;
          control = input;
          if (materials) {
            const select = el('select', { class: 'select', 'aria-label': '材料库存策略' },
              el('option', { value: 'count', text: '数量' }),
              el('option', { value: '0', text: '不主动补库' }),
              el('option', { value: '+inf', text: '无限补库' }));
            const sync = () => {
              const current = input.value.trim() || String(fallback ?? '');
              select.value = current === '+inf' || current === '0' ? current : 'count';
            };
            sync();
            input.addEventListener('input', () => {
              row.requireCount = false;
              sync();
            });
            select.addEventListener('change', () => {
              row.requireCount = select.value === 'count';
              input.value = row.requireCount ? '' : select.value;
              input.focus();
              commit();
            });
            control = el('div', { class: 'material-value' }, select, input);
          }
          input.addEventListener('input', commit);
          if (locked) {
            row.box.classList.toggle('is-inherited', val === undefined);
            row.restore = policyButton('还原', () => {
              input.value = '';
              input.dispatchEvent(new Event('input'));
              input.focus();
            }, '还原 ' + key + ' 的上级库存');
            row.restore.disabled = val === undefined;
            row.actions.appendChild(row.restore);
          }
        }
        if (strategy) row.box.appendChild(row.number);
        row.box.append(keyInput, control, row.actions, row.error);
        rows.appendChild(row.box);
        return row;
      };

      // Materials inherit per key. Other tables are edited as a full replacement.
      const initial = typeof effective() === 'object' ? effective() : {};
      const keys = merge ? Object.keys({ ...inheritedValue, ...initial }) : Object.keys(initial);
      for (const key of keys) {
        const edited = !merge || (value && Object.hasOwn(value, key));
        addRow(key, edited ? initial[key] : undefined);
      }
      actions();
      const add = policyButton('＋ 添加一行', () => {
        const row = addRow('', undefined);
        if (chips) foot.replaceChildren(add);
        actions();
        commit();
        row.key.focus();
      }, '添加一行', 'btn xs');
      const foot = el('div', { class: 'kv-foot' }, add);
      if (chips && typeof effective() === 'number') foot.appendChild(policyButton('禁用芯片目标', () => {
        if (!window.PlannerUI.validateFields(wrap)) return;
        save({});
        render();
      }));
      wrap.append(rows, foot);
    };

    render();
    return wrap;
  }

  function planFiles({ own, inherited, save, onDraft }) {
    const { planNames } = window.PlannerSchema;
    const wrap = el('div', { class: 'plan-files' });
    const inputs = el('div', { class: 'plan-paths' });
    const error = el('div', { class: 'policy-error', role: 'alert' });
    const fixed = own('infrast.file');
    const plans = own('infrast.plans');
    const parentFile = inherited('infrast.file');
    const parentPlans = inherited('infrast.plans');
    let mode = fixed !== undefined ? 'fixed' : plans === undefined ? '' : Object.keys(plans).length ? 'expert' : 'empty';
    const select = el('select', { class: 'select', 'aria-label': '基建排班方式' },
      el('option', { value: '', text: parentFile || parentPlans ? '继承排班' : 'MaaCore 自动换班（无需文件）' }),
      el('option', { value: 'fixed', text: '固定排班文件' }),
      el('option', { value: 'expert', text: '按库存自动切换四份文件' }),
      mode === 'empty' ? el('option', { value: 'empty', text: '已清空四方案' }) : null);
    select.value = mode;
    const render = () => {
      clear(inputs);
      error.textContent = '';
      if (mode === '' || mode === 'empty') {
        if (parentFile) inputs.appendChild(el('span', { class: 'card-sub', text: '固定排班 · ' + parentFile }));
        else if (!mode && parentPlans) {
          for (const [key, label] of Object.entries(planNames)) {
            if (parentPlans[key]) inputs.appendChild(el('span', { class: 'card-sub', text: label + ' · ' + parentPlans[key] }));
          }
        }
        return;
      }
      const fields = mode === 'fixed' ? { file: '固定排班' } : planNames;
      for (const [key, label] of Object.entries(fields)) {
        inputs.appendChild(el('label', null, el('span', { class: 'card-sub', text: label }),
          el('input', {
            class: 'input mono', type: 'text', name: key,
            value: mode === 'fixed' ? own('infrast.file') : own('infrast.plans')?.[key],
            placeholder: '排班文件路径（.json）',
          }),
        ));
      }
    };
    const commit = () => {
      const values = {};
      let complete = true;
      for (const input of inputs.querySelectorAll('input')) {
        const path = input.value.trim();
        values[input.name] = path;
        setIssue(input, path ? '' : '请填写排班文件路径。');
        if (!path) complete = false;
      }
      error.textContent = complete ? '' : mode === 'fixed' ? '请填写固定排班文件路径。' : '请在同一层填写全部四份文件。';
      if (complete) save(mode === 'fixed' ? values.file : mode === 'expert' ? values : undefined);
      else onDraft();
    };
    inputs.addEventListener('input', commit);
    select.addEventListener('change', () => {
      if (select.value && !window.PlannerUI.validateFields(inputs)) {
        select.value = mode;
        return;
      }
      mode = select.value;
      render();
      if (mode === 'empty') save({});
      else commit();
      inputs.querySelector('input')?.focus();
    });
    wrap.append(select, inputs, error, el('span', {
      class: 'field-help', text: '相对路径按声明文件所在目录解析。选择四方案时需完整设置库存阈值。',
    }));
    render();
    return wrap;
  }

  function planIndex(value, inherited, inheritedLabel, save, onDraft) {
    const wrap = el('div', { class: 'plan-index' });
    const select = el('select', { class: 'select', 'aria-label': '排班方案序号' },
      el('option', { value: '', text: inheritedLabel }),
      el('option', { value: 'auto', text: '自动匹配排班时段' }),
      el('option', { value: 'index', text: '指定序号（从 0 开始）' }));
    select.value = value === undefined ? '' : value === 'auto' ? 'auto' : 'index';
    const input = integerInput('指定排班序号', typeof value === 'number' ? value : '', '从 0 开始');
    const error = el('span', { class: 'policy-error', role: 'alert' });
    const refresh = () => {
      input.disabled = select.value !== 'index';
      input.classList.toggle('hidden', input.disabled);
    };
    const commit = () => {
      let next = select.value || undefined;
      error.textContent = '';
      setIssue(input);
      if (next === 'index') {
        try {
          next = integer(input.value.trim(), 0, 4294967295);
        } catch (err) {
          error.textContent = err.message;
          setIssue(input, err.message);
          onDraft();
          return;
        }
      }
      const saved = save(next);
      if (next === undefined && saved !== undefined) {
        select.value = saved === 'auto' ? 'auto' : 'index';
        if (saved !== 'auto') input.value = saved;
        refresh();
      }
    };
    select.addEventListener('change', () => {
      refresh();
      if (!input.disabled) {
        if (!input.value) input.value = typeof inherited === 'number' ? inherited : '0';
        input.focus();
      }
      commit();
    });
    input.addEventListener('input', commit);
    refresh();
    wrap.append(select, input, error);
    return wrap;
  }

  function choiceInput(label, options, value, inheritedLabel, save) {
    const select = el('select', { class: 'select', 'aria-label': label });
    // Keep native values intact. For example, a string "3" and the numeric
    // badge target 3 must not be conflated by the select element's string API.
    const entries = [[undefined, inheritedLabel], ...options];
    if (!entries.some(([v]) => v === value)) entries.push([value, '原生值 · ' + JSON.stringify(value)]);
    entries.forEach(([v, name], index) => {
      select.appendChild(el('option', {
        value: index === 0 ? '' : index > options.length ? 'original' : String(v),
        selected: value === v, text: name,
      }));
    });
    select.addEventListener('change', () => {
      const saved = save(entries[select.selectedIndex][0]);
      select.selectedIndex = entries.findIndex(([v]) => v === saved);
    });
    return select;
  }

  function policyEditor({ target, defaults = {}, scope = 'override', openState = null, kvModes = null, guidance = null, include = null, onChange }) {
    const { policySections, orderedChoices, businessDefaults, inheritedSource,
      deepClone, getPath, setPath, deletePath } = window.PlannerSchema;
    const global = scope === 'global';
    const level = global ? '全局' : scope.startsWith('dispatch:') ? '本次' : '本账号';
    const localOpen = openState || {};
    const localKvModes = kvModes || {};
    const container = el('div', { class: 'list policy-editor' });
    const own = (path) => getPath(target, path);
    const inherited = (path) => global ? undefined : getPath(defaults, path);
    const priorityPath = 'recruit.priority';
    const fallback = (path) => inherited(path) ?? businessDefaults[path];
    const effective = (path) => own(path) ?? fallback(path);
    const recruitTarget = 'recruit.indra_vulcan.enabled';
    const skipNew = 'recruit.indra_vulcan.allow_skip_new';
    const triplets = {
      'inventory.skill_summaries': ['卷1', '卷2', '卷3'],
      'inventory.carbons': ['绿碳', '蓝碳', '紫碳'],
    };
    const hints = {
      [priorityPath]: '若本槽可招的 1 星都已满潜，跳过 1 星，照常刷新或招募。5、6 星满潜后仍可招募。同槽有列表外的稀有星级时，保留整槽并通过已启用的渠道推送选词和候选。其余按列表顺序选择。',
      [recruitTarget]: '按森空岛潜能先选因陀罗，满潜后再选火神。3 星时加选相关标签。只有列表中包含 5 星时，才会影响 5 星选词。',
      [skipNew]: '默认优先获得未持有干员（NEW）。开启后，即使能锁定未持有的梅尔，也可能改选只有 1/56 机会获得因陀罗的组合。概率按候选等权估算。',
      'inventory.chips': '统一数量适用于全部芯片与芯片组。改填名称后整表替换，空表关闭目标。',
      'inventory.materials': '0 表示不主动补库。+inf 表示无限补库，刷取该材料的活动关时可能用完全部普通理智药。九色鹿垫刀只用超额原料，常规加工可消耗目标以内的库存。',
      'fight.priority': '按顺序检查库存。移除后跳过该类别。',
      'fight.fallback_stages': '按顺序选取当日可刷的关卡，至少保留一项。',
      'credit.support_battle': '自动编队可能改写当前队伍，结束后不会恢复原阵容。',
      'core.Mall.force_shopping_if_credit_full': '信用溢出时强购可能买到黑名单商品。',
      'infrast.processing.strategy': '按干员顺序执行。干员名可附加 :精一 或 :精二。修改后整表替换。',
      'roguelike.theme': '填写 MaaCore 主题标识，例如 Phantom。',
    };
    const units = {
      'inventory.purchase_certificates': '张', 'inventory.lmd': '龙门币', 'infrast.inventory.lmd_min': '龙门币',
    };
    let skipNewField;
    const syncVisibility = () => {
      skipNewField?.classList.toggle('hidden', !effective(recruitTarget));
      skipNewField?.querySelector('.field-help')?.classList.toggle('text-warn', effective(skipNew));
    };

    const source = (path) => {
      if (inherited(path) !== undefined) return '继承' + inheritedSource(defaults, path);
      if (path === priorityPath) return '沿用原公招配置';
      if (businessDefaults[path] !== undefined) return '业务默认';
      return path.startsWith('core.') ? '跟随 Core' : '未设置';
    };
    const describe = (path, value) => {
      if (value === undefined) return '';
      if (Array.isArray(value)) {
        if (path === priorityPath) return value.length ? value.map((n) => n + ' 星').join(' → ') : '稀有组合全部保留';
        if (!value.length) return '空列表';
        return triplets[path] ? value.join(' / ') : value.length + ' 项';
      }
      if (typeof value === 'object' && value) {
        const count = Object.keys(value).length;
        return count ? count + ' 项' : '空表';
      }
      if (typeof value === 'boolean') return value ? '启用' : '关闭';
      if (value === 'auto' && path === 'infrast.plan_index') return '自动';
      return String(value) + (units[path] || '');
    };

    policySections.forEach(([sectionTitle, allFields], sectionIdx) => {
      const fields = include ? allFields.filter(([path]) => include(Array.isArray(path) ? path[0] : path)) : allFields;
      if (!fields.length) return;
      const countSet = () => fields.reduce((total, [group]) => {
        const paths = Array.isArray(group) ? group : [group];
        const count = paths.filter((path) => own(path) !== undefined).length;
        return total + count;
      }, 0);
      const key = scope + ':' + sectionTitle;
      const details = el('details', {
        class: 'policy-section', open: localOpen[key] ?? (!guidance && (global ? sectionIdx === 0 : countSet() > 0)),
      });
      details.addEventListener('toggle', () => { localOpen[key] = details.open; });
      const badge = el('span');
      const refreshSection = () => {
        const count = countSet();
        badge.className = count ? 'badge accent' : 'card-sub';
        badge.textContent = count ? count + ' 项已配置' : global ? '未配置' : '未覆盖';
      };
      refreshSection();
      const body = el('div', { class: 'policy-section-body' });
      const title = el('span', { text: sectionTitle });
      const description = guidance?.[sectionTitle];
      details.append(el('summary', null, description
        ? el('div', null, title, el('div', {class:'field-help', text:description}))
        : title, badge), body);
      container.appendChild(details);

      for (const [group, title, type] of fields) {
        const paired = Array.isArray(group);
        const pair = new Map();
        const checkPair = () => {
          if (!paired || pair.size !== 2) return;
          const [low, high] = group.map(effective);
          const invalid = Number.isInteger(low) && Number.isInteger(high) && low >= high;
          const reason = group[0].endsWith('_exit') ? '进入阈值须高于退出阈值。' : '高水位须高于低水位。';
          for (const { input, error, draft } of pair.values()) {
            error.textContent = draft || (invalid ? reason : '');
            setIssue(input, error.textContent);
          }
        };

        for (const path of paired ? group : [group]) {
          if (path === 'infrast.plans') continue; // one mutually exclusive file/plan control
          const plans = path === 'infrast.file';
          const core = path.startsWith('core.');
          const template = global ? getPath(defaults, path) : undefined;
          const label = plans ? '基建排班文件' : paired
            ? title.replace(/退出 \/ 进入|低 \/ 高/, (part) => part.split(' / ')[group.indexOf(path)]) : title;
          const modeKey = scope + ':' + path;
          const wide = plans || [recruitTarget, skipNew].includes(path) || ['list', 'map', 'chips'].includes(type);
          const box = el('div', { class: 'policy-field' + (wide ? ' wide' : ''), dataset: { path } });
          body.appendChild(box);
          if (path === skipNew) skipNewField = box;
          const activePath = () => plans && own(path) === undefined && effective('infrast.plans') !== undefined
            ? 'infrast.plans' : path;
          const isSet = () => own(activePath()) !== undefined;
          const status = el('span', { class: 'card-sub policy-source' });
          const reset = policyButton(!global ? '还原继承' : template !== undefined && !core ? '恢复安装模板' : '清除设置',
            () => restore(false));
          const install = global && core && template !== undefined
            ? policyButton('恢复安装模板', () => restore(true)) : null;

          const sync = (draft = false) => {
            const active = activePath();
            const set = isSet();
            const where = set ? level + (global ? '设置' : '覆盖') : source(active);
            const desc = describe(active, effective(active));
            status.textContent = draft ? '请检查当前输入' : [where, desc].filter(Boolean).join(' · ');
            box.classList.toggle('overridden', set && !global);
            reset.classList.toggle('hidden', !draft && !set && !(global && !core && template !== undefined));
            refreshSection();
            if ([recruitTarget, skipNew].includes(path)) syncVisibility();
          };
          const onDraft = (invalid = true) => {
            sync(invalid);
            onChange();
          };
          const save = (next) => {
            if (plans) deletePath(target, 'infrast.plans');
            const restoreTemplate = global && !core && template !== undefined;
            if (next === undefined && restoreTemplate) next = deepClone(template);
            if (plans && next && typeof next === 'object') {
              deletePath(target, path);
              setPath(target, 'infrast.plans', next);
            } else if (next === undefined) deletePath(target, path);
            else setPath(target, path, next);
            sync();
            onChange();
            return own(path);
          };
          const restore = (useTemplate) => {
            delete localKvModes[modeKey];
            save(useTemplate ? deepClone(template) : undefined);
            renderField();
            box.querySelector('input:not(:disabled), select, textarea, .order-controls button:not(:disabled), .task-chip')?.focus();
          };
          const renderField = () => {
            clear(box);
            box.append(el('div', { class: 'field-label' }, el('span', { text: label }), reset, install), status);
            const value = own(path);
            const parent = fallback(path);
            const current = effective(path);
            const inheritedLabel = global && !core && template !== undefined
              ? '恢复安装模板 · ' + describe(path, template)
              : [source(path), describe(path, parent)].filter(Boolean).join(' · ');
            const base = global && !core ? template : parent;
            if (plans) {
              box.appendChild(planFiles({ own, inherited, save, onDraft }));
            } else if (type === 'bool') {
              const entries = [[true, '启用'], [false, '关闭']];
              box.appendChild(choiceInput(label, entries, value, inheritedLabel, save));
            } else if (type === 'index') {
              box.appendChild(planIndex(value, parent, inheritedLabel, save, onDraft));
            } else if (triplets[path]) {
              const error = el('div', { class: 'policy-error', role: 'alert' });
              const inputs = triplets[path].map((name, i) => integerInput(name, value?.[i], base?.[i]));
              const fields = el('div', { class: 'triplet-inputs' },
                inputs.map((input, i) => el('label', { class: 'triplet-slot' },
                  el('span', { class: 'triplet-label', text: triplets[path][i] }), input)));
              fields.addEventListener('input', () => {
                error.textContent = '';
                const next = inputs.map((input, i) => {
                  const raw = input.value.trim();
                  setIssue(input);
                  if (!raw && base?.[i] !== undefined) return base[i];
                  try {
                    return integer(raw);
                  } catch (err) {
                    error.textContent = err.message;
                    setIssue(input, err.message);
                  }
                });
                if (error.textContent) onDraft();
                else save(inputs.every((input) => !input.value.trim()) ? undefined : next);
              });
              box.append(fields, error);
            } else if (type === 'list') {
              const rows = Array.isArray(current) ? current : [];
              if (path === priorityPath) {
                box.appendChild(orderedPicker(rows.map(String), [{
                  name: '添加允许自动招募的星级',
                  options: { 1: '1 星', 5: '5 星', 6: '6 星' },
                }], (values) => save(values.map(Number)), '1、5、6 星都留给你手动处理。'));
                const preserved = effective('core.Recruit.preserve_tags');
                if (Array.isArray(preserved) && preserved.length) {
                  box.appendChild(el('div', { class: 'field-help text-warn',
                    text: '手写配置保留了「' + preserved.join('」「') + '」。命中这些标签时，整槽优先留给你。' }));
                }
                box.appendChild(el('div', { class: 'field-help',
                  text: '需要支持单槽招募的补丁版 Core。1 星设为 3 小时 50 分钟，5、6 星固定 9 小时。同星级优先 NEW，再考虑未满潜干员。普通 3、4 星照常招募。' }));
              } else if (orderedChoices[path]) {
                box.appendChild(orderedPicker(rows.filter((key) => Object.hasOwn(orderedChoices[path], key)),
                  [{ name: '可添加', options: orderedChoices[path] }], save,
                  '不检查这些库存类别。'));
              } else {
                const stages = path === 'fight.fallback_stages';
                box.appendChild(tagListInput({
                  label, values: Array.isArray(value) ? value : undefined,
                  inheritedValues: rows, onChange: save, onDraft,
                  ordered: stages || path.endsWith('padding_materials') || path === 'core.Mall.buy_first',
                  validate: stages ? (items) => {
                    if (!items.length) return '至少填写一个关卡，或还原此项。';
                    return items.every(validStage) ? '' : '请检查关卡编号，例如 1-7、CE-6 或 PR-A-1。';
                  } : null,
                }));
              }
            } else if (type === 'map' || type === 'chips') {
              box.appendChild(kvMapEditor({
                path, value, inheritedValue: parent, modeKey, modeStore: localKvModes,
                onChange: save, onDraft,
              }));
            } else {
              const number = type === 'number';
              const unit = units[path] || '个';
              const input = number ? integerInput(label, value, parent ?? source(path)) :
                el('input', { class: 'input mono', type: 'text', 'aria-label': label, value, placeholder: inheritedLabel });
              const field = el('div', { class: 'policy-value' }, input,
                number ? el('span', { class: 'card-sub', text: unit }) : null);
              const error = el('div', { class: 'policy-error', role: 'alert' });
              const state = { input, error, draft: '' };
              if (paired) pair.set(path, state);
              const update = () => {
                const raw = input.value.trim();
                let next;
                state.draft = '';
                if (raw && number) {
                  try {
                    next = integer(raw, path.endsWith('_exit') ? 1 : 0, core ? 2147483647 : Number.MAX_SAFE_INTEGER);
                  } catch (err) {
                    state.draft = err.message;
                  }
                } else next = raw || undefined;
                error.textContent = state.draft;
                setIssue(input, state.draft);
                if (state.draft) onDraft();
                else save(next);
                checkPair();
              };
              input.addEventListener('input', update);
              box.append(field, error);
              checkPair();
            }
            if (hints[path]) box.appendChild(el('div', { class: 'field-help', text: hints[path] }));
            box.appendChild(el('div', { class: 'field-help mono', text: plans ? path + ' / infrast.plans' : path }));
            sync();
          };
          renderField();
        }
      }
    });
    syncVisibility();
    return container;
  }


  window.PlannerUI = {
    el,
    clear,
    icon,
    toast,
    openDrawer,
    closeDrawer,
    dismissDrawer,
    interruptibleToggle,
    clockList,
    validateFields,
    withEditorLock,
    openModal,
    closeModal,
    confirmDialog,
    showSaveError,
    withBusyButton,
    taskPicker,
    tagListInput,
    kvMapEditor,
    policyEditor,
  };
})();

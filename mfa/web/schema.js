(() => {
  'use strict';

  const ROUTINE_TASKS = [
    { id: 'infrast', label: '基建换班', short: '基建', group: 'routine' },
    { id: 'fight', label: '作战', short: '作战', group: 'routine' },
    { id: 'recruit', label: '公开招募', short: '公招', group: 'routine' },
    { id: 'credit', label: '信用商店', short: '信用', group: 'routine' },
    { id: 'rewards', label: '日常领奖', short: '领奖', group: 'routine' },
  ];

  const SPECIAL_TASKS = [
    { id: 'roguelike', label: '集成战略投资', short: '投资', group: 'special' },
    { id: 'sss', label: '保全派驻', short: '保全', group: 'special' },
    { id: 'stronghold_protocol', label: '卫戍协议刷分', short: '卫戍', group: 'special' },
  ];

  const ALL_TASKS = [...ROUTINE_TASKS, ...SPECIAL_TASKS];
  const TASK_MAP = Object.fromEntries(ALL_TASKS.map((t) => [t.id, t]));

  const PHASE_LABELS = {
    pending: { text: '待触发', tone: '' },
    queued: { text: '排队中', tone: 'accent' },
    preparing: { text: '准备中', tone: 'accent' },
    running: { text: '执行中', tone: 'accent' },
    retry_waiting: { text: '等待重试', tone: 'warn' },
    succeeded: { text: '已完成', tone: 'ok' },
    finished: { text: '已完成', tone: 'ok' },
    failed: { text: '失败', tone: 'err' },
    not_running: { text: '模拟器未运行', tone: 'warn' },
    timed_out: { text: '已超时', tone: 'err' },
    disconnected: { text: '连接断开', tone: 'err' },
    cancelled: { text: '已停止', tone: '' },
    skipped: { text: '已跳过', tone: '' },
    recovery_required: { text: '需恢复', tone: 'err' },
  };

  const policySections = [
    [
      "库存保持",
      [
        ["inventory.chips", "芯片与芯片组目标库存", "chips"],
        ["inventory.purchase_certificates", "红票目标库存", "number"],
        ["inventory.lmd", "龙门币目标库存", "number"],
        ["inventory.skill_summaries", "1/2/3 级技巧概要目标", "list"],
        ["inventory.carbons", "绿/蓝/紫碳块目标", "list"],
        ["inventory.materials", "材料目标库存（T1–T5 与单项）", "map"],
      ],
    ],
    [
      "作战与理智",
      [
        ["fight.priority", "非活动期补库存优先级", "list"],
        ["fight.fallback_stages", "兜底刷图关卡", "list"],
      ],
    ],
    [
      "活动与商店",
      [
        ["sidestory.shop_blacklist", "活动商店黑名单", "list"],
      ],
    ],
    [
      "基建与加工",
      [
        ["infrast.file", "固定基建排班文件", "text"],
        ["infrast.plans", "四方案自动切换", "map"],
        ["infrast.plan_index", "排班方案序号", "index"],
        [
          ["infrast.inventory.rock_exit", "infrast.inventory.rock_enter"],
          "固源岩退出 / 进入阈值",
          "number",
        ],
        [
          ["infrast.inventory.device_exit", "infrast.inventory.device_enter"],
          "装置退出 / 进入阈值",
          "number",
        ],
        ["infrast.inventory.lmd_min", "龙门币最低保留", "number"],
        [
          ["infrast.inventory.gold_low", "infrast.inventory.gold_high"],
          "赤金低 / 高水位",
          "number",
        ],
        [
          ["infrast.inventory.shards_low", "infrast.inventory.shards_high"],
          "源石碎片低 / 高水位",
          "number",
        ],
        ["infrast.processing.strategy", "专职加工干员策略（按顺序，水位取自库存保持）", "map"],
        ["core.Infrast.replenish", "源石碎片自动补货（制造站）", "bool"],
        ["core.Infrast.dorm_notstationed_enabled", "宿舍未进驻干员", "bool"],
        ["core.Infrast.dorm_trust_enabled", "宿舍信赖干员", "bool"],
      ],
    ],
    [
      "九色鹿因果加工",
      [
        [
          "infrast.processing.nine_colored_deer.padding_materials",
          "垫刀原料顺序（按库存保持保留；卷1/卷2 自动额外保留 20/50）",
          "list",
        ],
      ],
    ],
    [
      "公招、信用与奖励",
      [
        ["recruit.priority", "自动招募优先级", "list"],
        ["recruit.indra_vulcan.enabled", "优先满潜因陀罗和火神", "bool"],
        ["recruit.indra_vulcan.allow_skip_new", "允许放弃可能的 NEW", "bool"],
        ["credit.support_battle", "助战信用战（每日一次）", "bool"],
        ["core.Mall.force_shopping_if_credit_full", "信用溢出强制购买", "bool"],
        ["core.Mall.buy_first", "信用商店优先购买", "list"],
        ["core.Mall.blacklist", "信用商店黑名单", "list"],
        ["core.Award.recruit", "领取限定池每日免费单抽", "bool"],
      ],
    ],
    [
      "专项与核心参数",
      [
        ["roguelike.theme", "集成战略主题", "text"],
        ["core.Roguelike.stop_when_investment_full", "存满后停止投资", "bool"],
        ["core.Copilot.ignore_requirements", "抄作业忽略练度要求", "bool"],
      ],
    ],
  ];

  // UI metadata stays outside the TOML-compatible declaration above.
  const orderedChoices = {
    'fight.priority': {
      chips: '芯片', purchase_certificates: '红票',
      lmd: '龙门币', skill_summaries: '技巧概要',
    },
  };

  const planNames = {
    normal: '常规排班', three_gold: '三赤金', orundum: '搓玉', sell_only: '只卖不搓',
  };

  const businessDefaults = {
    'recruit.priority': [5],
    'recruit.indra_vulcan.enabled': true,
    'recruit.indra_vulcan.allow_skip_new': false,
    'infrast.plan_index': 'auto',
    'roguelike.theme': 'Phantom',
    'core.Roguelike.stop_when_investment_full': true,
  };

  function executionWarnings(name, tasks, policy) {
    const warnings = [];
    if (tasks.includes('fight') && policy.fight?.direct) {
      const { stage, times } = policy.fight.direct;
      warnings.push(`${name} 指定作战 ${stage}${times ? ' × ' + times : ''}`);
    }
    if (tasks.includes('roguelike') && policy.roguelike?.allow_abandon === true) {
      const theme = policy.roguelike.theme || businessDefaults['roguelike.theme'];
      warnings.push(`${name} · ${theme} · 允许放弃已有探索`);
    }
    return warnings;
  }

  // Retain the origin of inherited values without putting metadata into the draft.
  const accountLayers = new WeakMap();
  function inheritedSource(defaults, path) {
    return getPath(accountLayers.get(defaults), path) === undefined ? '全局' : '账号';
  }

  function deepClone(value) {
    return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
  }

  // settings.save replaces each submitted top-level table, including any Core
  // options that the editor does not expose. Omit unchanged tables entirely.
  function settingsPatch(baseline, draft) {
    const keys = new Set([...Object.keys(baseline), ...Object.keys(draft)]);
    return Object.fromEntries(
      [...keys]
        .filter((key) => JSON.stringify(baseline[key]) !== JSON.stringify(draft[key]))
        .map((key) => [key, draft[key] ?? null]),
    );
  }

  // Keep explicit overrides separate from the inherited preview.
  function accountPolicyDefaults(global, account = {}) {
    const replaceMaps = new Set(['inventory.chips', 'fight.direct', 'infrast.plans', 'infrast.processing.strategy']);
    const merge = (base, patch, path) => {
      if (!patch || typeof patch !== 'object' || Array.isArray(patch) || replaceMaps.has(path)) return patch;
      const result = { ...base };
      if (path === 'infrast') {
        if ('file' in patch) delete result.plans;
        if (patch.plans && Object.keys(patch.plans).length) delete result.file;
      }
      if (path.startsWith('core.')) return { ...result, ...patch };
      for (const [key, value] of Object.entries(patch)) {
        if (key === '__proto__') continue;
        result[key] = merge(result[key], value, `${path}.${key}`);
      }
      return result;
    };
    const defaults = { ...global };
    for (const key of ['inventory', 'fight', 'sidestory', 'credit', 'recruit', 'infrast', 'roguelike', 'core']) {
      if (account[key]) defaults[key] = merge(global[key], account[key], key);
    }
    accountLayers.set(defaults, account);
    return defaults;
  }

  function getPath(obj, path) {
    if (!obj || typeof obj !== 'object') return undefined;
    let cur = obj;
    for (const key of path.split('.')) {
      if (cur == null || typeof cur !== 'object' || !(key in cur)) return undefined;
      cur = cur[key];
    }
    return cur;
  }

  function setPath(obj, path, value) {
    const keys = path.split('.');
    let cur = obj;
    for (let i = 0; i < keys.length - 1; i++) {
      const key = keys[i];
      if (!cur[key] || typeof cur[key] !== 'object' || Array.isArray(cur[key])) {
        cur[key] = {};
      }
      cur = cur[key];
    }
    cur[keys[keys.length - 1]] = value;
  }

  function deletePath(obj, path) {
    const keys = path.split('.');
    const trail = [];
    let cur = obj;
    for (let i = 0; i < keys.length - 1; i++) {
      if (!cur || typeof cur !== 'object') return;
      trail.push([cur, keys[i]]);
      cur = cur[keys[i]];
    }
    if (cur && typeof cur === 'object') {
      delete cur[keys[keys.length - 1]];
    }
    for (let i = trail.length - 1; i >= 0; i--) {
      const [parent, key] = trail[i];
      if (
        parent[key] &&
        typeof parent[key] === 'object' &&
        !Array.isArray(parent[key]) &&
        Object.keys(parent[key]).length === 0
      ) {
        delete parent[key];
      }
    }
  }

  // Web controls use Shanghai wall time, regardless of the browser's zone.
  function shanghaiDateTime(epochSec) {
    const date = new Date((epochSec + 8 * 3600) * 1000);
    return Number.isFinite(date.getTime()) ? date.toISOString().slice(0, 16) : '';
  }

  function parseShanghaiTime(value) {
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null;
    const seconds = Date.parse(value + ':00+08:00') / 1000;
    return Number.isFinite(seconds) && shanghaiDateTime(seconds) === value ? seconds : null;
  }

  function fmtTime(input) {
    if (input == null || input === '') return '—';
    const sec = typeof input === 'number' ? input : Date.parse(input) / 1000;
    const local = shanghaiDateTime(sec);
    if (!local) return String(input);
    return local.slice(5).replace('T', ' ') + ':' + String(new Date(sec * 1000).getUTCSeconds()).padStart(2, '0');
  }

  function fmtShortTime(epochSec) {
    const local = epochSec && shanghaiDateTime(epochSec);
    if (!local) return '—';
    const today = shanghaiDateTime(Date.now() / 1000);
    const from = local.slice(0, 10) === today.slice(0, 10) ? 11 : local.slice(0, 4) === today.slice(0, 4) ? 5 : 0;
    return local.slice(from).replace('T', ' ');
  }

  function fmtRelative(epochSec) {
    if (!epochSec) return '';
    const diff = epochSec - Math.floor(Date.now() / 1000);
    const abs = Math.abs(diff);
    const m = Math.floor(abs / 60);
    const h = Math.floor(m / 60);
    const label = h > 0 ? `${h}h${m % 60}m` : m > 0 ? `${m}m` : `${abs}s`;
    return diff >= 0 ? `${label} 后` : `${label} 前`;
  }

  function fmtDuration(startSec) {
    if (!startSec) return '0s';
    const sec = Math.max(0, Math.floor(Date.now() / 1000) - startSec);
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return m > 0 ? `${m}m ${String(s).padStart(2, '0')}s` : `${s}s`;
  }

  function taskLabel(id) {
    return TASK_MAP[id] ? TASK_MAP[id].label : id;
  }

  function taskShort(id) {
    return TASK_MAP[id] ? TASK_MAP[id].short : id;
  }

  function phaseMeta(phase) {
    const key = String(phase || '').toLowerCase();
    const hit = PHASE_LABELS[key] || { text: phase || '未知', tone: '' };
    return { text: hit.text, tone: hit.tone, label: hit.text, cls: hit.tone };
  }

  const ALERT_KIND_LABELS = {
    configuration_invalid: '配置文件无效',
    daily_preparation_issue: '任务准备存在诊断问题',
    automatic_maintenance_admission_failed: '自动维护准入失败',
    game_resources_pending: '游戏客户端资源待更新',
    startup_stalled: '执行器启动超时',
    mumu_identity_unavailable: '无法识别 MuMu 实例',
    executor_exit_stalled: '执行器退出待确认',
    executor_cleanup_pending: '执行器清理待确认',
    terminal_publication_pending: '执行结果待发布',
    automatic_maintenance_failed: '自动维护失败',
    skland_checkin_failed: '森空岛签到失败',
    arkgacha_upload_failed: '寻访记录上传失败',
    daily_failed: '日程执行失败',
    snapshot_unavailable: '暂时无法取得森空岛快照',
    retry_exhausted: '已用尽自动重试次数',
    direct_fight_uncertain: '指定作战未确认完成',
    binding_changed: '账号绑定变化',
    execution_failed: '任务执行失败',
    temporary_execution_failed: '临时执行失败',
    infrast_audit_exhausted: '基建复核已达修复次数上限',
    infrast_audit_timeout: '基建复核超时',
    recovery_required: '需要人工恢复确认',
  };

  function formatAlert(alert) {
    if (!alert || typeof alert !== 'object') return '未知告警';
    const isText = (value) => typeof value === 'string' && value.trim().length > 0;
    const kind = isText(alert.kind) ? ALERT_KIND_LABELS[alert.kind] || alert.kind : '';
    const reason = [alert.diagnostic?.reason, alert.summary, alert.message, alert.reason,
      alert.error?.message, alert.error].find(isText);
    const target = alert.target;
    const name = [target, target?.version_name, target?.version, target?.res_version].find(isText);
    const code = target?.version_code;
    const version = typeof code === 'number' || isText(code)
      ? (name ? `${name}（版本号 ${code}）` : `版本号 ${code}`)
      : name;
    const differences = Array.isArray(alert.differences) ? alert.differences.filter(isText).join('；') : '';
    const detail = [reason, version, differences].filter(Boolean).join(' · ');
    const prefix = isText(alert.profile) ? `[${alert.profile}] ` : '';
    if (kind && detail && detail !== kind) return `${prefix}${kind}：${detail}`;
    return `${prefix}${detail || kind || '未知告警'}`;
  }

  window.PlannerSchema = {
    ROUTINE_TASKS,
    SPECIAL_TASKS,
    ALL_TASKS,
    TASK_MAP,
    policySections,
    orderedChoices,
    planNames,
    businessDefaults,
    executionWarnings,
    inheritedSource,
    accountPolicyDefaults,
    deepClone,
    settingsPatch,
    getPath,
    setPath,
    deletePath,
    fmtTime,
    fmtShortTime,
    shanghaiDateTime,
    parseShanghaiTime,
    fmtRelative,
    fmtDuration,
    taskLabel,
    taskShort,
    phaseMeta,
    formatAlert,
  };
})();

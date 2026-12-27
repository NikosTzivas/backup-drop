// Stand-in for the Python side, so the window can be opened and tried in a plain browser (tests/ui_preview.py).
(function () {
  const now = () => Date.now() / 1000;
  const M = window.__mock = {
    configured: false, busy: false, commands: { enabled: true, active: true, error: '' },
    chat: '', jobs: [], history: [], current: null, last: null, queued: 0, calls: [],
  };
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const api = {
    status: async () => (M.calls.push(['status']), {
      telegram: { configured: M.configured, has_token: M.configured, token_hint: '••••cdef', chat_id: M.chat, commands: M.commands },
      engine: { busy: Boolean(M.current), current: M.current, queued: M.queued, last: M.last, history: M.history, pending_jobs: M.pending || [] },
      jobs: clone(M.jobs),
    }),
    settings: async () => ({ telegram: { has_token: M.configured, token_hint: '••••cdef', chat_id: M.chat, commands_enabled: true }, app: { launch_at_login: false, keep_running: false }, version: '0.1.0' }),
    storage_usage: async () => ({ ok: true, temp: 0, logs: 20480, records: 3145728, other: 8192, program: 146800640, total: 149975040 }),
    storage_clean: async () => ({ ok: true, freed: 20480 }),
    upload_limit_save: async (kbs, night) => { M.calls.push(['upload_limit_save', kbs, night]); return { ok: true }; },
    app_settings_save: async (v) => ({ ok: true, app: { launch_at_login: !!v.launch_at_login, keep_running: !!v.keep_running } }),
    settings_save: async (p) => { M.calls.push(['settings_save', p]); if (p.token && !p.token.includes(':')) return { ok: false, error: 'Το token δεν μοιάζει σωστό.' }; M.configured = true; M.chat = p.chat_id; return { ok: true }; },
    telegram_test: async () => ({ ok: true, bot: 'my_backup_bot' }),
    telegram_find_chat: async () => ({ ok: true, chats: [{ id: 555123, name: 'Alex', type: 'private' }] }),
    folder_info: async (p) => ({ files: 1284, bytes: 183_500_000, truncated: false }),
    pick_files: async () => ({ ok: true, items: [{ path: '/Users/alex/Documents/report.pdf', name: 'report.pdf', kind: 'file', size: 2_400_000 }] }),
    pick_folder: async () => ({ ok: true, items: [{ path: '/Users/alex/Projects/thesis/', name: 'thesis', kind: 'folder', size: null }] }),
    send_items: async (paths, zip) => { M.calls.push(['send_items', paths, zip]); return { ok: true, queued: 1 }; },
    run_all: async () => { M.calls.push(['run_all']); return { ok: true }; },
    job_add_many: async (paths, j) => { M.calls.push(['job_add_many', paths, j]); return { ok: true, added: paths.length, skipped: [] }; },
    job_add: async (j) => {
      M.calls.push(['job_add', j]);
      if (!j.name.trim()) return { ok: false, error: 'Δώσε ένα όνομα στο backup.' };
      M.jobs.push({ id: 'j' + (M.jobs.length + 1), enabled: true, last_ok: null, last_ok_at: 0, last_error: '', next_run: now() + (j.interval_min || 0) * 60, ...j });
      return { ok: true };
    },
    job_update: async (id, patch) => { const j = M.jobs.find((x) => x.id === id); Object.assign(j, patch); return { ok: true }; },
    job_delete: async (id) => { M.jobs = M.jobs.filter((x) => x.id !== id); return { ok: true }; },
    job_run: async (id) => { M.calls.push(['job_run', id]); return { ok: true }; },
    log: async () => ['18:40:12 INFO  thesis | OK | Στάλθηκαν 1 αρχεία (172 MB): thesis-20261212-184012.zip', '18:41:03 INFO  report.pdf | OK | Στάλθηκαν 1 αρχεία (2.3 MB): report.pdf'],
    join_inspect: async (paths) => { M.calls.push(['join_inspect', paths]); return { ok: true, groups: (M.joinGroups || []) }; },
    join_pick: async (folder) => { M.calls.push(['join_pick', folder]); return { ok: true, groups: (M.joinGroups || []) }; },
    join_start: async (paths, sha) => { M.calls.push(['join_start', paths, sha]); M.joinPolls = 0; return { ok: true }; },
    join_status: async () => {
      M.joinPolls = (M.joinPolls || 0) + 1;
      if (M.joinPolls < 3) return { state: 'running', done: M.joinPolls * 40, total: 100 };
      return { state: 'done', dest: '/Users/alex/Downloads/thesis.zip', bytes: 5_000_000, sha256: 'c740a661ca586fcdcbeb393d7401c17cc8fc2605ca69ffc1e73ac04a459bbc96', match: M.joinMatch === undefined ? null : M.joinMatch };
    },
    reveal: async (p) => { M.calls.push(['reveal', p]); return { ok: true }; },
    open_logs: async () => ({ ok: true }),
  };
  window.pywebview = { api };
})();

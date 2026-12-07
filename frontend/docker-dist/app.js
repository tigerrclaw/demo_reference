(function () {
  // Относительно текущей страницы: /example/ → /example/api/..., локально / → /api/...
  const api = (path) => new URL(String(path).replace(/^\//, ''), window.location.href).pathname;

  function $(id) {
    return document.getElementById(id);
  }

  function show(el) {
    if (el) el.classList.remove('hidden');
  }

  function hide(el) {
    if (el) el.classList.add('hidden');
  }

  const els = {
    health: $('health'),
    examples: $('examples'),
    task: $('task'),
    startBtn: $('startBtn'),
    error: $('error'),
    hitl: $('hitl'),
    pendingSummary: $('pendingSummary'),
    yesBtn: $('yesBtn'),
    noBtn: $('noBtn'),
    work: $('work'),
    timeline: $('timeline'),
    runMeta: $('runMeta'),
    codePick: $('codePick'),
    codeChips: $('codeChips'),
    outcome: $('outcome'),
    statsMeta: $('statsMeta'),
    package: $('package'),
    acceptBtn: $('acceptBtn'),
    rejectBtn: $('rejectBtn'),
  };

  let run = null;

  function escapeHtml(s) {
    return String(s)
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;');
  }

  function clip(text, n = 140) {
    const t = String(text || '').replace(/\s+/g, ' ').trim();
    return t.length > n ? `${t.slice(0, n - 1)}…` : t;
  }

  function toolTitle(name) {
    const n = String(name || '').replace(/_tool$/, '');
    if (n === 'get_equipment_status') return 'Статус оборудования';
    if (n === 'search_docs') return 'Поиск в документах';
    if (n === 'create_ticket') return 'Создание заявки';
    return n || 'Действие';
  }

  function summarizeObservation(name, result) {
    const n = String(name || '').replace(/_tool$/, '');
    if (!result || typeof result !== 'object') return clip(result);
    if (result.blocked_code !== undefined) {
      return `Кода «${result.blocked_code}» нет в обращении — агент подставил его сам, вызов остановлен проверкой`;
    }
    if (result.error) return `Ошибка: ${clip(result.error, 100)}`;
    if (result.cancelled) return 'Запись отменена';
    if (n === 'get_equipment_status') {
      const head = [result.equipment_id, result.status, result.location].filter(Boolean).join(' · ');
      const conflict = result.conflict_with_docs ? ` ⚠ ${result.conflict_with_docs}` : '';
      const note = result.note ? ` ${result.note}` : '';
      return `${head}.${note}${conflict}`;
    }
    if (n === 'search_docs') {
      const sources = result.sources || [];
      if (!sources.length) return 'В документах ответа нет';
      return sources
        .map((s) => {
          const body = (s.excerpt || s.fact || '').trim();
          return body || 'Найден фрагмент без явного ответа';
        })
        .join('\n\n');
    }
    if (n === 'create_ticket' && result.ticket_id) {
      return `${result.ticket_id} · ${result.equipment_id || ''} · ${result.priority || ''}`.trim();
    }
    return clip(JSON.stringify(result), 120);
  }

  function shortSection(section) {
    const s = String(section || '').replace(/^#+\s*/, '').trim();
    const num = s.match(/^\d+(\.\d+)*/);
    return num ? `§${num[0]}` : clip(s, 40);
  }

  function sourceText(name, result) {
    if (baseName(name) !== 'search_docs' || !result || !Array.isArray(result.sources)) return '';
    const [top, ...rest] = result.sources;
    if (!top) return '';
    const main = [top.doc_id, shortSection(top.section)].filter(Boolean).join(', ');
    return rest.length ? `${main} (+ ещё ${rest.length})` : main;
  }

  function baseName(name) {
    return String(name || '').replace(/_tool$/, '');
  }

  function queryText(name, args) {
    const a = args || {};
    const n = baseName(name);
    if (n === 'get_equipment_status') return a.equipment_id || '';
    if (n === 'search_docs') return a.question || '';
    if (n === 'create_ticket') {
      return [a.equipment_id, a.priority, a.problem].filter(Boolean).join(' · ');
    }
    return '';
  }

  function resultStatus(result) {
    if (!result || typeof result !== 'object') return 'ok';
    if (result.blocked_code !== undefined) return 'blocked';
    if (result.error) return 'error';
    if (result.cancelled) return 'refused';
    if (Array.isArray(result.sources) && !result.sources.length) return 'empty';
    return 'ok';
  }

  // Собирает события агента в шаги: действие → зачем → запрос → результат.
  function buildSteps(events) {
    const steps = [];
    let final = null;
    let lastThought = '';

    for (const ev of events) {
      if (ev.kind === 'thought') {
        lastThought = ev.text || '';
        continue;
      }
      if (ev.kind === 'tool_call') {
        const args = ev.args || {};
        steps.push({
          name: baseName(ev.name),
          action: toolTitle(ev.name),
          why: args.why || lastThought,
          query: queryText(ev.name, args),
          result: '',
          status: 'wait',
        });
        lastThought = '';
        continue;
      }
      if (ev.kind === 'observation') {
        const n = baseName(ev.name);
        const step = [...steps].reverse().find((s) => s.name === n && s.status === 'wait');
        const target = step || { name: n, action: toolTitle(ev.name), why: '', query: '', status: 'wait' };
        target.result = summarizeObservation(ev.name, ev.result);
        target.source = sourceText(ev.name, ev.result);
        target.status = resultStatus(ev.result);
        if (!step) steps.push(target);
        continue;
      }
      if (ev.kind === 'confirm') {
        const step = [...steps].reverse().find((s) => s.name === 'create_ticket');
        if (step) step.confirm = ev.approved ? 'Подтверждено человеком' : 'Отклонено человеком';
        continue;
      }
      if (ev.kind === 'final') {
        final = ev.text || '';
      }
    }
    return { steps, final };
  }

  const STATUS_LABEL = {
    ok: 'выполнено',
    empty: 'пусто',
    error: 'ошибка',
    blocked: 'заблокировано',
    refused: 'отклонено',
    wait: 'ждёт подтверждения',
  };

  function renderStep(s, idx) {
    const rows = [
      s.why ? ['Зачем', clip(s.why, 280), ''] : null,
      s.query ? ['Запрос', s.status === 'blocked' ? `${s.query} (подставлено агентом)` : s.query, ''] : null,
      s.confirm ? ['Решение', s.confirm, ''] : null,
      ['Результат', s.result || '—', 'result'],
      s.source ? ['Источник', s.source, ''] : null,
    ].filter(Boolean);
    return `
      <li class="step" data-status="${s.status}">
        <div class="step-head">
          <span class="step-num">${idx + 1}</span>
          <span class="step-action">${escapeHtml(s.action)}</span>
          <span class="step-badge">${STATUS_LABEL[s.status] || s.status}</span>
        </div>
        <dl class="step-rows">
          ${rows.map(([k, v, cls]) =>
            `<dt>${k}</dt><dd class="${cls}">${escapeHtml(v)}</dd>`
          ).join('')}
        </dl>
      </li>`;
  }

  function pendingText(pending) {
    if (!pending) return '';
    const a = pending.args || {};
    return [
      toolTitle(pending.name),
      a.why ? `Зачем: ${clip(a.why, 160)}` : '',
      a.equipment_id ? `Оборудование: ${a.equipment_id}` : '',
      a.problem ? `Проблема: ${a.problem}` : '',
      a.priority ? `Приоритет: ${a.priority}` : '',
      a.reason ? `Основание: ${clip(a.reason, 120)}` : '',
    ].filter(Boolean).join('\n');
  }

  function clearWork() {
    run = null;
    hide(els.work);
    hide(els.outcome);
    hide(els.hitl);
    hide(els.codePick);
    if (els.timeline) els.timeline.innerHTML = '';
    if (els.codeChips) els.codeChips.innerHTML = '';
    if (els.package) els.package.innerHTML = '';
    if (els.error) els.error.textContent = '';
    if (els.runMeta) els.runMeta.textContent = '';
    if (els.statsMeta) els.statsMeta.textContent = '';
  }

  function withCode(task, code) {
    const t = String(task || '').trim().replace(/\s*Код оборудования:\s*\S+\s*$/i, '').trim();
    return `${t} Код оборудования: ${code}.`;
  }

  function renderCodePick(r) {
    if (!els.codePick || !els.codeChips) return;
    if (!r.need_code || !(r.registry || []).length) {
      hide(els.codePick);
      els.codeChips.innerHTML = '';
      return;
    }
    els.codeChips.innerHTML = '';
    (r.registry || []).forEach((code) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'chip';
      b.textContent = code;
      b.onclick = () => {
        if (els.task) els.task.value = withCode(r.task || (els.task && els.task.value) || '', code);
        if (els.startBtn) els.startBtn.click();
      };
      els.codeChips.appendChild(b);
    });
    show(els.codePick);
  }

  function render(r) {
    run = r;

    if (r.status === 'awaiting_confirm' && r.pending) {
      show(els.hitl);
      if (els.pendingSummary) els.pendingSummary.textContent = pendingText(r.pending);
    } else {
      hide(els.hitl);
    }

    const { steps, final } = buildSteps(r.events || []);
    show(els.work);
    if (els.runMeta) {
      els.runMeta.textContent =
        r.status === 'awaiting_confirm' ? 'ждёт подтверждения' :
        r.status === 'done' ? 'готово' : r.status;
    }

    if (els.timeline) {
      const limit = r.stats && r.stats.stop === 'лимит шагов';
      const finalHtml = final
        ? `<li class="step step-final" ${limit ? 'data-status="limit"' : ''}><div class="step-head">
             <span class="step-action">Итог</span>
             ${limit ? '<span class="step-badge">лимит шагов</span>' : ''}</div>
             <p class="step-final-text">${escapeHtml(final)}</p></li>`
        : '';
      const empty = !steps.length && !final
        ? '<li class="muted">Агент не вызывал инструменты.</li>'
        : '';
      els.timeline.innerHTML = steps.map(renderStep).join('') + finalHtml + empty;
    }

    renderCodePick(r);

    if (r.status !== 'done') {
      hide(els.outcome);
      return;
    }

    const st = r.stats || {};
    if (els.statsMeta) {
      els.statsMeta.textContent = `${st.steps || 0} шагов · ${(st.tools || []).length} действий`;
    }
    show(els.outcome);

    const pkg = r.package;
    const files = (pkg && pkg.files) || {};
    const ticket = files['ticket.json'];
    if (els.package) {
      els.package.innerHTML = `
        ${r.answer ? `<div class="answer"><p>${escapeHtml(r.answer)}</p></div>` : ''}
        ${files['shift_note.md'] ? `<h3>Сменный лист</h3><pre class="note">${escapeHtml(files['shift_note.md'])}</pre>` : ''}
        ${ticket ? `<h3>Заявка</h3><pre class="ticket">${escapeHtml(JSON.stringify(ticket, null, 2))}</pre>` : ''}
      `;
    }
  }

  function quotaLabel(q) {
    if (!q || !q.limit) return '';
    return `${q.remaining}/${q.limit} сегодня`;
  }

  function healthHtml(h) {
    const q = h.quota || {};
    const qText = quotaLabel(q);
    if (!h.ready) {
      return `<div class="pill">Нет ключа API</div>${qText ? `<div class="pill muted-pill">${escapeHtml(qText)}</div>` : ''}`;
    }
    if (q.exhausted) {
      return `<div class="pill warn">Лимит на сегодня</div><div class="pill muted-pill">${escapeHtml(qText)}</div>`;
    }
    return `<div class="pill on">Готов</div>${qText ? `<div class="pill muted-pill">${escapeHtml(qText)}</div>` : ''}`;
  }

  async function refreshHealth() {
    try {
      const h = await fetch(api('api/health')).then((r) => r.json());
      if (els.health) els.health.innerHTML = healthHtml(h);
    } catch (_) { /* ignore */ }
  }

  async function loadMeta() {
    const [h, ex] = await Promise.all([
      fetch(api('api/health')).then((r) => r.json()),
      fetch(api('api/examples')).then((r) => r.json()),
    ]);
    if (els.health) els.health.innerHTML = healthHtml(h);
    if (!els.examples) return;
    els.examples.innerHTML = '';
    (ex.examples || []).forEach((item) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'scenario';
      b.innerHTML =
        `<span class="scenario-title">${escapeHtml(item.title || '')}</span>` +
        `<span class="scenario-desc">${escapeHtml(item.description || item.task || '')}</span>`;
      b.onclick = () => { if (els.task) els.task.value = item.task; };
      els.examples.appendChild(b);
    });
  }

  if (els.startBtn) {
    els.startBtn.onclick = async () => {
      if (els.error) els.error.textContent = '';
      els.startBtn.disabled = true;
      clearWork();
      try {
        const res = await fetch(api('api/runs'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ task: els.task ? els.task.value : '' }),
        });
        const data = await res.json();
        if (!res.ok) {
          const detail = data.detail || res.statusText;
          throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
        }
        render(data);
        if (data.quota && els.health) {
          els.health.innerHTML = healthHtml({ ready: true, quota: data.quota });
        } else {
          await refreshHealth();
        }
      } catch (e) {
        if (els.error) els.error.textContent = e.message || String(e);
        await refreshHealth();
      } finally {
        els.startBtn.disabled = false;
      }
    };
  }

  async function confirmWrite(approved) {
    if (!run) return;
    if (els.yesBtn) els.yesBtn.disabled = true;
    if (els.noBtn) els.noBtn.disabled = true;
    if (els.error) els.error.textContent = '';
    try {
      const res = await fetch(api(`api/runs/${run.id}/confirm`), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approved }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || res.statusText);
      render(data);
    } catch (e) {
      if (els.error) els.error.textContent = e.message || String(e);
    } finally {
      if (els.yesBtn) els.yesBtn.disabled = false;
      if (els.noBtn) els.noBtn.disabled = false;
    }
  }

  if (els.yesBtn) els.yesBtn.onclick = () => confirmWrite(true);
  if (els.noBtn) els.noBtn.onclick = () => confirmWrite(false);
  if (els.acceptBtn) els.acceptBtn.onclick = () => clearWork();
  if (els.rejectBtn) els.rejectBtn.onclick = () => clearWork();

  loadMeta().catch((e) => {
    if (els.error) els.error.textContent = e.message;
  });
})();

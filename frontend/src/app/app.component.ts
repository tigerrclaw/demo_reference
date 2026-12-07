import { Component, OnInit, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';

type AgentEvent = {
  kind: string;
  ts?: string;
  text?: string;
  name?: string;
  args?: Record<string, unknown>;
  result?: unknown;
  approved?: boolean;
};

type RunState = {
  id: string;
  task: string;
  status: string;
  events: AgentEvent[];
  answer?: string | null;
  stats?: { steps?: number; tools?: string[]; stop?: string };
  pending?: { name: string; args: Record<string, unknown> } | null;
  package?: {
    files?: {
      'ticket.json'?: unknown;
      'shift_note.md'?: string;
    };
  } | null;
  need_code?: boolean;
  registry?: string[];
  codes_in_task?: string[];
  quota?: { remaining?: number; limit?: number; used?: number; exhausted?: boolean };
};

type Example = { title: string; description: string; task: string };
type StepView = {
  name: string;
  action: string;
  why: string;
  query: string;
  result: string;
  status: string;
  confirm: string;
  source?: string;
};
type DocSource = { doc_id?: string; section?: string; fact?: string; excerpt?: string };

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit {
  private readonly http = inject(HttpClient);
  /** Относительно текущей страницы: /example/ → /example/api/... */
  private readonly apiBase = new URL('.', typeof location !== 'undefined' ? location.href : 'http://localhost/').pathname.replace(/\/?$/, '/');

  private api(path: string): string {
    return `${this.apiBase}${String(path).replace(/^\//, '')}`;
  }

  task = '';
  examples: Example[] = [];
  run: RunState | null = null;
  steps: StepView[] = [];
  final = '';
  busy = false;
  error = '';
  ready = false;
  quotaLabel = '';
  quotaExhausted = false;

  ngOnInit(): void {
    this.http.get<{ ready?: boolean; quota?: { remaining?: number; limit?: number; exhausted?: boolean } }>(this.api('api/health')).subscribe({
      next: (h) => this.applyQuota(h),
    });
    this.http.get<{ examples: Example[] }>(this.api('api/examples')).subscribe({
      next: (r) => {
        this.examples = r.examples || [];
      },
    });
  }

  private applyQuota(h: { ready?: boolean; quota?: { remaining?: number; limit?: number; exhausted?: boolean } }): void {
    this.ready = !!h.ready;
    const q = h.quota;
    this.quotaExhausted = !!q?.exhausted;
    this.quotaLabel = q?.limit ? `${q.remaining}/${q.limit} сегодня` : '';
  }

  useExample(e: Example): void {
    this.task = e.task;
  }

  pickCode(code: string): void {
    const base = this.task.trim().replace(/\s*Код оборудования:\s*\S+\s*$/i, '').trim();
    this.task = `${base} Код оборудования: ${code}.`;
    this.start();
  }

  start(): void {
    this.error = '';
    this.busy = true;
    this.clearWork(false);
    this.http.post<RunState>(this.api('api/runs'), { task: this.task }).subscribe({
      next: (r) => {
        this.applyRun(r);
        if (r.quota) {
          this.applyQuota({ ready: this.ready, quota: r.quota });
        }
        this.busy = false;
      },
      error: (e) => {
        this.busy = false;
        this.error = e?.error?.detail || e.message || 'Ошибка';
        this.http.get<{ ready?: boolean; quota?: { remaining?: number; limit?: number; exhausted?: boolean } }>(this.api('api/health')).subscribe({
          next: (h) => this.applyQuota(h),
        });
      },
    });
  }

  confirmWrite(approved: boolean): void {
    if (!this.run) return;
    this.busy = true;
    this.error = '';
    this.http.post<RunState>(this.api(`api/runs/${this.run.id}/confirm`), { approved }).subscribe({
      next: (r) => {
        this.applyRun(r);
        this.busy = false;
      },
      error: (e) => {
        this.busy = false;
        this.error = e?.error?.detail || e.message || 'Ошибка';
      },
    });
  }

  accept(): void {
    this.clearWork(true);
  }

  reject(): void {
    this.clearWork(true);
  }

  private clearWork(clearError: boolean): void {
    this.run = null;
    this.steps = [];
    this.final = '';
    if (clearError) this.error = '';
  }

  private applyRun(r: RunState): void {
    this.run = r;
    const view = this.buildSteps(r.events || []);
    this.steps = view.steps;
    this.final = view.final;
  }

  private clip(text: unknown, n = 140): string {
    const t = String(text || '').replace(/\s+/g, ' ').trim();
    return t.length > n ? `${t.slice(0, n - 1)}…` : t;
  }

  private toolTitle(name?: string): string {
    const n = String(name || '').replace(/_tool$/, '');
    if (n === 'get_equipment_status') return 'Статус оборудования';
    if (n === 'search_docs') return 'Поиск в документах';
    if (n === 'create_ticket') return 'Создание заявки';
    return n || 'Действие';
  }

  private summarize(name: string | undefined, result: unknown): string {
    const n = String(name || '').replace(/_tool$/, '');
    if (!result || typeof result !== 'object') return this.clip(result);
    const r = result as Record<string, unknown>;
    if (r['blocked_code'] !== undefined) {
      return `Кода «${r['blocked_code']}» нет в обращении — агент подставил его сам, вызов остановлен проверкой`;
    }
    if (r['error']) return `Ошибка: ${this.clip(r['error'], 100)}`;
    if (r['cancelled']) return 'Запись отменена';
    if (n === 'get_equipment_status') {
      const head = [r['equipment_id'], r['status'], r['location']].filter(Boolean).join(' · ');
      const note = r['note'] ? ` ${r['note']}` : '';
      const conflict = r['conflict_with_docs'] ? ` ⚠ ${r['conflict_with_docs']}` : '';
      return `${head}.${note}${conflict}`;
    }
    if (n === 'search_docs') {
      const sources = (r['sources'] as DocSource[] | undefined) || [];
      if (!sources.length) return 'В документах ответа нет';
      return sources
        .map((s) => (s.excerpt || s.fact || '').trim() || 'Найден фрагмент без явного ответа')
        .join('\n\n');
    }
    if (n === 'create_ticket' && r['ticket_id']) {
      return `${r['ticket_id']} · ${r['equipment_id'] || ''} · ${r['priority'] || ''}`.trim();
    }
    return this.clip(JSON.stringify(r), 120);
  }

  readonly statusLabel: Record<string, string> = {
    ok: 'выполнено',
    empty: 'пусто',
    error: 'ошибка',
    blocked: 'заблокировано',
    refused: 'отклонено',
    wait: 'ждёт подтверждения',
  };

  private shortSection(section?: string): string {
    const s = String(section || '').replace(/^#+\s*/, '').trim();
    const num = s.match(/^\d+(\.\d+)*/);
    return num ? `§${num[0]}` : this.clip(s, 40);
  }

  private sourceText(name: string | undefined, result: unknown): string {
    if (this.baseName(name) !== 'search_docs' || !result || typeof result !== 'object') return '';
    const [top, ...rest] = ((result as Record<string, unknown>)['sources'] as DocSource[] | undefined) || [];
    if (!top) return '';
    const main = [top.doc_id, this.shortSection(top.section)].filter(Boolean).join(', ');
    return rest.length ? `${main} (+ ещё ${rest.length})` : main;
  }

  private baseName(name?: string): string {
    return String(name || '').replace(/_tool$/, '');
  }

  private queryText(name: string | undefined, a: Record<string, unknown>): string {
    const n = this.baseName(name);
    if (n === 'get_equipment_status') return String(a['equipment_id'] || '');
    if (n === 'search_docs') return String(a['question'] || '');
    if (n === 'create_ticket') return [a['equipment_id'], a['priority'], a['problem']].filter(Boolean).join(' · ');
    return '';
  }

  private resultStatus(result: unknown): string {
    if (!result || typeof result !== 'object') return 'ok';
    const r = result as Record<string, unknown>;
    if (r['blocked_code'] !== undefined) return 'blocked';
    if (r['error']) return 'error';
    if (r['cancelled']) return 'refused';
    if (Array.isArray(r['sources']) && !(r['sources'] as unknown[]).length) return 'empty';
    return 'ok';
  }

  // Собирает события агента в шаги: действие → зачем → запрос → результат.
  private buildSteps(events: AgentEvent[]): { steps: StepView[]; final: string } {
    const steps: StepView[] = [];
    let final = '';
    let lastThought = '';
    for (const ev of events) {
      if (ev.kind === 'thought') {
        lastThought = ev.text || '';
      } else if (ev.kind === 'tool_call') {
        const args = ev.args || {};
        steps.push({
          name: this.baseName(ev.name),
          action: this.toolTitle(ev.name),
          why: this.clip(args['why'] || lastThought, 220),
          query: this.clip(this.queryText(ev.name, args), 220),
          result: '',
          status: 'wait',
          confirm: '',
        });
        lastThought = '';
      } else if (ev.kind === 'observation') {
        const n = this.baseName(ev.name);
        const step = [...steps].reverse().find((s) => s.name === n && s.status === 'wait');
        const target = step || { name: n, action: this.toolTitle(ev.name), why: '', query: '', result: '', status: 'wait', confirm: '' };
        target.result = this.summarize(ev.name, ev.result);
        target.source = this.sourceText(ev.name, ev.result);
        target.status = this.resultStatus(ev.result);
        if (!step) steps.push(target);
      } else if (ev.kind === 'confirm') {
        const step = [...steps].reverse().find((s) => s.name === 'create_ticket');
        if (step) step.confirm = ev.approved ? 'Подтверждено человеком' : 'Отклонено человеком';
      } else if (ev.kind === 'final') {
        final = ev.text || '';
      }
    }
    return { steps, final };
  }

  pendingSummary(): string {
    const p = this.run?.pending;
    if (!p) return '';
    const a = p.args || {};
    return [
      this.toolTitle(p.name),
      a['why'] ? `Зачем: ${this.clip(a['why'], 160)}` : '',
      a['equipment_id'] ? `Оборудование: ${a['equipment_id']}` : '',
      a['problem'] ? `Проблема: ${a['problem']}` : '',
      a['priority'] ? `Приоритет: ${a['priority']}` : '',
    ].filter(Boolean).join('\n');
  }

  pretty(value: unknown): string {
    return JSON.stringify(value, null, 2);
  }
}

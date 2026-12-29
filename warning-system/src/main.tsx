import React, { useEffect, useState, useCallback, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ShieldCheck,
  ArrowUpRight,
  Bell,
  Search,
  RefreshCw,
  LogOut,
  LayoutDashboard,
  Database,
  Settings2,
  Users,
  Radio,
  ChevronRight,
  X,
  Leaf,
  Clock3,
  Check,
  AlertTriangle,
  Eye,
  KeyRound,
  Activity,
  Globe2,
} from 'lucide-react';
import './styles.css';
import { TaskCenter } from './tasks';
import { RiskTags, riskNames, type Risk } from './risks';
type User = { id: number; username: string; role: string };
type KbReference = {
  title: string;
  standard_no?: string | null;
  clause_no?: string | null;
  status?: string | null;
  authority_level?: string | null;
  content: string;
};
type AlertTier = 'formal' | 'advisory';
type Alert = {
  news_published_at?: string | null;
  id: number;
  news_id: number;
  same_news_count?: number;
  published_at: string;
  is_read: number;
  withdrawn: number;
  alert_tier?: AlertTier;
  advisory_reason?: string;
  title?: string;
  sources?: { url: string; title: string; source_name?: string }[];
  payload: {
    alertTier?: AlertTier;
    advisoryReason?: string;
    evidenceType?: string;
    decisionBasis?: string;
    productionDate?: string;
    eventDate?: string;
    food: string;
    region: string;
    company: string;
    batch: string;
    factor: string;
    impact: string;
    advice: string;
    evidence: string;
    summary: string;
    seasoning: boolean;
    kbBasis?: string;
    kbReferences?: KbReference[];
    risks?: Risk[];
  };
};
const alertTierOf = (alert: Alert): AlertTier =>
  alert.alert_tier === 'advisory' || alert.payload?.alertTier === 'advisory' ? 'advisory' : 'formal';
const advisoryReasonOf = (alert: Alert): string =>
  String(alert.advisory_reason || alert.payload?.advisoryReason || '').trim();
const sortAlertsByTier = (list: Alert[]) =>
  [...list].sort((a, b) => {
    const diff = (alertTierOf(a) === 'advisory' ? 1 : 0) - (alertTierOf(b) === 'advisory' ? 1 : 0);
    return diff || Date.parse(b.published_at) - Date.parse(a.published_at) || b.id - a.id;
  });
async function api(path: string, options: RequestInit = {}) {
  const res = await fetch('/api' + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options.headers },
  });
  const data = await res.json();
  if (!res.ok) {
    if (res.status === 401 && path !== '/login') window.dispatchEvent(new Event('session-expired'));
    throw new Error([data.error, ...(data.details || [])].filter(Boolean).join('；') || '请求失败');
  }
  return data;
}
const send = (path: string, data: unknown = {}, method = 'POST') =>
  api(path, { method, body: JSON.stringify(data) });
const fmt = (value?: string | null) =>
  value
    ? new Date(value).toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      })
    : '暂无记录';
const statusNames: Record<string, string> = {
  pending: '待分析',
  analyzing: '分析中',
  published: '已发布',
  no_warning: '无需预警',
  filtered: '已筛除',
  duplicate: '重复报道',
  crawl_failed: '采集失败',
  analysis_failed: '模型分析失败',
  running: '执行中',
  completed: '已完成',
  partial_failed: '部分失败',
  failed: '失败',
  interrupted: '已中断',
  scheduled: '定时采集',
  manual: '手动采集',
  retry: '失败重试',
  model_retry: '模型失败重试',
  crawl_retry: '采集失败重试',
  scanning: '扫描栏目',
  collecting: '读取正文',
  finished: '已完成',
  new: '新增入库',
  outside: '时间范围外',
  date_unknown: '采集失败',
  read_failed: '采集失败',
  warning: '需要预警',
  none: '未投入分析',
};
function Modal({
  title,
  onClose,
  children,
  compact = false,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
  compact?: boolean;
}) {
  useEffect(() => {
    const fn = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', fn);
    const prev = document.activeElement as HTMLElement;
    const button = document.querySelector<HTMLButtonElement>('.modal .close');
    button?.focus();
    return () => {
      document.removeEventListener('keydown', fn);
      prev?.focus();
    };
  }, [onClose]);
  return (
    <div className="overlay" onClick={onClose}>
      <section
        className={compact ? 'modal modal-compact' : 'modal'}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
      >
        <header>
          <div>
            <span className="eyebrow">FOOD SAFETY INSIGHT</span>
            <h2>{title}</h2>
          </div>
          <button className="icon-button close" onClick={onClose} aria-label="关闭">
            <X size={20} />
          </button>
        </header>
        {children}
      </section>
    </div>
  );
}
function Brand() {
  return (
    <div className="brand">
      <span className="brand-icon">
        <ShieldCheck size={27} />
      </span>
      <div>
        <strong>
          食安瞭望<span>FOOD SAFETY</span>
        </strong>
        <small>食品安全预警系统</small>
      </div>
    </div>
  );
}
function Login({ onLogin }: { onLogin: (user: User) => void }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <main className="login">
      <section className="login-story">
        <Brand />
        <div className="login-copy">
          <span className="eyebrow">INFORMATION INTO AWARENESS</span>
          <h1>
            让每一条风险信号，
            <br />
            都被及时看见。
          </h1>
          <p>
            汇集食品安全资讯，以智能分析连接新闻与风险。
            <br />
            为每一次关注，提供清晰、可追溯的依据。
          </p>
          <div className="orbit">
            <ShieldCheck size={72} />
            <span className="orbit-label first">
              <Activity size={16} /> 持续监测
            </span>
            <span className="orbit-label second">
              <Leaf size={16} /> 食品安全
            </span>
            <span className="orbit-label third">
              <Eye size={16} /> 风险洞察
            </span>
          </div>
        </div>
        <footer>食品资讯监测 · 模型辅助分析 · 预警及时触达</footer>
      </section>
      <section className="login-form">
        <div className="login-box">
          <span className="eyebrow">WELCOME BACK</span>
          <h2>欢迎登录</h2>
          <p className="muted">登录账号，查看最新食品安全动态。</p>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              setBusy(true);
              setError('');
              const d = new FormData(e.currentTarget);
              try {
                onLogin(await send('/login', Object.fromEntries(d)));
              } catch (e) {
                setError((e as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            <label>
              账号
              <input
                name="username"
                autoComplete="username"
                placeholder="请输入账号"
                required
                maxLength={64}
              />
            </label>
            <label>
              密码
              <input
                name="password"
                type="password"
                autoComplete="current-password"
                placeholder="请输入密码"
                required
                maxLength={128}
              />
            </label>
            {error && (
              <div className="error" role="alert">
                {error}
              </div>
            )}
            <button className="button primary wide" disabled={busy}>
              {busy ? '正在登录…' : '登录系统'}
              <ArrowUpRight size={18} />
            </button>
          </form>
          <div className="login-note">
            <ShieldCheck size={18} />
            <p>
              账号由开发者统一创建。
              <br />
              首次使用，请联系系统管理员。
            </p>
          </div>
        </div>
        <footer>食安瞭望 / Food Safety Early Warning System</footer>
      </section>
    </main>
  );
}
function CollapsibleKbRefText({ content }: { content: string }) {
  const [expanded, setExpanded] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const textRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    setExpanded(false);
  }, [content]);

  useEffect(() => {
    const el = textRef.current;
    if (!el || expanded) return;
    const measure = () => {
      setOverflows(el.scrollHeight > el.clientHeight + 2 || content.length > 180);
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [content, expanded]);

  return (
    <div className="kb-ref-body">
      <p ref={textRef} className={expanded ? 'kb-ref-text expanded' : 'kb-ref-text collapsed'}>
        {content}
      </p>
      {(overflows || expanded) && (
        <div className="kb-ref-toggle-row">
          <button
            type="button"
            className="kb-ref-toggle-btn"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? '收起' : '展开全文'}
          </button>
        </div>
      )}
    </div>
  );
}
function AlertDetail({ alert }: { alert: Alert }) {
  const a = alert.payload;
  const tier = alertTierOf(alert);
  const isAdvisory = tier === 'advisory';
  const advisoryReason = advisoryReasonOf(alert);
  const [copiedTip, setCopiedTip] = useState('');
  const askQaWithAlert = () => {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage(
        {
          type: 'seasoning-qa:ask-alert',
          alert: {
            id: alert.id,
            title: alert.title || '',
            alertTier: tier,
            advisoryReason,
            food: a.food,
            region: a.region,
            company: a.company,
            batch: a.batch,
            factor: a.factor,
            summary: a.summary,
            evidence: a.evidence,
            seasoning: a.seasoning,
            kbBasis: a.kbBasis || '',
            kbReferences: a.kbReferences || [],
          },
        },
        window.location.origin,
      );
      return;
    }
    const template = isAdvisory
      ? [
          '以下为黄色参考提醒（尚未获官方抽检实锤），请重点分析可能涉及的原料风险因素、对应国标控制指标与企业预防排查建议：',
          `线索标题：${alert.title || `${a.region ? a.region + ' ' : ''}${a.food}风险参考提醒`}`,
          `涉及原料/品类：${a.food}${a.seasoning ? '（调味品相关）' : ''}`,
          a.region ? `涉及地区：${a.region}` : '',
          a.company ? `提及主体：${a.company}` : '',
          a.batch ? `提及范围：${a.batch}` : '',
          `风险线索：${a.factor}`,
          advisoryReason ? `风险影响提示：${advisoryReason}` : '',
          `原文证据摘录：「${a.evidence}」`,
          '请重点分析可能涉及的原料风险因素、对应现行国标控制指标及企业预防排查建议。',
        ]
          .filter(Boolean)
          .join('\n')
      : [
          '请结合我国现行食品安全法律法规与标准，针对以下风险预警事件进行分析：',
          `事件标题：${alert.title || `${a.region ? a.region + ' ' : ''}${a.food}食品安全风险预警`}`,
          `涉事食品：${a.food}${a.seasoning ? '（调味品相关）' : ''}`,
          a.region ? `涉及地区：${a.region}` : '',
          a.company ? `涉及企业：${a.company}` : '',
          a.batch ? `涉及批次/范围：${a.batch}` : '',
          `风险因素：${a.factor}`,
          `原文证据摘录：「${a.evidence}」`,
          '请问该涉事食品及指标涉及哪些现行食品安全标准限值、合规判定依据及违法处置规定？',
        ]
          .filter(Boolean)
          .join('\n');
    navigator.clipboard?.writeText(template).catch(() => {});
    setCopiedTip('已复制结构化提问背景，可前往问答系统粘贴提问');
  };
  const ifPresent = (label: string, value?: string): [string, string][] => value ? [[label, value]] : [];
  const fields: [string, React.ReactNode][] = [
    ['事件摘要', a.summary],
    ...ifPresent('分级依据', a.evidenceType && a.evidenceType + ' · ' + a.decisionBasis),
    ...ifPresent('事件日期', a.eventDate),
    ...ifPresent('生产日期', a.productionDate),
    ['涉及企业', a.company || (isAdvisory ? '早期线索暂未明确（待核实）' : '原文未明确')],
    [
      '涉及批次 / 范围',
      a.batch || (isAdvisory ? '尚无官方抽检批次（以原文线索范围为准）' : '以新闻描述的涉事产品为限'),
    ],
    ['风险分类', a.risks?.length ? (
      <>
        <RiskTags risks={a.risks} />
        {a.risks.map((risk, index) => (
          <p key={index}><strong>{risk.subtype}</strong>：{risk.note}</p>
        ))}
      </>
    ) : '原文未明确'],
    ['风险因素', a.factor],
    ['影响', a.impact || '原文未明确'],
    ['关注事项', a.advice || (isAdvisory ? '建议结合对应国标控制指标提前开展原料预防排查，并关注后续官方通报' : '关注后续监管通报及涉事产品信息')],
  ];
  if (alert.news_published_at)
    fields.unshift(['原文发布日期', new Date(alert.news_published_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' })]);
  if (alert.title) fields.unshift(['相关新闻', alert.title]);
  return (
    <div className="detail">
      <div className="tag-row">
        {isAdvisory ? (
          <>
            <span className="tag tier-advisory">黄色参考提醒</span>
            <span className="tag tier-unverified">参考提醒·待核实</span>
          </>
        ) : (
          <span className="tag tier-formal">红色正式预警</span>
        )}
        {a.seasoning && <span className="tag green">调味品相关</span>}
        <span className="muted">预警发布于 {fmt(alert.published_at)}</span>
      </div>
      <div className="alert-detail-head">
        <h3>
          {a.region} {a.food}
        </h3>
        <button
          type="button"
          className={`button primary ask-qa-btn ${isAdvisory ? 'ask-qa-advisory' : ''}`}
          onClick={askQaWithAlert}
        >
          {isAdvisory ? '围绕此线索向问答系统提问' : '带入此事件向问答系统提问'}
          <ArrowUpRight size={16} />
        </button>
      </div>
      {copiedTip && <p className="tag green">{copiedTip}</p>}
      {isAdvisory && advisoryReason && (
        <div className="advisory-reason-box" role="note" aria-label="黄色参考提醒风险影响提示">
          <h4>参考提醒·待核实 · 风险影响提示</h4>
          <p>{advisoryReason}</p>
        </div>
      )}
      <table className="alert-detail-table" aria-label="预警分析信息">
        <colgroup>
          <col className="alert-detail-label" />
          <col />
        </colgroup>
        <tbody>
          {fields.map(([label, value]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <blockquote>
        <span>原文证据</span>
        {a.evidence}
      </blockquote>
      <div className="kb-reference-box" aria-label="关联知识库法规与标准依据">
        <h4>关联知识库法规与标准依据</h4>
        {a.kbBasis && <p className="kb-basis-summary">{a.kbBasis}</p>}
        {a.kbReferences && a.kbReferences.length > 0 ? (
          <div className="kb-reference-list">
            {a.kbReferences.map((ref, idx) => (
              <div className="kb-reference-card" key={`${ref.standard_no || ref.title}-${idx}`}>
                <div className="kb-reference-card-top">
                  <strong>
                    {ref.standard_no && !ref.title.includes(ref.standard_no)
                      ? `${ref.standard_no} ${ref.title}`
                      : ref.title}
                  </strong>
                  <span className="kb-reference-badges">
                    {ref.clause_no && <span className="tag neutral">{ref.clause_no}</span>}
                    {ref.status && <span className="tag green">{ref.status}</span>}
                  </span>
                </div>
                <CollapsibleKbRefText content={ref.content} />
              </div>
            ))}
          </div>
        ) : (
          !a.kbBasis && (
            <p className="muted">未匹配到专项入库法规或标准条款，当前仅依据新闻正文分析。</p>
          )
        )}
      </div>
      <p className="footnote">
        {isAdvisory
          ? '本条为黄色参考提醒（尚未获官方抽检实锤），仅供提前风险排查与关注，由模型辅助生成。'
          : '本分析对应新闻中的具体对象及范围，由模型辅助生成。'}
      </p>
      {alert.sources && (
        <div className="source-list">
          <h4>原文链接</h4>
          {alert.sources.map((s) => (
            <a href={s.url} target="_blank" rel="noreferrer" key={s.url}>
              <span>
                {s.title}
                <small className="source-url">{s.url}</small>
              </span>
              <ArrowUpRight size={15} />
            </a>
          ))}
        </div>
      )}
    </div>
  );
}
function Dashboard({ notify }: { notify: (text: string) => void }) {
  const [dates, setDates] = useState({ start: '', end: '' });
  return (
    <DashboardFeed
      key={`${dates.start}|${dates.end}`}
      notify={notify}
      dates={dates}
      onDates={setDates}
    />
  );
}
function DashboardFeed({
  notify,
  dates,
  onDates,
}: {
  notify: (text: string) => void;
  dates: { start: string; end: string };
  onDates: (dates: { start: string; end: string }) => void;
}) {
  const [data, setData] = useState<any>({ items: [], unread: 0 });
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [detail, setDetail] = useState<Alert | null>(null);
  const [filter, setFilter] = useState<'all' | 'unread'>('all');
  const [tierFilter, setTierFilter] = useState<'all' | AlertTier>('all');
  const [draftDates, setDraftDates] = useState(dates);
  const alertUrl = useCallback(
    (paging: Record<string, string | number> = {}) => {
      const params = new URLSearchParams();
      if (dates.start) params.set('startDate', dates.start);
      if (dates.end) params.set('endDate', dates.end);
      for (const [key, value] of Object.entries(paging)) params.set(key, String(value));
      const query = params.toString();
      return '/alerts' + (query ? '?' + query : '');
    },
    [dates.start, dates.end],
  );
  const cursor = useRef(0);
  const generation = useRef<number | null>(null);
  const inFlight = useRef(false);
  const cards = useRef<HTMLDivElement>(null);
  const paused = useRef(false);
  const [autoScroll, setAutoScroll] = useState(true);
  const refresh = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      let next = await api(alertUrl(cursor.current ? { after: cursor.current } : {}));
      if (generation.current !== null && generation.current !== (next.generation ?? 0))
        next = await api(alertUrl());
      let incoming = next.items;
      while (next.hasMore) {
        const page = await api(alertUrl({ after: next.cursor }));
        if ((page.generation ?? 0) !== (next.generation ?? 0)) {
          next = await api(alertUrl());
          incoming = next.items;
        } else {
          next = page;
          incoming = [...incoming, ...next.items];
        }
      }
      const replaced = generation.current !== null && generation.current !== (next.generation ?? 0);
      generation.current = next.generation ?? 0;
      if (replaced) {
        setDetail(null);
        cards.current?.scrollTo({ left: 0 });
      }
      cursor.current = next.cursor;
      setData((old: any) => {
        // Keep the latest 100 per tier, plus any history explicitly loaded by the user.
        const remaining = { formal: 100, advisory: 100 };
        if (!replaced) {
          for (const tier of ['formal', 'advisory'] as const) {
            const loaded = old.items.filter((a: Alert) => alertTierOf(a) === tier).length;
            remaining[tier] = Math.max(100, loaded);
          }
        }
        return {
          ...next,
          items: sortAlertsByTier(
            [
              ...incoming,
              ...(replaced ? [] : old.items).filter(
                (a: Alert) =>
                  !incoming.some((n: Alert) => n.id === a.id) && !next.withdrawnIds?.includes(a.id),
              ),
            ].map((a: Alert) => ({ ...a, is_read: next.readIds?.includes(a.id) ? 1 : a.is_read })),
          ).filter(a => remaining[alertTierOf(a)]-- > 0),
        };
      });
      setDetail((current) => (current && next.withdrawnIds?.includes(current.id) ? null : current));
      setError('');
      if (document.visibilityState === 'visible') {
        const result = await send('/notifications/claim');
        if (result.count) notify(`收到 ${result.count} 条新增预警，已更新到最新动态。`);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
      inFlight.current = false;
    }
  }, [notify, alertUrl]);
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 30000);
    const visible = () => {
      if (document.visibilityState === 'visible') refresh();
    };
    document.addEventListener('visibilitychange', visible);
    window.addEventListener('online', refresh);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visible);
      window.removeEventListener('online', refresh);
    };
  }, [refresh]);
  const formalCount =
    data.counts?.formal ?? data.items.filter((a: Alert) => alertTierOf(a) === 'formal').length;
  const advisoryCount =
    data.counts?.advisory ?? data.items.filter((a: Alert) => alertTierOf(a) === 'advisory').length;
  const formalUnread =
    data.filteredTierUnread?.formal ??
    data.tierUnread?.formal ??
    data.items.filter((a: Alert) => alertTierOf(a) === 'formal' && !a.is_read).length;
  const advisoryUnread =
    data.filteredTierUnread?.advisory ??
    data.tierUnread?.advisory ??
    data.items.filter((a: Alert) => alertTierOf(a) === 'advisory' && !a.is_read).length;
  const historyQueries = (['formal', 'advisory'] as const).flatMap(tier => {
    if (tierFilter !== 'all' && tierFilter !== tier) return [];
    const loaded = data.items.filter((a: Alert) => alertTierOf(a) === tier);
    const count = tier === 'formal' ? formalCount : advisoryCount;
    return loaded.length < count ? [{ tier, before: loaded.at(-1)?.id }] : [];
  });
  const tierScopedItems: Alert[] =
    tierFilter === 'all'
      ? data.items
      : data.items.filter((a: Alert) => alertTierOf(a) === tierFilter);
  const items: Alert[] = filter === 'unread'
    ? tierScopedItems.filter((a: Alert) => !a.is_read)
    : tierScopedItems;
  const scopedUnread =
    tierFilter === 'formal'
      ? formalUnread
      : tierFilter === 'advisory'
      ? advisoryUnread
      : data.filteredUnread ?? data.unread ?? formalUnread + advisoryUnread;
  useEffect(() => {
    const timer = setInterval(() => {
      const node = cards.current;
      if (
        !node ||
        !autoScroll ||
        paused.current ||
        document.hidden ||
        detail ||
        window.matchMedia('(prefers-reduced-motion: reduce)').matches
      )
        return;
      const atEnd = node.scrollLeft + node.clientWidth >= node.scrollWidth - 5;
      node.scrollTo({
        left: atEnd ? 0 : node.scrollLeft + node.clientWidth - 48,
        behavior: 'smooth',
      });
    }, 8000);
    return () => clearInterval(timer);
  }, [autoScroll, detail]);
  const open = async (a: Alert) => {
    try {
      const fresh = await api(`/alerts/${a.id}`);
      await send(`/alerts/${a.id}/read`);
      const tier = alertTierOf(a);
      const dec = a.is_read ? 0 : 1;
      setDetail(fresh);
      setData((d: any) => ({
        ...d,
        unread: Math.max(0, (d.unread ?? 0) - dec),
        filteredUnread: Math.max(0, (d.filteredUnread ?? d.unread ?? 0) - dec),
        tierUnread: d.tierUnread
          ? {
              ...d.tierUnread,
              total: Math.max(0, (d.tierUnread.total ?? 0) - dec),
              formal: Math.max(0, (d.tierUnread.formal ?? 0) - (tier === 'formal' ? dec : 0)),
              advisory: Math.max(0, (d.tierUnread.advisory ?? 0) - (tier === 'advisory' ? dec : 0)),
            }
          : d.tierUnread,
        filteredTierUnread: d.filteredTierUnread
          ? {
              ...d.filteredTierUnread,
              total: Math.max(0, (d.filteredTierUnread.total ?? 0) - dec),
              formal: Math.max(
                0,
                (d.filteredTierUnread.formal ?? 0) - (tier === 'formal' ? dec : 0),
              ),
              advisory: Math.max(
                0,
                (d.filteredTierUnread.advisory ?? 0) - (tier === 'advisory' ? dec : 0),
              ),
            }
          : d.filteredTierUnread,
        items: d.items.map((x: Alert) => (x.id === a.id ? { ...x, is_read: 1 } : x)),
      }));
    } catch (e) {
      notify((e as Error).message);
      refresh();
    }
  };
  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">SAFETY INTELLIGENCE / 风险动态</span>
          <h1>
            食品安全预警
            <span className="live">
              <i /> 实时关注
            </span>
          </h1>
          <p>从新闻中发现风险，让关注更有依据。</p>
        </div>
        <div className="page-actions">
          <span className="muted">
            <Clock3 size={15} /> 每 {data.intervalHours || 24} 小时自动采集
          </span>
        </div>
      </div>
      <section className="feed">
        <div className="section-heading">
          <div>
            <h2>
              近期预警动态 <span>RECENT ALERTS</span>
            </h2>
            <p>聚焦具体对象，关注风险变化</p>
          </div>
          <div className="carousel-controls">
            <div className="legend">
              <i /> 新增未读
            </div>
            {items.length > 1 && (
              <>
                <button className="text-button" onClick={() => setAutoScroll((v) => !v)}>
                  {autoScroll ? '暂停滚动' : '自动滚动'}
                </button>
                <button
                  className="icon-button"
                  aria-label="上一组预警"
                  onClick={() =>
                    cards.current?.scrollBy({
                      left: -(cards.current.clientWidth - 48),
                      behavior: 'smooth',
                    })
                  }
                >
                  ‹
                </button>
                <button
                  className="icon-button"
                  aria-label="下一组预警"
                  onClick={() =>
                    cards.current?.scrollBy({
                      left: cards.current.clientWidth - 48,
                      behavior: 'smooth',
                    })
                  }
                >
                  ›
                </button>
              </>
            )}
          </div>
        </div>
        <div className="feed-toolbar">
          <div className="feed-filter-groups">
            <div className="tabs tier-tabs" role="group" aria-label="按预警档位筛选">
              <button
                type="button"
                className={tierFilter === 'all' ? 'active' : ''}
                aria-pressed={tierFilter === 'all'}
                onClick={() => {
                  setTierFilter('all');
                  cards.current?.scrollTo({ left: 0 });
                }}
              >
                全部 <b>{data.counts?.total ?? data.items.length}</b>
              </button>
              <button
                type="button"
                className={`tier-tab-formal ${tierFilter === 'formal' ? 'active' : ''}`}
                aria-pressed={tierFilter === 'formal'}
                onClick={() => {
                  setTierFilter('formal');
                  cards.current?.scrollTo({ left: 0 });
                }}
              >
                <span className="tier-dot formal" aria-hidden="true" />
                红色正式预警 <b>{formalCount}</b>
                {formalUnread > 0 && <em className="tier-unread-pill formal">{formalUnread} 未读</em>}
              </button>
              <button
                type="button"
                className={`tier-tab-advisory ${tierFilter === 'advisory' ? 'active' : ''}`}
                aria-pressed={tierFilter === 'advisory'}
                onClick={() => {
                  setTierFilter('advisory');
                  cards.current?.scrollTo({ left: 0 });
                }}
              >
                <span className="tier-dot advisory" aria-hidden="true" />
                黄色参考提醒 <b>{advisoryCount}</b>
                {advisoryUnread > 0 && <em className="tier-unread-pill advisory">{advisoryUnread} 未读</em>}
              </button>
            </div>
            <div className="tabs">
              <button className={filter === 'all' ? 'active' : ''} onClick={() => setFilter('all')}>
                全部动态 <b>{tierScopedItems.length}</b>
              </button>
              <button className={filter === 'unread' ? 'active' : ''} onClick={() => setFilter('unread')}>
                未读预警 <b>{scopedUnread}</b>
              </button>
            </div>
          </div>
          <form
            className="date-filter"
            aria-label="按预警发布时间筛选"
            onSubmit={(e) => {
              e.preventDefault();
              onDates(draftDates);
            }}
          >
            <Clock3 size={14} />
            <span>发布时间</span>
            <input
              type="date"
              data-empty={!draftDates.start}
              aria-label="开始日期"
              value={draftDates.start}
              max={draftDates.end || undefined}
              onChange={(e) => setDraftDates({ ...draftDates, start: e.target.value })}
            />
            <span>至</span>
            <input
              type="date"
              data-empty={!draftDates.end}
              aria-label="结束日期"
              value={draftDates.end}
              min={draftDates.start || undefined}
              onChange={(e) => setDraftDates({ ...draftDates, end: e.target.value })}
            />
            <button className="button primary" type="submit">
              筛选
            </button>
            <button
              className="text-button"
              type="button"
              onClick={() => {
                setDraftDates({ start: '', end: '' });
                onDates({ start: '', end: '' });
              }}
            >
              重置
            </button>
          </form>
        </div>
        {error && (
          <div className="error" role="alert">
            连接暂时不可用：{error}。已保留最近内容，将自动重试。
          </div>
        )}
        {data.lastJob &&
          (data.lastJob.status === 'failed' ||
            (data.lastJob.status === 'partial_failed' && data.viewerRole === 'developer')) && (
            <div className="notice">
              <AlertTriangle size={16} />
              {data.lastJob.status === 'failed'
                ? '最近一次采集任务执行失败，当前展示已保存内容，开发者可在后台查看详情。'
                : (() => {
                    let s: any = {};
                    try {
                      s = JSON.parse(data.lastJob.summary || '{}');
                    } catch {}
                    const parts = [
                      s.pageFailed ? `栏目页采集失败 ${s.pageFailed} 处` : '',
                      (s.readFailed || 0) + (s.dateUnknown || 0)
                        ? `文章读取失败 ${(s.readFailed || 0) + (s.dateUnknown || 0)} 篇`
                        : '',
                      s.modelFailed ? `模型分析失败 ${s.modelFailed} 篇` : '',
                      s.attachmentWarnings ? `扫描件附件待核查 ${s.attachmentWarnings} 篇` : '',
                    ].filter(Boolean);
                    return `最近采集任务存在部分异常${
                      parts.length ? `（${parts.join('、')}）` : ''
                    }，当前展示已保存内容，可在「任务中心」查看分类明细。`;
                  })()}
            </div>
          )}
        <div
          className="alert-grid"
          ref={cards}
          onPointerEnter={() => {
            paused.current = true;
          }}
          onPointerLeave={() => {
            paused.current = false;
          }}
          onFocusCapture={() => {
            paused.current = true;
          }}
          onBlurCapture={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget)) paused.current = false;
          }}
        >
          {items.map((a) => {
            const isAdvisory = alertTierOf(a) === 'advisory';
            const advisoryReason = advisoryReasonOf(a);
            const sameNewsCount =
              a.same_news_count ?? data.items.filter((x: Alert) => x.news_id === a.news_id).length;
            const formalCardDesc = (
              a.payload.impact ||
              a.payload.evidence ||
              a.payload.summary ||
              ''
            ).trim();
            return (
              <button
                className={`alert-card ${isAdvisory ? 'tier-advisory' : 'tier-formal'} ${!a.is_read ? 'unread' : ''}`}
                key={a.id}
                onClick={() => open(a)}
              >
                <div className="card-top">
                  <div className="card-badges">
                    {isAdvisory ? (
                      <>
                        <span className="tag tier-advisory">黄色参考提醒</span>
                        <span className="tag tier-unverified">参考提醒·待核实</span>
                      </>
                    ) : (
                      <span className="tag tier-formal">红色正式预警</span>
                    )}
                    {a.payload.seasoning && <span className="tag green">调味品相关</span>}
                    {sameNewsCount > 1 && (
                      <span
                        className="tag neutral same-source-tag"
                        title={
                          a.title
                            ? `同属汇总通报《${a.title}》，共拆出 ${sameNewsCount} 项独立预警对象`
                            : `同源汇总通报拆出 ${sameNewsCount} 项独立预警对象`
                        }
                      >
                        同源通报拆出 {sameNewsCount} 项
                      </span>
                    )}
                  </div>
                  <span className="card-time">
                    {!a.is_read && <i />}
                    {fmt(a.published_at)}
                  </span>
                </div>
                <h3>
                  {a.payload.region && <span>{a.payload.region} · </span>}
                  {a.payload.food}
                </h3>
                <RiskTags risks={a.payload.risks}/>
                <p className="card-factor">{a.payload.factor}</p>
                {isAdvisory && advisoryReason ? (
                  <div className="card-advisory-reason">
                    <span className="card-advisory-reason-text">
                      <strong>风险影响提示：</strong>
                      {advisoryReason}
                    </span>
                  </div>
                ) : (
                  <p className="card-summary">{formalCardDesc}</p>
                )}
                <div className="card-bottom">
                  <span>
                    <Globe2 size={14} />
                    {a.payload.region || '原文未明确地区'}
                  </span>
                  <span>
                    {isAdvisory ? '查看线索详情' : '查看分析'}
                    <ArrowUpRight size={16} />
                  </span>
                </div>
              </button>
            );
          })}
        </div>
        {!items.length && (
          <div className="empty">
            <ShieldCheck size={38} />
            <h3>
              {loading
                ? '正在获取动态…'
                : filter === 'unread'
                ? '暂时没有未读预警'
                : '暂无符合条件的预警'}
            </h3>
            <p>
              {loading
                ? '请稍候'
                : data.items.length
                ? '可以切换分类或调整时间范围。'
                : dates.start || dates.end
                ? '所选时间范围内暂无预警，可调整日期或重置筛选。'
                : '后台完成新闻采集和分析后，预警将在这里展示。'}
            </p>
          </div>
        )}
        {historyQueries.length > 0 && (
          <button
            className="button load-more"
            onClick={async () => {
              try {
                const pages = await Promise.all(historyQueries.map(({ tier, before }) =>
                  api(alertUrl(before ? { tier, before } : { tier })),
                ));
                if (pages.some(page => (page.generation ?? 0) !== generation.current)) {
                  await refresh();
                  return;
                }
                setData((d: any) => ({
                  ...d,
                  items: sortAlertsByTier([
                    ...d.items,
                    ...pages.flatMap(page => page.items).filter((a: Alert) => !d.items.some((x: Alert) => x.id === a.id)),
                  ]),
                }));
              } catch (e) {
                notify((e as Error).message);
              }
            }}
          >
            加载更早消息
          </button>
        )}
        <div className="feed-footer">
          <span>
            <Activity size={14} /> 页面每 30 秒检查新增内容
          </span>
          <span>最近采集：{fmt(data.lastJob?.finished_at)}</span>
        </div>
      </section>
      <div className="metrics">
        <Metric
          icon={<AlertTriangle />}
          label="红色正式预警"
          value={data.tierCounts?.formal ?? formalCount}
          suffix="条"
          sub={`待阅读 ${data.tierUnread?.formal ?? formalUnread} 条`}
          accent
        />
        <Metric
          icon={<Bell />}
          label="黄色参考提醒"
          value={data.tierCounts?.advisory ?? advisoryCount}
          suffix="条"
          sub={`待阅读 ${data.tierUnread?.advisory ?? advisoryUnread} 条 · 待核实`}
        />
        <Metric icon={<Clock3 />} label="最近消息发布" value={fmt(data.lastPublished)} />
        <Metric
          icon={<RefreshCw />}
          label="最近采集状态"
          value={
            data.lastJob ? statusNames[data.lastJob.status] || data.lastJob.status : '等待首次采集'
          }
          sub={fmt(data.lastJob?.finished_at || data.lastJob?.started_at)}
        />
      </div>
      <section className="hero">
        <div className="hero-text">
          <span className="hero-kicker">
            <Radio size={14} /> 食品安全情报监测
          </span>
          <h2>
            读懂资讯背后的
            <br />
            食品安全信号<span>。</span>
          </h2>
          <p>
            追踪监管、抽检与供应链动态，
            <br />
            聚焦具体食品，呈现有依据的风险分析。
          </p>
          <div className="hero-footer">
            <span>
              <Check size={14} /> 新闻持续汇集
            </span>
            <span>
              <Check size={14} /> 智能辅助分析
            </span>
            <span>
              <Check size={14} /> 新增合并提醒
            </span>
          </div>
        </div>
        <div className="hero-art">
          <div className="radar">
            <div className="radar-core">
              <ShieldCheck size={50} />
            </div>
            <span className="radar-dot dot1" />
            <span className="radar-dot dot2" />
            <span className="radar-dot dot3" />
          </div>
          <div className="radar-caption">
            <span className="pulse" /> RISK SIGNAL MONITORING
          </div>
        </div>
      </section>
      {detail && (
        <Modal title="预警分析详情" onClose={() => setDetail(null)}>
          <AlertDetail alert={detail} />
        </Modal>
      )}
    </>
  );
}
function Metric({
  icon,
  label,
  value,
  suffix,
  sub,
  accent,
}: {
  icon: React.ReactNode;
  label: string;
  value: any;
  suffix?: string;
  sub?: string;
  accent?: boolean;
}) {
  return (
    <div className={`metric ${accent ? 'metric-accent' : ''}`}>
      <span className="metric-icon">{icon}</span>
      <div>
        <label>{label}</label>
        <strong>
          {value}
          <small>{suffix}</small>
        </strong>
        {sub && <span className="metric-sub">{sub}</span>}
      </div>
    </div>
  );
}
const alertsPerPage = 15;

const FACTOR_CATEGORY_OPTIONS = [
  '境外监管通报',
  '气象环境因素',
  '投诉舆情反馈',
  '监督抽检通告',
  '行业综合资讯',
] as const;

const INITIAL_DAY_OPTIONS = [
  { value: 3, label: '近 3 天（72 小时，日常默认）' },
  { value: 7, label: '近 7 天（一周回溯）' },
  { value: 30, label: '近 30 天（月度回溯）' },
  { value: 90, label: '近 90 天（季度回溯）' },
  { value: 180, label: '近 180 天（半年回溯）' },
  { value: 365, label: '近 365 天（一年回溯）' },
  { value: 730, label: '近 730 天（两年回溯）' },
];

const MAX_ARTICLE_OPTIONS = [
  { value: 3, label: '每源最多 3 篇（极速试采）' },
  { value: 5, label: '每源最多 5 篇（快速试采）' },
  { value: 10, label: '每源最多 10 篇' },
  { value: 15, label: '每源最多 15 篇（默认推荐）' },
  { value: 20, label: '每源最多 20 篇' },
  { value: 50, label: '每源最多 50 篇' },
];

function factorTagClass(category?: string) {
  switch (category) {
    case '境外监管通报':
      return 'factor-overseas';
    case '气象环境因素':
      return 'factor-weather';
    case '投诉舆情反馈':
      return 'factor-complaint';
    case '监督抽检通告':
      return 'factor-inspection';
    default:
      return 'factor-industry';
  }
}

type CollectionSource = {
  url: string;
  name: string;
  factorCategory?: string;
  enabled: boolean;
  last_end?: string;
  latest?: { status: string; error?: string };
};

function CollectionSources({
  sources,
  initialDays,
  maxArticlesPerSource,
  busy,
  onChange,
  onCrawlerOptionChange,
  onSave,
}: {
  sources: CollectionSource[];
  initialDays: number;
  maxArticlesPerSource: number;
  busy: boolean;
  onChange: (sources: CollectionSource[]) => void;
  onCrawlerOptionChange: (patch: { initialDays?: number; maxArticlesPerSource?: number }) => void;
  onSave: () => void;
}) {
  const [editor, setEditor] = useState<{ index: number; name: string; url: string; factorCategory: string } | null>(null);
  const closeEditor = useCallback(() => setEditor(null), []);
  const duplicate = editor && sources.some((source, index) =>
    index !== editor.index && (source.url === editor.url.trim() || source.name === editor.name.trim()),
  );

  return (
    <>
      <div className="crawler-window-settings">
        <label>
          首次 / 手动回溯采集时间窗
          <select
            aria-label="首次或手动回溯天数"
            value={initialDays}
            disabled={busy}
            onChange={(e) => onCrawlerOptionChange({ initialDays: Number(e.target.value) })}
          >
            {INITIAL_DAY_OPTIONS.some((o) => o.value === initialDays) ? null : (
              <option value={initialDays}>近 {initialDays} 天</option>
            )}
            {INITIAL_DAY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          单源单轮最大新采集分析篇数
          <select
            aria-label="单源单轮最大分析篇数"
            value={maxArticlesPerSource}
            disabled={busy}
            onChange={(e) => onCrawlerOptionChange({ maxArticlesPerSource: Number(e.target.value) })}
          >
            {MAX_ARTICLE_OPTIONS.some((o) => o.value === maxArticlesPerSource) ? null : (
              <option value={maxArticlesPerSource}>每源最多 {maxArticlesPerSource} 篇</option>
            )}
            {MAX_ARTICLE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="muted">勾选要采集的多因素公开栏目，保存后生效。支持境外出口审核与通报、气象与温湿储运环境、消费者投诉与舆情反馈、监督抽检通告及调味品行业资讯栏目（均采用公开合规无验证码来源）。</p>
      <div className="source-status-list">
        {sources.map((source, index) => (
          <div className="source-status" key={source.url}>
            <div className="source-row">
              <label className="source-toggle">
                <input
                  type="checkbox"
                  checked={source.enabled}
                  disabled={busy}
                  onChange={(e) => onChange(sources.map((entry, i) =>
                    i === index ? { ...entry, enabled: e.target.checked } : entry,
                  ))}
                />
                <span>{source.name}</span>
                <span className={`tag ${factorTagClass(source.factorCategory)}`}>
                  {source.factorCategory || '行业综合资讯'}
                </span>
              </label>
              <div className="table-actions">
                <button className="text-button" disabled={busy} onClick={() => setEditor({ index, name: source.name, url: source.url, factorCategory: source.factorCategory || '行业综合资讯' })}>编辑</button>
                <button className="text-button red" disabled={busy} onClick={() => {
                  if (confirm(`从采集列表删除「${source.name}」？`)) onChange(sources.filter((_, i) => i !== index));
                }}>删除</button>
              </div>
            </div>
            <a href={source.url} target="_blank" rel="noreferrer">{source.url}</a>
            <small>上次成功覆盖截止：{fmt(source.last_end)} · 最近结果：{statusNames[source.latest?.status ?? ''] || source.latest?.status || '尚未采集'}</small>
            {source.latest?.error && <details><summary>查看失败原因</summary><p className="error">{source.latest.error}</p></details>}
          </div>
        ))}
        {!sources.length && <p className="muted">暂无采集来源</p>}
      </div>
      <div className="form-actions">
        <button className="button" disabled={busy} onClick={() => setEditor({ index: -1, name: '', url: '', factorCategory: '行业综合资讯' })}>添加来源</button>
        <button className="button primary" disabled={busy} onClick={onSave}>保存采集配置</button>
      </div>
      {editor && (
        <Modal compact title={editor.index === -1 ? '添加采集来源' : '编辑采集来源'} onClose={closeEditor}>
          <form className="detail" onSubmit={(e) => {
            e.preventDefault();
            const previous = sources[editor.index];
            const url = editor.url.trim();
            const entry = {
              ...(previous?.url === url ? previous : {}),
              url,
              name: editor.name.trim(),
              factorCategory: editor.factorCategory,
              enabled: previous?.enabled ?? true,
            };
            onChange(previous ? sources.map((source, i) => i === editor.index ? entry : source) : [...sources, entry]);
            setEditor(null);
          }}>
            <label>来源名称<input value={editor.name} required maxLength={100} onChange={(e) => setEditor({ ...editor, name: e.target.value })} /></label>
            <label>风险因素分类
              <select value={editor.factorCategory} onChange={(e) => setEditor({ ...editor, factorCategory: e.target.value })}>
                {FACTOR_CATEGORY_OPTIONS.map((cat) => <option key={cat} value={cat}>{cat}</option>)}
              </select>
            </label>
            <label>栏目网址<input type="url" pattern="https?://.+" value={editor.url} required maxLength={2048} onChange={(e) => setEditor({ ...editor, url: e.target.value })} /></label>
            {duplicate && <p className="error">来源名称和栏目网址均不能重复。</p>}
            <div className="form-actions"><button className="button primary" type="submit" disabled={!!duplicate || !editor.name.trim()}>确定</button></div>
          </form>
        </Modal>
      )}
    </>
  );
}

function Admin({ notify }: { notify: (s: string) => void }) {
  const [tab, setTab] = useState('overview');
  const [overview, setOverview] = useState<any>();
  const [resetVersion, setResetVersion] = useState(0);
  const [news, setNews] = useState<any>({ items: [], total: 0 });
  const [newsView, setNewsView] = useState<'published' | 'no_warning'>('published');
  const [noWarnings, setNoWarnings] = useState<any>({ items: [], total: 0, sourceOptions: [] });
  const [noWarningPage, setNoWarningPage] = useState(1);
  const [noWarningSearch, setNoWarningSearch] = useState('');
  const [noWarningSource, setNoWarningSource] = useState('');
  const [noWarningDetail, setNoWarningDetail] = useState<any>(null);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [adminAlertTier, setAdminAlertTier] = useState<'all' | AlertTier>('all');
  const [alertPage, setAlertPage] = useState(1);
  const formalAdminCount = alerts.filter((a) => alertTierOf(a) === 'formal').length;
  const advisoryAdminCount = alerts.filter((a) => alertTierOf(a) === 'advisory').length;
  const filteredAdminAlerts =
    adminAlertTier === 'all' ? alerts : alerts.filter((a) => alertTierOf(a) === adminAlertTier);
  const alertPageCount = Math.max(1, Math.ceil(filteredAdminAlerts.length / alertsPerPage));
  const currentAlertPage = Math.min(alertPage, alertPageCount);
  const visibleAlerts = filteredAdminAlerts.slice(
    (currentAlertPage - 1) * alertsPerPage,
    currentAlertPage * alertsPerPage,
  );
  const [users, setUsers] = useState<any[]>([]);
  const [settings, setSettings] = useState<any>();
  const [detail, setDetail] = useState<any>();
  const [search, setSearch] = useState('');
  const [newsCategory,setNewsCategory]=useState('');
  const [newsSource,setNewsSource]=useState('');
  const [page, setPage] = useState(1);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [createUser, setCreateUser] = useState(false);
  const [resetUser, setResetUser] = useState<any>();
  const saveSettings = async (part: 'crawler' | 'prompt') => {
    setBusy(true);
    try {
      const result = await send(
        '/admin/config',
        part === 'crawler'
          ? { crawler: {
              sources: settings.sourceStatus.filter((source: CollectionSource) => source.enabled).map((source: CollectionSource) => source.url),
              initialDays: settings.crawler?.initialDays ?? 3,
              maxArticlesPerSource: settings.crawler?.maxArticlesPerSource ?? 15,
              catalog: settings.sourceStatus.map(({ url, name, factorCategory }: CollectionSource) => ({ url, name, factorCategory })),
            } }
          : { prompt: settings.prompt.content },
        'PUT',
      );
      if (part === 'crawler') {
        const saved = await api('/admin/config');
        setSettings((current: any) => ({ ...current, crawler: saved.crawler, sourceStatus: saved.sourceStatus }));
      }
      if (part === 'prompt') setSettings((s: any) => ({ ...s, prompt: result.prompt }));
      notify(part === 'crawler' ? '采集配置已保存' : '提示词已保存，后续分析生效');
    } catch (e) {
      notify((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const load = useCallback(async () => {
    try {
      setOverview(await api('/admin/overview'));
      if (tab === 'news') {
        const [publishedNews, retainedNoWarnings] = await Promise.all([
          api(`/admin/news?page=${page}&search=${encodeURIComponent(search)}&category=${newsCategory}&source=${encodeURIComponent(newsSource)}`),
          api(`/admin/no-warnings?page=${noWarningPage}&search=${encodeURIComponent(noWarningSearch)}&source=${encodeURIComponent(noWarningSource)}`),
        ]);
        setNews(publishedNews);
        setNoWarnings(retainedNoWarnings);
      }
      if (tab === 'alerts') setAlerts(await api('/admin/alerts'));
      if (tab === 'users') setUsers(await api('/admin/users'));
      if (tab === 'settings') setSettings(await api('/admin/config'));
      setError('');
    } catch (e) {
      setError((e as Error).message);
    }
  }, [tab, page, search, newsCategory, newsSource, noWarningPage, noWarningSearch, noWarningSource]);
  useEffect(() => {
    load();
    if (tab === 'overview' || tab === 'news') {
      const t = setInterval(load, 10000);
      return () => clearInterval(t);
    }
  }, [load, tab]);
  const action = async (fn: () => Promise<any>, message: string) => {
    setBusy(true);
    try {
      await fn();
      notify(message);
      await load();
    } catch (e) {
      notify((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="page-heading">
        <div>
          <span className="eyebrow">DEVELOPER WORKSPACE</span>
          <h1>开发者工作台</h1>
          <p>管理信息来源与分析流程，让每一条预警可追溯。</p>
        </div>
      </div>
      <div className="admin-tabs">
        {[
          ['overview', '任务中心', LayoutDashboard],
          ['news', '新闻数据库', Database],
          ['alerts', '预警管理', ShieldCheck],
          ['settings', '采集与模型', Settings2],
          ['users', '账号管理', Users],
        ].map(([v, l, Icon]: any) => (
          <button
            key={v}
            className={tab === v ? 'active' : ''}
            onClick={() => {
              setTab(v);
              setDetail(null);
            }}
          >
            <Icon size={17} />
            {l}
          </button>
        ))}
      </div>
      {error && <div className="error">{error}</div>}
      {tab === 'overview' && (
        <TaskCenter
          key={resetVersion}
          overview={overview}
          busy={busy}
          onInitialize={(confirmation) => action(async () => {
            await send('/admin/initialize', { confirmation });
            setResetVersion(v => v + 1);
            setOverview(undefined);
            setNews({ items: [], total: 0 });
            setNoWarnings({ items: [], total: 0, sourceOptions: [] });
            setAlerts([]);
            setDetail(null);
            setNoWarningDetail(null);
            setPage(1);
            setNoWarningPage(1);
            setAlertPage(1);
          }, '初始化完成，任务、新闻和预警已清空，采集配置已保留')}
          onCollect={() => action(() => send('/admin/collect'), '采集任务已提交')}
        />
      )}
      {tab === 'news' && (
        <section className="panel">
          <div className="section-heading news-heading">
            <div className="news-title-tabs">
              <h2>
                新闻数据库 <span>{newsView === 'published' ? `${news.total} 篇已预警` : `${noWarnings.total} 篇无需预警`}</span>
              </h2>
              <div className="tabs" role="tablist" aria-label="新闻数据库视图切换">
                <button
                  type="button"
                  role="tab"
                  aria-selected={newsView === 'published'}
                  className={newsView === 'published' ? 'active' : ''}
                  onClick={() => setNewsView('published')}
                >
                  已预警入库新闻 <b>{news.total}</b>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={newsView === 'no_warning'}
                  className={newsView === 'no_warning' ? 'active' : ''}
                  onClick={() => setNewsView('no_warning')}
                >
                  无需预警留存抽检（{noWarnings.total ?? news.noWarningTotal ?? 0} 篇）
                </button>
              </div>
            </div>
            {newsView === 'published' ? (
              <div className="news-toolbar">
                <select aria-label="风险大类筛选" value={newsCategory} onChange={e=>{setNewsCategory(e.target.value);setPage(1);}}><option value="">全部风险大类</option>{Object.entries(riskNames).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
                <select aria-label="网站来源筛选" value={newsSource} onChange={e=>{setNewsSource(e.target.value);setPage(1);}}><option value="">全部网站来源</option>{news.sourceOptions?.map((n:string)=><option key={n} value={n}>{n}</option>)}</select>
                <div className="search">
                  <Search size={16} aria-hidden="true" />
                  <input
                    aria-label="搜索新闻标题"
                    value={search}
                    placeholder="搜索新闻标题"
                    onChange={(e) => {
                      setSearch(e.target.value);
                      setPage(1);
                    }}
                  />
                </div>
              </div>
            ) : (
              <div className="news-toolbar">
                <select aria-label="无需预警来源筛选" value={noWarningSource} onChange={e=>{setNoWarningSource(e.target.value);setNoWarningPage(1);}}>
                  <option value="">全部网站来源</option>
                  {noWarnings.sourceOptions?.map((n:string)=><option key={n} value={n}>{n}</option>)}
                </select>
                <div className="search">
                  <Search size={16} aria-hidden="true" />
                  <input
                    aria-label="搜索无需预警记录"
                    value={noWarningSearch}
                    placeholder="搜索标题、正文或判定理由"
                    onChange={(e) => {
                      setNoWarningSearch(e.target.value);
                      setNoWarningPage(1);
                    }}
                  />
                </div>
              </div>
            )}
          </div>
          {newsView === 'published' ? (
            <>
              <p className="muted">这里展示模型确认需要发布风险预警的入库文章；判定为无需预警的文章已完整留存原文与理由，可切换到「无需预警留存抽检」复查漏报。</p>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>新闻标题</th>
                      <th>发布时间</th>
                      <th>处理状态</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {news.items.map((n: any) => (
                      <tr key={n.id}>
                        <td className="title-cell">
                          <strong>{n.title}</strong>
                          <RiskTags categories={n.categories}/>
                          <small>{[...new Set(n.sources.map((s:any)=>s.source_name))].join(' · ')}</small>
                          <small>
                            #{n.id} · 收录于 {fmt(n.created_at)}
                          </small>
                        </td>
                        <td>{fmt(n.published_at)}</td>
                        <td>
                          <Status value={n.status} />
                        </td>
                        <td>
                          <div className="table-actions">
                            <button className="text-button" onClick={() => setDetail(n)}>
                              查看详情
                            </button>
                            {['crawl_failed', 'analysis_failed', 'pending'].includes(n.status) && (
                              <button
                                disabled={busy || overview?.busy}
                                className="text-button"
                                onClick={() =>
                                  action(() => send(`/admin/news/${n.id}/retry`), '已提交重试任务')
                                }
                              >
                                重试
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!news.items.length && <Empty text="暂无已预警新闻记录" />}
              <div className="pagination">
                <button className="button" disabled={page === 1} onClick={() => setPage((p) => p - 1)}>
                  上一页
                </button>
                <span>
                  第 {page} / {Math.max(1, Math.ceil(news.total / 30))} 页
                </span>
                <button
                  className="button"
                  disabled={page * 30 >= news.total}
                  onClick={() => setPage((p) => p + 1)}
                >
                  下一页
                </button>
              </div>
            </>
          ) : (
            <>
              <p className="muted">这里完整保留模型判定为「无需预警」的新闻标题、原文正文、来源链接与不预警判定理由，供人工抽检与漏报核查（不发布至前台预警流）。</p>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>新闻标题与来源</th>
                      <th>模型不预警判定理由</th>
                      <th>发布 / 分析时间</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {noWarnings.items.map((item: any) => (
                      <tr key={item.id}>
                        <td className="title-cell">
                          <strong>{item.title || '（旧历史记录未保留标题）'}</strong>
                          <small>{item.source_name || '未知来源'} · #{item.id} · 模型 {item.model || '—'}</small>
                        </td>
                        <td className="title-cell">
                          <p className="decision-reason-preview">{item.decision_summary || '未记录判定理由'}</p>
                        </td>
                        <td>
                          <small>发布：{fmt(item.published_at)}</small>
                          <small style={{ display: 'block' }}>判定：{fmt(item.updated_at)}</small>
                        </td>
                        <td>
                          <button className="text-button" onClick={() => setNoWarningDetail(item)}>
                            查看原文与理由
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!noWarnings.items.length && <Empty text="暂无无需预警留存记录" />}
              <div className="pagination">
                <button className="button" disabled={noWarningPage === 1} onClick={() => setNoWarningPage((p) => p - 1)}>
                  上一页
                </button>
                <span>
                  第 {noWarningPage} / {Math.max(1, Math.ceil(noWarnings.total / 30))} 页
                </span>
                <button
                  className="button"
                  disabled={noWarningPage * 30 >= noWarnings.total}
                  onClick={() => setNoWarningPage((p) => p + 1)}
                >
                  下一页
                </button>
              </div>
            </>
          )}
        </section>
      )}
      {tab === 'alerts' && (
        <section className="panel">
          <div className="section-heading">
            <div className="news-title-tabs">
              <h2>预警与来源追溯</h2>
              <div className="tabs tier-tabs" role="group" aria-label="后台预警档位筛选">
                <button
                  type="button"
                  className={adminAlertTier === 'all' ? 'active' : ''}
                  aria-pressed={adminAlertTier === 'all'}
                  onClick={() => {
                    setAdminAlertTier('all');
                    setAlertPage(1);
                  }}
                >
                  全部 <b>{alerts.length}</b>
                </button>
                <button
                  type="button"
                  className={`tier-tab-formal ${adminAlertTier === 'formal' ? 'active' : ''}`}
                  aria-pressed={adminAlertTier === 'formal'}
                  onClick={() => {
                    setAdminAlertTier('formal');
                    setAlertPage(1);
                  }}
                >
                  <span className="tier-dot formal" aria-hidden="true" />
                  红色正式预警 <b>{formalAdminCount}</b>
                </button>
                <button
                  type="button"
                  className={`tier-tab-advisory ${adminAlertTier === 'advisory' ? 'active' : ''}`}
                  aria-pressed={adminAlertTier === 'advisory'}
                  onClick={() => {
                    setAdminAlertTier('advisory');
                    setAlertPage(1);
                  }}
                >
                  <span className="tier-dot advisory" aria-hidden="true" />
                  黄色参考提醒 <b>{advisoryAdminCount}</b>
                </button>
              </div>
            </div>
            <span className="muted">当前 {filteredAdminAlerts.length} 条 · 每页 {alertsPerPage} 条</span>
          </div>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>预警级别</th>
                  <th>预警对象</th>
                  <th>风险因素与提示</th>
                  <th>发布状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {visibleAlerts.map((a) => {
                  const isAdvisory = alertTierOf(a) === 'advisory';
                  const reason = advisoryReasonOf(a);
                  return (
                    <tr key={a.id} className={isAdvisory ? 'row-tier-advisory' : ''}>
                      <td>
                        <div className="admin-tier-badges">
                          {isAdvisory ? (
                            <>
                              <span className="tag tier-advisory">黄色参考提醒</span>
                              <span className="tag tier-unverified">参考提醒·待核实</span>
                            </>
                          ) : (
                            <span className="tag tier-formal">红色正式预警</span>
                          )}
                        </div>
                      </td>
                      <td>
                        <strong>
                          {a.payload.region} {a.payload.food}
                        </strong>
                        <small>{fmt(a.published_at)}</small>
                      </td>
                      <td className="title-cell">
                        <div>{a.payload.factor}</div>
                        {isAdvisory && reason && (
                          <small className="admin-advisory-note">风险影响提示：{reason}</small>
                        )}
                      </td>
                      <td>
                        <span className={`tag ${a.withdrawn ? 'neutral' : 'green'}`}>
                          {a.withdrawn ? '已撤下' : '已发布'}
                        </span>
                      </td>
                      <td>
                        <div className="table-actions">
                          <button className="text-button" onClick={() => setDetail(a)}>
                            分析与来源
                          </button>
                          {!a.withdrawn && (
                            <button
                              className="text-button red"
                              disabled={busy}
                              onClick={() => {
                                if (confirm('撤下后用户将无法查看此预警，确定撤下？'))
                                  action(() => send(`/admin/alerts/${a.id}/withdraw`), '预警已撤下');
                              }}
                            >
                              撤下
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!filteredAdminAlerts.length && <Empty text="暂无符合条件的预警记录" />}
          {alertPageCount > 1 && (
            <nav className="pagination" aria-label="预警管理分页">
              <button
                className="button"
                disabled={currentAlertPage === 1}
                onClick={() => setAlertPage(currentAlertPage - 1)}
              >
                上一页
              </button>
              <span>第 {currentAlertPage} / {alertPageCount} 页</span>
              <button
                className="button"
                disabled={currentAlertPage === alertPageCount}
                onClick={() => setAlertPage(currentAlertPage + 1)}
              >
                下一页
              </button>
            </nav>
          )}
        </section>
      )}
      {tab === 'settings' && settings && (
        <div>
          <section className="panel">
            <div className="section-heading">
              <h2>采集配置</h2>
              <span className="tag green">多来源逐篇分析</span>
            </div>
            <p className="muted">
              自动采集周期：24
              小时。默认首次覆盖近 3 天（72 小时），也支持按需调整手动回溯时间窗与单源单轮最大分析篇数；后续自动采集从上次成功截止时刻增量推进。
            </p>
            <CollectionSources
              sources={settings.sourceStatus}
              initialDays={settings.crawler?.initialDays ?? 3}
              maxArticlesPerSource={settings.crawler?.maxArticlesPerSource ?? 15}
              busy={busy}
              onChange={(sourceStatus) => setSettings((current: any) => ({ ...current, sourceStatus }))}
              onCrawlerOptionChange={(patch) =>
                setSettings((current: any) => ({
                  ...current,
                  crawler: { ...(current.crawler || {}), ...patch },
                }))
              }
              onSave={() => saveSettings('crawler')}
            />
          </section>
          <section className="panel">
            <div className="section-heading">
              <h2>模型与分析提示词</h2>
              <span className={`tag ${settings.model.configured ? 'green' : 'amber'}`}>
                {settings.model.configured ? '密钥已配置' : '密钥未配置'}
              </span>
            </div>
            <div className="model-info">
              <div>
                <label>模型名称</label>
                <code>{settings.model.name}</code>
              </div>
              <div>
                <label>接口地址</label>
                <code>{settings.model.baseUrl || '使用内置阿里云兼容地址'}</code>
              </div>
            </div>
            <p className="muted">
              API 密钥由服务器 .env 管理，不在页面中显示。新闻正文作为不可信材料处理。
            </p>
            <label>
              系统提示词 · 版本 {settings.prompt.id}
              <textarea
                rows={16}
                required
                minLength={100}
                value={settings.prompt.content}
                onChange={(e) =>
                  setSettings({
                    ...settings,
                    prompt: { ...settings.prompt, content: e.target.value },
                  })
                }
              />
            </label>
            <div className="form-actions">
              <button
                type="button"
                disabled={busy}
                className="button"
                onClick={() => action(() => send('/admin/model/test'), '模型连接及结构校验成功')}
              >
                测试已保存配置
              </button>
              <button
                type="button"
                className="button primary"
                disabled={busy}
                onClick={() => saveSettings('prompt')}
              >
                保存提示词
              </button>
            </div>
          </section>
        </div>
      )}
      {tab === 'users' && (
        <section className="panel">
          <div className="section-heading">
            <h2>账号管理</h2>
            <button className="button primary" onClick={() => setCreateUser(true)}>
              <Users size={16} />
              创建账号
            </button>
          </div>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>账号</th>
                  <th>角色</th>
                  <th>状态</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id}>
                    <td>
                      <strong>{u.username}</strong>
                    </td>
                    <td>{u.role === 'developer' ? '开发者' : '普通用户'}</td>
                    <td>
                      <span className={`tag ${u.active ? 'green' : 'neutral'}`}>
                        {u.active ? '启用' : '停用'}
                      </span>
                    </td>
                    <td>{fmt(u.created_at)}</td>
                    <td>
                      <div className="table-actions">
                        <button className="text-button" onClick={() => setResetUser(u)}>
                          重置密码
                        </button>
                        <button
                          disabled={busy}
                          className="text-button"
                          onClick={() =>
                            action(
                              () => send(`/admin/users/${u.id}`, { active: !u.active }, 'PATCH'),
                              u.active ? '账号已停用' : '账号已启用',
                            )
                          }
                        >
                          {u.active ? '停用' : '启用'}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {detail && (
        <Modal
          title={detail.payload ? '预警分析与来源' : '新闻内容与处理记录'}
          onClose={() => setDetail(null)}
        >
          {detail.payload ? (
            <AlertDetail alert={detail} />
          ) : (
            <div className="detail">
              <Status value={detail.status} />
              <h3>{detail.title}</h3><RiskTags categories={detail.categories}/>
              <p className="muted">发布时间：{fmt(detail.published_at)}</p>
              {detail.error && <div className="error">{detail.error}</div>}
              <div className="source-list">
                {detail.sources.map((s: any) => (
                  <a key={s.url} href={s.url} target="_blank" rel="noreferrer">
                    {s.source_name} · {s.url}
                    <ArrowUpRight size={16} />
                  </a>
                ))}
              </div>
              <h4>新闻正文（含可解析的原文附件及定位）</h4>
              <pre className="news-body">{detail.body || '正文尚未成功获取'}</pre>
              <h4>分析记录</h4>
              {detail.analyses.map((a: any) => (
                <div className="analysis-record" key={a.id}>
                  <p>
                    {statusNames[a.status] || a.status} · {a.model} · 提示词 v{a.prompt_id} · 尝试{' '}
                    {a.attempts} 次
                  </p>
                  <small>{fmt(a.created_at)}</small>
                  {a.error && <div className="error">{a.error}</div>}
                  {a.result && (
                    <pre className="news-body">{JSON.stringify(JSON.parse(a.result), null, 2)}</pre>
                  )}
                </div>
              ))}
            </div>
          )}
        </Modal>
      )}
      {noWarningDetail && (
        <Modal
          title="无需预警留存抽检详情"
          onClose={() => setNoWarningDetail(null)}
        >
          <div className="detail">
            <div className="tag-row">
              <span className="tag neutral">无需预警（留存抽检）</span>
              {noWarningDetail.model && <span className="tag green">模型：{noWarningDetail.model}</span>}
              <span className="muted">判定时间：{fmt(noWarningDetail.updated_at)}</span>
            </div>
            <h3>{noWarningDetail.title || '（旧历史记录未保留标题）'}</h3>
            <p className="muted">原文发布时间：{fmt(noWarningDetail.published_at)}</p>
            <div className="decision-reason-box">
              <h4>模型判定无需预警理由</h4>
              <p>{noWarningDetail.decision_summary || '未记录判定理由'}</p>
            </div>
            {noWarningDetail.sources?.length > 0 && (
              <div className="source-list">
                <h4>来源链接</h4>
                {noWarningDetail.sources.map((s: any) => (
                  <a key={s.url} href={s.url} target="_blank" rel="noreferrer">
                    <span>
                      {s.source_name} · {s.title || s.url}
                      <small className="source-url">{s.url}</small>
                    </span>
                    <ArrowUpRight size={15} />
                  </a>
                ))}
              </div>
            )}
            <h4>完整留存的新闻原文正文</h4>
            <pre className="news-body">{noWarningDetail.body || '旧历史记录未保留正文'}</pre>
          </div>
        </Modal>
      )}
      {(createUser || resetUser) && (
        <Modal
          title={resetUser ? `重置密码 · ${resetUser.username}` : '创建账号'}
          onClose={() => {
            setCreateUser(false);
            setResetUser(null);
          }}
        >
          <form
            className="detail"
            onSubmit={async (e) => {
              e.preventDefault();
              const d = Object.fromEntries(new FormData(e.currentTarget));
              setBusy(true);
              try {
                if (resetUser)
                  await send(`/admin/users/${resetUser.id}`, { password: d.password }, 'PATCH');
                else await send('/admin/users', d);
                setCreateUser(false);
                setResetUser(null);
                notify('账号信息已保存');
                load();
              } catch (e) {
                notify((e as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            {!resetUser && (
              <>
                <label>
                  用户名
                  <input name="username" required minLength={2} maxLength={32} />
                </label>
                <label>
                  角色
                  <select name="role">
                    <option value="user">普通用户</option>
                    <option value="developer">开发者</option>
                  </select>
                </label>
              </>
            )}
            <label>
              密码（至少 10 位）
              <input
                name="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={10}
                maxLength={128}
              />
            </label>
            <button className="button primary" disabled={busy}>
              保存
            </button>
          </form>
        </Modal>
      )}
    </>
  );
}
function Status({ value }: { value: string }) {
  return (
    <span
      className={`tag ${
        /failed|interrupted/.test(value)
          ? 'danger'
          : /published|completed/.test(value)
          ? 'green'
          : 'neutral'
      }`}
    >
      {statusNames[value] || value}
    </span>
  );
}
function Empty({ text }: { text: string }) {
  return (
    <div className="empty">
      <Database size={32} />
      <p>{text}</p>
    </div>
  );
}
function App() {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [view, setView] = useState('dashboard');
  const [toast, setToast] = useState('');
  const [password, setPassword] = useState(false);
  const notify = useCallback((s: string) => setToast(s), []);
  useEffect(() => {
    api('/me')
      .then(setUser)
      .catch(() => {})
      .finally(() => setReady(true));
    const expired = () => setUser(null);
    window.addEventListener('session-expired', expired);
    return () => window.removeEventListener('session-expired', expired);
  }, []);
  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => setToast(''), 12000);
      return () => clearTimeout(t);
    }
  }, [toast]);
  if (!ready)
    return (
      <div className="boot">
        <ShieldCheck size={40} />
        <p>正在连接食安瞭望…</p>
      </div>
    );
  if (!user)
    return (
      <Login
        onLogin={(u) => {
          setUser(u);
          setView('dashboard');
        }}
      />
    );
  return (
    <div className="app">
      <header className="topbar">
        <Brand />
        <nav>
          <button
            className={view === 'dashboard' ? 'selected' : ''}
            onClick={() => setView('dashboard')}
          >
            <Radio size={16} />
            预警动态
          </button>
          {user.role === 'developer' && (
            <button className={view === 'admin' ? 'selected' : ''} onClick={() => setView('admin')}>
              <LayoutDashboard size={16} />
              开发者后台
            </button>
          )}
        </nav>
        <div className="account">
          <span className="avatar">{user.username.slice(0, 1).toUpperCase()}</span>
          <span>
            {user.username}
            <small>{user.role === 'developer' ? '开发者' : '用户'}</small>
          </span>
          <button
            className="icon-button"
            aria-label="修改密码"
            title="修改密码"
            onClick={() => setPassword(true)}
          >
            <KeyRound size={17} />
          </button>
          <button
            className="icon-button"
            aria-label="退出登录"
            title="退出登录"
            onClick={async () => {
              try {
                await send('/logout');
                setUser(null);
              } catch (e) {
                notify((e as Error).message);
              }
            }}
          >
            <LogOut size={17} />
          </button>
        </div>
      </header>
      <main className="main">
        {view === 'admin' ? <Admin notify={notify} /> : <Dashboard notify={notify} />}
      </main>
      <footer className="site-footer">
        <Brand />
        <span>食品资讯监测与智能分析平台</span>
        <span>信息有依据 · 预警可追溯</span>
      </footer>
      {toast && (
        <div className="toast" role="status">
          <Bell size={19} />
          <span>{toast}</span>
          <button className="icon-button" onClick={() => setToast('')} aria-label="关闭提醒">
            <X size={16} />
          </button>
        </div>
      )}
      {password && (
        <Modal title="修改密码" onClose={() => setPassword(false)}>
          <form
            className="detail"
            onSubmit={async (e) => {
              e.preventDefault();
              try {
                await send('/password', Object.fromEntries(new FormData(e.currentTarget)));
                setPassword(false);
                setUser(null);
                notify('密码已修改，请重新登录');
              } catch (e) {
                notify((e as Error).message);
              }
            }}
          >
            <label>
              原密码
              <input
                name="currentPassword"
                type="password"
                autoComplete="current-password"
                required
              />
            </label>
            <label>
              新密码（至少 10 位）
              <input
                name="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={10}
                maxLength={128}
              />
            </label>
            <button className="button primary">修改并重新登录</button>
          </form>
        </Modal>
      )}
    </div>
  );
}
createRoot(document.getElementById('root')!).render(<App />);

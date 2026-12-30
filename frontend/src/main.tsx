import {useEffect, useRef, useState} from 'react'
import type {FormEvent, ReactNode} from 'react'
import {createRoot} from 'react-dom/client'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {visit, SKIP} from 'unist-util-visit'
import type {Root, PhrasingContent} from 'mdast'
import './theme.css'
import './style.css'
import './chat.css'
import './workspace.css'
import Help from './Help'
import {apiUrl} from './urls'

const logo = new URL('./logo.svg', import.meta.url).href
const chatIcons = {
  book: 'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1Zm0 0v14',
  lab: 'M8 3h8m-6 0v7L4 19q-1 2 2 2h12q3 0 2-2l-6-9V3M8 14h8',
  inspect: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6M7 10l2 2 4-4',
  next: 'M9 5l7 7-7 7',
  risk: 'M10.3 4.3a2 2 0 0 1 3.4 0l8 14a1.8 1.8 0 0 1-1.6 2.7H3.9a1.8 1.8 0 0 1-1.6-2.7zM12 9v5m0 3v.1',
  discuss: 'M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-6 4v-4H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM7 9h10M7 13h6',
  monitor: 'M3 12h4l3-8 4 16 3-8h4',
  books: 'M3 5h4v15H3zM10 5h3v15h-3zM15 5l3-1 4 15-3 1z',
  settings: 'M4 7h4m4 0h8M4 17h8m4 0h4M12 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm4 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  upload: 'M4 15v4q0 1 1 1h14q1 0 1-1v-4M12 15V3m-5 5 5-5 5 5',
  file: 'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6m-6 4h4',
  pending: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
  processing: 'M3 10a9 9 0 0 1 16-4l2 4m0-6v6h-6M21 14a9 9 0 0 1-16 4l-2-4m0 6v-6h6',
  ok: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM8 12l3 3 5-6',
  failed: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v6m0 3v.2',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6',
  new: 'M12 5v14M5 12h14',
  history: 'M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2',
  bell: 'M5 10a7 7 0 0 1 14 0c0 4 1 5 2 7H3c1-2 2-3 2-7M10 20a3 3 0 0 0 4 0M12 2v1',
  date: 'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2M7 3v4M17 3v4M3 10h18M7 14h2m3 0h2M7 17h2',
}
const questionStarters = [
  ['book', '酱油国标', '酿造酱油中氨基酸态氮的现行国标要求是多少？'],
  ['lab', '添加剂限量', '酱油中苯甲酸钠的最大使用量是多少？'],
  ['inspect', '抽检案例', '近期国内有哪些酱油抽检不合格案例？'],
] as const
function ChatIcon({name}: {name: keyof typeof chatIcons}) {
  return <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={chatIcons[name]}/></svg>
}
type Chat = {id: string; title: string; updated_at?: string}
type Source = {replaces_id: string | null; created_at: string; category: string; description: string; publication: string; id: string; filename: string; source_type: string; collection_key: string | null; parse_status: string; parse_error: string | null; documents: number; chunks: number; review_chunks: number}
type DocumentOrigin = {source_type?: string; issuer?: string | null; document_kind?: string | null; data_issue?: string | null}
type LibraryDocument = DocumentOrigin & {
  status_as_of?: string
  id: string
  title: string
  standard_no: string | null
  authority_level: string | null
  version_label: string | null
  scope_text: string | null
  status: string
  publish_date: string | null
  effective_date: string | null
  withdrawn_date: string | null
  file_uri: string | null
  source_id: string
  category: string
  raw_category?: string | null
  category_group: string
  filename: string
  publication: string
  chunks?: number
  review_chunks: number
  review_reasons?: string[]
  health_grade?: 'A' | 'B' | 'C'
  health_issues?: string[]
  health_issue_codes?: string[]
}
type KnowledgeChunk = {
  id: string
  document_id: string
  source_id: string
  document_title: string
  standard_no: string | null
  seq: number
  clause_no: string | null
  heading_path: string | null
  page_no: number | null
  position: string
  content: string
  review_reason: string | null
  reviewed_at: string | null
  reviewed_by: string | null
}
type HealthSummary = {
  as_of: string
  total_documents: number
  total_review_chunks: number
  by_grade: {A: number; B: number; C: number}
  by_publication: Record<string, number>
  attention_count: number
}
type DuplicateCandidate = {
  source_id: string
  document_id: string | null
  filename: string
  title: string
  standard_no: string | null
  source_type: string
  publication: string
  category: string
  created_at?: string | null
  has_newer_version: boolean
  can_replace: boolean
  match_reasons: string[]
}
type PendingDuplicatePrompt = {
  file: File
  remaining: File[]
  candidates: DuplicateCandidate[]
  selectedKey: string
}
const duplicateCandidateKey = (candidate: DuplicateCandidate) => `${candidate.source_id}:${candidate.document_id ?? ''}`
type KbGapStatus = 'open' | 'resolved' | 'ignored'
type KbGapItem = {
  id: number
  normalized_key: string
  sample_question: string
  standard_no: string | null
  product_topic: string | null
  hit_count: number
  web_fallback_used: boolean
  status: KbGapStatus
  first_seen_at: string
  last_seen_at: string
}
type KbGapListResponse = {
  items: KbGapItem[]
  counts: {total: number; open: number; resolved: number; ignored: number}
}
const gapStatusLabels: Record<KbGapStatus, string> = {open: '待补齐', resolved: '已补齐', ignored: '已忽略'}
type ChunkReviewTarget = {kind: 'source' | 'document'; id: string; title: string; onlyReview: boolean}
type UploadAttempt = {id?: number; created_at: string; target: string; status_code: number | null; upload_request_id: string; upload_detail: string | null}
type Citation = DocumentOrigin & {id: string; document_id?: string | null; title: string; standard_no: string | null; version_label: string | null; position: string; status: string; content: string; file_uri: string | null; source_id: string; publish_date?: string | null; effective_date: string | null; withdrawn_date?: string | null; heading_path: string | null; scope_text: string | null}
type PublishedDocumentClauses = {
  document: {
    id: string
    title: string
    standard_no: string | null
    version_label: string | null
    authority_level: string | null
    status: string
    publish_date: string | null
    effective_date: string | null
    withdrawn_date: string | null
    scope_text: string | null
    file_uri: string | null
    source_id: string
    filename: string
    source_type: string
  }
  total: number
  clauses: {
    id: string
    seq: number
    clause_no: string | null
    heading_path: string | null
    page_no: number | null
    position: string
    content: string
  }[]
}

const sourceChannels: Record<string, string> = {upload: '用户上传', collection: '采集导入', foodmate: '种子资料导入', managed_bundle: '托管资料包'}

function OriginDetails({source_type, issuer, document_kind}: DocumentOrigin) {
  const fields = [issuer && `发布机关 ${issuer}`, document_kind && `文件性质 ${document_kind}`,
    source_type && sourceChannels[source_type] && `入库渠道 ${sourceChannels[source_type]}`].filter(Boolean)
  return fields.length ? <p>{fields.join(' · ')}</p> : null
}

function CitationDetails({citation}: {citation: Citation}) {
  const key = (text: string) => text.normalize('NFKC').replace(/\s/g, '').replace(/[—–]/g, '-')
  const title = key(citation.title)
  const number = citation.standard_no && !title.includes(key(citation.standard_no)) ? citation.standard_no : null
  const version = citation.version_label && key(citation.version_label) !== key(citation.standard_no ?? '')
    && !title.includes(key(citation.version_label)) ? citation.version_label : null
  const headings = [...new Set([citation.heading_path, citation.position].filter(value => value && value !== '正文'))]
  const reference = citation.status === '参考信息（非规范文件）' || citation.document_kind?.endsWith('通知')
  const fields = [
    ['所在位置', headings.join(' · ')],
    ['文件编号', number],
    ['版本', version],
    ['发布机关', citation.issuer],
    ['文件性质', citation.document_kind],
    ['入库渠道', citation.source_type && sourceChannels[citation.source_type]],
    ['发布日期', citation.publish_date],
    ['实施日期', !reference ? citation.effective_date : null],
    ['废止日期', citation.withdrawn_date],
    ['效力状态', !reference && citation.status !== '页面未明示' ? citation.status : null],
    ['适用范围', citation.scope_text],
  ].filter(([, value]) => value)
  return fields.length ? <dl className="citation-details">{fields.map(([label, value]) =>
    <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
  )}</dl> : null
}
type WebFallbackSource = {title: string; url: string; domain: string; snippet: string}
type WebFallbackResult = {
  status: 'ok' | 'degraded'
  mode?: 'standard' | 'case'
  disclaimer: string
  sanitized_query: string
  stripped_categories?: string[]
  allowed_domains?: string[]
  summary: string
  sources: WebFallbackSource[]
  blocked_reasons?: string[]
  fetched_at?: string
}
type MessageMetaEvent = {
  message_id?: number | null
  fallback_eligible?: boolean
  allow_web_fallback?: boolean
  auto_web_fallback?: boolean
  sanitized_query_preview?: string
  stripped_categories?: string[]
  allowed_domains?: string[]
  gap_id?: number | null
  intent?: string | null
}
type Message = {
  id?: number
  role: 'user' | 'assistant'
  content: string
  citations: Citation[]
  fallback_eligible?: boolean
  web_fallback?: WebFallbackResult | null
  sanitized_query_preview?: string
  stripped_categories?: string[]
}
type StreamEvent =
  | {type: 'text' | 'error'; value: string}
  | {type: 'citations'; value: Citation[]}
  | {type: 'meta'; value: MessageMetaEvent}
  | {type: 'web_fallback'; value: WebFallbackResult}
  | {type: 'done'; value: true}
type WarningKbReference = {
  title: string
  standard_no?: string | null
  clause_no?: string | null
  status?: string | null
  authority_level?: string | null
  content: string
}
type WarningRisk = {category: string; subtype: string; note: string}
type WarningAlertTier = 'formal' | 'advisory'
type WarningAlertItem = {
  news_published_at?: string | null
  id: number
  news_id: number
  same_news_count?: number
  published_at: string
  is_read?: number
  withdrawn?: number
  alert_tier?: WarningAlertTier
  advisory_reason?: string
  title?: string
  sources?: {url: string; title: string; source_name?: string}[]
  payload: {
    alertTier?: WarningAlertTier
    advisoryReason?: string
    evidenceType?: string
    decisionBasis?: string
    productionDate?: string
    eventDate?: string
    food: string
    region: string
    company: string
    batch: string
    factor: string
    impact: string
    advice: string
    evidence: string
    summary: string
    seasoning: boolean
    kbBasis?: string
    kbReferences?: WarningKbReference[]
    risks?: WarningRisk[]
  }
}
type AskAlertEventPayload = {
  id?: number
  title?: string
  alertTier?: WarningAlertTier
  advisoryReason?: string
  food: string
  region?: string
  company?: string
  batch?: string
  factor: string
  summary?: string
  evidence: string
  seasoning?: boolean
  kbBasis?: string
  kbReferences?: WarningKbReference[]
}

function CollapsibleKbRefText({content}: {content: string}) {
  const [expanded, setExpanded] = useState(false)
  const [overflows, setOverflows] = useState(false)
  const textRef = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    setExpanded(false)
  }, [content])

  useEffect(() => {
    const el = textRef.current
    if (!el || expanded) return
    const measure = () => {
      setOverflows(el.scrollHeight > el.clientHeight + 2 || content.length > 180)
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [content, expanded])

  return (
    <div className="warning-kb-ref-body">
      <p ref={textRef} className={expanded ? 'warning-kb-ref-text expanded' : 'warning-kb-ref-text collapsed'}>
        {content}
      </p>
      {(overflows || expanded) && (
        <div className="warning-kb-ref-toggle-row">
          <button
            type="button"
            className="warning-kb-ref-toggle-btn"
            aria-expanded={expanded}
            onClick={() => setExpanded(v => !v)}
          >
            {expanded ? '收起' : '展开全文'}
          </button>
        </div>
      )}
    </div>
  )
}

function resolveWarningTier(item: {alert_tier?: WarningAlertTier; payload?: {alertTier?: WarningAlertTier}}): WarningAlertTier {
  return item.alert_tier === 'advisory' || item.payload?.alertTier === 'advisory' ? 'advisory' : 'formal'
}

function resolveAdvisoryReason(item: {advisory_reason?: string; payload?: {advisoryReason?: string}}): string {
  return String(item.advisory_reason || item.payload?.advisoryReason || '').trim()
}

function sortWarningItemsByTier(items: WarningAlertItem[]): WarningAlertItem[] {
  return [...items].sort((a, b) => {
    const diff = (resolveWarningTier(a) === 'advisory' ? 1 : 0) - (resolveWarningTier(b) === 'advisory' ? 1 : 0)
    return diff || Date.parse(b.published_at) - Date.parse(a.published_at) || b.id - a.id
  })
}

const warningRiskLabels: Record<string, string> = {
  biological: '生物性风险',
  chemical: '化学性风险',
  physical: '物理性风险',
  other: '其他风险',
}

function formatWarningTime(value?: string | null) {
  if (!value) return '近期'
  return new Date(value).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

function buildAlertFollowupQuestion(info: AskAlertEventPayload): string {
  const tier: WarningAlertTier = info.alertTier === 'advisory' ? 'advisory' : 'formal'
  if (tier === 'advisory') {
    const lines = [
      '以下为黄色参考提醒（尚未获官方抽检实锤），请重点分析可能涉及的原料风险因素、对应国标控制指标与企业预防排查建议：',
      `- 涉及原料/品类：${info.food}${info.seasoning ? '（调味品相关）' : ''}`,
      info.region ? `- 涉及地区/产区：${info.region}` : '',
      info.company ? `- 提及主体：${info.company}` : '',
      info.batch ? `- 提及范围：${info.batch}` : '',
      `- 风险线索：${info.factor}`,
      info.advisoryReason ? `- 风险影响提示：${info.advisoryReason}` : '',
      '请结合我国现行食品安全国家标准与规范，重点说明：1）该线索可能涉及的原料安全风险因素（如霉菌毒素、农残、重金属、微生物或理化变质等）；2）对应的现行国标标准号及关键控制指标；3）生产企业在原料采购验收、贮存与过程管控方面的具体预防排查建议。',
    ].filter(Boolean)
    return lines.join('\n')
  }
  const lines = [
    '请结合我国现行食品安全法律法规、部门规章与食品安全标准，针对以下风险预警事件进行分析：',
    `- 涉事食品：${info.food}${info.seasoning ? '（调味品相关）' : ''}`,
    info.region ? `- 涉及地区：${info.region}` : '',
    info.company ? `- 涉及企业：${info.company}` : '',
    info.batch ? `- 涉及批次/范围：${info.batch}` : '',
    `- 风险因素：${info.factor}`,
    '请问：1）该涉事食品及风险指标在我国现行食品安全国家标准或相关规范中有哪些限量指标与合规判定要求？2）依据《中华人民共和国食品安全法》及相关规章，出现此类不合格或风险情形应如何依法处置及承担何种法律责任？',
  ].filter(Boolean)
  return lines.join('\n')
}

function remarkCitations(count: number) {
  return (tree: Root) => {
    const cited = new Set<number>()
    visit(tree, (node, index, parent) => {
      if (node.type === 'link' || node.type === 'linkReference') return SKIP
      if (node.type !== 'text' || !parent || index === undefined) return
      const parts = node.value.split(/(\[\d+\])/g)
      if (parts.length === 1) return
      const replacement: PhrasingContent[] = []
      for (const part of parts) {
        if (!part) continue
        const match = /^\[(\d+)\]$/.exec(part)
        const number = match ? Number(match[1]) : 0
        if (number > 0 && number <= count) {
          cited.add(number)
          replacement.push({type: 'link', url: '#kb-cite-' + number, children: [{type: 'text', value: String(number)}]})
        } else {
          replacement.push({type: 'text', value: part})
        }
      }
      const children = parent.children as Array<(typeof parent.children)[number] | PhrasingContent>
      children.splice(index, 1, ...replacement)
      return index + replacement.length
    })
    if (cited.size) {
      tree.children.push({
        type: 'paragraph',
        data: {hName: 'section', hProperties: {'data-citation-numbers': [...cited].join(',')}},
        children: [],
      })
    }
  }
}
function useRecordPage(total: number, filterKey: string) {
  const [index, setIndex] = useState(0)
  const [size, setSize] = useState(15)
  const top = useRef<HTMLDivElement>(null)
  const last = size ? Math.max(0, Math.ceil(total / size) - 1) : 0
  const current = Math.min(index, last)
  useEffect(() => {setIndex(0)}, [filterKey])
  useEffect(() => {setIndex(i => Math.min(i, last))}, [last])
  const go = (next: number) => {
    setIndex(next)
    top.current?.scrollIntoView({block: 'start'})
  }
  const start = current * size
  const end = size ? Math.min(start + size, total) : total
  const controls = total > 15 && <div className="record-pages">
    <span aria-live="polite">第 {start + 1}–{end} 条，共 {total} 条</span>
    <select aria-label="每页条数" value={size} onChange={event => {setSize(Number(event.target.value)); go(0)}}>
      <option value={15}>每页 15 条</option><option value={50}>每页 50 条</option><option value={0}>显示全部</option>
    </select>
    <button disabled={!current} onClick={() => go(current - 1)}>上一页</button>
    <button disabled={current === last} onClick={() => go(current + 1)}>下一页</button>
  </div>
  return {top, start, end, controls}
}

const statusIcons: Record<string, keyof typeof chatIcons> = {pending: 'pending', processing: 'processing', ok: 'ok', failed: 'failed'}
function Stat({icon, label, count}: {icon: keyof typeof chatIcons; label: string; count: number}) {
  return <><span className={'stat-symbol ' + icon}><ChatIcon name={icon}/></span><span className="stat-value"><span>{label}</span><strong>{count.toLocaleString()}</strong></span></>
}
const statuses: Record<string, string> = {pending: '等待导入', processing: '解析与索引中', ok: '已就绪', failed: '导入失败'}
const publicationLabels: Record<string, string> = {draft: '草稿', published: '已发布', disabled: '已停用'}
const librarySearchKey = (value: string) => value.toLowerCase().replace(/\s+/g, '').replace(/[—–－]/g, '-')
const canReparse = (source: Source) => source.parse_status === 'ok' && source.source_type === 'upload' && /\.(pdf|docx)$/i.test(source.filename)

function readLocalUploads(key: string): UploadAttempt[] {
  try {
    const records: unknown = JSON.parse(localStorage.getItem(key) ?? '[]')
    return Array.isArray(records) ? records : []
  } catch {
    return []
  }
}

type UploadFailureHandler = (detail: string, status: number | null) => void

async function request(path: string, init?: RequestInit, onUploadFailure?: UploadFailureHandler) {
  const response = await fetch(apiUrl(path), init).catch(cause => {
    if (!onUploadFailure) throw cause
    const detail = '浏览器未收到服务响应。请查看导入任务或按请求编号核对日志。'
    onUploadFailure(detail, null)
    throw new Error(detail)
  })
  if (response.status === 401 && !path.startsWith('/auth/')) {
    const detail = '登录已失效，请重新登录。'
    onUploadFailure?.(detail, response.status)
    location.reload()
    throw new Error(detail)
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    const reason = error.detail ?? error.error
    const detail = typeof reason === 'string' ? reason : '请求失败（HTTP ' + response.status + '）'
    onUploadFailure?.(detail, response.status)
    throw new Error(detail)
  }
  return response
}

async function api<T>(path: string, init?: RequestInit, onUploadFailure?: UploadFailureHandler): Promise<T> {
  return (await request(path, init, onUploadFailure)).json()
}

function json(method: string, value: unknown): RequestInit {
  return {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value)}
}

type User = {id: string; username: string; role: string; active?: boolean}
const categories = ['未分类','法律法规','部门规章','国家标准','行业标准','地方标准','企业标准','标准资料包','文献资料','业务资料']
const catalogCategories = ['法律法规', '部门规章', '国家标准', '行业标准', '地方标准', '企业标准', '文献资料', '其他业务资料']
const authorityLevels = ['法律', '行政法规', '规章', '标准', '文献资料', '用户上传']
const documentStatuses = ['现行有效', '即将实施', '已废止/失效', '页面未明示', '参考信息（非规范文件）']
const roles: Record<string, string> = {user: '员工', maintainer: '资料维护员', admin: '管理员'}

const collectionChoices = [
  {key: 'foodmate-seasoning', name: '调味品专项限量', category: '专项限量'},
  {key: 'foodmate-product-standards', name: '调味品产品标准', category: '产品标准'},
  {key: 'foodmate-regulations', name: '调味品法规', category: '政策法规'},
  {key: 'foodmate-literature', name: '调味品文献资料', category: '文献资料'},
]

type CollectionManifest = {mode: 'full' | 'delta'; generated_at: string; documents: number; rows: number; collection_key?: string; files: {name: string; bytes: number}[]}
type CollectionImportResult = {duplicate: boolean; summary: {added: number; changed: number; removed: number; documents: number; rows: number}}

const COLLECTION_CSV_TEMPLATE = [
  'doc_id,doc_title,content,source_url,doc_number,doc_type,subcategory,section,published_at,effective_at,withdrawn_at,version,status,scope,issuer',
  '"DEMO-STD-001","GB 2717-2018 食品安全国家标准 酱油","本标准适用于酱油的生产、加工和检验。","https://down.foodmate.net/standard/sort/3/53161.html","GB 2717-2018","标准","国家标准","1 范围","2018-06-21","2019-12-21","","2018","现行有效","适用于酱油","国家卫生健康委员会、国家市场监督管理总局"',
  '"DEMO-STD-001","GB 2717-2018 食品安全国家标准 酱油","酿造酱油氨基酸态氮（以氮计）应 ≥ 0.4 g/100mL。","https://down.foodmate.net/standard/sort/3/53161.html","GB 2717-2018","标准","国家标准","3.3 理化指标","2018-06-21","2019-12-21","","2018","现行有效","适用于酱油","国家卫生健康委员会、国家市场监督管理总局"',
  '"DEMO-REG-001","示例：食品生产许可管理办法（节选）","第一条 为了规范食品生产许可活动，加强食品生产监督管理，保障食品安全，制定本办法。","https://www.samr.gov.cn/","国家市场监督管理总局令第24号","规章","部门规章","第一章 总则","2020-01-02","2020-03-01","","2020","现行有效","在中华人民共和国境内从事食品生产活动应当依法取得食品生产许可","国家市场监督管理总局"',
].join('\r\n') + '\r\n'

function downloadCollectionCsvTemplate() {
  const blob = new Blob(['\uFEFF' + COLLECTION_CSV_TEMPLATE], {type: 'text/csv;charset=utf-8'})
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = '采集快照导入标准模板.csv'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function CollectionSpecModal({onClose}: {onClose: () => void}) {
  return <section className="resource-panel chunk-review-panel" aria-label="批量采集快照导入规范">
    <div className="resource-panel-head">
      <div>
        <span className="eyebrow">离线采集数据包接口规范</span>
        <h2>批量采集快照导入规范</h2>
        <p>遵循以下 UTF-8 CSV 字段与清单规范后，即可将外部采集脚本产出的法规、标准或文献快照安全导入为待审草稿。</p>
      </div>
      <button type="button" className="quiet-button" onClick={onClose}>关闭 ×</button>
    </div>
    <div className="resource-panel-body spec-modal-body">
      <h3>一、4 个必填列（UTF-8 编码 CSV，建议带 BOM）</h3>
      <ul className="spec-list">
        <li><code>doc_id</code>（或 <code>record_id</code>）：文档唯一标识。同一文档拆成多条切片记录时须使用相同的 <code>doc_id</code>。</li>
        <li><code>doc_title</code>：文档完整标题（如 <code>GB 2717-2018 食品安全国家标准 酱油</code>）。</li>
        <li><code>content</code>：条款或章节正文内容，不能为空。</li>
        <li><code>source_url</code>：公开来源网址，须为有效的 <code>http://</code> 或 <code>https://</code> 地址，且禁止包含账号密码。</li>
      </ul>
      <h3>二、常用可选元数据列</h3>
      <p className="spec-note">
        支持补充：<code>doc_number</code>（标准号/文号）、<code>doc_type</code>（填 <code>标准</code> / <code>法律</code> / <code>行政法规</code> / <code>规章</code> / <code>文献资料</code>）、<code>subcategory</code>（业务分类）、<code>section</code>（章节标题）、<code>published_at</code>（发布日期）、<code>effective_at</code>（实施日期）、<code>withdrawn_at</code>（废止日期）、<code>version</code>（版本标识）、<code>status</code>（效力状态）、<code>scope</code>（适用范围）、<code>position</code>（条目定位）、<code>issuer</code>（发布机关）、<code>document_kind</code>（文件性质）、<code>review_reason</code>（人工复核标记）。
      </p>
      <h3>三、日期、效力状态与一致性校验规则</h3>
      <ul className="spec-list">
        <li><strong>日期格式</strong>：<code>published_at</code>、<code>effective_at</code>、<code>withdrawn_at</code> 须严格使用 <code>YYYY-MM-DD</code>（可留空）。</li>
        <li><strong><code>status</code> 合法枚举（共 5 项）</strong>：<code>现行有效</code>、<code>即将实施</code>、<code>已废止/失效</code>、<code>页面未明示</code>、<code>参考信息（非规范文件）</code>（留空默认按 <code>页面未明示</code> 处理；非规范类 <code>doc_type</code> 自动归为 <code>参考信息（非规范文件）</code>）。</li>
        <li><strong>同 <code>doc_id</code> 元数据一致性</strong>：同一 <code>doc_id</code> 的多行切片中，标题、文号、日期、状态、来源链接等文档级元数据必须完全一致，否则导入时会逐行报错拦截。</li>
      </ul>
      <h3>四、大小限制与多卷清单（manifest.json）</h3>
      <ul className="spec-list">
        <li><strong>体积上限</strong>：单卷 CSV 文件须为 1 字节至 25 MB，整批合计不超过 256 MiB。</li>
        <li><strong>单文件完整快照</strong>：单个符合规范的 CSV 可直接上传，无需 <code>manifest.json</code>。</li>
        <li><strong>多卷快照或增量更新（<code>delta</code>）</strong>：须同时选中本批全部 CSV 分卷与采集脚本生成的 <code>manifest.json</code>（<code>version: 1</code>、<code>mode: "full" | "delta"</code>），系统将自动核对分卷数量、字节数、SHA-256、文档/记录数及增量批次连续性（<code>previous_batch</code> / <code>batch_id</code>）。</li>
      </ul>
    </div>
    <div className="resource-panel-footer">
      <span>提交后先生成草稿，请在「原始文件包」核对解析结果后再发布生效</span>
      <div className="actions">
        <button type="button" onClick={downloadCollectionCsvTemplate}>下载标准 CSV 模板（含示例行）</button>
        <button type="button" className="primary" onClick={onClose}>我知道了</button>
      </div>
    </div>
  </section>
}

function CollectionImport({onImported}: {onImported: () => Promise<void>}) {
  const [key, setKey] = useState(collectionChoices[0].key)
  const [selection, setSelection] = useState<File[]>([])
  const [manifest, setManifest] = useState<CollectionManifest>()
  const [error, setError] = useState('')
  const [result, setResult] = useState<CollectionImportResult>()
  const [loading, setLoading] = useState(false)
  const [specOpen, setSpecOpen] = useState(false)

  async function select(files: File[]) {
    setSelection([]); setManifest(undefined); setError(''); setResult(undefined)
    if (!files.length) return
    try {
      const manifests = files.filter(file => file.name.toLowerCase().endsWith('.json'))
      const csv = files.filter(file => file.name.toLowerCase().endsWith('.csv'))
      if (manifests.length > 1 || !csv.length || csv.length + manifests.length !== files.length) throw new Error('请选择同一批次的一份清单和全部 CSV。')
      if (!manifests.length && csv.length !== 1) throw new Error('上传多个 CSV 时，请同时选择导入清单。')
      if (manifests.length) {
        const info: CollectionManifest = JSON.parse(await manifests[0].text())
        if (!Array.isArray(info.files) || !['full', 'delta'].includes(info.mode)) throw new Error('导入清单格式无效。')
        const missing = info.files.filter(entry => !csv.some(file => file.name === entry.name))
        if (missing.length) throw new Error(`缺少分卷 ${missing.map(entry => entry.name).join('、')}`)
        if (csv.length !== info.files.length || info.files.some(entry => !csv.some(file => file.name === entry.name && file.size === entry.bytes))) {
          throw new Error('所选 CSV 的数量或大小与导入清单不一致。')
        }
        if (info.collection_key && collectionChoices.some(choice => choice.key === info.collection_key)) setKey(info.collection_key)
        setManifest(info)
      }
      setSelection(files)
    } catch (cause) {setError(cause instanceof Error ? cause.message : '读取导入清单失败。')}
  }

  async function submit() {
    const choice = collectionChoices.find(item => item.key === key)
    if (!choice || !selection.length || loading) return
    setLoading(true); setError(''); setResult(undefined)
    try {
      const path = '/sources/collections/' + key
      const existing = await api<{collection_name: string | null}[]>(path)
      const form = new FormData()
      form.append('category', choice.category)
      if (!existing.length) form.append('collection_name', choice.name)
      for (const file of selection) form.append(file.name.toLowerCase().endsWith('.json') ? 'manifest' : 'file', file)
      const imported = await api<CollectionImportResult>(path, {method: 'PUT', body: form})
      setResult(imported)
      setSelection([]); setManifest(undefined)
      await onImported()
    } catch (cause) {setError(cause instanceof Error ? cause.message : '导入失败。')}
    finally {setLoading(false)}
  }

  return <div className="collection-import-body">
    <div className="collection-spec-actions">
      <button type="button" onClick={() => setSpecOpen(true)}>查看导入规范</button>
      <button type="button" onClick={downloadCollectionCsvTemplate}>下载标准 CSV 模板（含示例行）</button>
      <small>单份完整 CSV 可直接导入；多卷或增量更新请同时选择 <code>manifest.json</code> 和全部分卷 CSV。</small>
    </div>
    <div className="actions">
      <select aria-label="目标资料集" value={key} disabled={loading} onChange={event => {setKey(event.target.value); setResult(undefined)}}>
        {collectionChoices.map(choice => <option key={choice.key} value={choice.key}>{choice.name}</option>)}
      </select>
      <label className="file-button">选择 CSV / 清单文件<input type="file" multiple accept=".csv,.json" disabled={loading}
        onChange={event => {void select(Array.from(event.target.files ?? [])); event.target.value = ''}} /></label>
      <button type="button" className="primary" disabled={loading || !selection.length} onClick={() => void submit()}>{loading ? '正在校验并提交…' : '提交为待审草稿'}</button>
    </div>
    {manifest && <p>{manifest.mode === 'delta' ? '增量更新' : '完整快照'} · {manifest.generated_at} · {manifest.files.length} 卷 · {manifest.documents} 份文档 · {manifest.rows} 条记录</p>}
    {!manifest && selection.length === 1 && <p>完整快照 · {selection[0].name}</p>}
    {error && <div className="collection-error-box" role="alert">
      <p>{error}</p>
      <small>请对照导入规范检查必填列、日期（YYYY-MM-DD）与效力状态枚举，或下载标准 CSV 模板修正后重新导入。</small>
    </div>}
    {result && <p role="status">{result.duplicate ? '相同快照已提交。' : `已提交草稿。新增 ${result.summary.added} 份，更新 ${result.summary.changed} 份，移除 ${result.summary.removed} 份，共 ${result.summary.documents} 份。请切换至「原始文件包」核对解析结果并发布。`}</p>}
    {specOpen && <ResourceModal label="批量采集快照导入规范" onClose={() => setSpecOpen(false)}>
      <CollectionSpecModal onClose={() => setSpecOpen(false)} />
    </ResourceModal>}
  </div>
}

function ResourceModal({label, onClose, children}: {label: string; onClose: () => void; children: ReactNode}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    const previous = document.activeElement as HTMLElement | null
    element?.showModal()
    return () => {element?.close(); previous?.focus()}
  }, [])
  return <dialog ref={dialog} className="resource-modal" aria-label={label} onCancel={e => {e.preventDefault(); onClose()}} onClick={e => {
    if (e.target !== e.currentTarget) return
    const rect = e.currentTarget.getBoundingClientRect()
    if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) onClose()
  }}>{children}</dialog>
}

function AccountMenu({user, onPassword, onRecovery, onHelp}: {user: User; onPassword: () => void; onRecovery: () => void; onHelp: () => void}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {if (!root.current?.contains(event.target as Node)) setOpen(false)}
    const escape = (event: KeyboardEvent) => {if (event.key === 'Escape') {setOpen(false); trigger.current?.focus()}}
    document.addEventListener('pointerdown',outside); document.addEventListener('keydown',escape)
    return () => {document.removeEventListener('pointerdown',outside); document.removeEventListener('keydown',escape)}
  },[open])
  return <div className="account-menu" ref={root} onBlur={e => {if (!e.currentTarget.contains(e.relatedTarget as Node)) setOpen(false)}}>
    <button ref={trigger} className="account-trigger" aria-expanded={open} aria-controls="account-actions" onClick={() => setOpen(!open)}><span className="account-avatar" aria-hidden="true">{user.username.slice(0,1).toUpperCase()}</span><span className="account-identity"><strong>{user.username}</strong><small>{roles[user.role]}</small></span><svg className={open ? 'expanded' : ''} viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="m4 6 4 4 4-4" stroke="currentColor" strokeWidth="1.5"/></svg></button>
    {open && <div id="account-actions" className="account-dropdown"><div className="account-dropdown-heading"><strong>{user.username}</strong><small>{roles[user.role]}</small></div><button onClick={() => {setOpen(false); onRecovery()}}>账号恢复码<span aria-hidden="true">→</span></button><button onClick={() => {setOpen(false); onPassword()}}>修改密码<span aria-hidden="true">→</span></button><button onClick={() => {setOpen(false); onHelp()}}>使用帮助<span aria-hidden="true">↗</span></button><button className="account-logout" onClick={() => void api('/auth/logout',{method:'POST'}).then(() => {location.hash='/chat'; location.reload()}).catch(e => window.alert(e.message))}>退出登录<span aria-hidden="true">↗</span></button></div>}
  </div>
}

const adminGroups = [
  {label: '预警管理', pages: ['overview', 'news', 'alerts', 'settings']},
  {label: '知识库管理', pages: ['maintenance', 'tasks']},
  {label: '系统管理', pages: ['models', 'users', 'audit']},
] as const
const systemName = '调味品安全风险监测预警及问答系统'
const pageTitles = {
  chat: '标准问答', warning: '风险预警', help: '使用帮助',
  overview: '任务中心', news: '新闻数据库', alerts: '预警管理', settings: '采集配置', models: '模型管理',
  maintenance: '知识库维护', tasks: '导入任务', users: '用户管理', audit: '操作日志',
}
type Page = keyof typeof pageTitles
const adminPages = new Set<Page>(adminGroups.flatMap(group => [...group.pages]))
const maintainerPages = new Set<Page>(['maintenance', 'tasks'])
const warningTabs = new Set<Page>(adminGroups[0].pages)
function canAccessAdminPage(user: User, value: Page) {
  if (user.role === 'admin') return true
  if (user.role === 'maintainer') return maintainerPages.has(value)
  return false
}
function defaultAdminPage(user: User): Page {
  return user.role === 'admin' ? 'overview' : 'maintenance'
}
function pageHash(page: Page) {
  return '#/' + (adminPages.has(page) ? 'admin/' : '') + page
}
function allowedPage(user: User): Page {
  const route = location.hash.replace(/^#\/?/, '')
  const value = (route === 'admin' ? defaultAdminPage(user) : route.replace(/^admin\//, '')) as Page
  if (!Object.prototype.hasOwnProperty.call(pageTitles, value) || (adminPages.has(value) && !canAccessAdminPage(user, value))) return 'chat'
  return value
}

function App({user}: {user: User}) {
  const [page, updatePage] = useState<Page>(() => allowedPage(user))
  const setPage = (value: Page) => {location.hash = pageHash(value)}
  const canMaintain = user.role === 'admin' || user.role === 'maintainer'
  const managing = page === 'maintenance' && canMaintain
  const [historyOpen, setHistoryOpen] = useState(false)
  const adminGroupForPage = (target: Page) => adminGroups.find(group => (group.pages as readonly Page[]).includes(target))?.label ?? ''
  const [expandedAdminGroup, setExpandedAdminGroup] = useState<string>(() => adminGroupForPage(allowedPage(user)))
  const [chatSidebarOpen, setChatSidebarOpen] = useState(false)
  const [mainSidebarOpen, setMainSidebarOpen] = useState(true)
  const [chatSidebarWidth, setChatSidebarWidth] = useState(260)
  const [recoveryOpen,setRecoveryOpen] = useState(false)
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [taskStatus, setTaskStatus] = useState('')
  const [taskQuery, setTaskQuery] = useState('')
  useEffect(() => {
    const sync = () => {
      const next = allowedPage(user)
      updatePage(next)
      if (adminPages.has(next)) {
        setExpandedAdminGroup(adminGroupForPage(next))
      }
      setDetailId(undefined)
      setEditing(undefined)
      setEditingDoc(undefined)
      setReviewTarget(undefined)
      setCitation(undefined)
      setClausesDocId(undefined)
      setError('')
      setNotice('')
      if (location.hash !== pageHash(next)) location.replace(pageHash(next))
    }
    sync(); window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [user])
  const [chats, setChats] = useState<Chat[]>([])
  const [session, setSession] = useState<string>()
  const [messages, setMessages] = useState<Message[]>([])
  const [draft, setDraft] = useState('')
  const [queryDate, setQueryDate] = useState('')
  const [editingDate, setEditingDate] = useState(false)
  const questionBox = useRef<HTMLTextAreaElement>(null)
  const warningPanel = useRef<HTMLElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [filter, setFilter] = useState('')
  const [categoryFilter, setCategoryFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [gradeFilter, setGradeFilter] = useState<'' | 'A' | 'B' | 'C'>('')
  const [onlyReviewFilter, setOnlyReviewFilter] = useState(false)
  const [batchImportOpen, setBatchImportOpen] = useState(false)
  const [healthHelpOpen, setHealthHelpOpen] = useState(false)
  const [detailId, setDetailId] = useState<string>()
  const [editing, setEditing] = useState<Source>()
  const [editingDoc, setEditingDoc] = useState<LibraryDocument>()
  const [reviewTarget, setReviewTarget] = useState<ChunkReviewTarget>()
  const [health, setHealth] = useState<HealthSummary>()
  const [sources, setSources] = useState<Source[]>([])
  const [libraryView, setLibraryView] = useState<'files' | 'documents' | 'gaps'>('documents')
  const [documents, setDocuments] = useState<LibraryDocument[]>([])
  const [gapsData, setGapsData] = useState<KbGapListResponse>({items: [], counts: {total: 0, open: 0, resolved: 0, ignored: 0}})
  const [gapStatusFilter, setGapStatusFilter] = useState<'' | KbGapStatus>('')
  const [gapFilter, setGapFilter] = useState('')
  const [gapBusyId, setGapBusyId] = useState<number>()
  const [duplicatePrompt, setDuplicatePrompt] = useState<PendingDuplicatePrompt>()
  const [attempts, setAttempts] = useState<UploadAttempt[]>([])
  const uploadHistoryKey = 'qa-upload-failures:' + user.id
  const [localAttempts, setLocalAttempts] = useState(() => readLocalUploads(uploadHistoryKey))
  const filteredSources = sources.filter(source =>
    source.filename.toLowerCase().includes(filter.trim().toLowerCase())
    && (!categoryFilter || source.category === categoryFilter)
    && (!onlyReviewFilter || source.review_chunks > 0)
  )
  const documentFilter = librarySearchKey(filter)
  const filteredDocuments = documents.filter(item =>
    (!categoryFilter || item.category_group === categoryFilter)
    && (!statusFilter || (item.status_as_of ?? item.status) === statusFilter)
    && (!gradeFilter || item.health_grade === gradeFilter)
    && (!onlyReviewFilter || item.review_chunks > 0)
    && librarySearchKey([item.standard_no, item.title, item.category, item.category_group, item.authority_level, item.scope_text, ...(item.health_issues ?? [])].filter(Boolean).join(' ')).includes(documentFilter)
  )
  const switchLibraryView = (next: 'files' | 'documents' | 'gaps') => {
    setLibraryView(next)
    setOnlyReviewFilter(false)
    setGradeFilter('')
    setStatusFilter('')
    if (next === 'files' && !categories.includes(categoryFilter)) setCategoryFilter('')
    if (next === 'documents' && !catalogCategories.includes(categoryFilter)) setCategoryFilter('')
    if (next === 'gaps') void refreshGaps().catch(showError)
    if (next === 'documents' && canMaintain) void refreshDocuments().catch(showError)
  }
  const toggleHealthGradeFilter = (grade: 'A' | 'B' | 'C') => {
    if (libraryView === 'documents' && gradeFilter === grade) {
      setGradeFilter('')
      return
    }
    setLibraryView('documents')
    setCategoryFilter('')
    setStatusFilter('')
    setOnlyReviewFilter(false)
    setGradeFilter(grade)
    if (canMaintain) void refreshDocuments().catch(showError)
  }
  const gradeLabels: Record<'A' | 'B' | 'C', string> = {
    A: 'A级 · 信息完整',
    B: 'B级 · 元数据待补',
    C: 'C级 · 片段待核',
  }
  const gapSearchKey = librarySearchKey(gapFilter)
  const filteredGaps = gapsData.items.filter(item =>
    (!gapStatusFilter || item.status === gapStatusFilter)
    && (!gapSearchKey || librarySearchKey([item.standard_no, item.product_topic, item.sample_question, item.normalized_key].filter(Boolean).join(' ')).includes(gapSearchKey))
  )
  const totalReviewDocs = documents.filter(item => item.review_chunks > 0).length
  const confirmedAttempts = new Set(attempts.map(attempt => attempt.upload_request_id))
  const failedUploads = [
    ...attempts.filter(attempt => (attempt.status_code ?? 0) >= 400),
    ...localAttempts.filter(attempt => !confirmedAttempts.has(attempt.upload_request_id)),
  ].sort((left, right) => right.created_at.localeCompare(left.created_at))
  const detail = sources.find(s => s.id === detailId)
  const [model, setModel] = useState<{model: string; configured: boolean; allow_web_fallback?: boolean; auto_web_fallback?: boolean; web_fallback_domains?: string[]}>()
  const [webFallbackBusyIndex, setWebFallbackBusyIndex] = useState<number>()
  const [citation, setCitation] = useState<Citation>()
  const [clausesDocId, setClausesDocId] = useState<string>()
  const [warningFeed, setWarningFeed] = useState<{
    items: WarningAlertItem[]
    unread: number
    formalCount: number
    advisoryCount: number
    formalUnread: number
    advisoryUnread: number
    loaded: boolean
  }>({items: [], unread: 0, formalCount: 0, advisoryCount: 0, formalUnread: 0, advisoryUnread: 0, loaded: false})
  const [warningTierFilter, setWarningTierFilter] = useState<'all' | WarningAlertTier>('all')
  const [eventPage, setEventPage] = useState(0)
  const eventPages = Math.max(1, Math.ceil(warningFeed.items.length / 3))
  const eventOffset = messages.length ? 0 : (eventPage % eventPages) * 3
  const [warningDetail, setWarningDetail] = useState<WarningAlertItem>()
  const [warningAutoScroll, setWarningAutoScroll] = useState(false)
  const warningTrackRef = useRef<HTMLDivElement>(null)
  const warningPausedRef = useRef(false)
  const askAlertHandlerRef = useRef<(payload: AskAlertEventPayload) => void>(() => undefined)
  const [uploading, setUploading] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  const selection = useRef(0)
  const seed = sources.some(source => ['foodmate', 'managed_bundle'].includes(source.source_type))

  const showError = (cause: unknown) => setError(cause instanceof Error ? cause.message : String(cause))
  const refreshChats = async () => setChats(await api<Chat[]>('/chats'))
  const refreshSources = async () => setSources(await api<Source[]>('/sources'))
  const refreshDocuments = async () => setDocuments(await api<LibraryDocument[]>('/sources/documents'))
  const refreshHealth = async () => setHealth(await api<HealthSummary>('/sources/health'))
  const refreshGaps = async () => setGapsData(await api<KbGapListResponse>('/kb/gaps'))
  const refreshAllLibrary = async () => {
    await Promise.all([
      refreshSources(),
      canMaintain ? refreshDocuments() : Promise.resolve(),
      canMaintain ? refreshHealth() : Promise.resolve(),
      canMaintain ? refreshGaps() : Promise.resolve(),
    ])
  }

  useEffect(() => {
    void refreshChats().catch(showError)
    void api<{model: string; configured: boolean; allow_web_fallback?: boolean; auto_web_fallback?: boolean; web_fallback_domains?: string[]}>('/status').then(setModel).catch(showError)
  }, [])
  useEffect(() => {
    if (page !== 'maintenance' && page !== 'tasks') return
    const refreshLibrary = () => {
      void refreshSources().catch(showError)
      if (page === 'maintenance' && canMaintain) {
        void refreshHealth().catch(showError)
        void refreshGaps().catch(showError)
        if (libraryView === 'documents') {
          void refreshDocuments().catch(showError)
        }
      }
      if (page === 'tasks') {
        void api<UploadAttempt[]>('/sources/upload-attempts').then(value => {
          setAttempts(value)
          const ids = new Set(value.map(attempt => attempt.upload_request_id))
          setLocalAttempts(previous => previous.some(attempt => ids.has(attempt.upload_request_id))
            ? previous.filter(attempt => !ids.has(attempt.upload_request_id))
            : previous)
        }).catch(showError)
      }
    }
    refreshLibrary()
    const timer = window.setInterval(refreshLibrary, 2000)
    return () => window.clearInterval(timer)
  }, [page, libraryView, canMaintain])

  useEffect(() => {
    try {localStorage.setItem(uploadHistoryKey, JSON.stringify(localAttempts))} catch {}
  }, [uploadHistoryKey, localAttempts])
  useEffect(() => {if (messages.length) end.current?.scrollIntoView({block: 'end'})}, [messages])

  async function openChat(id?: string) {
    setEventPage(0)
    if (window.matchMedia('(max-width: 760px)').matches) setChatSidebarOpen(false)
    const ticket = ++selection.current
    setPage('chat')
    setError('')
    setNotice('')
    setCitation(undefined)
    setSession(id)
    setMessages([])
    setDraft('')
    if (id) {
      setBusy(true)
      try {
        const history = await api<Message[]>('/chats/' + id)
        if (ticket === selection.current) setMessages(history)
      } catch (cause) {showError(cause)}
      finally {setBusy(false)}
    }
  }

  async function ask(text: string, options?: {forceNewSession?: boolean}) {
    const question = text.trim()
    if (busy || !question) return
    const forceNew = Boolean(options?.forceNewSession)
    if (forceNew) {
      selection.current += 1
      setPage('chat')
      setCitation(undefined)
      setNotice('')
    }
    setError('')
    setBusy(true)
    setDraft('')
    const previous = forceNew ? [] : messages
    if (forceNew) {
      setSession(undefined)
      setMessages([])
    }
    try {
      const id = (!forceNew && session) ? session : (await api<Chat>('/chats', {method: 'POST'})).id
      setSession(id)
      const answer: Message = {role: 'assistant', content: '', citations: []}
      const display = () => setMessages([...previous, {role: 'user', content: question, citations: []}, {...answer}])
      display()
      const payload = queryDate ? {question, as_of: queryDate} : {question}
      const response = await request('/chats/' + id + '/ask', json('POST', payload))
      const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader()
      if (!reader) throw new Error('浏览器无法读取流式回答。')
      let buffer = ''
      let complete = false
      try {
        while (true) {
          const {done, value} = await reader.read()
          if (done) break
          buffer += value
          const lines = buffer.split('\n')
          buffer = lines.pop() ?? ''
          for (const line of lines) {
            if (!line) continue
            const event: StreamEvent = JSON.parse(line)
            if (event.type === 'error') throw new Error(event.value)
            if (event.type === 'text') answer.content += event.value
            if (event.type === 'citations') answer.citations = event.value
            if (event.type === 'meta') {
              if (typeof event.value.message_id === 'number') answer.id = event.value.message_id
              answer.fallback_eligible = Boolean(event.value.fallback_eligible)
              answer.sanitized_query_preview = event.value.sanitized_query_preview
              answer.stripped_categories = event.value.stripped_categories
            }
            if (event.type === 'web_fallback') answer.web_fallback = event.value
            if (event.type === 'done') complete = true
          }
          display()
        }
      } finally {await reader.cancel().catch(() => undefined)}
      if (!complete || !answer.content || buffer) throw new Error('回答未完整接收，请重试。')
      void refreshChats().catch(showError)
    } catch (cause) {
      setMessages(previous)
      setDraft(question)
      showError(cause)
    } finally {setBusy(false)}
  }

  async function triggerWebFallback(messageIndex: number, targetMessage: Message) {
    if (!session || busy || webFallbackBusyIndex !== undefined) return
    setError('')
    setNotice('')
    setWebFallbackBusyIndex(messageIndex)
    try {
      const payload = typeof targetMessage.id === 'number' ? {message_id: targetMessage.id} : {}
      const result = await api<{message_id: number; web_fallback: WebFallbackResult; gap_id?: number | null}>(
        `/chats/${session}/web-fallback`,
        json('POST', payload),
      )
      setMessages(previous => previous.map((item, idx) => idx === messageIndex
        ? {...item, id: result.message_id, fallback_eligible: true, web_fallback: result.web_fallback}
        : item))
    } catch (cause) {
      showError(cause)
    } finally {
      setWebFallbackBusyIndex(undefined)
    }
  }

  const refreshWarningBanner = async () => {
    try {
      const feed = await api<{
        items: WarningAlertItem[]
        unread?: number
        counts?: {total?: number; formal?: number; advisory?: number}
        tierCounts?: {total?: number; formal?: number; advisory?: number}
        tierUnread?: {total?: number; formal?: number; advisory?: number}
      }>('/warning/alerts')
      const sorted = sortWarningItemsByTier(Array.isArray(feed.items) ? feed.items : [])
      const formalCount = feed.tierCounts?.formal ?? feed.counts?.formal ?? sorted.filter(i => resolveWarningTier(i) === 'formal').length
      const advisoryCount = feed.tierCounts?.advisory ?? feed.counts?.advisory ?? sorted.filter(i => resolveWarningTier(i) === 'advisory').length
      const formalUnread = feed.tierUnread?.formal ?? sorted.filter(i => resolveWarningTier(i) === 'formal' && !i.is_read).length
      const advisoryUnread = feed.tierUnread?.advisory ?? sorted.filter(i => resolveWarningTier(i) === 'advisory' && !i.is_read).length
      setWarningFeed({
        items: sorted,
        unread: feed.unread ?? formalUnread + advisoryUnread,
        formalCount,
        advisoryCount,
        formalUnread,
        advisoryUnread,
        loaded: true,
      })
    } catch {
      setWarningFeed(prev => ({...prev, loaded: true}))
    }
  }

  async function openWarningAlertDetail(item: WarningAlertItem) {
    warningPanel.current?.hidePopover()
    try {
      const detailData = await api<WarningAlertItem>('/warning/alerts/' + item.id)
      void api('/warning/alerts/' + item.id + '/read', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}).catch(() => undefined)
      const tier = resolveWarningTier(item)
      const dec = item.is_read ? 0 : 1
      setWarningDetail(detailData)
      setWarningFeed(prev => ({
        ...prev,
        unread: Math.max(0, prev.unread - dec),
        formalUnread: Math.max(0, prev.formalUnread - (tier === 'formal' ? dec : 0)),
        advisoryUnread: Math.max(0, prev.advisoryUnread - (tier === 'advisory' ? dec : 0)),
        items: prev.items.map(entry => entry.id === item.id ? {...entry, is_read: 1} : entry),
      }))
    } catch {
      setWarningDetail(item)
    }
  }

  function askAboutItem(item: WarningAlertItem) {
    askFromWarningAlert({
      ...item.payload, id: item.id, title: item.title,
      alertTier: resolveWarningTier(item), advisoryReason: resolveAdvisoryReason(item),
    })
  }

  function askFromWarningAlert(alertPayload: AskAlertEventPayload) {
    warningPanel.current?.hidePopover()
    setWarningDetail(undefined)
    const structuredQuestion = buildAlertFollowupQuestion(alertPayload)
    if (busy) {
      setPage('chat')
      setDraft(structuredQuestion)
      setNotice('当前会话正在生成回答，已将所选预警事件问题填入输入框。')
      return
    }
    void ask(structuredQuestion, {forceNewSession: true})
  }

  askAlertHandlerRef.current = askFromWarningAlert

  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      const data = event.data
      if (!data || typeof data !== 'object' || data.type !== 'seasoning-qa:ask-alert' || !data.alert) return
      askAlertHandlerRef.current(data.alert as AskAlertEventPayload)
    }
    window.addEventListener('message', handleMessage)
    return () => window.removeEventListener('message', handleMessage)
  }, [])

  useEffect(() => {
    if (page !== 'chat') return
    void refreshWarningBanner()
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refreshWarningBanner()
    }, 30000)
    return () => window.clearInterval(timer)
  }, [page])

  const visibleWarningItems = warningTierFilter === 'all'
    ? warningFeed.items
    : warningFeed.items.filter(item => resolveWarningTier(item) === warningTierFilter)

  useEffect(() => {
    if (page !== 'chat' || !warningAutoScroll || visibleWarningItems.length <= 1) return
    const timer = window.setInterval(() => {
      const track = warningTrackRef.current
      if (!track || !track.clientWidth || warningPausedRef.current || document.hidden || warningDetail) return
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
      const atEnd = track.scrollLeft + track.clientWidth >= track.scrollWidth - 8
      track.scrollTo({
        left: atEnd ? 0 : track.scrollLeft + Math.max(240, track.clientWidth * 0.75),
        behavior: 'smooth',
      })
    }, 6500)
    return () => window.clearInterval(timer)
  }, [page, warningAutoScroll, visibleWarningItems.length, warningDetail])

  async function deleteChat(chat: Chat) {
    if (busy || !window.confirm('删除这段会话及其全部消息？')) return
    setBusy(true)
    setError('')
    try {
      await api('/chats/' + chat.id, {method: 'DELETE'})
      setChats(current => current.filter(item => item.id !== chat.id))
      if (session === chat.id) {
        setSession(undefined)
        setMessages([])
        setDraft('')
        setCitation(undefined)
      }
    } catch (cause) {showError(cause)}
    finally {setBusy(false)}
  }

  async function changeSource(path: string, init: RequestInit, onUploadFailure?: UploadFailureHandler) {
    setError('')
    setNotice('')
    try {
      const result = await api<{duplicate?: boolean}>(path, init, onUploadFailure)
      if (path === '/sources/seed') setNotice(result.duplicate ? '首批资料已在文件列表中。' : '已提交首批资料导入。')
      else if (result.duplicate) setNotice('相同文件已存在。可在列表中查看导入状态。')
      await refreshSources()
      if (init.method === 'PATCH' && canMaintain) await refreshDocuments()
      return true
    } catch (cause) {showError(cause); return false}
  }

  async function uploadSingleFile(file: File, path = '/sources') {
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
    const form = new FormData()
    form.append('file', file)
    const headers = {'X-Upload-Request-Id': requestId, 'X-Upload-Filename': encodeURIComponent(file.name)}
    return await changeSource(path, {method: 'POST', body: form, headers}, (detail, status) => {
      const record: UploadAttempt = {
        created_at: new Date().toISOString(), target: file.name, upload_request_id: requestId,
        status_code: status, upload_detail: detail,
      }
      try {localStorage.setItem(uploadHistoryKey, JSON.stringify([record, ...readLocalUploads(uploadHistoryKey)].slice(0, 20)))} catch {}
      setLocalAttempts(previous => [record, ...previous].slice(0, 20))
    })
  }

  async function upload(files: File[], path = '/sources') {
    if (!files.length || uploading) return
    setUploading(true)
    try {
      for (const file of files) {
        await uploadSingleFile(file, path)
      }
    } finally {setUploading(false)}
  }

  async function processGenericUploadQueue(queue: File[]) {
    if (!queue.length) return
    setUploading(true)
    try {
      for (let i = 0; i < queue.length; i += 1) {
        const file = queue[i]
        let candidates: DuplicateCandidate[] = []
        try {
          const check = await api<{candidates: DuplicateCandidate[]}>('/sources/check-duplicate', json('POST', {filename: file.name}))
          candidates = Array.isArray(check.candidates) ? check.candidates : []
        } catch {
          candidates = []
        }
        if (candidates.length > 0) {
          const firstReplaceable = candidates.find(item => item.can_replace) ?? candidates[0]
          setDuplicatePrompt({
            file,
            remaining: queue.slice(i + 1),
            candidates,
            selectedKey: duplicateCandidateKey(firstReplaceable),
          })
          return
        }
        await uploadSingleFile(file, '/sources')
      }
    } finally {setUploading(false)}
  }

  async function resolveDuplicatePrompt(mode: 'replace' | 'independent' | 'cancel') {
    const prompt = duplicatePrompt
    if (!prompt || uploading) return
    setDuplicatePrompt(undefined)
    if (mode !== 'cancel') {
      setUploading(true)
      try {
        if (mode === 'replace') {
          const target = prompt.candidates.find(item => duplicateCandidateKey(item) === prompt.selectedKey && item.can_replace)
          if (target) {
            const ok = await uploadSingleFile(prompt.file, `/sources/${target.source_id}/replacement`)
            if (ok) {
              setNotice(`已将「${prompt.file.name}」作为《${target.title}》的新版本上传，解析后发布将自动停用旧版。`)
            }
          }
        } else {
          await uploadSingleFile(prompt.file, '/sources')
        }
      } finally {setUploading(false)}
    }
    if (prompt.remaining.length > 0) {
      await processGenericUploadQueue(prompt.remaining)
    }
  }

  async function updateGapStatus(item: KbGapItem, status: KbGapStatus) {
    if (gapBusyId !== undefined) return
    setGapBusyId(item.id)
    setError('')
    setNotice('')
    try {
      await api<KbGapItem>(`/kb/gaps/${item.id}`, json('PATCH', {status}))
      setNotice(`已将待补书单「${item.standard_no || item.product_topic || item.sample_question.slice(0, 20)}」标记为${gapStatusLabels[status]}。`)
      await refreshGaps()
    } catch (cause) {showError(cause)}
    finally {setGapBusyId(undefined)}
  }

  async function deleteGapItem(item: KbGapItem) {
    if (gapBusyId !== undefined || !window.confirm('删除这条待补书单记录？')) return
    setGapBusyId(item.id)
    setError('')
    setNotice('')
    try {
      await api(`/kb/gaps/${item.id}`, {method: 'DELETE'})
      setNotice('已删除该条待补书单记录。')
      await refreshGaps()
    } catch (cause) {showError(cause)}
    finally {setGapBusyId(undefined)}
  }

  const uploadControl = <label className={'primary file-button' + (uploading ? ' disabled' : '')}>
    <ChatIcon name="upload"/>{uploading ? '上传中…' : '选择文件上传'}
    <input type="file" multiple accept=".pdf,.docx,.xlsx,.csv" disabled={uploading}
      onChange={event => {void processGenericUploadQueue(Array.from(event.target.files ?? [])); event.target.value = ''}} />
  </label>
  const matchesTask = (name: string) => name.toLowerCase().includes(taskQuery.trim().toLowerCase())
  const visibleTasks = sources.filter(source => (!taskStatus || source.parse_status === taskStatus) && matchesTask(source.filename))
  const visibleFailures = failedUploads.filter(attempt => matchesTask(attempt.target))
  const taskPage = useRecordPage(visibleTasks.length, JSON.stringify([taskStatus, taskQuery]))
  const recordCount = libraryView === 'documents' ? filteredDocuments.length : libraryView === 'files' ? filteredSources.length : filteredGaps.length
  const catalogPage = useRecordPage(recordCount, JSON.stringify([libraryView, filter, categoryFilter, statusFilter, gradeFilter, onlyReviewFilter, gapFilter, gapStatusFilter]))
  const adminNavigation = adminPages.has(page) && <nav className="unified-admin-tabs" aria-label="后台导航">
        {adminGroups.filter(group => group.pages.some(item => canAccessAdminPage(user, item))).map((group, index) => {
          const accessiblePages = group.pages.filter(item => canAccessAdminPage(user, item))
          const active = accessiblePages.some(item => item === page)
          const expanded = expandedAdminGroup === group.label
          const id = `admin-group-${index}`
          return <div key={group.label} className={'unified-admin-group' + (expanded ? ' is-expanded' : '') + (active ? ' is-active-group' : '')}>
            <button type="button" className="admin-group-toggle" aria-expanded={expanded} aria-controls={id}
              onClick={() => setExpandedAdminGroup(prev => prev === group.label ? '' : group.label)}>
              <ChatIcon name={group.label === '预警管理' ? 'monitor' : group.label === '知识库管理' ? 'books' : 'settings'}/>{group.label}<span aria-hidden="true">{expanded ? '▾' : '▸'}</span>
            </button>
            <div id={id} className="admin-group-links" hidden={!expanded}>
              {accessiblePages.map(item => <button type="button" key={item} aria-current={page === item ? 'page' : undefined} onClick={() => setPage(item)}>{pageTitles[item]}</button>)}
            </div>
          </div>
        })}
      </nav>
  return <div className="layout">
    <aside className={mainSidebarOpen ? 'sidebar' : 'sidebar sidebar-collapsed'} aria-label="主导航侧栏">
      <div className="sidebar-heading">
        <div className="brand" title={systemName}><img className="brand-logo" src={logo} alt="" /><div>调味品安全风险<br/>监测预警及问答系统</div></div>
        <button className="sidebar-toggle" aria-label={mainSidebarOpen ? '收起主导航' : '展开主导航'} title={mainSidebarOpen ? '收起主导航' : '展开主导航'}
          aria-expanded={mainSidebarOpen} aria-controls="main-navigation" onClick={() => setMainSidebarOpen(open => !open)}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M9 5v14m7-10-3 3 3 3"/></svg>
        </button>
      </div>
      <nav className="sidebar-nav" id="main-navigation" aria-label="功能导航">
        {(['chat', 'warning'] as const).map(item => <button key={item} aria-label={pageTitles[item]} title={mainSidebarOpen ? undefined : pageTitles[item]} aria-current={page === item ? 'page' : undefined} disabled={busy} onClick={() => setPage(item)}>
          <svg viewBox="0 0 24 24" aria-hidden="true">{item === 'chat'
            ? <path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.5-4A7.5 7.5 0 1 1 20 11.5ZM9 12h7m-7 3h4"/>
            : <path d="M12 3 4 6v5c0 4.5 3.2 8 8 10 4.8-2 8-5.5 8-10V6l-8-3Zm0 5v4m0 3h.01"/>}</svg>
          <span>{pageTitles[item]}</span>
        </button>)}
        {canMaintain && <button aria-label="开发者工作台" title={mainSidebarOpen ? undefined : '开发者工作台'} aria-current={adminPages.has(page) ? 'page' : undefined} disabled={busy} onClick={() => setPage(defaultAdminPage(user))}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M4 10h16m-10 0v10"/></svg>
          <span>开发者工作台</span>
        </button>}
      </nav>
      {mainSidebarOpen && adminNavigation}
      <div className="model" title={model?.configured ? 'API 已配置' : '等待配置 API 密钥'}><span className={model?.configured ? 'dot ready' : 'dot'} />{model?.model === 'deepseek-flash' || !model ? 'DeepSeek Flash' : model.model}{model && !model.configured && ' · 待配置'}</div>
    </aside>
    <main>
      <header className={'workspace-header' + (page === 'chat' ? ' chat-header' : '')}>
        {page === 'chat' ? <>
          <button className="chat-action new-question" disabled={busy} onClick={() => {void openChat(); questionBox.current?.focus()}}>
            <ChatIcon name="new"/>新建会话
          </button>
          <button className="chat-action" aria-expanded={chatSidebarOpen} aria-controls="recent-chats" onClick={() => setChatSidebarOpen(open => !open)}>
            <ChatIcon name="history"/>历史会话
          </button>
          <button className="chat-action warning-trigger" popoverTarget="recent-warnings" aria-label={'近期预警，' + warningFeed.unread + ' 条未读'}>
            <ChatIcon name="bell"/><span>近期预警</span>
            {warningFeed.unread > 0 && <b>{warningFeed.unread}</b>}
          </button>
        </> : <div className="workspace-title">
          {adminPages.has(page) && <><span>开发者工作台</span>{adminGroupForPage(page) !== pageTitles[page] && <span>{adminGroupForPage(page)}</span>}</>}
          <strong>{pageTitles[page]}</strong>
        </div>}
        <AccountMenu user={user} onRecovery={()=>setRecoveryOpen(true)} onPassword={() => setPasswordOpen(true)} onHelp={() => setPage('help')}/>
      </header>
      {error && <div className="alert" role="alert">{error}</div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {!mainSidebarOpen && adminNavigation}
      <div className={adminPages.has(page) ? 'unified-content unified-admin' : 'unified-content'}>
      {page === 'warning' || warningTabs.has(page) ? <iframe className="warning-frame" title={pageTitles[page]} src={apiUrl('/warning-ui/?view=') + (page === 'warning' ? 'dashboard' : page)}/> : page === 'chat' ? <div className="chat-layout">
        <aside className={chatSidebarOpen ? 'chat-sidebar' : 'chat-sidebar chat-sidebar-collapsed'} aria-label="会话侧栏" style={{width: chatSidebarOpen ? chatSidebarWidth : undefined}}>
          <div className="chat-sidebar-actions">
            <button className="find-chat" disabled={busy} onClick={() => setHistoryOpen(true)}><ChatIcon name="history"/>搜索全部会话</button>
            <button className="chat-panel-toggle" aria-label={chatSidebarOpen ? '收起会话侧栏' : '展开会话侧栏'} title={chatSidebarOpen ? '收起会话侧栏' : '展开会话侧栏'} aria-expanded={chatSidebarOpen} aria-controls="recent-chats" onClick={() => setChatSidebarOpen(open => !open)}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M9 5v14m7-10-3 3 3 3"/></svg>
            </button>
          </div>
      <div className="history" id="recent-chats" hidden={!chatSidebarOpen}><div className="history-heading"><small>最近会话</small></div>{chats.slice(0,10).map(chat => <div key={chat.id} className={'history-row' + (chat.id === session ? ' selected' : '')}>
        <button className="history-title" title={chat.title} disabled={busy} onClick={() => void openChat(chat.id)}>{chat.title}</button>
        <details className="chat-options"><summary aria-label={'操作会话：'+chat.title}>⋯</summary><div><button disabled={busy} onClick={async () => {const title=window.prompt('重命名会话',chat.title); if(!title?.trim()) return; try {await api('/chats/'+chat.id,json('PATCH',{title})); await refreshChats()} catch(e) {showError(e)}}}>重命名</button><button disabled={busy} onClick={() => void deleteChat(chat)}>删除</button></div></details>
      </div>)}{!chats.length && <p className="history-empty">暂无会话</p>}</div>
        </aside>
        {chatSidebarOpen && <div className="chat-sidebar-resizer" role="separator" tabIndex={0}
          aria-label="调整会话侧栏宽度" aria-orientation="vertical" aria-controls="recent-chats"
          onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
          onPointerMove={e => {
            if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
            const layout = e.currentTarget.parentElement!.getBoundingClientRect()
            setChatSidebarWidth(Math.round(Math.max(160, Math.min(layout.width * .45, e.clientX - layout.left))))
          }}
          onKeyDown={e => {
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
            e.preventDefault()
            const max = e.currentTarget.parentElement!.clientWidth * .45
            const width = e.currentTarget.previousElementSibling!.getBoundingClientRect().width
            setChatSidebarWidth(Math.round(Math.max(160, Math.min(max, width + (e.key === 'ArrowRight' ? 16 : -16)))))
          }}/>}
        <div className={'chat-content' + (!messages.length ? ' is-start' : '')}>
          <section
            id="recent-warnings" popover="auto" ref={warningPanel}
            className="mini-warning-strip"
            aria-label="近期食品安全风险预警"
            onPointerEnter={() => {warningPausedRef.current = true}}
            onPointerLeave={() => {warningPausedRef.current = false}}
            onFocusCapture={() => {warningPausedRef.current = true}}
            onBlurCapture={e => {if (!e.currentTarget.contains(e.relatedTarget as Node)) warningPausedRef.current = false}}
          >
            <div className="mini-warning-header">
              <div className="mini-warning-title">
                <span className="mini-warning-pulse" aria-hidden="true" />
                <strong>近期食品安全风险预警</strong>
                <span className="mini-warning-tier-stat formal">
                  红色正式 {warningFeed.formalCount}
                  {warningFeed.formalUnread > 0 ? ` · ${warningFeed.formalUnread}未读` : ''}
                </span>
                <span className="mini-warning-tier-stat advisory">
                  黄色提醒 {warningFeed.advisoryCount}
                  {warningFeed.advisoryUnread > 0 ? ` · ${warningFeed.advisoryUnread}未读` : ''}
                </span>
              </div>
              <div className="mini-warning-controls">
                <div className="mini-warning-tier-tabs" role="group" aria-label="切换风险预警档位">
                  <button
                    type="button"
                    className={warningTierFilter === 'all' ? 'active' : ''}
                    aria-pressed={warningTierFilter === 'all'}
                    onClick={() => {
                      setWarningTierFilter('all')
                      warningTrackRef.current?.scrollTo({left: 0})
                    }}
                  >
                    全部
                  </button>
                  <button
                    type="button"
                    className={'formal' + (warningTierFilter === 'formal' ? ' active' : '')}
                    aria-pressed={warningTierFilter === 'formal'}
                    onClick={() => {
                      setWarningTierFilter('formal')
                      warningTrackRef.current?.scrollTo({left: 0})
                    }}
                  >
                    红色正式预警
                  </button>
                  <button
                    type="button"
                    className={'advisory' + (warningTierFilter === 'advisory' ? ' active' : '')}
                    aria-pressed={warningTierFilter === 'advisory'}
                    onClick={() => {
                      setWarningTierFilter('advisory')
                      warningTrackRef.current?.scrollTo({left: 0})
                    }}
                  >
                    黄色参考提醒
                  </button>
                </div>
                {visibleWarningItems.length > 1 && (
                  <>
                    <button
                      type="button"
                      className="mini-warning-ctrl"
                      aria-pressed={warningAutoScroll}
                      onClick={() => setWarningAutoScroll(v => !v)}
                    >
                      {warningAutoScroll ? '暂停滚动' : '自动滚动'}
                    </button>
                    <button
                      type="button"
                      className="mini-warning-arrow"
                      aria-label="向左滚动预警"
                      onClick={() => warningTrackRef.current?.scrollBy({left: -300, behavior: 'smooth'})}
                    >
                      ‹
                    </button>
                    <button
                      type="button"
                      className="mini-warning-arrow"
                      aria-label="向右滚动预警"
                      onClick={() => warningTrackRef.current?.scrollBy({left: 300, behavior: 'smooth'})}
                    >
                      ›
                    </button>
                  </>
                )}
                <button type="button" className="mini-warning-more" disabled={busy} onClick={() => setPage('warning')}>
                  全部预警 →
                </button>
              </div>
            </div>
            {visibleWarningItems.length > 0 ? (
              <div className="mini-warning-track" ref={warningTrackRef}>
                {visibleWarningItems.map(item => {
                  const tier = resolveWarningTier(item)
                  const isAdvisory = tier === 'advisory'
                  const advisoryReason = resolveAdvisoryReason(item)
                  const sameNewsCount = item.same_news_count ?? warningFeed.items.filter(x => x.news_id === item.news_id).length
                  const formalDesc = (item.payload.impact || item.payload.factor || '').trim()
                  return (
                    <article
                      key={item.id}
                      className={'mini-warning-card ' + (isAdvisory ? 'is-advisory' : 'is-formal') + (!item.is_read ? ' is-unread' : '')}
                      onClick={() => void openWarningAlertDetail(item)}
                    >
                      <div className="mini-warning-card-top">
                        <div className="mini-warning-badges">
                          <span className={'mini-warning-tier-badge ' + tier}>
                            {isAdvisory ? '黄色参考提醒' : '红色正式预警'}
                          </span>
                          {isAdvisory ? (
                            <span className="mini-warning-unverified">待核实</span>
                          ) : (
                            item.payload.seasoning && <span className="mini-warning-tag seasoning">调味品</span>
                          )}
                          {sameNewsCount > 1 && (
                            <span className="mini-warning-same-source" title={item.title ? `同属汇总通报《${item.title}》，共拆出 ${sameNewsCount} 项` : `同源通报拆出 ${sameNewsCount} 项`}>
                              同源 {sameNewsCount} 项
                            </span>
                          )}
                        </div>
                        <time className="mini-warning-time">{formatWarningTime(item.published_at)}</time>
                      </div>
                      <h3 className="mini-warning-food">
                        {item.payload.region ? `${item.payload.region} · ` : ''}{item.payload.food}
                      </h3>
                      <p className="mini-warning-factor">
                        {isAdvisory && advisoryReason ? advisoryReason : formalDesc}
                      </p>
                      <div className="mini-warning-card-actions">
                        <button
                          type="button"
                          className="mini-warning-detail-btn"
                          onClick={e => {
                            e.stopPropagation()
                            void openWarningAlertDetail(item)
                          }}
                        >
                          查看详情
                        </button>
                        <button
                          type="button"
                          className={'mini-warning-ask-btn' + (isAdvisory ? ' advisory' : '')}
                          disabled={busy}
                          onClick={e => {
                            e.stopPropagation()
                            askAboutItem(item)
                          }}
                        >
                          {isAdvisory ? '围绕此线索提问' : '围绕此事件提问'}
                        </button>
                      </div>
                    </article>
                  )
                })}
              </div>
            ) : (
              <p className="mini-warning-empty">
                {warningFeed.loaded
                  ? warningTierFilter === 'advisory'
                    ? '当前暂无黄色参考提醒线索，可切换查看红色正式预警或全部动态。'
                    : warningTierFilter === 'formal'
                    ? '当前暂无红色正式预警，可切换查看黄色参考提醒或全部动态。'
                    : '暂无已发布的近期食品安全风险预警，后台采集分析后将在此滚动展示。'
                  : '正在同步近期食品安全风险预警…'}
              </p>
            )}
          </section>
          {messages.length === 0 ? <div className="chat-intro">
            <h1><img src={logo} alt="" />调味品安全问答</h1>
            <p>查询食品标准、添加剂限量和抽检案例</p>
          </div> : <section className="conversation" aria-label="对话">
          {messages.map((message, index) => <article key={index} className={'message ' + message.role}>
            <div className="speaker">{message.role === 'user' ? '你' : <><img src={logo} alt=""/>知识库助手</>}</div>
            {message.role === 'user' ? <div className="message-text">{message.content}</div> : (
              <>
              <div className="answer-text">
                {message.content ? <Markdown skipHtml remarkPlugins={[remarkGfm, [remarkCitations, message.citations.length]]} components={{
                  a: ({href, children}) => {
                    const match = /^#kb-cite-(\d+)$/.exec(href ?? '')
                    const item = match && message.citations[Number(match[1]) - 1]
                    return item
                      ? <button className="cite" aria-label={'查看来源 ' + match[1]} onClick={() => setCitation(item)}>{children}</button>
                      : <a href={href} target="_blank" rel="noreferrer">{children}</a>
                  },
                  table: ({children}) => <div className="answer-table" tabIndex={0} role="region" aria-label="回答中的表格"><table>{children}</table></div>,
                  section: ({node}) => {
                    const numbers = String(node?.properties['data-citation-numbers'] ?? '').split(',').map(Number)
                    return <section className="answer-sources" aria-label="引用来源">
                      <h3>引用来源</h3>
                      <ul>{numbers.map(number => {
                        const item = message.citations[number - 1]
                        if (!item) return null
                        const standard = item.standard_no && !item.title.includes(item.standard_no) ? item.standard_no : null
                        return <li key={number}>
                          <button type="button" className="source-link" onClick={() => setCitation(item)}>
                            <span className="source-number" aria-label={'来源 ' + number}>{number}</span>
                            <span className="source-details">
                              <strong>{item.title}</strong>
                              <small>{[standard, item.position].filter(Boolean).join(' · ')}</small>
                            </span>
                            <span className="source-action">查看原文</span>
                          </button>
                        </li>
                      })}</ul>
                    </section>
                  },
                }}>{message.content}</Markdown> : busy && '正在准备回答…'}
              </div>
              {!busy && message.fallback_eligible && !message.web_fallback && (model?.allow_web_fallback ?? true) && (
                <div className="web-fallback-trigger" role="region" aria-label="受控联网补充参考">
                  <div className="web-fallback-trigger-copy">
                    <strong>本地核准知识库暂缺直接依据或对应个案</strong>
                    <span>已自动登记至后台待补书单。如需补充查阅权威公开标准目录或公开监管通报，可点击右侧按钮（仅发送脱敏后的通用关键词）。</span>
                    {message.sanitized_query_preview && (
                      <small className="web-fallback-preview">预计外发脱敏词：<code>{message.sanitized_query_preview}</code></small>
                    )}
                  </div>
                  <button
                    type="button"
                    className="web-fallback-btn"
                    disabled={webFallbackBusyIndex !== undefined}
                    onClick={() => void triggerWebFallback(index, message)}
                  >
                    {webFallbackBusyIndex === index ? '正在检索权威白名单…' : '联网补充参考（仅搜脱敏关键词 · 权威白名单）'}
                  </button>
                </div>
              )}
              {message.web_fallback && (
                <section className="web-fallback-card" aria-label="外部公开网页参考">
                  <div className="web-fallback-banner" role="note">
                    {message.web_fallback.disclaimer || '外部公开网页参考 · 未经内部审核 · 不作为法定强制性限量或行政处罚依据'}
                  </div>
                  <div className="web-fallback-meta">
                    <span className="web-fallback-query">
                      实际外发脱敏词：<code>{message.web_fallback.sanitized_query}</code>
                    </span>
                    {message.web_fallback.stripped_categories && message.web_fallback.stripped_categories.length > 0 && (
                      <span className="web-fallback-badge stripped">
                        已剥离：{message.web_fallback.stripped_categories.join('、')}
                      </span>
                    )}
                    {message.web_fallback.status === 'degraded' && (
                      <span className="web-fallback-badge degraded">站点受限 · 平稳降级</span>
                    )}
                  </div>
                  <div className="web-fallback-body">
                    <Markdown skipHtml remarkPlugins={[remarkGfm]}>{message.web_fallback.summary}</Markdown>
                  </div>
                  {message.web_fallback.sources && message.web_fallback.sources.length > 0 && (
                    <div className="web-fallback-sources">
                      <h4>白名单公开参考来源（非本地核准编号）</h4>
                      <ul>
                        {message.web_fallback.sources.map((src, sIdx) => (
                          <li key={src.url}>
                            <a href={src.url} target="_blank" rel="noreferrer">
                              <span className="web-source-tag">外部参考 {String.fromCharCode(65 + sIdx)}</span>
                              <span className="web-source-info">
                                <strong>{src.title}</strong>
                                <small>{src.domain}</small>
                              </span>
                              <span className="web-source-link-hint">打开外链 ↗</span>
                            </a>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <div className="web-fallback-foot">
                    <span>仅限权威白名单域名：{(message.web_fallback.allowed_domains ?? model?.web_fallback_domains ?? []).join('、') || '官方标准白名单'}</span>
                    <span>本缺口已同步记入后台「知识库维护 → 待补书单」</span>
                  </div>
                </section>
              )}
              </>
            )}
          </article>)}
          <div ref={end} />
        </section>}
        <div className="composer-shell">
          <form className="composer" onSubmit={event => {event.preventDefault(); void ask(draft)}}>
            <textarea ref={questionBox} rows={1} value={draft} maxLength={2000} onChange={event => setDraft(event.target.value)} aria-label="问题" placeholder={messages.length ? '继续提问…' : '例如，食醋的总酸含量有什么要求？'} onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {event.preventDefault(); void ask(draft)}
            }} />
            <div className="date-control">
              {editingDate || queryDate ? <>
                <input autoFocus type="date" aria-label="查阅日期" value={queryDate} disabled={busy} onChange={event => setQueryDate(event.target.value)} />
                <button type="button" disabled={busy} onClick={() => {setQueryDate(''); setEditingDate(false)}}>{queryDate ? '恢复今日' : '取消'}</button>
              </> : <button type="button" title="选择查阅日期，按当时有效的标准查询" disabled={busy} onClick={() => setEditingDate(true)}>
                <ChatIcon name="date"/>按今日标准<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="m2 4 4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.4"/></svg>
              </button>}
            </div>
            <button className="send-button" type="submit" aria-label={busy ? '回答中' : '发送问题'} title={busy ? '回答中' : '发送问题'} disabled={busy || !draft.trim()}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                {busy ? <path d="M5 12h.01M12 12h.01M19 12h.01" strokeWidth="3" /> : <path d="M12 19V5m-6 6 6-6 6 6" />}
              </svg>
            </button>
          </form>
        </div>
        {!messages.length && <div className="question-starters" role="group" aria-label="示例问题">
          {questionStarters.map(([icon, label, question]) => <button key={icon}
            title={question} disabled={busy || (!!draft.trim() && !questionStarters.some(([, , sample]) => sample === draft))} onClick={() => {
              setDraft(question)
              questionBox.current?.focus()
            }}>
            <ChatIcon name={icon}/>{label}
          </button>)}
        </div>}
        {(warningFeed.items.length > 0 || !messages.length) && <section className="event-list" aria-label="近期风险预警">
          {!messages.length && <div className="event-heading">
            <h2><ChatIcon name="monitor"/>近期风险预警</h2>
            {eventPages > 1 && <button onClick={() => setEventPage(p => (p + 1) % eventPages)}><ChatIcon name="processing"/>换一批</button>}
            <button popoverTarget="recent-warnings">查看更多预警<ChatIcon name="next"/></button>
          </div>}
          {!warningFeed.items.length && <p>{warningFeed.loaded ? '暂无近期预警' : '正在加载预警…'}</p>}
          {warningFeed.items.slice(eventOffset, eventOffset + (messages.length ? 1 : 3)).map(item => {
            const advisory = resolveWarningTier(item) === 'advisory'
            const title = [item.payload.region, item.payload.food].filter(Boolean).join(' · ') || item.title
            const risk = advisory ? resolveAdvisoryReason(item) : item.payload.factor || item.payload.impact
            return <article className="event-row" key={item.id}>
              <button className="event-detail" onClick={() => void openWarningAlertDetail(item)} title={'查看详情 · ' + title}>
                <span className={advisory ? 'event-symbol advisory' : 'event-symbol'} role="img" aria-label={advisory ? '黄色参考提醒' : '红色正式预警'}><ChatIcon name={advisory ? 'bell' : 'risk'}/></span>
                <span className="event-caption"><strong>{item.payload.food || title}</strong>
                  {item.payload.region && item.payload.food && <span className="event-place" title={item.payload.region}>{item.payload.region}</span>}
                  <small>{advisory ? '待核实 · ' : ''}{risk}</small>
                </span>
              </button>
              <time title={formatWarningTime(item.published_at)}>{formatWarningTime(item.published_at).slice(5,10)}</time>
              <button className="event-ask" disabled={busy} onClick={() => askAboutItem(item)}>
                <ChatIcon name="discuss"/>
                {advisory ? '围绕此线索提问' : '围绕此事件提问'}
              </button>
            </article>
          })}
        </section>}
        </div>
      </div> : page === 'help' ? <Help role={user.role}/> : page === 'models' ? <ModelManagement /> : page === 'audit' ? <AuditLog /> : page === 'users' ? <UserManagement self={user.id}/> : page === 'tasks' ? <section className="library kb-workspace">
        <div className="kb-heading">
          <div><h1>导入任务</h1><p>查看文件解析和索引进度，核对异常片段或重试失败任务。</p></div>
          <div className="kb-tools"><span className="sync-note">每 2 秒更新</span>{uploadControl}</div>
        </div>
        <div className="stat-grid">{Object.entries(statuses).map(([key,label]) =>
          <button key={key} aria-pressed={taskStatus === key} onClick={() => setTaskStatus(taskStatus === key ? '' : key)}>
            <Stat icon={statusIcons[key]} label={label} count={sources.filter(s => s.parse_status === key).length}/>
          </button>)}
        </div>
        <div className="kb-panel" ref={taskPage.top}>
          <div className="library-toolbar">
            <div className="library-list-heading"><h2>任务记录</h2><span>{visibleTasks.length} 个文件</span></div>
            <div className="library-filters">
              <select className="library-category" aria-label="筛选任务状态" value={taskStatus} onChange={e => setTaskStatus(e.target.value)}><option value="">全部状态</option>{Object.entries(statuses).map(([key,label]) => <option key={key} value={key}>{label}</option>)}</select>
              <div className="library-search"><ChatIcon name="search"/><input aria-label="搜索任务文件名" placeholder="搜索文件名" value={taskQuery} onChange={e => setTaskQuery(e.target.value)}/>
              {taskQuery && <button aria-label="清空搜索" onClick={() => setTaskQuery('')}>×</button>}</div>
            </div>
          </div>
          <table className="kb-table task-table">
          <thead><tr><th>文件名称</th><th>导入时间</th><th>文档 / 切片</th><th>任务状态</th><th>操作</th></tr></thead>
          <tbody>{visibleTasks.slice(taskPage.start, taskPage.end).map(source => <tr key={source.id}>
          <td><div className="file-cell"><ChatIcon name="file"/><div><strong>{source.filename}</strong>
            <OriginDetails source_type={source.source_type} />
            {source.parse_error && <p className="task-error">{source.parse_error}</p>}
            {source.review_chunks > 0 && <p className="task-error">{source.review_chunks} 个片段待核对，已排除出问答检索。</p>}
          </div></div></td>
          <td data-label="导入时间">{new Date(source.created_at).toLocaleString('zh-CN',{hour12:false})}</td>
          <td data-label="文档 / 切片">{source.documents} 份 · {source.chunks.toLocaleString()} 条</td>
          <td data-label="任务状态"><span className={'state-mark ' + source.parse_status}>{statuses[source.parse_status] ?? source.parse_status}</span></td>
          <td><div className="actions">
            {canMaintain && source.review_chunks > 0 && <button type="button" className="review-button" onClick={() => setReviewTarget({kind: 'source', id: source.id, title: source.filename, onlyReview: true})}>核对片段（{source.review_chunks}）</button>}
            <a href={apiUrl('/sources/')+source.id+'/file'}>原文件</a>
            {(source.parse_status === 'failed' || canReparse(source)) && <button onClick={() => void changeSource('/sources/'+source.id+'/retry',{method:'POST'})}>
              {source.parse_status === 'failed' ? '重试导入' : '重新解析'}
            </button>}
          </div></td>
        </tr>)}</tbody></table>
        {!visibleTasks.length && <div className="library-empty">暂无匹配的导入任务</div>}
        {taskPage.controls}
        </div>
        {visibleFailures.length > 0 && (!taskStatus || taskStatus === 'failed') && <div className="kb-panel upload-failures">
          <h2>上传失败与待确认记录</h2>
          {visibleFailures.map(attempt => <article className="source" key={attempt.id ?? attempt.upload_request_id}>
            <div><strong>{attempt.target}</strong><p>{new Date(attempt.created_at).toLocaleString()} · {attempt.status_code === null ? '上传结果待确认' : '上传请求失败 · HTTP ' + attempt.status_code}</p>
              <p className="task-error">{attempt.upload_detail}</p><small>请求编号 {attempt.upload_request_id}</small>
            </div>
          </article>)}
        </div>}
      </section> : <section className="library kb-workspace">
        <div className="kb-heading">
          <div><h1>知识库维护</h1><p>支持文字版 PDF、DOCX、XLSX 和 UTF-8 CSV。单个文件最多 25 MB，上传时自动检查旧版。</p></div>
          {managing && <div className="kb-tools">
              <button type="button" aria-expanded={batchImportOpen} onClick={() => setBatchImportOpen(v => !v)}>{batchImportOpen ? '收起批量导入' : '批量导入'}</button>
              {uploadControl}
              {!seed && <button type="button" onClick={() => void changeSource('/sources/seed', {method: 'POST'})}>导入首批资料</button>}
          </div>}
        </div>
        {managing && batchImportOpen && <section className="kb-panel batch-panel" aria-label="高级批量采集导入">
          <h2>导入批量采集数据包</h2>
          <p>适用于离线采集脚本生成的 UTF-8 CSV 分卷与 manifest.json 清单。</p>
          <CollectionImport onImported={refreshAllLibrary} />
        </section>}
        {managing && health && <>
          <div className="stat-grid" aria-label="知识库健康体检摘要">
            <div><Stat icon="books" label="入库文档" count={health.total_documents}/></div>
            {(['A','B','C'] as const).map(grade =>
              <button key={grade} aria-pressed={libraryView === 'documents' && gradeFilter === grade}
                title={'筛选' + gradeLabels[grade] + '，再次点击取消筛选'} onClick={() => toggleHealthGradeFilter(grade)}>
                <Stat icon={grade === 'A' ? 'ok' : grade === 'B' ? 'pending' : 'failed'} label={gradeLabels[grade]} count={health.by_grade[grade]}/>
              </button>)}
          </div>
          <div className="grade-notes">
            <span>基准日期 {health.as_of}　·　{health.total_review_chunks} 条切片待核对</span>
            <button type="button" aria-expanded={healthHelpOpen} onClick={() => setHealthHelpOpen(v => !v)}>
              {healthHelpOpen ? '收起分级说明' : '分级说明'}
            </button>
          </div>
          {healthHelpOpen && <div className="kb-health-legend" role="note">
            <span><strong>A级（信息完整）</strong>：发布/实施日期与效力状态完整、无异常切片，可直接作为问答依据。</span>
            <span><strong>B级（元数据待补）</strong>：缺少日期、日期顺序异常或状态为“页面未明示”，选择 B 级可查看缺失项，点击「补全元数据」在线补全。</span>
            <span><strong>C级（片段待核）</strong>：包含表格或扫描解析异常的隔离切片，核对放行前不会参与问答检索。</span>
          </div>}
        </>}
        <div className="kb-panel catalog-panel" ref={catalogPage.top}>
        <div className="actions library-view-tabs" aria-label="知识库视图">
          <button type="button" className={libraryView === 'documents' ? 'primary' : undefined} aria-pressed={libraryView === 'documents'} onClick={() => switchLibraryView('documents')}>
            知识目录
          </button>
          <button type="button" className={libraryView === 'files' ? 'primary' : undefined} aria-pressed={libraryView === 'files'} onClick={() => switchLibraryView('files')}>
            原始文件包
          </button>
          <button type="button" className={libraryView === 'gaps' ? 'primary' : undefined} aria-pressed={libraryView === 'gaps'} onClick={() => switchLibraryView('gaps')}>
            待补书单{gapsData.counts.open > 0 ? ` · ${gapsData.counts.open}` : ''}
          </button>
        </div>
        {libraryView !== 'gaps' ? <>
          <div className="library-toolbar">
            <div className="library-list-heading">
              <h2>{libraryView === 'files' ? '文件与版本' : '文档列表'}</h2>
              <span aria-live="polite">{libraryView === 'files' ? `${filteredSources.length} 个文件包` : `${filteredDocuments.length} 份文档`}</span>
            </div>
            <div className="library-filters">
              <select className="library-category" aria-label="按分类筛选资料" value={categoryFilter} onChange={e => setCategoryFilter(e.target.value)}><option value="">全部分类</option>{(libraryView === 'files' ? categories : catalogCategories).map(c => <option key={c} value={c}>{c}</option>)}</select>
              {libraryView === 'documents' && <select className="library-category" aria-label="按效力状态筛选" value={statusFilter} onChange={e => setStatusFilter(e.target.value)}><option value="">全部状态</option>{documentStatuses.map(s => <option key={s} value={s}>{s}</option>)}</select>}
              <button type="button" className={onlyReviewFilter ? 'review-filter-toggle selected' : 'review-filter-toggle'} aria-pressed={onlyReviewFilter} onClick={() => setOnlyReviewFilter(v => !v)}>
                {onlyReviewFilter ? '✓ ' : ''}仅看待核对{libraryView === 'documents' && totalReviewDocs > 0 ? `（${totalReviewDocs}）` : ''}
              </button>
              <div className="library-search">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/></svg>
                <input aria-label={libraryView === 'files' ? '按文件名搜索原始文件包' : '按文号、名称、分类或缺失元数据搜索'} placeholder={libraryView === 'files' ? '搜索文件包名' : '搜索文号、名称、分类或适用范围'} value={filter} onChange={e => setFilter(e.target.value)}/>
                {filter && <button type="button" aria-label="清空筛选" title="清空筛选" onClick={() => setFilter('')}>×</button>}
              </div>
            </div>
          </div>
          {libraryView === 'files' && (
            <p className="view-helper-note">一个文件包可包含多份文档。如需编辑单篇文档的元数据，请前往「知识目录」。</p>
          )}
          {(gradeFilter || onlyReviewFilter) && (
            <div className="active-filter-banner" role="status">
              <span>
                当前已启用筛选：
                {gradeFilter && <strong>{gradeLabels[gradeFilter]}</strong>}
                {gradeFilter && onlyReviewFilter && ' + '}
                {onlyReviewFilter && <strong>仅看待核对项</strong>}
                （匹配 {libraryView === 'files' ? `${filteredSources.length} 个文件包` : `${filteredDocuments.length} 份文档`}）
              </span>
              <button type="button" className="quiet-button" onClick={() => {setGradeFilter(''); setOnlyReviewFilter(false)}}>清除筛选</button>
            </div>
          )}
        </> : <div className="library-toolbar">
          <div className="library-list-heading">
            <h2>待补书单（高频缺口）</h2>
            <span aria-live="polite">{filteredGaps.length} 条记录</span>
          </div>
          <div className="library-filters">
            <select className="library-category" aria-label="按缺口状态筛选" value={gapStatusFilter} onChange={e => setGapStatusFilter(e.target.value as '' | KbGapStatus)}>
              <option value="">全部状态（{gapsData.counts.total}）</option>
              <option value="open">待补齐（{gapsData.counts.open}）</option>
              <option value="resolved">已补齐（{gapsData.counts.resolved}）</option>
              <option value="ignored">已忽略（{gapsData.counts.ignored}）</option>
            </select>
            <div className="library-search">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/></svg>
              <input aria-label="搜索待补书单" placeholder="搜索标准号、食品主题或典型提问" value={gapFilter} onChange={e => setGapFilter(e.target.value)} />
              {gapFilter && <button type="button" aria-label="清空待补书单筛选" title="清空筛选" onClick={() => setGapFilter('')}>×</button>}
            </div>
            <button type="button" onClick={() => void refreshGaps().catch(showError)}>刷新</button>
          </div>
        </div>}
        {detail && <ResourceModal label="资料详情与版本" onClose={() => setDetailId(undefined)}><section className="resource-panel" aria-label="资料详情">
          <div className="resource-panel-head"><div><span className="eyebrow">资料详情 / 版本记录</span><h2>{detail.filename}</h2></div><button className="quiet-button" onClick={() => setDetailId(undefined)}>关闭详情</button></div>
          <div className="resource-panel-body">
            <div className="resource-badges"><span>{detail.category}</span><span data-state={detail.publication}>{{draft:'草稿',published:'已发布',disabled:'已停用'}[detail.publication]}</span><span>{statuses[detail.parse_status]}</span></div>
            <dl className="resource-facts"><div><dt>创建时间</dt><dd>{new Date(detail.created_at).toLocaleString()}</dd></div><div><dt>内容规模</dt><dd>{detail.documents} 份文档 <span> / </span> {detail.chunks} 条切片</dd></div></dl>
            <h3>资料说明</h3><p className="resource-description">{detail.description || '暂无说明'}</p>
            <h3>版本关联</h3><div className="version-links">
              {detail.replaces_id ? <button onClick={() => setDetailId(detail.replaces_id!)}><small>← 上一版本</small><strong>{sources.find(s => s.id === detail.replaces_id)?.filename ?? '原版本'}</strong></button> : <div className="version-empty">这是最早的版本</div>}
              {sources.filter(s => s.replaces_id === detail.id).map(s => <button key={s.id} onClick={() => setDetailId(s.id)}><small>下一版本 →</small><strong>{s.filename}</strong></button>)}
              {!sources.some(s => s.replaces_id === detail.id) && <div className="version-empty">暂无后续版本</div>}
            </div><p className="resource-hint">新版本发布前，旧版本保持原状态；发布新版后自动停用旧版。</p>
          </div>
        </section></ResourceModal>}
        {managing && editing && <ResourceModal label="编辑与发布" onClose={() => setEditing(undefined)}><form className="resource-panel" onSubmit={async e => {e.preventDefault(); const saved = await changeSource('/sources/'+editing.id, json('PATCH', {category:editing.category,description:editing.description,publication:editing.publication})); if (saved) setEditing(undefined)}}>
          <div className="resource-panel-head"><div><span className="eyebrow">资料维护</span><h2>编辑与发布</h2><p>{editing.filename}</p></div><button type="button" className="quiet-button" onClick={() => setEditing(undefined)}>取消</button></div>
          <div className="resource-panel-body resource-form">
            {error && <div className="alert full-width" role="alert">{error}</div>}
            <label>资料分类<select value={editing.category} onChange={e => setEditing({...editing,category:e.target.value})}>{categories.map(c => <option key={c}>{c}</option>)}</select><small>按文件的主要内容选择分类。</small></label>
            <label>发布状态<select value={editing.publication} onChange={e => setEditing({...editing,publication:e.target.value})}><option value="draft">草稿</option><option value="published" disabled={editing.parse_status !== 'ok'}>已发布</option><option value="disabled">已停用</option></select><small>{editing.parse_status !== 'ok' ? '解析成功后才能发布。' : '已发布的资料参与问答；草稿和停用资料不参与。'}</small></label>
            <label className="full-width">资料说明<textarea rows={4} placeholder="填写适用范围、资料用途或需要注意的内容…" value={editing.description} onChange={e => setEditing({...editing,description:e.target.value})} maxLength={2000}/><small>{editing.description.length} / 2000</small></label>
          </div><div className="resource-panel-footer"><span>保存后立即生效</span><div className="actions"><button type="button" onClick={() => setEditing(undefined)}>取消</button><button className="primary">保存修改</button></div></div>
        </form></ResourceModal>}
        {libraryView === 'documents' && <>
          {filteredDocuments.length === 0 && <div className="library-empty">
            <strong>{gradeFilter === 'C' && health?.by_grade.C === 0 ? '当前没有 C 级待核对文档' : '未找到匹配的文档'}</strong>
            <p>{gradeFilter === 'C' && health?.by_grade.C === 0 ? '全部已入库文档均无待核对切片。可点击下方按钮查看全部文档或切换至 B 级查看待补元数据文档。' : '可调整健康分级、分类、状态或清空筛选条件后重试。'}</p>
            {(filter || categoryFilter || statusFilter || gradeFilter || onlyReviewFilter) && <button type="button" onClick={() => {setFilter(''); setCategoryFilter(''); setStatusFilter(''); setGradeFilter(''); setOnlyReviewFilter(false)}}>清空全部筛选</button>}
          </div>}
          {filteredDocuments.length > 0 && <table className="kb-table document-table">
          <thead><tr><th>文档名称与编号</th><th>分类</th><th>效力与发布状态</th><th>资料分级</th><th>操作</th></tr></thead>
          <tbody>{filteredDocuments.slice(catalogPage.start, catalogPage.end).map(item => <tr key={item.id}>
            <td>
              <strong>{item.title}</strong>
              {item.standard_no && !item.title.includes(item.standard_no) && <small>{item.standard_no}</small>}
              {item.health_issues && item.health_issues.length > 0 && (
                <p className={'doc-health-issue grade-' + (item.health_grade || 'B').toLowerCase()}>
                  <strong>{item.health_grade === 'C' ? '待核对问题：' : '缺失/待补元数据：'}</strong>
                  {item.health_issues.join('；')}
                </p>
              )}
              <details className="doc-info"><summary>文档信息与来源</summary>
              <p className="doc-meta-line">
                {[
                  item.standard_no && `文号：${item.standard_no}`,
                  item.version_label && item.version_label !== item.standard_no && `版本：${item.version_label}`,
                  item.category && item.category !== item.category_group && `细分类：${item.category}`,
                  item.publish_date && `发布：${item.publish_date}`,
                  item.effective_date && `实施：${item.effective_date}`,
                  item.withdrawn_date && `废止：${item.withdrawn_date}`,
                ].filter(Boolean).join(' · ') || '暂无编号与日期明细'}
              </p>
              {item.scope_text && <p className="doc-scope-line">适用范围：{item.scope_text}</p>}
              <small>所属资料包 {item.filename}{typeof item.chunks === 'number' ? ` · ${item.chunks} 条切片` : ''}</small>
              <OriginDetails {...item} />
              </details>
              {item.data_issue && <p className="task-error">{item.data_issue}</p>}
              {item.review_chunks > 0 && <p className="task-error">{item.review_chunks} 个片段待核对{item.review_reasons?.length ? ` · ${item.review_reasons.join('；')}` : ''}</p>}
            </td>
            <td data-label="分类">{item.category_group}<small>{item.authority_level}</small></td>
            <td data-label="状态"><div className="resource-badges">
              <span data-doc-status={item.status_as_of ?? item.status} title={`来源状态：${item.status}`}>{item.status_as_of ?? item.status}</span>
              <span data-state={item.publication}>{publicationLabels[item.publication] ?? item.publication}</span>
            </div></td>
            <td data-label="资料分级">{item.health_grade ? <span className={'doc-grade-badge grade-' + item.health_grade.toLowerCase()}>{gradeLabels[item.health_grade]}</span> : '—'}</td>
            <td><div className="actions">
              {managing && item.review_chunks > 0 && <button type="button" className="review-button" onClick={() => setReviewTarget({kind: 'document', id: item.id, title: item.title, onlyReview: true})}>核对片段（{item.review_chunks}）</button>}
              {managing && <button type="button" className={item.health_grade === 'B' ? 'metadata-fix-button' : undefined} onClick={() => setEditingDoc(item)}>{item.health_grade === 'B' ? '补全元数据' : '编辑元数据'}</button>}
              {managing && item.review_chunks === 0 && <button type="button" onClick={() => setReviewTarget({kind: 'document', id: item.id, title: item.title, onlyReview: false})}>查看切片</button>}
              {item.file_uri && /^https?:\/\//i.test(item.file_uri) && <a href={item.file_uri} target="_blank" rel="noreferrer">查看来源</a>}
              <button type="button" onClick={() => {setDetailId(item.source_id); setEditing(undefined)}}>所属资料包</button>
            </div></td>
          </tr>)}</tbody></table>}
        </>}
        {libraryView === 'gaps' && <>
          <div className="gap-summary-bar" aria-label="待补书单汇总">
            <span className="health-pill grade-c">待补齐 {gapsData.counts.open}</span>
            <span className="health-pill grade-a">已补齐 {gapsData.counts.resolved}</span>
            <span className="health-pill grade-b">已忽略 {gapsData.counts.ignored}</span>
            <small>问答遇到本地未收录标准或依据不足时自动登记，方便按高频缺口定向补库。</small>
          </div>
          {filteredGaps.length === 0 ? (
            <div className="library-empty">
              <strong>{gapsData.counts.total === 0 ? '当前暂无待补书单记录' : '未找到匹配的缺口记录'}</strong>
              <p>{gapsData.counts.total === 0 ? '当用户提问命中本地未收录标准或缺乏可靠条款依据时，系统会自动将缺口沉淀至此。' : '可调整状态或关键词筛选后重试。'}</p>
              {(gapStatusFilter || gapFilter) && <button type="button" onClick={() => {setGapStatusFilter(''); setGapFilter('')}}>清空筛选</button>}
            </div>
          ) : (
            filteredGaps.slice(catalogPage.start, catalogPage.end).map(item => {
              const rowBusy = gapBusyId === item.id
              return <article className="source doc-card gap-card" key={item.id}>
                <div className="doc-card-main">
                  <div className="doc-card-heading">
                    <strong>{item.standard_no ? `${item.standard_no}${item.product_topic ? ` · ${item.product_topic}` : ''}` : (item.product_topic || '未标注标准号缺口')}</strong>
                    <div className="resource-badges">
                      <span className={`gap-status-badge status-${item.status}`}>{gapStatusLabels[item.status]}</span>
                      <span className="gap-hit-badge">命中 {item.hit_count} 次</span>
                      {item.web_fallback_used && <span className="gap-fallback-badge">已触发联网参考</span>}
                    </div>
                  </div>
                  <p className="doc-meta-line">典型提问：{item.sample_question}</p>
                  <small>首次登记 {new Date(item.first_seen_at).toLocaleString()} · 最近命中 {new Date(item.last_seen_at).toLocaleString()} · 归并键 {item.normalized_key}</small>
                </div>
                <div className="actions">
                  {item.status === 'open' ? <>
                    <button type="button" className="primary" disabled={rowBusy} onClick={() => void updateGapStatus(item, 'resolved')}>标记已补齐</button>
                    <button type="button" disabled={rowBusy} onClick={() => void updateGapStatus(item, 'ignored')}>忽略</button>
                  </> : (
                    <button type="button" disabled={rowBusy} onClick={() => void updateGapStatus(item, 'open')}>重新打开</button>
                  )}
                  {user.role === 'admin' && <button type="button" disabled={rowBusy} className="remove-item" onClick={() => void deleteGapItem(item)}>删除</button>}
                </div>
              </article>
            })
          )}
        </>}
        {libraryView === 'files' && sources.length === 0 && <p className="library-empty">暂未导入资料。</p>}
        {libraryView === 'files' && sources.length > 0 && filteredSources.length === 0 && <div className="library-empty"><strong>未找到匹配的文件</strong><p>试试其他文件名或分类，或清空筛选查看全部资料。</p><button onClick={() => {setFilter(''); setCategoryFilter(''); setOnlyReviewFilter(false)}}>清空筛选</button></div>}
        {libraryView === 'files' && filteredSources.slice(catalogPage.start, catalogPage.end).map(source => <article className="source" key={source.id}>
          <div>
            <strong>{source.filename}</strong>
            <p>{source.category} · {{draft:'草稿',published:'已发布',disabled:'已停用'}[source.publication]} · {source.description}</p>
            <p>{statuses[source.parse_status] ?? source.parse_status} · {source.documents} 份文档 · {source.chunks} 条切片</p>
            {source.collection_key && <small>采集资料集 {source.collection_key}</small>}
            {source.parse_error && <p className="task-error">{source.parse_error}</p>}
            {source.review_chunks > 0 && <p className="task-error">{source.review_chunks} 个片段待核对，已排除出问答检索。</p>}
          </div>
          <div className="actions">
            {managing && source.review_chunks > 0 && <button type="button" className="review-button" onClick={() => setReviewTarget({kind: 'source', id: source.id, title: source.filename, onlyReview: true})}>核对片段（{source.review_chunks}）</button>}
            <button onClick={() => {setDetailId(source.id); setEditing(undefined)}}>详情与版本</button>
            <a href={apiUrl('/sources/') + source.id + '/file'}>原文件</a>
            {managing && !['foodmate', 'managed_bundle', 'collection'].includes(source.source_type) && !sources.some(s => s.replaces_id === source.id) && <label className="file-button">上传新版本<input type="file" accept=".pdf,.docx,.xlsx,.csv" disabled={uploading} onChange={event => {void upload(Array.from(event.target.files ?? []), '/sources/'+source.id+'/replacement'); event.target.value = ''}}/></label>}
            {managing && <button onClick={() => {setEditing({...source}); setDetailId(undefined)}}>编辑与发布</button>}
            {managing && source.parse_status === 'failed' && <button onClick={() => void changeSource('/sources/' + source.id + '/retry', {method: 'POST'})}>重试</button>}
            {managing && <button className="remove-item" disabled={source.parse_status === 'processing'} onClick={() => {
              if (window.confirm('删除该文件及其检索索引？')) void changeSource('/sources/' + source.id, {method: 'DELETE'})
            }}>删除</button>}
          </div>
        </article>)}
        {catalogPage.controls}
        </div>
      </section>}
      </div>
    </main>
    {duplicatePrompt && <ResourceModal label="检测到疑似已有旧版资料" onClose={() => void resolveDuplicatePrompt('cancel')}>
      {(() => {
        const selectedCandidate = duplicatePrompt.candidates.find(item => duplicateCandidateKey(item) === duplicatePrompt.selectedKey) ?? duplicatePrompt.candidates[0]
        const canReplaceSelected = Boolean(selectedCandidate?.can_replace)
        return <section className="resource-panel duplicate-modal" aria-label="上传新版防呆提醒">
          <div className="resource-panel-head">
            <div>
              <span className="eyebrow">防呆版本提醒 · 避免新旧并存</span>
              <h2>检测到库中可能已存在旧版资料</h2>
              <p>待上传文件：{duplicatePrompt.file.name}</p>
            </div>
            <button type="button" className="quiet-button" disabled={uploading} onClick={() => void resolveDuplicatePrompt('cancel')}>取消 ×</button>
          </div>
          <div className="resource-panel-body">
            <div className="duplicate-warning-banner" role="alert">
              库中已存在《{selectedCandidate.title}》，直接上传会与旧版并存；是否改为上传为该资料的新版本（发布后自动停用旧版）？
            </div>
            <div className="duplicate-candidate-list" role="radiogroup" aria-label="匹配到的已有资料">
              {duplicatePrompt.candidates.map(candidate => {
                const candidateKey = duplicateCandidateKey(candidate)
                const checked = candidateKey === duplicateCandidateKey(selectedCandidate)
                return <label key={candidateKey} className={'duplicate-candidate-card' + (checked ? ' selected' : '')}>
                  <input
                    type="radio"
                    name="duplicate-target"
                    checked={checked}
                    onChange={() => setDuplicatePrompt(prev => prev ? {...prev, selectedKey: candidateKey} : prev)}
                  />
                  <div className="duplicate-candidate-info">
                    <strong>{candidate.title}</strong>
                    <small>
                      {[
                        candidate.standard_no && `标准号：${candidate.standard_no}`,
                        `原文件：${candidate.filename}`,
                        sourceChannels[candidate.source_type] ? `来源：${sourceChannels[candidate.source_type]}` : '',
                      ].filter(Boolean).join(' · ')}
                    </small>
                    <div className="resource-badges">
                      {candidate.match_reasons.map(reason => <span key={reason} className="duplicate-reason-tag">{reason}</span>)}
                      {candidate.can_replace
                        ? <span data-state="published">支持作为新版本替换</span>
                        : <span data-state="draft">{candidate.has_newer_version ? '已有更新版本，请在最新版本上替换' : '属于多文档资料包，不支持单文件替换'}</span>}
                    </div>
                  </div>
                </label>
              })}
            </div>
          </div>
          <div className="resource-panel-footer">
            <span>{canReplaceSelected ? '选择「作为新版本上传」将在新版发布后自动停用旧版' : '当前命中项属于资料包或已有后续版本，仅可独立上传或取消'}</span>
            <div className="actions">
              <button type="button" disabled={uploading} onClick={() => void resolveDuplicatePrompt('cancel')}>取消上传</button>
              <button type="button" disabled={uploading} onClick={() => void resolveDuplicatePrompt('independent')}>仍作为独立新文件上传</button>
              <button type="button" className="primary" disabled={uploading || !canReplaceSelected} onClick={() => void resolveDuplicatePrompt('replace')}>作为新版本上传</button>
            </div>
          </div>
        </section>
      })()}
    </ResourceModal>}
    {editingDoc && <ResourceModal label="编辑文档元数据" onClose={() => setEditingDoc(undefined)}>
      <DocumentMetadataModal
        doc={editingDoc}
        onClose={() => setEditingDoc(undefined)}
        onSaved={async updated => {
          setDocuments(prev => prev.map(item => item.id === updated.id ? updated : item))
          setEditingDoc(undefined)
          setNotice(`已保存《${updated.title}》的文档元数据。`)
          await refreshAllLibrary().catch(() => undefined)
        }}
      />
    </ResourceModal>}
    {reviewTarget && <ResourceModal label="核对与编辑知识切片" onClose={() => setReviewTarget(undefined)}>
      <ChunkReviewModal
        target={reviewTarget}
        onClose={() => setReviewTarget(undefined)}
        onChanged={async () => {
          await refreshAllLibrary().catch(() => undefined)
        }}
      />
    </ResourceModal>}
    {warningDetail && (() => {
      const detailTier = resolveWarningTier(warningDetail)
      const detailIsAdvisory = detailTier === 'advisory'
      const detailAdvisoryReason = resolveAdvisoryReason(warningDetail)
      return <ResourceModal label={detailIsAdvisory ? '黄色参考提醒详情' : '食品安全风险预警详情'} onClose={() => setWarningDetail(undefined)}>
      <section className="resource-panel warning-detail-modal">
        <div className="resource-panel-head">
          <div>
            <div className="resource-badges">
              {detailIsAdvisory ? (
                <>
                  <span className="warning-tier-badge advisory">黄色参考提醒</span>
                  <span className="warning-tier-unverified">参考提醒·待核实</span>
                </>
              ) : (
                <span className="warning-tier-badge formal">红色正式预警</span>
              )}
              {warningDetail.payload.seasoning && <span data-state="published">调味品相关</span>}
              <span>预警发布于 {formatWarningTime(warningDetail.published_at)}</span>
            </div>
            <h2>{[warningDetail.payload.region, warningDetail.payload.food].filter(Boolean).join(' · ')}</h2>
            {warningDetail.title && <p>相关新闻：{warningDetail.title}</p>}
          </div>
          <button type="button" className="quiet-button" onClick={() => setWarningDetail(undefined)}>关闭 ×</button>
        </div>
        <div className="resource-panel-body">
          {detailIsAdvisory && detailAdvisoryReason && (
            <div className="warning-advisory-banner" role="note" aria-label="黄色参考提醒风险影响提示">
              <strong>参考提醒·待核实 · 风险影响提示</strong>
              <p>{detailAdvisoryReason}</p>
            </div>
          )}
          <dl className="citation-details">
            {warningDetail.news_published_at && <div><dt>原文发布日期</dt><dd>{new Date(warningDetail.news_published_at).toLocaleDateString('zh-CN', {timeZone: 'Asia/Shanghai'})}</dd></div>}
            <div><dt>事件摘要</dt><dd>{warningDetail.payload.summary}</dd></div>
            {warningDetail.payload.evidenceType && <div><dt>分级依据</dt><dd>{warningDetail.payload.evidenceType} · {warningDetail.payload.decisionBasis}</dd></div>}
            {warningDetail.payload.eventDate && <div><dt>事件日期</dt><dd>{warningDetail.payload.eventDate}</dd></div>}
            {warningDetail.payload.productionDate && <div><dt>生产日期</dt><dd>{warningDetail.payload.productionDate}</dd></div>}
            <div><dt>涉及企业</dt><dd>{warningDetail.payload.company || (detailIsAdvisory ? '早期线索暂未明确（待核实）' : '原文未明确')}</dd></div>
            <div><dt>涉及批次 / 范围</dt><dd>{warningDetail.payload.batch || (detailIsAdvisory ? '尚无官方抽检批次（以原文线索范围为准）' : '以新闻描述的涉事产品为限')}</dd></div>
            <div><dt>风险因素</dt><dd>{warningDetail.payload.factor}</dd></div>
            {warningDetail.payload.risks && warningDetail.payload.risks.length > 0 && (
              <div>
                <dt>风险分类</dt>
                <dd>
                  {warningDetail.payload.risks.map((r, i) => (
                    <div key={i}><strong>{warningRiskLabels[r.category] || r.category}（{r.subtype}）</strong>：{r.note}</div>
                  ))}
                </dd>
              </div>
            )}
            <div><dt>可能影响</dt><dd>{warningDetail.payload.impact || '原文未明确'}</dd></div>
            <div><dt>关注事项</dt><dd>{warningDetail.payload.advice || (detailIsAdvisory ? '建议结合对应国标控制指标提前开展原料预防排查，并关注后续官方通报' : '关注后续监管通报及涉事产品信息')}</dd></div>
          </dl>
          <h3>原文证据摘录</h3>
          <div className="excerpt">{warningDetail.payload.evidence}</div>
          <h3>关联知识库法规与标准依据</h3>
          {warningDetail.payload.kbBasis && <p className="warning-kb-basis">{warningDetail.payload.kbBasis}</p>}
          {warningDetail.payload.kbReferences && warningDetail.payload.kbReferences.length > 0 ? (
            <div className="warning-kb-refs">
              {warningDetail.payload.kbReferences.map((ref, idx) => (
                <div className="warning-kb-ref-card" key={idx}>
                  <div className="warning-kb-ref-head">
                    <strong>{ref.standard_no && !ref.title.includes(ref.standard_no) ? `${ref.standard_no} ${ref.title}` : ref.title}</strong>
                    <span>{[ref.clause_no, ref.status].filter(Boolean).join(' · ')}</span>
                  </div>
                  <CollapsibleKbRefText content={ref.content} />
                </div>
              ))}
            </div>
          ) : (
            !warningDetail.payload.kbBasis && <p>未匹配到专项入库法规标准条款，当前仅依据新闻正文分析。</p>
          )}
          {warningDetail.sources && warningDetail.sources.length > 0 && (
            <>
              <h3>原文来源链接</h3>
              <div className="warning-modal-sources">
                {warningDetail.sources.map(src => (
                  <a key={src.url} href={src.url} target="_blank" rel="noreferrer">{src.title || src.url} ↗</a>
                ))}
              </div>
            </>
          )}
        </div>
        <div className="resource-panel-footer">
          <span>
            {detailIsAdvisory
              ? '尚未实锤 · 带入线索分析原料风险、对应国标与预防排查建议'
              : '一键带入事件背景查核标准限量与《食品安全法》处置依据'}
          </span>
          <div className="actions">
            <button type="button" onClick={() => setWarningDetail(undefined)}>关闭</button>
            <button
              type="button"
              className={'primary' + (detailIsAdvisory ? ' advisory-ask-primary' : '')}
              disabled={busy}
              onClick={() => askAboutItem(warningDetail)}
            >
              {detailIsAdvisory ? '围绕此线索向问答系统提问' : '围绕此事件向问答系统提问'}
            </button>
          </div>
        </div>
      </section>
    </ResourceModal>
    })()}
    {historyOpen && <ResourceModal label="搜索会话历史" onClose={() => setHistoryOpen(false)}><ChatHistory onClose={() => setHistoryOpen(false)} onOpen={id => {setHistoryOpen(false); void openChat(id)}}/></ResourceModal>}
    {recoveryOpen && <ResourceModal label="账号恢复码" onClose={()=>setRecoveryOpen(false)}><RecoveryForm close={()=>setRecoveryOpen(false)}/></ResourceModal>}
    {passwordOpen && <ResourceModal label="修改密码" onClose={() => setPasswordOpen(false)}><PasswordForm /></ResourceModal>}
    {citation && <aside className="evidence">
      <div className="evidence-top"><strong>引用来源</strong><button onClick={() => setCitation(undefined)} aria-label="关闭引用">×</button></div>
      <h2>{citation.title}</h2>
      <CitationDetails citation={citation} />
      {citation.data_issue && <p className="task-error">{citation.data_issue}</p>}
      <div className="excerpt">{citation.content}</div>
      <div className="evidence-actions">
        {citation.file_uri && /^https?:\/\//i.test(citation.file_uri)
          ? <a className="evidence-action-link" href={citation.file_uri} target="_blank" rel="noreferrer">打开来源网页（外部链接）↗</a>
          : <a className="evidence-action-link" href={apiUrl('/sources/') + citation.source_id + '/file'}>下载原文件 ↓</a>}
        {citation.document_id && (
          <button type="button" className="evidence-clauses-btn" onClick={() => setClausesDocId(citation.document_id!)}>
            查看本文件全部入库条款
          </button>
        )}
      </div>
    </aside>}
    {clausesDocId && <ResourceModal label="本文件全部入库条款" onClose={() => setClausesDocId(undefined)}>
      <DocumentClausesModal docId={clausesDocId} onClose={() => setClausesDocId(undefined)} />
    </ResourceModal>}
  </div>
}

function DocumentClausesModal({docId, onClose}: {docId: string; onClose: () => void}) {
  const [data, setData] = useState<PublishedDocumentClauses>()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [keyword, setKeyword] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    void api<PublishedDocumentClauses>(`/kb/documents/${docId}/clauses`)
      .then(value => {if (active) setData(value)})
      .catch(cause => {if (active) setError(cause instanceof Error ? cause.message : '加载入库条款失败。')})
      .finally(() => {if (active) setLoading(false)})
    return () => {active = false}
  }, [docId])

  const needle = keyword.trim().toLowerCase()
  const filteredClauses = (data?.clauses ?? []).filter(item =>
    !needle || [item.clause_no, item.heading_path, item.position, item.content].filter(Boolean).join(' ').toLowerCase().includes(needle)
  )

  return <section className="resource-panel chunk-review-panel" aria-label="站内查阅全部入库条款">
    <div className="resource-panel-head">
      <div>
        <span className="eyebrow">站内原文兜底查阅 · 已发布核准条款</span>
        <h2>{data?.document.title || '正在加载文档…'}</h2>
        {data?.document && (
          <p>
            {[
              data.document.standard_no && `文号：${data.document.standard_no}`,
              data.document.status && `状态：${data.document.status}`,
              data.document.publish_date && `发布：${data.document.publish_date}`,
              data.document.effective_date && `实施：${data.document.effective_date}`,
            ].filter(Boolean).join(' · ')}
          </p>
        )}
      </div>
      <button type="button" className="quiet-button" onClick={onClose}>关闭 ×</button>
    </div>
    <div className="resource-panel-body">
      {error && <div className="alert" role="alert">{error}</div>}
      {loading ? <p role="status">正在加载本文件全部入库条款…</p> : data ? (
        <>
          <div className="chunk-review-toolbar">
            <div className="library-search">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/></svg>
              <input aria-label="在本文件条款中检索" placeholder="在本文件条款中搜索关键词或条款号…" value={keyword} onChange={e => setKeyword(e.target.value)} />
              {keyword && <button type="button" aria-label="清空条款搜索" onClick={() => setKeyword('')}>×</button>}
            </div>
            <small>显示 {filteredClauses.length} / 共 {data.total} 条已发布切片</small>
          </div>
          {filteredClauses.length === 0 ? (
            <div className="library-empty"><strong>未找到匹配的条款</strong><p>可清空搜索词查看本文件全部入库内容。</p></div>
          ) : (
            <div className="clauses-reader-list">
              {filteredClauses.map(clause => (
                <article className="clause-reader-card" key={clause.id}>
                  <div className="clause-reader-head">
                    <strong>{[clause.heading_path, clause.clause_no, clause.position].filter(Boolean).join(' · ') || `片段 #${clause.seq}`}</strong>
                    <small>#{clause.seq}{clause.page_no ? ` · 第 ${clause.page_no} 页` : ''}</small>
                  </div>
                  <div className="clause-reader-content">{clause.content}</div>
                </article>
              ))}
            </div>
          )}
        </>
      ) : null}
    </div>
    <div className="resource-panel-footer">
      <span>
        {data?.document.file_uri && /^https?:\/\//i.test(data.document.file_uri)
          ? <a href={data.document.file_uri} target="_blank" rel="noreferrer">打开外部来源网页 ↗</a>
          : data?.document.source_id
          ? <a href={apiUrl('/sources/') + data.document.source_id + '/file'}>下载原文件 ↓</a>
          : '站内已发布条款只读预览'}
      </span>
      <button type="button" className="primary" onClick={onClose}>关闭</button>
    </div>
  </section>
}

function DocumentMetadataModal({doc, onClose, onSaved}: {doc: LibraryDocument; onClose: () => void; onSaved: (updated: LibraryDocument) => Promise<void> | void}) {
  const [title, setTitle] = useState(doc.title)
  const [standardNo, setStandardNo] = useState(doc.standard_no ?? '')
  const [authorityLevel, setAuthorityLevel] = useState(doc.authority_level ?? '')
  const [category, setCategory] = useState(doc.raw_category ?? doc.category ?? '')
  const [versionLabel, setVersionLabel] = useState(doc.version_label ?? '')
  const [status, setStatus] = useState(documentStatuses.includes(doc.status) ? doc.status : '页面未明示')
  const [publishDate, setPublishDate] = useState(doc.publish_date ?? '')
  const [effectiveDate, setEffectiveDate] = useState(doc.effective_date ?? '')
  const [withdrawnDate, setWithdrawnDate] = useState(doc.withdrawn_date ?? '')
  const [scopeText, setScopeText] = useState(doc.scope_text ?? '')
  const [fileUri, setFileUri] = useState(doc.file_uri ?? '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (saving) return
    if (!title.trim()) {
      setError('文档标题不能为空。')
      return
    }
    if (publishDate && effectiveDate && publishDate > effectiveDate) {
      setError('发布日期不能晚于实施日期。')
      return
    }
    if (publishDate && withdrawnDate && publishDate > withdrawnDate) {
      setError('废止日期不能早于发布日期。')
      return
    }
    if (effectiveDate && withdrawnDate && effectiveDate > withdrawnDate) {
      setError('废止日期不能早于实施日期。')
      return
    }
    const cleanedFileUri = fileUri.trim()
    if (cleanedFileUri) {
      try {
        const parsed = new URL(cleanedFileUri)
        if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) {
          setError('来源网页链接须为有效的 http:// 或 https:// 地址，且不能包含账号密码。')
          return
        }
      } catch {
        setError('来源网页链接格式无效，请输入完整的 http:// 或 https:// 网址。')
        return
      }
    }
    setSaving(true)
    setError('')
    try {
      const updated = await api<LibraryDocument>('/documents/' + doc.id, json('PATCH', {
        title: title.trim(),
        standard_no: standardNo.trim() || null,
        authority_level: authorityLevel || null,
        category: category.trim() || null,
        version_label: versionLabel.trim() || null,
        status,
        publish_date: publishDate || null,
        effective_date: effectiveDate || null,
        withdrawn_date: withdrawnDate || null,
        scope_text: scopeText.trim() || null,
        file_uri: cleanedFileUri || null,
      }))
      await onSaved(updated)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存元数据失败。')
    } finally {
      setSaving(false)
    }
  }

  return <form className="resource-panel" onSubmit={e => void submit(e)}>
    <div className="resource-panel-head">
      <div>
        <span className="eyebrow">单篇知识文档维护</span>
        <h2>编辑文档元数据</h2>
        <p>所属资料包：{doc.filename}</p>
      </div>
      <button type="button" className="quiet-button" disabled={saving} onClick={onClose}>关闭 ×</button>
    </div>
    <div className="resource-panel-body resource-form">
      {error && <div className="alert full-width" role="alert">{error}</div>}
      <label className="full-width">文档标题
        <input aria-label="文档标题" required maxLength={500} value={title} disabled={saving} onChange={e => setTitle(e.target.value)} />
      </label>
      <label>文号 / 标准编号
        <input aria-label="文号或标准编号" maxLength={200} placeholder="如 GB 2719-2018、主席令第二十一号" value={standardNo} disabled={saving} onChange={e => setStandardNo(e.target.value)} />
      </label>
      <label>版本标识
        <input aria-label="版本标识" maxLength={200} placeholder="如 2025年修订版" value={versionLabel} disabled={saving} onChange={e => setVersionLabel(e.target.value)} />
      </label>
      <label>效力层级
        <select aria-label="效力层级" value={authorityLevel} disabled={saving} onChange={e => setAuthorityLevel(e.target.value)}>
          <option value="">未指定</option>
          {authorityLevels.map(level => <option key={level} value={level}>{level}</option>)}
        </select>
      </label>
      <label>业务分类
        <input aria-label="业务分类" list="kb-doc-categories" maxLength={200} placeholder="如 国家标准/酱油、通用基础、调味品技术文章" value={category} disabled={saving} onChange={e => setCategory(e.target.value)} />
        <datalist id="kb-doc-categories">
          {catalogCategories.map(item => <option key={item} value={item} />)}
        </datalist>
      </label>
      <label>效力状态
        <select aria-label="效力状态" value={status} disabled={saving} onChange={e => setStatus(e.target.value)}>
          {documentStatuses.map(item => <option key={item} value={item}>{item}</option>)}
        </select>
      </label>
      <label>发布日期
        <input aria-label="发布日期" type="date" value={publishDate} disabled={saving} onChange={e => setPublishDate(e.target.value)} />
      </label>
      <label>实施日期
        <input aria-label="实施日期" type="date" value={effectiveDate} disabled={saving} onChange={e => setEffectiveDate(e.target.value)} />
      </label>
      <label>废止日期
        <input aria-label="废止日期" type="date" value={withdrawnDate} disabled={saving} onChange={e => setWithdrawnDate(e.target.value)} />
      </label>
      <label className="full-width">来源网页链接（可选，留空清除外链）
        <input aria-label="来源网页链接" type="url" maxLength={2000} placeholder="https://down.foodmate.net/standard/sort/3/53161.html" value={fileUri} disabled={saving} onChange={e => setFileUri(e.target.value)} />
        <small>仅支持 http:// 或 https:// 公开链接，禁止包含账号密码；若原外部网站失效可在此在线修正。</small>
      </label>
      <label className="full-width">适用范围 / 内容摘要
        <textarea aria-label="适用范围" rows={4} maxLength={5000} placeholder="填写法规或标准的适用产品类别、地域范围或文献核心摘要…" value={scopeText} disabled={saving} onChange={e => setScopeText(e.target.value)} />
      </label>
    </div>
    <div className="resource-panel-footer">
      <span>保存后将写入审计日志，问答时效判断立即按新元数据生效</span>
      <div className="actions">
        <button type="button" disabled={saving} onClick={onClose}>取消</button>
        <button className="primary" disabled={saving}>{saving ? '正在保存…' : '保存元数据'}</button>
      </div>
    </div>
  </form>
}

function ChunkReviewModal({target, onClose, onChanged}: {target: ChunkReviewTarget; onClose: () => void; onChanged: () => Promise<void>}) {
  const [onlyReview, setOnlyReview] = useState(target.onlyReview)
  const [chunks, setChunks] = useState<KnowledgeChunk[]>([])
  const [drafts, setDrafts] = useState<Record<string, {content: string; heading_path: string; clause_no: string}>>({})
  const [loading, setLoading] = useState(true)
  const [savingId, setSavingId] = useState<string>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function load(only: boolean, clearedId?: string) {
    setLoading(true)
    setError('')
    try {
      const url = target.kind === 'source'
        ? `/sources/${target.id}/review-chunks?include_all=${!only}`
        : `/documents/${target.id}/chunks?only_review=${only}`
      const rows = await api<KnowledgeChunk[]>(url)
      setChunks(rows)
      setDrafts(previous => {
        const next = {...previous}
        if (clearedId) delete next[clearedId]
        for (const row of rows) {
          if (!next[row.id]) {
            next[row.id] = {
              content: row.content,
              heading_path: row.heading_path ?? '',
              clause_no: row.clause_no ?? '',
            }
          }
        }
        return next
      })
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '加载知识切片失败。')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load(onlyReview)
  }, [target.kind, target.id, onlyReview])

  function updateDraft(id: string, patch: Partial<{content: string; heading_path: string; clause_no: string}>) {
    setDrafts(prev => ({
      ...prev,
      [id]: {...(prev[id] ?? {content: '', heading_path: '', clause_no: ''}), ...patch},
    }))
  }

  async function saveChunk(chunk: KnowledgeChunk, approve: boolean) {
    const draft = drafts[chunk.id]
    if (!draft || !draft.content.trim()) {
      setError('片段正文不能为空。')
      return
    }
    setSavingId(chunk.id)
    setError('')
    setNotice('')
    try {
      await api('/chunks/' + chunk.id, json('PATCH', {
        content: draft.content,
        heading_path: draft.heading_path,
        clause_no: draft.clause_no,
        approve,
      }))
      setNotice(approve ? `已确认修正并放行「${chunk.position}」，关键词索引与语义向量已实时更新。` : `已保存「${chunk.position}」的修改草稿。`)
      await load(onlyReview, chunk.id)
      await onChanged()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '保存切片失败。')
    } finally {
      setSavingId(undefined)
    }
  }

  return <section className="resource-panel chunk-review-panel" aria-label="知识切片核对与编辑">
    <div className="resource-panel-head">
      <div>
        <span className="eyebrow">{target.kind === 'source' ? '按资料包核对切片' : '按单篇文档核对切片'}</span>
        <h2>{target.title}</h2>
        <p>{onlyReview ? '当前展示待核对的隔离片段，确认修正并放行后将立即加入问答检索。' : '当前展示全部知识切片，可在线校对正文与章节位置。'}</p>
      </div>
      <button type="button" className="quiet-button" disabled={!!savingId} onClick={onClose}>关闭 ×</button>
    </div>
    <div className="resource-panel-body">
      <div className="chunk-review-toolbar">
        <div className="actions">
          <button type="button" className={onlyReview ? 'primary' : undefined} aria-pressed={onlyReview} disabled={loading || !!savingId} onClick={() => setOnlyReview(true)}>仅看待核对</button>
          <button type="button" className={!onlyReview ? 'primary' : undefined} aria-pressed={!onlyReview} disabled={loading || !!savingId} onClick={() => setOnlyReview(false)}>查看全部切片</button>
        </div>
        <small>共 {chunks.length} 条{onlyReview ? '待核对' : ''}切片</small>
      </div>
      {error && <div className="alert" role="alert">{error}</div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {loading ? <p role="status">正在加载切片…</p> : chunks.length === 0 ? (
        <div className="library-empty">
          <strong>{onlyReview ? '当前已无待核对片段' : '暂无切片记录'}</strong>
          <p>{onlyReview ? '全部异常片段均已确认放行并参与问答检索，可切换「查看全部切片」核查正文。' : '该文档尚未生成可用切片。'}</p>
        </div>
      ) : (
        <div className="chunk-review-list">
          {chunks.map(chunk => {
            const draft = drafts[chunk.id] ?? {content: chunk.content, heading_path: chunk.heading_path ?? '', clause_no: chunk.clause_no ?? ''}
            const busy = savingId === chunk.id
            return <article className={'chunk-card' + (chunk.review_reason ? ' needs-review' : '')} key={chunk.id}>
              <div className="chunk-card-head">
                <div>
                  <strong>{[chunk.standard_no, chunk.document_title].filter(Boolean).join(' · ')}</strong>
                  <small>序号 #{chunk.seq} · 位置：{chunk.position}{chunk.page_no ? ` · 第 ${chunk.page_no} 页` : ''}</small>
                </div>
                <div className="resource-badges">
                  {chunk.review_reason
                    ? <span data-chunk-state="review">待核对隔离中</span>
                    : <span data-state="published">{chunk.reviewed_by ? `已核对放行（${chunk.reviewed_by}）` : '片段未隔离'}</span>}
                </div>
              </div>
              {chunk.review_reason && <div className="chunk-review-alert">原待核对原因：{chunk.review_reason}</div>}
              <div className="resource-form chunk-edit-grid">
                <label>章节路径
                  <input aria-label={`章节路径 ${chunk.position}`} value={draft.heading_path} disabled={busy} onChange={e => updateDraft(chunk.id, {heading_path: e.target.value})} placeholder="如 3.3 理化指标 / 表2" />
                </label>
                <label>条款号
                  <input aria-label={`条款号 ${chunk.position}`} value={draft.clause_no} disabled={busy} onChange={e => updateDraft(chunk.id, {clause_no: e.target.value})} placeholder="如 第三条（可选）" />
                </label>
                <label className="full-width">切片正文
                  <textarea aria-label={`切片正文 ${chunk.position}`} rows={5} value={draft.content} disabled={busy} onChange={e => updateDraft(chunk.id, {content: e.target.value})} />
                </label>
              </div>
              <div className="chunk-card-actions">
                {chunk.review_reason && <button type="button" disabled={busy || !draft.content.trim()} onClick={() => void saveChunk(chunk, false)}>仅保存草稿</button>}
                <button type="button" className="primary" disabled={busy || !draft.content.trim()} onClick={() => void saveChunk(chunk, true)}>
                  {busy ? '正在重算索引…' : chunk.review_reason ? '确认修正并放行' : '保存切片修改'}
                </button>
              </div>
            </article>
          })}
        </div>
      )}
    </div>
    <div className="resource-panel-footer">
      <span>放行后自动重算 BGE 语义向量与全文关键词索引</span>
      <button type="button" onClick={onClose}>完成关闭</button>
    </div>
  </section>
}

function ChatHistory({onOpen,onClose}: {onOpen:(id:string)=>void;onClose:()=>void}) {
  const [q,setQ] = useState('')
  const [page,setPage] = useState(1)
  const [rows,setRows] = useState<Chat[]>([])
  const [loading,setLoading] = useState(true)
  const [error,setError] = useState('')
  useEffect(() => {let active=true; setLoading(true); const timer=setTimeout(() => {void api<Chat[]>('/chats?q='+encodeURIComponent(q)+'&page='+page+'&size=20').then(data => {if(active){setRows(data);setError('')}}).catch(e => {if(active) setError(e.message)}).finally(() => {if(active) setLoading(false)})},250); return () => {active=false;clearTimeout(timer)}},[q,page])
  const group = (value?:string) => {const date=value ? new Date(value) : new Date(0);const today=new Date();const yesterday=new Date();yesterday.setDate(today.getDate()-1);return date.toDateString()===today.toDateString() ? '今天' : date.toDateString()===yesterday.toDateString() ? '昨天' : '更早'}
  return <section className="resource-panel"><div className="resource-panel-head"><div><span className="eyebrow">个人会话</span><h2>搜索历史</h2></div><button type="button" className="quiet-button" onClick={onClose} aria-label="关闭会话搜索">关闭 ×</button></div><div className="resource-panel-body"><div className="library-search"><input autoFocus aria-label="搜索会话标题" placeholder="搜索会话标题" value={q} maxLength={200} onChange={e => {setQ(e.target.value);setPage(1)}}/></div>{error && <p role="alert">{error}</p>}{loading ? <p role="status">正在加载…</p> : rows.map((chat,index) => <div key={chat.id}>{(index===0 || group(rows[index-1].updated_at)!==group(chat.updated_at)) && <h3>{group(chat.updated_at)}</h3>}<button className="dashboard-list-item" onClick={() => onOpen(chat.id)}><span><strong>{chat.title}</strong><small>{chat.updated_at ? new Date(chat.updated_at).toLocaleString() : ''}</small></span><span>→</span></button></div>)}{!loading && !error && !rows.length && <p className="library-empty">暂无匹配会话</p>}</div><div className="resource-panel-footer"><span>第 {page} 页</span><div className="actions"><button disabled={page===1 || loading} onClick={() => setPage(page-1)}>上一页</button><button disabled={rows.length<20 || loading} onClick={() => setPage(page+1)}>下一页</button></div></div></section>
}

type AuditEntry = {id: number;created_at:string;username:string;action:string;target:string;status_code:number}
function AuditLog() {
  const [page,setPage] = useState(1)
  const [result,setResult] = useState('all')
  const [data,setData] = useState<{items:AuditEntry[];total:number}>({items:[],total:0})
  const [error,setError] = useState('')
  const [loading,setLoading] = useState(false)
  const [refresh,setRefresh] = useState(0)
  useEffect(() => {let active=true; setLoading(true); setError(''); void api<{items:AuditEntry[];total:number}>('/audit?page='+page+'&result='+result).then(value => {if(active) setData(value)}).catch(e => {if(active) setError(e.message)}).finally(() => {if(active) setLoading(false)}); return () => {active=false}},[page,result,refresh])
  return <section className="library"><h1>操作日志</h1><p>追踪资料维护与账号管理操作，按时间倒序显示。</p><div className="library-toolbar"><select className="library-category" aria-label="操作结果" value={result} onChange={e => {setResult(e.target.value);setPage(1)}}><option value="all">全部结果</option><option value="success">成功</option><option value="failure">失败</option></select><button disabled={loading} onClick={() => setRefresh(refresh+1)}>刷新日志</button></div>{error && <p role="alert">{error}</p>}
    {loading ? <p role="status">正在加载…</p> : <><div className="audit-table"><table><thead><tr><th>时间</th><th>操作人</th><th>操作</th><th>对象</th><th>结果</th></tr></thead><tbody>{data.items.map(row => <tr key={row.id}><td>{new Date(row.created_at).toLocaleString()}</td><td>{row.username}</td><td>{row.action}</td><td>{row.target}</td><td><span className={row.status_code<400 ? 'audit-success' : 'audit-failure'}>{row.status_code<400 ? '成功' : '失败'} · {row.status_code}</span></td></tr>)}</tbody></table></div>{!data.items.length && <p className="library-empty">暂无操作记录</p>}</>}
    <div className="library-toolbar"><small>共 {data.total} 条 · 第 {page} 页</small><div className="actions"><button disabled={page===1 || loading} onClick={() => setPage(page-1)}>上一页</button><button disabled={page*30>=data.total || loading} onClick={() => setPage(page+1)}>下一页</button></div></div></section>
}

function RecoveryCard({code, close}: {code:string;close:()=>void}) {
  const [message,setMessage] = useState('')
  async function copy() {
    try {await navigator.clipboard.writeText(code);setMessage('已复制，请保存在安全的位置。')}
    catch {setMessage('请长按或选中恢复码手动复制。')}
  }
  function download() {
    const url = URL.createObjectURL(new Blob([code],{type:'text/plain'}))
    const link = document.createElement('a')
    link.href=url
    link.download='食品安全助手-恢复码.txt'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  return <div className="login-card recovery-card">
    <h2>保存你的恢复码</h2>
    <p>忘记密码时，可凭账号和恢复码设置新密码。恢复码仅显示这一次，请妥善保管，不要分享给他人。</p>
    <code>{code}</code>
    <div><button type="button" onClick={copy}>复制恢复码</button><button type="button" onClick={download}>下载保存</button></div>
    {message && <small role="status">{message}</small>}
    <button className="primary" onClick={close}>已保存，继续</button>
  </div>
}

function RecoveryForm({close}: {close:()=>void}) {
  const [code,setCode]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  if(code) return <RecoveryCard code={code} close={close}/>
  return <form className="login-card" onSubmit={async e=>{
    e.preventDefault()
    const data=new FormData(e.currentTarget)
    setBusy(true)
    try {setCode((await api<{code:string}>('/auth/backup-code',json('POST',{current_password:data.get('current_password')}))).code)}
    catch(ex){setError((ex as Error).message)} finally {setBusy(false)}
  }}>
    <h2>账号恢复码</h2><p>验证当前密码后可生成新恢复码。生成后，旧恢复码立即失效。</p>
    <label>当前密码<input type="password" required maxLength={128} name="current_password" autoComplete="current-password"/></label>
    {error && <p role="alert">{error}</p>}
    <button className="primary" disabled={busy}>生成新恢复码</button>
    <button type="button" disabled={busy} onClick={close}>取消</button>
  </form>
}

function PasswordForm() {
  const [error, setError] = useState('')
  return <form className="resource-panel" onSubmit={async e => {
    e.preventDefault(); const data = new FormData(e.currentTarget)
    if (data.get('password') !== data.get('confirm')) {setError('两次新密码不一致。'); return}
    try {await api('/auth/password',json('POST',{current_password:data.get('current_password'),password:data.get('password')})); location.reload()} catch(e) {setError((e as Error).message)}
  }}><div className="resource-panel-head"><h2>修改密码</h2></div><div className="resource-panel-body resource-form"><label className="full-width">当前密码<input name="current_password" type="password" required maxLength={128} autoComplete="current-password"/></label><label className="full-width">新密码<input name="password" type="password" required minLength={10} maxLength={128} autoComplete="new-password"/></label><label className="full-width">确认新密码<input name="confirm" type="password" required minLength={10} maxLength={128} autoComplete="new-password"/></label>{error && <p role="alert" className="full-width">{error}</p>}<small className="full-width">至少10位，保存后需要重新登录。按 Esc 可关闭。</small></div><div className="resource-panel-footer"><button className="primary">保存并重新登录</button></div></form>
}

type ModelSettings = {
  model: {name: string; baseUrl: string; configured: boolean}
  prompt: {content: string; version?: number; id?: number}
}

function ModelManagement() {
  return <section className="library">
    <h1>模型管理</h1>
    <p>集中查看问答与预警的模型连接，分别维护业务提示词。共享连接由服务器配置，API 密钥不会显示在页面上。</p>
    <ModelPanel title="标准问答" path="/admin/model" testPath="/admin/model/test" minLength={1}/>
    <ModelPanel title="风险预警" path="/warning/admin/config" testPath="/warning/admin/model/test" minLength={100}/>
  </section>
}

function ModelPanel({title, path, testPath, minLength}: {title: string; path: string; testPath: string; minLength: number}) {
  const [settings, setSettings] = useState<ModelSettings>()
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState<'load' | 'save' | 'test' | undefined>('load')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  async function run(action: 'load' | 'save' | 'test') {
    setPending(action)
    setMessage('')
    setError('')
    try {
      if (action === 'test') {
        await api(testPath, {method: 'POST'})
        setMessage('已保存的配置测试通过。')
      } else {
        if (action === 'save') await api(path, json('PUT', {prompt: draft.trim()}))
        const saved = await api<ModelSettings>(path)
        setSettings(saved)
        setDraft(saved.prompt.content)
        if (action === 'save') setMessage('提示词已保存，后续请求将使用新版。')
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setPending(undefined)
    }
  }
  useEffect(() => {void run('load')}, [path])

  return <form className="resource-panel" aria-busy={!!pending} onSubmit={e => {e.preventDefault(); void run('save')}}>
    <div className="resource-panel-head"><h2>{title}</h2>
      {settings && <span>{settings.model.configured ? '密钥已配置' : '密钥未配置'}</span>}
    </div>
    <div className="resource-panel-body resource-form">
      {error && <p className="alert full-width" role="alert">{error}</p>}
      {message && <p className="notice full-width" role="status">{message}</p>}
      {settings ? <>
        <div><small>模型名称</small><div>{settings.model.name}</div></div>
        <div><small>接口地址</small><div className="model-endpoint">{settings.model.baseUrl || '服务内置地址'}</div></div>
        <label className="full-width">系统提示词 · 版本 {settings.prompt.version ?? settings.prompt.id}
          <textarea rows={12} required minLength={minLength} maxLength={30000} value={draft} disabled={!!pending} onChange={e => setDraft(e.target.value)}/>
        </label>
      </> : pending ? <p role="status">正在读取配置…</p> : <button type="button" onClick={() => void run('load')}>重新加载</button>}
    </div>
    {settings && <div className="resource-panel-footer">
      <button type="button" disabled={!!pending || !settings.model.configured} onClick={() => void run('test')}>{pending === 'test' ? '正在测试…' : '测试已保存配置'}</button>
      <button className="primary" disabled={!!pending || draft.trim() === settings.prompt.content || draft.trim().length < minLength}>{pending === 'save' ? '正在保存…' : '保存提示词'}</button>
    </div>}
  </form>
}

function UserManagement({self}:{self:string}) {
  const [resetMode,setResetMode]=useState(false)
  const [saving,setSaving]=useState(false)
  const [notice,setNotice]=useState('')
  function edit(u:User, reset:boolean) {
    setError('');setNotice('');setResetMode(reset);setAccount(u)
  }
  const [users, setUsers] = useState<User[]>([])
  const [account, setAccount] = useState<User>()
  const [error, setError] = useState('')
  const refresh = () => api<User[]>('/users').then(setUsers).catch(e => setError(String(e.message)))
  useEffect(() => {void refresh()}, [])
  return <section className="library"><h1>用户管理</h1><p>创建人员账号并分配职责。停用账号将立即撤销其登录会话。</p>
    {error && <p role="alert">{error}</p>}
    <form className="account-form" onSubmit={async e => {
      e.preventDefault(); const form = e.currentTarget; const data = new FormData(form)
      try {await api('/users', json('POST', Object.fromEntries(data))); form.reset(); setError(''); await refresh()} catch(e) {setError((e as Error).message)}
    }}><input name="username" placeholder="账号" required maxLength={64}/><input name="password" type="password" placeholder="初始密码（至少10位）" required minLength={10} maxLength={128}/><select name="role" aria-label="角色">{Object.entries(roles).map(([key,value]) => <option key={key} value={key}>{value}</option>)}</select><button className="primary">创建账号</button></form>
    {notice && <p role="status">{notice}</p>}
    {account && <ResourceModal label={resetMode?'重置密码':'调整角色'} onClose={() => !saving && setAccount(undefined)}>
      <form className="resource-panel" onSubmit={async e=>{
        e.preventDefault()
        const data=new FormData(e.currentTarget)
        if(resetMode && data.get('password')!==data.get('confirm')) return setError('两次输入的新密码不一致。')
        setSaving(true)
        try {
          await api('/users/'+account.id,json('PATCH',resetMode?{password:data.get('password')}:{role:data.get('role')}))
          setNotice(account.username+(resetMode?' 的密码已重置，请通知本人重新登录并生成新恢复码。':' 的角色已更新。'))
          setAccount(undefined);setError('');await refresh()
        } catch(ex){setError((ex as Error).message)} finally {setSaving(false)}
      }}>
        <div className="resource-panel-head"><h2>{resetMode?'重置密码':'调整角色'} · {account.username}</h2><button type="button" disabled={saving} onClick={()=>setAccount(undefined)}>取消</button></div>
        <div className="resource-panel-body resource-form">
          {resetMode ? <>
            <label className="full-width">新密码<input required name="password" type="password" placeholder="至少 10 个字符" minLength={10} maxLength={128} autoComplete="new-password"/></label>
            <label className="full-width">确认新密码<input required name="confirm" type="password" maxLength={128} autoComplete="new-password"/></label>
          </> : <label className="full-width">角色<select name="role" aria-label="调整角色选项" defaultValue={account.role}>{Object.entries(roles).map(([key,value]) => <option key={key} value={key}>{value}</option>)}</select></label>}
          <small className="full-width">保存后，该账号的所有设备将退出登录，原恢复码将失效。</small>
          {error && <p role="alert" className="full-width">{error}</p>}
        </div>
        <div className="resource-panel-footer"><button disabled={saving} className="primary">{resetMode?'确认重置密码':'保存角色'}</button></div>
      </form>
    </ResourceModal>}
    {users.map(u => <article className="source" key={u.id}>
      <div><strong>{u.username}</strong><p>{roles[u.role]} · {u.active ? '正常' : '已停用'}</p></div>
      {u.id===self ? <small>本人账号，请在右上角菜单修改密码</small> : <div className="actions">
        <button className="primary" onClick={()=>edit(u,true)}>重置密码</button>
        <button onClick={()=>edit(u,false)}>调整角色</button>
        <button onClick={async () => {try {await api('/users/'+u.id+'/active', {method:'PATCH'}); await refresh(); setError('');setNotice('')} catch(e) {setError((e as Error).message)}}}>{u.active ? '停用' : '启用'}</button>
      </div>}
    </article>)}
  </section>
}

function Entry() {
  const [backup,setBackup] = useState('')
  const [resetting, setResetting] = useState(false)
  const [registering, setRegistering] = useState(false)
  const [user, setUser] = useState<User>()
  const [setup, setSetup] = useState(false)
  const [allowSelfRegister, setAllowSelfRegister] = useState(true)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {void (async () => {
    try {const state = await api<{setup_required:boolean; allow_self_register?:boolean}>('/auth/state'); setSetup(state.setup_required); setAllowSelfRegister(state.allow_self_register !== false)
      if (!state.setup_required) {const response = await fetch(apiUrl('/auth/me')); if (response.ok) setUser(await response.json()); else if (response.status !== 401) throw new Error('无法获取登录状态')}
    } catch(e) {setError((e as Error).message)} finally {setLoading(false)}
  })()}, [])
  if (loading) return <div className="login">正在加载…</div>
  if (backup) return <div className="login"><RecoveryCard code={backup} close={()=>setBackup('')}/></div>
  if (user) return <App user={user}/>
  const creating = setup || registering || resetting
  return <div className="login"><form key={resetting ? 'reset' : setup ? 'setup' : registering ? 'register' : 'login'} className="login-card" aria-busy={submitting} onSubmit={async e => {
    e.preventDefault()
    if (submitting) return
    const fields = new FormData(e.currentTarget)
    const value = {username: String(fields.get('username')).trim(), password: String(fields.get('password'))}
    if (!value.username) return setError('请输入账号。')
    if ((registering || resetting) && value.password !== fields.get('confirm')) return setError('两次输入的密码不一致。')
    setError('')
    setSubmitting(true)
    try {
      if (setup) {
        await api('/auth/setup', json('POST', value))
        setSetup(false)
      } else if (resetting || registering) {
        const result=await api<{code:string}>(resetting ? '/auth/recover' : '/auth/register',
          json('POST',resetting ? {...value,code:fields.get('code')} : value))
        setBackup(result.code)
        setResetting(false)
        setRegistering(false)
      }
      await api('/auth/login', json('POST', value))
      setUser(await api<User>('/auth/me'))
    } catch (e) {
      setError((e as Error).message)
      const state = await api<{setup_required: boolean; allow_self_register?: boolean}>('/auth/state').catch(() => undefined)
      if (state) {setSetup(state.setup_required); setAllowSelfRegister(state.allow_self_register !== false)}
    } finally {
      setSubmitting(false)
    }
  }}>
    <img src={logo} width="48" alt=""/>
    <h1>{resetting ? '找回密码' : registering ? '创建员工账号' : systemName}</h1>
    <p>{resetting ? '请使用一次性恢复码重置密码。没有恢复码？请联系管理员。' : setup ? '首次使用，请创建系统管理员账号。' : registering ? '注册后请保存一次性恢复码，以便找回密码。' : '登录后可查看风险预警、使用知识库问答。'}</p>
    <label>账号<input name="username" required maxLength={64} autoComplete="username" disabled={submitting}/></label>
    {resetting && <label>恢复码<input required name="code" type="password" maxLength={128} autoComplete="off" placeholder="请输入保存的恢复码（含短横线）" disabled={submitting}/></label>}
    <label>{resetting ? '新密码' : '密码'}<input name="password" type="password" required minLength={10} maxLength={128} placeholder={creating ? '至少 10 个字符' : undefined} autoComplete={creating ? 'new-password' : 'current-password'} disabled={submitting}/></label>
    {(resetting || registering) && <label>确认密码<input name="confirm" type="password" required maxLength={128} autoComplete="new-password" disabled={submitting}/></label>}
    {error && <p role="alert">{error}</p>}
    <button className="primary" disabled={submitting}>{submitting ? '正在处理…' : resetting ? '重置密码并登录' : setup ? '创建管理员并登录' : registering ? '注册并登录' : '登录'}</button>
    {!setup && <div className="login-switch">
      {creating ? <button type="button" disabled={submitting} onClick={() => {setError('');setResetting(false);setRegistering(false)}}>返回登录</button> :
        <>{allowSelfRegister && <><button type="button" disabled={submitting} onClick={() => {setError('');setRegistering(true)}}>创建员工账号</button>
        <span aria-hidden="true"> · </span></>}<button type="button" disabled={submitting} onClick={() => {setError('');setResetting(true)}}>忘记密码？</button></>}
    </div>}
  </form></div>
}
createRoot(document.getElementById('root')!).render(<Entry />)

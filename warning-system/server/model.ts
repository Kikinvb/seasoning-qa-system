import { checkObject, objectRules } from './evidence.js';
import { z } from 'zod';
export const kbReferenceSchema = z.object({
  title: z.string().trim().min(1).max(300),
  standard_no: z.string().max(120).nullable().optional(),
  clause_no: z.string().max(120).nullable().optional(),
  status: z.string().max(80).nullable().optional(),
  authority_level: z.string().max(80).nullable().optional(),
  content: z.string().trim().min(1).max(1200),
});
export type KbReference = z.infer<typeof kbReferenceSchema>;
export type AlertTier = 'formal' | 'advisory';
const alertSchema = z
  .object({
    alertTier: z.enum(['formal', 'advisory']).default('formal'),
    advisoryReason: z.string().trim().max(1500).default(''),
    evidenceType: z.enum(['抽检','召回','退运','查处','灾害','投诉','曝光']),
    decisionBasis: z.string().trim().min(4).max(500),
    eventDate: z.string().trim().max(60).default(''),
    productionDate: z.string().trim().max(60).default(''),
    food: z.string().trim().min(1).max(200),
    region: z.string().max(200),
    company: z.string().max(500),
    batch: z.string().max(500),
    factor: z.string().trim().min(1).max(1000),
    impact: z.string().max(1500),
    advice: z.string().max(1500),
    evidence: z.string().trim().min(4).max(3000),
    seasoning: z.boolean(),
    kbBasis: z.string().max(1500).optional(),
    kbReferences: z.array(kbReferenceSchema).max(5).optional(),
    risks: z.array(z.object({
      category: z.enum(['biological', 'chemical', 'physical', 'other']),
      subtype: z.string().trim().min(1).max(200),
      note: z.string().trim().min(1).max(1000),
    }).strict()).min(1).max(12),
  })
  .strict();
const analysisSchema = z
  .object({
    shouldWarn: z.boolean(),
    summary: z.string().trim().min(1).max(3000),
    alerts: z.array(z.unknown()).max(50),
  })
  .strict();
export type AlertPayload = z.infer<typeof alertSchema> & { summary: string };
// A report can cover many products. Keep the report-wide summary out of individual alerts.
export function eventSummary(alert: Pick<AlertPayload, 'region' | 'food' | 'batch' | 'factor' | 'alertTier'> & { productionDate?: string }) {
  const subject = [alert.region, alert.food].filter(Boolean).join(' ');
  const scope = alert.batch ? `（批次或范围：${alert.batch}）` : alert.productionDate ? `（生产日期：${alert.productionDate}）` : '';
  const prefix = alert.alertTier === 'advisory' ? '待核实线索：' : '';
  const fact = alert.factor?.trim() || '具体风险未明确';
  return `${prefix}${subject}${scope}：${fact}${/[。！？.!?]$/.test(fact) ? '' : '。'}`;
}
export function validateAnalysis(input: unknown, body: string) {
  const result = analysisSchema.parse(input);
  if (result.shouldWarn !== (result.alerts.length > 0)) throw new Error('预警判定与对象列表不一致');
  const alerts: z.infer<typeof alertSchema>[] = [];
  const rejected: string[] = [];
  for (const [index, raw] of result.alerts.entries()) {
    try {
      alerts.push(checkObject(alertSchema.parse(raw), body));
    } catch (e) {
      const message = e instanceof z.ZodError
        ? '格式错误 ' + e.issues.map(i => i.path.join('.')).join('、')
        : e instanceof Error ? e.message : '证据校验失败';
      rejected.push('第' + (index + 1) + '项 ' + message);
    }
  }
  if (rejected.length && !alerts.length) throw Error(rejected.join('；'));
  return { ...result, alerts, rejected };
}
const KB_PROMPT_ADDENDUM = `

【关联知识库法规与标准参考规则（当输入含 kbReferences 时遵守）】
若用户输入JSON中包含非空数组 kbReferences，它们是主系统已发布的现行有效食品安全法律法规与标准条款摘录。
当 shouldWarn=true 时，请在每个 alerts 对象中额外填写可选字符串字段 "kbBasis"：
1. 仅可引用 kbReferences 中与该涉事食品、原辅料或风险事实直接匹配的真实法规/标准名称、标准号及条款要求；当 alertTier="formal" 时简要说明合规判定依据，当 alertTier="advisory" 时简要提示对应原料/品类可重点关注的国标控制指标供提前预防排查。
2. 若 kbReferences 中没有任何条款与该涉事食品或风险直接相关，则将 "kbBasis" 填为 "未匹配到专项入库标准条款，仅依据新闻正文分析"。
3. 严禁编造或引用 kbReferences 与新闻正文以外未提供的任何外部标准号、法规名或限值！同时 evidence、region、company、batch 仍必须严格逐字取自 news 新闻正文，禁止从 kbReferences 中截取作为新闻证据。`;

export const modelName = () => process.env.MODEL_NAME || 'deepseek-flash';
export async function requestAnalysis(
  prompt: string,
  body: string,
  fetcher: typeof fetch = fetch,
  kbReferences: KbReference[] = [],
  metadata?: { title: string; publishedAt: string | null },
) {
  if (!process.env.MODEL_API_KEY) throw new Error('未配置 MODEL_API_KEY，请在服务端 .env 中设置');
  const base =
    process.env.MODEL_BASE_URL ||
    'https://api.deepseek.com';
  const systemContent = prompt + objectRules + (kbReferences.length ? KB_PROMPT_ADDENDUM : '');
  const userPayload = { ...metadata, news: body, ...(kbReferences.length ? { kbReferences } : {}) };
  const response = await fetcher(`${base.replace(/\/$/, '')}/chat/completions`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${process.env.MODEL_API_KEY}`,
    },
    body: JSON.stringify({
      model: modelName(),
      messages: [
        { role: 'system', content: systemContent },
        { role: 'user', content: JSON.stringify(userPayload) },
      ],
      temperature: 0.1,
    }),
    signal: AbortSignal.timeout(90000),
  });
  if (!response.ok) throw new Error(`模型接口返回 HTTP ${response.status}`);
  const data: any = await response.json();
  const content = data.choices?.[0]?.message?.content;
  if (typeof content !== 'string') throw new Error('模型接口没有返回文本结果');
  return JSON.parse(content.replace(/^```(?:json)?\s*/, '').replace(/\s*```$/, '')) as unknown;
}

export async function callModel(...args: Parameters<typeof requestAnalysis>) {
  return validateAnalysis(await requestAnalysis(...args), args[1]);
}

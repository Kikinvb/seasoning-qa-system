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
    alerts: z.array(alertSchema).max(50),
  })
  .strict();
export type AlertPayload = z.infer<typeof alertSchema> & { summary: string };
export function validateAnalysis(input: unknown, body: string) {
  const result = analysisSchema.parse(input);
  if (result.shouldWarn !== (result.alerts.length > 0)) throw new Error('预警判定与对象列表不一致');
  const normalized = body.replace(/\s+/g, '');
  for (const a of result.alerts) {
    const tier: AlertTier = a.alertTier;
    const normEvidence = a.evidence.replace(/\s+/g, '');
    const normFood = a.food.replace(/\s+/g, '');
    if (!normalized.includes(normEvidence))
      throw new Error('预警证据无法与原文及食品名称匹配');
    if (tier === 'formal') {
      if (!normEvidence.includes(normFood))
        throw new Error('预警证据无法与原文及食品名称匹配');
    } else {
      const coreFood = normFood.replace(/[（(][^）)]*[）)]/g, '');
      if (
        !normEvidence.includes(normFood) &&
        !normalized.includes(normFood) &&
        (!coreFood || !normalized.includes(coreFood))
      )
        throw new Error('黄色参考提醒的食品或原料名称缺少原文支持');
      const compactReason = a.advisoryReason.replace(/[\s，。、；：！？,.;:!?（）()""'']/g, '');
      if (compactReason.length < 8)
        throw new Error('黄色参考提醒缺少有效的风险影响提示（advisoryReason）');
    }
    for (const [name, field] of Object.entries({
      region: a.region,
      company: a.company,
      batch: a.batch,
    }))
      if (field && !normalized.includes(field.replace(/\s+/g, '')))
        throw new Error(`字段 ${name} 缺少原文支持，结果需核查`);
  }
  return result;
}
const KB_PROMPT_ADDENDUM = `

【关联知识库法规与标准参考规则（当输入含 kbReferences 时遵守）】
若用户输入JSON中包含非空数组 kbReferences，它们是主系统已发布的现行有效食品安全法律法规与标准条款摘录。
当 shouldWarn=true 时，请在每个 alerts 对象中额外填写可选字符串字段 "kbBasis"：
1. 仅可引用 kbReferences 中与该涉事食品、原辅料或风险事实直接匹配的真实法规/标准名称、标准号及条款要求；当 alertTier="formal" 时简要说明合规判定依据，当 alertTier="advisory" 时简要提示对应原料/品类可重点关注的国标控制指标供提前预防排查。
2. 若 kbReferences 中没有任何条款与该涉事食品或风险直接相关，则将 "kbBasis" 填为 "未匹配到专项入库标准条款，仅依据新闻正文分析"。
3. 严禁编造或引用 kbReferences 与新闻正文以外未提供的任何外部标准号、法规名或限值！同时 evidence、region、company、batch 仍必须严格逐字取自 news 新闻正文，禁止从 kbReferences 中截取作为新闻证据。`;

export const modelName = () => process.env.MODEL_NAME || 'deepseek-v4.1-flash-1017';
export async function callModel(
  prompt: string,
  body: string,
  fetcher: typeof fetch = fetch,
  kbReferences: KbReference[] = [],
) {
  if (!process.env.MODEL_API_KEY) throw new Error('未配置 MODEL_API_KEY，请在服务端 .env 中设置');
  const base =
    process.env.MODEL_BASE_URL ||
    'https://ws-8mjq4t0bsufiaamq.cn-beijing.maas.aliyuncs.com/compatible-mode/v1';
  const systemContent = kbReferences.length ? prompt + KB_PROMPT_ADDENDUM : prompt;
  const userPayload = kbReferences.length ? { news: body, kbReferences } : { news: body };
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
  return validateAnalysis(
    JSON.parse(content.replace(/^```(?:json)?\s*/, '').replace(/\s*```$/, '')),
    body,
  );
}

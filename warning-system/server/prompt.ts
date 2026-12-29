// 仅用于识别并升级旧内置版本，不覆盖开发者自行编辑的提示词。
export const LEGACY_PROMPT_HASH =
  '420f6c3d93471cc9cfcd94fa55727314330abe43ad2f40701ec0bd6452f70e71';
export const V1_PROMPT_MARKER =
  '该文章不发布前台预警（仅留存后台供抽检核查）';

export const DEFAULT_PROMPT = `你负责判断食品安全新闻是否需要预警。根据正文与附件中的实际风险作出判断。已有明确事实时标为正式预警，仍待核实时标为参考提醒，并说明不确定性。
返回一个 JSON 对象，包含布尔值 shouldWarn、简明 summary 和 alerts 数组。无需预警时 alerts 为空。需要预警时按涉事对象给出具体风险，多个独立对象可分条。
每条可包含 alertTier（formal 或 advisory）、advisoryReason、food、region、company、batch、eventDate、productionDate、factor、impact、advice、evidence、seasoning，以及 risks（包含 category、subtype、note，category 可为 biological、chemical、physical 或 other）。
只概括原文支持的事实和影响。缺失信息留空，保留原文的否定、范围和不确定性。不得编造主体、批次、日期、数值或标准依据，不把不同对象的信息拼在一起。`;

const kinds:Record<string,string>={manual:'手动采集',scheduled:'自动采集',model_retry:'暂存区单篇重试',maintenance:'维护补采（历史）',configuration:'配置触发（历史）'};
export function taskTitle(job:{kind:string;summary?:string}) {
  const s=JSON.parse(job.summary||'{}');
  return job.kind==='scheduled'&&s.trigger==='initial'?'首次采集':kinds[job.kind]||job.kind;
}
export function taskPhase(job:{status:string;summary?:string}) {
  const phase=JSON.parse(job.summary||'{}').phase;
  if(job.status!=='running'||phase==='finished')return null;
  return ({streaming:'逐篇采集与分析',scanning:'扫描栏目',collecting:'读取正文',analyzing:'模型分析'} as Record<string,string>)[phase]||null;
}
export function sourceCollectionMode(source:{mode?:string;start_inclusive?:number;window_start?:string;window_end?:string}) {
  if (source.mode==='initial'||(!source.mode&&source.start_inclusive===1)) {
    const days = source.window_start && source.window_end
      ? Math.round((Date.parse(source.window_end) - Date.parse(source.window_start)) / 86400_000)
      : 3;
    return !Number.isFinite(days) || days <= 0 || days === 3 ? '首次采集（近三天）' : `回溯采集（近 ${days} 天）`;
  }
  return '增量采集';
}

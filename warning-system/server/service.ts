import { randomUUID } from 'node:crypto';
import { all, one, run, transaction, now, type DB } from './db.js';
import { DEFAULT_PROMPT, V1_PROMPT_MARKER } from './prompt.js';
import { requestAnalysis } from './model.js';
import { DEFAULT_SOURCES, fetchHtml } from './crawler.js';
import { SOURCE_DEFINITIONS, sourceFactorCategory } from './source-registry.js';
import { createTask, executeTask, taskProgress, automaticDue, refreshSchedule, saveCrawlState, crawlState, configuredInitialDays, type TaskOverrides } from './collection.js';
import { pipelineSchema, pause } from './pipeline.js';
export function setSetting(db:DB,key:string,value:unknown){run(db,'INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',key,JSON.stringify(value));}
export const config=(db:DB)=>JSON.parse(one(db,"SELECT value FROM settings WHERE key='crawler'")!.value);
export const sleep=pause;
// Called inside a write transaction. Preserve alert sequence numbers and configuration.
function clearWarningRecords(db: DB) {
  for (const table of [
    'reads', 'notifications', 'task_items', 'task_pages', 'job_sources', 'reanalysis_queue',
    'pipeline_urls', 'pipeline_items', 'source_states', 'alerts', 'analyses', 'sources', 'news', 'jobs',
  ]) run(db, `DELETE FROM ${table}`);
  const generation = JSON.parse(one(db, "SELECT value FROM settings WHERE key='feedGeneration'")?.value || '0');
  setSetting(db, 'feedGeneration', generation + 1);
}

export function initializationBlocked(db: DB, worker: Worker) {
  return worker.busy || !!one(db, "SELECT name FROM locks WHERE name='worker' AND expires_at>?", now())
    || !!one(db, "SELECT id FROM jobs WHERE status='running' LIMIT 1");
}

export function initializeWarningData(db: DB, worker: Worker) {
  return transaction(db, () => {
    // An interrupted job without a live worker can safely be discarded.
    if (initializationBlocked(db, worker)) return false;
    const { nextRunAt } = crawlState(db);
    clearWarningRecords(db);
    saveCrawlState(db, {
      scheduleVersion: 2, initialized: false, lastRunAt: null, lastSuccessEnd: null,
      nextRunAt, initialDays: configuredInitialDays(config(db)),
    });
    return true;
  });
}

export function initialize(db:DB){
  pipelineSchema(db);
  if(!one(db,'SELECT version FROM migrations WHERE version=5'))transaction(db,()=>{
    // One-time authorized reset. Never reset sqlite_sequence or user/session/config credentials.
    clearWarningRecords(db);
    run(db,'DELETE FROM locks');
    const old=one(db,"SELECT value FROM settings WHERE key='crawler'");
    const previous=old?JSON.parse(old.value).sources:[];
    setSetting(db,'crawler',{intervalHours:24,initialDays:3,maxArticlesPerSource:15,sources:[...new Set([...previous,...DEFAULT_SOURCES])]});
    saveCrawlState(db,{initialized:false,lastSuccessEnd:null,nextRunAt:now(),initialDays:3});
    run(db,'INSERT INTO prompts(content,created_at) VALUES(?,?)',DEFAULT_PROMPT,now());
    for(const version of [2,3,4,5])run(db,'INSERT OR IGNORE INTO migrations VALUES(?,?)',version,now());
  });
  if(!one(db,'SELECT version FROM migrations WHERE version=6'))transaction(db,()=>{
    for(const job of all(db,'SELECT id,summary FROM jobs')){
      const version=JSON.parse(job.summary||'{}').version;
      if(version===2||version===3)taskProgress(db,job.id);
    }
    run(db,'INSERT INTO migrations VALUES(6,?)',now());
  });
  if(!one(db,'SELECT version FROM migrations WHERE version=7'))transaction(db,()=>{
    refreshSchedule(db);
    run(db,'INSERT INTO migrations VALUES(7,?)',now());
  });
  if(!one(db,'SELECT version FROM migrations WHERE version=8'))transaction(db,()=>{
    run(db,"UPDATE job_sources SET mode=CASE WHEN EXISTS(SELECT 1 FROM job_sources earlier WHERE earlier.url=job_sources.url AND earlier.job_id<job_sources.job_id) THEN 'incremental' ELSE 'initial' END");
    run(db,"UPDATE source_states SET last_attempt_end=(SELECT MAX(window_end) FROM job_sources WHERE url=source_states.url AND status IN ('completed','failed'))");
    run(db,'INSERT INTO migrations VALUES(8,?)',now());
  });
  if(!one(db,'SELECT version FROM migrations WHERE version=9'))transaction(db,()=>{
    const raw=one(db,"SELECT value FROM settings WHERE key='crawler'");
    if(raw){
      const current=JSON.parse(raw.value);
      const existingCatalog:Array<{url:string;name:string;factorCategory?:string}>=Array.isArray(current.catalog)?current.catalog:[];
      const existingUrls=new Set<string>(existingCatalog.map(c=>c.url));
      const existingNames=new Set<string>(existingCatalog.map(c=>c.name));
      const mergedCatalog=existingCatalog.map(c=>({...c,factorCategory:sourceFactorCategory(c.url,c.factorCategory)}));
      if(Array.isArray(current.catalog)){
        for(const def of SOURCE_DEFINITIONS){
          if(!existingUrls.has(def.url)&&!existingNames.has(def.name)){
            mergedCatalog.push({url:def.url,name:def.name,factorCategory:def.factorCategory});
            existingUrls.add(def.url);
            existingNames.add(def.name);
          }
        }
      }
      const nextSources=Array.isArray(current.sources)&&current.sources.length>0
        ?[...new Set([...current.sources,...SOURCE_DEFINITIONS.slice(0,9).map(s=>s.url)])]
        :current.sources||[];
      setSetting(db,'crawler',{
        ...current,
        intervalHours:current.intervalHours||24,
        initialDays:current.initialDays??3,
        maxArticlesPerSource:current.maxArticlesPerSource??15,
        sources:nextSources,
        ...(Array.isArray(current.catalog)?{catalog:mergedCatalog}:{}),
      });
      refreshSchedule(db);
    }
    const latestPrompt=one(db,'SELECT content FROM prompts ORDER BY id DESC LIMIT 1');
    if(latestPrompt?.content?.includes('该文章正文将被舍弃，不必为了入库生成预警。')){
      run(db,'INSERT INTO prompts(content,created_at) VALUES(?,?)',DEFAULT_PROMPT,now());
    }
    run(db,'INSERT INTO migrations VALUES(9,?)',now());
  });
  if(!one(db,'SELECT version FROM migrations WHERE version=10'))transaction(db,()=>{
    run(db,"UPDATE alerts SET alert_tier='formal' WHERE alert_tier IS NULL OR alert_tier NOT IN ('formal','advisory')");
    run(db,"UPDATE alerts SET advisory_reason='' WHERE advisory_reason IS NULL");
    const latestPrompt=one(db,'SELECT content FROM prompts ORDER BY id DESC LIMIT 1');
    if(
      latestPrompt?.content &&
      !latestPrompt.content.includes('alertTier') &&
      (latestPrompt.content.includes(V1_PROMPT_MARKER) ||
        latestPrompt.content.includes('该文章正文将被舍弃，不必为了入库生成预警。'))
    ){
      run(db,'INSERT INTO prompts(content,created_at) VALUES(?,?)',DEFAULT_PROMPT,now());
    }
    run(db,'INSERT INTO migrations VALUES(10,?)',now());
  });
}
export class Worker {
  busy=false; jobId?:number;
  private timer?:ReturnType<typeof setInterval>;private active?:Promise<void>;private owner=randomUUID();private stopping=false;
  constructor(public db:DB,private fetcher=fetchHtml,private analyzer=requestAnalysis,private clock=now){}
  start(){this.stopping=false;this.timer=setInterval(()=>this.tick(),60000);this.tick();}
  async stop(){this.stopping=true;if(this.timer)clearInterval(this.timer);await this.active;}
  canAnalyze(){return this.analyzer!==requestAnalysis||!!process.env.MODEL_API_KEY;}
  hasUnfinishedTask(){return !!one(this.db,"SELECT id FROM jobs WHERE status IN ('running','interrupted') LIMIT 1");}
  tick(){if(!this.busy&&!this.stopping&&(this.hasUnfinishedTask()||automaticDue(this.db,this.clock())))this.launch('scheduled');}
  private acquire(){
    if(this.busy||this.stopping)return false;
    return transaction(this.db,()=>{
      if(one(this.db,"SELECT name FROM locks WHERE name='worker' AND expires_at>?",now()))return false;
      run(this.db,"INSERT INTO locks VALUES('worker',?,?) ON CONFLICT(name) DO UPDATE SET owner=excluded.owner,expires_at=excluded.expires_at",this.owner,new Date(Date.now()+180000).toISOString());return true;
    });
  }
  private release(){run(this.db,"DELETE FROM locks WHERE name='worker' AND owner=?",this.owner);}
  launch(kind='manual',retryId?:number,overrides?:TaskOverrides){
    if(!['manual','scheduled','retry'].includes(kind))return false;
    if(kind==='scheduled'&&!this.hasUnfinishedTask()&&!automaticDue(this.db,this.clock()))return false;
    if(kind==='retry'&&(this.hasUnfinishedTask()||!retryId||!one(this.db,"SELECT id FROM pipeline_items WHERE id=? AND status='failed' AND trim(body)<>''",retryId)))return false;
    if(!this.canAnalyze()||!this.acquire())return false;
    try {
      const unfinished=one(this.db,"SELECT id FROM jobs WHERE status IN ('running','interrupted') ORDER BY id LIMIT 1");
      let id=unfinished?.id;
      if(!id){
        let ids:number[]|undefined;
        if(kind==='retry'){ids=[retryId!];kind='model_retry';}
        if(kind==='scheduled'&&!automaticDue(this.db,this.clock())){this.release();return false;}
        id=createTask(this.db,kind,ids,this.clock(),false,overrides);
      }
      this.runActive(id);return true;
    }catch(e){this.release();throw e;}
  }
  private runActive(id:number){
    this.jobId=id;this.busy=true;
    const heartbeat=setInterval(()=>run(this.db,"UPDATE locks SET expires_at=? WHERE name='worker' AND owner=?",new Date(Date.now()+180000).toISOString(),this.owner),30000);
    this.active=executeTask(this.db,id,{fetcher:this.fetcher,analyzer:this.analyzer,shouldStop:()=>this.stopping,pause:()=>this.fetcher===fetchHtml?pause(800):Promise.resolve(),enrich:this.fetcher===fetchHtml?undefined:async(a)=>a})
      .catch(e=>{run(this.db,"UPDATE jobs SET status='interrupted',error=? WHERE id=?",e instanceof Error?e.message:'任务中断',id);})
      .finally(()=>{clearInterval(heartbeat);this.release();this.busy=false;});
  }
}

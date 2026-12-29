import test from 'node:test';
import assert from 'node:assert/strict';
import { openDatabase,all,one,run,now } from '../server/db.js';
import {initialize,Worker,setSetting} from '../server/service.js';
import {automaticDue,createTask,executeTask,taskProgress,crawlState,refreshSchedule,DAY} from '../server/collection.js';
import {stageArticle,analyzeStaged,attachmentText} from '../server/pipeline.js';
import {validateAnalysis} from '../server/model.js';
import {fetchKbReferences} from '../server/kb.js';
import {SOURCE_DEFINITIONS,sourceFactorCategory} from '../server/source-registry.js';
import {extractListing,extractArticle,canonicalUrl} from '../server/crawler.js';
import {createApp} from '../server/app.js';
import {failureCounts} from '../server/failure-counts.js';
import {failureTotals,failureLabel,collectionCounts} from '../src/failure-status.js';
import {taskTitle,taskPhase,sourceCollectionMode} from '../src/task-labels.js';
import {hashPassword,tokenHash} from '../server/auth.js';
import * as XLSX from 'xlsx';
const END='2026-11-04T12:00:00.000Z';
const ROOT='https://news.foodmate.net/guonei/';
const noWarning={shouldWarn:false,summary:'会议宣传，未披露具体食品风险。',alerts:[]};
const body='日本草莓检出残留农药不合格，涉事产品退运。此次通报仅涉及本次检验的涉事产品。';
const warning={shouldWarn:true,summary:'涉事草莓检出农药残留不合格。',alerts:[{evidenceType:'退运',decisionBasis:'检验不合格并退运',food:'草莓',region:'日本',company:'',batch:'',factor:'检出残留农药不合格',impact:'',advice:'关注涉事产品',evidence:'日本草莓检出残留农药不合格，涉事产品退运。',seasoning:false,risks:[{category:'chemical',subtype:'农药残留',note:'仅限涉事产品'}]}]};
const article=(text=body)=>({title:'固定验证样例',body:text,publishedAt:'2026-11-04T02:00:00.000Z',attachments:[]});
const html=(text=body)=>`<h1>固定验证样例</h1><p>时间：2026-11-04 10:00</p><div id="article">${text}</div>`;
const list=(ids:number[])=>ids.map(id=>`<li class="catlist_li"><span>2026-11-04 10:00</span><a href="/2026/11/${id}.html">固定样例${id}</a></li>`).join('');
function db(){const d=openDatabase(':memory:');initialize(d);setSetting(d,'crawler',{intervalHours:24,sources:[ROOT]});setSetting(d,'crawlState',{initialized:false,nextRunAt:END,lastRunAt:null,initialDays:3,scheduleVersion:2});return d;}
async function idle(worker:Worker){for(let i=0;worker.busy&&i<1000;i++)await new Promise(r=>setTimeout(r,1));assert.equal(worker.busy,false);}
const execute=(d:any,id:number,fetcher:any,analyzer:any)=>executeTask(d,id,{fetcher,analyzer,enrich:async a=>a,pause:async()=>{}});

test('初始化仅允许管理员确认后执行，清空业务数据并保留采集配置、会话和计划', async () => {
  const d = db();
  const worker = new Worker(d);
  const server = createApp(d,worker).listen(0,'127.0.0.1');
  await new Promise<void>(resolve => server.once('listening',resolve));
  const url = `http://127.0.0.1:${(server.address() as any).port}/api/admin/initialize`;
  const post = (role='developer', confirmation='初始化') => fetch(url,{
    method:'POST', headers:{Cookie:'session='+role,'Content-Type':'application/json'},
    body:JSON.stringify({confirmation}),
  });
  try {
    for (const role of ['developer','user']) {
      const user = run(d,'INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)',role,'',role,now());
      run(d,'INSERT INTO sessions VALUES(?,?,?)',tokenHash(role),user.lastInsertRowid,'2099-01-01');
    }
    setSetting(d,'crawler',{sources:[ROOT],intervalHours:24,initialDays:7,maxArticlesPerSource:8});
    const id = createTask(d,'manual',undefined,END);
    const prompt = one(d,'SELECT MAX(id) id FROM prompts')!.id;
    const item = stageArticle(d,article(),ROOT+'1.html',prompt);
    await analyzeStaged(d,item.id,async()=>warning as any);
    run(d,'INSERT INTO reads SELECT 1,id,? FROM alerts',now());
    run(d,'INSERT INTO notifications VALUES(1,1)');
    const settings = () => all(d,"SELECT * FROM settings WHERE key NOT IN ('feedGeneration','crawlState')");
    const before = settings();
    const next = crawlState(d).nextRunAt;
    assert.equal((await post('user')).status,403);
    assert.equal((await post('developer','')).status,400);
    assert.equal((await post()).status,409);
    run(d,"UPDATE jobs SET status='interrupted' WHERE id=?",id);
    run(d,"INSERT INTO locks VALUES('worker','other','2099-01-01')");
    assert.equal((await post()).status,409);
    run(d,'DELETE FROM locks');
    assert.equal(one(d,'SELECT COUNT(*) n FROM alerts')!.n,1);
    assert.equal((await post()).status,200);
    for (const table of ['jobs','task_items','task_pages','job_sources','reanalysis_queue','pipeline_items',
      'pipeline_urls','source_states','news','sources','analyses','alerts','reads','notifications']) {
      assert.equal(one(d,`SELECT COUNT(*) n FROM ${table}`)!.n,0,table);
    }
    assert.deepEqual(settings(),before);
    assert.equal(crawlState(d).nextRunAt,next);
    assert.equal(crawlState(d).initialDays,7);
    assert.equal(one(d,'SELECT MAX(id) id FROM prompts')!.id,prompt);
    assert.equal(one(d,'SELECT COUNT(*) n FROM sessions')!.n,2);
    assert.equal((await post()).status,200);
    createTask(d,'manual',undefined,END);
    assert.equal(one(d,'SELECT mode FROM job_sources')!.mode,'initial');
  } finally {
    await new Promise<void>(resolve=>server.close(()=>resolve()));
    d.close();
  }
});


test('生产者优先，销售方不能冒充生产者，生产日期不作事件日期',()=>{
  const evidence='标称甲厂2025年7月23日生产的辣椒酱，山梨酸超标，销售单位为乙店。';
  const item={...warning.alerts[0],food:'辣椒酱',company:'甲厂',region:'',productionDate:'2025年7月23日',
    factor:'山梨酸超标',evidenceType:'抽检',decisionBasis:'抽检不合格通报',evidence};
  const parse=(change:object)=>validateAnalysis({...warning,alerts:[{...item,...change}]},evidence);
  assert.equal(parse({}).alerts[0].company,'甲厂');
  assert.throws(()=>parse({company:'乙店'}),/生产企业/);
  assert.throws(()=>parse({eventDate:item.productionDate,productionDate:''}),/生产日期/);
});
test('失败提示只分采集与模型分析两类，旧记录细项合并且保留正确单位',()=>{
 assert.deepEqual(failureTotals({pageFailed:2,readFailed:3,dateUnknown:1,modelFailed:4}),{collection:6,analysis:4});
 assert.deepEqual(failureTotals({collectionFailed:5,pageFailed:2,modelFailed:1}),{collection:5,analysis:1});
 for(const status of ['read_failed','date_unknown','crawl_failed'])assert.equal(failureLabel(status),'采集失败');
 assert.equal(failureLabel('failed'),'模型分析失败');assert.equal(failureLabel('pending'),undefined);
});

test('同名不同批次独立核对，错误对象隔离，保留有效对象与原始发布日期',async()=>{
  const d=db();
  const make=(company:string,batch:string,factor:string)=>({
    ...warning.alerts[0], evidenceType:'抽检',decisionBasis:'监管抽检通报不合格',
    company,batch,factor,food:'生姜',region:'',seasoning:false,
    evidence:company+'采购的生姜（'+batch+'），'+factor+'。'
  });
  const a=make('甲商行','购进日期为2025年8月4日','噻虫胺超标');
  const b=make('乙商行','购进日期为2025年8月1日','铅超标');
  const news=a.evidence+'\n'+b.evidence;
  const input={...warning,alerts:[a,b,{...a,company:b.company},{...a,batch:b.batch},
    {...a,factor:b.factor},{...a,evidence:news,factor:b.factor},{...a,productionDate:'2025年8月4日'},
    {...a,evidenceType:'投诉'},{...a,food:'荔枝'},{food:'缺失字段'}]};
  const id=stageArticle(d,article(news),'https://news.foodmate.net/2026/11/11.html',one(d,'SELECT MAX(id) id FROM prompts')!.id).id;
  const r=await analyzeStaged(d,id,async(_p,_b,_f,_k,meta)=>{
    assert.equal(meta?.title,'固定验证样例');
    assert.equal(meta?.publishedAt,article().publishedAt);
    return input;
  });
  assert.equal(r.status,'warning');
  const saved=all(d,'SELECT payload FROM alerts ORDER BY id').map(row=>JSON.parse(row.payload));
  assert.deepEqual(saved.map(v=>[v.company,v.batch,v.factor,v.seasoning]),[a,b].map(v=>[v.company,v.batch,v.factor,true]));
  assert.equal(JSON.parse(one(d,'SELECT result FROM analyses')!.result).rejected.length,8);
  assert.equal(failureCounts(d).analysis,1);
  assert.match(one(d,'SELECT error FROM pipeline_items')!.error,/第3项.*company/);
  d.close();
});

test('抽检表格锁定生产者、产品、日期和不合格项目，同句多对象拒绝串项',()=>{
  const row='甲厂 | 乙店 | 酱油 | 2025-01-01 | 氨基酸态氮';
  const header='标称生产企业名称 | 被抽样单位名称 | 样品名称 | 生产日期 | 不合格项目';
  const a={...warning.alerts[0],food:'酱油',company:'甲厂',region:'',productionDate:'2025-01-01',
    factor:'氨基酸态氮',evidenceType:'抽检',decisionBasis:'抽检不合格名单',evidence:row};
  const parse=(change:object)=>validateAnalysis({...warning,alerts:[{...a,...change}]},header+'\n'+row);
  assert.equal(parse({}).alerts[0].seasoning,true);
  assert.throws(()=>parse({company:'乙店'}),/企业列/);
  assert.throws(()=>parse({factor:'酱油'}),/不合格项目/);
  const evidence='甲厂生产的酱油铅超标，乙厂生产的食醋苯甲酸超标。';
  assert.throws(()=>validateAnalysis({...warning,alerts:[{...a,productionDate:'',evidence,factor:'苯甲酸超标'}]},evidence),/多个对象/);
});
test('新增待判定=采集新闻-采集失败-去重，三行统计在失败和重复并存时一致',()=>{
 const d=db();const job=createTask(d,'manual',undefined,END);
 run(d,"UPDATE task_pages SET status='failed' WHERE job_id=?",job);
 const rows=[['new','warning'],['new','no_warning'],['new','failed'],['new','pending'],['duplicate','none'],['duplicate','none'],['read_failed','none'],['date_unknown','none'],['outside','none'],['pending','none']];
 rows.forEach(([result,model],index)=>run(d,'INSERT INTO task_items(job_id,url,result,model_status) VALUES(?,?,?,?)',job,ROOT+index,result,model));
 const s=taskProgress(d,job);assert.equal(s.collected,8);assert.equal(s.collectionFailed,2);assert.equal(s.deduplicated,2);assert.equal(s.added,4);
 assert.equal(s.added,s.collected-s.collectionFailed-s.deduplicated);
 assert.equal(s.added,s.warningArticles+s.noWarning+s.modelFailed+s.modelPending);
 assert.deepEqual(collectionCounts(s),{collected:8,failed:2,deduplicated:2,added:4});
 assert.deepEqual(collectionCounts({collected:6,readFailed:1,dateUnknown:1,pageFailed:1,collectionFailed:3,deduplicated:2,added:4}),collectionCounts(s));
 assert.equal(taskProgress(d,job).collected,8);
 run(d,'UPDATE jobs SET summary=? WHERE id=?',JSON.stringify({version:3,collected:6,readFailed:1,dateUnknown:1,pageFailed:1,added:4}),job);
 run(d,'DELETE FROM migrations WHERE version=6');initialize(d);
 const migrated=JSON.parse(one(d,'SELECT summary FROM jobs WHERE id=?',job)!.summary);assert.equal(migrated.countVersion,2);assert.equal(migrated.collected,8);assert.equal(migrated.added,4);assert.equal(failureTotals(migrated).collection,3);d.close();
});
test('当前采集失败合并页面与文章问题，恢复后不重复累计旧失败记录',()=>{
 const d=db();const job=createTask(d,'manual',undefined,END);
 run(d,"UPDATE task_pages SET status='failed' WHERE job_id=?",job);
 run(d,"INSERT INTO task_items(job_id,url,result) VALUES(?,?,'read_failed')",job,ROOT+'a');
 run(d,"INSERT INTO task_items(job_id,url,result) VALUES(?,?,'date_unknown')",job,ROOT+'b');
 assert.equal(failureCounts(d).collection,3);
 assert.equal(taskProgress(d,job).collectionFailed,2);
 assert.equal(taskProgress(d,job).collectionIssues,3);
 const next=createTask(d,'manual',undefined,END);
 run(d,"UPDATE task_pages SET status='completed' WHERE job_id=?",next);
 for(const suffix of ['a','b'])run(d,"INSERT INTO task_items(job_id,url,result) VALUES(?,?,'outside')",next,ROOT+suffix);
 assert.deepEqual(failureCounts(d),{collection:0,analysis:0});d.close();
});
test('首次72小时；断网超过24h后补齐原窗口；失败源保留初始边界',async()=>{
 const d=db();let id=createTask(d,'manual',undefined,END);
 const initial=one(d,'SELECT * FROM job_sources WHERE job_id=?',id)!;assert.equal(Date.parse(END)-Date.parse(initial.window_start),3*DAY);
 await execute(d,id,async()=>{throw new Error('offline');},async()=>noWarning);
 const later=new Date(Date.parse(END)+3*DAY).toISOString();id=createTask(d,'scheduled',undefined,later);
 assert.equal(one(d,'SELECT window_start FROM job_sources WHERE job_id=?',id)!.window_start,initial.window_start);
 await execute(d,id,async()=>'<div>暂无新闻</div>',async()=>noWarning);
 const next=new Date(Date.parse(later)+2*DAY).toISOString();id=createTask(d,'scheduled',undefined,next);
 assert.equal(one(d,'SELECT window_start FROM job_sources WHERE job_id=?',id)!.window_start,later);
 assert.equal(one(d,'SELECT start_inclusive FROM job_sources WHERE job_id=?',id)!.start_inclusive,0);d.close();
});
test('失败源保留缺口，但不会在24小时内提前新建自动任务',async()=>{
 const d=db();const other='https://www.cfsn.cn/news/2037.html';setSetting(d,'crawler',{intervalHours:24,sources:[ROOT,other]});
 const id=createTask(d,'scheduled',undefined,END);await execute(d,id,async(url:string)=>{if(url===other)throw new Error('offline');return '暂无新闻';},async()=>noWarning);
 const later=new Date(Date.parse(END)+600000).toISOString();assert.throws(()=>createTask(d,'scheduled',undefined,later),/24小时/);assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);
 assert.equal(crawlState(d).nextRunAt,new Date(Date.parse(END)+DAY).toISOString());
 const next=createTask(d,'scheduled',undefined,new Date(Date.parse(END)+DAY).toISOString());
 assert.deepEqual(all(d,'SELECT url FROM job_sources WHERE job_id=? ORDER BY rowid',next).map(s=>s.url),[ROOT,other]);
 assert.equal(one(d,'SELECT window_start FROM job_sources WHERE job_id=? AND url=?',next,other)!.window_start,new Date(Date.parse(END)-3*DAY).toISOString());d.close();
});
test('统一24小时调度：配置保存、重复tick及重启不新增任务，到期和离线补采只各运行一次',async()=>{
 const d=db();let clock=END;const fetcher=async()=>'<div>暂无新闻</div>';const worker=new Worker(d,fetcher,async()=>noWarning,()=>clock);
 try{
  worker.tick();worker.tick();await idle(worker);assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);
  clock=new Date(Date.parse(END)+600000).toISOString();setSetting(d,'crawler',{intervalHours:24,sources:[ROOT,'https://www.cfsn.cn/news/2037.html']});refreshSchedule(d,clock);
  worker.tick();await idle(worker);assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);assert.equal(crawlState(d).nextRunAt,new Date(Date.parse(END)+DAY).toISOString());
  const restarted=new Worker(d,fetcher,async()=>noWarning,()=>clock);restarted.start();await idle(restarted);await restarted.stop();assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);
  clock=new Date(Date.parse(END)+DAY-1).toISOString();worker.tick();assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);
  clock=new Date(Date.parse(END)+DAY).toISOString();worker.tick();worker.tick();await idle(worker);assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,2);
  const newSource=one(d,'SELECT * FROM job_sources WHERE job_id=2 AND url=?','https://www.cfsn.cn/news/2037.html')!;assert.equal(newSource.window_start,new Date(Date.parse(clock)-3*DAY).toISOString());
  clock=new Date(Date.parse(END)+4*DAY).toISOString();worker.tick();await idle(worker);worker.tick();assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,3);
  const catchup=one(d,'SELECT * FROM job_sources WHERE job_id=3 AND url=?',ROOT)!;assert.equal(catchup.window_start,new Date(Date.parse(END)+DAY).toISOString());assert.equal(catchup.window_end,clock);
 }finally{await worker.stop();d.close();}
});
test('手动采集明确记为manual，后续自动采集从手动开始时刻计24小时',async()=>{
 const d=db();let clock=END;const worker=new Worker(d,async()=>'<div>暂无新闻</div>',async()=>noWarning,()=>clock);
 try{worker.tick();await idle(worker);clock=new Date(Date.parse(END)+3600000).toISOString();assert.ok(worker.launch());await idle(worker);assert.equal(one(d,'SELECT kind FROM jobs WHERE id=2')!.kind,'manual');assert.equal(crawlState(d).nextRunAt,new Date(Date.parse(clock)+DAY).toISOString());worker.tick();assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,2);}finally{await worker.stop();d.close();}
});
test('恢复未完成任务复用任务编号，结束记录不再重复显示完成阶段',async()=>{
 const d=db();const id=createTask(d,'scheduled',undefined,END);run(d,"UPDATE jobs SET status='interrupted' WHERE id=?",id);let clock=new Date(Date.parse(END)+600000).toISOString();const worker=new Worker(d,async()=>'<div>暂无新闻</div>',async()=>noWarning,()=>clock);
 try{worker.tick();await idle(worker);assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);assert.equal(one(d,'SELECT status FROM jobs WHERE id=?',id)!.status,'completed');assert.equal(crawlState(d).lastRunAt,END);}finally{await worker.stop();d.close();}
 for(const status of ['completed','partial_failed','failed'])assert.equal(taskPhase({status,summary:JSON.stringify({phase:'finished'})}),null);
 assert.equal(taskTitle({kind:'maintenance'}),'维护补采（历史）');assert.equal(taskTitle({kind:'configuration'}),'配置触发（历史）');assert.equal(taskTitle({kind:'scheduled',summary:JSON.stringify({trigger:'initial'})}),'首次采集');
});
test('第一篇立即分析发布，再获取第二篇；无需预警不入前台库但完整保留原文与判定理由供抽检',async()=>{
 const d=db();const events:string[]=[];const id=createTask(d,'manual',undefined,END);
 const noWarnBody='举办调味品新品会议，介绍最新酱油产品。新闻没有披露任何具体食品风险，仅为会议宣传。';
 await execute(d,id,async(url:string)=>{if(url===ROOT)return list([1,2]);events.push('fetch:'+url.split('/').at(-1));if(url.endsWith('2.html'))assert.equal(one(d,'SELECT COUNT(*) n FROM alerts')!.n,1);return url.endsWith('1.html')?html():html(noWarnBody);},async(_p:string,b:string)=>{events.push('model');return b.includes('日本')?warning:noWarning;});
 assert.deepEqual(events,['fetch:1.html','model','fetch:2.html','model']);assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,1);
 const retained=one(d,"SELECT title,body,decision_summary FROM pipeline_items WHERE status='no_warning'")!;
 assert.equal(retained.title,'固定验证样例');assert.equal(retained.body,noWarnBody);assert.equal(retained.decision_summary,noWarning.summary);
 assert.equal(one(d,'SELECT COUNT(*) n FROM analyses')!.n,1);
 const s=taskProgress(d,id);assert.equal(s.collected-s.deduplicated,s.added);assert.equal(s.added,s.warningArticles+s.noWarning+s.modelFailed+s.modelPending);d.close();
});
test('URL及跨站正文指纹去重；不重复调用模型；需预警重复报道关联来源',async()=>{
 const d=db();const prompt=one(d,'SELECT MAX(id) id FROM prompts')!.id;
 const a=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',prompt);await analyzeStaged(d,a.id,async()=>warning as any);
 const duplicate=stageArticle(d,article(),'https://www.cfsn.cn/news/detail/2040/2.html',prompt);assert.equal(duplicate.inserted,false);assert.equal(one(d,'SELECT COUNT(*) n FROM sources')!.n,2);
 const b=stageArticle(d,article('本次开展食品知识宣传会议，现场介绍调味品新品，未发现具体风险。'),'https://news.foodmate.net/2026/11/3.html',prompt);await analyzeStaged(d,b.id,async()=>noWarning);
 assert.equal(stageArticle(d,article('本次开展食品知识宣传会议，现场介绍调味品新品，未发现具体风险。'),'https://www.cfsn.cn/news/detail/2040/4.html',prompt).inserted,false);d.close();
});
test('失败不入新闻库，暂存正文并支持单篇重试',async()=>{
 const d=db();const id=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',one(d,'SELECT MAX(id) id FROM prompts')!.id).id;
 await analyzeStaged(d,id,async()=>{throw new Error('timeout');});assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,0);assert.equal(one(d,'SELECT attempts FROM pipeline_items WHERE id=?',id)!.attempts,1);
 assert.ok(one(d,'SELECT body FROM pipeline_items WHERE id=?',id)!.body);
 const worker=new Worker(d,async()=>'',async()=>warning as any);assert.ok(worker.launch('retry',id));await worker.stop();assert.equal(one(d,'SELECT status FROM pipeline_items WHERE id=?',id)!.status,'warning');d.close();
});
test('一篇多对象、多分类；非法分类或编造证据不能发布',async()=>{
 const d=db();const input={...warning,alerts:[warning.alerts[0],{...warning.alerts[0],food:'日本草莓',factor:'涉事产品退运',risks:[{category:'other',subtype:'其他风险',note:'仍需原文支持'}]}]};
 const id=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',one(d,'SELECT MAX(id) id FROM prompts')!.id).id;await analyzeStaged(d,id,async()=>input as any);
 assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,1);assert.equal(one(d,'SELECT COUNT(*) n FROM alerts')!.n,2);
 assert.deepEqual(JSON.parse(one(d,'SELECT categories FROM news')!.categories),['chemical','other']);
 assert.throws(()=>validateAnalysis({...warning,alerts:[{...warning.alerts[0],risks:[{category:'bad',subtype:'x',note:'x'}]}]},body));
 assert.throws(()=>validateAnalysis({...warning,alerts:[{...warning.alerts[0],evidence:'不存在的草莓原文证据'}]},body));d.close();
});
test('来源独立成功检查点，正文缺失/时间不明不能误记无预警',async()=>{
 const d=db();setSetting(d,'crawler',{intervalHours:24,sources:[ROOT,'https://www.cfsn.cn/news/2037.html']});const id=createTask(d,'manual',undefined,END);
 await execute(d,id,async(url:string)=>{if(url.includes('cfsn'))throw new Error('403');if(url===ROOT)return list([1,2]);if(url.endsWith('1.html'))return '<h1>正文缺失</h1>';return '<h1>时间缺失</h1><div id="article">这个食品的文章有足够长的正文，但是没有可确认的发布时间，不能投入模型分析。</div>';},async()=>{throw new Error('不应调用模型');});
 assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,0);const s=taskProgress(d,id);assert.equal(s.readFailed,1);assert.equal(s.dateUnknown,1);assert.equal(s.noWarning,0);assert.equal(sourcesCount(d),2);d.close();
 function sourcesCount(d:any){return one(d,'SELECT COUNT(*) n FROM job_sources WHERE status=\'failed\'')!.n;}
});
test('窗口外旧图文页先按发布元数据排除，不因没有正文误报采集失败',async()=>{
 const d=db();const root='https://scjgj.cq.gov.cn/zt_225/spaqzb/';setSetting(d,'crawler',{intervalHours:24,sources:[root]});const id=createTask(d,'manual',undefined,END);
 await execute(d,id,async(url:string)=>url.includes('t20250408_')?'<meta name="PubDate" content="2025-04-08 12:00"><meta name="ArticleTitle" content="旧科普图文"><img src="old.png">':'<a href="https://scjgj.cq.gov.cn/zt_225/spaqzb/ggfw/202504/t20250408_1.html">一图读懂保健食品</a>',async()=>{throw new Error('窗口外不得调用模型');});
 const s=taskProgress(d,id);assert.equal(s.outside,1);assert.equal(s.readFailed,0);assert.equal(one(d,'SELECT status FROM jobs WHERE id=?',id)!.status,'completed');assert.equal(one(d,'SELECT last_end FROM source_states WHERE url=?',root)!.last_end,END);d.close();
});
test('中断的模型调用不会自动重复，保留正文并标为模型失败等待手动重试',async()=>{
 const d=db();const job=createTask(d,'manual',undefined,END);const p=one(d,'SELECT MAX(id) id FROM prompts')!.id;
 const item=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',p);run(d,"INSERT INTO task_items(job_id,url,staging_id,result,model_status,source_name) VALUES(?,?,?,'new','running','食品伙伴网')",job,'https://news.foodmate.net/2026/11/1.html',item.id);
 run(d,"UPDATE pipeline_items SET status='running' WHERE id=?",item.id);run(d,"UPDATE task_pages SET status='completed' WHERE job_id=?",job);
 let calls=0;await execute(d,job,async()=>{throw new Error('不应重新读取');},async()=>{calls++;return warning;});assert.equal(calls,0);assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,0);assert.equal(one(d,'SELECT status FROM jobs WHERE id=?',job)!.status,'partial_failed');assert.equal(one(d,'SELECT status FROM pipeline_items WHERE id=?',item.id)!.status,'failed');assert.ok(one(d,'SELECT body FROM pipeline_items WHERE id=?',item.id)!.body);d.close();
});
test('每篇模型只调用一次，后续自动任务不会重试失败文章，人工重试才再次调用',async()=>{
 const d=db();let calls=0;const fetcher=async(url:string)=>url===ROOT?list([1]):html();const analyzer=async()=>{calls++;throw new Error('固定超时');};
 const first=createTask(d,'scheduled',undefined,END);await execute(d,first,fetcher,analyzer);assert.equal(calls,1);assert.equal(taskProgress(d,first).modelFailed,1);
 const next=createTask(d,'scheduled',undefined,new Date(Date.parse(END)+DAY).toISOString());await execute(d,next,fetcher,analyzer);assert.equal(calls,1);assert.equal(one(d,"SELECT COUNT(*) n FROM pipeline_items WHERE status='failed'")!.n,1);
 const failed=one(d,"SELECT id FROM pipeline_items WHERE status='failed'")!;const worker=new Worker(d,fetcher,async()=>{calls++;return warning as any;});assert.ok(worker.launch('retry',failed.id));await idle(worker);await worker.stop();assert.equal(calls,2);assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,1);d.close();
});
test('采集请求失败只调用一次，不重复请求或另建维护任务',async()=>{
 const d=db();let requests=0;const first=createTask(d,'scheduled',undefined,END);await execute(d,first,async()=>{requests++;throw new Error('offline');},async()=>noWarning);assert.equal(requests,1);assert.equal(one(d,'SELECT COUNT(*) n FROM jobs')!.n,1);assert.equal(one(d,'SELECT status FROM jobs')!.status,'partial_failed');d.close();
});
test('不同来源独立记录首次和增量窗口，不保存误导性的统一时间段',async()=>{
 const d=db();const first=createTask(d,'manual',undefined,END);await execute(d,first,async()=>'<div>暂无新闻</div>',async()=>noWarning);
 const other='https://www.cfsn.cn/news/2037.html';setSetting(d,'crawler',{intervalHours:24,sources:[ROOT,other]});const end=new Date(Date.parse(END)+DAY).toISOString();const next=createTask(d,'scheduled',undefined,end);
 const old=one(d,'SELECT * FROM job_sources WHERE job_id=? AND url=?',next,ROOT)!;const added=one(d,'SELECT * FROM job_sources WHERE job_id=? AND url=?',next,other)!;
 assert.equal(old.mode,'incremental');assert.equal(old.window_start,END);assert.equal(old.start_inclusive,0);assert.equal(added.mode,'initial');assert.equal(added.window_start,new Date(Date.parse(end)-3*DAY).toISOString());assert.equal(added.start_inclusive,1);
 assert.equal(sourceCollectionMode(old),'增量采集');assert.equal(sourceCollectionMode(added),'首次采集（近三天）');const summary=JSON.parse(one(d,'SELECT summary FROM jobs WHERE id=?',next)!.summary);assert.equal(summary.windowStart,undefined);assert.equal(summary.windowEnd,undefined);d.close();
});
test('发布事务提交后、任务日志更新前崩溃，不会重复分析或卡住',async()=>{
 const d=db();const job=createTask(d,'manual',undefined,END);const p=one(d,'SELECT MAX(id) id FROM prompts')!.id;const item=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',p);
 run(d,"INSERT INTO task_items(job_id,url,staging_id,result,model_status) VALUES(?,?,?,'new','running')",job,'https://news.foodmate.net/2026/11/1.html',item.id);await analyzeStaged(d,item.id,async()=>warning as any);run(d,"UPDATE task_pages SET status='completed' WHERE job_id=?",job);
 await execute(d,job,async()=>{throw new Error('不应重新获取');},async()=>{throw new Error('不应再次分析');});assert.equal(taskProgress(d,job).warningArticles,1);assert.equal(one(d,'SELECT COUNT(*) n FROM alerts')!.n,1);d.close();
});
test('后续启动不再清库，新闻和预警发布序号保留',async()=>{
 const d=db();const item=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',one(d,'SELECT MAX(id) id FROM prompts')!.id);await analyzeStaged(d,item.id,async()=>warning as any);
 const max=one(d,'SELECT MAX(id) id FROM alerts')!.id;initialize(d);assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,1);assert.equal(one(d,'SELECT MAX(id) id FROM alerts')!.id,max);
 const worker=new Worker(d,async()=>'',async()=>noWarning);assert.equal(worker.launch('analysis_reset'),false);assert.equal(worker.launch('model_retry'),false);assert.equal(worker.launch('retry'),false);d.close();
});
test('新来源适配、重庆JS附件链接、分页与跨域限制',()=>{
 assert.throws(()=>canonicalUrl('http://127.0.0.1/'));assert.throws(()=>canonicalUrl('https://scjgj.cq.gov.cn:3000/'));
 const a=extractArticle(`<meta name="ArticleTitle" content="抽检通告"><meta name="PubDate" content="2026-11-04 12:00"><div class="zwxl-article"><div class="zwxl-article-con">本次抽检发现食品不合格，详见附件中的具体产品、批次和不合格项目。</div><a onclick="downloadFj('不合格信息.xlsx','./data.xlsx')">下载</a></div>`,'https://scjgj.cq.gov.cn/a/b.html');assert.equal(a.attachments[0].url,'https://scjgj.cq.gov.cn/a/data.xlsx');
 const l=extractListing('<li><a href="./202611/t20261104_1.html">食品安全抽检通告</a><span>2026-11-04</span></li><script>createPage(3, 0, "index", "html");</script>','https://scjgj.cq.gov.cn/list/');assert.equal(l.next,'https://scjgj.cq.gov.cn/list/index_1.html');
 const c=extractListing('<div class="listconli"><a href="/news/detail/2040/1.html">食品安全通报</a><span>2026-11-04</span></div><a href="/news/2040.html?page=2"><img></a>','https://www.cfsn.cn/news/2040.html');assert.equal(c.next,'https://www.cfsn.cn/news/2040.html?page=2');
 const dated=extractArticle('<h1>2026-10-01食品风险回顾</h1><p>时间：2026-11-04 12:30</p><div id="article">这篇文章回顾了食品安全事件，实际发布时间必须取时间栏，不能取标题里的历史日期。</div>');assert.equal(dated.publishedAt,'2026-11-04T04:30:00.000Z');assert.equal(dated.datePrecise,true);
});
test('Excel附件支持xls/xlsx并保留工作表与行定位',async()=>{
 const book=XLSX.utils.book_new();XLSX.utils.book_append_sheet(book,XLSX.utils.aoa_to_sheet([['食品','项目'],['草莓','农药残留']]),'不合格表');
 for(const bookType of ['xlsx','xls'] as const){const text=await attachmentText(XLSX.write(book,{type:'buffer',bookType}),'https://scjgj.cq.gov.cn/a.'+bookType);assert.match(text,/工作表 不合格表 第2行：草莓 \| 农药残留/);}
});
test('文本型PDF保留页码定位，扫描件不能凭空生成证据',async()=>{
 const text='Strawberry pesticide residue failed inspection batch ABC123.';
 const stream=`BT /F1 12 Tf 50 700 Td (${text}) Tj ET`;
 const parts=['<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Kids [3 0 R] /Count 1 >>','<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>','<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`];
 let pdf='%PDF-1.4\n';const offsets=[0];parts.forEach((p,i)=>{offsets.push(Buffer.byteLength(pdf));pdf+=`${i+1} 0 obj\n${p}\nendobj\n`;});
 const xref=Buffer.byteLength(pdf);pdf+=`xref\n0 6\n0000000000 65535 f \n${offsets.slice(1).map(o=>String(o).padStart(10,'0')+' 00000 n ').join('\n')}\ntrailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n${xref}\n%%EOF`;
 const extracted=await attachmentText(Buffer.from(pdf),'https://scjgj.cq.gov.cn/a.pdf');assert.match(extracted,/第1页/);assert.match(extracted,/Strawberry pesticide/);
 await assert.rejects(()=>attachmentText(Buffer.from('invalid pdf'),'https://scjgj.cq.gov.cn/b.pdf'));
});
test('移除重置与批量重试接口，仅允许失败暂存区单篇重试',async()=>{
 const d=db();const prompt=one(d,'SELECT MAX(id) id FROM prompts')!.id;
 const saved=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',prompt);await analyzeStaged(d,saved.id,async()=>warning as any);
 const failed=stageArticle(d,article(body+'另一篇固定新闻的附加说明。'),'https://news.foodmate.net/2026/11/2.html',prompt);await analyzeStaged(d,failed.id,async()=>{throw new Error('固定失败');});
 run(d,"INSERT INTO users(username,password_hash,role,created_at) VALUES('developer-fixture',?,'developer',?)",hashPassword('fixture-only-password'),now());
 const worker=new Worker(d,async()=>'',async()=>warning as any);const server=createApp(d,worker).listen(0,'127.0.0.1');await new Promise<void>(r=>server.once('listening',r));const base=`http://127.0.0.1:${(server.address() as any).port}/api/admin`;
 try{
  const login=await fetch(base.replace('/admin','')+'/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'developer-fixture',password:'fixture-only-password'})});
  const headers={Cookie:login.headers.get('set-cookie')!.split(';')[0],'Content-Type':'application/json'};
  for(const [path,method] of [['/analysis-reset/preview','GET'],['/analysis-reset','POST'],['/retry-failed','POST']]){
   const r=await fetch(base+path,{method,headers,...(method==='POST'?{body:JSON.stringify({confirmed:true})}:{})});assert.equal(r.status,404);
  }
  assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,1);assert.equal(one(d,'SELECT COUNT(*) n FROM alerts')!.n,1);
  const items:any=await(await fetch(base+'/failures',{headers})).json();assert.equal(items.items[0].id,failed.id);
  const retry=await fetch(base+`/failures/${failed.id}/retry`,{method:'POST',headers,body:'{}'});assert.equal(retry.status,202);await worker.stop();
  assert.equal(one(d,'SELECT status FROM pipeline_items WHERE id=?',failed.id)!.status,'warning');assert.equal(one(d,'SELECT COUNT(*) n FROM news')!.n,2);assert.equal(one(d,'SELECT COUNT(*) n FROM alerts')!.n,2);
 }finally{await worker.stop();await new Promise<void>(r=>server.close(()=>r()));d.close();}
});
test('保存采集来源的增删改与启用状态，空选择暂停采集', async () => {
  const d = db();
  run(d, "INSERT INTO users(username,password_hash,role,created_at) VALUES('source-fixture',?,'developer',?)", hashPassword('fixture-only-password'), now());
  const server = createApp(d).listen(0, '127.0.0.1');
  await new Promise<void>((resolve) => server.once('listening', resolve));
  const address = server.address();
  assert.ok(address && typeof address !== 'string');
  const base = `http://127.0.0.1:${address.port}/api`;
  try {
    const login = await fetch(base + '/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'source-fixture', password: 'fixture-only-password' }),
    });
    const headers = { Cookie: login.headers.get('set-cookie')!.split(';')[0], 'Content-Type': 'application/json' };
    const read = async () => (await (await fetch(base + '/admin/config', { headers })).json() as any).sourceStatus;
    const save = (catalog: {url: string; name: string}[], sources: string[]) => fetch(base + '/admin/config', {
      method: 'PUT', headers, body: JSON.stringify({ crawler: { catalog, sources } }),
    });
    assert.ok((await read()).some((source: any) => source.url === ROOT && source.enabled));
    const added = {url: 'https://news.foodmate.net/guoji/', name: '国际食品资讯'};
    assert.equal((await save([{url: ROOT, name: '国内食品资讯'}, added], [added.url])).status, 200);
    const task = createTask(d, 'manual', undefined, END);
    assert.deepEqual(all(d, 'SELECT url,name FROM job_sources WHERE job_id=?', task).map(({url,name}) => ({url,name})), [added]);
    assert.equal((await save([{url: 'http://127.0.0.1/', name: '无效来源'}], [])).status, 400);
    const renamed = {...added, name: '国际食品安全资讯'};
    assert.equal((await save([renamed], [])).status, 200);
    assert.deepEqual((await read()).map(({url,name,enabled}: any) => ({url,name,enabled})), [{...renamed, enabled: false}]);
    assert.equal(automaticDue(d, new Date(Date.parse(END) + 2 * DAY).toISOString()), false);
    assert.equal((await fetch(base + '/admin/collect', {method: 'POST', headers, body: '{}'})).status, 400);
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
    d.close();
  }
});

test('账号登录、普通用户角色越权及发布后的已读/提醒接口',async()=>{
 const d=db();run(d,"INSERT INTO users(username,password_hash,role,created_at) VALUES('fixture',?,'user',?)",hashPassword('fixture-only-password'),now());
 const item=stageArticle(d,article(),'https://news.foodmate.net/2026/11/1.html',one(d,'SELECT MAX(id) id FROM prompts')!.id);await analyzeStaged(d,item.id,async()=>warning as any);
 const app=createApp(d);const server=app.listen(0,'127.0.0.1');await new Promise<void>(r=>server.once('listening',r));const addr=server.address() as any;const base=`http://127.0.0.1:${addr.port}/api`;
 try{
   const login=await fetch(base+'/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:'fixture',password:'fixture-only-password'})});assert.equal(login.status,200);const cookie=login.headers.get('set-cookie')!.split(';')[0];assert.match(login.headers.get('set-cookie')!,/HttpOnly/);
   const headers={Cookie:cookie,'Content-Type':'application/json'};assert.equal((await fetch(base+'/admin/news',{headers})).status,403);
   const feed:any=await (await fetch(base+'/alerts',{headers})).json();assert.equal(feed.items.length,1);assert.equal(feed.items[0].payload.risks[0].category,'chemical');
   assert.equal((await fetch(base+'/alerts/'+feed.items[0].id+'/read',{method:'POST',headers,body:'{}'})).status,200);
   const next:any=await(await fetch(base+'/alerts',{headers})).json();assert.equal(next.unread,0);
   const claim=()=>fetch(base+'/notifications/claim',{method:'POST',headers,body:'{}'}).then(r=>r.json()) as Promise<any>;
   const claims=await Promise.all([claim(),claim()]);assert.equal(claims.reduce((n,c)=>n+c.count,0),1);
 }finally{await new Promise<void>(r=>server.close(()=>r()));d.close();}
});

test('无需预警后台抽检接口支持分页、标题/正文/判定理由检索与权限保护', async () => {
  const d = db();
  const prompt = one(d, 'SELECT MAX(id) id FROM prompts')!.id;
  const s1 = stageArticle(
    d,
    { title: '调味品智能制造交流会召开', body: '各地酱油企业探讨智能化产线升级，未涉及任何不合格或食品安全隐患。', publishedAt: END, attachments: [], datePrecise: true },
    'https://news.foodmate.net/2026/11/101.html',
    prompt,
    false,
    '食品伙伴网·调味品行业资讯',
  );
  await analyzeStaged(d, s1.id, async () => ({
    shouldWarn: false,
    summary: '行业技术交流报道，无具体涉事食品风险，判定无需预警。',
    alerts: [],
  }));
  const s2 = stageArticle(
    d,
    { title: '食醋消费科普小贴士', body: '向公众普及酿造食醋贮存常识，属于一般性科普宣传。', publishedAt: END, attachments: [], datePrecise: true },
    'https://scjgj.cq.gov.cn/bkzs/xfts/202611/t20261104_2.html',
    prompt,
    false,
    '重庆市市场监督管理局·消费警示与反馈',
  );
  await analyzeStaged(d, s2.id, async () => ({
    shouldWarn: false,
    summary: '日常消费科普提示，无不合格批次或风险事件。',
    alerts: [],
  }));
  run(d, "INSERT INTO users(username,password_hash,role,created_at) VALUES('admin-nw',?,'developer',?)", hashPassword('fixture-only-password'), now());
  run(d, "INSERT INTO users(username,password_hash,role,created_at) VALUES('user-nw',?,'user',?)", hashPassword('fixture-only-password'), now());
  const server = createApp(d).listen(0, '127.0.0.1');
  await new Promise<void>((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${(server.address() as any).port}/api`;
  try {
    const userLogin = await fetch(base + '/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'user-nw', password: 'fixture-only-password' }),
    });
    const userHeaders = { Cookie: userLogin.headers.get('set-cookie')!.split(';')[0] };
    assert.equal((await fetch(base + '/admin/no-warnings', { headers: userHeaders })).status, 403);

    const adminLogin = await fetch(base + '/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'admin-nw', password: 'fixture-only-password' }),
    });
    const adminHeaders = { Cookie: adminLogin.headers.get('set-cookie')!.split(';')[0] };
    const allRes: any = await (await fetch(base + '/admin/no-warnings', { headers: adminHeaders })).json();
    assert.equal(allRes.total, 2);
    assert.ok(allRes.items.every((it: any) => it.body.length > 10 && it.decision_summary.length > 5));

    const byReason: any = await (
      await fetch(base + '/admin/no-warnings?search=' + encodeURIComponent('技术交流报道'), { headers: adminHeaders })
    ).json();
    assert.equal(byReason.total, 1);
    assert.equal(byReason.items[0].title, '调味品智能制造交流会召开');
    assert.match(byReason.items[0].body, /智能化产线升级/);
  } finally {
    await new Promise<void>((r) => server.close(() => r()));
    d.close();
  }
});

test('知识库法规标准参考联动与未配置/异常平稳降级', async () => {
  const d = db();
  const prompt = one(d, 'SELECT MAX(id) id FROM prompts')!.id;
  const soyText = '某企业生产的酿造酱油抽检氨基酸态氮和菌落总数项目不合格，市场监管部门已责令召回涉事批次20261001。';
  const item = stageArticle(
    d,
    { title: '关于1批次酿造酱油不合格的通告', body: soyText, publishedAt: END, attachments: [], datePrecise: true },
    'https://scjgj.cq.gov.cn/zfxxgk_225/202611/t20261104_9.html',
    prompt,
  );
  const mockRefs = [
    {
      title: '食品安全国家标准 酱油',
      standard_no: 'GB 2717-2018',
      clause_no: '表2',
      status: '现行有效',
      content: '酿造酱油菌落总数应符合食品安全国家标准微生物限量要求。',
    },
  ];
  let receivedRefs: any[] = [];
  const res = await analyzeStaged(
    d,
    item.id,
    async (_p, _b, _f, refs = []) => {
      receivedRefs = refs;
      return {
        shouldWarn: true,
        summary: '涉事酿造酱油菌落总数等项目抽检不合格。',
        alerts: [
          {
            evidenceType: '抽检', decisionBasis: '抽检项目不合格',
            food: '酿造酱油',
            region: '',
            company: '',
            batch: '20261001',
            factor: '氨基酸态氮和菌落总数项目不合格',
            impact: '不符合酱油食品安全指标要求',
            advice: '核查涉事批次20261001召回情况',
            evidence: '某企业生产的酿造酱油抽检氨基酸态氮和菌落总数项目不合格，市场监管部门已责令召回涉事批次20261001。',
            seasoning: true,
            kbBasis: '依据 GB 2717-2018《食品安全国家标准 酱油》表2微生物限量规定核查合规性。',
            risks: [{ category: 'biological', subtype: '菌落总数超标', note: '限批次20261001' }],
          },
        ],
      } as any;
    },
    async () => mockRefs,
  );
  assert.equal(res.status, 'warning');
  assert.equal(receivedRefs.length, 1);
  const savedPayload = JSON.parse(one(d, 'SELECT payload FROM alerts WHERE news_id=?', res.newsId)!.payload);
  assert.equal(savedPayload.kbReferences.length, 1);
  assert.equal(savedPayload.kbReferences[0].standard_no, 'GB 2717-2018');
  assert.match(savedPayload.kbBasis, /GB 2717-2018/);

  // Fallback when KB_INTERNAL_URL is unset or throws
  const prevUrl = process.env.KB_INTERNAL_URL;
  const prevSecret = process.env.WARNING_INTEGRATION_SECRET;
  try {
    delete process.env.KB_INTERNAL_URL;
    assert.deepEqual(await fetchKbReferences('测试', '正文'), []);
    process.env.KB_INTERNAL_URL = 'http://127.0.0.1:9/unreachable';
    process.env.WARNING_INTEGRATION_SECRET = 'a'.repeat(40);
    assert.deepEqual(
      await fetchKbReferences('测试', '正文', async () => {
        throw new Error('network down');
      }),
      [],
    );
  } finally {
    if (prevUrl === undefined) delete process.env.KB_INTERNAL_URL;
    else process.env.KB_INTERNAL_URL = prevUrl;
    if (prevSecret === undefined) delete process.env.WARNING_INTEGRATION_SECRET;
    else process.env.WARNING_INTEGRATION_SECRET = prevSecret;
    d.close();
  }
});

test('多因素采集源分类覆盖、可配置回溯窗口与单源单轮最大篇数上限', async () => {
  const categories = new Set(SOURCE_DEFINITIONS.map((s) => s.factorCategory));
  for (const expected of ['境外监管通报', '气象环境因素', '投诉舆情反馈', '监督抽检通告', '行业综合资讯'] as const) {
    assert.ok(categories.has(expected), `缺少分类 ${expected}`);
  }
  assert.equal(sourceFactorCategory('https://news.foodmate.net/yujing/'), '境外监管通报');
  assert.equal(sourceFactorCategory('https://news.foodmate.net/industry_19.html'), '气象环境因素');
  assert.equal(sourceFactorCategory('https://www.cfsn.cn/news/2430.html'), '投诉舆情反馈');

  const cfsnExposure = extractListing(
    '<ul><li><a href="/news/detail/2430/385368.html">公布食品安全领域突出问题典型案例</a><span>2026-12-17</span></li></ul>',
    'https://www.cfsn.cn/news/2430.html',
  );
  assert.equal(cfsnExposure.entries.length, 1);
  assert.equal(cfsnExposure.entries[0].url, 'https://www.cfsn.cn/news/detail/2430/385368.html');

  const d = db();
  setSetting(d, 'crawler', { intervalHours: 24, initialDays: 30, maxArticlesPerSource: 2, sources: [ROOT] });
  const jobId = createTask(d, 'manual', undefined, END);
  const jobSource = one(d, 'SELECT * FROM job_sources WHERE job_id=?', jobId)!;
  assert.equal(Date.parse(END) - Date.parse(jobSource.window_start), 30 * DAY);
  assert.equal(sourceCollectionMode(jobSource), '回溯采集（近 30 天）');

  let analyzedCount = 0;
  await execute(
    d,
    jobId,
    async (url: string) =>
      url === ROOT
        ? `${list([1, 2, 3, 4])}<a href="/guonei/2.html">下一页</a>`
        : html(`样品编号${url}的草莓检出农药残留超标，日本草莓检出残留农药不合格，涉事产品退运。`),
    async () => {
      analyzedCount++;
      return noWarning;
    },
  );
  assert.equal(analyzedCount, 2);
  assert.equal(one(d, 'SELECT COUNT(*) n FROM task_pages WHERE job_id=?', jobId)!.n, 1);
  d.close();
});


test('方案B红黄两档校验：formal保持逐字匹配food，advisory允许空企业批次但严防编造与缺风险提示', () => {
  const weatherBody =
    '近期贵州遵义部分主产区遭遇持续强降雨，辣椒采收晾晒受阻，农户反映部分鲜椒出现受潮发霉迹象，业内提醒调味品企业加强原料水分及霉变挑拣。';
  const validAdvisory = {
    shouldWarn: true,
    summary: '贵州遵义持续强降雨导致辣椒采收受阻并出现受潮发霉线索。',
    alerts: [
      {
        alertTier: 'advisory',
        advisoryReason: '尚无官方抽检批次，但产区持续暴雨易诱发辣椒霉变及黄曲霉毒素风险，需提前入厂筛查。',
        food: '辣椒',
        region: '贵州遵义',
        company: '',
        batch: '',
        evidenceType: '灾害', decisionBasis: '产区强降雨线索',
        factor: '辣椒采收晾晒受阻，农户反映部分鲜椒出现受潮发霉迹象',
        impact: '可能带来辣椒原料受潮霉变及毒素隐患',
        advice: '加强来料水分与霉菌毒素排查',
        evidence: '近期贵州遵义部分主产区遭遇持续强降雨，辣椒采收晾晒受阻，农户反映部分鲜椒出现受潮发霉迹象',
        seasoning: true,
        risks: [{ category: 'biological', subtype: '原料受潮霉变风险', note: '早期气象线索，尚未实锤' }],
      },
    ],
  };
  const parsed = validateAnalysis(validAdvisory, weatherBody);
  assert.equal(parsed.alerts[0].alertTier, 'advisory');
  assert.match(parsed.alerts[0].advisoryReason, /黄曲霉毒素/);

  // 黄色参考提醒：编造不存在于原文的 evidence 必须拦截
  assert.throws(
    () =>
      validateAnalysis(
        {
          ...validAdvisory,
          alerts: [{ ...validAdvisory.alerts[0], evidence: '经抽检贵州辣椒黄曲霉毒素超标5倍' }],
        },
        weatherBody,
      ),
    /原文/,
  );

  // 黄色参考提醒：编造原文不存在的食品/原料名必须拦截
  assert.throws(
    () =>
      validateAnalysis(
        {
          ...validAdvisory,
          alerts: [{ ...validAdvisory.alerts[0], food: '八角' }],
        },
        weatherBody,
      ),
    /食品或原料名称缺少原文支持/,
  );

  // 黄色参考提醒：缺少或敷衍 advisoryReason 必须拦截
  assert.throws(
    () =>
      validateAnalysis(
        {
          ...validAdvisory,
          alerts: [{ ...validAdvisory.alerts[0], advisoryReason: '' }],
        },
        weatherBody,
      ),
    /advisoryReason/,
  );
  assert.throws(
    () =>
      validateAnalysis(
        {
          ...validAdvisory,
          alerts: [{ ...validAdvisory.alerts[0], advisoryReason: '注意防范' }],
        },
        weatherBody,
      ),
    /advisoryReason/,
  );

  // 红色正式预警：必须继续严格要求 evidence 逐字包含 food
  assert.throws(
    () =>
      validateAnalysis(
        {
          shouldWarn: true,
          summary: '测试正式预警严格校验',
          alerts: [
            {
              alertTier: 'formal',
              advisoryReason: '',
              evidenceType: '抽检', decisionBasis: '测试抽检结论', food: '鲜椒',
              region: '贵州遵义',
              company: '',
              batch: '',
              factor: '抽检不合格',
              impact: '',
              advice: '',
              evidence: '近期贵州遵义部分主产区遭遇持续强降雨，辣椒采收晾晒受阻',
              seasoning: true,
              risks: [{ category: 'biological', subtype: '霉变', note: '测试' }],
            },
          ],
        },
        weatherBody,
      ),
    /食品名称匹配/,
  );
});

test('方案B流水线落库、no_warning留存回归、存量默认formal兼容与按tier筛选独立未读数', async () => {
  const d = db();
  const prompt = one(d, 'SELECT MAX(id) id FROM prompts')!.id;

  // 1) 存量正式预警（模拟无 alertTier 的旧模型输出，应自动默认 formal）
  const formalItem = stageArticle(
    d,
    article(),
    'https://news.foodmate.net/2026/11/formal-1.html',
    prompt,
  );
  const formalRes = await analyzeStaged(d, formalItem.id, async () => warning as any);
  assert.equal(formalRes.status, 'warning');
  const legacyRow = one(d, 'SELECT alert_tier, advisory_reason FROM alerts WHERE news_id=?', formalRes.newsId)!;
  assert.equal(legacyRow.alert_tier, 'formal');
  assert.equal(legacyRow.advisory_reason, '');

  // 2) 消费者集中投诉黄色参考提醒（id 比 formal 更大，用于验证首页默认仍将红色排前）
  const complaintBody =
    '近日多地消费者在社交平台集中投诉某款网红复合辣椒酱疑似出现胀袋变质及异味现象，目前市场监管部门尚未发布正式抽检通报，业内建议核查杀菌工艺与防腐控制。';
  const advisoryItem = stageArticle(
    d,
    {
      title: '多地消费者集中投诉网红辣椒酱疑似胀袋变质',
      body: complaintBody,
      publishedAt: '2026-11-04T06:00:00.000Z',
      attachments: [],
      datePrecise: true,
    },
    'https://www.cfsn.cn/news/detail/2430/advisory-2.html',
    prompt,
  );
  const advisoryRes = await analyzeStaged(d, advisoryItem.id, async () => ({
    shouldWarn: true,
    summary: '多地消费者集中投诉网红辣椒酱疑似胀袋变质，尚待监管核实。',
    alerts: [
      {
        alertTier: 'advisory',
        advisoryReason:
          '属于消费者集中投诉早期舆情线索，尚未获官方抽检实锤；胀袋变质通常指向杀菌不彻底或微生物繁殖风险，建议同类调味品企业排查商业无菌与防腐剂指标。',
        food: '辣椒酱',
        region: '',
        company: '',
        batch: '',
        evidenceType: '投诉', decisionBasis: '多名消费者投诉',
        factor: '疑似出现胀袋变质及异味现象',
        impact: '可能涉及微生物超标或包装密封失效导致的品质劣变',
        advice: '建议相关企业自查杀菌工艺、包装密封性及对应国标微生物指标，关注后续官方抽检结果',
        evidence: '近日多地消费者在社交平台集中投诉某款网红复合辣椒酱疑似出现胀袋变质及异味现象',
        seasoning: true,
        risks: [{ category: 'biological', subtype: '疑似微生物变质胀袋', note: '消费者投诉线索，待核实' }],
      },
    ],
  }) as any);
  assert.equal(advisoryRes.status, 'warning');
  const advRow = one(d, 'SELECT id, alert_tier, advisory_reason FROM alerts WHERE news_id=?', advisoryRes.newsId)!;
  assert.equal(advRow.alert_tier, 'advisory');
  assert.match(advRow.advisory_reason, /消费者集中投诉/);

  // 3) 违法广告/科普仍归入 no_warning 并完整留存原文与理由
  const adBody = '某食品公司因在电商详情页使用绝对化广告用语被市场监管局处以广告违法罚款，抽检产品全部合格，未发现任何食品安全质量隐患。';
  const nwItem = stageArticle(
    d,
    {
      title: '某食品公司因虚假宣传违法广告被处罚',
      body: adBody,
      publishedAt: '2026-11-04T07:00:00.000Z',
      attachments: [],
      datePrecise: true,
    },
    'https://news.foodmate.net/2026/11/ad-3.html',
    prompt,
  );
  const nwRes = await analyzeStaged(d, nwItem.id, async () => ({
    shouldWarn: false,
    summary: '仅为电商违法广告行政处罚且产品抽检合格，无食品安全风险，判定无需预警。',
    alerts: [],
  }));
  assert.equal(nwRes.status, 'no_warning');
  const nwRow = one(d, 'SELECT body, decision_summary FROM pipeline_items WHERE id=?', nwItem.id)!;
  assert.equal(nwRow.body, adBody);
  assert.match(nwRow.decision_summary, /违法广告/);

  // 4) 模拟旧库无 alert_tier 字段值，验证迁移 10 自动回填 formal 且只升级旧内置提示词
  run(d, "INSERT INTO prompts(content,created_at) VALUES(?,?)", '自定义开发测试提示词，保留不动'.repeat(10), now());
  const customPromptId = one(d, 'SELECT MAX(id) id FROM prompts')!.id;
  run(d, 'DELETE FROM migrations WHERE version=10');
  initialize(d);
  assert.equal(one(d, 'SELECT MAX(id) id FROM prompts')!.id, customPromptId);

  // 5) 验证 API 筛选、红先黄后排序、两档独立计数与已读独立递减
  run(d, "INSERT INTO users(username,password_hash,role,created_at) VALUES('tier-admin',?,'developer',?)", hashPassword('fixture-only-password'), now());
  const server = createApp(d).listen(0, '127.0.0.1');
  await new Promise<void>((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${(server.address() as any).port}/api`;
  try {
    const login = await fetch(base + '/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'tier-admin', password: 'fixture-only-password' }),
    });
    const headers = { Cookie: login.headers.get('set-cookie')!.split(';')[0], 'Content-Type': 'application/json' };

    const allFeed: any = await (await fetch(base + '/alerts', { headers })).json();
    assert.equal(allFeed.items.length, 2);
    // 红色正式预警优先排在前面，即使黄色提醒 id 更大
    assert.equal(allFeed.items[0].alert_tier, 'formal');
    assert.equal(allFeed.items[1].alert_tier, 'advisory');
    assert.equal(allFeed.counts.total, 2);
    assert.equal(allFeed.counts.formal, 1);
    assert.equal(allFeed.counts.advisory, 1);
    assert.deepEqual(allFeed.tierUnread, { total: 2, formal: 1, advisory: 1 });

    const formalOnly: any = await (await fetch(base + '/alerts?tier=formal', { headers })).json();
    assert.equal(formalOnly.items.length, 1);
    assert.equal(formalOnly.items[0].alert_tier, 'formal');

    const advisoryOnly: any = await (await fetch(base + '/alerts?tier=advisory', { headers })).json();
    assert.equal(advisoryOnly.items.length, 1);
    assert.equal(advisoryOnly.items[0].alert_tier, 'advisory');
    assert.match(advisoryOnly.items[0].advisory_reason, /消费者集中投诉/);

    // 仅将黄色参考提醒标记已读，验证两档未读数独立更新
    assert.equal((await fetch(base + `/alerts/${advRow.id}/read`, { method: 'POST', headers, body: '{}' })).status, 200);
    const afterRead: any = await (await fetch(base + '/alerts', { headers })).json();
    assert.equal(afterRead.unread, 1);
    assert.deepEqual(afterRead.tierUnread, { total: 1, formal: 1, advisory: 0 });

    // 验证管理端按 tier 筛选与 overview 两档计数
    const adminAdvisory: any = await (await fetch(base + '/admin/alerts?tier=advisory', { headers })).json();
    assert.equal(adminAdvisory.length, 1);
    assert.equal(adminAdvisory[0].alert_tier, 'advisory');
    const overview: any = await (await fetch(base + '/admin/overview', { headers })).json();
    assert.equal(overview.alerts, 2);
    assert.equal(overview.formalAlerts, 1);
    assert.equal(overview.advisoryAlerts, 1);

    // Insert older yellow alerts last. IDs must not determine publication order.
    for (const tier of ['formal', 'advisory']) {
      const published = tier === 'formal' ? '2026-12-29T00:00:00.000Z' : '2025-12-29T00:00:00.000Z';
      run(d, 'UPDATE alerts SET published_at=? WHERE alert_tier=?', published, tier);
      run(d, `WITH RECURSIVE seq(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM seq WHERE i<101)
        INSERT INTO alerts(news_id,analysis_id,object_key,payload,published_at,alert_tier)
        SELECT news_id,analysis_id,alert_tier || '-' || i,payload,
          strftime('%Y-%m-%dT%H:%M:%fZ',published_at,'-' || i || ' minutes'),alert_tier
        FROM alerts CROSS JOIN seq WHERE alert_tier=? AND id=?`, tier,
        allFeed.items.find((a: any) => a.alert_tier === tier).id);
    }
    const mixed: any = await (await fetch(base + '/alerts', { headers })).json();
    assert.equal(mixed.items.length, 200);
    for (const tier of ['formal', 'advisory']) {
      const ids = mixed.items.filter((a: any) => a.alert_tier === tier).map((a: any) => a.id);
      const expected = all(d, 'SELECT id FROM alerts WHERE alert_tier=? ORDER BY published_at DESC,id DESC', tier).map(a => a.id);
      assert.deepEqual(ids, expected.slice(0, 100));
      assert.equal(mixed.counts[tier], 102);
      const older: any = await (await fetch(base + '/alerts?tier=' + tier + '&before=' + ids.at(-1), { headers })).json();
      assert.deepEqual(older.items.map((a: any) => a.id), expected.slice(100));
    }
  } finally {
    await new Promise<void>((r) => server.close(() => r()));
    d.close();
  }
});

test('V2-ISSUE-02 & 03: 扫描件PDF附件降级保留网页正文不判整篇失败；接口返回同源拆分计数与角色', async () => {
  const { enrichArticle } = await import('../server/pipeline.js');
  const d = db();
  const id = createTask(d, 'manual', undefined, END);

  // 1) enrichArticle 遇到不可解析的扫描版 PDF 附件时不抛出中断，保留网页正文并记录 attachmentWarnings
  const scannedArticle = {
    title: '含扫描版附件的行业抽检文章',
    body,
    publishedAt: '2026-11-04T02:00:00.000Z',
    datePrecise: true,
    attachments: [{ title: '扫描件通告.pdf', url: 'https://news.foodmate.net/2026/11/scan.pdf' }],
  };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(new Uint8Array(Buffer.from('not a valid pdf binary')), {
      status: 200,
      headers: { 'content-type': 'application/pdf' },
    })) as typeof fetch;
  let enriched: any;
  try {
    enriched = await enrichArticle(scannedArticle as any);
  } finally {
    globalThis.fetch = originalFetch;
  }
  assert.ok(enriched.body.includes(body));
  assert.match(enriched.body, /需人工核查原件/);
  assert.equal(enriched.attachmentWarnings?.length, 1);
  assert.match(enriched.attachmentWarnings[0], /扫描件通告\.pdf/);

  // 2) executeTask 在附件降级时完成整次任务（completed 而非 partial_failed），推进水位并记录 attachmentWarnings
  const multiAlert = {
    shouldWarn: true,
    summary: '汇总周报总摘要，涵盖多批不同产品。',
    alerts: [
      { ...warning.alerts[0], food: '辣椒', evidenceType:'抽检', factor: '农药残留超标', evidence: '日本辣椒农药残留超标。' },
      { ...warning.alerts[0], food: '香辣海带丝', evidenceType:'抽检', batch: '2026-04-25', region: '高唐县', factor: '山梨酸超标', evidence: '高唐县香辣海带丝（2026-04-25）山梨酸超标。' },
    ],
  };
  const multiBody = multiAlert.alerts.map(a => a.evidence).join('');
  await executeTask(d, id, {
    fetcher: async (url: string) => (url === ROOT ? list([99]) : html(multiBody)),
    analyzer: async () => multiAlert as any,
    enrich: async (a) => ({
      ...a,
      body: a.body + '\n\n【原文附件：扫描件.pdf】扫描件无法提取文本，需人工核查原件。',
      attachmentWarnings: ['附件「扫描件.pdf」为扫描件无法提取文本，需人工核查原件'],
    }),
    pause: async () => {},
  });
  const jobRow = one(d, 'SELECT status, summary FROM jobs WHERE id=?', id)!;
  assert.equal(jobRow.status, 'completed');
  const progress = JSON.parse(jobRow.summary);
  assert.equal(progress.readFailed, 0);
  assert.equal(progress.attachmentWarnings, 1);
  assert.equal(one(d, 'SELECT last_end FROM source_states WHERE url=?', ROOT)!.last_end, END);
  assert.match(one(d, 'SELECT attachment_warning FROM task_items WHERE job_id=?', id)!.attachment_warning, /扫描件\.pdf/);

  // 3) GET /api/alerts 返回 same_news_count=2 与 viewerRole
  const stored = all(d, 'SELECT payload FROM alerts').map(row => JSON.parse(row.payload));
  const kelp = stored.find(a => a.food === '香辣海带丝');
  assert.match(kelp.summary, /高唐县.*香辣海带丝.*2026-04-25.*山梨酸超标/);
  assert.doesNotMatch(kelp.summary, /辣椒|农药|汇总周报/);
  assert.equal(one(d, 'SELECT decision_summary FROM pipeline_items')!.decision_summary, multiAlert.summary);
  // Simulate pre-fix rows before checking both list and detail responses.
  run(d, "UPDATE alerts SET payload=json_set(payload,'$.summary',?)", multiAlert.summary);
  run(d, "INSERT INTO users(username,password_hash,role,created_at) VALUES('normal-u',?,'user',?)", hashPassword('fixture-only-password'), now());
  const server = createApp(d).listen(0, '127.0.0.1');
  await new Promise<void>((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${(server.address() as any).port}/api`;
  try {
    const login = await fetch(base + '/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'normal-u', password: 'fixture-only-password' }),
    });
    const headers = { Cookie: login.headers.get('set-cookie')!.split(';')[0], 'Content-Type': 'application/json' };
    const feed: any = await (await fetch(base + '/alerts', { headers })).json();
    assert.equal(feed.viewerRole, 'user');
    assert.equal(feed.items.length, 2);
    assert.equal(feed.items[0].same_news_count, 2);
    assert.equal(feed.items[1].same_news_count, 2);
    for (const item of feed.items) {
      const expected = stored.find(a => a.food === item.payload.food).summary;
      assert.equal(item.payload.summary, expected);
      const detail: any = await (await fetch(base + '/alerts/' + item.id, { headers })).json();
      assert.equal(detail.payload.summary, expected);
      assert.equal(detail.news_published_at, '2026-11-04T02:00:00.000Z');
      assert.equal(detail.published_at, item.published_at);
    }
  } finally {
    await new Promise<void>((r) => server.close(() => r()));
    d.close();
  }
});

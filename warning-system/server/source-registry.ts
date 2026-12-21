import { one, type DB } from './db.js';

export const FACTOR_CATEGORIES = [
  '境外监管通报',
  '气象环境因素',
  '投诉舆情反馈',
  '监督抽检通告',
  '行业综合资讯',
] as const;

export type FactorCategory = (typeof FACTOR_CATEGORIES)[number];

export type SourceEntry = {
  url: string;
  name: string;
  factorCategory: FactorCategory;
};

export const SOURCE_DEFINITIONS = [
  {
    url: 'https://news.foodmate.net/yujing/',
    name: '食品伙伴网·国际预警与出口通报',
    adapter: 'foodmate',
    factorCategory: '境外监管通报',
  },
  {
    url: 'https://news.foodmate.net/guoji/',
    name: '食品伙伴网·国际食品监管动态',
    adapter: 'foodmate',
    factorCategory: '境外监管通报',
  },
  {
    url: 'https://news.foodmate.net/industry_7.html',
    name: '食品伙伴网·调味品行业资讯',
    adapter: 'foodmate',
    factorCategory: '行业综合资讯',
  },
  {
    url: 'https://news.foodmate.net/industry_19.html',
    name: '食品伙伴网·食品储运与温湿环境',
    adapter: 'foodmate',
    factorCategory: '气象环境因素',
  },
  {
    url: 'https://www.cfsn.cn/news/18.html',
    name: '中国食品安全网·农安与产地气象环境',
    adapter: 'cfsn',
    factorCategory: '气象环境因素',
  },
  {
    url: 'https://www.cfsn.cn/news/2430.html',
    name: '中国食品安全网·投诉曝光与案例透视',
    adapter: 'cfsn',
    factorCategory: '投诉舆情反馈',
  },
  {
    url: 'https://scjgj.cq.gov.cn/bkzs/xfts/',
    name: '重庆市市场监督管理局·消费警示与反馈',
    adapter: 'cq',
    factorCategory: '投诉舆情反馈',
  },
  {
    url: 'https://www.cfsn.cn/news/2359.html',
    name: '中国食品安全网·食安舆情与辟谣',
    adapter: 'cfsn',
    factorCategory: '投诉舆情反馈',
  },
  {
    url: 'https://scjgj.cq.gov.cn/zfxxgk_225/fdzdgknr/jdcj/spaq_1/jcjgxx/',
    name: '重庆市市场监督管理局·监督抽检通告',
    adapter: 'cq',
    factorCategory: '监督抽检通告',
  },
  {
    url: 'https://news.foodmate.net/',
    name: '食品伙伴网·食品资讯',
    adapter: 'foodmate',
    factorCategory: '行业综合资讯',
  },
  {
    url: 'https://fsc.foodmate.net/',
    name: '食品伙伴网·食品安全',
    adapter: 'foodmate',
    factorCategory: '行业综合资讯',
  },
  {
    url: 'https://www.cfsn.cn/news/2037.html',
    name: '中国食品安全网·食安特报',
    adapter: 'cfsn',
    factorCategory: '行业综合资讯',
  },
  {
    url: 'http://www.chinacondiment.com/',
    name: '中国调味品协会',
    adapter: 'condiment',
    factorCategory: '行业综合资讯',
  },
  {
    url: 'https://scjgj.cq.gov.cn/zt_225/spaqzb/',
    name: '重庆市市场监督管理局·食品安全',
    adapter: 'cq',
    factorCategory: '监督抽检通告',
  },
  {
    url: 'https://scjgj.cq.gov.cn/zz/qjq/zwgk/fdzdgknr_146781/jdjc_146793/spyp/jcjg/',
    name: '綦江区市场监督管理局·抽检结果',
    adapter: 'cq',
    factorCategory: '监督抽检通告',
  },
  {
    url: 'https://scjgj.cq.gov.cn/zz/tnq/zwgk/fdzdgknr_146781/jdjc_146793/spyp/jcjg/',
    name: '潼南区市场监督管理局·抽检结果',
    adapter: 'cq',
    factorCategory: '监督抽检通告',
  },
] as const;

export function sourceDefinition(url: string) {
  const exact = SOURCE_DEFINITIONS.filter((s) => url.startsWith(s.url)).sort(
    (a, b) => b.url.length - a.url.length,
  )[0];
  if (exact) return exact;
  const host = new URL(url).hostname.replace(/^www\./, '');
  if (host === 'scjgj.cq.gov.cn') {
    const isFeedback = /xfts|tsjb|xfwq/.test(url);
    return {
      url,
      name: '重庆市市场监督管理局',
      adapter: 'cq' as const,
      factorCategory: (isFeedback ? '投诉舆情反馈' : '监督抽检通告') as FactorCategory,
    };
  }
  if (host === 'cfsn.cn') {
    const factorCategory: FactorCategory = /\/(?:2430|2359|338)\.html/.test(url)
      ? '投诉舆情反馈'
      : /\/18\.html/.test(url)
      ? '气象环境因素'
      : '行业综合资讯';
    return { url, name: '中国食品安全网', adapter: 'cfsn' as const, factorCategory };
  }
  if (host === 'chinacondiment.com') {
    return {
      url,
      name: '中国调味品协会',
      adapter: 'condiment' as const,
      factorCategory: '行业综合资讯' as FactorCategory,
    };
  }
  const factorCategory: FactorCategory = /\/(?:yujing|guoji|industry_13)/.test(url)
    ? '境外监管通报'
    : /\/industry_19/.test(url)
    ? '气象环境因素'
    : '行业综合资讯';
  return { url, name: '食品伙伴网', adapter: 'foodmate' as const, factorCategory };
}

export function sourceName(url: string) {
  return sourceDefinition(url).name;
}

export function sourceFactorCategory(url: string, explicit?: string): FactorCategory {
  if (explicit && (FACTOR_CATEGORIES as readonly string[]).includes(explicit)) {
    return explicit as FactorCategory;
  }
  return sourceDefinition(url).factorCategory;
}

export function sourceCatalog(db: DB): SourceEntry[] {
  const crawler = JSON.parse(one(db, "SELECT value FROM settings WHERE key='crawler'")!.value);
  if (Array.isArray(crawler.catalog)) {
    return crawler.catalog.map((item: { url: string; name: string; factorCategory?: string }) => ({
      url: item.url,
      name: item.name,
      factorCategory: sourceFactorCategory(item.url, item.factorCategory),
    }));
  }
  return [
    ...new Set<string>([
      ...SOURCE_DEFINITIONS.map((source) => source.url),
      ...(crawler.sources || []),
    ]),
  ].map((url) => ({
    url,
    name: sourceName(url),
    factorCategory: sourceFactorCategory(url),
  }));
}

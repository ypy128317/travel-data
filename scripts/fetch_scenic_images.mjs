import fs from "node:fs";
import path from "node:path";

const ROOT = process.cwd();
const OUTPUT_DIR = path.join(ROOT, "app", "static", "images", "scenic");
const USER_AGENT = "TravelDataProject/1.0 (local educational project)";
const API = "https://zh.wikipedia.org/w/api.php";
const COMMONS_API = "https://commons.wikimedia.org/w/api.php";

const aliases = {
  故宫博物院: "故宫",
  西湖风景名胜区: "西湖",
  鼓浪屿风景名胜区: "鼓浪屿",
  滕王阁旅游区: "滕王阁",
  天涯海角游览区: "天涯海角",
  布达拉宫景区: "布达拉宫",
  东方明珠广播电视塔: "东方明珠广播电视塔",
  中山陵园风景区: "中山陵",
  天下第一泉风景区: "趵突泉",
  黄鹤楼公园: "黄鹤楼",
  岳麓山风景名胜区: "岳麓山",
  广州塔景区: "广州塔",
  世界之窗: "世界之窗 (深圳)",
  海口火山口公园: "海口石山火山群国家地质公园",
  武隆天生三桥景区: "天生三桥",
  都江堰景区: "都江堰",
  昆明世博园: "昆明世界园艺博览园",
  大唐不夜城景区: "大唐不夜城",
  黄河风情线景区: "黄河风情线",
  沈阳故宫: "沈阳故宫",
  天一阁博物院: "天一阁",
  三河古镇: "三河镇 (肥西县)",
  塔尔寺景区: "塔尔寺",
  沙湖景区: "沙湖 (宁夏)",
  天山大峡谷景区: "天山大峡谷",
  西柏坡景区: "西柏坡镇",
  山海关景区: "山海关",
  晋祠博物馆: "晋祠",
  呼和浩特大召历史文化旅游区: "大召",
  老虎滩海洋公园: "老虎滩海洋公园",
  净月潭国家风景名胜区: "净月潭",
  青秀山风景旅游区: "青秀山",
  象鼻山景区: "象鼻山",
  黔灵山公园: "黔灵山公园",
  拙政园: "拙政园",
  三坊七巷: "三坊七巷",
  崂山风景区: "崂山",
  橘子洲景区: "橘子洲",
  亚龙湾: "亚龙湾",
  蜈支洲岛: "蜈支洲岛",
  南山文化旅游区: "南山文化旅游区",
  海棠湾: "海棠湾",
  鹿回头: "鹿回头",
  西岛: "西岛 (三亚)",
  大理古城: "大理古城",
  洱海: "洱海",
  丽江古城: "丽江古城",
  玉龙雪山: "玉龙雪山",
  石林: "石林",
  滇池: "滇池",
  泸沽湖: "泸沽湖",
  中山路步行街: "中山路 (厦门)",
  沙坡尾: "沙坡尾",
  曾厝垵: "曾厝垵",
  环岛路: "环岛路 (厦门)",
  南普陀寺: "南普陀寺",
  张家界国家森林公园: "张家界国家森林公园",
  天门山: "天门山 (张家界)",
  武陵源: "武陵源",
  袁家界: "袁家界",
  金鞭溪: "金鞭溪",
  成都大熊猫繁育研究基地: "成都大熊猫繁育研究基地",
  宽窄巷子: "宽窄巷子",
  武侯祠: "武侯祠 (成都)",
  锦里: "锦里",
  春熙路: "春熙路",
  灵隐寺: "灵隐寺",
  龙井村: "龙井村",
  河坊街: "河坊街",
  西溪湿地: "西溪湿地",
  雷峰塔: "雷峰塔"
};

const commonsOverrides = {
  沙湖景区: "沙湖沙雕 - panoramio.jpg",
  黄河风情线景区: "People playing by the Yellow River in Lanzhou, May 2024.jpg"
};

function readMainScenicSpots() {
  const csvPath = path.join(ROOT, "seeds", "2_product", "scenic_spots.csv");
  const lines = fs.readFileSync(csvPath, "utf8").replace(/^\uFEFF/, "").split(/\r?\n/);
  return lines.slice(1).filter(Boolean).map((line) => {
    const [code, name] = line.split(",");
    return { code: code.trim(), name: name.trim() };
  });
}

function extraScenicSpots() {
  return [
    "亚龙湾", "蜈支洲岛", "南山文化旅游区", "海棠湾", "鹿回头", "西岛",
    "大理古城", "洱海", "丽江古城", "玉龙雪山", "石林", "滇池", "泸沽湖",
    "中山路步行街", "沙坡尾", "曾厝垵", "环岛路", "南普陀寺",
    "张家界国家森林公园", "天门山", "武陵源", "袁家界", "金鞭溪",
    "成都大熊猫繁育研究基地", "宽窄巷子", "武侯祠", "锦里", "春熙路",
    "西湖", "灵隐寺", "龙井村", "河坊街", "西溪湿地", "雷峰塔"
  ].map((name, index) => ({ code: `MAP${String(index + 1).padStart(4, "0")}`, name }));
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function fetchWithRetry(url, attempts = 5) {
  for (let attempt = 1; attempt <= attempts; attempt++) {
    const response = await fetch(url, { headers: { "User-Agent": USER_AGENT } });
    if (response.ok) return response;
    if ((response.status === 429 || response.status >= 500) && attempt < attempts) {
      const retryAfter = Number(response.headers.get("retry-after") || 0);
      await sleep(Math.max(retryAfter * 1000, 1200 * attempt));
      continue;
    }
    throw new Error(`HTTP ${response.status}: ${url}`);
  }
  throw new Error(`HTTP retries exhausted: ${url}`);
}

async function getJson(url) {
  const response = await fetchWithRetry(url);
  return response.json();
}

async function pageImages(targets) {
  const result = new Map();
  for (let start = 0; start < targets.length; start += 20) {
    const chunk = targets.slice(start, start + 20);
    const wikiTitles = chunk.map((target) => aliases[target.name] || target.name);
  const params = new URLSearchParams({
    action: "query",
    format: "json",
    prop: "pageimages|info",
    inprop: "url",
    piprop: "thumbnail",
    pithumbsize: "960",
    redirects: "1",
      titles: wikiTitles.join("|")
  });
  const data = await getJson(`${API}?${params}`);
    const pages = data?.query?.pages || {};
    const pageByTitle = new Map(Object.values(pages).map((page) => [page.title, page]));
    const normalized = new Map(
      (data?.query?.normalized || []).map((item) => [item.from, item.to])
    );
    const redirects = new Map(
      (data?.query?.redirects || []).map((item) => [item.from, item.to])
    );
    for (let index = 0; index < chunk.length; index++) {
      let title = wikiTitles[index];
      title = normalized.get(title) || title;
      title = redirects.get(title) || title;
      const page = pageByTitle.get(title);
      if (page?.thumbnail?.source) {
        result.set(chunk[index].name, {
          title: page.title,
          sourcePage:
            page.fullurl ||
            `https://zh.wikipedia.org/wiki/${encodeURIComponent(page.title)}`,
          imageUrl: page.thumbnail.source
        });
      }
    }
    await sleep(350);
  }
  return result;
}

async function commonsImage(target) {
  if (!commonsOverrides[target.name]) return null;
    const commonsParams = new URLSearchParams({
      action: "query",
      format: "json",
      prop: "imageinfo",
      iiprop: "url",
      iiurlwidth: "960",
      titles: `File:${commonsOverrides[target.name]}`
    });
    const commons = await getJson(`${COMMONS_API}?${commonsParams}`);
    const filePage = Object.values(commons?.query?.pages || {})[0];
    const info = filePage?.imageinfo?.[0];
    if (info?.thumburl || info?.url) {
      return {
        title: filePage.title,
        sourcePage: `https://commons.wikimedia.org/wiki/${encodeURIComponent(filePage.title)}`,
        imageUrl: info.thumburl || info.url
      };
    }
  return null;
}

async function mapWithConcurrency(items, limit, task) {
  const results = new Array(items.length);
  let cursor = 0;
  async function worker() {
    while (cursor < items.length) {
      const index = cursor++;
      try {
        results[index] = await task(items[index], index);
      } catch (error) {
        console.error(`[skip] ${items[index].name}: ${error.message}`);
        results[index] = null;
      }
    }
  }
  await Promise.all(Array.from({ length: limit }, worker));
  return results;
}

async function main() {
  fs.mkdirSync(OUTPUT_DIR, { recursive: true });
  const manifestPath = path.join(OUTPUT_DIR, "manifest.json");
  const previousManifest = fs.existsSync(manifestPath)
    ? JSON.parse(fs.readFileSync(manifestPath, "utf8"))
    : [];
  const seen = new Set();
  const targets = [...readMainScenicSpots(), ...extraScenicSpots()]
    .filter((item) => {
      if (seen.has(item.name)) return false;
      seen.add(item.name);
      return true;
    });
  const manifest = [];
  const images = await pageImages(targets);
  for (const target of targets) {
    if (!images.has(target.name)) {
      const fallback = await commonsImage(target);
      if (fallback) images.set(target.name, fallback);
    }
  }
  await mapWithConcurrency(targets, 3, async (target) => {
    const image = images.get(target.name);
    if (!image) return;
    const filename = `${target.code.toLowerCase()}.jpg`;
    const outputPath = path.join(OUTPUT_DIR, filename);
    const response = await fetchWithRetry(image.imageUrl);
    fs.writeFileSync(outputPath, Buffer.from(await response.arrayBuffer()));
    manifest.push({
      scenicName: target.name,
      code: target.code,
      file: `/images/scenic/${filename}`,
      wikiTitle: image.title,
      sourcePage: image.sourcePage,
      imageUrl: image.imageUrl
    });
  });
  const presentNames = new Set(manifest.map((item) => item.scenicName));
  for (const item of previousManifest) {
    const absoluteFile = path.join(
      ROOT,
      "app",
      "static",
      item.file.replace(/^\/+/, "")
    );
    if (!presentNames.has(item.scenicName) && fs.existsSync(absoluteFile)) {
      manifest.push(item);
      presentNames.add(item.scenicName);
    }
  }
  manifest.sort((a, b) => a.code.localeCompare(b.code));
  fs.writeFileSync(
    manifestPath,
    JSON.stringify(manifest, null, 2),
    "utf8"
  );
  const attribution = [
    "# 景点图片来源",
    "",
    "以下图片按景点名称从 Wikipedia/Wikimedia Commons 获取并缓存到项目本地。",
    "公开演示使用前请根据各来源页面的许可要求保留署名；商业上线前请重新审核图片授权。",
    "",
    "| 景点 | 来源页面 | 图片文件 |",
    "|---|---|---|"
  ];
  for (const item of manifest) {
    attribution.push(`| ${item.scenicName} | ${item.sourcePage} | \`${item.file}\` |`);
  }
  fs.writeFileSync(
    path.join(OUTPUT_DIR, "ATTRIBUTION.md"),
    attribution.join("\n") + "\n",
    "utf8"
  );
  console.log(`downloaded=${manifest.length} targets=${targets.length}`);
}

await main();

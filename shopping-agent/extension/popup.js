const el = id => document.getElementById(id);
let task;
async function api(route, payload) {
  const {token} = await chrome.storage.session.get("token");
  const response = await fetch("http://127.0.0.1:17868/" + route, {
    method: payload ? "POST" : "GET",
    headers: {Authorization: "Bearer " + token, "Content-Type": "application/json"},
    body: JSON.stringify(payload), redirect: "error"
  });
  if (!response.ok) throw Error(await response.text());
  return response.json();
}

function bind(id, run) {
  el(id).onclick = async () => {
    try { await run(); }
    catch (e) { el("status").textContent = e.message; }
  };
}

async function load() {
  el("job").hidden = true;
  const token = el("key").value.trim();
  if (token) await chrome.storage.session.set({token});
  el("key").value = "";
  task = await api("job");
  el("job").hidden = false;
  el("keywords").textContent = task.keywords;
  el("useWords").checked = false;
  el("fallback").hidden = !task.image || !task.keywords;
  el("upload").hidden = !task.image;
  el("preview").src = task.image ? "data:image/jpeg;base64," + task.image : "";
  el("status").textContent = task.image ? "图搜模式 · 请核对隐私信息" : "关键词模式";
}

bind("load", load);
for (const [id, home, search] of [
  ["tb", "https://www.taobao.com/", "https://s.taobao.com/search?q="],
  ["ali", "https://www.1688.com/", "https://s.1688.com/selloffer/offer_search.htm?keywords="]
]) {
  bind(id, () => chrome.tabs.create({url: task.image && !el("useWords").checked ? home : search + encodeURIComponent(task.keywords)}));
}

// This function runs in an isolated world on the tab selected by the user.
function pageAction(image) {
  if (location.protocol !== "https:" ||
      !/(^|\.)(taobao\.com|tmall\.com|1688\.com)$/.test(location.hostname))
    throw Error("仅支持淘宝、天猫或 1688");
  if (image) {
    const inputs = [...document.querySelectorAll('input[type=file]')].filter(
      i => !i.disabled && /image\/|\.jpg|\.png/i.test(i.accept));
    if (inputs.length !== 1) throw Error("未找到唯一图片入口，请打开图搜框或手动上传");
    const data = Uint8Array.from(atob(image), c => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([data], "product.jpg", {type:"image/jpeg"}));
    inputs[0].files = dt.files;
    inputs[0].dispatchEvent(new Event("change", {bubbles:true}));
    return "已填入图片，请核对页面是否返回图搜结果";
  }

  const rows = new Map();
  for (const a of document.links) {
    if (!/^https:\/\/(?:(?:item\.taobao|detail\.tmall)\.com\/item\.htm\?|detail\.1688\.com\/offer\/\d+\.html)/.test(a.href)) continue;
    const img = a.querySelector("img");
    const row = {url:a.href, text:[a.title, img?.alt, a.innerText].filter(Boolean).join(" ").slice(0,240)};
    if (img?.naturalWidth) {
      try {
        const c = document.createElement("canvas");
        c.width = c.height = 64;
        c.getContext("2d").drawImage(img,0,0,64,64);
        row.thumb = c.toDataURL("image/jpeg").split(",")[1];
      } catch { /* Cross-origin thumbnails may not be readable. */ }
    }
    if (!rows.has(a.href) || row.thumb) rows.set(a.href,row);
    if (rows.size >= 50) break;
  }
  return [...rows.values()];
}

async function execute(upload) {
  const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
  if (task.job !== (await api("job")).job) throw Error("任务已更换，请重新读取");
  if (upload && !confirm("确认将预览图提交到 " + new URL(tab.url).hostname + " 的图搜框？")) return;
  const [{result}] = await chrome.scripting.executeScript({
    target:{tabId:tab.id},func:pageAction,args:[upload ? task.image : ""]
  });
  if (!result) throw Error("请检查平台及图搜入口，必要时手动操作");
  if (upload) el("status").textContent = result;
  else {
    if (!result.length) throw Error("本页未识别到商品详情链接");
    const {count} = await api("collect", {job:task.job,rows:result});
    el("status").textContent = "本次任务累计 " + count + " 条候选，回 WorkBuddy 查看";
  }
}
bind("upload", () => execute(true));
bind("collect", () => execute(false));
chrome.storage.session.get("token").then(({token}) => {
  if (token) el("load").click();
});

(control, shop, count, ...options) => {
  const request = null /*REQUEST*/;
  if (/验证码拦截|请完成验证|请完成安全验证|请完成下方验证|滑动验证|安全校验|人机验证/.test(
      document.title + " " + document.body.innerText.slice(0, 2000))) {
    return {status:request.mode === "add" ? "paused_before_click" : "paused_verify",
      reason:"请在原标签完成平台验证。不要刷新、重试访问或关闭标签。"};
  }
  const stop = reason => ({status: "unconfirmed", reason});
  const visible = el => el instanceof HTMLElement && el.isConnected &&
    el.ownerDocument === document && el.getClientRects().length > 0 &&
    !el.closest('[hidden],[inert],[aria-hidden="true"]') &&
    getComputedStyle(el).visibility === "visible" && getComputedStyle(el).opacity !== "0";
  const clean = value => (value || "").normalize("NFKC").trim().replace(/\s+/g, " ");
  const label = el => clean(el.innerText || el.alt || el.getAttribute("aria-label") || el.title);
  const spec = value => clean(value).replace(/(?:颜色分类|颜色|尺码|尺寸|款式|规格)\s*:/g, "")
    .replace(/[\s,;、]+/g, "");
  const sameProduct = href => {
    const actual = new URL(href);
    const expected = new URL(request.url);
    if (actual.origin !== expected.origin || actual.pathname !== expected.pathname) return false;
    if (request.site === "1688") return true;
    const ids = actual.searchParams.getAll("id");
    return ids.length === 1 && ids[0] === expected.searchParams.get("id");
  };
  if (window.top !== window || location.protocol !== "https:") return stop("页面不符");
  const nodes = [control, shop, count, ...options];
  if (!options.length || new Set(nodes).size !== nodes.length || !nodes.every(visible))
    return stop("缺少可见的商品、店名、数量或规格");
  if (label(shop) !== clean(request.shop)) return stop("店铺不符");
  if (!(count instanceof HTMLInputElement) || !/^\d+$/.test(count.value) ||
      Number(count.value) !== request.quantity) return stop("数量不符");
  if (!spec(request.spec) || spec(options.map(label).join(" ")) !== spec(request.spec))
    return stop("规格不符，请按比价单顺序提供全部选项");

  if (request.mode === "verify") {
    const hosts = request.site === "1688" ? ["cart.1688.com", "trade.1688.com"] :
      ["cart.taobao.com", "cart.tmall.com"];
    if (!hosts.includes(location.hostname)) return stop("请打开购物车或进货单");
    const link = control.closest("a[href]");
    if (!link || !sameProduct(link.href)) return stop("商品链接不符");
    // The smallest ancestor containing both the product link and its quantity
    // must describe one row. Never combine price/attributes from nearby rows.
    let row = link;
    while (row && !row.contains(count)) row = row.parentElement;
    if (!row || row === document.body || row === document.documentElement ||
        !options.every(el => row.contains(el))) return stop("无法核对同一购物车行");
    const quantities = [...row.querySelectorAll("input")].filter(el => visible(el) &&
      ["text","number","tel"].includes(el.type) && /^\d+$/.test(el.value));
    if (quantities.length !== 1 || quantities[0] !== count) return stop("购物车行不唯一");
    let group = row;
    while (group && !group.contains(shop)) group = group.parentElement;
    if (!group || group === document.body || group === document.documentElement)
      return stop("无法核对购物车店铺");
    return {status:"verified", url:request.url, spec:request.spec, quantity:request.quantity};
  }

  if (request.mode !== "add" || !sameProduct(location.href)) return stop("当前商品不符");
  if (Date.now() >= request.until) return stop("加购指令已过期");
  const allowed = request.site === "1688" ? ["加入进货单","加进货单","加入购物车"] : ["加入购物车"];
  if (!allowed.includes(label(control)) ||
      !control.matches('button,a,div,span,[role="button"]') ||
      control.closest('form,[disabled],[aria-disabled="true"],[class*="disabled" i]') ||
      control.querySelector("button,a,input,[role=button]") ||
      control.closest('a[href]:not([href="#"]):not([href=""])') ||
      (control.getAttribute("aria-label") && !allowed.includes(clean(control.getAttribute("aria-label")))))
    return stop("不是可安全识别的加购按钮");
  const selected = el => {
    for (let node = el, level = 0; node && level < 4; node = node.parentElement, level++) {
      if (node.matches('[aria-selected=false],[aria-checked=false],[aria-pressed=false],[disabled],[aria-disabled=true]'))
        return false;
      if (node.matches('[aria-selected=true],[aria-checked=true],[aria-pressed=true],[data-selected=true]') ||
          [...node.classList].some(c => /^(?:is[-_]?|sku[-_]?|tb-)?(?:selected|checked|active)(?:$|--|__)/i.test(c)))
        return label(node) === label(el) || node.children.length === 1;
    }
    return false;
  };
  const skuRow = request.site === "1688" && count.closest('tr,[data-sku-id],[class*="sku-item"]');
  if (skuRow) {
    const active = [...skuRow.parentElement.querySelectorAll("input")].filter(el =>
      visible(el) && ["text","number","tel"].includes(el.type) && Number(el.value) > 0);
    if (active.length !== 1 || active[0] !== count) return stop("进货单含多行数量");
  }
  if (!options.every(el => selected(el) || (skuRow && skuRow.contains(el))))
    return stop("无法证明规格已选中");
  if (count.disabled || /库存不足|已售罄|已下架/.test(document.body.innerText))
    return stop("请检查库存");
  const key = "shopping-agent.cart." + request.attempt;
  try {
    if (sessionStorage.getItem(key)) return stop("该指令已执行，禁止重复加购");
    sessionStorage.setItem(key, "issued");
  } catch { return stop("无法启用防重复检查"); }
  control.click();
  return {status:"clicked_unverified", attempt:request.attempt};
}

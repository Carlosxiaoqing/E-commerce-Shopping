async () => {
  // Read-only function for rc-webmcp.evaluate_script. Never return page text or session URLs.
  const read = () => {
    if (/验证码拦截|请完成验证|请完成安全验证|请完成下方验证|滑动验证|安全校验|人机验证/.test(
        document.title + " " + document.body.innerText.slice(0, 2000))) {
      return {error:"请在当前标签完成平台验证，暂停访问，不刷新重试", status:"paused_checkout"};
    }
    const {protocol, hostname, search} = location;
    const retail = /^(buy|buyout)\.(taobao|tmall)\.com$/.test(hostname);
    const wholesale = /^(trade|order|buy)\.1688\.com$/.test(hostname);
    if (protocol !== "https:" || !(retail || wholesale))
      return {error: "请切换到淘宝、天猫或1688确认订单页"};
    const text = document.body.innerText.replace(/(\d)\s+(?=\d)/g, "$1|").replace(/\s+/g, "");
    if (!/确认订单|确认下单|确认购买|核对订单|填写订单|确认采购/.test(text))
      return {error: "未识别到确认订单页"};
    if (/运费待定|运费待确认|确认运费后|计算中|加载中|请稍候|正在更新|暂不配送|无法配送|不可配送|不支持配送|已失效|库存不足|待商家确认|定金|尾款/.test(text))
      return {error: "订单未就绪或需分阶段付款"};
    if ([...text.matchAll(/共(\d+)(?:种|款)商品/g)].some(m => Number(m[1]) > 1))
      return {error: "请单独核对每个商品"};
    const params = new URLSearchParams(search);
    const id = params.get("x-itemid") || params.get("itemId") || params.get("offerId");
    if (id && !/^\d{1,20}$/.test(id)) return {error: "无法确认单个商品编号"};

    // Match named amounts only. The item row, insurance and discount children
    // are never added to the payable total.
    function money(labels) {
      const re = new RegExp("(?:" + labels + ")(?:[（(]含运费[）)])?[:：]?[−-]?[¥￥]([0-9,]+)(?:\\.(\\d{1,2}))?(?![\\d.,])", "g");
      const values = new Set();
      for (const m of text.matchAll(re)) {
        if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(m[1])) throw Error("金额格式异常");
        values.add(Number(m[1].replaceAll(",", ""))*100 + Number((m[2] || "").padEnd(2,"0")));
      }
      if (values.size > 1) throw Error("同一金额出现多个值，请核对单个商品");
      return values.size ? [...values][0] : null;
    }
    const pay = money("(?<!预估|预计|待定|参考)(?:立即支付|确认支付|支付金额|应付总额|支付总额|应付总计|应付款金额|实际应付|实付金额|实付款|应付款|应付金额|合计应付|应付)");
    // Skip 小计/预估合计/商品合计 and partial totals within store rows.
    const total = money("(?<!预估|商品|店铺|运费|优惠|金额|费用|货品|货款|本店|小|预计)合计");
    if (pay == null || /(?:预估|预计|参考)(?:应付|支付金额|实付|合计)/.test(text)) return {error: "无明确应付金额，请核对结算页"};
    if (total != null && pay !== total) return {error: "合计与应付金额冲突"};
    const freight = money("(?<!退货|预估|预计)(?:运费|配送费|快递费|物流费用)");
    return {
      platform: retail ? "淘宝天猫" : "1688", item_id: id,
      payable: pay, total, goods: money("商品总价|货品总价|货品金额|商品总额"),
      freight: freight ?? (/快递包邮|配送包邮|运费[:：]?(?:包邮|免运费|免费)/.test(text) ? 0 : null),
      discount: money("优惠共减|优惠合计|共优惠|总优惠")
    };
  };
  try {
    const first = read();
    if (first.error) return first;
    await new Promise(resolve => setTimeout(resolve, 800));
    const second = read();
    if (second.error) return second;
    if (JSON.stringify(first) !== JSON.stringify(second)) return {error:"报价变化中，请等结算完成"};
    return {...second, checked_at: new Date().toISOString()};
  } catch {
    return {error:"无法唯一确定订单金额，请人工核对"};
  }
}

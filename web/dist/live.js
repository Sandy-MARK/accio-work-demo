// 国际站生意助手（专家 id 6）接入真实链路 /api/assistant；其他专家与专家团仍是预设演示。
(() => {
  const EXPERT_ID = 6;
  const AGENTS = {
    market: ['市场洞察', '选品与市场判断：RFQ、热卖、准入认证'],
    store: ['店铺分析', '本店经营数据、周报与标杆差距'],
    listing: ['商品发品', '发品规则、类目属性与英文标题'],
    reception: ['客户接待', '接待话术、询盘筛选与买家跟进'],
    ads: ['营销投放', '推广规则、计划数据、调整与诊断'],
  };
  const SUGGESTED = {
    market: ['太阳能庭院灯卖到德国要什么认证？', '最近有哪些太阳能灯的 RFQ？', '结合 Amazon 和国际站，太阳能灯哪些款值得做？'],
    store: ['上周店铺询盘多少，比前一周涨了吗？', '帮我出一份上周的经营周报', '帮我和行业 Top 商家对比，看差在哪'],
    listing: ['标题最多可以写多少个字符？', '太阳能路灯类目有哪些必填属性？', '帮我给 SL-1001 写 3 个英文标题'],
    reception: ['买家嫌贵怎么回？', '过去 7 天有哪些未回复的询盘？', '找出过去 7 天高价值但已读未回的买家，给我跟进话术'],
    ads: ['全站推刚开 3 天，能不能加预算？', '最近两周哪些计划点击高但商机少，帮我诊断一下', '把预算最高的那个计划暂停'],
  };
  const ROLES = { owner: '主账号（老板）', staff: '子账号（业务员，无直通车与消息发送权限）' };
  const MODES = {
    qa: ['FAQ 直答 · 已审核答案', 'green'],
    rag: ['RAG · 依据知识库作答', 'blue'],
    choose: ['FAQ · 请选择问题', 'orange'],
    empty: ['RAG · 知识库无依据', 'gray'],
    tool: ['Tool Use · 实时数据', 'blue'],
    skill: ['Skill · 固定步骤任务', 'violet'],
    react: ['ReAct · 规划 → 执行 → 反思', 'violet'],
    confirm: ['写操作 · 待确认', 'orange'],
    done: ['写操作 · 已处理', 'green'],
    clarify: ['意图澄清', 'orange'],
    ask: ['追问缺失参数', 'orange'],
    switch: ['跨 Agent 切换建议', 'orange'],
    unsupported: ['已识别 · 演示版未接入', 'gray'],
    dispatch: ['分派到同事负责的 Agent', 'gray'],
    out_of_scope: ['超出经营范围', 'gray'],
    refuse: ['前置风控拦截', 'red'],
    denied: ['权限校验未通过', 'red'],
    chitchat: ['能力介绍', 'green'],
    error: ['服务异常', 'red'],
  };
  const NODE = { guard: '风控', rewrite: '改写', intent: '意图', route: '路由', slots: '槽位', permission: '权限', rag: '检索', tool: '工具', skill: 'Skill', react: 'ReAct', generate: '生成', confirm: '确认', post: '后处理' };

  const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch { return null; } };
  const LIVE = { root: null, turns: [], sid: null, agent: store('accio-live-agent') || 'auto', role: store('accio-live-role') || 'owner' };
  if (!store('accio-live-init')) { S.expert = EXPERT_ID; store('accio-live-init', '1'); }

  const baseAction = action;
  const baseGeneric = genericResponse;
  const baseHome = home;
  const clock = () => new Date().toTimeString().slice(0, 8);
  const isLive = () => S.route === 'chat' && S.genericChat && !S.genericTeam && S.expert === EXPERT_ID && LIVE.root === S.lastPrompt;

  function scrollEnd() {
    const box = $('#chat-scroll');
    const last = [...document.querySelectorAll('#chat-scroll .agent-message')].pop();
    if (!box || !last) return;
    const prev = last.previousElementSibling;
    const anchor = prev?.classList.contains('user-message') ? prev : last;
    box.scrollTop = anchor.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - 12;
  }

  async function post(body) {
    const res = await fetch('/api/assistant', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: LIVE.sid, role: LIVE.role, agent: LIVE.agent, ...body }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(data.detail || `HTTP ${res.status}`), { status: res.status });
    return data;
  }

  async function run(turn) {
    try {
      const data = await post(turn.req);
      LIVE.sid = data.session_id;
      Object.assign(turn, data, { state: 'done' });
    } catch (err) {
      turn.state = 'error';
      turn.error = err.status === 429 || err.status === 401 ? err.message : /fetch|HTTP (404|405|50\d)/.test(err.message) ? '服务暂时不可用' : err.message;
    }
    if (isLive()) { render(); scrollEnd(); }
  }

  function push(q, extra = {}, shown = q) {
    const turn = { q: shown, req: { query: q, ...extra }, state: 'loading', time: clock() };
    LIVE.turns.push(turn);
    run(turn);
  }

  // ---------------------------------------------------------------- 渲染
  function inline(text) {
    return text
      .replace(/&amp;nbsp;/g, ' ')
      .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\[(\d+)\]/g, '<sup class="live-cite">$1</sup>');
  }

  function markdown(src) {
    const lines = h(src || '').split('\n');
    const out = [];
    let list = null;
    let table = [];
    const closeList = () => { if (list) out.push(`</${list}>`); list = null; };
    const flushTable = () => {
      if (!table.length) return;
      const rows = table.filter((l) => !/^\|?\s*:?-{2,}/.test(l)).map((l) => l.replace(/^\||\|$/g, '').split('|').map((c) => inline(c.trim())));
      const [head, ...body] = rows;
      out.push(`<div class="live-table"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join('')}</tr></thead><tbody>${body.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
      table = [];
    };
    for (const raw of lines) {
      const line = raw.trim();
      if (line.startsWith('|')) { closeList(); table.push(line); continue; }
      flushTable();
      const bullet = line.match(/^[-*•]\s+(.*)/);
      const numbered = line.match(/^\d+[.、]\s*(.*)/);
      if (bullet || numbered) {
        const tag = bullet ? 'ul' : 'ol';
        if (list !== tag) { closeList(); out.push(`<${tag}>`); list = tag; }
        out.push(`<li>${inline((bullet || numbered)[1])}</li>`);
        continue;
      }
      closeList();
      if (!line) continue;
      const heading = line.match(/^#{1,4}\s+(.*)/);
      if (heading) out.push(`<h4>${inline(heading[1])}</h4>`);
      else if (line.startsWith('&gt;')) out.push(`<blockquote>${inline(line.replace(/^&gt;\s*/, ''))}</blockquote>`);
      else out.push(`<p>${inline(line)}</p>`);
    }
    closeList();
    flushTable();
    return out.join('');
  }

  const cell = (v) => h(v === null || v === undefined ? '' : String(v));

  function block(b, i, j) {
    if (b.type === 'table') {
      return `<div class="live-block"><h5>${h(b.title)}</h5><div class="live-table"><table><thead><tr>${b.columns.map((c) => `<th>${h(c)}</th>`).join('')}</tr></thead>` +
        `<tbody>${b.rows.map((r) => `<tr>${r.map((c) => `<td>${cell(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${b.note ? `<small class="live-note">${h(b.note)}</small>` : ''}</div>`;
    }
    if (b.type === 'confirm') {
      const fields = b.fields.filter(([, v]) => v).map(([k, v]) => `<div class="live-field"><span>${h(k)}</span><div>${h(v)}</div></div>`).join('');
      const actions = b.status === 'pending'
        ? `<div class="live-confirm-actions"><button class="live-btn primary" data-action="live-confirm|${i}|${j}|1">确认执行</button><button class="live-btn" data-action="live-confirm|${i}|${j}|0">取消</button></div>`
        : `<div class="live-confirm-state">${b.status === 'loading' ? '处理中…' : b.status === 'cancelled' ? '已取消' : b.status === 'failed' ? '执行失败' : '已确认并执行'}</div>`;
      return `<div class="live-confirm"><h5>${icon('shield', true)}${h(b.title || '写操作确认')}</h5>${fields}${actions}</div>`;
    }
    if (b.type === 'cards') {
      return `<div class="live-block"><h5>${h(b.title)}</h5>${b.items.map((it) => `<div class="live-card">${Object.entries(it).map(([k, v]) =>
        `<div class="live-field ${k === '跟进话术' ? 'script' : ''}"><span>${h(k)}</span><div>${h(v)}</div></div>`).join('')}</div>`).join('')}</div>`;
    }
    if (b.type === 'progress') {
      return `<div class="live-block live-progress"><h5>${h(b.title)}</h5><ol>${b.steps.map((st) => `<li class="${st.status}">${h(st.name)}</li>`).join('')}</ol></div>`;
    }
    if (b.type === 'report') {
      const findings = (b.findings || []).map((f) => `<li><b>${h(f.title)}</b>${h(f.detail)}</li>`).join('');
      const actions = (b.actions || []).map((a) => `<li><b>${h(a.action)}</b>${a.impact ? `<span>预期：${h(a.impact)}</span>` : ''}${a.agent ? `<em>${h(a.agent)}</em>` : ''}</li>`).join('');
      return `<div class="live-report"><h4>${h(b.title)}</h4>` +
        (b.summary?.length ? `<div class="live-report-sec"><h5>结论摘要</h5><ul>${b.summary.map((x) => `<li>${h(x)}</li>`).join('')}</ul></div>` : '') +
        (findings ? `<div class="live-report-sec"><h5>问题定位</h5><ul class="findings">${findings}</ul></div>` : '') +
        (actions ? `<div class="live-report-sec"><h5>行动建议</h5><ol class="actions">${actions}</ol></div>` : '') +
        (b.notes ? `<small class="live-note">${h(b.notes)}</small>` : '') + `</div>`;
    }
    return '';
  }

  function sources(t) {
    if (!t.sources?.length) return '';
    return `<div class="live-sources"><h5>来源</h5><ol>${t.sources.map((s) =>
      `<li><span class="live-cite">${s.n}</span><b>${h(s.doc_name)}</b> v${s.version}<small>${h(s.kind)} · ${h(s.locator)}${s.score != null ? ` · 相关分 ${s.score}` : ''}</small></li>`).join('')}</ol></div>`;
  }

  function trace(t) {
    const tr = t.trace;
    if (!tr) return '';
    const steps = tr.steps.map((s) => `<li class="${s.status || ''}"><span class="live-node">${NODE[s.node] || s.node}</span><div><b>${h(s.title)}</b>` +
      `${s.ms != null ? `<em>${s.ms} ms</em>` : ''}${s.model ? `<em>${h(s.model)}</em>` : ''}<p>${h(s.detail || '')}</p></div></li>`).join('');
    const usage = tr.usage?.calls ? ` · 大模型 ${tr.usage.calls} 次 · ${tr.usage.input_tokens + tr.usage.output_tokens} tokens` : '';
    return `<details class="live-trace"><summary>查看链路（${tr.steps.length} 步 · ${(tr.ms / 1000).toFixed(1)} 秒${usage}${tr.mock ? ' · 模拟模式' : ''}）</summary><ol>${steps}</ol></details>`;
  }

  function chips(i, list) {
    if (!list?.length) return '';
    return `<div class="live-chips">${list.map((o, j) => `<button class="live-chip" data-action="live-opt|${i}|${j}">${h(o.label)}</button>`).join('')}</div>`;
  }

  function header(t) {
    const [label, tone] = MODES[t.mode] || ['回复', 'gray'];
    const who = t.agent_name ? `<span class="live-agent">${t.dispatched ? '由' : ''} <b>${h(t.agent_name)} Agent</b> ${t.dispatched ? '为你处理' : ''}</span>` : '';
    const intent = t.intent ? `<span class="live-intent">${h(t.intent.code)} ${h(t.intent.name)}</span>` : '';
    return `<div class="live-head">${who}${intent}<span class="live-mode ${tone}">${label}${t.unreranked ? ' · 未经重排' : ''}</span></div>`;
  }

  function controls() {
    const agents = [['auto', '自动分派'], ...Object.entries(AGENTS).map(([k, v]) => [k, v[0]])];
    return `<div class="live-bar"><label>Agent <select id="live-agent">${agents.map(([k, v]) => `<option value="${k}" ${k === LIVE.agent ? 'selected' : ''}>${v}</option>`).join('')}</select></label>` +
      `<label>账号 <select id="live-role">${Object.entries(ROLES).map(([k, v]) => `<option value="${k}" ${k === LIVE.role ? 'selected' : ''}>${v}</option>`).join('')}</select></label>` +
      `<span class="live-demo-tag">演示店铺：明川户外照明 · 数据为虚构</span></div>`;
  }

  function body(t, i) {
    const head = i === 0 ? controls() : '';
    if (t.state === 'loading') return `${head}<p class="live-loading"><span></span>${t.req.confirm ? '正在执行并回查…' : '正在理解问题并分派 Agent…'}</p>`;
    if (t.state === 'error') {
      return `${head}<div class="live-error">${h(t.error)}<button class="live-chip" data-action="live-retry|${i}">重试</button></div>` +
        `<p class="live-hint">服务不可用时，可以先看 <a href="replays.html" target="_blank">示例对话</a>，那里保存了每个 Agent 的真实运行结果与链路。</p>`;
    }
    return head + header(t) + (t.answer ? `<div class="live-answer">${markdown(t.answer)}</div>` : '') +
      (t.blocks || []).map((b, j) => block(b, i, j)).join('') + chips(i, t.options) + sources(t) + trace(t);
  }

  function userBubble(q) {
    return `<div class="user-message"><div class="row"><span>${h(profile.name)}</span><span class="user-avatar" style="width:28px;height:28px">${h(profile.name[0])}</span></div><div class="user-bubble">${h(q)}</div></div>`;
  }

  genericResponse = function () {
    if (!isLive() || !LIVE.turns.length) return baseGeneric();
    return LIVE.turns.map((t, i) => (i ? userBubble(t.q) : '') + agentMessage(S.expert, body(t, i), t.time).replace(`昨天 ${t.time}`, t.time)).join('');
  };

  home = function () {
    const html = baseHome();
    if (S.expert !== EXPERT_ID || (S.sideTeam && S.team !== null) || S.expertPicker) return html;
    const cards = Object.entries(AGENTS).map(([k, [name, desc]]) =>
      `<article class="live-agent-card ${LIVE.agent === k ? 'selected' : ''}"><header><b>${name}</b><button data-action="live-pick|${k}">${LIVE.agent === k ? '已选择' : '选择'}</button></header><p>${desc}</p>` +
      `${SUGGESTED[k].map((q, j) => `<button class="live-suggest" data-action="live-suggest|${k}|${j}">${h(q)}</button>`).join('')}</article>`).join('');
    const panel = `<section class="live-home"><div class="live-home-head"><div><b>国际站生意助手 · 5 个业务 Agent</b>` +
      `<span>当前：${LIVE.agent === 'auto' ? '未选择，由意图识别自动分派' : `${AGENTS[LIVE.agent][0]}（<a data-action="live-pick|auto">改为自动分派</a>）`}</span></div>` +
      `<span class="live-demo-tag">演示店铺：明川户外照明 · 数据为虚构</span></div><div class="live-agent-grid">${cards}</div>` +
      `<p class="live-home-foot">也可以直接输入任何问题。超出 5 个 Agent 的问题会说明能力边界，属于同事负责的 Agent 会提示分派。</p></section>`;
    return html.replace('home fade-in', 'home fade-in live-home-page').replace('<div class="disclaimer">', panel + '<div class="disclaimer">');
  };

  // ---------------------------------------------------------------- 交互
  action = async function (a, el) {
    const [name, v, w, x] = a.split('|');
    if (name === 'live-pick') {
      LIVE.agent = v;
      store('accio-live-agent', v);
      render();
      return;
    }
    if (name === 'live-suggest') {
      const input = $('#prompt');
      if (input) { input.value = SUGGESTED[v][+w]; S.prompt = input.value; $('.send-btn')?.classList.add('ready'); input.focus(); }
      return;
    }
    if (name === 'live-opt') {
      const o = LIVE.turns[+v].options[+w];
      if (o.agent) { LIVE.agent = o.agent; store('accio-live-agent', o.agent); }
      push(o.query, { intent: o.intent || null, agent: o.agent || LIVE.agent }, o.label.startsWith('继续') || o.intent || o.agent ? o.label : o.query);
      render();
      scrollEnd();
      return;
    }
    if (name === 'live-confirm') {
      const t = LIVE.turns[+v];
      const b = t.blocks[+w];
      if (b.status !== 'pending') return;
      b.status = 'loading';
      const accept = x === '1';
      const turn = { q: accept ? '确认执行' : '取消', req: { confirm: { id: b.id, accept } }, state: 'loading', time: clock() };
      LIVE.turns.push(turn);
      render();
      scrollEnd();
      await run(turn);
      b.status = turn.confirm_result || (turn.state === 'error' ? 'failed' : accept ? 'done' : 'cancelled');
      if (isLive()) { render(); scrollEnd(); }
      return;
    }
    if (name === 'live-retry') {
      const t = LIVE.turns[+v];
      t.state = 'loading';
      render();
      run(t);
      return;
    }
    if (name === 'send' && v === 'chat' && isLive()) {
      const input = $('#chat-prompt');
      const text = input?.value.trim() || '';
      if (!text) { toast('请先输入问题'); input?.focus(); return; }
      input.value = '';
      push(text);
      render();
      scrollEnd();
      return;
    }
    const text = name === 'send' && v === 'home' ? $('#prompt')?.value.trim() || '' : '';
    await baseAction(a, el);
    if (text && S.route === 'chat' && S.genericChat && !S.genericTeam && S.expert === EXPERT_ID) {
      LIVE.root = S.lastPrompt;
      LIVE.turns = [];
      LIVE.sid = null;
      push(S.lastPrompt);
      render();
    }
  };

  document.addEventListener('change', (e) => {
    if (e.target.id === 'live-role') {
      LIVE.role = e.target.value;
      store('accio-live-role', LIVE.role);
      toast(`之后的操作按「${ROLES[LIVE.role]}」的权限执行`);
    }
    if (e.target.id === 'live-agent') {
      LIVE.agent = e.target.value;
      store('accio-live-agent', LIVE.agent);
      toast(LIVE.agent === 'auto' ? '之后的问题由意图识别自动分派' : `之后的问题交给「${AGENTS[LIVE.agent][0]}」Agent`);
    }
  });

  if (S.route === 'home') render();
})();

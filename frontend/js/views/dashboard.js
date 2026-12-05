const ViewDashboard = {
  emits: ["msg"],
  data() {
    return { stats: {}, meta: null, lime: null };
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    async reload() {
      try {
        const [d, m, l] = await Promise.all([
          BarkApi.dashboard(),
          BarkApi.meta(),
          BarkApi.limeOverview().catch(() => ({ data: null })),
        ]);
        this.stats = d.data || {};
        this.meta = m;
        this.lime = l.data || null;
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
  },
  template: `
  <div>
    <div class="flow-chain">
      <span>浸灰计时</span><span class="sep">→</span>
      <span>生皮入池</span><span class="sep">→</span>
      <span>浸酸测值</span><span class="sep">→</span>
      <span>鞣液封存</span><span class="sep">→</span>
      <span>投剂开鼓</span><span class="sep">→</span>
      <span>厚度检选</span><span class="sep">→</span>
      <span>成革库位</span><span class="sep">→</span>
      <span>裁样发运</span>
    </div>
    <div class="panel">
      <h3>台账概览</h3>
      <div class="stat-grid">
        <div class="stat-card"><div class="num">{{ stats.hide_lots || 0 }}</div><div class="lbl">生皮批次</div></div>
        <div class="stat-card"><div class="num">{{ stats.pools || 0 }}</div><div class="lbl">入池单</div></div>
        <div class="stat-card"><div class="num">{{ (lime && lime.counts.lime_cards) || stats.lime_cards || 0 }}</div><div class="lbl">浸灰卡</div></div>
        <div class="stat-card"><div class="num">{{ (lime && lime.counts.dose_started) || stats.lime_dose_started || 0 }}</div><div class="lbl">已投剂开鼓</div></div>
        <div class="stat-card"><div class="num">{{ stats.sealed_recipes || 0 }}</div><div class="lbl">已封存配方</div></div>
        <div class="stat-card"><div class="num">{{ stats.formal_batches || 0 }}</div><div class="lbl">正式结批</div></div>
        <div class="stat-card"><div class="num">{{ stats.passed_gauge || 0 }}</div><div class="lbl">合格检厚</div></div>
        <div class="stat-card"><div class="num">{{ stats.cut_orders || 0 }}</div><div class="lbl">发运单</div></div>
      </div>
      <button class="btn" style="margin-top:12px" @click="reload">刷新</button>
    </div>

    <div class="panel" v-if="lime">
      <h3>浸灰钟点看板 · 总览只核钟示警，不代签开鼓</h3>
      <p style="font-size:0.85rem;line-height:1.7;color:#cbbfa6">
        口径 {{ lime.correctness_path }} 路径：浸灰钟点未满禁止投鞣剂开鼓；
        争用键「{{ lime.contention_key }}」。以下状态全部来自服务端权威钟点，
        总览页没有任何代签/开鼓写操作；投剂开鼓须到「浸灰计时」或「鞣槽开鼓」页过闸。
      </p>
      <table class="data">
        <thead><tr><th>浸灰卡</th><th>槽</th><th>规定(h)</th><th>已浸(h)</th><th>钟点</th><th>投剂卡</th><th>投剂闸</th></tr></thead>
        <tbody>
          <tr v-for="c in lime.cards" :key="c.id">
            <td>{{ c.card_code }}</td>
            <td>{{ c.vat_code }}</td>
            <td>{{ c.required_hours }}</td>
            <td>{{ c.elapsed_hours }}</td>
            <td><span class="tag" :class="c.clock_full ? 'ok' : 'bad'">{{ c.clock_full ? '钟满' : '浸灰钟点未满' }}</span></td>
            <td>
              <template v-for="d in lime.dose_cards" :key="d.id">
                <span v-if="d.lime_card_id === c.id">{{ d.dose_card_code }}</span>
              </template>
              <span v-if="!lime.dose_cards.some(d => d.lime_card_id === c.id)">—</span>
            </td>
            <td>
              <template v-for="d in lime.dose_cards" :key="'g'+d.id">
                <span v-if="d.lime_card_id === c.id" class="tag" :class="d.status==='已投剂开鼓' ? 'ok' : (d.can_dose ? 'ok' : 'bad')">
                  {{ d.status === '已投剂开鼓' ? '已开鼓' : (d.can_dose ? '可投' : '未满禁投') }}
                </span>
              </template>
            </td>
          </tr>
          <tr v-if="!lime.cards.length"><td colspan="7" style="text-align:center;color:#8a9468">暂无浸灰卡</td></tr>
        </tbody>
      </table>
    </div>

    <div class="panel" v-if="meta">
      <h3>系统元信息</h3>
      <p style="font-size:0.88rem;line-height:1.7;color:#e8dcc8">
        {{ meta.name }} · {{ meta.domain }} / {{ meta.subdomain }}<br/>
        端口 {{ meta.port }} · 不变量：{{ (meta.invariants||[]).join('；') }}
      </p>
    </div>
  </div>
  `,
};

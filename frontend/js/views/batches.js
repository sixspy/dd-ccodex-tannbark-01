/* 鞣槽页（tb_f01 / tannbark-01）：
 * 鞣制开鼓 + 浸灰钟点闸。投剂按钮是否可点只认服务端下发的 can_dose /
 * clock_full；浸灰钟点未满时渲染红色「浸灰钟点未满·禁投」，绝不刷成假绿。 */
const ViewBatches = {
  props: { canWrite: Boolean },
  emits: ["msg"],
  data() {
    return {
      batches: [],
      vats: [],
      recipes: [],
      pools: [],
      limeCards: [],
      doseCards: [],
      busyDose: "",
      form: {
        batch_code: "",
        vat_id: null,
        recipe_id: null,
        pool_id: null,
        lime_card_id: null,
        head_in: 30,
        note: "",
      },
    };
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    async reload() {
      try {
        const [b, v, r, p, lc, dc] = await Promise.all([
          BarkApi.batches(),
          BarkApi.vats(),
          BarkApi.recipes(),
          BarkApi.pools(),
          BarkApi.limeCards(),
          BarkApi.limeDoseCards(),
        ]);
        this.batches = b.items || [];
        this.vats = v.items || [];
        this.recipes = r.items || [];
        this.pools = p.items || [];
        this.limeCards = lc.items || [];
        this.doseCards = dc.items || [];
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async openBatch() {
      try {
        await BarkApi.batchOpen({
          ...this.form,
          vat_id: Number(this.form.vat_id),
          recipe_id: Number(this.form.recipe_id),
          pool_id: this.form.pool_id ? Number(this.form.pool_id) : null,
          lime_card_id: this.form.lime_card_id ? Number(this.form.lime_card_id) : null,
          head_in: Number(this.form.head_in),
        });
        this.$emit("msg", "鞣制场次已开（浸灰钟闸已核验）");
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async closeBatch(id, mode) {
      try {
        await BarkApi.batchClose(id, mode);
        this.$emit("msg", mode === "formal" ? "正式结批完成" : "临时结批完成");
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    /* 鞣槽页投剂开鼓：唯一依据是服务端 readiness（d.can_dose） */
    async startDose(d) {
      this.busyDose = d.dose_card_code;
      try {
        const r = await BarkApi.limeDoseStart(d.dose_card_code);
        this.$emit(
          "msg",
          `浸灰钟点已满且同窗核验通过，投鞣剂开鼓成功：${r.batch.batch_code}`
        );
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
        await this.reload();
      } finally {
        this.busyDose = "";
      }
    },
    gateClass(d) {
      if (d.status === "已投剂开鼓") return "ok";
      return d.can_dose ? "ok" : "bad";
    },
    gateText(d) {
      if (d.status === "已投剂开鼓") return "已投剂开鼓";
      if (d.can_dose) return "钟点已满·可投";
      return "浸灰钟点未满·禁投";
    },
    selectedLimeHint() {
      const c = this.limeCards.find((x) => x.id === Number(this.form.lime_card_id));
      if (!c) return "";
      return c.clock_full
        ? `所选浸灰卡 ${c.card_code} 钟点已满（${c.elapsed_hours}/${c.required_hours}h）`
        : `所选浸灰卡 ${c.card_code} 浸灰钟点未满（${c.elapsed_hours}/${c.required_hours}h，差 ${c.remaining_hours}h），开鼓将被服务端拒绝`;
    },
  },
  template: `
  <div>
    <div class="panel">
      <h3>鞣槽 · 浸灰投剂卡钟点闸（tb_f01）</h3>
      <table class="data">
        <thead><tr>
          <th>浸灰投剂卡</th><th>鞣槽</th><th>鞣剂</th><th>正式开鼓场次</th>
          <th>浸灰钟(已浸/规定)</th><th>闸口状态</th><th>服务端判定依据</th><th>投剂开鼓</th>
        </tr></thead>
        <tbody>
          <tr v-for="d in doseCards" :key="d.id">
            <td>{{ d.dose_card_code }}</td>
            <td>{{ d.vat_code || d.vat_id }}</td>
            <td>{{ d.agent_name || d.agent_code }} {{ d.dose_pct }}%</td>
            <td>{{ d.batch_code }}</td>
            <td>{{ d.elapsed_hours }} / {{ d.required_hours }} h</td>
            <td><span class="tag" :class="gateClass(d)">{{ gateText(d) }}</span></td>
            <td style="font-size:0.78rem;max-width:280px;color:#cbbfa6">{{ d.reason }}</td>
            <td>
              <button class="btn"
                :disabled="!canWrite || busyDose === d.dose_card_code || d.status !== '待投剂' || !d.can_dose"
                :title="d.reason"
                @click="startDose(d)">投鞣剂开鼓</button>
            </td>
          </tr>
          <tr v-if="!doseCards.length"><td colspan="8" style="text-align:center;color:#8a9468">
            暂无浸灰投剂卡，请先在「浸灰计时」页开钟并登记投剂卡</td></tr>
        </tbody>
      </table>
      <p class="hint-line">红/绿状态与按钮禁用均绑定服务端 can_dose：浸灰钟点未满时鞣槽页只显示红色「浸灰钟点未满·禁投」，不会刷成可投假绿；同卡并发由争用键「浸灰投剂卡」拦截双成。</p>
    </div>

    <div class="panel">
      <h3>鞣制场次</h3>
      <table class="data">
        <thead><tr><th>场次</th><th>槽</th><th>配方</th><th>封存</th><th>头数</th><th>状态</th><th>正式</th><th></th></tr></thead>
        <tbody>
          <tr v-for="b in batches" :key="b.id">
            <td>{{ b.batch_code }}</td><td>{{ b.vat_code }}</td><td>{{ b.recipe_code }}</td>
            <td><span class="tag" :class="b.sealed?'ok':''">{{ b.sealed?'配方已封':'草案' }}</span></td>
            <td>{{ b.head_in }}</td><td>{{ b.status }}</td>
            <td><span class="tag" :class="b.formal_close?'ok':''">{{ b.formal_close?'是':'否' }}</span></td>
            <td>
              <button class="btn" v-if="canWrite && b.status==='鞣制中'" @click="closeBatch(b.id,'formal')">正式结批</button>
              <button class="btn btn-ghost" v-if="canWrite && b.status==='鞣制中' && !b.sealed" @click="closeBatch(b.id,'informal')">临时结批</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel" v-if="canWrite">
      <h3>开鞣场次（鞣制开鼓服务端同样核验浸灰钟）</h3>
      <div class="row">
        <label>场次号<input v-model="form.batch_code"/></label>
        <label>鞣槽<select v-model="form.vat_id"><option :value="null">选择</option>
          <option v-for="v in vats" :key="v.id" :value="v.id">{{ v.vat_code }}</option></select></label>
        <label>配方<select v-model="form.recipe_id"><option :value="null">选择</option>
          <option v-for="r in recipes" :key="r.id" :value="r.id">{{ r.recipe_code }}</option></select></label>
        <label>入池<select v-model="form.pool_id"><option :value="null">可选</option>
          <option v-for="p in pools" :key="p.id" :value="p.id">{{ p.entry_code }}</option></select></label>
        <label>浸灰卡<select v-model="form.lime_card_id"><option :value="null">不关联</option>
          <option v-for="c in limeCards" :key="c.id" :value="c.id">
            {{ c.card_code }}（{{ c.clock_full ? '钟满' : '浸灰钟点未满' }}）
          </option></select></label>
        <label>头数<input type="number" v-model.number="form.head_in"/></label>
        <button class="btn" @click="openBatch">开场</button>
      </div>
      <p class="hint-line" v-if="selectedLimeHint()" :class="form.lime_card_id && limeCards.find(x=>x.id===Number(form.lime_card_id) && x.clock_full) ? 'hint-ok' : 'hint-bad'">{{ selectedLimeHint() }}</p>
    </div>
  </div>
  `,
};

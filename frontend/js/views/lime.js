/* tb_f01 / tannbark-01 · 浸灰计时页（主链路起手页）
 * 口径：浸灰钟点未满禁投鞣剂开鼓（甲路径：钟验与正式写入同事务）。
 * 本页所有「可投」状态只吃服务端 /api/lime 下发的 can_dose / clock_full，
 * 绝不在浏览器里用槽态/池态把未满刷成假绿。 */
const ViewLime = {
  emits: ["msg", "nav"],
  props: { canWrite: Boolean },
  data() {
    return {
      cards: [],
      doseCards: [],
      pools: [],
      recipes: [],
      busy: false,
      cardForm: {
        card_code: "",
        pool_id: null,
        required_hours: 24,
        started_offset_hours: 0,
        note: "",
      },
      doseForm: {
        dose_card_code: "",
        lime_card_id: null,
        batch_code: "",
        recipe_id: null,
        head_in: 30,
        agent_code: "QT",
        agent_name: "栲胶",
        dose_pct: 20,
        note: "",
      },
      agents: [
        { code: "QT", name: "栲胶" },
        { code: "CH", name: "铬鞣剂" },
        { code: "WT", name: "白鞣" },
        { code: "AL", name: "铝鞣" },
        { code: "SY", name: "合成鞣" },
      ],
    };
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    async reload() {
      try {
        const [c, d, p, r] = await Promise.all([
          BarkApi.limeCards(),
          BarkApi.limeDoseCards(),
          BarkApi.pools(),
          BarkApi.recipes(),
        ]);
        this.cards = c.items || [];
        this.doseCards = d.items || [];
        this.pools = p.items || [];
        this.recipes = r.items || [];
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async createCard() {
      try {
        await BarkApi.limeCardCreate({
          card_code: this.cardForm.card_code,
          pool_id: Number(this.cardForm.pool_id),
          required_hours: Number(this.cardForm.required_hours),
          started_offset_hours:
            this.cardForm.started_offset_hours === "" || this.cardForm.started_offset_hours == null
              ? null
              : Number(this.cardForm.started_offset_hours),
          note: this.cardForm.note,
        });
        this.$emit("msg", "浸灰卡已开，浸灰钟起算");
        this.cardForm.card_code = "";
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async createDose() {
      try {
        const agent = this.agents.find((a) => a.code === this.doseForm.agent_code) || {};
        await BarkApi.limeDoseCreate({
          dose_card_code: this.doseForm.dose_card_code,
          lime_card_id: Number(this.doseForm.lime_card_id),
          batch_code: this.doseForm.batch_code,
          recipe_id: Number(this.doseForm.recipe_id),
          head_in: Number(this.doseForm.head_in),
          agent_code: this.doseForm.agent_code,
          agent_name: agent.name || this.doseForm.agent_name,
          dose_pct: Number(this.doseForm.dose_pct),
          note: this.doseForm.note,
        });
        this.$emit("msg", "浸灰投剂卡已登记（待投剂），钟点核验通过后方可开鼓");
        this.doseForm.dose_card_code = "";
        this.doseForm.batch_code = "";
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async startDose(d) {
      this.busy = true;
      try {
        const r = await BarkApi.limeDoseStart(d.dose_card_code);
        this.$emit(
          "msg",
          `浸灰钟核验同窗通过，已同事务正式开鼓投剂：${r.batch.batch_code}（投剂戳 ${r.dose_card.dose_at}）`
        );
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
        await this.reload();
      } finally {
        this.busy = false;
      }
    },
    goTanningPage() {
      this.$emit("nav", "batches");
    },
    gateClass(d) {
      if (d.status === "已投剂开鼓") return "ok";
      return d.can_dose ? "ok" : "bad";
    },
    gateText(d) {
      if (d.status === "已投剂开鼓") return "已投剂开鼓";
      if (d.can_dose) return "钟满·可投";
      return "浸灰钟点未满·禁投";
    },
  },
  template: `
  <div>
    <div class="panel gate-banner">
      <h3>浸灰计时 · 主链路门禁（tannbark-01）</h3>
      <p style="line-height:1.8;margin:6px 0">
        口径写死【甲路径】：<b>浸灰钟点核验</b>与<b>正式开鼓投剂写入</b>捆进同一数据库事务，
        钟点未满即拒、事务回滚，正式区不增行。浸灰钟与投剂戳同一窗口。
        争用键：<span class="tag wait">浸灰投剂卡</span>（并发双请求只许一成）。
      </p>
      <button class="btn btn-ghost" @click="goTanningPage">核完浸灰钟，前往鞣槽页核槽 →</button>
      <button class="btn btn-ghost" @click="reload">刷新钟点</button>
    </div>

    <div class="panel">
      <h3>浸灰钟点卡（权威钟面）</h3>
      <table class="data">
        <thead><tr>
          <th>浸灰卡</th><th>入池单</th><th>槽</th><th>规定(h)</th><th>已浸(h)</th>
          <th>剩余(h)</th><th>钟点判定</th><th>卡状态</th>
        </tr></thead>
        <tbody>
          <tr v-for="c in cards" :key="c.id">
            <td>{{ c.card_code }}</td>
            <td>{{ c.entry_code }}</td>
            <td>{{ c.vat_code }}</td>
            <td>{{ c.required_hours }}</td>
            <td>{{ c.elapsed_hours }}</td>
            <td>{{ c.remaining_hours }}</td>
            <td>
              <span class="tag" :class="c.clock_full ? 'ok' : 'bad'">
                {{ c.clock_full ? '钟点已满' : '浸灰钟点未满' }}
              </span>
            </td>
            <td>{{ c.status }}</td>
          </tr>
          <tr v-if="!cards.length"><td colspan="8" style="text-align:center;color:#8a9468">暂无浸灰卡</td></tr>
        </tbody>
      </table>
    </div>

    <div class="panel" v-if="canWrite">
      <h3>开浸灰钟</h3>
      <div class="row">
        <label>浸灰卡号<input v-model="cardForm.card_code" placeholder="LIME-TB01-XX"/></label>
        <label>入池单<select v-model="cardForm.pool_id"><option :value="null">选择</option>
          <option v-for="p in pools" :key="p.id" :value="p.id">{{ p.entry_code }}（{{ p.vat_code }}）</option>
        </select></label>
        <label>规定钟点(h)<input type="number" step="0.1" v-model.number="cardForm.required_hours"/></label>
        <label>钟起算于N小时前<input type="number" step="0.5" v-model.number="cardForm.started_offset_hours"/></label>
        <label>备注<input v-model="cardForm.note"/></label>
        <button class="btn" @click="createCard">开钟</button>
      </div>
    </div>

    <div class="panel">
      <h3>浸灰投剂卡（争用键 · 钟点闸）</h3>
      <table class="data">
        <thead><tr>
          <th>投剂卡</th><th>浸灰卡</th><th>鞣剂</th><th>正式场次</th>
          <th>钟点(已浸/规定 h)</th><th>闸口状态</th><th>判定依据</th><th>操作</th>
        </tr></thead>
        <tbody>
          <tr v-for="d in doseCards" :key="d.id">
            <td>{{ d.dose_card_code }}</td>
            <td>{{ d.lime_card_code }}</td>
            <td>{{ d.agent_name || d.agent_code }} {{ d.dose_pct }}%</td>
            <td>{{ d.batch_code }}</td>
            <td>{{ d.elapsed_hours }} / {{ d.required_hours }}</td>
            <td><span class="tag" :class="gateClass(d)">{{ gateText(d) }}</span></td>
            <td style="font-size:0.78rem;max-width:260px;color:#cbbfa6">{{ d.reason }}</td>
            <td>
              <button class="btn"
                :disabled="!canWrite || busy || d.status !== '待投剂' || !d.can_dose"
                :title="d.reason"
                @click="startDose(d)">核验并投剂开鼓</button>
            </td>
          </tr>
          <tr v-if="!doseCards.length"><td colspan="8" style="text-align:center;color:#8a9468">暂无浸灰投剂卡</td></tr>
        </tbody>
      </table>
      <p class="hint-line">按钮禁用条件完全来自服务端 can_dose：浸灰钟点未满时鞣槽页/本页一律不得出现可投绿；并发同卡由「浸灰投剂卡」争用闸保证只成一次。</p>
    </div>

    <div class="panel" v-if="canWrite">
      <h3>登记浸灰投剂卡</h3>
      <div class="row">
        <label>投剂卡号<input v-model="doseForm.dose_card_code" placeholder="LDOSE-TB01-XX"/></label>
        <label>浸灰卡<select v-model="doseForm.lime_card_id"><option :value="null">选择</option>
          <option v-for="c in cards" :key="c.id" :value="c.id">{{ c.card_code }}（{{ c.clock_full ? '已满' : '未满' }}）</option>
        </select></label>
        <label>正式场次号<input v-model="doseForm.batch_code" placeholder="TAN-TB01-XX"/></label>
        <label>配方<select v-model="doseForm.recipe_id"><option :value="null">选择</option>
          <option v-for="r in recipes" :key="r.id" :value="r.id">{{ r.recipe_code }}{{ r.sealed ? '（已封存）' : '（草案）' }}</option>
        </select></label>
        <label>鞣剂<select v-model="doseForm.agent_code">
          <option v-for="a in agents" :key="a.code" :value="a.code">{{ a.name }}（{{ a.code }}）</option>
        </select></label>
        <label>比例%<input type="number" step="0.1" v-model.number="doseForm.dose_pct"/></label>
        <label>头数<input type="number" v-model.number="doseForm.head_in"/></label>
        <button class="btn" @click="createDose">登记投剂卡</button>
      </div>
    </div>
  </div>
  `,
};

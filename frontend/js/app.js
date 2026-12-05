const { createApp, ref, computed } = Vue;

createApp({
  components: {
    ViewDashboard,
    ViewLime,
    ViewHides,
    ViewPickle,
    ViewSeal,
    ViewBatches,
    ViewGauge,
    ViewBins,
    ViewShip,
    ViewStubs,
    ViewHandbook,
  },
  setup() {
    const user = ref(null);
    const page = ref("dashboard");
    const msg = ref("");
    const loginForm = ref({ username: "tanner", password: "bark-demo" });

    // 页序：总览为家；工序文书按「浸灰计时」起手，再核鞣槽开鼓
    const pages = [
      { id: "dashboard", name: "总览", step: 0 },
      { id: "lime", name: "浸灰计时", step: 1 },
      { id: "hides", name: "生皮入池", step: 2 },
      { id: "pickle", name: "浸酸测值", step: 3 },
      { id: "seal", name: "鞣液封存", step: 4 },
      { id: "batches", name: "鞣槽开鼓", step: 5 },
      { id: "gauge", name: "厚度检选", step: 6 },
      { id: "bins", name: "成革库位", step: 7 },
      { id: "ship", name: "裁样发运", step: 8 },
      { id: "stubs", name: "外设空桩", step: 9 },
      { id: "handbook", name: "工艺手册", step: 10 },
    ];

    const canWrite = computed(() => user.value && user.value.role !== "只读");

    async function tryMe() {
      if (!BarkApi.getToken()) return;
      try {
        const r = await BarkApi.me();
        user.value = r.user;
      } catch (_) {
        BarkApi.setToken("");
        user.value = null;
      }
    }

    async function doLogin() {
      msg.value = "";
      try {
        const r = await BarkApi.login(loginForm.value.username, loginForm.value.password);
        BarkApi.setToken(r.token);
        user.value = r.user;
      } catch (e) {
        msg.value = e.message;
      }
    }

    async function doLogout() {
      try {
        await BarkApi.logout();
      } catch (_) {}
      BarkApi.setToken("");
      user.value = null;
    }

    function onMsg(t) {
      msg.value = t || "";
    }

    function goPage(p) {
      page.value = p;
    }

    tryMe();

    return { user, page, msg, loginForm, pages, canWrite, doLogin, doLogout, onMsg, goPage };
  },
  template: `
  <div>
    <div v-if="!user" class="login-box">
      <div class="brand">制革鞣制台<small>其它垂类 · 鞣液封存与成革检选发运</small></div>
      <div class="row" style="flex-direction:column;align-items:stretch;margin-top:16px">
        <label>账号<input v-model="loginForm.username"/></label>
        <label>密码<input type="password" v-model="loginForm.password"/></label>
        <button class="btn" @click="doLogin">登录</button>
      </div>
      <div class="msg">{{ msg }}</div>
      <p style="color:#8a9468;font-size:0.8rem;margin-top:12px">演示：tanner / bark-demo · viewer 只读</p>
    </div>
    <div v-else class="shell">
      <aside class="step-rail">
        <h2>工序文书步骤</h2>
        <nav>
          <button v-for="p in pages" :key="p.id"
            :class="{ active: page === p.id }"
            @click="page = p.id">
            {{ p.step ? p.step + '．' : '' }}{{ p.name }}
          </button>
        </nav>
        <div class="step-hint">
          主骨：浸灰计时（钟满才准投剂开鼓）→ 入池 → 浸酸 → 封存 → 鞣槽开鼓 → 检厚 → 库位 → 发运扣面积
        </div>
      </aside>
      <div class="main-pane">
        <header class="topbar">
          <span class="brand" style="font-size:1rem">制革鞣制台</span>
          <span class="who">{{ user.display_name }}（{{ user.role }}）</span>
          <button class="btn btn-ghost" @click="doLogout">退出</button>
        </header>
        <div class="content">
          <div v-if="msg" class="msg" style="margin-bottom:12px">{{ msg }}</div>
          <ViewDashboard v-if="page==='dashboard'" @msg="onMsg" @nav="goPage"/>
          <ViewLime v-else-if="page==='lime'" :can-write="canWrite" @msg="onMsg" @nav="goPage"/>
          <ViewHides v-else-if="page==='hides'" :can-write="canWrite" @msg="onMsg"/>
          <ViewPickle v-else-if="page==='pickle'" :can-write="canWrite" @msg="onMsg"/>
          <ViewSeal v-else-if="page==='seal'" :can-write="canWrite" @msg="onMsg"/>
          <ViewBatches v-else-if="page==='batches'" :can-write="canWrite" @msg="onMsg"/>
          <ViewGauge v-else-if="page==='gauge'" :can-write="canWrite" @msg="onMsg"/>
          <ViewBins v-else-if="page==='bins'" :can-write="canWrite" @msg="onMsg"/>
          <ViewShip v-else-if="page==='ship'" :can-write="canWrite" @msg="onMsg"/>
          <ViewStubs v-else-if="page==='stubs'" @msg="onMsg"/>
          <ViewHandbook v-else-if="page==='handbook'" @msg="onMsg"/>
        </div>
      </div>
    </div>
  </div>
  `,
}).mount("#app");
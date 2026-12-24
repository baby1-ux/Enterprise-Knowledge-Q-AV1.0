<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, ChatDotRound, Document, FolderOpened, Search, Star, StarFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores/auth'
import { http } from '@/api/request'
import { listKnowledgeBases } from '@/api/kb'
import { fetchStats } from '@/api/system'

const auth = useAuthStore()
const router = useRouter()
const stats = ref({})
const kbs = ref([])
const docs = ref([])
const favorites = ref(false)
const input = ref('')
const keyword = ref('')
const loading = ref(true)
const mode = ref('')
const status = { pending:'排队中', parsing:'解析中', failed:'解析失败', success:'已解析' }
let sequence = 0

async function loadDocs() {
  const id = ++sequence
  loading.value = true
  try {
    const rows = await http.get('/system/documents', { favorites: favorites.value, keyword: keyword.value })
    if (sequence === id) docs.value = rows
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    if (sequence === id) loading.value = false
  }
}
function filterDocs(starred) {
  favorites.value = starred
  input.value = keyword.value = ''
  loadDocs()
}
function search() {
  keyword.value = input.value.trim()
  loadDocs()
}
async function toggle(doc) {
  const path = '/system/favorites/' + doc.id
  try {
    const result = await (doc.favorite ? http.del(path) : http.put(path))
    doc.favorite = result.favorite
    if (favorites.value) await loadDocs()
  } catch (error) {
    ElMessage.error(error.message)
  }
}
function ask() {
  router.push({ path: '/chat', query: { ask: input.value.trim() } })
}
onMounted(async () => {
  loadDocs()
  try {
    const [data, libraries, health] = await Promise.all([fetchStats(), listKnowledgeBases(), http.get('/health')])
    stats.value = data
    kbs.value = libraries
    mode.value = health.llm_provider === 'extractive' ? '本地原文摘录' : health.llm_model
  } catch (error) {
    ElMessage.error(error.message)
  }
})
</script>

<template>
  <div class="page-container page-enter">
    <section class="landscape">
      <div class="hello">你好，{{ auth.username }}</div>
      <h1>今天想查什么资料？</h1>
      <form class="finder" @submit.prevent="search">
        <el-icon><Search /></el-icon>
        <input v-model="input" aria-label="搜索文档或输入问题" placeholder="搜索文档名称，或输入问题" maxlength="2000" />
        <button type="submit">查文档</button>
        <button type="button" class="ask" @click="ask"><el-icon><ChatDotRound /></el-icon>去提问</button>
      </form>
      <div v-if="mode" class="summary">
        <span>{{ stats.knowledge_base_count }} 个知识库</span><span>{{ stats.document_count }} 份文档</span>
        <span>{{ stats.session_count }} 次会话</span><span>{{ mode }}</span>
      </div>
    </section>

    <div class="workspace">
      <section class="surface-card papers">
        <header>
          <button :class="{chosen:!favorites}" @click="filterDocs(false)">最近更新</button>
          <button :class="{chosen:favorites}" @click="filterDocs(true)">我的收藏</button>
          <button v-if="keyword" class="reset" @click="filterDocs(favorites)">清除筛选</button>
        </header>
        <p v-if="keyword" class="result">文档名包含「{{ keyword }}」 · {{ docs.length }} 项</p>
        <div v-loading="loading" class="rows">
          <div v-if="!loading && !docs.length" class="empty">
            <el-icon><Document /></el-icon>
            <p>{{ keyword ? '未找到匹配的文档' : favorites ? '点击文档旁的星标即可收藏' : '还没有可查看的文档' }}</p>
            <router-link to="/kb">浏览知识库</router-link>
          </div>
          <div v-for="doc in docs" :key="doc.id" class="doc-row">
            <router-link class="doc-link" :to="{ name:'kb-chunks', params: {docId:doc.id}, query: {kbId:doc.kb_id, name:doc.filename} }">
              <span class="file-icon"><el-icon><Document /></el-icon></span>
              <span class="file-name"><b class="ellipsis">{{ doc.filename }}</b><small class="ellipsis">{{ doc.kb_name }}</small></span>
            </router-link>
            <span :class="['status',doc.status]">{{ status[doc.status] }}</span>
            <time>{{ doc.updated_at?.slice(0,10) }}</time>
            <button :aria-label="doc.favorite ? '取消收藏' : '收藏文档'" :class="{starred:doc.favorite}" class="star" @click="toggle(doc)">
              <el-icon><StarFilled v-if="doc.favorite"/><Star v-else /></el-icon>
            </button>
          </div>
        </div>
      </section>

      <aside class="surface-card libraries">
        <header><h2>知识库</h2><router-link to="/kb">查看全部 <el-icon><ArrowRight /></el-icon></router-link></header>
        <div v-if="!kbs.length" class="empty"><router-link to="/kb">创建知识库</router-link></div>
        <router-link v-for="(kb, i) in kbs.slice(0,6)" :key="kb.id" class="library"
          :to="{ name:'kb-documents', params:{kbId:kb.id}, query:{name:kb.name} }">
          <span :class="['folder','c'+(i%3)]"><el-icon><FolderOpened /></el-icon></span>
          <span class="file-name"><b class="ellipsis">{{ kb.name }}</b>
            <small>{{ kb.doc_count }} 份文档 · {{ kb.can_write ? '可编辑' : '只读' }}</small>
          </span><el-icon><ArrowRight /></el-icon>
        </router-link>
        <div class="ask-note">
          <h3>从原文找答案</h3>
          <p>选中一个或多个知识库提问，点击回答下方的引用即可定位到文档段落。</p>
          <router-link to="/chat">进入知识问答 →</router-link>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.landscape {
  padding:32px 42px; border-radius:20px; color:#093f3e; overflow:hidden;
  background:linear-gradient(90deg,#e0f2ec 0%,#e0f2ec 43%,#e0f2ec00 72%),url('../styles/island.svg') right center / auto 100% no-repeat,#e0f2ec;
}
.hello { font-weight:500; font-size:15px; overflow-wrap:anywhere; }
h1 { font-size:clamp(24px,3vw,34px); margin:3px 0 16px; letter-spacing:.02em; }
.finder { background:white; padding:7px 8px 7px 18px; display:flex; align-items:center; width:min(100%,615px); border-radius:13px; gap:12px; box-shadow:0 5px 22px #13473c10; }
.finder:focus-within { outline:2px solid #308a7d; }
.finder>.el-icon { font-size:20px;color:#637975; }
input { min-width:0; flex:1; border:none; outline:none; font:inherit; }
button { background:none; border:0; font:inherit; color:var(--text-sub); cursor:pointer; padding:0; transition:color .2s,background .2s; }
button:hover { color:var(--brand-1); }
.ask { display:flex;align-items:center;gap:6px;padding:10px 17px;background:var(--brand-1);color:white;border-radius:9px; }
.ask:hover { color:white;background:#00584e; }
.ask .el-icon { font-size:18px; }
.summary { margin-top:16px; display:flex; gap:0; flex-wrap:wrap; font-size:13px; color:#37645c; }
.summary span+span:before { content:'·'; margin:0 10px; }
.workspace { display:grid;grid-template-columns:minmax(0,2.1fr) minmax(280px,1fr);align-items:start;gap:22px;margin-top:24px; }
header { display:flex;align-items:center;gap:24px;border-bottom:1px solid var(--border-color);height:64px;padding:0 24px; }
header button { position:relative;height:100%;font-weight:500;font-size:15px; }
header .chosen,h2 { font-size:16px;color:var(--text-main);font-weight:bold; }
.chosen:after { content:'';position:absolute;bottom:0;left:0;right:0;height:3px;background:var(--brand-1); }
header a,.reset { margin-left:auto;display:flex;align-items:center;font-size:13px;gap:3px; }
.rows { min-height:150px; }
.result { color:var(--text-sub);padding:12px 24px;overflow-wrap:anywhere;background:var(--bg-muted); }
.doc-row,.library,.doc-link { display:flex;align-items:center;gap:14px;min-width:0; }
.doc-row,.library { padding:14px 24px;transition:background .2s; }
.doc-row+.doc-row { border-top:1px solid #eef2f1; }
.doc-row:hover,.library:hover { background:#f6faf9; }
.doc-link,.file-name { flex:1; min-width:0; }
.file-name b,.file-name small { display:block; }
.file-name b { color:var(--text-main); font-weight:600; }
a:hover .file-name b { color:var(--brand-1); }
.file-name small,time { color:var(--text-muted);font-size:12px; }
.file-name small { margin-top:3px; }
.file-icon,.folder { display:grid;place-items:center;flex:none;width:38px;height:42px;background:#edf4fe;color:#3469ae;font-size:22px;border-radius:9px; }
.folder { width:44px;height:44px; }
.c0 { background:#e1f4ef;color:#098173; }
.c1 { background:#fff2db;color:#ac701a; }
.library>.el-icon { color:var(--text-muted); }
.status { font-size:12px;color:#915900; }
.status.success { color:#167564; }
.status.failed { color:#ba3939; }
.status:before { content:'';display:inline-block;width:6px;height:6px;background:currentColor;border-radius:50%;margin-right:6px;vertical-align:2px; }
time { margin:0 12px;font-variant-numeric:tabular-nums; }
.star { width:36px;height:38px;font-size:21px;display:grid;place-items:center;color:#879991; }
.starred,.star:hover { color:#d78c12; }
.ask-note { padding:18px 20px;border-radius:12px;margin:10px 20px 20px;background:#f0f7f5; }
h3 { font-size:14px; }
.ask-note p { font-size:13px;line-height:1.8;color:var(--text-sub);margin:6px 0 12px; }
.empty { text-align:center; padding:45px 12px;color:var(--text-muted); }
.empty .el-icon { font-size:28px; }
@media(max-width:900px) {
  .workspace { grid-template-columns:100%; }
  .landscape { padding:26px; }
}
@media(max-width:640px) {
  .landscape { padding:22px 14px; background-size:100% 100%,auto 100%; background-position:center,70% top; }
  .finder { gap:8px;padding:6px 6px 6px 10px; font-size:13px; }
  .finder .el-icon,time,.status.success { display:none; }
  .status { flex:none; }
  .ask { padding:9px 10px; }
  .summary { font-size:12px; }
  .summary span+span:before { margin:0 5px; }
  .summary span:last-child { display:none; }
  .doc-row,.library,header { padding-inline:14px; }
  .workspace { margin-top:16px; gap:16px; }
}
</style>

<script setup>
import { onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowDown, Collection, ChatDotRound, Grid, Setting } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const nav = [
  ['/home', '工作台', Grid], ['/kb', '知识库', Collection],
  ['/chat', '知识问答', ChatDotRound], ['/admin', '系统管理', Setting]
]
async function logout() {
  auth.logout()
  await router.replace('/login')
}
onMounted(async () => {
  if (!auth.isLoggedIn) return
  try {
    await auth.loadCurrentUser()
    if (route.meta.requiresAdmin && !auth.isAdmin) router.replace('/home')
  } catch {
    // 请求层处理失效的登录凭证。
  }
})
</script>

<template>
  <header class="app-header">
    <div class="header-inner">
      <router-link class="wordmark" to="/home"><span class="logo-mark"></span>知屿 <small>内部知识库</small></router-link>
      <nav aria-label="主导航">
        <router-link v-for="[path,label,icon] in (auth.isAdmin ? nav : nav.slice(0,3))" :key="path"
          :to="path" :class="{active: route.path.startsWith(path)}">
          <el-icon><component :is="icon" /></el-icon>{{ label }}
        </router-link>
      </nav>
      <el-dropdown trigger="click" @command="logout">
        <button class="user-menu" aria-label="账号菜单">
          <b>{{ auth.username.slice(0,1).toUpperCase() }}</b>
          <span class="ellipsis">{{ auth.username }}</span>
          <small>{{ auth.isAdmin ? '管理员' : '普通用户' }}</small>
          <el-icon><ArrowDown /></el-icon>
        </button>
        <template #dropdown><el-dropdown-menu><el-dropdown-item command="logout">退出登录</el-dropdown-item></el-dropdown-menu></template>
      </el-dropdown>
    </div>
  </header>
  <main><router-view /></main>
</template>

<style scoped>
.app-header { position: sticky; top: 0; z-index: 100; background: white; border-bottom: 1px solid var(--border-color); }
.header-inner { max-width:var(--content-max); margin:auto; padding:0 28px; display:flex; align-items:center; justify-content:space-between; height:calc(var(--header-height) - 1px); }
.wordmark small { font-size:13px; padding-left:13px; margin-left:4px; border-left:1px solid var(--border-strong); color:var(--text-sub); font-weight:500; }
nav, nav a, .user-menu { display:flex; align-items:center; }
nav { height:100%; gap:30px; }
nav a { position:relative; gap:7px; height:100%; color:var(--text-sub); font-weight:500; }
nav .el-icon { font-size:17px; }
nav .active, nav a:hover { color:var(--brand-1); }
nav .active { font-weight:bold; }
nav .active:after { content:''; position:absolute; bottom:0; width:100%; height:3px; background:var(--brand-1); border-radius:5px 5px 0 0; }
.user-menu { cursor:pointer; border:none; gap:8px; color:var(--text-main); background:none; padding:0; font-size:14px; }
.user-menu b { border-radius:50%; background:#d4eee8; color:#075f57; width:32px; line-height:32px; }
.user-menu span { max-width:100px; }
.user-menu small { color:var(--brand-1); font-size:11px; background:var(--bg-hover); padding:3px 6px; border-radius:5px; }
@media(max-width:950px) {
  nav { gap:16px; }
  .wordmark small { display:none }
}
@media(max-width:760px) {
  .header-inner { flex-wrap:wrap; padding:0 16px; }
  nav { order:3; width:100%; justify-content:space-between; height:44px; gap:4px; }
  nav a { font-size:13px; gap:4px; }
}
@media(max-width:410px) { nav .el-icon { display:none } .user-menu span { max-width:72px } }
</style>

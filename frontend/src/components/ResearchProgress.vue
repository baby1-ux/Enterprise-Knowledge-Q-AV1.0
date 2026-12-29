<script setup>
import { computed } from 'vue'

const props = defineProps({
  research: { type: Object, required: true },
  citations: { type: Array, required: true },
  streaming: Boolean
})
const labels = {
  pending: '等待检索', searching: '正在检索', retrying: '关键词补查',
  found: '找到原文', missing: '未找到', failed: '检索异常'
}
const hits = computed(() => props.research.steps.filter(step => step.status === 'found').length)
</script>

<template>
  <details class="research" :open="streaming">
    <summary>
      <strong>跨库调研 Agent</strong>
      <span role="status">{{ hits }} / {{ research.steps.length }} 项找到原文</span>
      <span class="toggle">调研过程 <span class="arrow" aria-hidden="true">▾</span></span>
    </summary>
    <div class="plan-source">{{ research.planner === 'model' ? '模型拆题' : '规则拆题' }} · 逐项检索</div>
    <ol>
      <li v-for="step in research.steps" :key="step.query" :class="step.status">
        <span class="query">{{ step.query }}</span>
        <span class="result">
          <template v-if="step.retried && step.status !== 'retrying'">补查 · </template>
          <template v-if="step.refs.length">
            <span v-for="ref in step.refs" :key="ref">{{ citations[ref - 1]?.kb_name }} [{{ ref }}]</span>
          </template>
          <template v-else>{{ labels[step.status] }}</template>
        </span>
      </li>
    </ol>
  </details>
</template>

<style scoped>
.research {
  margin-bottom: 12px;
  padding-bottom: 9px;
  border-bottom: 1px solid var(--border-color);
  font-size: 12px;
  color: var(--text-sub);
}
summary, li { display: flex; align-items: center; gap: 10px; }
summary { cursor: pointer; list-style: none; flex-wrap: wrap; }
summary::-webkit-details-marker { display: none; }
strong { color: var(--brand-1); font-size: 14px; }
summary:hover, .found .result { color: var(--brand-1); }
.toggle { margin-left: auto; color: var(--brand-1); }
.arrow { display: inline-block; transition: transform var(--transition-fast); }
details[open] .arrow { transform: rotate(180deg); }
.plan-source { margin: 10px 0 4px; color: var(--text-muted); }
ol { padding: 0; }
li { position: relative; padding: 5px 0; }
li::before {
  content: '';
  flex: 0 0 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--border-strong);
}
.found::before { background: var(--brand-3); }
.searching::before, .retrying::before { background: var(--brand-1); box-shadow: 0 0 0 3px var(--bg-hover); }
.missing::before, .failed::before { background: var(--el-color-warning); }
.missing .result, .failed .result { color: #945500; }
.query { flex: 1; overflow-wrap: anywhere; }
.result { max-width: 45%; text-align: right; overflow-wrap: anywhere; }
.result span + span { margin-left: 6px; }
@media (max-width: 480px) {
  summary { gap: 4px 8px; min-height: 44px; }
  .toggle { margin-left: 0; }
}
</style>

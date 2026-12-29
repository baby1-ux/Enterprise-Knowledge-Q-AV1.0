<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { buildApiUrl, getToken, http } from '@/api/request'
import { listKnowledgeBases } from '@/api/kb'

const libraries = ref([])
const kbId = ref()
const selected = computed(() => libraries.value.find(kb => kb.id === kbId.value))
const file = ref(null)
const picker = ref()
const overwrite = ref(false)
const busy = ref(false)
const result = ref(null)
const error = ref('')
const issues = ref([])

onMounted(async () => {
  try {
    libraries.value = await listKnowledgeBases()
  } catch (e) {
    error.value = e.message
  }
})

function resetReport() {
  result.value = null
  error.value = ''
  issues.value = []
}

function resetFile() {
  picker.value.value = ''
  file.value = null
  overwrite.value = false
}

function chooseFile(event) {
  resetReport()
  overwrite.value = false
  file.value = event.target.files[0]
  if (file.value && (!/\.xlsx$/i.test(file.value.name) || file.value.size > 2 * 1024 * 1024)) {
    error.value = '请选择不超过 2 MB 的 .xlsx 文件'
    resetFile()
  }
}

async function download() {
  try {
    const res = await fetch(buildApiUrl('/admin/standard-qa/template'), {
      headers: { Authorization: 'Bearer ' + getToken() }
    })
    if (!res.ok) throw new Error('模板下载失败，请确认管理员登录状态')
    const link = document.createElement('a')
    link.href = URL.createObjectURL(await res.blob())
    link.download = '标准问答导入模板.xlsx'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function submit() {
  if (busy.value || !selected.value || !file.value) return
  resetReport()
  busy.value = true
  const body = new FormData()
  body.append('file', file.value)
  body.append('overwrite', String(overwrite.value))
  try {
    result.value = await http.post('/admin/kb/' + kbId.value + '/standard-qa/import', body)
    selected.value.standard_count += result.value.created
    resetFile()
  } catch (e) {
    error.value = e.message
    issues.value = e.data?.errors || []
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="qa-import">
    <header>
      <h2>批量导入标准问答</h2>
      <el-button @click="download">下载 Excel 模板</el-button>
    </header>
    <p>导入后，有阅读权限的成员选中该库提问时，会优先收到匹配的标准答案。</p>
    <el-form label-position="top" :disabled="busy" @submit.prevent="submit">
      <el-form-item label="目标知识库">
        <el-select v-model="kbId" filterable placeholder="请选择知识库" @change="resetReport(); resetFile()">
          <el-option v-for="kb in libraries" :key="kb.id" :value="kb.id" :label="kb.name + '（ID ' + kb.id + '）'" />
        </el-select>
        <small v-if="selected">当前库有 {{ selected.standard_count }} 条标准问答</small>
      </el-form-item>
      <el-form-item label="Excel 文件">
        <input ref="picker" type="file" accept=".xlsx" hidden @change="chooseFile" />
        <div class="file-line">
          <el-button :disabled="!selected" @click="picker.click()">{{ file ? '重新选择' : '选择文件' }}</el-button>
          <span>{{ file?.name || '尚未选择文件' }}</span>
        </div>
        <small>只保留一张工作表，按「问题」「标准答案」两列填写。每批最多 1000 行，文件不超过 2 MB。</small>
      </el-form-item>
      <el-checkbox v-model="overwrite" :disabled="!file">更新同名问题的答案（默认跳过）</el-checkbox>
      <div class="submit">
        <el-button class="btn-gradient" type="primary" native-type="submit" :loading="busy" :disabled="!file || !selected">
          {{ overwrite ? '导入并更新' : '开始导入' }}
        </el-button>
      </div>
    </el-form>
    <el-alert v-if="result" type="success" show-icon :closable="false"
      :title="'导入完成 · 新增 ' + result.created + ' 条，更新 ' + result.updated + ' 条，跳过 ' + result.skipped + ' 条'" />
    <el-alert v-if="error" type="error" show-icon :closable="false" :title="error" />
    <el-table v-if="issues.length" :data="issues" max-height="240" size="small">
      <el-table-column prop="row" label="Excel 行号" width="100" />
      <el-table-column prop="reason" label="需要修正的内容" />
    </el-table>
  </section>
</template>

<style scoped>
.qa-import { max-width: 680px; padding: 10px 0 28px; }
header, .file-line { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
header { justify-content: space-between; }
h2 { margin: 0; font-size: 18px; }
p, small { color: var(--text-muted); line-height: 1.7; }
p { margin: 10px 0 22px; font-size: 14px; }
small { margin-top: 6px; font-size: 13px; }
.file-line { width: 100%; overflow-wrap: anywhere; }
.submit { margin: 14px 0 20px; }
</style>

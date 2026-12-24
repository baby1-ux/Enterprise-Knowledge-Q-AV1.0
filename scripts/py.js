#!/usr/bin/env node
/**
 * 跨平台 Python 解析：优先使用项目 .venv 内的解释器，回退到 PATH 中的 python。
 *
 * 用法：
 *   node scripts/py.js -m pytest tests/ -q          # 直接执行（等价于 .venv 的 python）
 *   node scripts/py.js run.py                       # 启动后端
 *   const { resolvePython } = require('./py.js')    # 被 dev.js 引用
 */
'use strict'

const { spawnSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const projectRoot = path.resolve(__dirname, '..')

/** 解析当前平台可用的 Python 解释器路径 */
function resolvePython() {
  const candidates = [
    path.join(projectRoot, '.venv', 'Scripts', 'python.exe'), // Windows
    path.join(projectRoot, '.venv', 'bin', 'python'), // Linux / macOS
  ]
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate
  }
  return process.platform === 'win32' ? 'python' : 'python3'
}

// 直接执行：把参数原样转发给 Python
if (require.main === module) {
  const result = spawnSync(resolvePython(), process.argv.slice(2), {
    stdio: 'inherit',
    cwd: projectRoot,
  })
  process.exit(result.status ?? 1)
}

module.exports = { resolvePython, projectRoot }

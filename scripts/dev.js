#!/usr/bin/env node
/**
 * 一键启动开发服务（跨平台，等价于 scripts/dev.ps1 的 npm 版）。
 *
 * 用法：
 *   npm run dev                # 后端（8000）+ 前端（5173）同时启动
 *   npm run dev:backend        # 仅后端（生产模式：MySQL + Milvus）
 *   npm run dev:frontend       # 仅前端
 *   npm run dev:demo           # 后端演示模式（SQLite + 内存向量库，无需 Docker）
 *
 * 说明：
 *   - 后端优先使用 .venv 内的 Python（见 scripts/py.js）
 *   - 前端首次运行自动执行 npm install
 *   - Ctrl+C 会同时关闭前后端（Windows 下按进程树结束，避免残留 vite 进程）
 */
'use strict'

const { spawn } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')
const { resolvePython, projectRoot } = require('./py.js')

const flags = new Set(process.argv.slice(2))
const backendOnly = flags.has('--backend-only')
const frontendOnly = flags.has('--frontend-only')
const demo = flags.has('--demo')

const npmCommand = process.platform === 'win32' ? 'npm.cmd' : 'npm'
const children = []
let shuttingDown = false

/**
 * 解析 npm 的可靠启动方式。
 * Windows 上直接 spawn('npm.cmd') 会抛 EINVAL（Node 修复 CVE-2024-27980 后，
 * .cmd/.bat 必须经 shell 启动），因此优先用当前 node 直接执行 npm-cli.js；
 * 找不到 npm-cli.js 时回退到 npm + shell（仅 Windows 需要）。
 */
function resolveNpm() {
  const cli = path.join(path.dirname(process.execPath), 'node_modules', 'npm', 'bin', 'npm-cli.js')
  if (fs.existsSync(cli)) {
    return { command: process.execPath, prefixArgs: [cli], shell: false }
  }
  return { command: npmCommand, prefixArgs: [], shell: process.platform === 'win32' }
}

const npm = resolveNpm()

/** 统一的 npm 子进程启动入口 */
function spawnNpm(args, options) {
  return spawn(npm.command, [...npm.prefixArgs, ...args], { ...options, shell: npm.shell })
}

/** 结束子进程：Windows 下按进程树杀，避免 npm→node 链路上残留 vite */
function stopChild(child) {
  if (!child || child.killed || child.exitCode !== null) return
  if (process.platform === 'win32' && child.pid) {
    spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
  } else {
    child.kill()
  }
}

/** 统一退出：关掉所有子进程后结束自身 */
function shutdown(code = 0) {
  if (shuttingDown) return
  shuttingDown = true
  for (const child of children) stopChild(child)
  process.exit(code)
}

/** 监听某个子进程退出：非主动关闭时，连带关掉另一个服务 */
function watchExit(child, label) {
  child.on('exit', (code) => {
    if (shuttingDown) return
    console.log(`\n[X] ${label}已退出（code=${code}），正在关闭其它服务...`)
    shutdown(code ?? 0)
  })
}

/** 启动后端（run.py / scripts/dev_local.py） */
function startBackend() {
  const script = demo ? 'scripts/dev_local.py' : 'run.py'
  const mode = demo ? '演示模式（SQLite + 内存向量库）' : '生产模式（MySQL + Milvus）'
  console.log(`==> 启动后端 ${mode} http://127.0.0.1:8000`)
  const child = spawn(resolvePython(), [script], { cwd: projectRoot, stdio: 'inherit' })
  children.push(child)
  watchExit(child, '后端')
}

/** 启动前端（依赖缺失时先 npm install） */
function startFrontend() {
  const frontendDir = path.join(projectRoot, 'frontend')
  if (!fs.existsSync(path.join(frontendDir, 'node_modules'))) {
    console.log('==> 首次运行，安装前端依赖（npm install）...')
    const install = spawnNpm(['install'], { cwd: frontendDir, stdio: 'inherit' })
    children.push(install)
    watchExit(install, '依赖安装')
    install.on('exit', (code) => {
      if (code === 0) runVite(frontendDir)
    })
    return
  }
  runVite(frontendDir)
}

function runVite(frontendDir) {
  console.log('==> 启动前端 http://127.0.0.1:5173')
  const child = spawnNpm(['run', 'dev'], { cwd: frontendDir, stdio: 'inherit' })
  children.push(child)
  watchExit(child, '前端')
}

process.on('SIGINT', () => shutdown(0))
process.on('SIGTERM', () => shutdown(0))

if (!frontendOnly) startBackend()
if (!backendOnly) startFrontend()

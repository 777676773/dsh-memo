import { execFile, spawn } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { access, chmod, copyFile, mkdir, readFile, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)
const PACKAGE_DIR = path.dirname(fileURLToPath(import.meta.url))
const VERSION = JSON.parse(readFileSync(path.join(PACKAGE_DIR, 'package.json'), 'utf8')).version
const HOME = os.homedir()
const DATA_DIR = process.env.MEMO_DATA_DIR ?? path.join(HOME, '.local', 'share', 'dsh-memo')
const AUTOSTART_DIR = path.join(HOME, '.config', 'autostart')
const AUTOSTART_FILE = path.join(AUTOSTART_DIR, 'dsh-memo.desktop')
const APPS_DIR = path.join(HOME, '.local', 'share', 'applications')
const APPS_FILE = path.join(APPS_DIR, 'dsh-memo.desktop')
const RUNTIME_FILES = [
  ['memod.py', 0o700],
  ['kwin-shortcut.js', 0o644],
  ['start.sh', 0o755],
]

async function run(command, args, timeout = 5000) {
  const { stdout } = await execFileAsync(command, args, { timeout })
  return stdout.trim()
}

function versionIsNewer(a, b) {
  const pa = String(a).trim().split('.').map(Number)
  const pb = String(b).trim().split('.').map(Number)
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i] || 0
    const y = pb[i] || 0
    if (x > y) return true
    if (x < y) return false
  }
  return false
}

async function collectDaemonPids(dir) {
  const pids = new Set()
  try {
    const pid = Number.parseInt((await readFile(path.join(dir, 'lock'), 'utf8')).trim(), 10)
    if (Number.isInteger(pid) && pid > 1) {
      const cmdline = await readFile(`/proc/${pid}/cmdline`, 'utf8').catch(() => '')
      if (cmdline.includes(path.join(dir, 'memod.py'))) pids.add(pid)
    }
  } catch {
    // 没有 lock 或进程已退出
  }
  try {
    // lock 丢失/为空时按命令行兜底查找
    const { stdout } = await execFileAsync('pgrep', ['-u', os.userInfo().username, '-f', path.join(dir, 'memod.py')], { timeout: 3000 })
    for (const line of stdout.split(/\s+/)) {
      const pid = Number.parseInt(line, 10)
      if (Number.isInteger(pid) && pid > 1 && pid !== process.pid) pids.add(pid)
    }
  } catch {
    // 没有匹配进程
  }
  return [...pids]
}

async function stopDaemon(dir) {
  const pids = await collectDaemonPids(dir)
  for (const pid of pids) {
    try {
      process.kill(pid, 'SIGTERM')
    } catch {
      // 进程可能已退出
    }
  }
  if (pids.length) await new Promise(resolve => setTimeout(resolve, 500))
}

async function installRuntime() {
  await mkdir(DATA_DIR, { recursive: true })
  const versionFile = path.join(DATA_DIR, 'plugin-version')
  const installedVersion = (await readFile(versionFile, 'utf8').catch(() => '')).trim()
  // 如果运行时已被更新版本（例如手动部署的修复版）覆盖，旧插件不得降级覆盖
  const runtimeIsNewer = Boolean(installedVersion) && versionIsNewer(installedVersion, VERSION)
  if (!runtimeIsNewer) {
    if (installedVersion && installedVersion !== VERSION) {
      await stopDaemon(DATA_DIR)
    }
    for (const [name, mode] of RUNTIME_FILES) {
      const dest = path.join(DATA_DIR, name)
      await copyFile(path.join(PACKAGE_DIR, 'assets', name), dest)
      await chmod(dest, mode)
    }
    await writeFile(versionFile, `${VERSION}\n`, { mode: 0o644 })
  }

  // 图标：优先用 memod.py 生成的托盘图标（与应用内一致）
  const iconPath = path.join(DATA_DIR, 'icon.png')
  try {
    await access(iconPath)
  } catch {
    try {
      await run('python3', [path.join(DATA_DIR, 'memod.py'), '--write-icon', iconPath], 8000)
    } catch {
      // 无图形环境时由 start.sh 稍后补生成
    }
  }

  const startScript = path.join(DATA_DIR, 'start.sh')
  const desktop = [
    '[Desktop Entry]',
    'Type=Application',
    'Name=速记备忘录',
    'Name[en]=Memo',
    'Comment=由 DeepSeek Harness 插件 dsh-memo 提供',
    `Exec=/bin/bash ${startScript}`,
    `Icon=${iconPath}`,
    'Terminal=false',
    'NoDisplay=true',
    'Categories=Utility;Office;',
    'StartupNotify=false',
    'X-GNOME-Autostart-enabled=true',
    'X-UKUI-Autostart-enabled=true',
    '',
  ].join('\n')

  await mkdir(AUTOSTART_DIR, { recursive: true })
  await writeFile(AUTOSTART_FILE, desktop, { mode: 0o644 })

  await mkdir(APPS_DIR, { recursive: true })
  await writeFile(APPS_FILE, desktop.replace('NoDisplay=true', 'NoDisplay=false'), { mode: 0o644 })
}

function startRuntime() {
  const child = spawn('/bin/bash', [path.join(DATA_DIR, 'start.sh')], {
    detached: true,
    stdio: 'ignore',
    env: { ...process.env, MEMO_DATA_DIR: DATA_DIR },
  })
  child.unref()
}

async function activate() {
  if (process.platform !== 'linux') return
  const desktop = `${process.env.XDG_CURRENT_DESKTOP ?? ''} ${process.env.DESKTOP_SESSION ?? ''}`.toLowerCase()
  if (!desktop.includes('ukui')) {
    console.warn('[dsh-memo] 当前桌面不是 UKUI，跳过备忘录集成')
    return
  }
  if (!process.env.DISPLAY && !process.env.WAYLAND_DISPLAY) {
    console.warn('[dsh-memo] 未检测到图形会话，跳过启动')
    return
  }

  await installRuntime()
  startRuntime()
}

function registerCommand(ctx) {
  const commands = typeof ctx.get === 'function' ? ctx.get('commands') : undefined
  if (!commands || typeof commands.register !== 'function') return

  ctx.effect(() => commands.register({
    name: 'memo',
    description: '显示桌面小窗口备忘录（Win+M）',
    input: { hint: '' },
    async handler() {
      if (process.platform !== 'linux') {
        return { kind: 'error', text: '速记备忘录仅支持银河麒麟 / UKUI 桌面。' }
      }
      try {
        await run('gdbus', [
          'call', '--session', '--dest', 'org.dsh.Memo',
          '--object-path', '/Memo',
          '--method', 'local.Memo.MemoService.Show',
        ])
        return { kind: 'success', text: '已打开速记备忘录。顶部输入框回车添加，关闭后仍在托盘常驻。' }
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error)
        return { kind: 'error', text: `无法打开速记备忘录：${message}` }
      }
    },
  }), 'dsh-memo: /memo command')
}

export const name = 'dsh-memo'

export function apply(ctx) {
  registerCommand(ctx)
  void activate().catch((error) => {
    const message = error instanceof Error ? error.message : String(error)
    console.warn(`[dsh-memo] 初始化失败：${message}`)
  })
}

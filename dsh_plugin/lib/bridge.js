/**
 * JSON-lines bridge to the Python Cognitive Governor sidecar.
 *
 * DSH plugins run in Node; the Phase 1 governor is Python and has its own
 * tests.  Spawning a long-lived child keeps that implementation as the single
 * source of truth.  The bridge is deliberately transport-only: no governor
 * policy lives here.
 */
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { existsSync } from 'node:fs'
import path from 'node:path'

export class GovernorBridge {
  constructor({ pythonPath, corePath, timeoutMs = 30_000, logger }) {
    this.pythonPath = pythonPath
    this.corePath = corePath
    this.timeoutMs = timeoutMs
    this.logger = logger
    this.proc = null
    this.rl = null
    this.pending = new Map()
    this.seq = 0
    this.closed = false
  }

  _log(level, message) {
    const fn = this.logger?.[level]
    if (typeof fn === 'function') fn.call(this.logger, message)
  }

  ensure() {
    if (this.closed) throw new Error('governor bridge is closed')
    if (this.proc && this.proc.exitCode === null && !this.proc.killed) return
    if (!this.corePath || !existsSync(this.corePath)) {
      throw new Error(`dsh-thinkflex corePath does not exist: ${this.corePath}`)
    }
    const env = {
      ...process.env,
      PYTHONPATH: this.corePath,
      PYTHONIOENCODING: 'utf-8',
      PYTHONUNBUFFERED: '1',
    }
    this.proc = spawn(this.pythonPath, ['-u', '-m', 'dsh_neuron.sidecar'], {
      cwd: this.corePath,
      env,
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    })
    this.rl = createInterface({ input: this.proc.stdout })
    this.rl.on('line', (line) => this._onLine(line))
    this.proc.stderr.setEncoding('utf8')
    this.proc.stderr.on('data', (chunk) => {
      for (const line of chunk.split(/\r?\n/)) {
        if (line.trim()) this._log('warn', `[dsh-thinkflex sidecar] ${line}`)
      }
    })
    this.proc.on('error', (error) => {
      this._failAll(new Error(`cannot start governor sidecar (${this.pythonPath}): ${error.message}`))
    })
    this.proc.on('exit', (code, signal) => {
      const reason = signal ? `signal ${signal}` : `exit ${code}`
      this._failAll(new Error(`governor sidecar stopped (${reason})`))
      this._log('warn', `governor sidecar stopped (${reason})`)
    })
  }

  _onLine(line) {
    let message
    try {
      message = JSON.parse(line)
    } catch (error) {
      this._log('warn', `bad sidecar JSON: ${error instanceof Error ? error.message : String(error)}`)
      return
    }
    const entry = this.pending.get(message.id)
    if (!entry) return
    this.pending.delete(message.id)
    clearTimeout(entry.timer)
    if (message.ok) entry.resolve(message.result)
    else entry.reject(new Error(message.error ?? 'governor sidecar error'))
  }

  _failAll(error) {
    for (const [id, entry] of this.pending) {
      clearTimeout(entry.timer)
      entry.reject(error)
      this.pending.delete(id)
    }
  }

  request(payload) {
    try {
      this.ensure()
    } catch (error) {
      return Promise.reject(error)
    }
    const id = ++this.seq
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(`governor sidecar request timed out after ${this.timeoutMs} ms (${payload.op})`))
      }, this.timeoutMs)
      this.pending.set(id, { resolve, reject, timer })
      try {
        this.proc.stdin.write(JSON.stringify({ ...payload, id }) + '\n')
      } catch (error) {
        clearTimeout(timer)
        this.pending.delete(id)
        reject(error)
      }
    })
  }

  start(key, task, options = {}) {
    return this.request({ op: 'start', key, task, ...options })
  }

  status(key) {
    return this.request({ op: 'status', key })
  }

  close() {
    if (this.closed) return
    this.closed = true
    try {
      if (this.proc && this.proc.exitCode === null) {
        this.proc.stdin.write(JSON.stringify({ id: ++this.seq, op: 'shutdown' }) + '\n')
        this.proc.stdin.end()
        const killTimer = setTimeout(() => {
          try { this.proc?.kill() } catch { /* process already gone */ }
        }, 1_000)
        killTimer.unref?.()
      }
    } catch { /* disposal must not throw */ }
  }
}

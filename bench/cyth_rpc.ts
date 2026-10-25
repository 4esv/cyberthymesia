#!/usr/bin/env node
// Line-JSON bridge from the bench (Python) to cyth's real core (core/src/index.ts).
// argv: <cwd> <home>. stdin: one {"op", "args"} per line; stdout: one {"ok", "result"|"error"} per line.
// The store lives under <home>; the bench asserts it is under bench/data/ before using it.

import * as readline from 'node:readline'
import { openStore } from '../core/src/index.ts'

const [cwd, home] = process.argv.slice(2)
if (!cwd || !home) {
  process.stderr.write('usage: cyth_rpc.ts <cwd> <home>\n')
  process.exit(2)
}
const store = openStore(cwd, { home })
const ops: Record<string, (...a: any[]) => unknown> = {
  dbPath: () => store.dbPath,
  syncClaude: (f: string) => store.syncClaude(f),
  pending: (n: number) => store.pending(n),
  put: (ref: string, t: string) => store.put(ref, t),
  view: (h: 'claude' | 'pi', s: string) => store.view(h, s),
  zoom: (ref: string) => store.zoom(ref),
  search: (q: string, regex: boolean) => store.search(q, regex ? { regex: true } : {}),
  pins: () => store.pins(),
  status: () => store.status(),
  verify: () => store.verify(),
}
const rl = readline.createInterface({ input: process.stdin })
rl.on('line', (line) => {
  let out: unknown
  try {
    const { op, args } = JSON.parse(line)
    const f = ops[op]
    if (!f) throw new Error(`unknown op ${op}`)
    out = { ok: true, result: f(...(args ?? [])) }
  } catch (e) {
    out = { ok: false, error: e instanceof Error ? e.message : String(e) }
  }
  process.stdout.write(JSON.stringify(out) + '\n')
})
rl.on('close', () => store.close())

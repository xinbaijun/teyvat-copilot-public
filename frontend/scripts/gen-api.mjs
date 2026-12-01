#!/usr/bin/env node
/**
 * 从后端的 OpenAPI 生成 TypeScript 类型：src/api/openapi.json → src/api/schema.d.ts。
 *
 *   npm run gen:api                                  # 读 src/api/openapi.json（后端 agent 生成的文件）
 *   npm run gen:api -- http://127.0.0.1:8765/openapi.json   # 直接从运行中的本机后端读
 *
 * 只允许读本机文件或 127.0.0.1 / localhost，不向任何外部服务发请求。
 * 生成后用 `npm run typecheck` 对比手写的 src/api/types.ts，逐个换成 components['schemas'][...] 的别名。
 */
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const src = process.argv[2] ?? path.join(root, 'src/api/openapi.json')
const out = path.join(root, 'src/api/schema.d.ts')

if (/^https?:/.test(src)) {
  const u = new URL(src)
  if (!['127.0.0.1', 'localhost'].includes(u.hostname)) {
    console.error(`只允许从本机后端读取 OpenAPI（127.0.0.1 / localhost），收到：${u.hostname}`)
    process.exit(1)
  }
} else if (!fs.existsSync(src)) {
  console.error(`找不到 ${src}。后端就绪后会生成这个文件；也可以传入 http://127.0.0.1:<port>/openapi.json。`)
  process.exit(1)
}

const bin = path.join(root, 'node_modules/.bin/openapi-typescript')
execFileSync(bin, [src, '-o', out], { stdio: 'inherit' })
console.log(`已生成 ${path.relative(root, out)}`)

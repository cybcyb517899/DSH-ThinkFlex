import { cpSync, existsSync, rmSync, mkdirSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const pluginRoot = path.resolve(here, '..')
const source = path.resolve(pluginRoot, '..', 'dsh_neuron')
const target = path.resolve(pluginRoot, 'python', 'dsh_neuron')

if (!existsSync(source)) throw new Error(`missing Python core: ${source}`)
mkdirSync(path.dirname(target), { recursive: true })
rmSync(target, { recursive: true, force: true })
cpSync(source, target, {
  recursive: true,
  filter: (src) => !src.includes('__pycache__') && !src.endsWith('.pyc'),
})
console.log(`synced ${source} -> ${target}`)

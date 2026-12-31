/** A skill's folder as the person picked it: text files only, paths from inside the folder. */
import type { CompanySkillFile } from '@client/core/types'

type Picked = Pick<File, 'name' | 'text'> & { webkitRelativePath?: string }

/** Hidden files and what editors and systems leave behind are not part of a skill. */
const left = (path: string): boolean => path.split('/').some((x) => x.startsWith('.') || x === '__pycache__' || x === 'node_modules' || x === 'Thumbs.db')

export async function skillFiles(list: readonly Picked[]): Promise<{ files: CompanySkillFile[]; notText: string[] }> {
  const files: CompanySkillFile[] = []
  const notText: string[] = []
  for (const f of list) {
    const path = f.webkitRelativePath ? f.webkitRelativePath.split('/').slice(1).join('/') : f.name
    if (!path || left(path)) continue
    const content = await f.text()
    if (/[\u0000\uFFFD]/.test(content)) notText.push(path)
    else files.push({ path, content })
  }
  files.sort((a, b) => Number(b.path === 'SKILL.md') - Number(a.path === 'SKILL.md') || a.path.localeCompare(b.path, 'en'))
  return { files, notText }
}

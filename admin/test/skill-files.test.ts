import { describe, expect, it } from 'vitest'

import { skillFiles } from '../src/skillFiles'

const file = (path: string, text: string) => ({ name: path.split('/').pop()!, webkitRelativePath: path, text: async () => text })

describe('a skill folder picked by a person', () => {
  it('takes the folder away from the paths and puts SKILL.md first', async () => {
    const r = await skillFiles([file('release/a.md', 'a'), file('release/scripts/go.sh', 'go'), file('release/SKILL.md', 'x')])
    expect(r.files.map((f) => f.path)).toEqual(['SKILL.md', 'a.md', 'scripts/go.sh'])
  })
  it('leaves out hidden files and says which are not text', async () => {
    const r = await skillFiles([file('r/SKILL.md', 'x'), file('r/.git/config', 'x'), file('r/.DS_Store', '\u0000'), file('r/logo.png', 'P\uFFFDNG')])
    expect(r.files.map((f) => f.path)).toEqual(['SKILL.md'])
    expect(r.notText).toEqual(['logo.png'])
  })
})

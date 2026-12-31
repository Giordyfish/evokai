// Runs in the page: what a reader can not read inside an element. Every line of text is measured where it is drawn,
// so it says the truth for any drawing, font, width or zoom: texts over other texts, texts cut or outside the element.
export function audit(root) {
  const lines = []
  const wrong = []
  const hidden = (el) => {
    // What a closed `<details>` holds has a place but is not drawn.
    if (!el.checkVisibility()) return true
    for (let e = el; e && e !== root; e = e.parentElement) {
      const c = getComputedStyle(e)
      if (c.visibility === 'hidden' || c.display === 'none' || +c.opacity === 0) return true
      // Words for a screen reader only: clipped to nothing.
      if (c.clipPath === 'inset(50%)') return true
    }
    return false
  }
  const scrolls = (el) => {
    for (let e = el; e && e !== root; e = e.parentElement) if (/auto|scroll/.test(getComputedStyle(e).overflowX)) return true
    return false
  }
  const scroller = (el) => {
    for (let e = el; e && e !== root; e = e.parentElement) if (/auto|scroll/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 1) return e
    return null
  }
  const room = root.getBoundingClientRect()
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const text = node.data.trim()
    const el = node.parentElement
    if (!text || el.closest('style,title,defs') || hidden(el)) continue
    const range = document.createRange()
    range.selectNodeContents(node)
    const size = parseFloat(getComputedStyle(el).fontSize)
    if (size < 10) wrong.push(`too small (${size}px): ${text}`)
    // A figure is one word: never half on a line and half on the next.
    for (const m of node.data.matchAll(/(?<![\p{L}\d-])[-+−]?\d[\d.,]*\d(\s?[€%])?/gu)) {
      const one = document.createRange()
      one.setStart(node, m.index)
      one.setEnd(node, m.index + m[0].length)
      const tops = [...one.getClientRects()].filter((r) => r.width > 1).map((r) => r.top)
      if (tops.length && Math.max(...tops) - Math.min(...tops) > size / 2) wrong.push(`split: ${m[0]}`)
    }
    // Of a box that scrolls, only the lines in view.
    const box = scroller(el)
    const seen = box?.getBoundingClientRect()
    for (const r of range.getClientRects()) {
      if (r.width < 1) continue
      // The glyphs, not the leading: a line box is taller than its letters.
      const cut = Math.max(0, (r.height - size) / 2)
      if (seen && (r.bottom - cut > seen.bottom || r.top + cut < seen.top)) continue
      lines.push({ text, node, el, x: r.left, y: r.top + cut, r: r.right, b: r.bottom - cut })
      if (!scrolls(el) && (r.left < room.left - 1 || r.right > room.right + 1)) wrong.push(`outside: ${text}`)
    }
    for (let e = el; e && e !== root; e = e.parentElement) {
      const c = getComputedStyle(e)
      const clips = /hidden|clip/.test(c.overflowX) && e.scrollWidth > e.clientWidth + 1
      const lower = /hidden|clip/.test(c.overflowY) && e.scrollHeight > e.clientHeight + 1 && c.webkitLineClamp === 'none'
      if ((clips || lower) && !(e instanceof SVGElement)) {
        wrong.push(`cut: ${text}`)
        break
      }
    }
  }
  lines.sort((a, b) => a.y - b.y)
  for (let i = 0; i < lines.length; i++)
    for (let k = i + 1; k < lines.length && lines[k].y < lines[i].b; k++) {
      const [a, b] = [lines[i], lines[k]]
      const w = Math.min(a.r, b.r) - Math.max(a.x, b.x)
      const h = Math.min(a.b, b.b) - Math.max(a.y, b.y)
      if (w > 0.5 && h > 0.5 && a.node !== b.node) wrong.push(`over each other: «${a.text}» and «${b.text}»`)
    }
  return { texts: lines.length, wrong: [...new Set(wrong)] }
}

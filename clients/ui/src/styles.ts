/**
 * The components' stylesheet (inside their shadow roots). Internal tokens `--ek-*` come from the public custom
 * properties `--evokai-<name>` (both schemes), `--evokai-<name>-light` and `--evokai-<name>-dark`, with the defaults of
 * `theme.ts`. The scheme follows the system unless the host has `scheme="light"` or `scheme="dark"`.
 */
import { DARK, LIGHT, ORB, type Palette } from './theme'

const kebab = (s: string) => s.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)
const SHORT: Record<string, string> = { surface: 'surface', muted: 'muted', text: 'text', subtle: 'subtle', border: 'border', brand: 'brand', onBrand: 'on-brand', accent: 'accent', danger: 'danger', veil: 'veil' }

function tokens(p: Palette, scheme: 'light' | 'dark'): string {
  const out: string[] = []
  for (const k of Object.keys(SHORT)) {
    const name = kebab(k)
    out.push(`--ek-${SHORT[k]}:var(--evokai-${name},var(--evokai-${name}-${scheme},${p[k as keyof Palette] as string}));`)
  }
  p.series.forEach((c, i) => out.push(`--ek-s${i + 1}:var(--evokai-series-${i + 1},var(--evokai-series-${i + 1}-${scheme},${c}));`))
  return out.join('')
}

const RAISED = (scheme: 'light' | 'dark') =>
  scheme === 'light'
    ? '--ek-ground:color-mix(in oklab,var(--ek-muted) 42%,var(--ek-surface));--ek-raised:var(--ek-surface);--ek-lift:0 0 0 1px color-mix(in oklab,var(--ek-text) 8%,transparent),0 1px 2px color-mix(in oklab,var(--ek-text) 5%,transparent),0 8px 20px -12px color-mix(in oklab,var(--ek-text) 22%,transparent);'
    : '--ek-ground:var(--ek-surface);--ek-raised:var(--ek-muted);--ek-lift:0 0 0 1px var(--ek-border),0 8px 20px -12px rgb(0 0 0/.6);'

const DERIVED = `--ek-tint:color-mix(in oklab,var(--ek-accent) 12%,var(--ek-raised));--ek-hi:var(--ek-s1);--ek-ghost:color-mix(in oklab,var(--ek-s1) 30%,var(--ek-border));--ek-rest:color-mix(in oklab,var(--ek-subtle) 45%,var(--ek-border));`

/** The custom properties and the scheme switch: kept even when the host is `unstyled`, so a skin can use them. */
const TOKENS = `
:host{all:initial;${tokens(LIGHT, 'light')}${RAISED('light')}${DERIVED}
--ek-font:var(--evokai-font,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif);
--ek-display:var(--evokai-display-font,var(--ek-font));
--ek-radius:var(--evokai-radius,20px);--ek-ease:cubic-bezier(.23,1,.32,1);
--ek-z:var(--evokai-z,2147483000);
--ek-aurora-1:var(--evokai-aurora-1,var(--ek-s2));--ek-aurora-2:var(--evokai-aurora-2,var(--ek-accent));--ek-aurora-3:var(--evokai-aurora-3,var(--ek-s1));
--evokai-orb-ink-default:${ORB.ink};
font-family:var(--ek-font);color:var(--ek-text);font-size:14px;line-height:1.5}
@media (prefers-color-scheme:dark){:host(:not([scheme=light])){${tokens(DARK, 'dark')}${RAISED('dark')}${DERIVED}}}
:host([scheme=dark]){${tokens(DARK, 'dark')}${RAISED('dark')}${DERIVED}}
:host([hidden]){display:none}
*,*::before,*::after{box-sizing:border-box}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer}
button:disabled{cursor:default;opacity:.4}
slot{display:contents}
slot[name=orb]::slotted(*){display:block;width:100%;height:100%;pointer-events:none}
.orbimg{display:block;width:100%;height:100%;object-fit:contain;pointer-events:none}
`

/** The default look. */
const LOOK = `
:focus-visible{outline:2px solid var(--ek-accent);outline-offset:2px}
.sub{color:var(--ek-subtle)}.strong{font-weight:600}.num{font-variant-numeric:tabular-nums}
.ib{display:grid;place-items:center;flex:none;width:32px;height:32px;border-radius:9px;color:var(--ek-subtle)}
.ib:hover{background:color-mix(in oklab,var(--ek-text) 6%,transparent);color:var(--ek-text)}

/* the travelling orb: one canvas at its largest size, scaled (--k is the inverse scale, for shadows that keep their size) */
.orbfly{will-change:transform}
.orbcore{position:absolute;inset:0;border-radius:50%;box-shadow:0 calc(4px*var(--k,1)) calc(20px*var(--k,1)) color-mix(in oklab,var(--evokai-orb-main,${ORB.main}) 35%,transparent)}
.orbcore canvas{display:block;width:100%;height:100%;border-radius:50%}
.orbr{position:absolute;inset:0;border-radius:50%;box-shadow:inset 0 0 0 calc(1px*var(--k,1)) rgb(255 255 255/.14);pointer-events:none}
.orbfly[data-at=center] .orbcore{box-shadow:0 calc(12px*var(--k,1)) calc(28px*var(--k,1)) color-mix(in oklab,var(--evokai-orb-main,${ORB.main}) 38%,transparent)}
.orbfly[data-at=launcher][data-phase=idle] .orbcore{animation:ekpulse 4.2s ease-in-out infinite}
@keyframes ekpulse{0%,100%{box-shadow:0 calc(4px*var(--k,1)) calc(20px*var(--k,1)) color-mix(in oklab,var(--evokai-orb-main,${ORB.main}) 30%,transparent)}50%{box-shadow:0 calc(6px*var(--k,1)) calc(30px*var(--k,1)) color-mix(in oklab,var(--evokai-orb-main,${ORB.main}) 50%,transparent)}}
.orbfly .ringfx{position:absolute;left:-50%;top:-50%;width:200%;height:200%;pointer-events:none}
.oslot{position:relative;display:inline-grid;place-items:center;flex:none}
.oslot:not([data-here])>slot{visibility:hidden}
.oslot.launch{min-width:60px;min-height:60px;border-radius:50%}
.oslot.head{width:36px;height:36px;transition:width .45s cubic-bezier(.2,.8,.2,1),margin .45s cubic-bezier(.2,.8,.2,1)}
.oslot.mid{width:clamp(96px,22vh,168px);height:clamp(96px,22vh,168px)}

/* launcher, bubble and panel: one orb on screen, so the launcher hides while the panel is open */
.dock{position:fixed;bottom:var(--evokai-launcher-bottom,24px);right:var(--evokai-launcher-side,24px);z-index:var(--ek-z)}
:host([position=bottom-left]) .dock{right:auto;left:var(--evokai-launcher-side,24px)}
.launcher{position:relative;display:block;border-radius:999px;transition:transform .3s}
.launcher[data-hidden]{visibility:hidden;pointer-events:none}
.launcher:hover{transform:scale(1.05)}
.launcher:focus-visible{outline-offset:4px}
.vbubble{position:absolute;right:calc(100% + 16px);bottom:6px;width:min(21rem,calc(100vw - 100% - 48px));max-height:min(62vh,540px);display:flex;flex-direction:column;gap:9px;overflow-y:auto;padding:12px 14px;border-radius:18px 18px 5px 18px;background:var(--ek-ground);box-shadow:var(--ek-lift),0 24px 48px -22px rgb(0 0 0/.45);font-size:15px;transform-origin:right bottom;animation:ekbubble .28s var(--ek-ease) both}
.vbubble.small{width:auto;white-space:nowrap}
:host([position=bottom-left]) .vbubble{right:auto;left:calc(100% + 16px);border-radius:18px 18px 18px 5px;transform-origin:left bottom;animation-name:ekbubblel}
:host([position=bottom-left]) @keyframes ekbubble{from{opacity:0;transform:translateX(12px) scale(.96)}}
@keyframes ekbubblel{from{opacity:0;transform:translateX(-12px) scale(.96)}}
.vst{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--ek-subtle)}
.sbubble{overflow:visible;padding:10px}
.slist{min-height:0;overflow-y:auto;padding:4px 4px 2px;font-size:15px;line-height:1.55;scrollbar-width:thin}
.sform{display:flex;align-items:center;gap:4px;padding:4px 4px 4px 12px;border-radius:14px;background:var(--ek-raised);box-shadow:var(--ek-lift)}
.sform:focus-within{box-shadow:0 0 0 1.5px var(--ek-accent)}
.sform input{flex:1;min-width:0;height:32px;border:0;outline:0;background:transparent;color:var(--ek-text);font:15px var(--ek-font)}
.sform input::placeholder{color:var(--ek-subtle)}
.sform .cb{width:32px;height:32px}
.unread{position:fixed;right:26px;bottom:68px;z-index:calc(var(--ek-z) + 2);width:14px;height:14px;border-radius:50%;background:var(--ek-accent);box-shadow:0 0 0 2.5px var(--ek-surface);pointer-events:none;animation:ekpop .25s var(--ek-ease)}
:host([position=bottom-left]) .unread{right:auto;left:70px}
.asksel{position:fixed;z-index:calc(var(--ek-z) + 2);display:flex;align-items:center;gap:7px;height:36px;padding:0 13px;border-radius:10px;background:var(--ek-brand);color:var(--ek-on-brand);font-size:13.5px;font-weight:500;white-space:nowrap;box-shadow:0 14px 30px -12px rgb(0 0 0/.5);transform:translateX(-50%);animation:ekpop .14s var(--ek-ease)}
.hop{display:inline-flex;gap:3px}.hop b{width:4px;height:4px;border-radius:50%;background:currentColor;animation:ekhop 1s ease-in-out infinite}
.hop b:nth-child(2){animation-delay:.15s}.hop b:nth-child(3){animation-delay:.3s}
@keyframes ekhop{40%{transform:translateY(-3px);opacity:.4}}
.vtxt{margin:0;font:15px/1.45 var(--ek-font);color:var(--ek-text);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.vtxt .heard{font-style:italic}
.vchip{display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:12px;background:var(--ek-muted);font-size:12.5px}
.vchip svg{flex:none;color:var(--ek-subtle)}
.vct{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.vchip button{font-weight:600;color:var(--ek-accent)}
.vchip button:hover{text-decoration:underline}
.vfile{white-space:normal}
.vfile .fic,.vfile .fdl span{display:none}
.vfile .fname{white-space:normal;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.acts{position:absolute;left:50%;margin-left:-18px;bottom:100%;padding-bottom:12px;display:flex;flex-direction:column;gap:8px;opacity:0;transform:translateY(8px);pointer-events:none;transition:opacity .2s,transform .2s}
.dock:is([data-mini],[data-idle]):is(:hover,:has(.launcher:focus-visible,.acts :focus-visible)) .acts{opacity:1;transform:none;pointer-events:auto}
.ab{display:grid;place-items:center;width:36px;height:36px;border-radius:50%;background:var(--ek-surface);box-shadow:0 0 0 1px var(--ek-border),0 8px 18px -10px rgb(0 0 0/.5);color:var(--ek-subtle)}
.ab:hover{color:var(--ek-text)}
.ab.fin{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}
.ab.muted{color:var(--ek-danger)}
.panel{position:fixed;z-index:var(--ek-z);bottom:20px;right:20px;top:max(20px,calc(100vh - 740px));width:min(25.5rem,calc(100vw - 32px));display:flex;flex-direction:column;overflow:hidden;
background:var(--ek-ground);border:1px solid var(--ek-border);border-radius:var(--ek-radius);box-shadow:0 2px 6px rgb(0 0 0/.05),0 30px 70px -28px rgb(0 0 0/.42);transform-origin:50% 100%}
:host([position=bottom-left]) .panel{right:auto;left:20px}
:host([data-layout=wide]) .panel{top:20px;width:min(860px,calc(100vw - 40px))}
:host([data-layout=wide]) :is(.list>*,.composer>*,.notice,.mask){width:100%;max-width:660px;margin-inline:auto}
:host([data-layout=side]) .panel{top:0;right:0;bottom:0;width:min(var(--ek-side,408px),100vw);border-width:0 0 0 1px;border-radius:0;box-shadow:none}
:host([data-layout=side][position=bottom-left]) .panel{left:0;border-width:0 1px 0 0}
.edge{position:absolute;inset:0 auto 0 0;z-index:4;width:6px;cursor:ew-resize;touch-action:none}
.edge:is(:hover,:focus-visible){background:color-mix(in oklab,var(--ek-accent) 40%,transparent);outline:none}
:host([position=bottom-left]) .edge{inset:0 0 0 auto}
.panel[data-box=pre]{opacity:0;pointer-events:none}
.panel[data-box=in]{animation:ekboxin .32s cubic-bezier(.2,.8,.2,1) both}
.panel[data-box=out]{animation:ekboxout .24s cubic-bezier(.4,0,1,1) both;pointer-events:none}
@keyframes ekboxin{from{opacity:0;transform:translateY(18px) scale(.985)}}
@keyframes ekboxout{to{opacity:0;transform:translateY(18px) scale(.985)}}
@media (max-width:640px){.panel,:host([data-layout]) .panel{inset:0;width:auto;border-radius:0;border:0}.edge{display:none}.composer{padding-bottom:max(12px,env(safe-area-inset-bottom))}}
:host([data-layout=page]){display:block;position:relative}
:host([data-layout=page]) .panel{position:absolute;inset:0;width:auto;border:0;border-radius:0;box-shadow:none}
:host([data-layout=page]) :is(.list>*,.composer>*,.notice,.mask){width:100%;max-width:760px;margin-inline:auto}
.aurora{position:absolute;inset:0 0 auto;height:160px;pointer-events:none;overflow:hidden;opacity:.38}
.aurora i{position:absolute;width:220px;height:220px;border-radius:50%;filter:blur(60px);background:var(--ek-aurora-1);top:-140px;left:-40px;animation:ekdrift 18s ease-in-out infinite alternate}
.aurora i:nth-child(2){background:var(--ek-aurora-2);left:auto;right:-60px;top:-160px;animation-duration:23s}
.aurora i:nth-child(3){background:var(--ek-aurora-3);left:40%;top:-180px;opacity:.6;animation-duration:29s}
@keyframes ekdrift{to{transform:translate(30px,20px) scale(1.1)}}
header{position:relative;display:flex;align-items:center;gap:10px;min-height:62px;padding:10px 10px 6px 16px}
.logo{width:36px;height:36px;object-fit:contain;border-radius:12px}
.ht{flex:1;min-width:0}
.title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font:600 17px/1.25 var(--ek-display);letter-spacing:-.01em;color:var(--ek-text)}
.tbtn{display:flex;align-items:center;gap:4px;max-width:100%;margin:0 -6px;padding:1px 6px;border-radius:8px}
.tbtn:hover{background:color-mix(in oklab,var(--ek-text) 6%,transparent)}
.tbtn span{overflow:hidden;text-overflow:ellipsis}
.tbtn svg{flex:none;color:var(--ek-subtle);transition:transform .2s var(--ek-ease)}.tbtn[aria-expanded=true] svg{transform:rotate(180deg)}
.ht .sub{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12.5px;line-height:1.3}
.hb{display:flex}
.panel[data-layer=voice] .oslot.head{width:0;margin-right:-12px;overflow:hidden}
.panel[data-layer=voice] .tag::before{content:"";display:inline-block;width:7px;height:7px;margin-right:6px;border-radius:50%;background:var(--ek-accent);vertical-align:1px;animation:ekblink 1.6s ease-in-out infinite}
.ib.min{color:var(--ek-accent);animation:ekpop .25s ease-out}
@keyframes ekpop{from{opacity:0;transform:scale(.6)}}

/* the two layers of the panel's body, crossfading: the chat and voice mode */
.body{position:relative;flex:1;min-height:0}
.layer{position:absolute;inset:0;display:flex;flex-direction:column;transition:opacity .3s,transform .4s cubic-bezier(.2,.8,.2,1),visibility 0s .4s}
.layer.voice{opacity:0;visibility:hidden;align-items:center;padding:6px 22px 0}
.panel[data-layer=voice] .layer.chat{opacity:0;transform:translateY(14px);visibility:hidden}
.panel[data-layer=chat] .layer.chat,.panel[data-layer=voice] .layer.voice{opacity:1;visibility:visible;transform:none;transition-delay:.15s,.15s,0s}
.stagebox{flex:1;min-height:0;width:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;text-align:center}
.layer.voice .status{margin:0}
.layer.voice .subtitles{min-height:4.2em;max-width:20rem;font-size:1.15rem;line-height:1.4;letter-spacing:-.005em}
.vnote{margin:0;max-width:20rem;font-size:12px}
.vcards{width:100%;min-height:0;overflow-y:auto;display:flex;flex-direction:column;gap:10px;text-align:left}
.layer.voice .vcard{padding:12px 14px;background:var(--ek-surface)}
.layer.voice .controls{padding:14px 0 6px;gap:12px}
.layer.voice .round{width:46px;height:46px}
.layer.voice .switch{margin-bottom:12px;font-size:13px}
.history{position:relative;margin:8px 16px 0;max-height:15rem;overflow-y:auto;border-radius:16px;background:color-mix(in oklab,var(--ek-muted) 80%,transparent)}
.history button{display:block;width:100%;padding:10px 16px;text-align:left;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.history button:hover{background:var(--ek-muted)}
.history button[aria-current]{color:var(--ek-accent)}
.history p{margin:0;padding:12px 16px;font-size:14px}
.list{position:relative;flex:1;overflow-y:auto;padding:14px 18px 20px;display:flex;flex-direction:column;gap:22px;font-size:15px;line-height:1.6;scrollbar-width:thin;scrollbar-color:color-mix(in oklab,var(--ek-subtle) 35%,transparent) transparent}
.starters{display:flex;flex-direction:column;justify-content:flex-end;flex:1}
.greet{margin:0 0 14px;padding:0 6px;font:600 24px/1.18 var(--ek-display);letter-spacing:-.02em;color:var(--ek-text);text-wrap:balance}
.starter{position:relative;padding:12px 28px 12px 6px;border-bottom:1px solid var(--ek-border);text-align:left;font-size:15px;line-height:1.4;color:var(--ek-text);transition:background .15s}
.starter::after{content:"";position:absolute;right:10px;top:50%;width:7px;height:7px;margin-top:-4px;border:solid var(--ek-subtle);border-width:1.6px 1.6px 0 0;transform:rotate(45deg);transition:transform .2s var(--ek-ease)}
.starter:hover{background:color-mix(in oklab,var(--ek-text) 4%,transparent)}.starter:hover::after{transform:translateX(2px) rotate(45deg)}
.msg.user{display:flex;justify-content:flex-end}
.msg.assistant{display:flex;flex-direction:column;gap:12px}
.bubble{max-width:84%;padding:8px 14px;border-radius:16px 16px 5px 16px;line-height:1.45;background:var(--ek-brand);color:var(--ek-on-brand);white-space:pre-wrap;overflow-wrap:anywhere}
/* the steps: a thread of icons, open while the agent works */
.trace{display:flex;flex-direction:column;font-size:13.5px;line-height:1.45;color:var(--ek-subtle)}
.tsum{align-self:flex-start;display:inline-flex;align-items:center;gap:8px;margin:-4px 0 -4px -6px;padding:4px 8px 4px 6px;border-radius:9px;color:var(--ek-subtle);font-variant-numeric:tabular-nums;transition:background .15s,color .15s;animation:ekin .25s ease-out}
.tsum:hover{background:color-mix(in oklab,var(--ek-text) 6%,transparent);color:var(--ek-text)}
.tsum>svg{transition:transform .3s var(--ek-ease)}.tsum[aria-expanded=true]>svg{transform:rotate(180deg)}
.tkinds{display:inline-flex}.tkinds span{display:grid;place-items:center;width:20px;height:20px;border-radius:50%;background:var(--ek-raised);box-shadow:0 0 0 1px var(--ek-border),0 0 0 2.5px var(--ek-ground);color:color-mix(in oklab,var(--ek-accent) 60%,var(--ek-text))}.tkinds span+span{margin-left:-5px}
.tfold{display:grid;grid-template-rows:0fr;transition:grid-template-rows .32s var(--ek-ease)}.tfold[data-open]{grid-template-rows:1fr}
.tlist{min-height:0;overflow:hidden}.tlist[hidden]{display:block;visibility:hidden;transition:visibility 0s .32s}
.trace:not([data-working]) .tsum+.tfold[data-open]{margin-top:8px}
.tool{position:relative;display:grid;grid-template-columns:22px minmax(0,1fr) auto;align-items:start;column-gap:8px;padding:3px 0;color:var(--ek-text);animation:ekstep .32s var(--ek-ease)}
.tool:not(:last-child)::before{content:"";position:absolute;left:10.5px;top:26px;bottom:-3px;width:1px;background:var(--ek-border)}
.ti{display:grid;place-items:center;width:22px;height:22px;margin-top:-1px;border-radius:7px;color:var(--ek-subtle);background:color-mix(in oklab,var(--ek-text) 5%,transparent)}
.tool.start .ti{background:none}.tool.error .ti{color:var(--ek-danger)}.tool:is(.retried,.skipped,.stopped){color:var(--ek-subtle)}
.tl0{overflow-wrap:anywhere}
.tt{font-size:12px;line-height:20px;color:var(--ek-subtle);font-variant-numeric:tabular-nums}
.now{display:flex;align-items:center;gap:8px;min-height:22px;font-size:13.5px}
@keyframes ekstep{from{opacity:0;transform:translateY(6px)}}
.px{display:grid;grid-template-columns:repeat(3,3.5px);gap:1.5px;place-content:center;width:22px;height:22px}
.px i{width:3.5px;height:3.5px;border-radius:1px;background:var(--ek-accent);animation:ekpx 1.3s ease-in-out infinite}
.px i:is(:nth-child(2),:nth-child(4)){animation-delay:.12s}.px i:is(:nth-child(3),:nth-child(5),:nth-child(7)){animation-delay:.24s}.px i:is(:nth-child(6),:nth-child(8)){animation-delay:.36s}.px i:nth-child(9){animation-delay:.48s}
@keyframes ekpx{0%,70%,100%{opacity:.22}30%{opacity:1}}
.shine{background:linear-gradient(100deg,var(--ek-subtle) 35%,var(--ek-text) 50%,var(--ek-subtle) 65%) 0 0/250% 100%;-webkit-background-clip:text;background-clip:text;color:transparent;animation:ekshine 1.8s linear infinite}
@keyframes ekshine{from{background-position:120% 0}to{background-position:-60% 0}}
.quoted{display:block;margin:0 0 6px;padding-left:9px;border-left:2px solid currentColor;font-size:13px;line-height:1.4;opacity:.78;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.msg.assistant>:is(.viz,.fcrow){padding:16px;border-radius:16px;background:var(--ek-raised);box-shadow:var(--ek-lift)}
.cite{position:relative;font-size:.68em;line-height:0;margin:0 1px;font-weight:600}
.cite>a,.cite>span:first-child{display:inline-block;min-width:1.7em;padding:.75em .4em;border-radius:5px;background:var(--ek-tint);color:color-mix(in oklab,var(--ek-accent) 55%,var(--ek-text));text-decoration:none;text-align:center;cursor:default}
.cite>a{cursor:pointer}.cite>a:hover,.cite>a:focus-visible{background:var(--ek-brand);color:var(--ek-on-brand)}
.doubt>button{appearance:none;min-width:1.7em;padding:.75em .4em;border:0;border-radius:5px;background:none;box-shadow:inset 0 0 0 1px color-mix(in oklab,var(--ek-subtle) 55%,transparent);color:var(--ek-subtle);font:inherit;line-height:0;text-align:center;cursor:help}
.doubt>button:is(:hover,:focus-visible){background:var(--ek-tint);color:var(--ek-text)}
.unchecked{margin:0;color:var(--ek-subtle);font-size:13px;line-height:1.45}
.citecard{position:fixed;z-index:5;display:flex;flex-direction:column;gap:6px;padding:12px 14px;border-radius:14px;background:var(--ek-raised);box-shadow:var(--ek-lift),0 18px 40px -18px rgb(0 0 0/.45);font:400 13px/1.45 var(--ek-font);text-align:left;pointer-events:none;animation:ekin .14s ease-out}
.sources{font-size:13px;line-height:1.45}
.sources-title{display:inline-flex;align-items:center;gap:7px;margin-left:-6px;padding:4px 8px 4px 6px;border-radius:9px;color:var(--ek-subtle);cursor:pointer;list-style:none}
.sources-title::-webkit-details-marker{display:none}
.sources-title:hover{background:color-mix(in oklab,var(--ek-text) 6%,transparent);color:var(--ek-text)}
.sources-title>svg{transition:transform .2s var(--ek-ease)}.sources[open] .sources-title>svg{transform:rotate(180deg)}
.snums{display:inline-flex}.snums i{display:grid;place-items:center;width:20px;height:20px;border-radius:50%;background:var(--ek-tint);box-shadow:0 0 0 2px var(--ek-ground);color:color-mix(in oklab,var(--ek-accent) 55%,var(--ek-text));font:600 10.5px/1 var(--ek-font)}.snums i+i{margin-left:-5px}
.sources ol{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:8px}
.sources li{display:flex;flex-direction:column;gap:5px;padding:11px 13px;border-radius:13px;background:var(--ek-raised);box-shadow:var(--ek-lift);animation:ekstep .25s var(--ek-ease)}
.src-head{display:flex;align-items:flex-start;gap:8px;color:var(--ek-subtle)}.src-head svg{flex:none;margin-top:2px}
.src-n{flex:none;margin-left:auto;font-size:11.5px;line-height:19px;font-weight:600;color:var(--ek-subtle)}
.src-title{min-width:0;font-weight:600;color:var(--ek-text);text-decoration:none;overflow-wrap:anywhere}
a.src-title:hover{text-decoration:underline}
.src-where{font-size:12px;color:var(--ek-subtle)}
.src-snippet{color:color-mix(in oklab,var(--ek-text) 78%,var(--ek-subtle));display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.tool-args{grid-column:2/-1;margin-top:3px;padding:4px 8px;border-radius:7px;background:color-mix(in oklab,var(--ek-text) 5%,transparent);font:11px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--ek-subtle);overflow-wrap:anywhere;white-space:pre-wrap}
.reasoning{font-size:12px;color:var(--ek-subtle)}
.reasoning summary{cursor:pointer;width:max-content;max-width:100%}
.reasoning summary:focus-visible{outline:2px solid var(--ek-accent);outline-offset:2px;border-radius:4px}
.reasoning-text{margin:6px 0 0;padding-left:10px;border-left:2px solid var(--ek-border);white-space:pre-wrap;overflow-wrap:anywhere}
@keyframes ekblink{50%{opacity:.3}}
.nav{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--ek-subtle)}
.err{font-size:12px;color:var(--ek-danger)}
.files{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.composer>.files{padding:0 8px 8px}
.bubble .files{margin-bottom:6px}
.file{display:inline-flex;align-items:center;gap:6px;max-width:200px;padding:4px 8px;border-radius:10px;font-size:12px;box-shadow:inset 0 0 0 1px var(--ek-border)}
.file img{width:28px;height:28px;object-fit:cover;border-radius:6px}
.fname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.shot{max-width:160px;max-height:160px;border-radius:12px;object-fit:cover}
.filecard{display:flex;flex-direction:column;gap:6px;max-width:100%}
.fcrow{display:flex;align-items:center;gap:12px;padding:10px;border-radius:14px;background:var(--ek-raised);box-shadow:var(--ek-lift)}
.fic{display:grid;place-items:center;flex:none;width:38px;height:38px;border-radius:10px;background:var(--ek-tint);color:color-mix(in oklab,var(--ek-accent) 55%,var(--ek-text))}
.fmeta{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1}
.fmeta .fname{font-size:13.5px;line-height:1.35;font-weight:500;color:var(--ek-text);white-space:normal;overflow-wrap:anywhere}
.finfo{font-size:12px;color:var(--ek-subtle);font-variant-numeric:tabular-nums}
.fdl{display:inline-flex;align-items:center;gap:6px;flex:none;padding:8px 12px;border-radius:9px;font-size:13px;font-weight:500;background:var(--ek-brand);color:var(--ek-on-brand);transition:opacity .15s}
.fdl:hover:not(:disabled){opacity:.9}
.fdl[aria-busy=true]{cursor:progress}
.fbrow{display:flex;align-items:center;gap:2px;margin:-6px 0 0 -7px}.fbrow:empty{display:none}
.fb{display:flex;gap:2px;color:color-mix(in oklab,var(--ek-subtle) 70%,transparent)}
.fb button{display:grid;place-items:center;width:28px;height:28px;border-radius:8px}.fb button:hover{background:color-mix(in oklab,var(--ek-text) 6%,transparent);color:var(--ek-text)}
.fb button[aria-pressed=true]{background:var(--ek-tint);color:var(--ek-accent)}
.msg.user{align-items:flex-end;flex-direction:column}.msg.user .fb{opacity:0;transition:opacity .15s}.msg.user:is(:hover,:focus-within) .fb{opacity:1}@media (hover:none){.msg.user .fb{opacity:1}}
.notice{margin:0 12px 8px;display:flex;align-items:center;gap:10px;padding:10px 14px;border-radius:14px;background:var(--ek-raised);font-size:13.5px;color:var(--ek-subtle);box-shadow:var(--ek-lift)}
.spin{width:14px;height:14px;flex:none;border-radius:50%;border:2px solid var(--ek-accent);border-top-color:transparent;animation:ekspin 1s linear infinite}
@keyframes ekspin{to{transform:rotate(1turn)}}
.composer{position:relative;padding:4px 12px 12px}
.field{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:2px 4px;padding:6px;border-radius:18px;background:var(--ek-raised);box-shadow:var(--ek-lift);transition:box-shadow .15s}
.field:focus-within{box-shadow:0 0 0 1.5px var(--ek-accent),0 10px 24px -14px color-mix(in oklab,var(--ek-text) 35%,transparent)}
.quote{display:flex;align-items:flex-start;gap:6px;flex-basis:100%;margin:2px 2px 0;padding:6px 4px 6px 10px;border-radius:12px;background:var(--ek-tint);font-size:13px;line-height:1.4;color:var(--ek-text)}
.quote span{flex:1;min-width:0;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.quote .ib{width:22px;height:22px}
textarea{flex:1 0 100%;padding:7px 9px;min-height:2.4rem;max-height:10rem;field-sizing:content;resize:none;border:0;background:transparent;color:var(--ek-text);font:15px/1.5 var(--ek-font);outline:none;scrollbar-width:thin;scrollbar-color:color-mix(in oklab,var(--ek-subtle) 40%,transparent) transparent}
textarea::placeholder{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
textarea::placeholder{color:var(--ek-subtle)}
textarea:focus-visible{outline:none}
.cb{display:grid;place-items:center;flex:none;width:36px;height:36px;border-radius:999px;color:var(--ek-subtle);transition:background .15s,color .15s}
.cb:hover:not(:disabled){background:color-mix(in oklab,var(--ek-text) 6%,transparent);color:var(--ek-text)}
.cb.on,.cb.send{background:var(--ek-brand);color:var(--ek-on-brand)}
:is(.cb.on,.cb.send):hover:not(:disabled){background:var(--ek-brand);color:var(--ek-on-brand);opacity:.9}

/* buttons, header menu */
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:32px;padding:6px 14px;border-radius:999px;font-size:13px;line-height:1.2;box-shadow:inset 0 0 0 1px var(--ek-border);transition:background .15s,box-shadow .15s,color .15s}
.btn:hover:not(:disabled){box-shadow:inset 0 0 0 1.5px var(--ek-accent)}
.btn.primary{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}.btn.primary:hover:not(:disabled){opacity:.9;box-shadow:none}
.btn.danger{background:var(--ek-danger);color:var(--ek-surface);box-shadow:none}.btn.danger:hover:not(:disabled){opacity:.9;box-shadow:none}
.btn.quiet{box-shadow:none;color:var(--ek-subtle);padding:6px 10px}.btn.quiet:hover:not(:disabled){color:var(--ek-text);background:color-mix(in oklab,var(--ek-text) 6%,transparent);box-shadow:none}
.btn.quiet.danger{background:none;color:var(--ek-danger)}.btn.quiet.danger:hover:not(:disabled){background:color-mix(in oklab,var(--ek-danger) 10%,transparent);color:var(--ek-danger)}
.menuwrap{position:relative;display:inline-flex}
.scrim{position:fixed;inset:0;z-index:2}
.menu{position:absolute;right:0;top:38px;z-index:3;min-width:13rem;padding:6px;border-radius:14px;background:var(--ek-raised);box-shadow:var(--ek-lift),0 18px 40px -18px rgb(0 0 0/.4);animation:ekin .14s ease-out}
.menu [role=menuitem]{display:flex;align-items:center;gap:10px;width:100%;padding:8px 10px;border-radius:9px;text-align:left;font-size:14px;white-space:nowrap;color:var(--ek-text)}
.menu [role=menuitem] svg{color:var(--ek-subtle);flex:none}
.menu [role=menuitem]:hover,.menu [role=menuitem]:focus-visible{background:var(--ek-muted);outline:none}
@keyframes ekin{from{opacity:0;transform:translateY(-4px)}}

/* memory */
.memory{position:relative;flex:1;min-height:0;display:flex;flex-direction:column}
.mhead{display:flex;align-items:center;gap:6px;padding:8px 16px 4px}
.mtitle{margin:0;font:600 15px/1.35 var(--ek-display);color:var(--ek-text);outline:none}
.mscroll{flex:1;overflow-y:auto;padding:4px 20px 16px;display:flex;flex-direction:column;gap:18px}
.mintro{margin:0;font-size:13px}
.mstate{display:flex;flex-direction:column;align-items:flex-start;gap:12px;margin:8px 0 0;font-size:14px}
.mstate p{margin:0}
div.mstate[role=status]{flex-direction:row;align-items:center}
.moff{padding:16px;border-radius:16px;background:var(--ek-muted);border:1px solid var(--ek-border)}
.mgroup h3{margin:0 0 6px;font-weight:600;color:var(--ek-subtle);text-transform:uppercase;letter-spacing:.04em;font-size:11px}
.mgroup ul{list-style:none;margin:0;padding:0;border-radius:16px;border:1px solid var(--ek-border);overflow:hidden}
.mitem{display:flex;align-items:flex-start;gap:8px;padding:10px 6px 10px 14px}
.mitem+.mitem{border-top:1px solid var(--ek-border)}
.mbody{flex:1;min-width:0}
.mtext{margin:0;font-size:14px;overflow-wrap:anywhere;white-space:pre-wrap}
.mmeta{margin:2px 0 0;font-size:11.5px;color:var(--ek-subtle)}
.mbody .err{margin:4px 0 0}
.mact{display:flex;flex:none;opacity:.55;transition:opacity .15s}
.mitem:hover .mact,.mitem:focus-within .mact{opacity:1}
.mact .ib{width:28px;height:28px}
.mitem.editing{display:block;padding:10px;background:var(--ek-muted)}
.medit{display:flex;flex-direction:column;gap:8px}
.medit textarea{width:100%;min-height:4.5rem;padding:8px 10px;border-radius:12px;border:1px solid var(--ek-border);background:var(--ek-surface);font-size:14px}
.medit textarea:focus{border-color:var(--ek-accent)}
.medit textarea[aria-invalid=true]{border-color:var(--ek-danger)}
.medit .err{margin:0}
.conn .mtext{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-weight:500}
.cdot{width:8px;height:8px;border-radius:50%;background:var(--ek-rest)}
.cdot[data-status=connected]{background:var(--ek-s1);box-shadow:0 0 0 3px color-mix(in oklab,var(--ek-s1) 25%,transparent)}
.cdot[data-status=expired]{background:var(--ek-danger)}
.cstate{font-weight:400;font-size:12px;color:var(--ek-subtle)}
.conn .mact{opacity:1;align-self:center;padding-right:8px}
.conn .mconfirm{margin-top:8px}
.connect .ct{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:500}
.connect p{margin:0;font-size:13px}
.connect[data-state=connected] .ct{color:var(--ek-subtle)}
.mfoot{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;padding:10px 20px 16px;border-top:1px solid var(--ek-border)}
.mfoot>.btn.quiet:first-child{margin-left:-10px}.mfoot>.btn.quiet:last-child{margin-right:-10px}
.mconfirm{flex:1;display:flex;flex-direction:column;gap:10px;font-size:13px}
.mconfirm p{margin:0}
.mask{margin:0 16px 8px;display:flex;flex-direction:column;gap:10px;padding:12px 14px;border-radius:16px;background:var(--ek-muted);border:1px solid var(--ek-border);font-size:13px;animation:ekin .2s ease-out}
.mask p{margin:0;color:var(--ek-text)}

/* usage */
.usage{position:relative;display:inline-flex}
.ring{width:24px;height:24px;transform:rotate(-90deg)}
.ring circle{transition:stroke-dasharray .6s ease,stroke .6s ease}
.tip{position:absolute;right:0;top:40px;z-index:2;width:15rem;padding:14px;border-radius:16px;border:1px solid var(--ek-border);background:var(--ek-surface);font-size:12px;line-height:1.6;box-shadow:0 18px 40px -18px rgb(0 0 0/.4);display:none}
.tip.on{display:block}
.tip b{display:block;margin-bottom:8px}
.tip .grid{display:grid;grid-template-columns:1fr auto;column-gap:12px;margin-bottom:8px}

/* markdown */
.md{overflow-wrap:anywhere}
.md>*:first-child{margin-top:0}.md>*:last-child{margin-bottom:0}
.md p,.md ul,.md ol,.md blockquote,.md pre,.md .tablewrap{margin:0 0 10px}
.md h3,.md h4,.md h5,.md h6{font:600 15px/1.35 var(--ek-display);margin:14px 0 6px}
.md ul,.md ol{padding-left:20px}
.md li+li{margin-top:2px}
.md a{color:var(--ek-accent);text-decoration:underline;text-underline-offset:2px}
.md code{font:12.5px ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--ek-muted);padding:1px 5px;border-radius:6px}
.md pre{background:var(--ek-muted);padding:10px 12px;border-radius:12px;overflow-x:auto}
.md pre code{background:none;padding:0}
.md blockquote{border-left:3px solid var(--ek-border);padding-left:12px;color:var(--ek-subtle)}
.md hr{border:0;border-top:1px solid var(--ek-border);margin:12px 0}
.tablewrap{overflow-x:auto}
.md table{border-collapse:collapse;font-size:13px;width:100%}
.md th,.md td{overflow-wrap:break-word;border-bottom:1px solid var(--ek-border);padding:6px 8px;text-align:left;vertical-align:top}
.md th{font-weight:600}.md .n{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}

/* the answer's components: their own look comes with them (components/styles.ts) */
.cwords{padding:12px 14px;border-radius:14px;background:var(--ek-raised);box-shadow:var(--ek-lift);font-size:14px;line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}.cwait{min-height:72px;border-radius:16px;background:var(--ek-raised);box-shadow:var(--ek-lift);opacity:.6}.ctext{margin:0;white-space:pre-line;overflow-wrap:anywhere}
.cardrow{display:flex;align-items:flex-start;gap:12px;margin:0 -18px;padding:2px 18px 12px;overflow-x:auto;scroll-snap-type:x proximity;scroll-padding:0 18px;scrollbar-width:thin}.cardrow>*{flex:0 0 min(86%,20rem);scroll-snap-align:start}

/* visuals */
.viz{margin:0;min-width:0;display:flex;flex-direction:column;gap:12px;container-type:inline-size}
.viz figcaption{display:flex;flex-direction:column;gap:1px;overflow-wrap:anywhere}
.vt{font-size:14px;font-weight:600;line-height:1.35}.vs{font-size:12px;line-height:1.4;color:var(--ek-subtle)}
.vb{min-width:0;display:flex;flex-direction:column;gap:14px}
.rd{display:flex;flex-direction:column;min-width:0}
.rv{font:600 1.75rem/1.2 var(--ek-display);letter-spacing:-.02em;color:var(--ek-text);white-space:nowrap}
.rl{display:flex;flex-wrap:wrap;column-gap:10px;font-size:12.5px;line-height:1.45;color:var(--ek-subtle);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.rl b{font-weight:500;color:var(--ek-text)}
.plot{position:relative;width:100%;border-radius:8px;touch-action:pan-y;cursor:crosshair}
.plot:focus-visible{outline:2px solid var(--ek-accent);outline-offset:4px}
.chart{display:block;max-width:100%;overflow:visible}
.chart .mk{transition:opacity .15s}.chart .ln{stroke-dasharray:1;animation:ekdraw .9s var(--ek-ease)}
@keyframes ekdraw{from{stroke-dashoffset:1}to{stroke-dashoffset:0}}
.picture{display:block;max-width:100%;height:auto;border-radius:6px}
.tx{fill:var(--ek-subtle);font-family:var(--ek-font);font-variant-numeric:normal;letter-spacing:0;transition:opacity .15s}.tx.strong{fill:var(--ek-text)}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12px;color:var(--ek-subtle)}
.legend span{display:inline-flex;align-items:center;gap:6px;overflow-wrap:anywhere}.legend i{flex:none;display:inline-block;width:12px;height:3px;border-radius:2px}
.bars{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:11px}
.bars li{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:end;gap:5px 14px;font-size:13px;line-height:1.35}
.bl{overflow-wrap:anywhere;color:var(--ek-subtle)}.bars .num{color:var(--ek-text)}.bars li.hi{font-weight:600}.bars li.hi .bl{color:var(--ek-text)}
.bt{grid-column:1/-1;height:6px;border-radius:999px;background:color-mix(in oklab,var(--ek-text) 6%,transparent)}.bt span{display:block;height:100%;border-radius:999px;transform-origin:0 50%;animation:ekgrow .7s var(--ek-ease)}
@keyframes ekgrow{from{transform:scaleX(0)}}
.shares{list-style:none;margin:0;padding:0;min-width:0;display:flex;flex-direction:column;font-size:13px;line-height:1.35}
.shares li{display:grid;grid-template-columns:9px minmax(0,1fr) auto 3.4rem;align-items:baseline;gap:9px;padding:7px 0}.shares li+li{border-top:1px solid var(--ek-border)}
.shares i{width:9px;height:9px;border-radius:3px}.shares .sl{overflow-wrap:anywhere}.num{white-space:nowrap}.shares .num{text-align:right}
.stack{display:flex;height:12px;gap:2px;overflow:hidden;border-radius:999px}
.sh{display:flex;align-items:center;gap:16px}.donut{flex:none;width:84px;height:84px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,8.25rem),1fr));gap:14px 20px;margin:0}
.kpis div{min-width:0;border-top:1px solid var(--ek-border);padding-top:10px}
.kpis dt{font-size:12.5px;line-height:1.35;color:var(--ek-subtle);overflow-wrap:anywhere}.kpis dd{margin:0}
.kpis .row{grid-column:1/-1}
.kv{font:600 1.75rem/1.25 var(--ek-display);letter-spacing:-.02em;white-space:nowrap}
.kn{display:flex;flex-wrap:wrap;column-gap:6px;font-size:12px;color:var(--ek-subtle)}.kn .up{color:var(--ek-accent);font-weight:500}.kn .down{color:var(--ek-danger);font-weight:500}
.steps{list-style:none;margin:0;padding:0}
.steps li{position:relative;display:grid;grid-template-columns:20px 1fr;gap:12px;padding-bottom:16px}
.steps li:last-child{padding-bottom:0}
.steps li:not(:last-child)::before{content:"";position:absolute;left:9.5px;top:22px;bottom:2px;width:1px;background:var(--ek-border)}
.steps li[data-state=done]:not(:last-child)::before{background:var(--ek-s1)}
.dot{position:relative;margin-top:2px;display:grid;place-items:center;width:20px;height:20px;border-radius:50%;box-shadow:inset 0 0 0 1px var(--ek-border);color:var(--ek-surface)}
[data-state=done] .dot{background:var(--ek-s1);box-shadow:none}[data-state=current] .dot{box-shadow:inset 0 0 0 1.5px var(--ek-s1)}
.dot svg{width:12px;height:12px}.dot i{width:8px;height:8px;border-radius:50%;background:var(--ek-hi)}
.st{min-width:0}.st .sl{display:block;font-size:13px;line-height:20px;white-space:normal}.st .sn{display:block;font-size:11px;color:var(--ek-subtle)}
[data-state=todo] .st .sl{color:var(--ek-subtle)}[data-state=current] .st .sl{font-weight:500}
.root .chip,.chip{display:inline-flex;align-items:center;gap:8px;padding:6px 12px;border-radius:10px;font-size:13.5px;line-height:1.2;box-shadow:inset 0 0 0 1px var(--ek-border)}
.chip:hover:not(:disabled){box-shadow:inset 0 0 0 1.5px var(--ek-accent)}
.chip.on{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}
.chip.faded{opacity:.4}.chip.sub{color:var(--ek-subtle)}
.chip kbd{font:600 10px var(--ek-font);opacity:.7}
.root .tree{list-style:none;margin:4px 0 0 12px;padding:0;border-left:1px solid var(--ek-border)}
.tree li{position:relative;display:flex;align-items:baseline;justify-content:space-between;gap:12px;padding:6px 0 6px 16px;font-size:12px}
.tree li::before{content:"";position:absolute;left:0;top:50%;width:10px;height:1px;background:var(--ek-border)}
.tl{min-width:0;overflow-wrap:anywhere}
.root{display:contents}
.troot{display:flex;flex-wrap:wrap;overflow-wrap:anywhere;align-items:baseline;gap:8px}
.compare{width:100%;table-layout:fixed;border-collapse:collapse;font-size:13px;line-height:1.35}
.compare th{padding-bottom:6px;text-align:left;font-weight:500;font-size:12px;vertical-align:bottom;overflow-wrap:anywhere;color:var(--ek-subtle)}.compare th:first-child{width:34%}
.compare td{border-top:1px solid var(--ek-border);padding:7px 8px 7px 0;vertical-align:top;overflow-wrap:anywhere;color:var(--ek-subtle)}
.compare tr.diff td:nth-child(2){color:var(--ek-text)}.compare tr.diff td:nth-child(3){color:var(--ek-text);font-weight:500}
@container (max-width:26rem){.compare,.compare :is(thead,tbody){display:block}.compare tr{display:grid;grid-template-columns:1fr 1fr;padding:9px 0;border-top:1px solid var(--ek-border)}.compare thead tr{padding:0 0 6px;border:0}.compare th:first-child{display:none}.compare td{border:0;padding:0 8px 0 0}.compare td:first-child{grid-column:1/-1;margin-bottom:2px;font-size:12.5px}}
.compare td i{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--ek-hi);margin-right:6px}
.card{padding:14px;border-radius:14px;background:var(--ek-raised);box-shadow:var(--ek-lift);display:flex;flex-direction:column;gap:10px}
/* what waits on the person has the accent's edge */
.card:is(.confirm,.ask)[data-state=open]{box-shadow:0 0 0 1.5px color-mix(in oklab,var(--ek-accent) 55%,var(--ek-border)),0 10px 24px -12px color-mix(in oklab,var(--ek-text) 30%,transparent)}
.card:is(.confirm,.ask):not([data-state=open]){padding:11px 14px;gap:4px}.card.ask:not([data-state=open]) .q{font-size:13.5px;font-weight:400;color:var(--ek-subtle)}
.q{margin:0;font-size:15px;font-weight:500;line-height:1.35;white-space:normal;overflow-wrap:anywhere}
.opts{display:flex;flex-direction:column;margin:0 -6px}
.opt{display:grid;grid-template-columns:18px minmax(0,1fr) auto;align-items:start;gap:10px;width:100%;padding:8px;border-radius:10px;font-size:14px;line-height:1.35;text-align:left;overflow-wrap:anywhere;color:var(--ek-text);transition:background .15s}
.opt:hover:not(:disabled,span){background:color-mix(in oklab,var(--ek-text) 6%,transparent)}
.opt>i{display:grid;place-items:center;width:18px;height:18px;border-radius:50%;box-shadow:inset 0 0 0 1.5px color-mix(in oklab,var(--ek-subtle) 60%,transparent);transition:box-shadow .15s}.opt>i.box{border-radius:5px}
.opt:hover:not(:disabled)>i{box-shadow:inset 0 0 0 1.5px var(--ek-accent)}
.opt.on>i{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none;animation:ekpop .2s ease-out}
.opt kbd{min-width:20px;padding:2px 0;border-radius:6px;background:color-mix(in oklab,var(--ek-text) 6%,transparent);color:var(--ek-subtle);font:500 11px/1.3 var(--ek-font);text-align:center}
.opt:disabled{opacity:1}.opt.faded{display:none}
.after{display:flex;flex-direction:column;margin-top:4px;border-top:1px solid var(--ek-border)}.after .starter{padding-block:10px;font-size:14px}.after .starter:last-child{border-bottom:0}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.free{display:grid;grid-template-columns:18px minmax(0,1fr) auto;align-items:center;gap:10px;margin:2px 0 0;padding:4px 4px 4px 8px;border-radius:10px;color:var(--ek-subtle)}
.free:focus-within{background:color-mix(in oklab,var(--ek-text) 6%,transparent)}.free>svg{justify-self:center}
.free input{min-width:0;height:30px;border:0;background:none;color:var(--ek-text);padding:0;font:14px var(--ek-font);outline:none}.free input::placeholder{color:var(--ek-subtle)}
.free .cb{width:28px;height:28px}.free .cb:disabled{opacity:0}
.end{display:flex;justify-content:flex-end;gap:8px}
.confirm .ct{display:flex;align-items:center;gap:9px;font-size:15px;line-height:1.35;font-weight:500}
.confirm .ct i{display:grid;place-items:center;flex:none;width:24px;height:24px;border-radius:50%;background:color-mix(in oklab,var(--ek-text) 7%,transparent);color:var(--ek-subtle)}
.confirm[data-state=open] .ct i{background:var(--ek-tint);color:color-mix(in oklab,var(--ek-accent) 60%,var(--ek-text))}
.confirm[data-state=approved] .ct i{background:var(--ek-brand);color:var(--ek-on-brand);animation:ekpop .25s ease-out}
.confirm .end{justify-content:flex-end;flex-direction:row-reverse}.confirm .end .chip{min-height:36px;padding:0 14px;font-size:14px;font-weight:500}
.confirm ul{list-style:none;margin:0;padding:0;font-size:14px;line-height:1.45}
.confirm li{border-top:1px solid var(--ek-border);padding:8px 0;white-space:pre-line;overflow-wrap:anywhere}.confirm li:first-child{border-top:0}
.confirm li small{display:block;color:var(--ek-subtle);font-size:12px;margin-top:2px}
.confirm .full{margin-top:6px}.confirm .full dl{margin:6px 0 0;padding:10px 12px;max-height:260px;overflow:auto;scrollbar-width:thin;scrollbar-color:color-mix(in oklab,var(--ek-text) 30%,transparent) transparent;border-radius:10px;background:color-mix(in oklab,var(--ek-text) 5%,transparent);font-size:13px}
.confirm .full div+div{margin-top:10px}.confirm .full dt{color:var(--ek-subtle);font-size:12px}.confirm .full dd{margin:2px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}
.msg.user .fb{justify-content:flex-end}
.confirm:not([data-state=open]) li{color:var(--ek-subtle)}

/* voice stage */
.stage{position:fixed;inset:0;z-index:calc(var(--ek-z) + 1);background:var(--ek-veil);-webkit-backdrop-filter:blur(24px) saturate(1.5);backdrop-filter:blur(24px) saturate(1.5);color:var(--ek-text)}
.center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;padding:0 16px;text-align:center}
.orbwrap{position:relative;display:grid;place-items:center}
.ringfx{position:absolute;pointer-events:none}
.big{border-radius:50%;will-change:transform;filter:drop-shadow(0 12px 28px color-mix(in oklab,var(--evokai-orb-main,${ORB.main}) 38%,transparent))}
.big canvas{display:block;border-radius:50%}
.status{margin-top:12px;min-height:20px;font-size:14px;color:var(--ek-subtle)}
.subtitles{min-height:4.5rem;max-width:35rem;margin:0;font:1.5rem/1.35 var(--ek-display)}
.said{color:var(--ek-text)}.tosay{color:var(--ek-subtle);opacity:.45}
.controls{display:flex;align-items:center;gap:14px}
.round{display:grid;place-items:center;width:52px;height:52px;border-radius:999px;background:var(--ek-surface);box-shadow:0 0 0 1px var(--ek-border);transition:background .15s,transform .15s}
.round:hover{background:var(--ek-muted)}
.round.muted{background:color-mix(in oklab,var(--ek-danger) 14%,var(--ek-surface));color:var(--ek-danger)}
.round.finish{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}.round.finish:hover{transform:scale(1.05)}
.switch{display:inline-flex;align-items:center;gap:10px;padding:6px 12px;border-radius:999px;font-size:14px;color:var(--ek-subtle)}
.switch:hover{color:var(--ek-text)}
.track{position:relative;width:36px;height:20px;border-radius:999px;background:color-mix(in oklab,var(--ek-subtle) 35%,transparent);transition:background .2s}
.knob{position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:#fff;box-shadow:0 1px 2px rgb(0 0 0/.3);transition:left .2s}
.switch[aria-checked=true] .track{background:var(--ek-brand)}.switch[aria-checked=true] .knob{left:18px}
.cards{position:absolute;right:48px;top:50%;transform:translateY(-50%);width:19rem;display:none;flex-direction:column;gap:12px}
@media (min-width:1024px){.cards{display:flex}}
.vcard{padding:16px;border-radius:16px;background:color-mix(in oklab,var(--ek-surface) 90%,transparent);box-shadow:0 0 0 1px var(--ek-border)}

@media (max-width:640px){.vbubble{max-height:42vh}}
@media (hover:none){.dock[data-mini] .acts{opacity:1;transform:none;pointer-events:auto}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}.shine{color:inherit;background:none}.launcher:hover,.round.finish:hover{transform:none}}
`

/**
 * The stylesheet of a shadow root, in the cascade layer `evokai`: a skin (unlayered CSS) always wins over it, whatever
 * its selectors. `unstyled` keeps only the tokens and a reset, for a skin that draws everything itself.
 */
export function baseCss(unstyled = false): string {
  return `@layer evokai{${TOKENS}${unstyled ? '' : LOOK}}`
}

/** The default stylesheet (tokens and look). */
export const CSS = baseCss()

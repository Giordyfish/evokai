/**
 * The components' look, downloaded with the first of them. Every colour, font and shadow is the chat's own token
 * (`--ek-*`, from the application's theme); two more, for «fine» and «attention», can be set with `--evokai-ok` and
 * `--evokai-warn` (and `-light`, `-dark`). It sits in the cascade layer of the base styles, so a skin wins over it.
 */
const DARK = '--c-ok:var(--evokai-ok,var(--evokai-ok-dark,#2dd4bf));--c-warn:var(--evokai-warn,var(--evokai-warn-dark,#fbbf24))'

const CSS = `
.c{--c-ok:var(--evokai-ok,var(--evokai-ok-light,#0f766e));--c-warn:var(--evokai-warn,var(--evokai-warn-light,#8a4b00));
--c-ink:color-mix(in oklab,var(--ek-accent) 55%,var(--ek-text));--c-hover:color-mix(in oklab,var(--ek-text) 6%,transparent);--c-line:color-mix(in oklab,var(--ek-subtle) 60%,transparent);
min-width:0;color:var(--ek-text);font-size:14.5px;line-height:1.5;text-align:left}
@media (prefers-color-scheme:dark){:host(:not([scheme=light])) .c{${DARK}}}
:host([scheme=dark]) .c{${DARK}}
.c :is(p,ul,ol,dl,dd,figure,fieldset){margin:0;padding:0}.c :is(ul,ol){list-style:none}.c [hidden]{display:none!important}
.c fieldset{min-width:0;border:0}.c hr{width:100%;height:1px;margin:0;border:0;background:var(--ek-border)}
.c form{min-width:0;margin:0}.c :where(svg).c-i{flex:none;display:block}span.c-i{display:inline-grid;place-items:center;flex:none}
.c a{color:inherit;text-underline-offset:3px;text-decoration-color:color-mix(in oklab,currentColor 45%,transparent)}
.c-sr{position:absolute;width:1px;height:1px;margin:-1px;overflow:clip;clip-path:inset(50%);white-space:nowrap}
.c-num{font-variant-numeric:tabular-nums}
.c-card{position:relative;min-width:0;padding:16px;border-radius:16px;background:var(--ek-raised);box-shadow:var(--ek-lift);display:flex;flex-direction:column;gap:12px;container-type:inline-size}
.c-in{min-width:0;display:flex;flex-direction:column;gap:10px}
.c-t{display:block;font-size:15px;font-weight:600;line-height:1.35;overflow-wrap:anywhere}.c-t.big{font-size:18px}
.c-in .c-t{font-size:14.5px}.c-t>.c-i{display:inline-block;vertical-align:-2px;margin-right:5px;color:var(--c-ink)}
.c-s{font-size:13px;line-height:1.4;font-weight:400;color:var(--ek-subtle);overflow-wrap:anywhere}.c-g>.c-s,td>.c-s,.c-fig>.c-s{display:block}.c-s.end{text-align:right;max-width:45%}
.c-p{white-space:pre-line;overflow-wrap:anywhere}
.c-row{display:flex;align-items:center;gap:12px;min-width:0}.c-row.top{align-items:flex-start}.c-row.wrap{flex-wrap:wrap}
.c-g{flex:1;min-width:0}.mid{text-align:center}
.c-acts{display:flex;flex-wrap:wrap;gap:8px}.c-acts.end{justify-content:flex-end}
.c-btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;min-height:36px;padding:7px 14px;border-radius:10px;font:500 14px/1.2 var(--ek-font);color:var(--ek-text);box-shadow:inset 0 0 0 1px var(--ek-border);transition:background .15s,box-shadow .15s,transform .12s var(--ek-ease)}
.c a.c-btn{text-decoration:none}
.c-btn:hover:not(:disabled){box-shadow:inset 0 0 0 1.5px var(--ek-accent)}.c-btn:active:not(:disabled){transform:scale(.98)}
.c-btn.primary{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}.c-btn.primary:hover:not(:disabled){opacity:.9}
.c-btn.danger{color:var(--ek-danger)}.c-btn.danger:hover:not(:disabled){background:color-mix(in oklab,var(--ek-danger) 9%,transparent);box-shadow:inset 0 0 0 1px var(--ek-danger)}
.c-btn.quiet{box-shadow:none;color:var(--ek-subtle)}.c-btn.quiet:hover:not(:disabled){background:var(--c-hover);color:var(--ek-text)}
.c-ib{display:grid;place-items:center;flex:none;width:34px;height:34px;border-radius:9px;color:var(--ek-subtle)}.c-ib:hover:not(:disabled){background:var(--c-hover);color:var(--ek-text)}
.c-badge{--c:var(--ek-subtle);display:inline-flex;align-items:center;gap:5px;flex:none;max-width:100%;padding:2px 8px 2px 6px;border-radius:7px;font-size:12.5px;line-height:18px;font-weight:500;color:var(--c);background:color-mix(in oklab,var(--c) 12%,transparent)}
.c .ok{--c:var(--c-ok)}.c .warn{--c:var(--c-warn)}.c :is(.bad,.late){--c:var(--ek-danger)}.c .go{--c:var(--c-ink)}
.c-av{display:grid;place-items:center;flex:none;width:40px;height:40px;border-radius:50%;background:var(--ek-tint);color:var(--c-ink);font-size:14px;font-weight:600}
.c-pic{display:grid;place-items:center;flex:none;width:44px;height:44px;border-radius:11px;background:var(--ek-tint);color:var(--c-ink);overflow:clip}
.c-img{display:block;width:100%;height:100%;object-fit:cover}
.c-gone{display:grid;place-items:center;width:100%;height:100%;padding:8px;font-size:12.5px;line-height:1.35;color:var(--ek-subtle);text-align:center;overflow-wrap:anywhere}
.c-held{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;width:100%;height:100%;min-height:44px;padding:6px;font-size:12.5px;line-height:1.3;color:var(--ek-subtle);background:var(--ek-tint);text-align:center;cursor:pointer;overflow:clip}.c-held span{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.c-held b{font-weight:600;color:var(--c-ink)}.c-held:hover b{text-decoration:underline}.c-held:focus-visible{outline-offset:-3px}
.c-pic .c-held{padding:0;border-radius:inherit}.c-pic .c-held :is(span,b){display:none}.c-line1 .c-held{flex-direction:row;gap:8px;border-radius:10px}.c-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.c-pair .c-s{text-align:center}
.c-lines>*{padding:10px 0;border-top:1px solid var(--ek-border)}.c-lines>:first-child{border-top:0;padding-top:0}.c-lines>:last-child{padding-bottom:0}
.c-end{display:flex;flex-direction:column;align-items:flex-end;gap:4px;flex:none;max-width:50%;text-align:right}
.c-kvs{display:grid;grid-template-columns:fit-content(52%) minmax(0,1fr);gap:7px 18px;font-size:14px;line-height:1.4}.c-kvs dt{color:var(--ek-subtle);max-width:14em;overflow-wrap:anywhere}.c-kvs dd{text-align:right;overflow-wrap:anywhere}.c-res{grid-template-columns:minmax(0,1fr) auto}.c-res dd{white-space:nowrap}
@container (max-width:360px){.c-row{flex-wrap:wrap}.c-row>.c-g:not(:empty){flex:1 1 130px}.c-row>.c-end{margin-left:auto}}
@container (max-width:250px){.c-kvs,.c-res{grid-template-columns:minmax(0,1fr);gap:0}.c-kvs dd{text-align:left;padding-bottom:7px}}
.c-big{--w:28px;font:600 min(var(--w),150cqi/var(--n,4))/1.2 var(--ek-display);letter-spacing:-.02em;white-space:nowrap}.c-big.small{--w:24px}
.up{color:var(--c-ok);font-weight:500}.down{color:var(--ek-danger);font-weight:500}
.c-chg{color:var(--c,var(--ek-subtle));font-weight:500;white-space:nowrap}.c-chg .c-i{display:inline-block!important;vertical-align:-1px;margin-right:3px}
.c-track{height:8px;border-radius:99px;background:color-mix(in oklab,var(--ek-text) 8%,transparent);overflow:clip}.c-track span{display:block;height:100%;border-radius:99px;background:var(--ek-s1);transition:width .3s var(--ek-ease)}
.c-more{display:inline-flex;align-items:center;align-self:flex-start;gap:6px;margin:-4px 0 -4px -6px;padding:4px 8px 4px 6px;border-radius:9px;font-size:13px;color:var(--ek-subtle)}.c-more:hover{background:var(--c-hover);color:var(--ek-text)}
.c summary{list-style:none;cursor:pointer;border-radius:8px}.c summary::-webkit-details-marker{display:none}
.c summary>.c-i:last-child{transition:transform .2s var(--ek-ease)}.c [open]>summary>.c-i:last-child{transform:rotate(180deg)}
.c-closed{padding:11px 14px}.c-closed .c-t{font-size:13.5px;font-weight:500}.c-tick{display:grid;place-items:center;flex:none;width:24px;height:24px;border-radius:50%;background:var(--ek-tint);color:var(--c-ink)}
.c-seg{display:flex;align-self:flex-start;max-width:100%;padding:3px;border-radius:11px;background:var(--c-hover);overflow-x:auto;scrollbar-width:none}
.c-seg button{flex:none;min-height:30px;padding:0 12px;border-radius:8px;font-size:13px;color:var(--ek-subtle);outline-offset:-2px}.c-seg button[aria-pressed=true]{background:var(--ek-raised);color:var(--ek-text);font-weight:500;box-shadow:var(--ek-lift)}

/* fields */
.c-f{display:flex;flex-direction:column;gap:5px;min-width:0}.c-f label:not(.c-opt),.c legend,.c-lab{font-size:13.5px;font-weight:500;line-height:1.35;padding:0}.c legend{margin-bottom:6px}
.c-input{width:100%;min-width:0;min-height:40px;padding:8px 11px;border-radius:10px;border:1px solid var(--c-line);background:var(--ek-surface);color:var(--ek-text);font:15px/1.4 var(--ek-font)}
.c-input::placeholder{color:var(--ek-subtle);opacity:1}
select.c-input{appearance:none;padding-right:34px;background-image:linear-gradient(45deg,transparent 50%,var(--ek-subtle) 50%),linear-gradient(-45deg,transparent 50%,var(--ek-subtle) 50%);background-size:5px 5px;background-position:calc(100% - 18px) 50%,calc(100% - 13px) 50%;background-repeat:no-repeat;text-overflow:ellipsis}
select.c-input option{background:var(--ek-surface);color:var(--ek-text)}
textarea.c-input{flex:none;min-height:104px;max-height:none;resize:vertical}
.c-input:focus-visible{outline:2px solid var(--ek-accent);outline-offset:0;border-color:transparent}.c-input[aria-invalid=true]{border-color:var(--ek-danger)}.c-input:disabled{opacity:.6}
.c-h{font-size:12.5px;line-height:1.4;color:var(--ek-subtle)}.c-f>.c-h{display:flex;flex-wrap:wrap;justify-content:space-between;gap:0 12px}.c-h:not(.c-g):empty,.c-h>:empty{display:none}.c .c-h.bad{color:var(--ek-danger)}
.c-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px 12px}.c-fields>:not(.half){grid-column:1/-1}.c-fields>.half:has([aria-expanded=true]){grid-column:1/-1}
@container (max-width:17rem){.c-fields>*{grid-column:1/-1}}
.c-stackf{display:flex;flex-direction:column;gap:12px}
.c-two{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:8px;align-items:start}.c-two:has([aria-expanded=true]){grid-template-columns:1fr}
.c-combo{position:relative;display:block}.c-combo .c-input{padding-right:42px}.c-combo .c-ib{position:absolute;right:3px;top:3px}
.c-day-in{display:flex;flex-direction:column;gap:8px}.c-day-in .c-month{padding:10px;border-radius:12px;box-shadow:inset 0 0 0 1px var(--ek-border)}
.c-opts{display:flex;flex-direction:column;margin:0 -8px}
.c-opt{position:relative;display:grid;grid-template-columns:18px minmax(0,1fr) fit-content(42%);align-items:start;gap:11px;padding:9px 8px;border-radius:10px;font-size:14.5px;line-height:1.35;overflow-wrap:anywhere}
label.c-opt{cursor:pointer}label.c-opt:hover{background:var(--c-hover)}.c-opt input{position:absolute;opacity:0;width:18px;height:18px;margin:0;top:9px;left:8px;cursor:pointer}
.c-opt i{display:grid;place-items:center;width:18px;height:18px;border-radius:50%;box-shadow:inset 0 0 0 1.5px var(--c-line);color:transparent}.c-opt i.box{border-radius:5px}
.c-opt input:checked~i,.c-opt[data-on] i{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}.c-opt input:focus-visible~i{outline:2px solid var(--ek-accent);outline-offset:2px}
.c-opt small{display:block;font-size:12.5px;color:var(--ek-subtle)}.c-check{margin:0 -8px}.c-check .c-opts{margin:0}.c-check .c-opt:is(:has(:checked),[data-on])>span{color:var(--ek-subtle);text-decoration:line-through}.c-check .c-opt small{display:inline-block;width:100%;text-decoration:none}
.c-chips{display:flex;flex-wrap:wrap;gap:8px}.c-chips label{position:relative;cursor:pointer}.c-chips input{position:absolute;inset:0;opacity:0;margin:0;cursor:pointer;width:100%;height:100%}
.c-chips span{display:block;padding:7px 13px;border-radius:10px;font-size:14px;line-height:1.3;box-shadow:inset 0 0 0 1px var(--c-line);overflow-wrap:anywhere}
.c-chips input:checked+span{background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:none}.c-chips input:focus-visible+span{outline:2px solid var(--ek-accent);outline-offset:2px}.c-chips input:disabled+span{opacity:.5;text-decoration:line-through}
.c-sl span,.c-sl output{white-space:nowrap}.c-sl .c-row{flex-wrap:wrap}.c-range{appearance:none;display:block;width:100%;height:24px;margin:0;background:none;cursor:pointer;--p:0%}.c-range:disabled{cursor:default;opacity:.6}
.c-range::-webkit-slider-runnable-track{height:6px;border-radius:99px;background:linear-gradient(90deg,var(--ek-s1) var(--p),color-mix(in oklab,var(--ek-text) 12%,transparent) var(--p))}
.c-range::-moz-range-track{height:6px;border-radius:99px;background:linear-gradient(90deg,var(--ek-s1) var(--p),color-mix(in oklab,var(--ek-text) 12%,transparent) var(--p))}
.c-range::-webkit-slider-thumb{appearance:none;width:20px;height:20px;margin-top:-7px;border-radius:50%;background:var(--ek-raised);border:2px solid var(--ek-s1)}
.c-range::-moz-range-thumb{width:16px;height:16px;border-radius:50%;background:var(--ek-raised);border:2px solid var(--ek-s1)}
.c-qty{display:inline-flex;align-items:center;border-radius:10px;box-shadow:inset 0 0 0 1px var(--ek-border)}.c-qty input{width:44px;height:34px;border:0;background:none;color:var(--ek-text);font:14.5px var(--ek-font);text-align:center;border-radius:6px}

/* structure */
.c-mosaic{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,8.25rem),1fr));gap:10px}.c-mosaic>*{min-width:0;padding:12px;border-radius:12px;background:color-mix(in oklab,var(--ek-text) 4%,transparent);container-type:inline-size}.c-mosaic .c-big{--w:min(22px,17cqi)}
.c-tabs{display:flex;gap:2px;border-bottom:1px solid var(--ek-border);overflow-x:auto;overflow-y:clip;scrollbar-width:none}.c-tabs button{flex:none;padding:8px 11px;border-bottom:2px solid transparent;font-size:14px;color:var(--ek-subtle);outline-offset:-3px}
.c-tabs button:hover{color:var(--ek-text)}.c-tabs [aria-selected=true]{color:var(--ek-text);font-weight:500;border-color:var(--ek-s1)}.c-pane{display:flex;flex-direction:column;gap:10px;border-radius:6px}
.c-slides{position:relative;display:flex;gap:12px;overflow-x:auto;scroll-snap-type:x mandatory;scrollbar-width:none;border-radius:12px}.c-slides>li{flex:0 0 min(78%,15rem);scroll-snap-align:start;display:flex;flex-direction:column;gap:8px}
.c-shot{display:block;width:100%;aspect-ratio:4/3;border-radius:12px;overflow:clip;background:var(--ek-tint)}.c-shot.wide{aspect-ratio:16/9}
.c-div{display:flex;align-items:center;gap:10px;font-size:12.5px;color:var(--ek-subtle)}.c-div::before,.c-div::after{content:"";flex:1;height:1px;background:var(--ek-border)}
.c-win{width:min(30rem,calc(100vw - 32px));max-width:none;max-height:calc(100dvh - 40px);padding:20px;border:0;border-radius:20px;background:var(--ek-raised);color:var(--ek-text);box-shadow:var(--ek-lift),0 40px 80px -30px rgb(0 0 0/.6);overflow:auto;font:14.5px/1.5 var(--ek-font)}
.c-win::backdrop{background:rgb(15 11 26/.5)}.c-win[open]{animation:center .22s var(--ek-ease)}.c-win.wide{width:min(46rem,calc(100vw - 32px))}.c-body{display:flex;flex-direction:column;gap:14px}
@keyframes center{from{opacity:0;transform:translateY(6px)}}

/* data */
.c-side{min-width:0;overflow-x:auto;scrollbar-width:thin;border-radius:6px}
.c-table{width:100%;border-collapse:collapse;font-size:14px;line-height:1.35}
.c-table th{padding:0 0 7px;text-align:left;font-weight:500;font-size:13px;color:var(--ek-subtle);vertical-align:bottom}.c-table :is(td,tbody th){padding:9px 0;border-top:1px solid var(--ek-border);vertical-align:top}.c-table :is(td+td,th+th,th+td){padding-left:12px}.c-table .r{text-align:right}.c-table td.c-num{white-space:nowrap}.c-table td>.c-s{white-space:normal}
.c-table tr>:first-child{overflow-wrap:anywhere;min-width:104px}.c-side[data-over] tr>:first-child{position:sticky;left:0;background:var(--ek-raised);padding-right:8px}
.c-table th button{display:inline-flex;align-items:center;gap:3px;min-height:26px;border-radius:6px;font:500 13px/1.3 var(--ek-font);text-align:inherit}.c-table th button:hover{color:var(--ek-text)}.c-table th .c-i{opacity:.35}
[aria-sort] .c-i.c-i{opacity:1;color:var(--c-ink)}[aria-sort=ascending] .c-i{transform:rotate(180deg)}
.c-map{position:relative;border-radius:12px;overflow:clip;background:color-mix(in oklab,var(--ek-text) 5%,transparent)}.c-map svg{display:block;width:100%}.c-map path{fill:none}.c-map .g{stroke:color-mix(in oklab,var(--ek-text) 7%,transparent)}.c-map .r{stroke:var(--ek-s1);stroke-width:2.5;stroke-dasharray:1 7;stroke-linecap:round}.c-map path{vector-effect:non-scaling-stroke}.c-scale{position:absolute;left:12px;bottom:10px;height:6px;border:solid var(--ek-subtle);border-width:0 1px 1px;font-size:12px;line-height:1;color:var(--ek-subtle);white-space:nowrap}.c-scale span{position:absolute;left:0;bottom:7px}
.c-pin{position:absolute;transform:translate(-50%,-50%);display:grid;place-items:center;width:30px;height:30px;border-radius:50%;background:var(--ek-raised);box-shadow:0 0 0 1px var(--c-line),0 6px 12px -6px rgb(0 0 0/.5);font-size:13px;font-weight:600}.c-pin[aria-pressed=true]{z-index:1;background:var(--ek-brand);color:var(--ek-on-brand);box-shadow:0 0 0 3px var(--ek-raised),0 8px 16px -6px rgb(0 0 0/.6)}
.c-pick{display:flex;width:100%;gap:10px;align-items:center;text-align:left;border-radius:8px}.c-pick:hover .c-t{text-decoration:underline;text-underline-offset:3px}
.c-pn{display:grid;place-items:center;flex:none;width:24px;height:24px;border-radius:50%;font-size:12.5px;font-weight:600;background:var(--ek-tint);color:var(--c-ink)}.c-pick[aria-pressed=true] .c-pn{background:var(--ek-brand);color:var(--ek-on-brand)}

/* media */
.c figure{display:grid;gap:8px}.c-thumbs{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.c-thumbs button,.c-zoom{position:relative;display:block;width:100%;aspect-ratio:1;border-radius:10px;overflow:clip;background:var(--ek-tint)}.c-zoom{aspect-ratio:4/3;border-radius:12px;cursor:zoom-in}:is(.c-thumbs button,.c-zoom):hover{box-shadow:0 0 0 2px var(--ek-accent)}
.c-rest{position:absolute;inset:0;display:grid;place-items:center;background:rgb(20 17 28/.55);color:#fff;font-size:18px;font-weight:600}
.c-viewer{display:flex;flex-direction:column;gap:12px}.c-viewer .c-img{height:auto;max-height:70dvh;object-fit:contain;border-radius:12px}
.c video{display:block;width:100%;aspect-ratio:16/9;border-radius:12px;background:#000}
.c-play{display:grid;place-items:center;flex:none;width:42px;height:42px;border-radius:50%;background:var(--ek-brand);color:var(--ek-on-brand)}

/* numbers */
.c-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,8.25rem),1fr));gap:14px 20px}.c-kpis>div{min-width:0;container-type:inline-size;border-top:1px solid var(--ek-border);padding-top:10px}.c-kpis dt{font-size:13px;color:var(--ek-subtle);overflow-wrap:anywhere}.c-kpis dd>span{display:block}.c-fig>*{display:block}
.c-goal{position:relative}.c-goal.min{padding-bottom:22px}.c-goal .c-track{height:12px}.c-goal em{position:absolute;top:18px;font-style:normal;font-size:12.5px;color:var(--ek-subtle);white-space:nowrap}.c-goal b{position:absolute;top:-3px;width:2px;height:18px;border-radius:2px;background:var(--ek-text)}
.c-spark{flex:none}.c-spark polyline{fill:none;stroke:var(--ek-s1);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}.c-spark circle{fill:var(--ek-s1)}.c-delta{flex:none;min-width:56px;text-align:right;font-weight:500}
.c-lamp{display:grid;place-items:center;flex:none;width:30px;height:30px;border-radius:50%;color:var(--ek-raised);background:var(--c)}.c .c-lamp.warn{--c:var(--ek-s4)}

/* comparisons */
.c-table.c-cmp :is(td,thead th:not(:first-child)){min-width:5.5rem;width:33%;overflow-wrap:anywhere}.c-table.c-cmp.n3 :is(td,thead th:not(:first-child)){width:25%}.c-table.c-cmp.n4 :is(td,thead th:not(:first-child)){width:21%}
.c-table.c-cmp thead th{color:var(--ek-text);font-weight:600;font-size:14px}.c-table.c-cmp tbody th{color:var(--ek-subtle);font-size:13px;font-weight:400}.c-cmp .win{font-weight:600}.c .win>.c-i{display:inline-block;vertical-align:-2px;margin-right:4px;color:var(--c-ink)}
.c-change{display:flex;flex-wrap:wrap;gap:2px 8px;align-items:center;font-size:14px}.c-change>.c-s{flex:1 1 6rem;font-size:14px}.c-old{color:var(--ek-subtle);text-decoration:line-through}.c-change b{font-weight:600}.c-change :is(b,.c-old){overflow-wrap:anywhere;min-width:0}
.c-ba{position:relative;aspect-ratio:16/9;border-radius:12px;overflow:clip;background:var(--ek-tint);--x:50%}.c-ba>div{position:absolute;inset:0}.c-ba>div:nth-child(2){clip-path:inset(0 0 0 var(--x))}.c-ba::after{content:"";position:absolute;top:0;bottom:0;left:var(--x);width:2px;margin-left:-1px;background:#fff;box-shadow:0 0 0 1px rgb(0 0 0/.25)}.c-ba>span{position:absolute;bottom:8px;padding:2px 8px;border-radius:7px;background:rgb(20 17 28/.72);color:#fff;font-size:12.5px;z-index:1}.c-ba .l{left:8px}.c-ba .rr{right:8px}
.c-pc{display:grid;grid-template-columns:1fr 1fr;gap:16px}@container (max-width:18rem){.c-pc{grid-template-columns:1fr}}.c-pc .pros{--c:var(--c-ok)}.c-pc .cons{--c:var(--ek-danger)}.c-pch{display:flex;align-items:center;gap:6px;color:var(--c);font-size:14px;font-weight:600}.c-pc ul{margin-top:6px}.c-pc li{position:relative;padding:4px 0 4px 16px;font-size:14px;line-height:1.4;overflow-wrap:anywhere}.c-pc li::before{content:"";position:absolute;left:3px;top:12px;width:5px;height:5px;border-radius:50%;background:var(--c)}
.c-rank{display:grid;gap:12px}.c-rank li{display:grid;grid-template-columns:18px minmax(0,1fr) auto;gap:4px 8px;font-size:14px;line-height:1.35;overflow-wrap:anywhere}.c-rank .c-track{grid-column:2/-1;height:6px}.c-rank b{font-weight:600;color:var(--ek-subtle)}.c-rank li:first-child b{color:var(--c-ink)}
.c-vote{display:flex;flex-direction:column;gap:10px}.c-stars{display:inline-flex;margin-left:-7px}.c-stars label{position:relative;display:grid;place-items:center;width:38px;height:38px;color:var(--ek-rest);cursor:pointer}.c-stars input{position:absolute;inset:0;width:100%;height:100%;opacity:0;margin:0;cursor:pointer}.c-stars label.on{color:var(--ek-s4)}.c-stars label.on svg{fill:currentColor}.c-stars label:has(:focus-visible){outline:2px solid var(--ek-accent);border-radius:9px}
.c-dist{display:grid;grid-template-columns:auto 1fr auto;gap:6px 10px;align-items:center;font-size:13px;color:var(--ek-subtle)}.c-dist .c-track span{background:var(--ek-s4)}.c-n{display:inline-flex;align-items:center;gap:3px}

/* time */
.c-steps li{position:relative;display:grid;grid-template-columns:20px minmax(0,1fr);gap:12px;padding-bottom:16px}.c-steps li:last-child{padding-bottom:0}.c-steps li:not(:last-child)::before{content:"";position:absolute;left:9.5px;top:24px;bottom:0;width:1px;background:var(--ek-border)}.c-steps li[data-s=done]:not(:last-child)::before{background:var(--ek-s1)}
.c-dot{display:grid;place-items:center;width:20px;height:20px;margin-top:1px;border-radius:50%;box-shadow:inset 0 0 0 1.5px var(--c-line);color:var(--ek-raised)}[data-s=done]>.c-dot{background:var(--ek-s1);box-shadow:none}[data-s=current]>.c-dot{box-shadow:inset 0 0 0 1.5px var(--ek-s1)}.c-dot>i{width:8px;height:8px;border-radius:50%;background:var(--ek-s1)}
.c-steps .c-t{font-size:14.5px}.c-steps details>p{padding-top:4px}.c [data-s=todo] .c-t{color:var(--ek-subtle);font-weight:400}
.c-month{display:flex;flex-direction:column;gap:6px}.c-cal{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:2px;text-align:center}.c-cal span{padding:4px 0;font-size:12.5px;color:var(--ek-subtle);overflow:hidden}.c-cal button{position:relative;height:40px;width:100%;border-radius:10px;font-size:14px;font-variant-numeric:tabular-nums}.c-cal button:hover:not(:disabled){background:var(--c-hover)}.c-cal .out{color:var(--ek-subtle)}.c-cal .today{box-shadow:inset 0 0 0 1.5px var(--c-line)}.c-cal button[aria-pressed=true]{background:var(--ek-brand);color:var(--ek-on-brand)}
.c-cal u{position:absolute;left:50%;bottom:5px;width:5px;height:5px;margin-left:-2.5px;border-radius:50%;background:var(--ek-s1)}.c-cal [aria-pressed=true] u{background:currentColor}
.c-dayof{min-height:44px;font-size:14px}.c-dayof li{padding-top:3px;overflow-wrap:anywhere}
.c-gantt{display:grid;gap:4px}.c-gantt>ul{display:grid;gap:4px}.c-gr{display:grid;grid-template-columns:minmax(150px,30%) minmax(0,1fr);align-items:center;gap:4px 12px;padding:5px 0;font-size:14px}.c-gn{min-width:0}.c-gn .c-t{font-size:14px;font-weight:500}.c-gn .c-s{display:block}.c-gnote{grid-column:1/-1}
.c-gh{position:relative;height:18px;font-size:12px;color:var(--ek-subtle)}.c-gh span{position:absolute;white-space:nowrap}.c-gh span:last-child:not(:first-child){max-width:40px}.c-gb{position:relative;display:block;height:24px;overflow:clip}.c-gl i{position:absolute;top:0;bottom:0;width:1px;background:var(--ek-border)}
.c-gb b{position:absolute;top:4px;height:16px;min-width:6px;border-radius:6px;background:var(--ek-ghost);overflow:clip}.c-gb b.main{box-shadow:inset 0 0 0 1.5px var(--ek-s1)}.c-gb b i{display:block;height:100%;background:var(--ek-s1)}.c-gb s{position:absolute;top:5px;width:14px;height:14px;margin-left:-7px;rotate:45deg;border-radius:3px;background:var(--ek-s4)}
@container (max-width:34rem){.c-gr{grid-template-columns:minmax(0,1fr)}.c-gr.head>:first-child{display:none}.c-gn{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:0 12px}.c-gh .odd{display:none}.c-gb{height:18px}.c-gb b{top:2px;height:12px}.c-gb s{top:2px;width:12px;height:12px}}
.c-kan{display:grid;grid-template-columns:repeat(var(--n),minmax(190px,1fr));gap:12px;overflow-x:auto;padding:2px;margin:-2px}.c-col{display:flex;flex-direction:column;gap:8px;padding:10px;border-radius:13px;background:color-mix(in oklab,var(--ek-text) 4%,transparent);min-height:120px}.c-col.over{box-shadow:inset 0 0 0 1.5px var(--ek-accent)}.c-colh{display:flex;justify-content:space-between;font-size:13.5px;font-weight:600}.c .c-colh{padding:0 2px}.c .c-kseg{display:none}
.c-kc{padding:10px;border-radius:11px;background:var(--ek-raised);box-shadow:var(--ek-lift);display:flex;flex-direction:column;gap:6px}.c-kc[draggable=true]{cursor:grab}.c-kc.drag{opacity:.4}.c-kc .c-t{font-size:14px}.c-kc select{min-height:32px;padding-block:4px;font-size:13px}
@container (max-width:34rem){.c .c-kseg{display:flex}.c-kan{display:block}.c-col{min-height:0;padding:8px}.c-col:not([data-on]),.c-colh{display:none}.c-kc[draggable=true]{cursor:auto}}

/* business */
.c-tot{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:5px 16px;font-size:14px}.c-tot dt:not(.sum){color:var(--ek-subtle)}.c-tot dd{text-align:right}.c-tot .sum{padding-top:8px;margin-top:3px;border-top:1px solid var(--ek-border);font-size:16px;font-weight:600}.c-tot dd.sum{margin-left:-16px}
.c-stack{display:flex}.c-stack .c-pic{box-shadow:0 0 0 2px var(--ek-raised)}.c-stack .c-pic+.c-pic{margin-left:-10px}
.c-ship{display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));text-align:center;font-size:12.5px;line-height:1.3}.c-ship li{position:relative;display:flex;flex-direction:column;align-items:center;gap:6px;padding:0 2px;color:var(--ek-subtle);overflow-wrap:anywhere}.c-ship .c-s{font-size:12px}.c-ship li+li::before{content:"";position:absolute;right:calc(50% + 17px);left:calc(-50% + 17px);top:14px;height:2px;border-radius:2px;background:var(--ek-border)}.c-ship [data-s=done]+:not([data-s=todo])::before{background:var(--ek-s1)}.c-ship li>i{display:grid;place-items:center;width:30px;height:30px;border-radius:50%;box-shadow:inset 0 0 0 1.5px var(--c-line)}.c-ship [data-s=done]>i{background:var(--ek-s1);color:var(--ek-raised);box-shadow:none}.c-ship [data-s=current]>i{box-shadow:inset 0 0 0 2px var(--ek-s1);color:var(--c-ink)}.c-ship [data-s=current]{color:var(--ek-text);font-weight:500}
.c-due section+section{padding-top:10px}.c-dueh{display:flex;justify-content:space-between;gap:12px;font-size:13px;font-weight:600}.c .c-dueh{padding:4px 0}.c-dueh .c-i{display:inline-block;vertical-align:-2px;margin-right:5px}.late .c-dueh{color:var(--ek-danger)}.c-due li{padding:7px 0}.c-when{flex:none;width:36px;text-align:center;font-size:12px;line-height:1.2;color:var(--ek-subtle)}.c-when b{display:block;font-size:18px;color:var(--ek-text);font-weight:600}

/* people and files */
.c-tree ul{margin-left:17px;padding-left:16px;border-left:1px solid var(--ek-border)}.c-tree .c-row{padding:6px 0}.c-tree .c-av{width:34px;height:34px;font-size:12.5px}.c-tree ul ul{margin-left:8px;padding-left:12px}
.c-sheet{aspect-ratio:1/1.2;padding:9%;border-radius:4px;background:#fff;color:#16131f;box-shadow:0 0 0 1px rgb(0 0 0/.1),0 10px 24px -14px rgb(0 0 0/.5);font-size:12.5px;line-height:1.5;display:flex;flex-direction:column;gap:9px;overflow:auto;overflow-wrap:anywhere}.c-sheet p{white-space:pre-line;color:#4a465c}.c-sheet .h{font-size:16px;line-height:1.25;font-weight:600;color:#16131f}.c-desk{padding:16px 34px;border-radius:12px;background:color-mix(in oklab,var(--ek-text) 7%,transparent)}
.c-drop{position:relative;display:flex;flex-direction:column;align-items:center;gap:4px;padding:20px 14px;border-radius:13px;border:1.5px dashed var(--c-line);text-align:center}.c-drop input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}.c-drop:is(:hover,.over){border-color:var(--ek-accent);background:var(--ek-tint)}.c-drop:has(:focus-visible){outline:2px solid var(--ek-accent);outline-offset:2px}
@container (max-width:20rem){.c-desk{padding:12px}}
@media (max-width:640px){.c-card{padding:14px}.c-input{font-size:16px}}
@media (pointer:coarse){.c-ib{width:40px;height:40px}.c-combo .c-ib{top:0;right:0}.c-btn{min-height:40px}.c-more{min-height:36px}}
`

const sheets = new WeakMap<Document, CSSStyleSheet>()
const done = new WeakSet<Node>()

/**
 * Put the look in a shadow root, once. A constructed stylesheet needs no `style-src 'unsafe-inline'` in the page's
 * Content-Security-Policy; where the browser has none, a `<style>` does. A host that is `unstyled` gets nothing: its
 * skin draws the components.
 */
export function installStyles(root: Node): void {
  if (!(root instanceof ShadowRoot) || done.has(root) || root.host.hasAttribute('unstyled')) return
  done.add(root)
  const text = `@layer evokai{${CSS}}`
  try {
    let sheet = sheets.get(root.ownerDocument)
    if (!sheet) {
      sheet = new CSSStyleSheet()
      sheet.replaceSync(text)
      sheets.set(root.ownerDocument, sheet)
    }
    root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet]
  } catch {
    const el = root.ownerDocument.createElement('style')
    el.setAttribute('data-evokai-components', '')
    el.textContent = text
    root.append(el)
  }
}

export { CSS as COMPONENTS_CSS }

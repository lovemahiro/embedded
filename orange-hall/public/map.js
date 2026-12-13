import {geometry} from './guide.js'
const palette={A:['#d8ebff','#94c1f5','#347dd3','#205888'],B:['#d1f3ec','#83d4c4','#239d8b','#176a60'],C:['#e8e2ff','#b4a8ef','#8473d8','#58499c']}
function counter(p){
 const {x,y}=geometry(p.id), [top,side,accent,ink]=palette[p.id[0]]
 return `<g transform="translate(${x},${y})" class="counter" tabindex="0" role="button" aria-label="${p.id} ${p.name}" data-id="${p.id}">
 <rect class="outline" x="-56" y="-42" width="112" height="87" rx="13" fill="none"/>
 <rect x="-51" y="-27" width="102" height="71" rx="10" fill="#354967" opacity=".10"/>
 <rect x="-51" y="-31" width="102" height="70" rx="10" fill="${side}"/>
 <rect class="surface" x="-51" y="-37" width="102" height="69" rx="10" fill="${top}" stroke="${side}" stroke-width="1.4"/>
 <path d="M-42 -33h84" stroke="#fff" opacity=".8" stroke-width="2"/>
 <rect x="-24" y="-29" width="48" height="23" rx="6" fill="${accent}"/>
 <text y="-12" font-size="16" font-weight="700" fill="white">${p.id}</text>
 <text y="19" font-size="19" fill="${ink}" font-weight="600">${p.name}</text>
 </g>`
}
function plant(x,y){return `<use href="#plant" x="${x}" y="${y}"/>`}
function sofa(x,y){
 return `<g transform="translate(${x} ${y})"><rect x="-73" y="-18" width="146" height="50" rx="10" fill="#cad5e1"/>${[-45,0,45].map(x=>`<g transform="translate(${x} 0)"><rect x="-21" y="-16" width="42" height="43" rx="6" fill="#a4b5c9"/><rect x="-21" y="-21" width="42" height="42" rx="6" fill="#e4ebf2"/><rect x="-20" y="-23" width="40" height="12" rx="4" fill="#b5c6d7"/></g>`).join('')}</g>`
}
export function draw(data){
 return `<svg viewBox="0 0 800 604" width="100%" role="group" aria-label="一楼示意图，点击服务窗口查看路线" text-anchor="middle">
 <defs>
 <g id="plant">
 <ellipse cx="2" cy="8" rx="17" ry="13" fill="#cfdae2"/><circle r="16" fill="white"/><circle r="12" fill="#d7b68b"/>
 ${[0,65,139,213,295].map((a,i)=>`<ellipse cy="-8" rx="7" ry="12" transform="rotate(${a})" fill="${['#58b79a','#80cea1','#4ea887','#8ed1a1','#66c695'][i]}"/>`).join('')}
 <circle r="6" fill="#a9e1a3"/></g>
 <pattern id="tiles" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M0 40V0H40" stroke="#e8edf3" stroke-width="1.7" fill="none"/></pattern>
 </defs>
 <rect x="12" y="22" width="776" height="549" rx="28" fill="#cdd9e7"/>
 <rect x="12" y="12" width="776" height="549" rx="28" fill="#e6edf5" stroke="#c2cfdf" stroke-width="2"/>
 <rect x="24" y="28" width="752" height="520" rx="18" fill="#f9fbfd" stroke="#d6e0ed" stroke-width="3"/>
 <rect x="24" y="28" width="752" height="520" rx="18" fill="url(#tiles)"/>
 <path d="M351 546v24h98v-24" fill="#f9fbfd"/>
 <path d="M25 185H359M441 185H775M26 308H354M446 308H774" stroke="#c2cfdf" stroke-width="9" stroke-linecap="round"/>
 <path d="M25 182H359M441 182H775M26 305H354M446 305H774" stroke="#e1e8f1" stroke-width="7" stroke-linecap="round"/>
 ${sofa(252,464)}${sofa(548,464)}
 ${plant(49,153)}${plant(751,153)}${plant(351,461)}${plant(449,461)}
 <g fill="#798ca0" font-size="15"><text x="252" y="518">等候区</text><text x="548" y="518">等候区</text></g>
 ${data.places.map(counter).join('')}
 <g id="path"></g>
 <g pointer-events="none">
 <ellipse cx="400" cy="531" rx="23" ry="8" fill="#ff702d" opacity=".2"/>
 <path d="M400 531C396 526 378 511 378 497a22 22 0 1 1 44 0c0 14-18 29-22 34" fill="#ff6b25" stroke="white" stroke-width="3"/>
 <circle cx="400" cy="497" r="8" fill="white"/>
 <text x="400" y="557" fill="#bd4612" font-size="18" font-weight="bold">您在这里</text>
 <path d="M373 598v-17m-6 6 6-7 6 7" stroke="#67798c" stroke-linejoin="round" stroke-width="2.5" fill="none"/>
 <text x="414" y="596" fill="#475b72" font-size="18">南入口</text>
 </g></svg>`
}
export function select(id){
 document.querySelectorAll('.counter').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.id===id)))
 const path=document.getElementById('path')
 if(!id){path.innerHTML='';return}
 const {segment,x,y}=geometry(id)
 const points=segment.map(a=>a.join(',')).join(' ')
 path.innerHTML=`<g stroke-linejoin="round" stroke-linecap="round" fill="none">
 <polyline points="${points}" stroke="#fff" stroke-width="12"/>
 <polyline points="${points}" stroke="#ff6923" stroke-width="7"/>
 <polyline class="trail" points="${points}" stroke="#ffdbb5" stroke-width="3" stroke-dasharray="2 15"/>
 <circle cx="${x}" cy="${y+46}" r="7" fill="#fff" stroke="#ff6923" stroke-width="5"/></g>`
}

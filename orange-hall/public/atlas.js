import layers from './campus-data.js'
import {campuses,points,pointFor} from './campus.js'

const colors=['#345eaf','#a34e21','#147762','#344c60']
const streets={
 jh:[[609,405,-80,'工 大 路'],[437,567,10,'雄 楚 大 道'],[451,486,10,'鉴 湖 路'],[516,71,0,'学 海 片 区']],
 mf:[[382,182,-75,'珞 狮 路'],[244,64,0,'马 房 山 · 西 院'],[558,126,0,'马 房 山 · 东 院']],
 nh:[[544,117,31,'雄 楚 大 道'],[445,605,14,'文 治 街'],[388,335,13,'理 工 大 道'],[371,458,-78,'智 慧 路'],[640,420,-57,'柳 园 路']]
}
function marker(p){
 const w=30+p.name.length*23, color=colors[p.type]
 return `<g class="poi" role="button" tabindex="0" data-poi="${p.key}" aria-label="${p.name}" aria-pressed="false">
   <path d="M${p.x} ${p.y}L${p.lx} ${p.ly}" stroke="${color}" stroke-width="2.4"/>
   <circle cx="${p.x}" cy="${p.y}" r="7" fill="${color}" stroke="white" stroke-width="2.5"/>
   <rect x="${p.lx-w/2}" y="${p.ly-21}" width="${w}" height="42" rx="12" fill="white" stroke="${color}" stroke-width="1.6"/>
   <text x="${p.lx}" y="${p.ly+8}" font-size="22" fill="${color}" font-weight="650">${p.name}</text>
 </g>`
}
export function campusPlan(key){
 const d=layers[key]
 const path=(kind,fill,stroke='none',width=0)=>d[kind]?`<path d="${d[kind]}" fill="${fill}" stroke="${stroke}" stroke-width="${width}" stroke-linejoin="round" stroke-linecap="round"/>`:''
 const roads=path('avenue','none','#d5dadc',14)+path('avenue','none','#fff7df',10)+path('road','none','#fff',6)+path('foot','none','#fff',2.4)
 return `<svg viewBox="0 0 800 620" role="group" aria-label="${campuses[key].title}平面示意图" text-anchor="middle">
 <defs><clipPath id="campusShape"><path d="${d.boundary}"/></clipPath></defs>
 <rect width="800" height="620" fill="#f1f4f5"/>
 <g opacity=".64">${path('buildings','#e0e5e7')}${roads}</g>
 ${path('boundary','#e0f1e5','#85b9aa',3)}
 <g clip-path="url(#campusShape)">
 ${path('park','#b9e0bc')+path('water','#8dcfe8','#72b8d4',2)+path('sport','#9bceaf','#f9ffff',2)}
 ${roads}
 ${path('buildings','#b5c7d7','#8da6ba',1.1)}
 </g>
 <g font-size="18" font-weight="600" fill="#476074" stroke="#f7fbfb" stroke-width="5" paint-order="stroke">
 ${streets[key].map(([x,y,r,label])=>`<text transform="translate(${x} ${y}) rotate(${r})">${label}</text>`).join('')}
 </g>
 <g transform="translate(750 52)"><circle r="35" fill="white" stroke="#ccd9df"/><text y="-10" font-size="17" font-weight="700">北</text><path d="M0 -6L-13 22L0 15Z" fill="#e95c25"/><path d="M0 -6L13 22L0 15Z" fill="#294753"/></g>
 <g id="walk-route" aria-hidden="true"></g>
 ${points.filter(p=>p.area===key).map(marker).join('')}
 </svg>`
}
export function drawRoute(route,from,to,labels={start:'起',end:'终'}){
 const layer=document.querySelector('#walk-route')
 document.querySelectorAll('.poi').forEach(node=>node.removeAttribute('data-origin'))
 if(from){
   const originNode=document.querySelector(`.poi[data-poi="${from.key}"]`)
   if(originNode)originNode.setAttribute('data-origin','true')
 }
 if(!layer)return
 if(!route||route.same||!route.pathD){
   layer.innerHTML=''
   return
 }
 layer.innerHTML=`<path class="walk-casing" d="${route.pathD}"/>
  <path class="walk-line" d="${route.pathD}"/>
  <g class="walk-badge walk-start" transform="translate(${from.x} ${from.y})">
   <circle r="13" fill="#147762" stroke="#fff" stroke-width="3"/>
   <text y="5" font-size="13" font-weight="700" fill="#fff">${labels.start}</text>
  </g>
  <g class="walk-badge walk-end" transform="translate(${to.x} ${to.y})">
   <circle class="walk-pulse" r="15" fill="none" stroke="#f96721" stroke-width="3"/>
   <circle r="13" fill="#e24e13" stroke="#fff" stroke-width="3"/>
   <text y="5" font-size="13" font-weight="700" fill="#fff">${labels.end}</text>
  </g>`
}
export function highlight(key){
 const p=pointFor(key)
 document.querySelectorAll('.poi').forEach(node=>node.setAttribute('aria-pressed',String(node.dataset.poi===key)))
 const box=document.querySelector('#view')
 const node=document.querySelector('.poi[aria-pressed=true]')
 if(node&&p){
   const b=box.getBoundingClientRect(),n=node.querySelector('rect').getBoundingClientRect()
   if(n.left<b.left||n.right>b.right||n.top<b.top||n.bottom>b.bottom)
     box.scrollBy(n.left+n.width/2-b.left-b.width/2,n.top+n.height/2-b.top-b.height/2)
 }
}

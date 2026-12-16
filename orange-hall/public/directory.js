import {icon} from './icons.js'

const esc=value=>String(value).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const contains=(term,...items)=>items.some(v=>v?.toLowerCase().includes(term))

// Internal service IDs keep existing FAQ, speech, and appointment records linked.
export function directory(data,term,zone){
 const groups=Object.entries(data.zones).filter(([key])=>!zone||key===zone)
 return groups.map(([key,title])=>{
   const rows=data.places.filter(p=>p.id.startsWith(key)).map(p=>{
     const all=contains(term,title,p.name,p.id,...p.aliases)
     const guides=data.faq.flatMap((f,i)=>f.place===p.id?[i]:[])
     const relevant=guides.filter(i=>{
       const f=data.faq[i]
       return contains(term,f.title,f.needs,...(f.aliases||[]))
     })
     const questions=all?[...relevant,...guides.filter(i=>!relevant.includes(i))]:relevant
     if(!all&&!questions.length)return ''
     if(term&&questions.length)return questions.map(i=>`<button data-f="${i}"><span><strong>${esc(p.name)}</strong><small>${esc(data.faq[i].title)}</small></span>${icon('next')}</button>`).join('')
     return `<button data-id="${esc(p.id)}"><span>${esc(p.name)}</span>${icon('next')}</button>`
   }).join('')
   return rows?`<h3>${esc(title)}</h3><div class="module-grid${term?' results':''}">${rows}</div>`:''
 }).join('')
}

// Only link to known university sites explicitly mentioned by the guide.
const sites={
 jwc:'教务管理系统',jwxt:'新教务系统',jwxk:'本科选课系统',talent:'智慧学工',
 scc:'就业信息网',welcome:'迎新系统',cwsf:'校园缴费平台',one:'智慧理工大',
 hp:'校医院官网',lib:'图书馆官网'
}
export function serviceLinks(answer){
 const domains=new Set(Array.from(answer.matchAll(/\b([a-z]+)\.whut\.edu\.cn\b/gi),m=>m[1].toLowerCase()))
 return Object.entries(sites).filter(([id])=>domains.has(id)).map(([id,name])=>
   `<a class="dest" href="https://${id}.whut.edu.cn/" rel="noopener noreferrer" target="_blank">${name} ↗</a>`).join('')
}

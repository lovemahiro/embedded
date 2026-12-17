import {shortcuts,openTicket,faceSession,adoptFaceSession,scanFaceWithPreview,clearFaceSession} from './tickets.js'
import {intent} from './fill.js'
import {resolve} from './guide.js'
import {directory,serviceLinks} from './directory.js'
import {campuses,pointFor,destinations,defaultOrigin,areaPoints,matches} from './campus.js'
import {campusPlan,highlight,drawRoute} from './atlas.js'
import {planNavigation,amapNavUrl} from './route.js'
import {qrSvg} from './qr.js'
import {icon} from './icons.js'
import {mic,cancelMic,speak,stopSpeech,continueVoice,finishVoice} from './voice.js'
const $=q=>document.querySelector(q),all=q=>[...document.querySelectorAll(q)]
const esc=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const norm=s=>String(s||'').toLowerCase().replace(/[\s，。？！、,.!?“”]/g,'')
const view=$('#view'),content=$('#content'),input=$('#query'),map=$('#map'),route=$('#route')
let data,tab='home',batch=0,zone='',zoom=1,active,noticeTimer,auto=false,history=[],idle=Date.now()
const get=id=>data.places.find(p=>p.id===id)
const resetZoom=()=>setZoom(1)
function notice(s='',keep=false){
 clearTimeout(noticeTimer)
 $('#notice').textContent=s
 $('#notice').hidden=!s
 if(s&&!keep)noticeTimer=setTimeout(()=>notice(),5200)
}
function clock(){
 const now=new Date()
 $('time').textContent=now.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false})
 $('time').title=now.toLocaleDateString('zh-CN',{weekday:'long',month:'long',day:'numeric'})
}
function audioState(){
 const btn=$('#audio')
 btn.innerHTML=icon(auto?'sound':'mute')
 btn.title=auto?'关闭自动朗读':'开启自动朗读'
 btn.setAttribute('aria-pressed',String(auto))
}
function setZoom(v){
 const left=(view.scrollLeft+view.clientWidth/2)/Math.max(1,view.scrollWidth)
 const top=(view.scrollTop+view.clientHeight/2)/Math.max(1,view.scrollHeight)
 zoom=Math.max(1,Math.min(3,v))
 $('#floor').style.width=zoom*100+'%'
 $('#floor').style.height=zoom*100+'%'
 view.scrollLeft=view.scrollWidth*left-view.clientWidth/2
 view.scrollTop=view.scrollHeight*top-view.clientHeight/2
 all('[data-zoom]').forEach(b=>b.disabled=b.dataset.zoom==='1'?zoom>=3:zoom<=1)
}
function openMap(big){
 map.classList.toggle('big',big)
 const btn=$('#maptoggle')
 btn.innerHTML=icon(big?'close':'maximize')
 btn.title=big?'返回咨询':'放大地图'
 btn.setAttribute('aria-label',btn.title)
 resetZoom()
}
// On Android the keyboard may resize only the visual viewport.
function fitKeyboard(){
 const viewport=window.visualViewport
 const typing=matchMedia('(any-pointer:coarse) and (min-width:601px)').matches &&
   document.activeElement?.matches('#query,#filter,.case input') && (innerHeight-viewport.height>110 || innerHeight<520)
 document.body.classList.toggle('typing',!!typing)
 if(typing){
   document.body.style.setProperty('--visible-height',viewport.height+'px')
   window.scrollTo(0,0)
 }
}
let area='',currentPoint='',currentLink='',currentPlan=null,crossStage='arrive',shareOrigin=''
let originKey=defaultOrigin.nh
const officesByBuilding=new Map()
const formatDist=m=>m>=1000?(m/1000).toFixed(1)+' 公里':m+' 米'
const isLoopbackHost=h=>['127.0.0.1','localhost','::1'].includes(h)
function getShareOrigin(){
 if(shareOrigin)return shareOrigin
 return isLoopbackHost(location.hostname)?'':location.origin
}
function trimUtf8(text,maxBytes){
 const enc=new TextEncoder()
 let out=String(text||'')
 if(enc.encode(out).length<=maxBytes)return out
 while(out.length>1&&enc.encode(out+'…').length>maxBytes)out=out.slice(0,-1)
 return out+'…'
}
function showQr({title,subtitle='',payload,hint='',altPayload='',altLabel='',primaryLabel='',copyText=''}){
 const dlg=$('#qrDialog')
 if(!dlg||!payload)return
 let usingAlt=false
 const renderQr=()=>{
   const value=usingAlt&&altPayload?altPayload:payload
   $('#qrTitle').textContent=title||'手机扫码带走'
   $('#qrSub').textContent=subtitle
   $('#qrSub').hidden=!subtitle
   try{$('#qrBox').innerHTML=qrSvg(value,title||'二维码')}
   catch{$('#qrBox').textContent='内容过长，请直接复制。'}
   $('#qrHint').textContent=usingAlt&&altPayload?'离线纯文字模式：任意手机相机/微信扫码即可直接查看内容。':hint
   const toggle=$('#qrToggle')
   if(altPayload){
     toggle.hidden=false
     toggle.textContent=usingAlt?(primaryLabel||'切换为网页链接'):(altLabel||'切换为纯文字')
   }else toggle.hidden=true
   const copy=$('#qrCopy')
   const toCopy=copyText||value
   copy.hidden=!toCopy
   copy.onclick=async()=>{
     try{await navigator.clipboard.writeText(toCopy);$('#qrHint').textContent='已复制到剪贴板。'}
     catch{$('#qrHint').textContent='当前浏览器不支持自动复制，请直接扫码。'}
   }
 }
 $('#qrToggle').onclick=()=>{usingAlt=!usingAlt;renderQr()}
 renderQr()
 if(!dlg.open)dlg.showModal()
}
function syncOriginSelect(){
 const sel=$('#origin')
 if(!sel)return
 if(!sel.childElementCount){
   sel.innerHTML=Object.entries(campuses).map(([key,c])=>
     `<optgroup label="${esc(c.name)}校区">${areaPoints(key).map(p=>`<option value="${p.key}">${esc(c.name)} · ${esc(p.name)}</option>`).join('')}</optgroup>`
   ).join('')
 }
 sel.value=originKey
}
function loadAreaSvg(next){
 if(area!==next){
   area=next
   $('#floor').innerHTML=campusPlan(area)
   all('[data-area]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.area===area)))
   resetZoom()
 }
}
function switchArea(next){
 loadAreaSvg(next)
 showPoint()
}
function paintPlan(plan){
 const origin=pointFor(originKey)
 if(!plan){
   highlight('')
   drawRoute(null,origin?.area===area?origin:null,null)
   return
 }
 if(!plan.cross){
   loadAreaSvg(plan.to.area)
   highlight(plan.to.key)
   drawRoute(plan.leg,plan.from,plan.to,{start:'起',end:'终'})
   return
 }
 if(crossStage==='depart'){
   loadAreaSvg(plan.depart.area)
   highlight(plan.depart.from.key)
   drawRoute(plan.depart.leg,plan.depart.from,plan.depart.to,{start:'起',end:'出'})
 }else{
   loadAreaSvg(plan.arrive.area)
   highlight(plan.arrive.to.key)
   drawRoute(plan.arrive.leg,plan.arrive.from,plan.arrive.to,{start:'入',end:'终'})
 }
}
function showPoint(key,keepStage=false){
 const p=pointFor(key)
 if(!keepStage)crossStage='arrive'
 const origin=pointFor(originKey)
 const plan=p&&origin?planNavigation(origin,p):null
 currentPoint=key||''
 currentPlan=plan
 if(p&&!plan?.cross)loadAreaSvg(p.area)
 paintPlan(plan)
 const c=campuses[p?.area||area]
 const meta=$('#walkmeta')
 if(meta){
   meta.textContent=!p?'':plan?.same?'当前就在起点位置':plan?.cross?`跨校区 · 全程约 ${formatDist(plan.meters)} · 步行${plan.walkMin}分 / 骑行${plan.bikeMin}分`:plan?`约 ${formatDist(plan.meters)} · 步行约 ${plan.walkMin} 分钟`:''
 }
 const link=p?amapNavUrl(origin,p,campuses):c.url
 currentLink=link
 const routeNote=!p
   ?c.address+'，点选地标查看路线与详情。'
   :plan?.same
     ?`${p.note}（当前已设为出发起点）`
     :plan?.cross
       ?`跨校区：${campuses[origin.area].name}·${origin.name} → ${c.name}·${p.name}（全程约 ${formatDist(plan.meters)}，步行约 ${plan.walkMin} 分钟 / 骑行约 ${plan.bikeMin} 分钟）。${plan.bridge.hint}`
       :plan
         ?`从 ${origin.name} 步行约 ${formatDist(plan.meters)}（约 ${plan.walkMin} 分钟）。${p.note}`
         :p.note
 const stages=plan?.cross
   ?`<div class="stage-tabs" role="group" aria-label="跨校区路线分段"><button class="route-act" data-stage="depart" aria-pressed="${crossStage==='depart'}">① ${campuses[plan.depart.area].name}离校 (${plan.depart.meters}m)</button><button class="route-act" data-stage="arrive" aria-pressed="${crossStage==='arrive'}">③ ${campuses[plan.arrive.area].name}入校 (${plan.arrive.meters}m)</button></div>`
   :''
 const bOffices=p?(officesByBuilding.get(p.key)||[]):[]
 const officeBtn=bOffices.length?`<button class="route-act office-btn" data-action="show-offices" title="查看该楼内的办事处与部门">${icon('book')}<span>楼内办事处 (${bOffices.length})</span></button>`:''
 route.innerHTML=`<div class="pinbox">${icon('pin')}</div><div class="location"><b>${p?c.name+' · '+p.name:c.title}</b><p>${esc(routeNote)}</p>${stages}</div>
 <div class="route-ops">${officeBtn}${p&&!plan?.same?'<button class="route-act" data-action="set-origin" title="设为当前出发起点">设为起点</button>':''}<button class="route-act" data-action="qr-map" title="手机扫码导航">${icon('qr')}<span>扫码导航</span></button><a class="amap" href="${link}" target="_blank" rel="noopener">高德地图 ↗</a>${p?'<button data-action="clear" aria-label="清除选中地点">'+icon('close')+'</button>':''}</div>`
}
function openOfficesDialog(pointKey){
 const p=pointFor(pointKey),dlg=$('#officeDialog')
 if(!p||!dlg)return
 const list=officesByBuilding.get(p.key)||[]
 if(!list.length)return
 const c=campuses[p.area]
 $('#officeTitle').textContent=`${c.name} · ${p.name}（楼内办事处）`
 $('#officeSub').textContent=`共收录 ${list.length} 个办事处 / 服务窗口`
 $('#officeList').innerHTML=list.map(o=>`<article class="officecard">
  <div class="officecard-head"><span class="floorchip">${esc(o.floor_room||'校内办公区')}</span><strong>${esc(o.office)}</strong>
  <button type="button" class="office-ask" data-ask-office="${esc(o.building+'的'+o.office+'负责什么业务，怎么办理？')}">咨询小橙</button></div>
  <p>${esc(o.duties)}</p>
  <div class="officemeta">${o.hours?`<span>时间：${esc(o.hours)}</span>`:''}${o.phone?`<span>电话：${esc(o.phone)}</span>`:''}${o.materials?`<span>材料：${esc(o.materials)}</span>`:''}</div>
 </article>`).join('')
 $('#officeQr').onclick=()=>{
   dlg.close()
   const text=trimUtf8(`【${p.name}办事处】`+list.map(o=>`${o.floor_room}${o.office}${o.phone?'('+o.phone.split('/')[0].trim()+')':''}`).join('；'),255)
   showQr({
     title:`手机扫码 · ${p.name}办事处清单`,
     subtitle:`共 ${list.length} 个部门/窗口`,
     payload:text,
     hint:'手机相机或微信扫码，即可离线直接查看该楼各层办事处与电话。',
     copyText:text
   })
 }
 if(!dlg.open)dlg.showModal()
}
function buildingFor(id){
 if(id==='C03')return pointFor(area==='mf'?'westlib':'lib')
 if(id==='C09')return pointFor(area==='nh'?'yue':area==='mf'?'westfood':'food')
 return pointFor(destinations[id])
}
function setRoute(id){
 const building=buildingFor(id)
 if(building)showPoint(building.key)
 else switchArea(area||'jh')
}
function findPoint(p){
 showPoint(p.key)
 if(matchMedia('(max-width:800px)').matches)map.scrollIntoView({block:'start'})
}
function campusQuestion(q){
 if(/有哪些|有什么|哪几个|办事处|部门|办公室|窗口|科室|几楼|楼层|户政|电话|业务|负责|干嘛|怎么办/.test(q))return false
 const clean=norm(q).replace(/武汉理工大学|武理|校区|请问|我想去|怎么去|怎么走|在哪里|在哪儿|在哪边|在哪|在什么地方|怎么到|怎么找|带我去|找一下|导航到|的位置|位置|地图|导览|路线|平面图|^去/g,'')
 if(!clean)return false
 const c=Object.keys(campuses).find(k=>[campuses[k].name,k==='nh'?'南湖南院':k==='jh'?'南湖北院':'马区'].includes(clean))
 const rows=matches(clean)
 const askingWay=/在哪|去|位置|地图|怎么走|导航|找|路线|在什么地方|怎么到/.test(q)
 const named=rows.some(p=>[p.name,...p.aliases.split(' ')].includes(clean))
 if(!c&&(!rows.length||(!askingWay&&(!named||/学生证|网络服务|就业指导|补办/.test(clean)))))return false
 askId++;stopSpeech();cancelMic();notice();active=null;history=[];input.value=''
 showList('find')
 if(c){zone=c;filter();switchArea(c)}
 else{
   $('#filter').value=clean;filter()
   const exact=rows.find(p=>p.name===clean)
   if(exact||rows.length===1)findPoint(exact||rows[0])
 }
 return true
}
let placeholder,audioChosen=false
function service(kind,first='',voice=false){
 askId++;stopSpeech();if(!voice)cancelMic();notice()
 active=null;history=[];input.value=''
 openMap(false);nav('service')
 const root=document.createElement('div')
 root.className='case'
 content.replaceChildren(root)
 const hide=()=>{input.value='';stopSpeech();cancelMic();notice();$('#composer').hidden=true}
 if(kind==='进度查询')hide()
 openTicket(root,kind,first,message=>{
  if(!root.isConnected)return
  if(!$('#composer').hidden)return notice(message)
  let error=root.querySelector('.case-error')
  if(!error){error=document.createElement('p');error.className='case-error';root.append(error)}
  error.textContent=message
 },hide)
}
function transcript(text){
 idle=Date.now()
 handleText(text,true)
 return tab==='service'
}
function handleText(text,voice=false){
 if(voice&&!audioChosen&&(tab==='service'||intent(text))){
   auto=true;audioState()
 }
 if(!voice)finishVoice()
 if(tab==='service'){
   const panel=content.querySelector('.case')
   if(!panel?.fill){finishVoice();notice('请稍候，表单正在加载');return}
   if(voice&&auto)continueVoice(notice,transcript)
   panel.fill(text);input.value='';notice()
   return
 }
 if(/^(服务目录|办事指南|全部服务|校园服务)$/.test(norm(text))){input.value='';showTab('book');return}
 if(/^(?:返回首页|回到首页|首页|结束办理|重新开始|退出登录|清空记录)$/.test(norm(text))){input.value='';reset();return}
 if(/^(?:刷脸登录|人脸登录|扫脸登录|识别我的身份)$/.test(norm(text))){input.value='';$('#face-pill')?.click();return}
 if(/刷脸查|查我的工单|查我的进度|我的工单|我的申请|我的办理进度/.test(norm(text))){input.value='';return service('进度查询','__face__',voice)}
 if(campusQuestion(text))return
 const kind=intent(text)
 if(kind){
   if(voice&&auto&&kind!=='进度查询')continueVoice(notice,transcript)
   return service(kind,text,voice)
 }
 if(voice){input.value=text;input.scrollLeft=0}
 else ask(text)
}
function nav(t){
 document.dispatchEvent(new Event('hall:leave'))
 content.querySelector('.case')?.stopTurn?.()
 document.body.classList.toggle('doing',t==='service')
 if(placeholder)input.placeholder=t==='service'?'说出办理信息，或在这里输入后发送':placeholder
 tab=t
 all('nav button').forEach(b=>b.setAttribute('aria-current',b.dataset.tab===t?'page':'false'))
 content.scrollTop=0
 $('#composer').hidden=t!=='home'&&t!=='service'
}
const batches=[[6,1,14,19],[2,11,8,16],[18,13,9,7],[15,10,17,4],[0,12,5,3]]
const rowIcons=['card','doc','wifi','clock']
function suggestions(){
 const e=$('#questions')
 e.innerHTML=batches[batch].map((i,k)=>`<button data-f="${i}"><span class="sym s${k}">${icon(batch?['doc','book','pin','card'][k]:rowIcons[k])}</span>${data.faq[i].title}${icon('next')}</button>`).join('')
}
function home(){
 nav('home')
 active=null
 content.innerHTML=`<div class="welcome"><div><h1>你好，我是<span>小橙</span></h1><p>查办事指南，找校园地点</p></div><img src="orange.svg" alt="挥手的小橙"></div>
 ${shortcuts}
 <div class="popular"><h2>常见问题</h2><button data-action="shuffle">${icon('refresh')}换一批</button></div><div id="questions"></div>`
 suggestions()
}
function showList(t,restore){
 nav(t)
 stopSpeech();cancelMic();notice()
 zone=restore?.zone||''
 const book=t==='book'
 const groups=book?data.zones:Object.fromEntries(Object.entries(campuses).map(([key,c])=>[key,c.name]))
 content.innerHTML=`<div class="listtitle"><h2>${book?'校园服务目录':'查找地点'}</h2><button data-action="home">${icon('back')}返回咨询</button></div>
 <label class="filter">${icon('search')}<input id="filter" autocomplete="off" placeholder="搜索${book?'服务、办事指南或所需材料':'校区、楼名、食堂或服务名称'}" aria-label="搜索" maxlength="36"></label>
 <div class="tabs">${Object.entries({'':'全部',...groups}).map(([key,name])=>`<button data-zone="${esc(key)}">${esc(name)}</button>`).join('')}</div>
 <div class="list${book?' directory':''}"></div>`
 $('#filter').value=restore?.term||''
 $('#filter').oninput=filter
 filter()
 $('.list').scrollTop=restore?.scroll||0
}
function filter(){
 const term=$('#filter').value.trim().toLowerCase()
 all('.tabs button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.zone===zone)))
 const list=$('.list')
 list.scrollTop=0
 if(tab==='book'){
   list.innerHTML=directory(data,term,zone)||'<p class="empty">没有匹配的服务，请试试其他关键词或选择全部。</p>'
   return
 }
 const points=matches(term,zone)
 if(term){
   for(const p of data.places){
     if(![p.id,p.name,...p.aliases].some(w=>w.toLowerCase().includes(term)))continue
     const spot=buildingFor(p.id)
     if(spot&&(!zone||spot.area===zone)&&!points.includes(spot))points.push(spot)
   }
 }
 list.innerHTML=points.map(p=>`<button data-locate="${p.key}"><span class="area-tag">${campuses[p.area].name}</span>${p.name}${icon('next')}</button>`).join('')||
   '<p class="empty">没有匹配的地点。查办理方式或材料，请打开服务目录。</p><button data-tab="book">查看服务目录</button>'
}
function showTab(t){
 if(tab==='service')input.value=''
 askId++
 stopSpeech();cancelMic();notice();openMap(false)
 if(t==='home'){if(active)render();else home()}
 else showList(t)
}
// The page ships a catalog snapshot; refresh it so admin edits take effect.
async function catalogue(fallback){
 try{
   const res=await fetch('catalog')
   if(!res.ok)return fallback
   const next=await res.json()
   return next?.places?.length&&next?.faq?.length?next:fallback
 }catch{return fallback}
}
// Retrieval also runs on the server (BM25 over hall.json). It never replaces the
// local rules in guide.js: those still answer when /search fails or is idle.
async function lookup(q,log){
 const control=new AbortController(),timer=setTimeout(()=>control.abort(),2500)
 try{
   const res=await fetch('search',{
     method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({q,source:'web',preview:!log}),signal:control.signal
   })
   if(!res.ok)return null
   const body=await res.json()
   return body.results?.length?body.results:null
 }catch{return null}
 finally{clearTimeout(timer)}
}
function merge(results,local){
 const settled=local&&(local.id||local.entry||local.help||local.hello||local.options||local.outside)
 if(settled)return local
 for(const r of results){
   const p=r.type==='place'?get(r.id):null
   if(p)return {id:p.id,f:data.faq.find(x=>x.place===p.id)}
   if(r.type==='faq'){
     const i=data.faq.findIndex(f=>norm(f.title)===norm(r.title))
     if(i>=0)return {id:data.faq[i].place,f:data.faq[i]}
   }
 }
 return local
}
let askId=0
async function ask(raw,result){
 const q=raw.trim()
 if(!q){notice('请输入想问的问题。');input.focus();return}
 const mine=++askId
 const from=tab
 const listState=$('#filter')?{zone,term:$('#filter').value,scroll:$('.list').scrollTop}:null
 stopSpeech();cancelMic();notice()
 let found=result||resolve(data,q,active?.result)
 // Structured navigation, follow-ups and explicit refusals stay local.
 const local=!!(result||found.route||found.followup||found.blocked||found.hello||
                found.help||found.entry||found.outside||found.options)
 const originalOnly=local||found.f?.verbatim||/材料|带什么|带啥|带哪些|哪些证件|需要什么/.test(q)
 if(!local&&!found.f?.verbatim){
   const results=await lookup(q,false)
   if(mine!==askId)return
   if(results)found=merge(results,found)
 }
 const canAskRag=!local&&!found.f&&!found.id
 const recentHistory=history.slice(-4,-1).map(h=>({q:h.q,a:h.answerText||h.result?.f?.answer||''})).filter(h=>h.q)
 active={q,result:found,from,listState,answerText:found.f?.answer||''}
 history.push(active)
 if(history.length>10)history.shift()
 if(input.value.trim()===q)input.value=''
 render()
 if((originalOnly||!$('#brief'))&&!canAskRag)lookup(q,true)
 if((!originalOnly&&$('#brief'))||canAskRag){
   const button=$('#read')
   if(button)button.disabled=true
   const detail={
     q,
     expected:found.f?'Q'+String(data.faq.indexOf(found.f)+1).padStart(2,'0'):null,
     history:recentHistory,
     onAnswer:text=>{if(active)active.answerText=text}
   }
   document.dispatchEvent(new CustomEvent('hall:answered',{detail}))
   try{await detail.pending}
   finally{if(button)button.disabled=false}
   if(mine!==askId||document.hidden)return
 }
 if(auto&&$('#read')&&!$('#read').disabled)read()
}
function read(){const b=$('#read');if(b&&!b.disabled)speak(b.dataset.index,b.querySelector('span'),notice)}
function render(){
 nav('home')
 const {q,result:r,from}=active
 const p=get(r.hours?r.f?.place:r.id),f=r.f||data.faq.find(a=>a.place===p?.id)
 const txt=r.hello?'你好！可以问我办理材料、开放时间或校园地点。试试问“学生证怎么补办？”':r.options?'你想找的是哪一项？':r.outside?'请在“查找地点”搜索鉴湖、马房山和南湖的校内地标。':'暂时没有这方面的可靠资料。可以换个问法，或打开服务目录。'
 const building=p?.id==='B01'&&!f?.answer.includes('立德楼')?null:buildingFor(p?.id)
 const guide=r.entry?'请在校园导览选择校区，点击校门查看方位。':r.help?'服务目录分为教务服务、学生事务和综合服务。选择一项即可查看办理方式和所需材料。':txt
 const details=f?`<p>${esc(f.answer)}</p>${!r.hours&&f.place!=='C07'&&f.needs?'<p class="material"><b>所需材料</b>'+esc(f.needs)+'</p>':''}`:
   p?'<p>暂未收录这项服务的办事指南，请以学校或学院的最新通知为准。</p>':`<p>${guide}</p>`
 const index=data.faq.indexOf(f)
 const place=building?`<button class="dest" data-action="map" data-point="${building.key}">${icon('map')}${campuses[building.area].name} · ${building.name}</button>`:''
 const ticketMap={
  B01:['证件申办','校园卡补办','刷脸自助补办校园卡'],
  B04:['证件申办','学生证补办','刷脸自助补办学生证'],
  A03:['证件申办','在读证明开具','刷脸自助申办在读证明'],
  B03:['宿舍报修','','宿舍报修登记'],
  C05:['失物招领','','失物招领登记'],
 }
 const ticket=ticketMap[p?.id]||null
 const qrBtn=index>=0?`<button class="dest" data-action="qr-guide">${icon('qr')}扫码带走指南</button>`:''
 const ticketBtn=ticket?`<button class="dest${ticket[0]==='证件申办'?' dest-face':''}" data-service="${ticket[0]}"${ticket[1]?` data-service-preset="${ticket[1]}"`:''}>${ticket[0]==='证件申办'?icon('face'):''}${ticket[2]}</button>`:''
 const links=serviceLinks(f?.answer||'')+place+qrBtn+ticketBtn
 const related=r.options?r.options.map(id=>`<button data-id="${id}">${esc(get(id).name)}</button>`).join(''):p?data.faq.map((a,i)=>a.place===p.id&&a!==f?`<button data-f="${i}">${esc(a.title)}</button>`:'').join(''):'<button data-id="C07">学生事务大厅</button><button data-tab="book">查看服务目录</button>'
 const summary=index>=0&&!f.verbatim&&!/材料|带什么|带啥|带哪些|哪些证件|需要什么/.test(f.title)
 content.innerHTML=`<div class="answerTop"><button data-action="home">${icon('back')}常见问题</button>${from!=='home'?'<button data-action="return-list">返回列表</button>':history.length>1?'<button data-action="prev">上一问</button>':''}</div>
 <div class="question">${esc(q)}</div>
 <div class="who"><img src="orange.svg" alt="">小橙${index>=0?`<button id="read" data-index="${index}">${icon('sound')}<span>朗读</span></button>`:''}</div>
 <div class="reply">${details}</div>
 ${summary?'<div class="qwen-tools"><button id="brief">千问提炼要点</button><span role="status"></span></div>':''}
 ${links?`<div class="service-links">${links}</div>`:''}
 <div class="related">${related}</div>`
 if($('#read'))$('#read').onclick=read
 if($('#brief'))$('#brief').onclick=()=>{
   stopSpeech()
   const detail={q:f.title,expected:'Q'+String(index+1).padStart(2,'0'),manual:true,onAnswer:text=>{if(active)active.answerText=text}}
   document.dispatchEvent(new CustomEvent('hall:answered',{detail}))
 }
 if(building)showPoint(building.key)
 else switchArea(area)
 if(map.classList.contains('big'))openMap(false)
 if(matchMedia('(max-width: 800px), (any-pointer:coarse) and (orientation:portrait)').matches)window.scrollTo(0,0)
}
function reset(){
 askId++
 cancelMic();stopSpeech();notice();clearFaceSession()
 input.value='';history=[];batch=0;active=null
 audioChosen=false;auto=false;audioState();openMap(false);$('#sources').close();$('#qrDialog')?.close();$('#officeDialog')?.close();originKey=defaultOrigin.nh;syncOriginSelect();switchArea('jh');resetZoom();home()
 $('#prompt').close();idle=Date.now()
 window.scrollTo(0,0)
}
function actions(e){
 const b=e.target.closest('button')
 if(!b||!data)return
 const d=b.dataset
 if(d.askOffice){
   $('#officeDialog')?.close()
   openMap(false)
   ask(d.askOffice)
   return
 }
 if(d.stage&&currentPlan?.cross){
   crossStage=d.stage
   showPoint(currentPoint,true)
   return
 }
 if(d.area){
   switchArea(d.area)
   if(tab==='find'&&$('#filter')){zone=d.area;$('#filter').value='';filter()}
   return
 }
 if(d.locate){findPoint(pointFor(d.locate));return}
 if(d.service)return service(d.service,d.servicePreset||'')
 if(d.action==='finish')return reset()
 if(d.tab)return showTab(d.tab)
 if('zone' in d){zone=d.zone;filter();if(tab==='find'&&zone)switchArea(zone);return}
 if('zoom' in d){setZoom(+d.zoom?zoom+.5*Number(d.zoom):1);return}
 if(d.id){
   const p=get(d.id)
   const f=data.faq.find(x=>x.place===p.id)
   ask(f?.title||p.name,{id:p.id,f})
   return
 }
 if('f'in d){const f=data.faq[d.f];ask(f.title,{id:f.place,f});return}
 switch(d.action){
 case 'home':askId++;stopSpeech();cancelMic();notice();history=[];home();setRoute();break
 case 'shuffle':batch=(batch+1)%batches.length;suggestions();break
 case 'clear':switchArea(area);break
 case 'show-offices':
   if(currentPoint)openOfficesDialog(currentPoint)
   break
 case 'set-origin':
   if(currentPoint&&pointFor(currentPoint)){
     originKey=currentPoint
     syncOriginSelect()
     showPoint(currentPoint)
     notice('已将「'+campuses[pointFor(currentPoint).area].name+' · '+pointFor(currentPoint).name+'」设为当前出发起点。')
   }
   break
 case 'qr-map':{
   const p=pointFor(currentPoint),origin=pointFor(originKey),c=campuses[p?.area||area]
   const sub=p?(currentPlan&&!currentPlan.same?`${campuses[origin.area].name}·${origin.name} → ${c.name}·${p.name}（约 ${formatDist(currentPlan.meters)}，步行约 ${currentPlan.walkMin} 分钟）`:`${c.name} · ${p.name}`):c.title
   showQr({
     title:currentPlan?.cross?'手机扫码 · 高德跨校区导航':'手机扫码 · 高德地图导航',
     subtitle:sub,
     payload:currentLink||c.url,
     hint:'微信或手机相机扫码，即可在手机高德地图直接开启起点到终点导航。'
   })
   break
 }
 case 'qr-guide':{
   const f=active?.result?.f||data.faq.find(a=>a.place===active?.result?.id)
   const idx=data.faq.indexOf(f)
   if(idx<0)break
   const code='Q'+String(idx+1).padStart(2,'0')
   const textNote=trimUtf8(`【${f.title}】${f.needs?'材料：'+f.needs+'。':''}${f.answer}`,255)
   const base=getShareOrigin()
   const webUrl=base?`${base}/?faq=${code}`:''
   showQr({
     title:'手机扫码 · 带走办事指南',
     subtitle:f.title,
     payload:webUrl||textNote,
     hint:webUrl?'同局域网/校园网手机扫码即可打开完整指南；若不在校内局域网，可切换下方离线纯文字清单。':'手机相机或微信扫码，即可离线直接读取办事要点与所需材料。',
     altPayload:webUrl?textNote:'',
     altLabel:'切换为离线纯文字清单',
     primaryLabel:'切换为局域网网页链接',
     copyText:textNote
   })
   break
 }
 case 'prev':askId++;history.pop();active=history.at(-1);stopSpeech();render();break
 case 'return-list':askId++;showList(active.from,active.listState);break
 case 'map':showPoint(d.point);if(matchMedia('(max-width: 600px)').matches)map.scrollIntoView({block:'start'});else openMap(true);break
 }
}
async function init(){
 all('i[data-icon]').forEach(x=>x.outerHTML=icon(x.dataset.icon))
 clock();setInterval(clock,10000);audioState()
 data=JSON.parse(document.querySelector('#catalog').textContent)
 if(!data.places)data=await (await fetch('hall.json')).json()
 data=await catalogue(data)
 $('#references').onclick=()=>$('#sources').showModal()
 $('#closeSources').onclick=()=>$('#sources').close()
 $('#closeQr').onclick=()=>$('#qrDialog').close()
 $('#closeOffices').onclick=()=>$('#officeDialog').close()
 $('#closeOfficesTop').onclick=()=>$('#officeDialog').close()
 // Implicit Kiosk Ops Gesture: 5 rapid taps within 2.5s on the top-left brand logo
 // (no visible admin button on student screen) opens the administrator account/password login.
 {
   const brand=$('header .brand')
   const dlg=$('#adminLoginDialog')
   const form=$('#adminLoginForm')
   const userEl=$('#adminUser')
   const passEl=$('#adminPass')
   const noteEl=$('#adminLoginNote')
   const submitBtn=$('#adminLoginSubmit')
   const openAdminLogin=()=>{
     if(!dlg||dlg.open)return
     stopSpeech();cancelMic()
     noteEl.textContent=''
     if(!userEl.value.trim())userEl.value='admin'
     passEl.value=''
     dlg.showModal()
     setTimeout(()=>passEl.focus(),40)
   }
   let taps=[],pressTimer=0
   if(brand){
     brand.addEventListener('click',()=>{
       const now=Date.now()
       taps=taps.filter(t=>now-t<2500)
       taps.push(now)
       if(taps.length>=5){taps=[];openAdminLogin()}
     })
     brand.addEventListener('pointerdown',()=>{
       clearTimeout(pressTimer)
       pressTimer=setTimeout(()=>{taps=[];openAdminLogin()},2600)
     })
     for(const ev of ['pointerup','pointerleave','pointercancel']){
       brand.addEventListener(ev,()=>clearTimeout(pressTimer))
     }
   }
   if($('#adminLoginCancel'))$('#adminLoginCancel').onclick=()=>dlg?.close()
   if(form)form.onsubmit=async e=>{
     e.preventDefault()
     const username=userEl.value.trim()
     const password=passEl.value
     if(!username){noteEl.textContent='请输入管理员账号。';userEl.focus();return}
     submitBtn.disabled=true
     noteEl.textContent='正在验证管理员身份…'
     try{
       const res=await fetch('/admin/api/login',{
         method:'POST',headers:{'Content-Type':'application/json'},
         body:JSON.stringify({username,password})
       })
       if(!res.ok){
         noteEl.textContent=await res.text()||'管理员账号或密码不正确'
         passEl.value=''
         passEl.focus()
         return
       }
       const body=await res.json()
       if(body.token)sessionStorage.setItem('hall-admin-token',body.token)
       else sessionStorage.removeItem('hall-admin-token')
       dlg.close()
       location.href='admin.html'
     }catch{
       noteEl.textContent='网络异常，无法连接服务端，请重试。'
     }finally{
       submitBtn.disabled=false
     }
   }
 }
 fetch('offices',{cache:'no-store'}).then(r=>r.ok?r.json():fetch('offices.json').then(x=>x.ok?x.json():null)).then(doc=>{
   for(const o of (doc?.offices||[])){
     if(!o?.building_key)continue
     if(!officesByBuilding.has(o.building_key))officesByBuilding.set(o.building_key,[])
     officesByBuilding.get(o.building_key).push(o)
   }
   if(currentPoint)showPoint(currentPoint,true)
 }).catch(()=>{})
 document.addEventListener('hall:qr',e=>{if(e.detail)showQr(e.detail)})
 document.addEventListener('hall:service',e=>{
   const d=e.detail
   if(d?.kind)service(d.kind,d.preset||'')
 })
 document.addEventListener('hall:face-adopt',e=>{
   if(e.detail?.matched)adoptFaceSession(e.detail)
 })
 document.addEventListener('hall:nav-place',e=>{
   const placeId=e.detail?.placeId
   if(!placeId)return
   showTab('home')
   setRoute(placeId)
   if(matchMedia('(max-width: 800px)').matches)map.scrollIntoView({block:'start'})
   else openMap(true)
 })
 const syncFacePill=()=>{
   const pill=$('#face-pill')
   if(!pill)return
   const sess=faceSession()
   pill.classList.toggle('active',Boolean(sess?.student))
   const label=pill.querySelector('span')
   if(sess?.student){
     label.textContent=`${sess.student.name} · 我的工单`
     pill.title=`已刷脸核验：${sess.student.name}（${sess.student.student_no}），点击查看我的全部工单`
   }else{
     label.textContent='刷脸登录'
     pill.title='刷脸识别身份，自动填表并查我的工单'
   }
 }
 document.addEventListener('hall:face',syncFacePill)
 syncFacePill()
 if($('#face-pill'))$('#face-pill').onclick=async e=>{
   const btn=e.currentTarget
   if(faceSession()?.student){
     service('进度查询','__face__')
     return
   }
   btn.disabled=true
   try{
     const res=await scanFaceWithPreview('香橙派刷脸登录')
     if(res.matched&&res.student){
       const ms=res.face_ms?`（${res.face_ms}ms）`:''
       notice(`已识别 ${res.student.name}（${res.student.student_no}）${ms}，办理证件/报修将自动填表，点击右上角可查我的工单。`)
     }else if(!res.cancelled){
       notice(res.message||'未识别到已录入测试学生，请正对香橙派摄像头再试。')
     }
   }catch{
     notice('香橙派人脸识别服务暂不可用，请检查摄像头服务。')
   }finally{
     btn.disabled=false
     syncFacePill()
   }
 }
 $('#origin').onchange=e=>{
   originKey=e.target.value
   showPoint(currentPoint)
 }
 syncOriginSelect()
 fetch('health',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(h=>{
   if(h?.share_url){shareOrigin=h.share_url;window.hallShareOrigin=shareOrigin}
   else if(!isLoopbackHost(location.hostname))window.hallShareOrigin=location.origin
 }).catch(()=>{if(!isLoopbackHost(location.hostname))window.hallShareOrigin=location.origin})
 const locate=e=>{
   const marker=e.target.closest('[data-poi]')
   if(marker)showPoint(marker.dataset.poi)
 }
 $('#floor').addEventListener('click',locate)
 $('#floor').addEventListener('keydown',e=>{
   if(e.target.matches('[data-poi]')&&['Enter',' '].includes(e.key)){e.preventDefault();locate(e)}
 })
 home();setRoute();resetZoom()
 const params=new URLSearchParams(location.search)
 const deepLookup=params.get('lookup')
 const deepFaq=params.get('faq')
 const deepPoint=params.get('point')
 if(deepLookup&&/^[A-F0-9]{20}$/i.test(deepLookup.trim())){
   history.replaceState(null,'',location.pathname)
   service('进度查询',deepLookup.trim().toUpperCase())
 }else if(deepFaq&&/^Q\d+$/i.test(deepFaq.trim())){
   const idx=parseInt(deepFaq.trim().slice(1),10)-1
   if(idx>=0&&idx<data.faq.length){
     const f=data.faq[idx]
     ask(f.title,{id:f.place,f})
   }
 }else if(deepPoint&&pointFor(deepPoint)){
   showPoint(deepPoint)
 }
 document.addEventListener('click',actions)
 $('#maptoggle').onclick=()=>openMap(!map.classList.contains('big'))
 $('#audio').onclick=()=>{audioChosen=true;auto=!auto;finishVoice();stopSpeech();audioState();notice(auto?'已开启自动朗读':'已关闭自动朗读');if(auto){if(tab==='service')content.querySelector('.case')?.readPrompt?.();else read()}}
 $('#full').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}catch{notice('当前浏览器不支持全屏显示。')}}
 document.onfullscreenchange=()=>{$('#full').title=document.fullscreenElement?'退出全屏':'全屏显示';$('#full').setAttribute('aria-label',$('#full').title)}
 if(window.visualViewport){
   // Keep the target under the finger until click, then dismiss the keyboard.
   document.addEventListener('mousedown',e=>{
     if(document.body.classList.contains('typing')&&e.target.closest('button'))e.preventDefault()
   })
   document.addEventListener('click',e=>{
     if(e.target.closest('button')&&document.activeElement?.matches('#filter,#query,.case input'))document.activeElement.blur()
   },true)
   visualViewport.addEventListener('resize',fitKeyboard)
   document.addEventListener('focusin',fitKeyboard)
   document.addEventListener('focusout',()=>requestAnimationFrame(fitKeyboard))
 }
 $('#reset').onclick=reset
 $('form').onsubmit=e=>{e.preventDefault();if(input.value.trim())input.blur();handleText(input.value)}
 if(location.protocol==='https:'){
   input.placeholder='输入问题，或点麦克风说话'
   $('#mic').title='使用本机麦克风'
   $('#mic').setAttribute('aria-label',$('#mic').title)
 }else if(!['127.0.0.1','localhost'].includes(location.hostname)){
   input.placeholder='输入问题或使用香橙派麦克风'
   $('#mic').title='使用香橙派上的麦克风'
   $('#mic').setAttribute('aria-label',$('#mic').title)
 }
 placeholder=input.placeholder
 $('#mic').onclick=()=>mic(notice,transcript)
 $('#endVoice').onclick=()=>{
   stopSpeech();cancelMic()
   notice('连续对话已结束，已保留表单。')
 }
 document.addEventListener('focusin',e=>{
   if(!$('#handsFree').hidden&&e.target.matches('input,select,textarea')){
     stopSpeech();finishVoice()
   }
 })
 document.addEventListener('keydown',e=>{
   if(e.key==='Escape'&&!$('#sources').open&&!$('#qrDialog').open&&!$('#officeDialog').open&&!$('#faceScanDialog')?.open&&!$('#adminLoginDialog')?.open)openMap(false)
 })
 for(const type of ['pointerdown','keydown','input','wheel','touchmove'])document.addEventListener(type,()=>idle=Date.now(),{passive:true})
 $('#stay').onclick=()=>{$('#prompt').close();idle=Date.now()}
 $('#leave').onclick=reset
 setInterval(()=>{
   if(!active&&!input.value&&!currentPoint&&!faceSession()&&area==='jh'&&!$('#sources').open&&!$('#qrDialog').open&&!$('#officeDialog').open&&!$('#faceScanDialog')?.open&&!$('#adminLoginDialog')?.open&&tab==='home'&&!auto&&!map.classList.contains('big'))return
   if(Date.now()-idle>120000)reset()
   else if(Date.now()-idle>105000&&!$('#prompt').open)$('#prompt').showModal()
 },1000)
 window.addEventListener('pagehide',()=>{stopSpeech();cancelMic();if(tab==='service')reset()})
 let interrupted=false
 document.addEventListener('visibilitychange',()=>{
   if(document.hidden){
     stopSpeech()
     const wasListening=!$('#listening').hidden||!$('#handsFree').hidden
     if(cancelMic('hidden')===false)return
     interrupted=wasListening
     notice()
   }else if(interrupted){
     interrupted=false
     notice('页面切换中断了语音，请再点一次麦克风并保持页面打开。')
   }
 })
}
init().catch(err=>{console.error(err);content.innerHTML='<p>无法加载服务资料，请检查连接后刷新。</p><button id="retry">重新加载</button>';$('#retry').onclick=()=>location.reload()})
// public/flow.js and public/llm.js drive the map without creating a chat turn
window.hallMap={setRoute,openMap,showPoint}

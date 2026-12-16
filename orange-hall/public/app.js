import {shortcuts,openTicket} from './tickets.js'
import {intent} from './fill.js'
import {resolve} from './guide.js'
import {directory,serviceLinks} from './directory.js'
import {campuses,pointFor,destinations,matches} from './campus.js'
import {campusPlan,highlight} from './atlas.js'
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
let area='',currentPoint=''
function switchArea(next){
 if(area!==next){
   area=next
   $('#floor').innerHTML=campusPlan(area)
   all('[data-area]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.area===area)))
   resetZoom()
 }
 showPoint()
}
function showPoint(key){
 const p=pointFor(key)
 if(p&&area!==p.area)switchArea(p.area)
 const c=campuses[area]
 currentPoint=key||''
 highlight(key)
 const query='武汉理工大学'+c.name+'校区'+(p?.name||'')
 const link=p?'https://uri.amap.com/search?city=wuhan&keyword='+encodeURIComponent(query)+'&callnative=0':c.url
 route.innerHTML=`<div class="pinbox">${icon('pin')}</div><div class="location"><b>${p?c.name+' · '+p.name:c.title}</b><p>${p?p.note:c.address+'，点选地标查看详情。'}</p></div>
 <a class="amap" href="${link}" target="_blank" rel="noopener">高德地图 ↗</a>${p?'<button data-action="clear" aria-label="清除选中地点">'+icon('close')+'</button>':''}`
}
function buildingFor(id){
 return pointFor(destinations[id]||(id==='C03'?(area==='mf'?'westlib':'lib'):null))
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
 active={q,result:found,from,listState}
 history.push(active)
 if(history.length>10)history.shift()
 if(input.value.trim()===q)input.value=''
 render()
 if(originalOnly||!$('#brief'))lookup(q,true)
 if(!originalOnly&&$('#brief')){
   const button=$('#read')
   if(button)button.disabled=true
   const detail={q,expected:found.f?'Q'+String(data.faq.indexOf(found.f)+1).padStart(2,'0'):null}
   document.dispatchEvent(new CustomEvent('hall:answered',{detail}))
   try{await detail.pending}
   finally{if(button)button.disabled=false}
   if(mine!==askId||!button?.isConnected||document.hidden)return
 }
 if(auto&&$('#read'))read()
}
function read(){const b=$('#read');if(b&&!b.disabled)speak(b.dataset.index,b.querySelector('span'),notice)}
// Structured office details from hall.json; absent fields are simply omitted.
function officeCard(p){
 if(!p)return ''
 const rows=[['办理单位',p.office],['办公地点',p.location],['联系电话',p.phone],['办公时间',p.hours],['温馨提示',p.note]]
 const body=rows.filter(([,value])=>value).map(([label,value])=>`<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('')
 const link=/^https?:\/\//.test(p.source||'')?`<a class="office-src" href="${esc(p.source)}" target="_blank" rel="noopener noreferrer">信息来源 ↗</a>`:''
 return body||link?`<div class="office"><b>办事地点</b><dl>${body}</dl>${link}</div>`:''
}
function render(){
 nav('home')
 const {q,result:r,from}=active
 const p=get(r.hours?r.f?.place:r.id),f=r.f||data.faq.find(a=>a.place===p?.id)
 const txt=r.hello?'你好！可以问我办理材料、开放时间或校园地点。试试问“学生证怎么补办？”':r.options?'你想找的是哪一项？':r.outside?'请在“查找地点”搜索鉴湖、马房山和南湖的校内地标。':'暂时没有这方面的可靠资料。可以换个问法，或打开服务目录。'
 const building=p?.id==='B01'&&!f?.answer.includes('立德楼')?null:buildingFor(p?.id)
 const guide=r.entry?'请在校园导览选择校区，点击校门查看方位。':r.help?'服务目录分为教务服务、学生事务和综合服务。选择一项即可查看办理方式和所需材料。':txt
 const details=f?`<p>${esc(f.answer)}</p>${!r.hours&&f.place!=='C07'&&f.needs?'<p class="material"><b>所需材料</b>'+esc(f.needs)+'</p>':''}`:
   p?'<p>暂未收录这项服务的办事指南，请以学校或学院的最新通知为准。</p>':`<p>${guide}</p>`
 const place=building?`<button class="dest" data-action="map" data-point="${building.key}">${icon('map')}${campuses[building.area].name} · ${building.name}</button>`:''
 const ticket=p?.id==='B03'?'宿舍报修':p?.id==='C05'?'失物招领':null
 const links=serviceLinks(f?.answer||'')+place+(ticket?`<button class="dest" data-service="${ticket}">${ticket}登记</button>`:'')
 const related=r.options?r.options.map(id=>`<button data-id="${id}">${esc(get(id).name)}</button>`).join(''):p?data.faq.map((a,i)=>a.place===p.id&&a!==f?`<button data-f="${i}">${esc(a.title)}</button>`:'').join(''):'<button data-id="C07">学生事务大厅</button><button data-tab="book">查看服务目录</button>'
 const index=data.faq.indexOf(f)
 const summary=index>=0&&!f.verbatim&&!/材料|带什么|带啥|带哪些|哪些证件|需要什么/.test(f.title)
 content.innerHTML=`<div class="answerTop"><button data-action="home">${icon('back')}常见问题</button>${from!=='home'?'<button data-action="return-list">返回列表</button>':history.length>1?'<button data-action="prev">上一问</button>':''}</div>
 <div class="question">${esc(q)}</div>
 <div class="who"><img src="orange.svg" alt="">小橙${index>=0?`<button id="read" data-index="${index}">${icon('sound')}<span>朗读</span></button>`:''}</div>
 <div class="reply">${details}${r.options||r.hello||r.help||r.entry||r.outside?'':officeCard(p)}</div>
 ${summary?'<div class="qwen-tools"><button id="brief">千问提炼要点</button><span role="status"></span></div>':''}
 ${links?`<div class="service-links">${links}</div>`:''}
 <div class="related">${related}</div>`
 if($('#read'))$('#read').onclick=read
 if($('#brief'))$('#brief').onclick=()=>{
   stopSpeech()
   const detail={q:f.title,expected:'Q'+String(index+1).padStart(2,'0'),manual:true}
   document.dispatchEvent(new CustomEvent('hall:answered',{detail}))
 }
 if(building)showPoint(building.key)
 else switchArea(area)
 if(map.classList.contains('big'))openMap(false)
 if(matchMedia('(max-width: 800px), (any-pointer:coarse) and (orientation:portrait)').matches)window.scrollTo(0,0)
}
function reset(){
 askId++
 cancelMic();stopSpeech();notice()
 input.value='';history=[];batch=0;active=null
 audioChosen=false;auto=false;audioState();openMap(false);$('#sources').close();switchArea('jh');resetZoom();home()
 $('#prompt').close();idle=Date.now()
 window.scrollTo(0,0)
}
function actions(e){
 const b=e.target.closest('button')
 if(!b||!data)return
 const d=b.dataset
 if(d.area){
   switchArea(d.area)
   if(tab==='find'&&$('#filter')){zone=d.area;$('#filter').value='';filter()}
   return
 }
 if(d.locate){findPoint(pointFor(d.locate));return}
 if(d.service)return service(d.service)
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
 const locate=e=>{
   const marker=e.target.closest('[data-poi]')
   if(marker)showPoint(marker.dataset.poi)
 }
 $('#floor').addEventListener('click',locate)
 $('#floor').addEventListener('keydown',e=>{
   if(e.target.matches('[data-poi]')&&['Enter',' '].includes(e.key)){e.preventDefault();locate(e)}
 })
 home();setRoute();resetZoom()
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
   if(e.key==='Escape'&&!$('#sources').open)openMap(false)
 })
 for(const type of ['pointerdown','keydown','input','wheel','touchmove'])document.addEventListener(type,()=>idle=Date.now(),{passive:true})
 $('#stay').onclick=()=>{$('#prompt').close();idle=Date.now()}
 $('#leave').onclick=reset
 setInterval(()=>{
   if(!active&&!input.value&&!currentPoint&&area==='jh'&&!$('#sources').open&&tab==='home'&&!auto&&!map.classList.contains('big'))return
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
// public/flow.js drives the guided flow and needs the map without a chat turn
window.hallMap={setRoute,openMap}

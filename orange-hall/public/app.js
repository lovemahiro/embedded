import {shortcuts,openTicket} from './tickets.js'
import {intent} from './fill.js'
import {resolve,geometry} from './guide.js'
import {draw,select} from './map.js'
import {icon} from './icons.js'
import {mic,cancelMic,speak,stopSpeech,continueVoice,finishVoice} from './voice.js'
const $=q=>document.querySelector(q),all=q=>[...document.querySelectorAll(q)]
const esc=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const norm=s=>String(s||'').toLowerCase().replace(/[\s，。？！、,.!?“”]/g,'')
const view=$('#view'),content=$('#content'),input=$('#query'),map=$('#map'),route=$('#route')
let data,tab='home',batch=0,selected,zone='',zoom=1,active,noticeTimer,auto=false,history=[],idle=Date.now()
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
function setRoute(id){
 selected=id
 resetZoom()
 select(id)
 if(!id){
 route.innerHTML='<div class="pinbox">'+icon('pin')+'</div><div><b>当前位置 · 南入口</b><p>点击地图上的窗口，查看办理事项和路线</p></div>';return
 }
 const p=get(id)
 route.innerHTML=`<div class="pinbox">${icon('arrow')}</div><div><b>南入口 → ${id} ${p.name}</b><p>${geometry(id).instruction}</p></div><button data-action="clear" aria-label="清除路线" title="清除路线">${icon('close')}</button>`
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
 const kind=intent(text)
 if(kind){
   if(voice&&auto&&kind!=='进度查询')continueVoice(notice,transcript)
   return service(kind,text,voice)
 }
 if(voice){input.value=text;input.scrollLeft=0}
 else ask(text)
}
function nav(t){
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
 content.innerHTML=`<div class="welcome"><div><h1>你好，我是<span>小橙</span></h1><p>说出需求，小橙帮你填表或指路</p></div><img src="orange.svg" alt="挥手的小橙"></div>
 ${shortcuts}
 <div class="popular"><h2>常见问题</h2><button data-action="shuffle">${icon('refresh')}换一批</button></div><div id="questions"></div>`
 suggestions()
}
function showList(t){
 nav(t)
 stopSpeech();cancelMic();notice()
 zone=''
 const book=t==='book'
 content.innerHTML=`<div class="listtitle"><h2>${book?'办事指南':'查找地点'}</h2><button data-action="home">${icon('back')}返回咨询</button></div>
 <label class="filter">${icon('search')}<input id="filter" autocomplete="off" placeholder="搜索${book?'事项或材料':'窗口名称或编号'}" aria-label="搜索" maxlength="36"></label>
 <div class="tabs">${['','A','B','C'].map(z=>`<button data-zone="${z}">${data.zones[z]||'全部'}</button>`).join('')}</div><div class="list"></div>`
 $('#filter').oninput=filter
 filter()
}
function filter(){
 const term=$('#filter').value.trim().toLowerCase()
 all('.tabs button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.zone===zone)))
 const book=tab==='book'
 const rows=book?data.faq:data.places
 $('.list').innerHTML=rows.map((r,i)=>{
   const p=book?get(r.place):r
   if(!p.id.startsWith(zone)||![p.id,p.name,...p.aliases,r.title,r.needs,...(r.aliases||[])].some(s=>s?.toLowerCase().includes(term)))return ''
   return `<button ${book?'data-f="'+i+'"':'data-id="'+p.id+'"'}><span class="code ${p.id[0]}">${p.id}</span>${book?r.title:p.name}${icon('next')}</button>`
 }).join('')||'<p class="empty">没有找到匹配项。请换个关键词或选择全部区域。</p>'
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
 stopSpeech();cancelMic();notice()
 let found=result||resolve(data,q,active?.result)
 // Structured navigation, follow-ups and explicit refusals stay local.
 const local=!!(result||found.route||found.followup||found.blocked||found.hello||
                found.help||found.entry||found.outside||found.options)
 if(local)lookup(q,true)
 else{
   const results=await lookup(q,false)
   if(mine!==askId)return
   if(results)found=merge(results,found)
 }
 active={q,result:found,from}
 history.push(active)
 if(history.length>10)history.shift()
 if(input.value.trim()===q)input.value=''
 render()
 if(!local){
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
function render(){
 nav('home')
 const {q,result:r,from}=active
 const p=get(r.id),f=r.f
 const txt=r.hello?'你好！我可以帮你查办理材料、开放时间和窗口路线。试试问“学生证怎么补办？”':r.options?'你想找的是哪一项？':r.outside?'这张地图只覆盖服务大厅一楼。校园内其他地点请到 C07 综合咨询台询问。':'我还没有这方面的可靠资料。你可以换个问法，或到 C07 综合咨询台询问。'
 const place=p?`<button class="dest" data-action="map"><span class="code ${p.id[0]}">${p.id}</span>${p.name} ${icon('map')}查看路线</button>`:''
 const guide=r.entry?'地图下方的橙色标记就是南入口，所有路线都从这里出发。':r.help?'A 区提供教务服务，B 区办理学生事务，C 区提供综合服务。打开办事指南可按区域查看全部事项。':txt
 const details=p?(r.route||!f?`<p>${geometry(p.id).instruction}</p>`:`<p>${f.answer}</p>${!r.hours&&f.place!=='C07'?'<p class="material"><b>所需材料</b>'+f.needs+'</p>':''}`):`<p>${guide}</p>`
 const related=r.options?r.options.map(id=>`<button data-id="${id}">${id} ${get(id).name}</button>`).join(''):p?data.faq.map((a,i)=>a.place===p.id&&(r.route||a!==f)?`<button data-f="${i}">${a.title}</button>`:'').join(''):'<button data-id="C07">去综合咨询台</button><button data-tab="book">查看办事指南</button>'
 const index=r.route||!f?'r'+r.id:data.faq.indexOf(f)
 content.innerHTML=`<div class="answerTop"><button data-action="home">${icon('back')}常见问题</button>${from!=='home'?'<button data-tab="'+from+'">返回列表</button>':history.length>1?'<button data-action="prev">上一问</button>':''}</div>
 <div class="question">${esc(q)}</div>
 <div class="who"><img src="orange.svg" alt="">小橙${p?`<button id="read" data-index="${index}">${icon('sound')}<span>朗读</span></button>`:''}</div>
 <div class="reply">${details}${place}</div>
 <div class="related">${related}</div>`
 if($('#read'))$('#read').onclick=read
 setRoute(r.id)
 if(map.classList.contains('big'))openMap(false)
 if(matchMedia('(max-width: 800px), (any-pointer:coarse) and (orientation:portrait)').matches)window.scrollTo(0,0)
}
function reset(){
 askId++
 cancelMic();stopSpeech();notice()
 input.value='';history=[];batch=0;active=null
 audioChosen=false;auto=false;audioState();openMap(false);setRoute();home()
 $('#prompt').close();idle=Date.now()
 window.scrollTo(0,0)
}
function actions(e){
 const b=e.target.closest('button,[data-id]')
 if(!b||!data)return
 const d=b.dataset
 if(d.service)return service(d.service)
 if(d.action==='finish')return reset()
 if(d.tab)return showTab(d.tab)
 if('zone' in d){zone=d.zone;filter();return}
 if('zoom' in d){setZoom(+d.zoom?zoom+.5*Number(d.zoom):1);return}
 if(d.id){
   const p=get(d.id)
   ask('怎么去'+p.name+'？',{id:p.id,route:true,f:data.faq.find(x=>x.place===p.id)})
   return
 }
 if('f'in d){const f=data.faq[d.f];ask(f.title,{id:f.place,f});return}
 switch(d.action){
 case 'home':askId++;stopSpeech();cancelMic();notice();history=[];home();setRoute();break
 case 'shuffle':batch=(batch+1)%batches.length;suggestions();break
 case 'clear':setRoute();break
 case 'prev':askId++;history.pop();active=history.at(-1);stopSpeech();render();break
 case 'map':setRoute(active.result.id);if(matchMedia('(max-width: 600px)').matches)map.scrollIntoView({block:'start'});else openMap(true);break
 }
}
async function init(){
 all('i[data-icon]').forEach(x=>x.outerHTML=icon(x.dataset.icon))
 clock();setInterval(clock,10000);audioState()
 data=JSON.parse(document.querySelector('#catalog').textContent)
 if(!data.places)data=await (await fetch('hall.json')).json()
 data=await catalogue(data)
 $('#floor').innerHTML=draw(data)
 $('.legend').innerHTML=Object.entries(data.zones).map(([z,s])=>`<span class="${z}"><em></em>${z} ${s}</span>`).join('')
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
   if(e.key==='Escape')openMap(false)
   if(e.target.matches('.counter')&&['Enter',' '].includes(e.key)){e.preventDefault();actions(e)}
 })
 for(const type of ['pointerdown','keydown','input','wheel','touchmove'])document.addEventListener(type,()=>idle=Date.now(),{passive:true})
 $('#stay').onclick=()=>{$('#prompt').close();idle=Date.now()}
 $('#leave').onclick=reset
 setInterval(()=>{
   if(!active&&!input.value&&!selected&&tab==='home'&&!auto&&!map.classList.contains('big'))return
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

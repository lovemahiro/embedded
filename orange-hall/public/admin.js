import {icon} from './icons.js'

const $=(selector,root=document)=>root.querySelector(selector)
const $$=(selector,root=document)=>[...root.querySelectorAll(selector)]
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const TOKEN_KEY='hall-admin-token'
const INK='#202e45',MUTED='#607087',EDGE='#e4eaf1',ACCENT='#f96721',SOFT='#ffe8d9'
const FONT='12px "Microsoft YaHei","PingFang SC","WenQuanYi Zen Hei",sans-serif'

let entries=[]
let snapshot={overview:{},top:[],hourly:[],recent:[],flows:{flows:[]}}
let resizeTimer=0
let currentUser=null
let tokenMode=false
let canManage=false
let users=[]

const token=()=>sessionStorage.getItem(TOKEN_KEY)||''

async function call(path,options={}){
 const headers={'Accept':'application/json'}
 const value=token()
 if(value)headers['X-Admin-Token']=value
 if(options.body)headers['Content-Type']='application/json'
 const response=await fetch(path,{...options,headers})
 if(response.status===401){location.href='/login.html';throw new Error('unauthorized')}
 if(response.status===403){
  if(tokenMode&&!currentUser){askToken('口令不正确，请重新输入。');throw new Error('forbidden')}
  throw new Error('forbidden')
 }
 if(!response.ok){
  let message='HTTP '+response.status
  try{const data=await response.json();if(data&&data.error)message=data.error}catch{}
  throw new Error(message)
 }
 return response.json()
}

function askToken(message){
 $('#auth').hidden=false
 $('#auth-note').textContent=message
 setTimeout(()=>$('#auth-input').focus(),40)
}

/* ---------- overview ---------- */

function overview(){
 const data=snapshot.overview||{}
 const total=Number(data.total||0)
 $('#v-total').textContent=Number.isFinite(total)?total:'—'
 $('#v-today').textContent=Number(data.today||0)
 $('#v-distinct').textContent=Number(data.distinct||0)
 $('#v-hit').textContent=total?Math.round(Number(data.hit_rate||0)*100)+'%':'—'
}

/* ---------- canvas charts, drawn by hand ---------- */

function canvasBox(canvas){
 const ratio=window.devicePixelRatio||1
 const width=Math.max(1,canvas.clientWidth||320)
 const height=Math.max(1,canvas.clientHeight||200)
 canvas.width=Math.round(width*ratio)
 canvas.height=Math.round(height*ratio)
 const ctx=canvas.getContext('2d')
 ctx.setTransform(ratio,0,0,ratio,0,0)
 ctx.clearRect(0,0,width,height)
 ctx.font=FONT
 ctx.textBaseline='middle'
 return {ctx,width,height}
}

function emptyState(ctx,width,height){
 ctx.fillStyle=MUTED
 ctx.textAlign='center'
 ctx.fillText('暂无提问记录',width/2,height/2)
}

function clip(ctx,text,max){
 let value=String(text)
 if(ctx.measureText(value).width<=max)return value
 while(value.length>1&&ctx.measureText(value+'…').width>max)value=value.slice(0,-1)
 return value+'…'
}

function drawTop(rows){
 const canvas=$('#chart-top')
 if(!canvas)return
 const {ctx,width,height}=canvasBox(canvas)
 if(!rows.length)return emptyState(ctx,width,height)
 const labelWidth=Math.min(168,Math.max(88,width*0.42))
 const valueWidth=32
 const barArea=Math.max(20,width-labelWidth-valueWidth-8)
 const slot=(height-16)/rows.length
 const barHeight=Math.max(6,Math.min(20,slot-6))
 const max=Math.max(...rows.map(row=>Number(row.count)||0),1)
 rows.forEach((row,index)=>{
  const middle=8+slot*index+slot/2
  const top=middle-barHeight/2
  const value=Number(row.count)||0
  ctx.fillStyle=SOFT
  ctx.fillRect(labelWidth,top,barArea,barHeight)
  ctx.fillStyle=ACCENT
  ctx.fillRect(labelWidth,top,Math.max(3,barArea*value/max),barHeight)
  ctx.fillStyle=INK
  ctx.textAlign='right'
  ctx.fillText(clip(ctx,row.query,labelWidth-10),labelWidth-8,middle)
  ctx.textAlign='left'
  ctx.fillStyle=MUTED
  ctx.fillText(String(value),labelWidth+Math.max(3,barArea*value/max)+7,middle)
 })
}

function drawHour(hours){
 const canvas=$('#chart-hour')
 if(!canvas)return
 const {ctx,width,height}=canvasBox(canvas)
 const data=Array.isArray(hours)&&hours.length===24?hours.map(value=>Number(value)||0):new Array(24).fill(0)
 const total=data.reduce((sum,value)=>sum+value,0)
 if(!total)return emptyState(ctx,width,height)
 const left=26,right=8,middle=14,bottom=22
 const plotWidth=Math.max(40,width-left-right)
 const plotHeight=Math.max(40,height-middle-bottom)
 const max=Math.max(...data,1)
 const slot=plotWidth/24
 const barWidth=Math.max(4,slot*0.62)
 ctx.fillStyle=MUTED
 ctx.textAlign='center'
 ctx.strokeStyle=EDGE
 ctx.beginPath()
 ctx.moveTo(left,middle+plotHeight+.5)
 ctx.lineTo(left+plotWidth,middle+plotHeight+.5)
 ctx.stroke()
 data.forEach((value,index)=>{
  const x=left+slot*index+(slot-barWidth)/2
  const barHeight=value?Math.max(3,plotHeight*value/max):0
  ctx.fillStyle=value?ACCENT:'#eef3f9'
  ctx.fillRect(x,middle+plotHeight-barHeight,barWidth,barHeight||1)
  if(index%3===0){
   ctx.fillStyle=MUTED
   ctx.textAlign='center'
   ctx.fillText(index+'时',x+barWidth/2,middle+plotHeight+12)
  }
 })
 ctx.fillStyle=MUTED
 ctx.textAlign='right'
 ctx.fillText(String(max),left-6,middle+4)
}

function drawCharts(){
 drawTop(snapshot.top||[])
 drawHour(snapshot.hourly||[])
}

/* ---------- guided flows ---------- */

/** A count from the server, or 0. NaN must never reach the page. */
function tally(value){
 const number=Number(value)
 return Number.isFinite(number)&&number>0?number:0
}

/** Completion share in whole percent, using the server's own ratio first. */
function percent(flow){
 const enters=tally(flow.enters)
 if(!enters)return 0
 const given=Number(flow.finish_rate)
 if(Number.isFinite(given)&&given>=0)return Math.round(given*100)
 return Math.round(tally(flow.finishes)/enters*100)
}

function flowRows(){
 const rows=snapshot.flows?.flows
 return Array.isArray(rows)?rows.filter(row=>row&&row.flow_id):[]
}

function renderFlows(){
 const box=$('#flow-charts')
 if(!box)return
 const rows=flowRows()
 if(!rows.length){
  box.innerHTML='<p class="empty">暂无流程数据</p>'
  return
 }
 box.innerHTML=rows.map((flow,index)=>{
  const steps=Array.isArray(flow.steps)?flow.steps:[]
  return `<div class="chartbox">
   <h3>${esc(flow.flow_id)}</h3>
   <div class="cards">
    <div class="card" data-k="enter"><span>进入流程</span><b>${tally(flow.enters)}</b></div>
    <div class="card" data-k="finish"><span>完成流程</span><b>${tally(flow.finishes)}</b></div>
    <div class="card" data-k="rate"><span>完成率</span><b>${tally(flow.enters)?percent(flow)+'%':'—'}</b></div>
    <div class="card" data-k="steps"><span>步骤数</span><b>${steps.length}</b></div>
   </div>
   <canvas id="chart-flow-${index}" role="img" aria-label="各步骤到达次数条形图"></canvas>
  </div>`
 }).join('')
 drawFlows()
}

function drawFlows(){
 flowRows().forEach((flow,index)=>drawFlow(document.getElementById('chart-flow-'+index),flow))
}

function drawFlow(canvas,flow){
 if(!canvas)return
 const {ctx,width,height}=canvasBox(canvas)
 const steps=Array.isArray(flow.steps)?flow.steps:[]
 if(!steps.length){
  ctx.fillStyle=MUTED
  ctx.textAlign='center'
  ctx.fillText('暂无流程数据',width/2,height/2)
  return
 }
 const labelWidth=Math.min(112,Math.max(58,width*0.18))
 const valueWidth=34
 const barArea=Math.max(20,width-labelWidth-valueWidth-8)
 const slot=(height-14)/steps.length
 const barHeight=Math.max(6,Math.min(18,slot-6))
 const max=Math.max(...steps.map(row=>tally(row.reached)),1)
 steps.forEach((row,index)=>{
  const middle=7+slot*index+slot/2
  const top=middle-barHeight/2
  const value=tally(row.reached)
  const reach=barArea*value/max
  ctx.fillStyle=SOFT
  ctx.fillRect(labelWidth,top,barArea,barHeight)
  ctx.fillStyle=ACCENT
  ctx.fillRect(labelWidth,top,Math.max(3,reach),barHeight)
  ctx.fillStyle=INK
  ctx.textAlign='right'
  ctx.fillText('第'+(Number(row.n)||index+1)+'步',labelWidth-8,middle)
  ctx.textAlign='left'
  ctx.fillStyle=MUTED
  ctx.fillText(String(value),labelWidth+Math.max(3,reach)+7,middle)
 })
}

/* ---------- recent interactions ---------- */

const typeLabel=value=>value==='place'?'服务':value==='faq'?'事项':'—'

function stamp(value){
 const text=String(value||'')
 return text.length>10?text.slice(5,16).replace('T',' '):text
}

function renderRecent(){
 const rows=snapshot.recent||[]
 const body=$('#recent-body')
 body.innerHTML=rows.length?rows.map(row=>`<tr><td>${esc(stamp(row.ts))}</td><td>${esc(row.query)}</td><td>${esc(typeLabel(row.matched_type))}</td><td>${row.answered?'<span class="ok">已命中</span>':'<span class="no">未命中</span>'}</td></tr>`).join(''):'<tr><td colspan="4" class="empty">还没有提问记录。</td></tr>'
}

/* ---------- knowledge base ---------- */

function field(label,key,value,options={}){
 const tag=options.textarea
  ?`<textarea data-field="${key}" rows="2" maxlength="${options.max||400}">${esc(value||'')}</textarea>`
  :`<input data-field="${key}" value="${esc(value||'')}" maxlength="${options.max||120}"${options.placeholder?` placeholder="${esc(options.placeholder)}"`:''}>`
 return `<label class="mini">${label}${tag}</label>`
}

function rowHtml(item){
 const fields=item.fields||{}
 const place=item.type==='place'
 const detail=place
  ?field('关键词','aliases',(fields.aliases||[]).join('、'),{placeholder:'多个关键词用逗号分隔',max:200})
   +field('办理单位','office',fields.office,{max:120})
   +field('办公地点','location',fields.location,{max:400})
   +field('联系电话','phone',fields.phone,{max:200})
   +field('办公时间','hours',fields.hours,{max:200})
   +field('温馨提示','note',fields.note,{max:400})
   +field('信息来源','source',fields.source,{max:300,placeholder:'https://…'})
  :field('答案','answer',fields.answer,{textarea:true})
   +field('所需材料','needs',fields.needs,{max:120})
   +field('关联服务','place',fields.place,{max:12})
   +field('关键词','aliases',(fields.aliases||[]).join('、'),{placeholder:'可选',max:200})
 return `<tr data-id="${esc(item.id)}" data-type="${item.type}" data-overridden="${item.overridden?'true':'false'}">
  <td><span class="chip ${place?'place':'faq'}">${esc(item.id)}</span>${item.overridden?'<span class="change">已修改</span>':''}</td>
  <td>${place?field('名称','name',fields.name,{max:60}):field('标题','title',fields.title,{max:60})}</td>
  <td class="detail">${detail}</td>
  <td><div class="ops"><button class="small primary" data-save>保存</button><button class="small" data-reset${item.overridden?'':' hidden'}>还原</button></div></td>
 </tr>`
}

function renderKb(){
 const term=$('#kb-filter').value.trim().toLowerCase()
 const list=entries.filter(item=>!term
  ||item.id.toLowerCase().includes(term)
  ||JSON.stringify(item.fields||{}).toLowerCase().includes(term))
 const places=list.filter(item=>item.type==='place')
 const faqs=list.filter(item=>item.type==='faq')
 const group=(title,rows)=>`<tr class="group"><td colspan="4">${title} · ${rows.length}</td></tr>`
  +(rows.length?rows.map(rowHtml).join(''):'<tr><td colspan="4" class="empty">没有匹配的条目。</td></tr>')
 $('#kb-body').innerHTML=group('服务',places)+group('事项',faqs)
 const changed=entries.filter(item=>item.overridden).length
 $('#kb-count').textContent=changed+' 条已修改 / 共 '+entries.length+' 条'
}

function readRow(row){
 const type=row.dataset.type
 const payload={}
 $$('[data-field]',row).forEach(element=>{
  const key=element.dataset.field
  if(key==='aliases')payload.aliases=element.value.split(/[,，、\s]+/).filter(Boolean)
  else payload[key]=element.value.trim()
 })
 return {id:row.dataset.id,type,payload}
}

async function saveRow(row){
 const {id,type,payload}=readRow(row)
 if(type==='place'&&!payload.name){flash('服务名称不能为空。');return}
 if(type==='faq'&&!payload.title){flash('事项标题不能为空。');return}
 try{
  await call('/admin/api/kb',{method:'POST',body:JSON.stringify({id,type,payload})})
  flash('已保存，检索索引已重建。')
  await load()
 }catch(error){
  flash(error.message==='forbidden'?'需要口令。':'保存失败，请重试。')
 }
}

async function resetRow(row){
 const id=row.dataset.id
 try{
  await call('/admin/api/kb/'+encodeURIComponent(id),{method:'DELETE'})
  flash('已删除改动，条目回落为原始内容。')
  await load()
 }catch(error){
  flash(error.message==='forbidden'?'需要口令。':'还原失败，请重试。')
 }
}

function flash(message){
 const note=$('#new-note')
 note.textContent=message
 clearTimeout(flash.timer)
 flash.timer=setTimeout(()=>{if(note.textContent===message)note.textContent=''},6000)
}

function nextFaqId(){
 let maximum=0
 entries.forEach(item=>{
  if(item.type!=='faq')return
  const value=Number(String(item.id).replace(/\D/g,''))
  if(Number.isFinite(value)&&value>maximum)maximum=value
 })
 return 'Q'+String(maximum+1).padStart(2,'0')
}

async function addEntry(){
 const kind=$('#new-type').value
 const title=$('#new-title').value.trim()
 const manual=$('#new-id').value.trim()
 const id=kind==='place'?manual.toUpperCase():manual.toUpperCase()||nextFaqId()
 if(kind==='place'&&!id){flash('服务需要填写编号，如 A07。');return}
 if(!title){flash(kind==='place'?'请填写服务名称。':'请填写事项标题。');return}
 const aliases=$('#new-aliases').value.split(/[,，、\s]+/).filter(Boolean)
 const payload=kind==='place'
  ?{name:title,aliases}
  :{title,answer:$('#new-answer').value.trim(),needs:$('#new-needs').value.trim(),
    place:$('#new-place').value.trim().toUpperCase(),aliases}
 try{
  await call('/admin/api/kb',{method:'POST',body:JSON.stringify({id,type:kind,payload})})
  ;['#new-id','#new-title','#new-answer','#new-needs','#new-place','#new-aliases'].forEach(selector=>{$(selector).value=''})
  flash('已添加 '+id+'，检索索引已重建。')
  await load()
 }catch(error){
  flash(error.message==='forbidden'?'需要口令。':'添加失败，请检查编号是否重复。')
 }
}

function syncNewForm(){
 const faq=$('#new-type').value==='faq'
 $$('.faqonly').forEach(node=>{node.hidden=!faq})
 $('#new-id').placeholder=faq?'留空自动编号':'如 A07'
}

/* ---------- wiring ---------- */

let cases=[]
function renderCases(){
 const rows=cases.filter(x=>(!$('#scope').value||x.kind===$('#scope').value)&&(!$('#pending').checked||x.actions.length))
 $('#countCases').textContent=rows.length+' 笔 · '+rows.filter(x=>x.state==='待受理').length+' 笔待受理'
 $('#queue').innerHTML=rows.map(x=>`<details data-case="${x.id}">
 <summary><b>#${x.id}　${x.kind==='窗口预约'?'服务预约':esc(x.kind)}</b>　${esc(Object.values(x.fields)[0])}　<span>${x.state}</span></summary>
 <p>${Object.entries(x.fields).map(([k,v])=>esc(k==='办理窗口'?'预约服务':k)+' · '+esc(v)).join('<br>')}</p>
 <ol>${x.history.map(([t,s,n])=>`<li>${t}　${s}　${esc(n)}</li>`).join('')}</ol>
 ${x.actions.length?`<input placeholder="填写处理意见，申请人可见" maxlength="200" aria-label="处理意见">
 ${x.actions.map(state=>`<button class="small" data-state="${state}">${state==='已驳回'?'驳回':(x.state==='待受理'?'受理 · ':'办结 · ')+state}</button>`).join('')}<p role="status"></p>`:''}</details>`).join('')||'暂无工单'
}
async function loadCases(){
 try{
  cases=(await call('/admin/api/tickets/list',{method:'POST',body:'{}'})).items
  renderCases()
 }catch{
  $('#queue').textContent='无法加载工单，请检查后台口令配置并刷新。'
 }
}
$('#scope').onchange=$('#pending').onchange=renderCases
$('#reloadCases').onclick=loadCases
$('#queue').onclick=async event=>{
 const b=event.target.closest('button[data-state]')
 if(!b)return
 const row=b.closest('details'),id=Number(row.dataset.case)
 const note=$('input',row).value.trim(),msg=$('p[role]',row)
 if(!note){msg.textContent='请填写处理意见';return}
 const previous=cases.find(x=>x.id===id).state,state=b.dataset.state
 if(!confirm('确认将 #'+id+' 更新为「'+state+'」？'))return
 b.disabled=true
 try{
  await call('/admin/api/tickets/update',{method:'POST',body:JSON.stringify({id,previous,state,处理意见:note})})
  await loadCases()
 }catch{msg.textContent='处理失败，请刷新核对工单状态。'}
 finally{b.disabled=false}
}
/* ---------- member accounts (administrators only) ---------- */

const USER_STATUS={active:'正常',pending:'待审核',disabled:'已停用'}
const USER_ROLE={admin:'管理员',staff:'运营成员'}

function renderUsers(){
 const body=$('#users-body')
 if(!body)return
 $('#users-count').textContent=users.length?'共 '+users.length+' 个账号':''
 if(!users.length){body.innerHTML='<tr><td colspan="5" class="empty">暂无账号</td></tr>';return}
 body.innerHTML=users.map(user=>{
  const actions=[]
  if(user.status==='pending')actions.push('<button type="button" class="small" data-user-action="approve" data-user-id="'+user.id+'">通过审核</button>')
  if(user.status==='disabled')actions.push('<button type="button" class="small" data-user-action="enable" data-user-id="'+user.id+'">重新启用</button>')
  if(user.status==='active'&&(!currentUser||user.id!==currentUser.id))actions.push('<button type="button" class="small" data-user-action="disable" data-user-id="'+user.id+'">停用</button>')
  const tone=user.status==='active'?'ok':user.status==='pending'?'wait':'no'
  return '<tr data-user="'+user.id+'"><td>'+esc(user.username)+'</td><td>'+esc(USER_ROLE[user.role]||user.role)+'</td>'
   +'<td><span class="'+tone+'">'+esc(USER_STATUS[user.status]||user.status)+'</span></td>'
   +'<td>'+esc(String(user.created_ts||'').replace('T',' '))+'</td>'
   +'<td><div class="ops">'+(actions.join('')||'<span class="stamp">—</span>')+'</div></td></tr>'
 }).join('')
}

async function loadUsers(){
 if(!canManage)return
 try{
  const data=await call('/admin/api/users')
  users=data.users||[]
  renderUsers()
 }catch(error){
  if(error.message!=='forbidden'&&error.message!=='unauthorized')$('#users-count').textContent='名单加载失败'
 }
}

async function changeUser(userId,action,target){
 const prompts={approve:'确认通过「'+target.username+'」的注册申请？',disable:'确认停用「'+target.username+'」？停用后其登录会立即失效。',enable:'确认重新启用「'+target.username+'」？'}
 if(!confirm(prompts[action]||'确认执行该操作？'))return
 try{
  await call('/admin/api/users/'+userId,{method:'POST',body:JSON.stringify({action})})
  await loadUsers()
 }catch(error){
  if(error.message==='unauthorized')return
  alert(error.message==='forbidden'?'没有权限执行该操作。':error.message)
  await loadUsers()
 }
}

async function load(){
 $('#updated').textContent='正在更新…'
 try{
  const [stats,board]=await Promise.all([call('/admin/api/stats'),call('/admin/api/kb')])
  await loadCases()
  snapshot=stats
  entries=(board.items||[]).slice()
  $('#auth').hidden=true
  overview()
  drawCharts()
  renderFlows()
  renderRecent()
  renderKb()
  $('#updated').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false})
  if(canManage)loadUsers()
 }catch(error){
  $('#updated').textContent=error.message==='forbidden'?'需要访问口令':'数据加载失败'
 }
}

async function boot(){
 try{
  const me=await fetch('/auth/me',{cache:'no-store'}).then(response=>response.json())
  currentUser=me.user||null
  tokenMode=!!me.token_mode
  canManage=Boolean(currentUser?currentUser.role==='admin':tokenMode)
  if(!currentUser&&!tokenMode){location.href='/login.html';return}
  if(currentUser){
   const roleLabel=currentUser.role==='admin'?'管理员':'运营成员'
   $('#who-name').textContent=currentUser.username
   $('#who-role').textContent=' · '+roleLabel
   $('#who').title=currentUser.username+'（'+roleLabel+'）'
   $('#who').hidden=false
   $('#logout').hidden=false
  }
  if(canManage){$('#nav-users').hidden=false;$('#users').hidden=false}
 }catch{
  $('#updated').textContent='无法连接服务'
  return
 }
 load()
}

function init(){
 $$('i[data-icon]').forEach(node=>{node.outerHTML=icon(node.dataset.icon)})
 $('#refresh').onclick=()=>load()
 $('#recent-refresh').onclick=()=>load()
 $('#kb-filter').oninput=()=>renderKb()
 $('#new-type').onchange=syncNewForm
 $('#new-save').onclick=addEntry
 $('#kb-body').addEventListener('click',event=>{
  const button=event.target.closest('button')
  const row=event.target.closest('tr[data-id]')
  if(!button||!row)return
  if(button.dataset.save!==undefined)saveRow(row)
  else if(button.dataset.reset!==undefined)resetRow(row)
 })
 $('#kb-body').addEventListener('keydown',event=>{
  if(event.key!=='Enter'||!event.target.matches('input'))return
  const row=event.target.closest('tr[data-id]')
  if(row){event.preventDefault();saveRow(row)}
 })
 $('#auth-save').onclick=()=>{
  sessionStorage.setItem(TOKEN_KEY,$('#auth-input').value)
  $('#auth-input').value=''
  load()
 }
 $('#auth-input').addEventListener('keydown',event=>{
  if(event.key==='Enter')$('#auth-save').click()
 })
 $('#logout').onclick=async()=>{
  try{await fetch('/auth/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})}catch{}
  location.href='/login.html'
 }
 $('#reloadUsers').onclick=loadUsers
 $('#users-body').addEventListener('click',event=>{
  const button=event.target.closest('button[data-user-action]')
  if(!button)return
  const target=users.find(user=>user.id===Number(button.dataset.userId))
  if(target)changeUser(target.id,button.dataset.userAction,target)
 })
 $$('header nav button').forEach(button=>{
  button.onclick=()=>{
   $$('header nav button').forEach(other=>other.setAttribute('aria-current',other===button?'page':'false'))
   $('#'+button.dataset.jump).scrollIntoView({behavior:'smooth',block:'start'})
  }
 })
 window.addEventListener('resize',()=>{
  clearTimeout(resizeTimer)
  resizeTimer=setTimeout(()=>{drawCharts();drawFlows()},180)
 })
 syncNewForm()
 boot()
}

init()
